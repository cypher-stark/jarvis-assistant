"""core/child_log.py — logged child-process output, never silent DEVNULL.

AGENTS.md: "Never send a child process's output to DEVNULL without logging it."
Detached apps and background daemons (Ollama, Piper, browser/app launches)
used to discard stdout/stderr, hiding launch failures. Use `logged_output()`
as a context manager around Popen/run so their output lands in
`~/.jarvis/child_processes.log`, rotated at 2 MB to bound disk use.

    from core.child_log import logged_output
    with logged_output("open_app") as out:
        subprocess.Popen(argv, **out)
"""
from __future__ import annotations

import contextlib
import subprocess
import tempfile
import threading
import time
from pathlib import Path

LOG_DIR = Path.home() / ".jarvis"
LOG = LOG_DIR / "child_processes.log"
MAX_BYTES = 2 * 1024 * 1024
_lock = threading.Lock()


@contextlib.contextmanager
def logged_output(tag: str = "child"):
    """Yield Popen kwargs routing stdout+stderr to the rotating child log."""
    handle = None
    with _lock:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            if LOG.exists() and LOG.stat().st_size > MAX_BYTES:
                backup = LOG.with_suffix(".log.1")
                try:
                    backup.unlink()
                except FileNotFoundError:
                    pass
                LOG.replace(backup)
            handle = LOG.open("a", encoding="utf-8", errors="replace")
        except OSError:
            # Home directory unwritable: keep output in an ephemeral file,
            # still never DEVNULL.
            handle = tempfile.TemporaryFile(mode="w+b")
        try:
            handle.write(f"\n--- {tag} {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode("utf-8"))
            handle.flush()
        except Exception:
            pass
    try:
        yield {"stdout": handle, "stderr": subprocess.STDOUT}
    finally:
        try:
            handle.close()
        except Exception:
            pass
