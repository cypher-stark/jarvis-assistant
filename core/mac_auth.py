"""
core/mac_auth.py — macOS administrator authentication gate.

Before JARVIS is allowed to modify its own foundational code (or any
protected system file), it must prove it is running with the owner's
consent. On macOS this means:

  1. Owner key present (~/.jarvis/owner.key) — see core/owner_auth.py
  2. A macOS administrator password dialog (osascript) OR `sudo -n`
     succeeding non-interactively.

This module never stores the password. It only asks macOS to validate it
once, caches the result for the current process lifetime, and forgets it
when the process exits.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from core.owner_auth import is_locked, verify as owner_verify, audit

# How long a successful sudo/macOS auth stays valid (seconds).
_AUTH_TTL_SECONDS = 300   # 5 minutes

_lock = threading.Lock()
_auth_ok: bool = False
_auth_at: float = 0.0


def _osascript_password_dialog(prompt: str = "JARVIS needs administrator access to modify its own code.") -> bool:
    """Show a native macOS password dialog and return True if the user enters
    the correct administrator password. Returns False on cancel or failure."""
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
    """Return True if `sudo -n` works without a password (already elevated)."""
    try:
        r = subprocess.run(
            ["sudo", "-n", "true"],
            capture_output=True, text=True, timeout=5,
        )
        return r.returncode == 0
    except Exception:
        return False


def _check_auth() -> bool:
    """Return True if administrator authorization is currently held."""
    global _auth_ok, _auth_at
    with _lock:
        now = time.time()
        if _auth_ok and (now - _auth_at) < _AUTH_TTL_SECONDS:
            return True
        _auth_ok = _sudo_noninteractive() or _osascript_password_dialog()
        _auth_at = now
        return _auth_ok


def require_admin_for_edit(file_rel: str, owner_token: str | None = None) -> bool:
    """Gate a foundational code edit.

    Returns True when the edit is authorized; raises PermissionError otherwise.

    Requirements:
      1. Owner lock must be enabled and owner_token must match (or lock disabled).
      2. macOS administrator consent (password dialog or sudo -n).
    """
    # 1. Owner authorization
    from core.owner_auth import allowed
    if not allowed("self_dev", owner_token):
        audit("mac_auth", f"edit={file_rel} reason=owner_denied", allowed=False)
        raise PermissionError(
            "Owner authorization required to edit foundational code. "
            "Enable Owner Lock first (HUD → Controls → OWNER LOCK)."
        )

    # 2. macOS administrator consent
    if not _check_auth():
        audit("mac_auth", f"edit={file_rel} reason=admin_denied", allowed=False)
        raise PermissionError(
            "macOS administrator consent required. "
            "Enter your Mac password in the system dialog, or run JARVIS with sudo."
        )

    audit("mac_auth", f"edit={file_rel} reason=authorized", allowed=True)
    return True


def clear_auth() -> None:
    """Forget cached administrator consent (call on logout or explicit revoke)."""
    global _auth_ok, _auth_at
    with _lock:
        _auth_ok = False
        _auth_at = 0.0
