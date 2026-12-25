"""Cross-process advisory file lock for POSIX (fcntl) and Windows (msvcrt)."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

if os.name == "posix":
    import fcntl as _fcntl
else:  # pragma: no cover — Windows runtime path
    _fcntl = None

if os.name == "nt":  # pragma: no cover — Windows runtime path
    import msvcrt as _msvcrt
else:
    _msvcrt = None


@contextlib.contextmanager
def file_lock(path: Path):
    """Acquire an exclusive advisory lock on `path` across processes; degrades safely."""
    fd: int | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o644)
        if _fcntl is not None:
            _fcntl.flock(fd, _fcntl.LOCK_EX)
        elif _msvcrt is not None:  # pragma: no cover
            os.lseek(fd, 0, os.SEEK_SET)
            _msvcrt.locking(fd, _msvcrt.LK_LOCK, 1)
    except Exception:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        fd = None

    try:
        yield
    finally:
        if fd is not None:
            try:
                if _fcntl is not None:
                    _fcntl.flock(fd, _fcntl.LOCK_UN)
                elif _msvcrt is not None:  # pragma: no cover
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
