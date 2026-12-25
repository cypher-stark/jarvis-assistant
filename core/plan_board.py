"""Visible multi-step plan board — shared by the reasoning prompt and the HUD.

Turns a compound user goal into an ordered checklist, tracks progress as real
tools execute, and emits compact state updates to the HUD over the existing
dashboard WebSocket. No new panels or chrome — the HUD shows one inline line.

Concurrency: an in-process RLock serialises thread access, and an fcntl file
lock on ~/.jarvis/plan_board.lock serialises across processes so two JARVIS
instances never clobber each other's plan state.
"""

from __future__ import annotations

import fcntl
import os
import re
import threading
from pathlib import Path
from typing import Any

from core.security_guard import strip_credentials

_MAX_STEPS = 6
_SPLIT = re.compile(
    r"\s*(?:,?\s+(?:and\s+then|after\s+that|then\s+also|then|plus|also)\s*,?|"
    r"\s+(?:aur|phir|iske\s+baad|uske\s+baad|ke\s+baad|saath\s+hi)\s+)\s*",
    re.IGNORECASE,
)

# Honest, coarse intent → tool hints; only used as a visual/completion guide,
# never as a forced tool call.
_TOOL_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:find|search|locate|dhoondh|dhundh|khojo)\b", re.I), "file_controller"),
    (re.compile(r"\b(?:open|launch|start|kholo|kholein|chalu)\b", re.I), "open_app"),
    (re.compile(r"\b(?:click|type|key|press|window|scroll)\b", re.I), "computer_control"),
    (re.compile(r"\b(?:screenshot|screen|see|look|camera|dekho)\b", re.I), "screen_processor"),
    (re.compile(r"\b(?:summar\w*|read\w*|pdf|document|note|report)\b", re.I), "personal_rag"),
    (re.compile(r"\b(?:remember|save|note down|yaad)\b", re.I), "save_memory"),
)

_PLAN_LOCK_FILE = Path.home() / ".jarvis" / "plan_board.lock"


def _clean(text: Any, limit: int = 140) -> str:
    return re.sub(r"\s+", " ", strip_credentials(str(text or ""))).strip()[:limit]


def _suggest_tool(clause: str) -> str:
    for pat, name in _TOOL_HINTS:
        if pat.search(clause):
            return name
    return ""


class _CrossProcessLock:
    """fcntl.flock-based lock shared across processes on this machine."""

    def __init__(self, path: Path):
        self._path = path
        self._fd: int | None = None

    def __enter__(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._fd = os.open(str(self._path), os.O_CREAT | os.O_RDWR, 0o644)
            fcntl.flock(self._fd, fcntl.LOCK_EX)
        except Exception:
            # If locking fails (e.g. on a filesystem without fcntl), degrade
            # gracefully — in-process RLock still protects threads.
            self._fd = None
        return self

    def __exit__(self, *exc):
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
                os.close(self._fd)
            except Exception:
                pass
            self._fd = None


class PlanBoard:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cross_lock = _CrossProcessLock(_PLAN_LOCK_FILE)
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.goal: str = ""
            self.steps: list[dict[str, str]] = []

    def begin_goal(self, user_text: str) -> dict[str, Any]:
        text = _clean(user_text, 320)
        with self._lock:
            with self._cross_lock:
                self.reset()
                if not text:
                    return self._to_dict_unlocked()
                self.goal = text
                clauses = [c.strip(" .;:") for c in _SPLIT.split(text) if c and c.strip(" .;:")]
                if len(clauses) < 2:
                    # Single-step requests don't need a visible checklist.
                    self.goal = ""
                    return self._to_dict_unlocked()
                self.steps = [
                    {"label": _clean(c, 110), "tool": _suggest_tool(c), "status": "pending"}
                    for c in clauses[:_MAX_STEPS]
                ]
        return self._to_dict_unlocked()

    def mark_tool(self, tool: str, status: str) -> dict[str, Any]:
        name = _clean(tool, 60)
        done_status = "done" if status == "ok" else "blocked"
        with self._lock:
            with self._cross_lock:
                if not self.steps:
                    return self._to_dict_unlocked()
                idx = next((i for i, s in enumerate(self.steps)
                            if s["tool"] == name and s["status"] in ("pending", "active")), None)
                if idx is None:
                    idx = next((i for i, s in enumerate(self.steps)
                                if s["status"] in ("pending", "active")), None)
                if idx is None:
                    return self._to_dict_unlocked()
                self.steps[idx]["status"] = done_status
        return self._to_dict_unlocked()

    def _to_dict_unlocked(self) -> dict[str, Any]:
        """Build the dict; caller must hold self._lock and self._cross_lock."""
        return {
            "goal": self.goal,
            "steps": [dict(s) for s in self.steps],
            "done": sum(1 for s in self.steps if s["status"] == "done"),
            "total": len(self.steps),
        }

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            with self._cross_lock:
                return self._to_dict_unlocked()

    def event(self) -> dict[str, Any]:
        d = self.to_dict()
        return {"type": "plan", **d}

    def format_prompt_block(self) -> str:
        d = self.to_dict()
        if not d["steps"]:
            return ""
        lines = ["[ACTIVE PLAN — live multi-step checklist]"]
        for i, s in enumerate(d["steps"], 1):
            lines.append(f"{i}. [{s['status'].upper()}] {s['label']}"
                         + (f" (suggested: {s['tool']})" if s["tool"] else ""))
        return "\n".join(lines) + "\n\n"


PLAN_BOARD = PlanBoard()
