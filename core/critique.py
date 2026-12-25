"""Self-critique journal — JARVIS learns from its own mistakes and corrections.

Append-only, capped JSONL with injection scanning and credential redaction.
Entries are short, factual lessons derived from real tool failures or from the
user's own corrections; they are fed back into the next prompt so the same
mistake is not repeated. No extra model call, no network, no raw secrets.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from core.security_guard import scan_injection, strip_credentials

BASE_DIR = Path(__file__).resolve().parent.parent
CRITIQUES_PATH = BASE_DIR / "memory" / "jarvis_critiques.jsonl"
_MAX_ENTRIES = 200
_MAX_LESSON = 220
_lock = threading.RLock()

_CORRECTION = re.compile(
    r"(?:\b(?:remember|note|yaad\s+rakho)\s*:|\b(?:don'?t|do\s+not|stop|wrong|"
    r"incorrect|galat|nahi|mat\s+karo)\b)",
    re.IGNORECASE,
)


def _clean(text: Any, limit: int = _MAX_LESSON) -> str:
    s = strip_credentials(str(text or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def load(path: Path = CRITIQUES_PATH) -> list[dict[str, Any]]:
    with _lock:
        if not path.is_file():
            return []
        out: list[dict[str, Any]] = []
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("lesson"):
                    out.append(obj)
        except Exception:
            return []
        return out[-_MAX_ENTRIES:]


def add_lesson(
    lesson: str,
    *,
    trigger: str = "reflection",
    tool: str = "",
    trusted: bool = False,
    path: Path = CRITIQUES_PATH,
) -> dict[str, Any] | None:
    """Validate, scrub, deduplicate and persist one short lesson."""
    text = _clean(lesson)
    if len(text) < 12:
        return None
    scan = scan_injection(text)
    if not getattr(scan, "is_clean", False):
        return None
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "trigger": _clean(trigger, 40),
        "tool": _clean(tool, 50),
        "lesson": text,
        "trust": "trusted" if trusted else "auto",
    }
    with _lock:
        existing = load(path)
        if any(e.get("lesson", "").lower() == text.lower() for e in existing):
            return None
        existing.append(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in existing[-_MAX_ENTRIES:])
                       + "\n", encoding="utf-8")
        tmp.replace(path)
    return entry


def record_tool_reflection(
    tool: str,
    status: str,
    hint: str | None,
    goal: str = "",
    path: Path = CRITIQUES_PATH,
) -> dict[str, Any] | None:
    """Turn a failed/empty/repeated tool outcome into one durable lesson."""
    if status not in ("error", "empty", "repeat") or not hint:
        return None
    name = _clean(tool, 50) or "tool"
    ctx = f" for '{_clean(goal, 70)}'" if goal else ""
    lesson = f"{name} {status}{ctx}: {_clean(hint, 140)}"
    return add_lesson(lesson, trigger="tool_reflection", tool=name, path=path)


def observe_user_correction(user_text: str, path: Path = CRITIQUES_PATH) -> dict[str, Any] | None:
    """Persist an explicit user correction / standing rule as a trusted lesson."""
    text = _clean(user_text, 220)
    if len(text) < 12 or not _CORRECTION.search(text):
        return None
    return add_lesson(f"User rule: {text}", trigger="user_correction",
                      trusted=True, path=path)


def format_for_prompt(max_items: int = 8, path: Path = CRITIQUES_PATH) -> str:
    """Compact `[SELF CRITIQUE]` block for the system instruction."""
    items = load(path)[-max_items:]
    if not items:
        return ""
    lines = ["[SELF CRITIQUE — lessons from my own mistakes and your corrections]"]
    for e in items:
        tag = "★" if e.get("trust") == "trusted" else "•"
        lines.append(f"{tag} {e['lesson']}")
    return "\n".join(lines) + "\n\n"


def recent(max_items: int = 8, path: Path = CRITIQUES_PATH) -> list[dict[str, Any]]:
    return load(path)[-max_items:]
