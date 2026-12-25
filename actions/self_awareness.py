"""Read-only self-introspection tool — lets JARVIS answer about its own real state."""

from __future__ import annotations

from core import self_awareness as _sa

TOOL = {
    "name": "self_awareness",
    "description": (
        "Inspect JARVIS's real, live self-state and settings (read-only): current "
        "engine, mic/mute/wake/awake state, Voice Lock and Noise Gate status, "
        "non-secret settings, macOS permissions, active tools/plugins and durable "
        "memory count. Use this whenever asked who you are, what your settings are, "
        "what you can do, whether you are muted/awake/locked, or for diagnostics. "
        "Actions: status, settings, capabilities, diagnostics, memory, reasoning, critiques, documents, work."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": ("One of: status, settings, capabilities, diagnostics, memory, "
                                "reasoning, critiques, documents, work"),
            },
        },
        "required": ["action"],
    },
    "handler": None,  # set below
    "tier": "core",
    "brief": "Check JARVIS's own live state, settings and capabilities",
}


def self_awareness(parameters: dict = None, player=None,
                   session_memory=None, **_kw) -> str:
    params = parameters or {}
    action = str(params.get("action", "status") or "status")
    try:
        runtime = params.get("runtime") if isinstance(params.get("runtime"), dict) else None
        return _sa.describe(action, player=player, runtime=runtime)
    except Exception as exc:
        return f"Self-awareness check failed: {exc}"


TOOL["handler"] = self_awareness
