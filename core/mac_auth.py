"""
core/mac_auth.py — cross-platform administrator / owner authentication gate.

Before JARVIS is allowed to modify its own foundational code (or any
protected system file), it must prove it is running with the owner's
consent:

  1. Owner key present (~/.jarvis/owner.key) — see core/owner_auth.py
  2. OS administrator / elevated consent:
     - macOS: `sudo -n true` or native administrator password dialog (osascript)
     - Windows: `IsUserAnAdmin()` OR explicit owner-key lock verification
     - Linux: `os.geteuid() == 0`, `sudo -n true`, or verified owner-key lock

This module never stores passwords. It validates once, caches briefly for the
current process lifetime, and forgets it on exit.
"""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import threading
import time

from core.owner_auth import audit, is_locked

_AUTH_TTL_SECONDS = 300   # 5 minutes

_lock = threading.Lock()
_auth_ok: bool = False
_auth_at: float = 0.0


def _osascript_password_dialog(prompt: str = "JARVIS needs administrator access to modify its own code.") -> bool:
    """Show a native macOS password dialog and return True on valid admin auth."""
    if platform.system() != "Darwin":
        return False
    script = (
        'do shell script "true" '
        f'with prompt "{prompt}" '
        'with administrator privileges'
    )
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=60,
        )
        return r.returncode == 0
    except Exception:
        return False


def _sudo_noninteractive() -> bool:
    """Return True if `sudo -n` works without a password (POSIX only)."""
    if platform.system() == "Windows":
        return False
    try:
        r = subprocess.run(
            ["sudo", "-n", "true"],
            capture_output=True, text=True, timeout=5,
        )
        return r.returncode == 0
    except Exception:
        return False


def _is_windows_admin() -> bool:
    """Return True if running elevated on Windows."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _check_auth(*, owner_verified: bool = False) -> bool:
    """Return True if OS administrator (or explicit non-macOS owner lock) consent is held."""
    global _auth_ok, _auth_at
    with _lock:
        now = time.time()
        if _auth_ok and (now - _auth_at) < _AUTH_TTL_SECONDS:
            return True
        system = platform.system()
        if system == "Darwin":
            _auth_ok = _sudo_noninteractive() or _osascript_password_dialog()
        elif system == "Windows":
            _auth_ok = _is_windows_admin() or (owner_verified and is_locked())
        else:
            _auth_ok = (hasattr(os, "geteuid") and os.geteuid() == 0) or _sudo_noninteractive() or (owner_verified and is_locked())
        _auth_at = now
        return _auth_ok


def require_admin_for_edit(file_rel: str, owner_token: str | None = None) -> bool:
    """Gate a foundational code edit across macOS, Windows, and Linux."""
    from core.owner_auth import allowed
    if not allowed("self_dev", owner_token):
        audit("mac_auth", f"edit={file_rel} reason=owner_denied", allowed=False)
        raise PermissionError(
            "Owner authorization required to edit foundational code. "
            "Enable Owner Lock first (HUD → Controls → OWNER LOCK)."
        )

    owner_verified = bool(owner_token and is_locked())
    if not _check_auth(owner_verified=owner_verified):
        audit("mac_auth", f"edit={file_rel} reason=admin_denied", allowed=False)
        system = platform.system()
        if system == "Windows":
            raise PermissionError(
                "Windows administrator consent (or enabled Owner Lock token) required to edit foundational code."
            )
        if system == "Linux":
            raise PermissionError(
                "Linux root/sudo consent (or enabled Owner Lock token) required to edit foundational code."
            )
        raise PermissionError(
            "macOS administrator consent required. "
            "Enter your Mac password in the system dialog, or run JARVIS with sudo."
        )

    audit("mac_auth", f"edit={file_rel} reason=authorized", allowed=True)
    return True


def clear_auth() -> None:
    """Forget cached administrator consent."""
    global _auth_ok, _auth_at
    with _lock:
        _auth_ok = False
        _auth_at = 0.0
