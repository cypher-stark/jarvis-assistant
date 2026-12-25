"""Deliberate reasoning layer for JARVIS — working memory + reflection.

Deterministic, offline, zero extra model calls. It does three things the raw
tool loop cannot:

  1. Holds an explicit [WORKING MEMORY] of the current multi-step goal and
     what each tool actually returned (so the model never loses track).
  2. Classifies every tool outcome and, when a call fails or produces nothing,
     emits ONE concrete recovery hint in the same turn — with a hard loop
     breaker when the same tool/signature repeats.
  3. Keeps a compact [OPERATING LESSONS] block of grounded facts about how
     JARVIS itself works, so reasoning starts from truth instead of guesses.

Nothing here stores credentials or raw untrusted page text. Everything is
scrubbed and capped before it can enter a prompt.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from core.security_guard import strip_credentials

_MAX_STEPS = 24
_MAX_NOTE = 180
_MAX_RESULT_SCAN = 4000

# Grounded operating lessons — derived from the real architecture, not folk
# wisdom. Kept static (no file writes) so they cannot be poisoned by tool output.
OPERATING_LESSONS: tuple[str, ...] = (
    "Voice enrollment, calibration, verify and reset are LOCAL HUD controls only; "
    "never call voice_id or edit voiceprint files, tell the user to use the HUD button.",
    "Whole-Mac file search is file_controller.find with path='mac' (Spotlight mdfind); "
    "do not fall back to crawling one folder when asked to search the whole Mac.",
    "macOS desktop/HUD front-raise uses AppKit NSApp activation; Qt raise_() alone "
    "does not bring a LaunchAgent app forward.",
    "When a tool returns 'local HUD control', 'permission', 'not authorized' or "
    "'not found', change approach once instead of retrying the identical call.",
)

_COMPOUND = re.compile(
    r"\b(?:and then|after that|then also|plus also|followed by|first .*? then)\b"
    r"|\b(?:aur|phir|iske baad|uske baad|ke baad|saath hi)\b",
    re.IGNORECASE,
)


def _clean(text: Any, limit: int = _MAX_NOTE) -> str:
    s = strip_credentials(str(text or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _args_digest(args: dict[str, Any]) -> str:
    try:
        norm = {str(k).lower(): _clean(v, 80).lower() for k, v in (args or {}).items()}
        return json.dumps(norm, sort_keys=True, ensure_ascii=False)
    except Exception:
        return str(args or "")[:120]


def classify(tool: str, result: Any) -> str:
    """Coarse outcome class of a tool result."""
    low = _clean(result, _MAX_RESULT_SCAN).lower()
    if not low or low in ("done.", "ok", "none", "null"):
        return "empty"
    if any(k in low for k in (
        "local hud control", "unknown tool", "not authorized", "permission denied",
        "accessibility", "screen recording", "failed:", "error:", "exception",
        "traceback", "could not", "cannot ", "unavailable",
    )):
        return "error"
    if any(k in low for k in ("no results", "not found", "nothing found", "0 results")):
        return "empty"
    return "ok"


def recovery_hint(tool: str, args: dict[str, Any], result: Any, *, repeat: bool = False) -> str | None:
    """One concrete next move when a call failed, was empty, or repeated."""
    low = _clean(result, _MAX_RESULT_SCAN).lower()
    if repeat:
        return (f"Do NOT call '{tool}' again with the same arguments — that result is "
                "final. Change approach or report the blocker plainly in one clause.")
    if "local hud control" in low:
        return ("Voice identity is a local HUD control. Stop calling tools for it; "
                "tell the user to use the HUD's voice button.")
    if any(k in low for k in ("permission", "not authorized", "accessibility", "screen recording")):
        return ("macOS permission is missing. State which permission to grant in "
                "System Settings → Privacy & Security; do not retry the action.")
    if "unknown tool" in low:
        return "Use only the tools in your declarations; do not invent a tool name."
    if classify(tool, result) == "empty":
        return ("Nothing matched. Broaden the query or switch to whole-Mac Spotlight "
                "search (file_controller.find with path='mac'); do not repeat the same query.")
    if classify(tool, result) == "error":
        return ("Read the actual error once, then change the tool or arguments — "
                "never re-issue the identical call.")
    return None


def plan_hint(user_text: str) -> str | None:
    """Compact decomposition hint for compound / multi-step user goals."""
    text = _clean(user_text, 320)
    if len(text) < 18 or not _COMPOUND.search(text):
        return None
    return (
        "[DECOMPOSE] This is a multi-step goal. Hold the full objective silently, "
        "complete each step in order with the right tool, and report only the final "
        "outcome. Do not stop after the first step or ask a question you can resolve."
    )


def lessons_block() -> str:
    """Grounded [OPERATING LESSONS] block for the system instruction."""
    return "[OPERATING LESSONS — how you actually work]\n" + "\n".join(
        f"- {lesson}" for lesson in OPERATING_LESSONS
    ) + "\n\n"


class WorkingMemory:
    """In-session deliberate state: goal, tool steps, repeats, reflections."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.goal: str = ""
            self.steps: list[dict[str, str]] = []
            self.last_hint: str = ""
            self.turn_count: int = 0

    def begin_turn(self, user_text: str) -> str | None:
        with self._lock:
            self.turn_count += 1
            self.last_hint = ""
            goal = _clean(user_text, 220)
            if goal:
                self.goal = goal
            return plan_hint(goal)

    def record(self, tool: str, args: dict[str, Any], result: Any) -> dict[str, Any]:
        """Record one tool outcome; return {status, hint, repeat}."""
        name = _clean(tool, 60)
        sig = _args_digest(args)
        cls = classify(name, result)
        with self._lock:
            same_sig = sum(1 for s in self.steps
                           if s["tool"] == name and s["sig"] == sig)
            consec_fail = 0
            for s in reversed(self.steps[-4:]):
                if s["tool"] == name and s["status"] in ("error", "empty"):
                    consec_fail += 1
                else:
                    break
            repeat = same_sig >= 1 or consec_fail >= 2
            hint = recovery_hint(name, args, result, repeat=repeat)
            self.steps.append({
                "tool": name,
                "sig": sig,
                "status": "repeat" if repeat else cls,
                "note": _clean(result, _MAX_NOTE),
            })
            if len(self.steps) > _MAX_STEPS:
                self.steps = self.steps[-_MAX_STEPS:]
            self.last_hint = hint or ""
        return {"status": "repeat" if repeat else cls, "hint": hint, "repeat": repeat}

    def format_prompt_block(self, max_steps: int = 10) -> str:
        with self._lock:
            if not self.goal and not self.steps:
                return ""
            lines = ["[WORKING MEMORY — current goal and verified tool outcomes]"]
            if self.goal:
                lines.append(f"Goal: {self.goal}")
            for s in self.steps[-max_steps:]:
                lines.append(f"- {s['tool']} [{s['status']}]: {s['note']}")
            if self.last_hint:
                lines.append(f"Next: {self.last_hint}")
            return "\n".join(lines) + "\n\n"


# One shared instance for the live process.
WORKING_MEMORY = WorkingMemory()
