"""Gemini Live tool: drive JARVIS's own desktop UI and ULTRON orb."""
import json
import urllib.request

from core import self_build


def control_desktop(parameters: dict) -> str:
    action = str(parameters.get("action") or "").strip()
    allowed = {
        "gestures_toggle", "gestures_start", "gestures_stop",
        "chat", "term", "full_orb", "wake", "mute", "focus",
        "send", "ask", "pty",
    }
    if action not in allowed:
        return f"Unsupported desktop action '{action}'."
    payload = {"type": "control", "action": action}
    for key in ("text", "target", "data"):
        if parameters.get(key):
            payload[key] = str(parameters[key])
    try:
        self_build._check_text(json.dumps(payload))
    except self_build.SafetyError as e:
        return str(e)
    try:
        token = json.loads(urllib.request.urlopen(
            f"http://127.0.0.1:{self_build.PORT}/api/local-session",
            timeout=3).read())["token"]
        req = urllib.request.Request(
            f"http://127.0.0.1:{self_build.PORT}/api/desktop-event",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return f"Desktop action '{action}' sent: {resp.read().decode()}"
    except Exception as e:
        return f"Desktop control failed: {e}"


TOOL = {
    "name": "control_desktop",
    "description": (
        "Drive JARVIS's own desktop UI and ULTRON orb: start/stop hand-gesture "
        "control, show the chat/log feed or the full-Mac terminal, enter full "
        "orb mode, wake or mute JARVIS, or push text into the chat/CLI/terminal. "
        "Use this when the user asks to see the terminal, use hand gestures, or "
        "change what's on the desktop."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: gestures_toggle, gestures_start, gestures_stop, chat, term, full_orb, wake, mute, focus, send, ask, pty.",
            },
            "text": {
                "type": "STRING",
                "description": "Optional text for send / ask / pty actions.",
            },
            "target": {
                "type": "STRING",
                "description": "Optional CLI target for ask (opencode or mac).",
            },
            "data": {
                "type": "STRING",
                "description": "Optional raw terminal input for pty action.",
            },
        },
        "required": ["action"],
    },
    "handler": control_desktop,
    "tier": "core",
    "brief": "Control JARVIS's desktop panels, orb and gestures",
}
