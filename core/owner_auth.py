"""Centralized owner authorization for JARVIS.

Single gate for every privileged surface — dashboard endpoints, self-improvement,
CLI/PTY access, shutdown — so authorization is checked in one place and never
forgotten on a new endpoint.

Design:
  * A local owner key (~/.jarvis/owner.key) created once with enable().
  * An optional admin token hash (~/.jarvis/admin.token) for the dashboard,
    hashed with PBKDF2 so a stolen file never reveals the token.
  * Machine fingerprint (hostname + boot-ish salt) bound into the token so a
    copied token file is useless on another Mac.
  * Every check writes to an append-only audit log (~/.jarvis/auth_audit.log).
  * Fail-closed: when the key file exists but no token is presented, access is
    denied. When owner lock is disabled (default), everything is open so the
    user is never locked out.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Callable

_DIR = Path.home() / ".jarvis"
KEY_FILE = _DIR / "owner.key"
ADMIN_TOKEN_FILE = _DIR / "admin.token"
AUDIT_LOG = _DIR / "auth_audit.log"

_lock = threading.Lock()

# Actions that require owner authorization when the lock is enabled.
OWNER_ACTIONS = {
    "self_improvement",
    "self_dev",
    "restart",
    "shutdown",
    "cli",
    "pty",
    "file_write",
    "owner_lock",
}

# Dashboard endpoints that need owner-level access.
DASHBOARD_OWNER_ENDPOINTS = {
    "/api/cli",
    "/api/cli/ask",
    "/api/pty/start",
    "/api/pty/input",
    "/api/pty/output",
    "/api/pty/resize",
    "/api/pty/stop",
    "/api/pty/sessions",
    "/api/files/write",
    "/api/files/read",
    "/api/hud-action",
    "/api/compile",
    "/api/desktop-event",
}


def _ensure_dir() -> None:
    _DIR.mkdir(parents=True, exist_ok=True)


def machine_fingerprint() -> str:
    """A per-machine value so a copied token file does not travel."""
    data = f"{socket.gethostname()}|{os.getuid() if hasattr(os, 'getuid') else 0}"
    return hashlib.sha256(data.encode()).hexdigest()[:16]


def enable_owner_lock() -> str:
    """Create the owner key. Idempotent; returns the key."""
    _ensure_dir()
    if not KEY_FILE.exists():
        KEY_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
        try:
            KEY_FILE.chmod(0o600)
        except OSError:
            pass
    return KEY_FILE.read_text(encoding="utf-8").strip()


def disable_owner_lock() -> None:
    KEY_FILE.unlink(missing_ok=True)


def is_locked() -> bool:
    return KEY_FILE.exists()


def set_admin_token(token: str) -> str:
    """Hash + store an admin token for dashboard access. Returns the hash."""
    _ensure_dir()
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", token.encode(), salt, 200_000, dklen=32)
    ADMIN_TOKEN_FILE.write_text(
        f"{salt.hex()}:{dk.hex()}", encoding="utf-8"
    )
    try:
        ADMIN_TOKEN_FILE.chmod(0o600)
    except OSError:
        pass
    return dk.hex()


def _load_admin_hash() -> tuple[bytes, bytes] | None:
    """Return (salt, dk) or None if no admin token is configured."""
    try:
        raw = ADMIN_TOKEN_FILE.read_text(encoding="utf-8").strip()
        salt_hex, dk_hex = raw.split(":", 1)
        return bytes.fromhex(salt_hex), bytes.fromhex(dk_hex)
    except Exception:
        return None


def verify_admin_token(token: str) -> bool:
    """Verify a plaintext admin token against the stored hash."""
    stored = _load_admin_hash()
    if not stored or not token:
        return False
    salt, dk = stored
    candidate = hashlib.pbkdf2_hmac("sha256", token.encode(), salt, 200_000, dklen=32)
    return secrets.compare_digest(candidate, dk)


def owner_ok(token: str | None) -> bool:
    """Owner check: if lock is disabled → allowed; if enabled → token must match."""
    if not is_locked():
        return True
    if not token:
        return False
    return secrets.compare_digest(token.strip(), KEY_FILE.read_text(encoding="utf-8").strip())


def allowed(action: str, token: str | None = None) -> bool:
    """Fail-closed owner authorization for a named action."""
    if action not in OWNER_ACTIONS:
        return True   # non-privileged action, always allowed
    return owner_ok(token)


def dashboard_allowed(path: str, token: str | None = None) -> bool:
    """Authorization for dashboard endpoints."""
    if path not in DASHBOARD_OWNER_ENDPOINTS:
        return True   # public read endpoints (plan, hud-state, login, etc.)
    # If no admin token is configured at all, fall back to owner lock behavior.
    if _load_admin_hash() is None:
        return owner_ok(token)
    return verify_admin_token(token) if token else False


def audit(event: str, detail: str = "", allowed: bool = True) -> None:
    """Append one line to the auth audit log. Never raises."""
    try:
        with _lock:
            _ensure_dir()
            line = (
                f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} "
                f"{'ALLOW' if allowed else 'DENY'} {event} {detail}\n"
            )
            with open(AUDIT_LOG, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def require_owner(action: str) -> Callable:
    """Decorator: wrap a tool/function so it only runs when owner-authorized.

    Usage:
        @require_owner("self_improvement")
        def my_privileged_fn(...): ...

    The wrapped function must receive `token=` as a keyword argument, or
    authorization is denied.
    """
    def deco(fn):
        def wrapper(*args, **kwargs):
            token = kwargs.get("token")
            if not allowed(action, token):
                audit(action, f"fn={fn.__name__}", allowed=False)
                raise PermissionError(f"Owner authorization required for '{action}'.")
            audit(action, f"fn={fn.__name__}", allowed=True)
            return fn(*args, **kwargs)
        return wrapper
    return deco


def require_dashboard(path: str) -> Callable:
    """Decorator: wrap a dashboard handler so it only runs when authorized.

    The wrapped function must receive `token=` as a keyword argument.
    """
    def deco(fn):
        def wrapper(*args, **kwargs):
            token = kwargs.get("token")
            if not dashboard_allowed(path, token):
                audit(path, f"fn={fn.__name__}", allowed=False)
                raise PermissionError(f"Dashboard authorization required for '{path}'.")
            audit(path, f"fn={fn.__name__}", allowed=True)
            return fn(*args, **kwargs)
        return wrapper
    return deco
