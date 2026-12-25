"""Terminal / self-build bridge for J.A.R.V.I.S.

Shared engine used by both the `jarvis` CLI (Terminal access even when the desktop
HUD or voice is stuck) and the Gemini Live self-build tools in actions/.

Cross-platform across macOS, Windows, and Linux:
  * Paths and commands may never touch config/api_keys.json or protected workspaces.
  * Shell commands map to recognized, explicitly defined tools and structure.
  * Works even on Windows/Linux machines without `/bin/ls` or `lsof`.
  * Source edits are backed up, syntax-checked, and locked across processes.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from core.child_log import logged_output
from core.file_lock import file_lock
from core.security_guard import is_sensitive_path

ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = Path(tempfile.gettempdir()) / "jarvis-start.log"
PORT = 8000
MAX_OUTPUT = 14000
_OS = platform.system()

FORBIDDEN_NAMES = (
    "api_keys.json",
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "id_rsa",
    "id_rsa.pub",
    "id_ed25519",
    "id_ed25519.pub",
    "id_dsa",
    "id_ecdsa",
    "owner.key",
    "admin.token",
    "settings.key",
    "owner_token.cache",
    "google-services.json",
    "personal_server_history.json",
)
FORBIDDEN_SUBSTRINGS = (
    "jarvis-workspace/mark-lviii",
    "jarvis-workspace\\mark-lviii",
    "/Users/malikv/STARK",
    "/Users/malikv/starrk-assistant",
    "config/api_keys.json",
    "config\\api_keys.json",
    "api_keys.json",
    "config/certs",
    "config\\certs",
    "config/whatsapp_web",
    "config\\whatsapp_web",
    "/.ssh/",
    "\\.ssh\\",
)

# Foundational files that require owner authorization + OS admin consent
# before JARVIS may edit them.
_FOUNDATIONAL_FILES = frozenset({
    "main.py",
    "core/self_build.py",
    "core/self_improvement.py",
    "core/owner_auth.py",
    "core/owner_lock.py",
    "core/mac_auth.py",
    "core/secretstore.py",
    "core/oskey.py",
    "core/security_guard.py",
    "core/confirm.py",
    "core/cloud.py",
    "core/pty_bridge.py",
    "core/action_loader.py",
    "core/plugin_loader.py",
    "plugins/security_guard.py",
    "memory/config_manager.py",
    "personal_server/server.py",
    "dashboard/server.py",
    "gui/window.py",
    "ui.py",
    ".github/workflows/ci.yml",
})

# Constrained capability mapping to prevent model injection
TOOL_MAP = {
    "git": shutil.which("git") or "/usr/bin/git",
    "ls": shutil.which("ls") or "/bin/ls",
    "cat": shutil.which("cat") or "/bin/cat",
    "mkdir": shutil.which("mkdir") or "/bin/mkdir",
    "rm": shutil.which("rm") or "/bin/rm",
    "open": shutil.which("open") or shutil.which("xdg-open") or "explorer",
    "grep": shutil.which("grep") or "/usr/bin/grep",
    "ps": shutil.which("ps") or "/bin/ps",
}


class SafetyError(ValueError):
    """Refused by the terminal/self-build guard rails."""


def _check_text(text: str) -> None:
    low = str(text or "").lower()
    for bad in FORBIDDEN_SUBSTRINGS:
        if bad.lower() in low:
            raise SafetyError(f"Blocked: reference to protected path or secret ({bad}).")

    DANGEROUS_PATTERNS = (
        r"\bsudo\b",
        r"\bmkfs\b",
        r"\bdd\s+if=",
        r"\bshutdown\b",
        r"\brm\s+-rf\s+/",
        r"\bchmod\s+(?:-R\s+)?777\b",
        r"\b(?:curl|wget)\b[^|;\n]*\|\s*(?:ba)?sh\b",
        r"\bpowershell(?:\.exe)?\b[^\n]*-(?:e|en|enc|encodedcommand)\b",
        r">\s*/dev/(?:sd|nvme|disk|mem|kmem)",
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
    if is_sensitive_path(target):
        raise SafetyError(f"Blocked: protected sensitive file '{target.name}'.")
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
        if (
            up.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_CREDENTIALS", "_KEY"))
            or up in ("GOOGLE_APPLICATION_CREDENTIALS", "PERSONAL_SERVER_KEY", "DATABASE_URL")
        ):
            env.pop(k, None)
    return env


def _cap(text: str) -> str:
    text = text or ""
    if len(text) <= MAX_OUTPUT:
        return text
    half = MAX_OUTPUT // 2
    return text[:half] + f"\n… [{len(text) - MAX_OUTPUT:,} chars truncated] …\n" + text[-half:]


def _resolve_tool(tool: str) -> str | None:
    """Resolve a constrained tool binary dynamically across Windows, macOS, and Linux."""
    if tool == "open":
        if _OS == "Darwin":
            return shutil.which("open") or ("/usr/bin/open" if Path("/usr/bin/open").exists() else None)
        if _OS == "Linux":
            return shutil.which("xdg-open")
        return None  # Windows uses os.startfile or explorer builtin
    candidate = shutil.which(tool) or TOOL_MAP.get(tool)
    if candidate and Path(candidate).exists():
        return str(candidate)
    return None


def _run_python_builtin_tool(tool: str, args: list[str], workdir: Path) -> str | None:
    """Portable pure-Python fallback for basic read/fs tools when Unix binaries lack on Windows."""
    non_flags = [a for a in args if not a.startswith("-")]
    if tool == "ls":
        target = safe_path(str(workdir / non_flags[0])) if non_flags else workdir
        if target.is_file():
            return target.name
        if not target.is_dir():
            return f"ls: cannot access '{target}': No such file or directory"
        entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
        return "\n".join(entries) if entries else "(empty)"

    if tool == "cat":
        if not non_flags:
            return "cat: missing file argument"
        out_parts = []
        for item in non_flags:
            p = safe_path(str(workdir / item), must_exist=True)
            out_parts.append(p.read_text(encoding="utf-8", errors="replace"))
        return _cap("\n".join(out_parts))

    if tool == "mkdir":
        if not non_flags:
            return "mkdir: missing directory argument"
        for item in non_flags:
            p = safe_path(str(workdir / item))
            p.mkdir(parents=True, exist_ok=True)
        return "(exit 0)"

    if tool == "rm":
        if not non_flags:
            return "rm: missing target argument"
        recursive = any("r" in a.lower() for a in args if a.startswith("-"))
        for item in non_flags:
            p = safe_path(str(workdir / item))
            if p == ROOT:
                raise SafetyError("Blocked: cannot remove project root.")
            if p.is_dir():
                if not recursive:
                    return f"rm: cannot remove '{item}': Is a directory"
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
        return "(exit 0)"

    if tool == "grep":
        if len(non_flags) < 2:
            return "grep: usage requires pattern and path"
        pat = re.compile(non_flags[0])
        hits: list[str] = []
        for raw_target in non_flags[1:]:
            p = safe_path(str(workdir / raw_target))
            files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()][:200]
            for f in files:
                try:
                    for idx, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        if pat.search(line):
                            hits.append(f"{f.relative_to(ROOT)}:{idx}:{line}")
                            if len(hits) >= 200:
                                return _cap("\n".join(hits))
                except Exception:
                    continue
        return "\n".join(hits) if hits else "(no matches)"

    if tool == "ps":
        try:
            import psutil
            lines = [f"{p.pid:>6}  {p.name()}" for p in list(psutil.process_iter(["pid", "name"]))[:80]]
            return "\n".join(lines)
        except Exception as exc:
            return f"ps failed: {exc}"

    if tool == "open" and _OS == "Windows":
        if non_flags:
            raw_t = non_flags[0].strip()
            if raw_t.lower().startswith(("http://", "https://")):
                os.startfile(raw_t)  # type: ignore[attr-defined]  # noqa: S606
                return f"Opened {raw_t}"
            target = str(safe_path(str(workdir / raw_t)))
        else:
            target = str(workdir)
        os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606
        return f"Opened {target}"

    return None


_SAFE_GIT_SUBCOMMANDS = frozenset({
    "status", "log", "diff", "branch", "show", "rev-parse", "ls-files", "shortlog",
})
_BLOCKED_GIT_FLAGS = (
    "-c", "--config", "--exec-path", "--upload-pack", "--receive-pack",
    "--git-dir", "--work-tree", "--no-index", "--ext-diff", "--output",
)


def _validate_tool_args(tool: str, args: list[str], workdir: Path) -> list[str]:
    """Validate path and flag arguments so native OS binaries cannot bypass safe_path."""
    safe_args: list[str] = []
    for arg in (args or []):
        s = str(arg)
        _check_text(s)
        safe_args.append(s)

    if tool == "git":
        first_non_flag = next((a for a in safe_args if not a.startswith("-")), "")
        if first_non_flag.lower() not in _SAFE_GIT_SUBCOMMANDS:
            raise SafetyError(
                f"Git subcommand '{first_non_flag or '(none)'}' refused; "
                f"only read-only inspection is allowed ({', '.join(sorted(_SAFE_GIT_SUBCOMMANDS))})."
            )
        for a in safe_args:
            low = a.lower()
            for bad_flag in _BLOCKED_GIT_FLAGS:
                if low == bad_flag or low.startswith(bad_flag + "="):
                    raise SafetyError(f"Blocked unsafe git flag '{a}'.")
        return safe_args

    non_flags = [a for a in safe_args if not a.startswith("-")]
    if tool in ("cat", "ls", "mkdir", "rm"):
        for item in non_flags:
            p = safe_path(str(workdir / item), must_exist=(tool == "cat"))
            if tool == "rm" and p == ROOT:
                raise SafetyError("Blocked: cannot remove project root.")
    elif tool == "grep":
        # Non-flag[0] is the regex pattern; remaining non-flags are paths.
        for item in non_flags[1:]:
            safe_path(str(workdir / item))
    elif tool == "open":
        for item in non_flags:
            if item.lower().startswith(("http://", "https://")):
                continue
            safe_path(str(workdir / item))

    return safe_args


def run_cli_constrained(tool: str, args: list[str], *, timeout: float = 60.0, cwd: str | None = None) -> str:
    """Run a structurally constrained command within the project root."""
    tool = str(tool or "").strip()
    if tool not in TOOL_MAP:
        raise SafetyError(f"Tool Refused: '{tool}' is not recognized.")

    timeout = max(1.0, min(300.0, float(timeout or 60.0)))
    workdir = safe_path(cwd) if cwd else ROOT
    safe_args = _validate_tool_args(tool, args, workdir)

    exec_path = _resolve_tool(tool)
    if exec_path is None:
        builtin_out = _run_python_builtin_tool(tool, safe_args, workdir)
        if builtin_out is not None:
            return builtin_out
        return f"Execution failing: '{tool}' is not installed on this {_OS} system."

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
        builtin_out = _run_python_builtin_tool(tool, safe_args, workdir)
        if builtin_out is not None:
            return builtin_out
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
        node = shutil.which("node")
        if node:
            r = subprocess.run([node, "--check", str(path)],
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
    """Write a project file with backup + syntax check; rolls back on bad syntax."""
    from core.mac_auth import require_admin_for_edit
    from core.owner_auth import is_locked

    p = safe_path(path)
    rel = p.relative_to(ROOT).as_posix()

    if rel in _FOUNDATIONAL_FILES:
        token = (owner_token or "").strip()
        try:
            require_admin_for_edit(rel, token or None)
        except PermissionError as exc:
            return str(exc)

    text = str(content)
    err = _syntax_check(p, text)
    if err:
        return f"Refused to write {p.relative_to(ROOT)}: {err}"

    lock_file = p.parent / (".write_lock_" + p.name + ".lock")
    with file_lock(lock_file):
        backup_dir = ROOT / ".jarvis_backups"
        backup_dir.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup = backup_dir / f"{stamp}_{p.name}"
        if p.exists():
            shutil.copy2(p, backup)
        tmp = p.with_name(p.name + ".jarvis_tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
        err = _syntax_check(p, text)
        if err:
            if backup.exists():
                shutil.copy2(backup, p)
            tmp.unlink(missing_ok=True)
            return f"Rolled back {p.relative_to(ROOT)} after syntax check failed: {err}"
        return (f"Updated {p.relative_to(ROOT)} ({len(text):,} bytes). "
                f"Backup: {backup.relative_to(ROOT)}" + (f". Reason: {reason}" if reason else ""))


def _python_exe() -> str:
    """Resolve the active Python interpreter cross-platform."""
    if sys.executable and Path(sys.executable).exists():
        return sys.executable
    for rel in (".venv/Scripts/python.exe", ".venv/bin/python", "venv/Scripts/python.exe", "venv/bin/python"):
        cand = ROOT / rel
        if cand.exists():
            return str(cand)
    return "python"


def compile_self() -> str:
    """Run compileall over the project (excluding venv, git, backups)."""
    py = _python_exe()
    r = subprocess.run(
        [py, "-m", "compileall", "-q", ".", "-x", r"(\.venv|\.git|\.jarvis_backups)"],
        cwd=str(ROOT), env=_clean_env(), capture_output=True, text=True, timeout=120,
    )
    out = _cap((r.stdout + r.stderr).strip())
    return ("compileall OK" if r.returncode == 0 else f"compileall FAILED ({r.returncode})") + (
        "\n" + out if out else ""
    )


def run_cli(command: str, timeout: str = "60") -> str:
    """Parse a simple command string into tool + args and delegate to run_cli_constrained."""
    if not command or not command.strip():
        return "Error: Empty command"
    parts = command.strip().split()
    return run_cli_constrained(parts[0], parts[1:], timeout=float(timeout))


def _find_listening_pid(port: int) -> int | None:
    """Find PID listening on `port` across macOS, Linux, and Windows."""
    try:
        import psutil
        for conn in psutil.net_connections(kind="inet"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == port:
                if conn.pid:
                    return int(conn.pid)
    except Exception:
        pass

    if _OS == "Windows":
        try:
            r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=5)
            for line in (r.stdout or "").splitlines():
                if f":{port} " in line and "LISTENING" in line.upper():
                    toks = line.split()
                    if toks and toks[-1].isdigit():
                        return int(toks[-1])
        except Exception:
            pass
    elif shutil.which("lsof"):
        try:
            r = subprocess.run(
                ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
                capture_output=True, text=True, timeout=5,
            )
            pids = [int(x) for x in (r.stdout or "").split() if x.strip().isdigit()]
            if pids:
                return pids[0]
        except Exception:
            pass
    return None


def status() -> dict:
    """Return cross-platform status dict for `jarvis status` / `jarvis doctor`."""
    pid = _find_listening_pid(PORT)
    hud = None
    hud_error = ""
    # Always probe local HTTP endpoint — works even when OS PID lookup lacks permissions.
    try:
        import json as _json
        import urllib.request as _ur
        with _ur.urlopen(f"http://127.0.0.1:{PORT}/api/hud-state", timeout=2) as r:
            data = _json.loads(r.read().decode("utf-8"))
        if isinstance(data, dict) and data:
            hud = data
            if pid is None:
                pid = os.getpid() if data else None
        else:
            hud_error = "empty"
    except Exception as e:
        hud_error = "not running" if not pid else type(e).__name__

    return {
        "root": str(ROOT),
        "port": PORT,
        "pid": pid,
        "log": str(LOG_PATH),
        "hud": hud,
        "hud_error": hud_error,
    }


def restart_self(*, delayed: bool = False) -> str:
    """Restart JARVIS desktop (`main.py`) cleanly on macOS, Windows, and Linux."""
    py = _python_exe()
    main_script = str(ROOT / "main.py")

    def _spawn():
        if delayed:
            time.sleep(0.8)
        old_pid = _find_listening_pid(PORT)
        if old_pid and old_pid != os.getpid():
            try:
                import psutil
                psutil.Process(old_pid).terminate()
                time.sleep(0.5)
            except Exception:
                pass
        with logged_output("restart_self") as out:
            kwargs: dict = {
                "cwd": str(ROOT),
                "env": _clean_env(),
                **out,
            }
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
                kwargs["creationflags"] = flags
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen([py, main_script], **kwargs)

    if delayed:
        threading.Thread(target=_spawn, name="jarvis-restart", daemon=True).start()
        return "Scheduled JARVIS restart."
    _spawn()
    return f"Restarted JARVIS ({_OS})."
