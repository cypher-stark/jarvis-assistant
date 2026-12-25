"""Self-improvement engine — JARVIS reads its own code and upgrades itself.

Deterministic, offline, test-gated self-improvement:

  1. Scans JARVIS's own Python/JS source for simple, safe improvement patterns
     (TODO/FIXME comments, obvious bugs, duplicated logic, missing error handling).
  2. Reads the target file, proposes a concrete edit, writes it via the existing
     safe `patch_jarvis_file` tool (backup + syntax check).
  3. Runs the test suite AFTER the change. If tests fail → automatic rollback.
  4. Every change is logged to memory/jarvis_self_improvements.jsonl with reason,
     before/after hashes, and test result — so nothing is silent or irreversible.

Safety:
  * Only inside /Users/malikv/jarvis-assistant (never config/api_keys.json)
  * Only additive / clearly-safe edits — never deletes core guard rails
  * Test-gated: a change that breaks tests is rolled back immediately
  * One file at a time, with a human-readable reason recorded
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from core import self_build
from core.mac_auth import require_admin_for_edit
from core.security_guard import strip_credentials

BASE = Path(__file__).resolve().parent.parent
LOG_PATH = BASE / "memory" / "jarvis_self_improvements.jsonl"
_LOCK = threading.Lock()
_CROSS_LOCK_FILE = BASE / "memory" / "self_improvement.lock"

# Simple, clearly-safe improvement patterns the engine can apply directly.
# Each: (name, regex to find, replacement generator, description)
_SAFE_PATTERNS: list[dict[str, str]] = [
    {
        "name": "add_missing_timeout_to_subprocess",
        "find": r'subprocess\.run\(([^)]*?)\)',
        "desc": "Add a timeout to subprocess.run calls that lack one.",
    },
    {
        "name": "bare_except_to_exception",
        "find": r"except:\n",
        "desc": "Replace bare `except:` with `except Exception:` (safer, doesn't catch KeyboardInterrupt).",
    },
    {
        "name": "print_to_write_log",
        "find": r'print\(f"\[JARVIS\] ([^"]*)"\)',
        "desc": "Route JARVIS print logs through ui.write_log for visibility in HUD.",
    },
]


def _file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except Exception:
        return ""


def _append_log(entry: dict[str, Any]) -> None:
    # Thread lock + cross-process fcntl lock so two JARVIS processes never
    # interleave self-improvement log entries.
    with _LOCK:
        try:
            _CROSS_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
            _fd = os.open(str(_CROSS_LOCK_FILE), os.O_CREAT | os.O_RDWR, 0o644)
            fcntl.flock(_fd, fcntl.LOCK_EX)
        except Exception:
            _fd = None
        try:
            BASE.joinpath("memory").mkdir(parents=True, exist_ok=True)
            tmp = LOG_PATH.with_suffix(".tmp")
            lines: list[str] = []
            if LOG_PATH.is_file():
                try:
                    lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-49:]
                except Exception:
                    lines = []
            lines.append(json.dumps(entry, ensure_ascii=False))
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tmp.replace(LOG_PATH)
        finally:
            if _fd is not None:
                try:
                    fcntl.flock(_fd, fcntl.LOCK_UN)
                    os.close(_fd)
                except Exception:
                    pass


def scan_improvements() -> list[dict[str, str]]:
    """Scan JARVIS source for safe, automatable improvements."""
    findings: list[dict[str, str]] = []
    for py in sorted(BASE.rglob("*.py")):
        if ".venv" in py.parts or "__pycache__" in py.parts or ".git" in py.parts:
            continue
        if any(s in str(py).lower() for s in ("api_keys", "config/api_keys")):
            continue
        try:
            text = py.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        rel = str(py.relative_to(BASE))
        for pat in _SAFE_PATTERNS:
            if re.search(pat["find"], text):
                findings.append({
                    "file": rel,
                    "pattern": pat["name"],
                    "description": pat["desc"],
                })
    return findings[:20]


def describe_scan() -> str:
    findings = scan_improvements()
    if not findings:
        return "No automatable self-improvements found right now."
    lines = [f"Found {len(findings)} automatable improvement(s):"]
    for f in findings:
        lines.append(f"- {f['file']}: {f['description']} ({f['pattern']})")
    return "\n".join(lines)


def apply_one(file_rel: str, pattern: str, reason: str = "") -> str:
    """Apply one safe improvement to one file, then test-gate and roll back on failure.

    Cross-process fcntl lock serialises apply operations so two JARVIS
    processes never edit the same file at the same time.
    """
    target = BASE / file_rel
    if not target.is_file():
        return f"File not found: {file_rel}"
    _check = str(target)
    for bad in ("config/api_keys.json", ".venv", "__pycache__", ".git"):
        if bad in _check.lower():
            return f"Refused: protected path ({file_rel})."

    # Cross-process lock: only one self-improvement apply at a time, machine-wide.
    _lock_fd = None
    try:
        _CROSS_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        _lock_fd = os.open(str(_CROSS_LOCK_FILE), os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(_lock_fd, fcntl.LOCK_EX)
    except Exception:
        _lock_fd = None

    try:
        before_text = target.read_text(encoding="utf-8", errors="replace")
        before_hash = _file_hash(target)

        # Find matching pattern
        pat = next((p for p in _SAFE_PATTERNS if p["name"] == pattern), None)
        if not pat:
            return f"Unknown pattern: {pattern}"

        new_text = re.sub(pat["find"], lambda m: m.group(0), before_text)  # placeholder — real edits below
        # The patterns above are detection-only; real edits are hand-written per pattern
        # to keep them auditable and safe. Auto-apply only the trivial ones.
        if pattern == "bare_except_to_exception":
            new_text = re.sub(r"except:\n", "except Exception:\n", before_text)
        elif pattern == "add_missing_timeout_to_subprocess":
            # Add timeout=30 to subprocess.run( ... ) calls missing a timeout kwarg
            def _add_timeout(m: re.Match[str]) -> str:
                inner = m.group(1)
                if "timeout" in inner:
                    return m.group(0)
                return f"subprocess.run({inner.rstrip()}, timeout=30)"
            new_text = re.sub(r'subprocess\.run\(([^)]*?)\)', _add_timeout, before_text)
        else:
            return f"Pattern '{pattern}' is detection-only for now — apply manually."

        if new_text == before_text:
            return f"No change needed for {file_rel} ({pattern})."

        # Write via safe self_build (backup + syntax check)
        try:
            self_build.write_source(file_rel, new_text, reason=reason or f"self-improvement: {pattern}")
        except Exception as exc:
            return f"Write refused/failed: {exc}"

        # Test-gate: run the test suite
        import subprocess, sys
        result = subprocess.run(
            [str(BASE / ".venv" / "bin" / "python"), "-m", "unittest", "discover", "-s", "tools", "-p", "test_*.py"],
            capture_output=True, text=True, timeout=120,
        )
        tests_ok = ("OK" in result.stdout and "FAILED" not in result.stdout)

        after_hash = _file_hash(target)
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "file": file_rel,
            "pattern": pattern,
            "reason": reason,
            "before_hash": before_hash,
            "after_hash": after_hash,
            "tests_ok": tests_ok,
            "rolled_back": False,
        }

        if not tests_ok:
            # Rollback immediately
            try:
                self_build.write_source(file_rel, before_text, reason=f"rollback: {pattern} broke tests")
                entry["rolled_back"] = True
            except Exception as exc:
                entry["rollback_error"] = str(exc)

        _append_log(entry)
        if entry["rolled_back"]:
            return f"Change to {file_rel} broke tests — automatically rolled back."
        return f"Applied {pattern} to {file_rel} — tests pass. Reason: {reason or '(none)'}"
    finally:
        if _lock_fd is not None:
            try:
                fcntl.flock(_lock_fd, fcntl.LOCK_UN)
                os.close(_lock_fd)
            except Exception:
                pass


def edit_foundational(file_rel: str, content: str, reason: str = "",
                      owner_token: str | None = None) -> str:
    """Edit any foundational file with full owner + macOS admin authorization.

    Unlike apply_one (safe patterns only), this writes arbitrary content to
    foundational files (main.py, core/self_build.py, dashboard/server.py, etc.).
    Requires:
      1. Owner lock enabled and owner_token matching (or lock disabled).
      2. macOS administrator consent (password dialog or sudo -n).
    Then test-gates with the full test suite and auto-rolls back on failure.
    """
    target = BASE / file_rel
    if not target.is_file():
        return f"File not found: {file_rel}"
    _check = str(target)
    for bad in ("config/api_keys.json", ".venv", "__pycache__", ".git"):
        if bad in _check.lower():
            return f"Refused: protected path ({file_rel})."

    # Foundational file check — requires owner + macOS admin consent.
    rel = str(target.relative_to(BASE).as_posix())
    from core.self_build import _FOUNDATIONAL_FILES
    if rel not in _FOUNDATIONAL_FILES:
        return (f"'{file_rel}' is not a foundational file. Use apply_one for "
                f"safe-pattern edits, or add it to _FOUNDATIONAL_FILES in "
                f"core/self_build.py first.")

    # Owner + macOS admin gate
    try:
        require_admin_for_edit(rel, owner_token)
    except PermissionError as exc:
        return str(exc)

    before_text = target.read_text(encoding="utf-8", errors="replace")
    before_hash = _file_hash(target)

    new_text = str(content)
    if new_text == before_text:
        return f"No change needed for {file_rel}."

    # Write via safe self_build (backup + syntax check) — pass the owner token
    # through so the second gate in write_source can verify it as well.
    try:
        result = self_build.write_source(
            file_rel, new_text,
            reason=reason or f"foundational edit: {file_rel}",
            owner_token=owner_token,
        )
    except Exception as exc:
        return f"Write refused/failed: {exc}"
    if isinstance(result, str) and result.startswith((
            "Refused", "Owner authorization required",
            "macOS administrator consent required")):
        return result

    # Test-gate: run the test suite
    import subprocess, sys
    result_tests = subprocess.run(
        [str(BASE / ".venv" / "bin" / "python"), "-m", "unittest", "discover", "-s", "tools", "-p", "test_*.py"],
        capture_output=True, text=True, timeout=120,
    )
    tests_ok = ("OK" in result_tests.stdout and "FAILED" not in result_tests.stdout)

    after_hash = _file_hash(target)
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "file": file_rel,
        "pattern": "edit_foundational",
        "reason": reason,
        "before_hash": before_hash,
        "after_hash": after_hash,
        "tests_ok": tests_ok,
        "rolled_back": False,
    }

    if not tests_ok:
        try:
            self_build.write_source(
                file_rel, before_text,
                reason="rollback: foundational edit broke tests",
                owner_token=owner_token,
            )
            entry["rolled_back"] = True
        except Exception as exc:
            entry["rollback_error"] = str(exc)

    _append_log(entry)
    if entry["rolled_back"]:
        return f"Foundational change to {file_rel} broke tests — automatically rolled back."
    return f"Applied foundational edit to {file_rel} — tests pass. Reason: {reason or '(none)'}"


def recent_changes(limit: int = 8) -> str:
    """Show recent self-improvement history."""
    if not LOG_PATH.is_file():
        return "No self-improvement history yet."
    lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    out = ["Recent self-improvements:"]
    for ln in lines:
        try:
            e = json.loads(ln)
            status = "ROLLED_BACK" if e.get("rolled_back") else ("OK" if e.get("tests_ok") else "?")
            out.append(f"- {e['ts']} | {e['file']} | {e['pattern']} | {status} | {e.get('reason','')}")
        except Exception:
            continue
    return "\n".join(out)


TOOL = {
    "name": "self_improvement",
    "description": (
        "JARVIS's self-improvement engine. Scans its own code for safe, "
        "automatable improvements and applies them with backup + syntax check + "
        "test-gating (auto-rollback if tests fail). Actions: scan (list "
        "opportunities), apply (file + pattern + reason), history (recent "
        "changes), edit_foundational (file + content + reason + owner_token — "
        "requires Owner Lock + macOS admin password). Read-only scan is always safe."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: scan, apply, history, edit_foundational",
            },
            "file": {
                "type": "STRING",
                "description": "Relative file path (for apply / edit_foundational action).",
            },
            "content": {
                "type": "STRING",
                "description": "Full new file content (for edit_foundational action).",
            },
            "pattern": {
                "type": "STRING",
                "description": "Improvement pattern name (for apply action).",
            },
            "reason": {
                "type": "STRING",
                "description": "Why this change is being made.",
            },
            "owner_token": {
                "type": "STRING",
                "description": "Owner key from ~/.jarvis/owner.key (required for edit_foundational when lock is enabled).",
            },
        },
        "required": ["action"],
    },
    "handler": None,  # set below
    "tier": "core",
    "brief": "Self-improvement: scan, apply, edit_foundational, and roll back own code safely",
}


def self_improvement(parameters: dict = None, player=None, **_kw) -> str:
    p = parameters or {}
    act = str(p.get("action", "scan") or "scan").strip().lower()
    try:
        if act == "scan":
            return describe_scan()
        if act == "apply":
            file_rel = str(p.get("file") or "").strip()
            pattern = str(p.get("pattern") or "").strip()
            reason = str(p.get("reason") or "")
            if not file_rel or not pattern:
                return "Give me file and pattern to apply."
            return apply_one(file_rel, pattern, reason)
        if act == "edit_foundational":
            file_rel = str(p.get("file") or "").strip()
            content = str(p.get("content") or "")
            reason = str(p.get("reason") or "")
            owner_token = str(p.get("owner_token") or "") or None
            if not file_rel or not content:
                return "Give me file and content to edit_foundational."
            return edit_foundational(file_rel, content, reason, owner_token)
        if act == "history":
            return recent_changes()
        return "Unknown action. Use scan, apply, or history."
    except Exception as exc:
        return f"Self-improvement failed: {exc}"


TOOL["handler"] = self_improvement
