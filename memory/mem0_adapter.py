"""Additive, opt-in Mem0 Platform adapter for JARVIS.

Sits *alongside* `memory/memory_manager.py` (`memory/long_term.json`) without
modifying or replacing it. Gated strictly behind `MEM0_ENABLED=1`.

API key resolution order (never logged, never committed):
  1. `MEM0_API_KEY` environment variable
  2. `~/.mem0/config.json` (`api_key`, created by `mem0 init`)

User ID resolution order:
  1. `MEM0_USER_ID` environment variable
  2. `~/.mem0/config.json` (`default_user_id` or `user_id`)
  3. `"malikv"`
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

CLI_CONFIG_PATH = Path.home() / ".mem0" / "config.json"

_client_lock = threading.Lock()
_cached_client: Any = None
_cached_key: str = ""


def is_enabled() -> bool:
    """Return True only when `MEM0_ENABLED` is explicitly turned on."""
    return os.environ.get("MEM0_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _read_cli_config() -> dict[str, Any]:
    try:
        if CLI_CONFIG_PATH.is_file():
            data = json.loads(CLI_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def get_api_key() -> str:
    env_key = os.environ.get("MEM0_API_KEY", "").strip()
    if env_key:
        return env_key
    cfg = _read_cli_config()
    platform_cfg = cfg.get("platform") if isinstance(cfg.get("platform"), dict) else {}
    return str(platform_cfg.get("api_key") or cfg.get("api_key") or "").strip()


def get_user_id() -> str:
    env_uid = os.environ.get("MEM0_USER_ID", "").strip()
    if env_uid:
        return env_uid
    cfg = _read_cli_config()
    defaults_cfg = cfg.get("defaults") if isinstance(cfg.get("defaults"), dict) else {}
    platform_cfg = cfg.get("platform") if isinstance(cfg.get("platform"), dict) else {}
    uid = str(
        defaults_cfg.get("user_id")
        or platform_cfg.get("default_user_id")
        or cfg.get("default_user_id")
        or cfg.get("user_id")
        or ""
    ).strip()
    return uid or "malikv"


def _get_client() -> Any:
    """Lazily construct and cache a Mem0 Platform `MemoryClient`."""
    global _cached_client, _cached_key
    api_key = get_api_key()
    if not api_key:
        return None
    with _client_lock:
        if _cached_client is not None and _cached_key == api_key:
            return _cached_client
        try:
            from mem0 import MemoryClient  # type: ignore

            _cached_client = MemoryClient(api_key=api_key)
            _cached_key = api_key
            return _cached_client
        except Exception as exc:
            print(f"[Mem0] Could not initialize MemoryClient: {exc}")
            return None


def _extract_results(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        items = raw.get("results", [])
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    if isinstance(raw, list):
        return [i for i in raw if isinstance(i, dict)]
    return []


def save_fact(category: str, key: str, value: str, user_id: str | None = None) -> bool:
    """Store a fact in Mem0 Platform using the canonical v2 `messages` shape."""
    if not is_enabled():
        return False
    clean_val = str(value or "").strip()
    if not clean_val:
        return False
    client = _get_client()
    if client is None:
        return False
    uid = user_id or get_user_id()
    label = f"{category}/{key}" if key else str(category or "notes")
    messages = [{"role": "user", "content": f"Remember [{label}]: {clean_val}"}]
    try:
        client.add(messages, user_id=uid, metadata={"source": "jarvis-assistant", "category": str(category or "notes")})
        return True
    except Exception as exc:
        print(f"[Mem0] save_fact failed: {exc}")
        return False


def save_fact_async(category: str, key: str, value: str, user_id: str | None = None) -> None:
    """Non-blocking background mirror so JARVIS's voice loop is never delayed."""
    if not is_enabled():
        return
    threading.Thread(
        target=save_fact,
        args=(category, key, value, user_id),
        name="jarvis-mem0-write",
        daemon=True,
    ).start()


def search_facts(query: str, limit: int = 5, user_id: str | None = None) -> list[dict[str, Any]]:
    """Retrieve relevant memories from Mem0 Platform using v2 `filters={'user_id': ...}`."""
    if not is_enabled():
        return []
    q = str(query or "").strip()
    if not q:
        return []
    client = _get_client()
    if client is None:
        return []
    uid = user_id or get_user_id()
    try:
        raw = client.search(q, filters={"user_id": uid}, top_k=int(limit))
        return _extract_results(raw)
    except Exception as exc:
        print(f"[Mem0] search_facts failed: {exc}")
        return []


def list_facts(limit: int = 20, user_id: str | None = None) -> list[dict[str, Any]]:
    """List stored Mem0 Platform memories for the active user scope."""
    if not is_enabled():
        return []
    client = _get_client()
    if client is None:
        return []
    uid = user_id or get_user_id()
    try:
        raw = client.get_all(filters={"user_id": uid})
        return _extract_results(raw)[: int(limit)]
    except Exception as exc:
        print(f"[Mem0] list_facts failed: {exc}")
        return []


def format_hits_for_recall(hits: list[dict[str, Any]]) -> str:
    lines = []
    for h in hits:
        text = str(h.get("memory") or "").strip()
        if text:
            lines.append(f"- {text}")
    return "\n".join(lines)


def status_summary() -> str:
    enabled = is_enabled()
    has_key = bool(get_api_key())
    uid = get_user_id()
    if not enabled:
        return "Mem0 is disabled (set MEM0_ENABLED=1 to enable cloud memory alongside local long_term.json)."
    if not has_key:
        return f"Mem0 is enabled for user '{uid}', but no API key was found in MEM0_API_KEY or ~/.mem0/config.json."
    return f"Mem0 Platform is enabled for user '{uid}'."
