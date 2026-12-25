"""Terminal / self-build bridge for J.A.R.V.I.S.

Shared engine used by both the `jarvis` CLI (Terminal access even when the desktop
HUD or voice is stuck) and the Gemini Live self-build tools in actions/.

Guard rails are deliberately narrow and explicit:
  * Paths and commands may never touch config/api_keys.json or the other
    assistant workspaces on this Mac.
  * Shell commands run in the JARVIS project root with a timeout and capped output.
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
DANGEROUS_PATTERNS = (
    r"\brm\s+-rf\s+/(\s|$)",
    r"\bsudo\b",
    r"\bmkfs\b",
    r"\bdd\s+if=",
    r"\bshutdown\b",
    r"\bchmod\s+777\s+/",
)


class SafetyError(ValueError):
    """Refused by the terminal/self-build guard rails."""


def _check_text(text: str) -> None:
    low = str(text or "").lower()
    for bad in FORBIDDEN_SUBSTRINGS:
        if bad.lower() in low:
            raise SafetyError(f"Blocked: reference to protected path or secret ({bad}).")
    for pat in DANGEROUS_PATTERNS:
        if re.search(pat, low):
            raise SafetyError(f"Blocked: dangerous command pattern ({pat}).")


def safe_path(rel_or_abs: str, *, must_exist: bool = False) -> Path:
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


def run_cli(command: str, *, timeout: float = 60.0, cwd: str | None = None) -> str:
    """Run a shell/CLI command inside the JARVIS project and return its output."""
    command = str(command or "").strip()
    if not command:
        return "No command given."
    _check_text(command)
    timeout = max(1.0, min(300.0, float(timeout or 60.0)))
    workdir = safe_path(cwd).parent if cwd and Path(cwd).is_file() else (safe_path(cwd) if cwd else ROOT)
    try:
        proc = subprocess.run(
            ["/bin/zsh", "-lc", command],
            cwd=str(workdir),
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )
    except subprocess.TimeoutExpired as e:
        return f"Command timed out after {timeout:g}s: {command}\n" + _cap(
            (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        )
    parts = []
    if proc.stdout:
        parts.append(proc.stdout.rstrip())
    if proc.stderr:
        parts.append("[stderr]\n" + proc.stderr.rstrip())
    parts.append(f"[exit {proc.returncode}]")
    return _cap("\n".join(parts))


def read_source(path: str, *, limit: int = 120000) -> str:
    p = safe_path(path, must_exist=True)
    if p.stat().st_size > limit:
        return f"File is larger than {limit:,} bytes ({p.stat().st_size:,}); read a smaller slice via run_cli_command."
    return p.read_text(encoding="utf-8", errors="replace")


def _syntax_check(path: Path, text: str) -> str | None:
    suffix = path.suffix.lower()
    if suffix == ".py":
        try:
            compile(text, str(path), "exec")
        except SyntaxError as e:
            return f"Python syntax error at line {e.lineno}: {e.msg}"
    elif suffix in (".js", ".mjs", ".cjs"):
        r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        if r.returncode != 0:
            return "JS syntax error: " + (r.stderr or r.stdout).strip()[:1200]
    elif suffix == ".json":
        import json
        try:
            json.loads(text)
        except Exception as e:
            return f"JSON error: {e}"
    return None


def write_source(path: str, content: str, *, reason: str = "") -> str:
    """Write a project file with backup + syntax check; rolls back on bad syntax."""
    p = safe_path(path)
    if not content and content != "":
        return "Refusing empty content."
    text = str(content)
    # Syntax-check before touching the live file.
    err = _syntax_check(p, text)
    if err:
        return f"Refused to write {p.relative_to(ROOT)}: {err}"
    p.parent.mkdir(parents=True, exist_ok=True)
    backup_dir = ROOT / ".jarvis_backups"
    backup_dir.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup = backup_dir / f"{stamp}_{p.name}"
    if p.exists():
        shutil.copy2(p, backup)
    tmp = p.with_name(p.name + ".jarvis_tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)
    # Verify on-disk file too (node --check needs the real path).
    err = _syntax_check(p, text)
    if err:
        if backup.exists():
            shutil.copy2(backup, p)
        tmp.unlink(missing_ok=True)
        return f"Rolled back {p.relative_to(ROOT)} after syntax check failed: {err}"
    return (f"Updated {p.relative_to(ROOT)} ({len(text):,} bytes). "
            f"Backup: {backup.relative_to(ROOT)}" + (f". Reason: {reason}" if reason else ""))


def compile_self() -> str:
    py = sys.executable if Path(sys.executable).exists() else str(ROOT / ".venv/bin/python")
    r = subprocess.run(
        [py, "-m", "compileall", "-q", ".", "-x", r"(\.venv|\.git|\.jarvis_backups)"],
        cwd=str(ROOT), env=_clean_env(), capture_output=True, text=True, timeout=120,
    )
    out = _cap((r.stdout + r.stderr).strip())
    return ("compileall OK" if r.returncode == 0 else f"compileall FAILED ({r.returncode})") + (
        "\n" + out if out else ""
    )


def _port_listeners(port: int = PORT) -> list[int]:
    try:
        r = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=5,
        )
        return [int(x) for x in (r.stdout or "").split() if x.strip().isdigit()]
    except Exception:
        return []


def _port_pid(port: int = PORT) -> int | None:
    for pid in _port_listeners(port):
        try:
            ps = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                                capture_output=True, text=True, timeout=3).stdout
            if "main.py" in ps or "jarvis" in ps.lower():
                return pid
        except Exception:
            continue
    return None


def _port_bindable(port: int = PORT) -> bool:
    """True only when a fresh socket can actually bind the dashboard port."""
    s = socket.socket()
    try:
        # SO_REUSEADDR matches uvicorn: TIME_WAIT from a just-exited process
        # must not look like an occupied dashboard port.
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _wait_port_free(timeout: float = 15.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not _port_listeners() and _port_bindable():
            return True
        time.sleep(0.3)
    return False


def _launch(detach: bool = True) -> int:
    py = str(ROOT / ".venv/bin/python")
    if not Path(py).is_file():
        py = sys.executable
    log = open(LOG_PATH, "wb")
    try:
        p = subprocess.Popen(
            [py, "-u", "main.py"],
            cwd=str(ROOT), env=_clean_env(),
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=detach, close_fds=True,
        )
        return p.pid
    finally:
        log.close()


def restart_self(*, delayed: bool = False) -> str:
    """Restart the JARVIS desktop process cleanly (self-heal when stuck)."""
    old = _port_pid()
    if delayed or old == os.getpid():
        # Detached helper: the calling Gemini Live tool gets to return before
        # this process is terminated.
        script = (
            "sleep 1; "
            f"OLD=$(lsof -nP -iTCP:{PORT} -sTCP:LISTEN -t 2>/dev/null | head -1); "
            '[ -n "$OLD" ] && kill "$OLD" 2>/dev/null; '
            "for i in 1 2 3 4 5 6 7 8 9 10; do "
            f"lsof -nP -iTCP:{PORT} -sTCP:LISTEN >/dev/null 2>&1 || break; sleep 0.5; done; "
            f"cd '{ROOT}' && "
            f"exec '{ROOT / '.venv/bin/python' if (ROOT / '.venv/bin/python').is_file() else sys.executable}' -u main.py"
        )
        subprocess.Popen(["/bin/zsh", "-lc", script], cwd=str(ROOT),
                         env=_clean_env(), stdin=subprocess.DEVNULL,
                         stdout=open(LOG_PATH, "ab"), stderr=subprocess.STDOUT,
                         start_new_session=True, close_fds=True)
        return f"JARVIS restart scheduled (old PID {old or 'none'})."
    # Terminate the current port holder (and the recently tracked JARVIS PID).
    candidates = set(_port_listeners())
    if old:
        candidates.add(old)
    for pid in list(candidates):
        try:
            ps = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                                capture_output=True, text=True, timeout=3).stdout
            if "main.py" not in ps and "jarvis" not in ps.lower():
                candidates.discard(pid)
        except Exception:
            candidates.discard(pid)
    for sig in (15, 9):
        for pid in candidates:
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        if _wait_port_free(4.0):
            break
    # Never start a second copy while the old dashboard socket is still bound.
    if not _wait_port_free():
        return "JARVIS restart aborted: port 8000 is still held by another process."
    pid = _launch()
    return f"JARVIS restarted: old PID {old or 'none'} → new PID {pid} (log: {LOG_PATH})."


def status() -> dict:
    pid = _port_pid()
    s = {"port": PORT, "pid": pid, "log": str(LOG_PATH), "root": str(ROOT)}
    try:
        import urllib.request, json
        tok = json.loads(urllib.request.urlopen(
            f"http://127.0.0.1:{PORT}/api/local-session", timeout=2).read())["token"]
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}/api/hud-state",
            headers={"Authorization": "Bearer " + tok})
        s["hud"] = json.loads(urllib.request.urlopen(req, timeout=2).read())
    except Exception as e:
        s["hud_error"] = str(e)
    return s
