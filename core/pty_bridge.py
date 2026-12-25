"""Interactive PTY sessions and the JARVIS <-> CLI agent bridge.

Works across macOS, Linux, and Windows:
  * POSIX (macOS / Linux): real pseudo-terminal via `pty.openpty()` using the
    system shell (`$SHELL`, zsh, bash, or sh).
  * Windows: interactive piped session (`powershell.exe` / `pwsh` / `cmd.exe`)
    with `CREATE_NEW_PROCESS_GROUP` and non-blocking stream pumping.

All input goes through `core.self_build` guard rails: protected secrets and
protected assistant workspaces stay blocked even in an interactive session.
"""
from __future__ import annotations

import os
import shutil
import signal
import struct
import subprocess
import threading
import time
import uuid
from pathlib import Path

from core import self_build
from core.security_guard import is_sensitive_path

if os.name == "posix":
    import fcntl
    import pty
    import select
    import termios
else:  # pragma: no cover — Windows runtime path
    fcntl = None
    pty = None
    select = None
    termios = None

ROOT = self_build.ROOT
MAX_BUFFER = 200_000


def _pick_shell_argv(command: str) -> list[str]:
    """Select the native interactive shell command for macOS, Linux, or Windows."""
    if os.name == "nt":
        ps = shutil.which("pwsh") or shutil.which("powershell") or "cmd.exe"
        if Path(ps).stem.lower() in ("pwsh", "powershell"):
            if command:
                return [ps, "-NoLogo", "-NoProfile", "-Command", command]
            return [ps, "-NoLogo", "-NoProfile"]
        return [ps, "/C", command] if command else [ps]

    env_shell = (os.environ.get("SHELL") or "").strip()
    candidates = [
        env_shell if env_shell and Path(env_shell).is_file() else "",
        shutil.which("zsh") or "",
        shutil.which("bash") or "",
        "/bin/bash",
        "/bin/sh",
    ]
    shell = next((c for c in candidates if c and Path(c).exists()), "/bin/sh")
    return [shell, "-lc", command] if command else [shell, "-l"]


