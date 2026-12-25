"""Self-improvement tool — JARVIS reads its own code and upgrades itself safely."""

from __future__ import annotations

from core import self_improvement as _si

TOOL = {
    "name": "self_improvement",
    "description": (
        "JARVIS's self-improvement engine. Scans its own code for safe, "
        "automatable improvements and applies them with backup + syntax check + "
        "test-gating (auto-rollback if tests fail). Actions: scan (list "
        "opportunities), apply (file + pattern + reason), history (recent "
        "changes). Read-only scan is always safe."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: scan, apply, history",
            },
            "file": {
                "type": "STRING",
                "description": "Relative file path (for apply action).",
            },
            "pattern": {
                "type": "STRING",
                "description": "Improvement pattern name (for apply action).",
            },
            "reason": {
                "type": "STRING",
                "description": "Why this change is being made (for apply action).",
            },
        },
        "required": ["action"],
    },
    "handler": None,  # set below
    "tier": "core",
    "brief": "Self-improvement: scan, apply, and roll back own code safely",
}


def self_improvement(parameters: dict = None, player=None, **_kw) -> str:
    return _si.self_improvement(parameters, player=player)


TOOL["handler"] = self_improvement
