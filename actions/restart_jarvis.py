"""Gemini Live tool: restart JARVIS cleanly when stuck or after a self-fix."""
from core import self_build


def restart_jarvis(parameters: dict) -> str:
    reason = str(parameters.get("reason") or "self-repair")
    return self_build.restart_self(delayed=True) + f" Reason: {reason}"


TOOL = {
    "name": "restart_jarvis",
    "description": (
        "Restart JARVIS's desktop process, microphone, Gemini Live session and "
        "dashboard cleanly. Use when the voice/session is stuck, when the user "
        "asks you to restart or reload yourself, or after you patched your own "
        "source code so the changes take effect. The restart is scheduled so "
        "this tool can answer first; it preserves the 3D Orb and local "
        "passcode-free session."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "reason": {
                "type": "STRING",
                "description": "Short reason for the restart (e.g. 'session stuck', 'applied bug fix').",
            },
        },
    },
    "handler": restart_jarvis,
    "tier": "core",
    "brief": "Restart JARVIS to recover or load a self-fix",
}