class PtySession:
    """One live shell process with a capped output ring buffer (POSIX PTY or Windows pipe)."""

    def __init__(self, command: str = "", *, cwd: str | None = None,
                 cols: int = 100, rows: int = 30, on_output=None):
        self_build._check_text(command)
        self.id = uuid.uuid4().hex[:10]
        self.command = str(command or "").strip()
        self._on_output = on_output
        self._buf = ""
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._master: int | None = None

        if cwd:
            self_build._check_text(str(cwd))
            workdir = Path(str(cwd)).expanduser().resolve()
            if is_sensitive_path(workdir) or "/.ssh" in workdir.as_posix().lower():
                raise self_build.SafetyError(f"Blocked: cannot start terminal inside sensitive directory '{workdir}'.")
            if workdir.is_file():
                workdir = workdir.parent
            if not workdir.is_dir():
                workdir = Path.home()
        else:
            workdir = Path.home()

        argv = _pick_shell_argv(self.command)
        if os.name == "posix" and pty is not None:
            master, slave = pty.openpty()
            self._resize_fd(slave, max(20, min(300, rows)), max(40, min(400, cols)))
            try:
                self.proc = subprocess.Popen(
                    argv,
                    cwd=str(workdir),
                    env=self_build._clean_env(),
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    start_new_session=True,
                    close_fds=True,
                )
            finally:
                os.close(slave)
            self._master = master
        else:  # pragma: no cover — Windows piped interactive session
            creation = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            self.proc = subprocess.Popen(
                argv,
                cwd=str(workdir),
                env=self_build._clean_env(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=creation,
            )

        self._reader = threading.Thread(target=self._pump, name=f"pty-{self.id}", daemon=True)
        self._reader.start()

    @staticmethod
    def _resize_fd(fd: int, rows: int, cols: int) -> None:
        if os.name != "posix" or fcntl is None or termios is None:
            return
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def _emit_chunk(self, text: str) -> None:
        with self._lock:
            self._buf = (self._buf + text)[-MAX_BUFFER:]
        if self._on_output:
            try:
                self._on_output(self.id, text)
            except Exception:
                pass

    def _pump(self) -> None:
        while not self._closed.is_set():
            try:
                if self._master is not None and select is not None:
                    ready, _, _ = select.select([self._master], [], [], 0.25)
                    if not ready:
                        continue
                    chunk = os.read(self._master, 8192)
                else:
                    if not self.proc.stdout:
                        break
                    chunk = self.proc.stdout.read1(4096) if hasattr(self.proc.stdout, "read1") else self.proc.stdout.read(256)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            self._emit_chunk(chunk.decode("utf-8", errors="replace"))

        alive = self.proc.poll() is None
        if not alive:
            self._emit_chunk("\r\n[session exited]\r\n")

    def write(self, data: str) -> None:
        if self.proc.poll() is not None:
            raise RuntimeError("Session has already exited.")
        self_build._check_text(data)
        raw = str(data).encode("utf-8", errors="replace")
        with self._lock:
            if self._master is not None:
                os.write(self._master, raw)
            elif self.proc.stdin is not None:
                self.proc.stdin.write(raw)
                self.proc.stdin.flush()

    def resize(self, rows: int, cols: int) -> None:
        if self._master is not None:
            self._resize_fd(self._master, max(20, min(300, int(rows))), max(40, min(400, int(cols))))

    def snapshot(self, offset: int = 0) -> dict:
        with self._lock:
            text = self._buf
        off = max(0, min(int(offset or 0), len(text)))
        return {
            "session_id": self.id,
            "command": self.command,
            "output": text[off:],
            "offset": len(text),
            "alive": self.proc.poll() is None,
        }

    def stop(self) -> None:
        self._closed.set()
        if os.name == "posix":
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
        else:  # pragma: no cover
            try:
                self.proc.terminate()
            except Exception:
                pass

        try:
            self.proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            if os.name == "posix" and hasattr(signal, "SIGKILL"):
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
            else:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            try:
                self.proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass

        if self._master is not None:
            try:
                os.close(self._master)
            except OSError:
                pass
        else:
            for stream in (self.proc.stdin, self.proc.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        self._reader.join(timeout=2.0)


class PTYManager:
    """Process-wide registry of live terminal sessions."""

    def __init__(self):
        self._sessions: dict[str, PtySession] = {}
        self._lock = threading.Lock()

    def start(self, command: str = "", *, cwd: str | None = None,
              cols: int = 100, rows: int = 30, on_output=None) -> dict:
        sess = PtySession(command, cwd=cwd, cols=cols, rows=rows, on_output=on_output)
        with self._lock:
            self._sessions[sess.id] = sess
        return {"ok": True, **sess.snapshot()}

    def get(self, session_id: str) -> PtySession | None:
        with self._lock:
            return self._sessions.get(str(session_id or ""))

    def write(self, session_id: str, data: str) -> dict:
        sess = self.get(session_id)
        if not sess:
            return {"ok": False, "error": "No such PTY session."}
        try:
            sess.write(data)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def resize(self, session_id: str, rows: int, cols: int) -> dict:
        sess = self.get(session_id)
        if not sess:
            return {"ok": False, "error": "No such PTY session."}
        sess.resize(rows, cols)
        return {"ok": True}

    def snapshot(self, session_id: str, offset: int = 0) -> dict:
        sess = self.get(session_id)
        if not sess:
            return {"ok": False, "error": "No such PTY session."}
        return {"ok": True, **sess.snapshot(offset)}

    def stop(self, session_id: str) -> dict:
        with self._lock:
            sess = self._sessions.pop(str(session_id or ""), None)
        if not sess:
            return {"ok": False, "error": "No such PTY session."}
        sess.stop()
        return {"ok": True}

    def list(self) -> list[dict]:
        with self._lock:
            items = list(self._sessions.values())
        return [{"id": s.id, "command": s.command, "alive": s.proc.poll() is None}
                for s in items]


MANAGER = PTYManager()


def run_mac_cli(tool: str, args: list[str] | None = None, *, cwd: str | None = None,
                timeout: float = 120.0) -> str:
    """Run a constrained CLI command via self_build.run_cli_constrained."""
    args = list(args or [])
    return self_build.run_cli_constrained(tool, args, timeout=timeout, cwd=cwd)


def ask_cli(prompt: str, *, tool: str = "opencode", continue_session: bool = False,
            timeout: float = 180.0, cwd: str | None = None) -> str:
    """Ask an external CLI agent (default: opencode) safely without shell interpretation."""
    prompt = str(prompt or "").strip()
    if not prompt:
        return "No prompt given."
    self_build._check_text(prompt)
    target = str(tool or "opencode").strip().lower()
    timeout = max(1.0, min(300.0, float(timeout or 180.0)))
    workdir = Path(str(cwd or ROOT)).expanduser().resolve()
    if is_sensitive_path(workdir) or "/.ssh" in workdir.as_posix().lower():
        raise self_build.SafetyError(f"Blocked: cannot run CLI inside sensitive directory '{workdir}'.")
    if not workdir.is_dir():
        workdir = workdir.parent if workdir.is_file() else ROOT
    try:
        if target == "opencode":
            exe = shutil.which("opencode") or "opencode"
            cmd_args = [exe, "run", "--format", "default", "--auto"] + (
                ["--continue"] if continue_session else []
            ) + ["--", prompt]
            proc = subprocess.run(
                cmd_args, cwd=str(workdir), env=self_build._clean_env(),
                capture_output=True, text=True, timeout=timeout, errors="replace",
            )
        elif target in ("shell", "mac"):
            return ("Refused: arbitrary shell text not authorized. "
                    "Use run_cli_command with tool + args instead.")
        else:
            raise ValueError(f"Unknown CLI target '{tool}'. Use 'opencode', 'mac' or 'shell'.")
    except FileNotFoundError:
        return "External agent 'opencode' is not installed on PATH."
    except subprocess.TimeoutExpired as e:
        return f"Command timed out after {timeout:g}s.\n" + self_build._cap(
            (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""))
    parts = []
    if proc.stdout:
        parts.append(proc.stdout.rstrip())
    if proc.stderr:
        parts.append("[stderr]\n" + proc.stderr.rstrip())
    parts.append(f"[exit {proc.returncode}]")
    out = "\n".join(parts).strip()
    if "[stderr]" in out and "[exit 0]" in out:
        out = out.split("[stderr]", 1)[0].rstrip() + "\n[exit 0]"
    return self_build._cap(out.strip())


def send_to_session(session_id: str, text: str) -> str:
    """Send a line to an existing interactive shell session."""
    newline = "\r\n" if os.name == "nt" else "\r"
    res = MANAGER.write(session_id, str(text or "").rstrip("\r\n") + newline)
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "Could not write to session.")
    return f"Sent to terminal session {session_id}."
