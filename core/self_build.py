"""Terminal / self-build bridge for J.A.R.V.I.S.

Shared engine used by both the `jarvis` CLI (Terminal access even when the desktop
HUD or voice is stuck) and the Gemini Live self-build tools in actions/.

Guard rails are now stricter:
  * Paths and commands may never touch config/api_keys.json or the other
    assistant workspaces on this Mac.
  * Shell commands must map to recognized, explicitly defined tools and structure.
  * Generic shell execution is severely restricted to mitigate text-based injection.
  * Source edits are backed up and syntax-checked before replacing the file.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = Path("/tmp/jarvis-start.log")
PORT = 8000
MAX_OUTPUT = 14000

FORBIDDEN_NAMES = ("api_keys.json", ".env", "id_rsa", "id_ed25519")
FORBIDDEN_SUBSTRINGS = (
    "jarvis-workspace/mark-lviii",
    "jarvis-workspace\\mark-lviii",
    "/Users/malikv/STARK",
    "/Users/malikv/starrk-assistant",
    "config/api_keys.json",
    "api_keys.json",
)

# Foundational files that require macOS administrator consent + owner
# authorization before JARVIS may edit them.
_FOUNDATIONAL_FILES = frozenset({
    "main.py",
    "core/self_build.py",
    "core/self_improvement.py",
    "core/owner_auth.py",
    "core/mac_auth.py",
    "dashboard/server.py",
    "gui/window.py",
    "ui.py",
})

# Constrained capability mapping to prevent model injection
# Map logical 'tool' names to explicit binary paths and structured arguments
TOOL_MAP = {
    "git": "/usr/bin/git",
    "ls": "/bin/ls",
    "cat": "/bin/cat",
    "mkdir": "/bin/mkdir",
    "rm": "/bin/rm",   # Strictest care required
    "open": "/usr/bin/open", # Strictest care required
    "grep": "/usr/bin/grep",
    "ps": "/bin/ps",   # Read-only process listing
}

class SafetyError(ValueError):
    """Refused by the terminal/self-build guard rails."""

def _check_text(text: str) -> None:
    # Stricter checks on strings that might appear in args (though structural is better)
    low = str(text or "").lower()
    for bad in FORBIDDEN_SUBSTRINGS:
        if bad.lower() in low:
            raise SafetyError(f"Blocked: reference to protected path or secret ({bad}).")
    
    # Still use dangerous patterns as a final safety check, but rely on structure
    DANGEROUS_PATTERNS = (
        r"\bsudo\b",
        r"\bmkfs\b",
        r"\bdd\s+if=",
        r"\bshutdown\b",
        r"\brm\s+-rf\s+/",
    )
    for pat in DANGEROUS_PATTERNS:
        if re.search(pat, low):
            raise SafetyError(f"Blocked: dangerous command pattern ({pat}).")


def safe_path(rel_or_abs: str, *, must_exist: bool = False, allow_root_write: bool = False) -> Path:
    """Resolve a path inside the JARVIS project, refusing secrets and escapes."""
    _check_text(rel_or_abs)
    raw = Path(str(rel_or_abs or "")).expanduser()
    target = (raw if raw.is_absolute() else ROOT / raw).resolve()
    if FORBIDDEN_NAMES and target.name.lower() in FORBIDDEN_NAMES:
        raise SafetyError(f"Blocked: protected file name '{target.name}'.")
    for bad in FORBIDDEN_SUBSTRINGS:
        if bad.lower() in str(target).lower():
            raise SafetyError(f"Blocked: protected path '{bad}'.")
    try:
        target.relative_to(ROOT)
    except ValueError as exc:
        # Refuse writing outside root, unless explicitly allowed and not secret
        raise SafetyError(f"Path must stay inside {ROOT}: {target}") from exc
    if must_exist and not target.is_file():
        raise FileNotFoundError(f"No such file: {target.relative_to(ROOT)}")
    return target


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env["JARVIS_SELF_BUILD"] = "1"
    for k in list(env):
        up = k.upper()
        if up.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")):
            env.pop(k, None)
    return env


def _cap(text: str) -> str:
    text = text or ""
    if len(text) <= MAX_OUTPUT:
        return text
    half = MAX_OUTPUT // 2
    return text[:half] + f"\n… [{len(text) - MAX_OUTPUT:,} chars truncated] …\n" + text[-half:]


def run_cli_constrained(tool: str, args: list[str], *, timeout: float = 60.0, cwd: str | None = None) -> str:
    """Run a structurally constrained command within the project root."""
    tool = str(tool or "").strip()
    if tool not in TOOL_MAP:
        raise SafetyError(f"Tool Refused: '{tool}' is not recognized.")

    # Validate arguments against secrets/protected paths
    safe_args = []
    for arg in (args or []):
        _check_text(arg)
        safe_args.append(arg)

    # Resolve executable path and working directory
    exec_path = TOOL_MAP[tool]
    timeout = max(1.0, min(300.0, float(timeout or 60.0)))
    workdir = safe_path(cwd) if cwd else ROOT

    # Execute structurally (no model text directly interpreted as shell)
    cmd_list = [exec_path] + safe_args
    try:
        proc = subprocess.run(
            cmd_list,
            cwd=str(workdir),
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )
    except subprocess.TimeoutExpired as e:
        return f"Command timed out after {timeout:g}s: {' '.join(cmd_list)}\n" + _cap(
            (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        )
    except OSError as e:
         return f"Execution failing for {' '.join(cmd_list)}: {e}"

    parts = []
    if proc.stdout:
        parts.append(proc.stdout.rstrip())
    if proc.stderr:
        parts.append("--- STDERR ---")
        parts.append(proc.stderr.rstrip())
    if not parts:
        parts.append(f"(exit {proc.returncode})")
    
    return _cap("\n".join(parts))


def read_source(path: str, *, limit: int = 120000) -> str:
    """Read a project file safely (size-capped, secrets-refused)."""
    p = safe_path(path, must_exist=True)
    if p.stat().st_size > limit:
        return f"File is larger than {limit:,} bytes ({p.stat().st_size:,}); read a smaller slice via run_cli_command."
    return p.read_text(encoding="utf-8", errors="replace")


def _syntax_check(path: Path, text: str) -> str | None:
    """Return a syntax error string, or None if the text parses cleanly."""
    suffix = path.suffix.lower()
    if suffix == ".py":
        try:
            compile(text, str(path), "exec")
        except SyntaxError as e:
            return f"Python syntax error at line {e.lineno}: {e.msg}"
    elif suffix in (".js", ".mjs", ".cjs"):
        r = subprocess.run(["node", "--check", str(path)],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return "JS syntax error: " + (r.stderr or r.stdout).strip()[:1200]
    elif suffix == ".json":
        import json as _json
        try:
            _json.loads(text)
        except Exception as e:
            return f"JSON error: {e}"
    return None


def write_source(path: str, content: str, *, reason: str = "",
                 owner_token: str | None = None) -> str:
    """Write a project file with backup + syntax check; rolls back on bad syntax.

    Cross-process fcntl lock serialises writes so two JARVIS processes never
    overwrite the same file at the same time.

    Foundational files (see _FOUNDATIONAL_FILES) additionally require owner
    authorization and macOS administrator consent (password dialog or sudo -n)
    before they may be edited. `owner_token` may be passed explicitly (from
    self_improvement.edit_foundational); otherwise ~/.jarvis/owner_token.cache
    is consulted when the owner lock is enabled.
    """
    import fcntl as _fcntl
    from core.mac_auth import require_admin_for_edit
    from core.owner_auth import is_locked

    p = safe_path(path)
    rel = p.relative_to(ROOT).as_posix()

    # Foundational files need owner token + macOS admin consent.
    if rel in _FOUNDATIONAL_FILES:
        token = (owner_token or "").strip()
        if not token and is_locked():
            token_cache = Path.home() / ".jarvis" / "owner_token.cache"
            if token_cache.is_file():
                try:
                    token = token_cache.read_text(encoding="utf-8").strip()
                except Exception:
                    token = ""
        try:
            require_admin_for_edit(rel, token or None)
        except PermissionError as exc:
            return str(exc)

    text = str(content)
    # Syntax-check before touching the live file.
    err = _syntax_check(p, text)
    if err:
        return f"Refused to write {p.relative_to(ROOT)}: {err}"

    # Cross-process lock on the target file's directory.
    _lock_fd = None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        _lf = p.parent / (".write_lock_" + p.name + ".lock")
        _lock_fd = os.open(str(_lf), os.O_CREAT | os.O_RDWR, 0o644)
        _fcntl.flock(_lock_fd, _fcntl.LOCK_EX)
    except Exception:
        _lock_fd = None

    try:
        backup_dir = ROOT / ".jarvis_backups"
        backup_dir.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup = backup_dir / f"{stamp}_{p.name}"
        if p.exists():
            shutil.copy2(p, backup)
        tmp = p.with_name(p.name + ".jarvis_tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
        # Verify on-disk file too.
        err = _syntax_check(p, text)
        if err:
            if backup.exists():
                shutil.copy2(backup, p)
            tmp.unlink(missing_ok=True)
            return f"Rolled back {p.relative_to(ROOT)} after syntax check failed: {err}"
        return (f"Updated {p.relative_to(ROOT)} ({len(text):,} bytes). "
                f"Backup: {backup.relative_to(ROOT)}" + (f". Reason: {reason}" if reason else ""))
    finally:
        if _lock_fd is not None:
            try:
                _fcntl.flock(_lock_fd, _fcntl.LOCK_UN)
                os.close(_lock_fd)
            except Exception:
                pass


def compile_self() -> str:
    """Run compileall over the project (excluding venv, git, backups)."""
    py = sys.executable if Path(sys.executable).exists() else str(ROOT / ".venv/bin/python")
    r = subprocess.run(
        [py, "-m", "compileall", "-q", ".", "-x", r"(\.venv|\.git|\.jarvis_backups)"],
        cwd=str(ROOT), env=_clean_env(), capture_output=True, text=True, timeout=120,
    )
    out = _cap((r.stdout + r.stderr).strip())
    return ("compileall OK" if r.returncode == 0 else f"compileall FAILED ({r.returncode})") + (
        "\n" + out if out else ""
    )


def run_cli(command: str, timeout: str = "60") -> str:
    """Legacy/convenience wrapper to parse a command string and run it constrained.

    Splits a raw command string into tool + args and delegates to
    run_cli_constrained so the jarvis_cli.py terminal interface keeps working.
    """
    if not command or not command.strip():
        return "Error: Empty command"
    parts = command.strip().split()
    tool = parts[0]
    args = parts[1:]
    return run_cli_constrained(tool, args, timeout=float(timeout))


def status() -> dict:
    """Return a status dict for jarvis_cli.py status command.

    Checks whether the dashboard port is in use to determine if JARVIS is
    running, and attempts to find the owning PID via lsof if available.
    """
    import socket as _socket
    import subprocess as _subprocess

    pid = None
    try:
        r = _subprocess.run(
            ["lsof", "-nP", f"-iTCP:{PORT}", "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=5,
        )
        pids = [int(x) for x in (r.stdout or "").split() if x.strip().isdigit()]
        pid = pids[0] if pids else None
    except Exception:
        pid = None

    hud = None
    hud_error = ""
    if pid:
        try:
            import json as _json
            import urllib.request as _ur
            with _ur.urlopen(f"http://127.0.0.1:{PORT}/api/hud-state", timeout=2) as r:
                data = _json.loads(r.read().decode("utf-8"))
            if isinstance(data, dict) and data:
                hud = data
            else:
                hud_error = "empty"
        except Exception as e:
            hud_error = type(e).__name__
    else:
        hud_error = "not running"

    return {
        "root": str(ROOT),
        "port": PORT,
        "pid": pid,
        "log": str(LOG_PATH),
        "hud": hud,
        "hud_error": hud_error,
    }
