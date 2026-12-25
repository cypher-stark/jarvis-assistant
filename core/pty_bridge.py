"""Interactive PTY sessions and the JARVIS ↔ CLI agent bridge.

Unlike self_build.run_cli (one-shot commands), this module owns persistent
pseudo-terminals so the desktop terminal and JARVIS's own voice tools can hold a
real back-and-forth conversation with zsh, `opencode`, or any other CLI.

All input goes through self_build's guard rails: protected secrets and the
other assistant workspaces stay blocked even in an interactive session.
"""
from __future__ import annotations

import fcntl
import os
import pty
import select
import signal
import struct
import subprocess
import termios
import threading
import time
import uuid
from pathlib import Path

from core import self_build

ROOT = self_build.ROOT
MAX_BUFFER = 200_000


class PtySession:
    """One live process attached to a PTY, with a capped output ring buffer."""

    def __init__(self, command: str = "", *, cwd: str | None = None,
                 cols: int = 100, rows: int = 30, on_output=None):
        self_build._check_text(command)
        self.id = uuid.uuid4().hex[:10]
        self.command = str(command or "").strip()
        self._on_output = on_output
        self._buf = ""
        self._lock = threading.Lock()
        self._closed = threading.Event()
        # Full-Mac terminal: any directory on this Mac, guarded by _check_text
        # against protected secrets/workspaces and destructive commands.
        if cwd:
            self_build._check_text(str(cwd))
            workdir = Path(str(cwd)).expanduser().resolve()
            if workdir.is_file():
                workdir = workdir.parent
            if not workdir.is_dir():
                workdir = Path.home()
        else:
            workdir = Path.home()
        master, slave = pty.openpty()
        self._resize_fd(slave, max(20, min(300, rows)), max(40, min(400, cols)))
        argv = ["/bin/zsh", "-lc", self.command] if self.command else ["/bin/zsh", "-l"]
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
        self._reader = threading.Thread(target=self._pump, name=f"pty-{self.id}", daemon=True)
        self._reader.start()

    @staticmethod
    def _resize_fd(fd: int, rows: int, cols: int) -> None:
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def _pump(self) -> None:
        while not self._closed.is_set():
            try:
                ready, _, _ = select.select([self._master], [], [], 0.25)
                if not ready:
                    continue
                chunk = os.read(self._master, 8192)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            with self._lock:
                self._buf = (self._buf + text)[-MAX_BUFFER:]
            if self._on_output:
                try:
                    self._on_output(self.id, text)
                except Exception:
                    pass
        with self._lock:
            alive = self.proc.poll() is None
            tail = ("\r\n[session exited]\r\n" if not alive else "")
            if tail:
                self._buf = (self._buf + tail)[-MAX_BUFFER:]
                if self._on_output:
                    try:
                        self._on_output(self.id, tail)
                    except Exception:
                        pass

    def write(self, data: str) -> None:
        if self.proc.poll() is not None:
            raise RuntimeError("Session has already exited.")
        self_build._check_text(data)
        raw = str(data).encode("utf-8", errors="replace")
        with self._lock:
            os.write(self._master, raw)

    def resize(self, rows: int, cols: int) -> None:
        self._resize_fd(self._master, max(20, min(300, int(rows))), max(40, min(400, int(cols))))

    def snapshot(self, offset: int = 0) -> dict:
        with self._lock:
            text = self._buf
        off = max(0, min(int(offset or 0), len(text)))
        return {"session_id": self.id, "command": self.command,
                "output": text[off:], "offset": len(text),
                "alive": self.proc.poll() is None}

    def stop(self) -> None:
        self._closed.set()
        # 1. Ask the process group to terminate (SIGTERM first).
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                self.proc.terminate()
            except Exception:
                pass
        # 2. Wait for graceful exit, then escalate to SIGKILL.
        try:
            self.proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            # Reap the zombie after SIGKILL so no process lingers.
            try:
                self.proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass  # best effort; the OS will reap it on process exit
        # 3. Stop the reader thread: signal it, then join with a timeout.
        try:
            os.close(self._master)
        except OSError:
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
    """Run a constrained CLI command via self_build.run_cli_constrained.

    No raw shell text is executed — tool must be in TOOL_MAP and args are passed
    as a structural list. Protected paths and secrets are blocked by _check_text.
    """
    args = list(args or [])
    return self_build.run_cli_constrained(tool, args, timeout=timeout, cwd=cwd)


def ask_cli(prompt: str, *, tool: str = "opencode", continue_session: bool = False,
            timeout: float = 180.0, cwd: str | None = None) -> str:
    """Ask an external CLI agent (default: opencode) or run any Mac command.

    Used by both the desktop ASK bar and JARVIS's cli_bridge voice tool.
    """
    prompt = str(prompt or "").strip()
    if not prompt:
        return "No prompt given."
    self_build._check_text(prompt)
    target = str(tool or "opencode").strip().lower()
    timeout = max(1.0, min(300.0, float(timeout or 180.0)))
    workdir = Path(str(cwd or ROOT)).expanduser().resolve()
    if not workdir.is_dir():
        workdir = workdir.parent if workdir.is_file() else ROOT
    try:
        if target == "opencode":
            # Run opencode directly (no shell): prompt passed as argv, not shell-interpreted.
            cmd_args = ["opencode", "run", "--format", "default", "--auto"] + (
                ["--continue"] if continue_session else []
            ) + [prompt]
            proc = subprocess.run(
                cmd_args, cwd=str(workdir), env=self_build._clean_env(),
                capture_output=True, text=True, timeout=timeout, errors="replace",
            )
        elif target in ("shell", "mac"):
            # Reject arbitrary shell text — use run_cli_command (tool + args) instead.
            return ("Refused: arbitrary shell text not authorized. "
                    "Use run_cli_command with tool + args instead.")
        else:
            raise ValueError(f"Unknown CLI target '{tool}'. Use 'opencode', 'mac' or 'shell'.")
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
    # opencode prints its spinner/model line on stderr; keep the answer clean
    # when the command succeeded.
    if "[stderr]" in out and "[exit 0]" in out:
        out = out.split("[stderr]", 1)[0].rstrip() + "\n[exit 0]"
    return self_build._cap(out.strip())


def send_to_session(session_id: str, text: str) -> str:
    """Send a line to an existing interactive PTY session (e.g. opencode in zsh)."""
    res = MANAGER.write(session_id, str(text or "").rstrip("\r\n") + "\r")
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "Could not write to session.")
    return f"Sent to terminal session {session_id}."
