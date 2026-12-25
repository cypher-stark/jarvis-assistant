"""Owner lock — ported from OpenUltron (opt-in, fail-open when disabled).

Stores a local random key in ~/.jarvis/owner.key (never inside the repo).
When enabled, sensitive self-modifying actions require a matching owner token.
When disabled (default), JARVIS runs open so the user is never locked out.
"""

from __future__ import annotations

import secrets
from contextvars import ContextVar
from pathlib import Path

KEY: Path = Path.home() / ".jarvis" / "owner.key"
OWNER_ONLY = {"self_dev", "restart", "shutdown"}
owner_ok: ContextVar[bool] = ContextVar("owner_ok", default=False)


def locked() -> bool:
    return KEY.exists()


def enable() -> str:
    """Turn the owner lock on (idempotent); return the key."""
    if not KEY.exists():
        KEY.parent.mkdir(parents=True, exist_ok=True)
        KEY.write_text(secrets.token_hex(32), encoding="utf-8")
        try:
            KEY.chmod(0o600)
        except OSError:
            pass
    return KEY.read_text(encoding="utf-8").strip()


def disable() -> None:
    KEY.unlink(missing_ok=True)


def verify(token: str | None) -> bool:
    if not token or not KEY.exists():
        return False
    return secrets.compare_digest(
        token.strip(), KEY.read_text(encoding="utf-8").strip()
    )


def allowed(name: str) -> bool:
    """Allow open actions always; gate OWNER_ONLY actions when locked."""
    return name not in OWNER_ONLY or not locked() or owner_ok.get()
