"""Gemini Live tool: cross-platform terminal control (Mac/Windows/Linux) + talk to opencode / any CLI."""
from core import pty_bridge


def cli_bridge(parameters: dict) -> str:
    prompt = str(parameters.get("prompt") or "").strip()
    target = str(parameters.get("target") or "opencode").strip().lower()
    mode = str(parameters.get("mode") or "ask").strip().lower()
    session_id = str(parameters.get("session_id") or "").strip()
    cwd = str(parameters.get("cwd") or "").strip() or None
    try:
        if mode == "session" and session_id:
            return pty_bridge.send_to_session(session_id, prompt)
        if mode == "session":
            sessions = pty_bridge.MANAGER.list()
            if not sessions:
                started = pty_bridge.MANAGER.start("opencode" if target == "opencode" else "",
                                                   cwd=cwd)
                session_id = started["session_id"]
            else:
                session_id = sessions[0]["id"]
            return pty_bridge.send_to_session(session_id, prompt)
        return pty_bridge.ask_cli(prompt, tool=target,
                                  continue_session=bool(parameters.get("continue")),
                                  cwd=cwd)
    except Exception as e:
        return f"CLI bridge error: {e}"


TOOL = {
    "name": "cli_bridge",
    "description": (
        "Full control of this Mac from JARVIS's terminal. Run ANY shell/CLI command "
        "from ANY folder (target='mac'), ask the `opencode` coding agent anything "
        "(target='opencode'), or type into a live interactive terminal session "
        "(mode='session'). Use it to open apps, run scripts, inspect or edit files "
        "anywhere on the Mac, check system status, control settings via osascript/"
        "defaults, and talk to other CLI tools. Returns the real stdout/stderr so "
        "JARVIS can act on the information. Protected API keys and other AI assistant "
        "workspaces stay blocked."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "prompt": {
                "type": "STRING",
                "description": "Shell/CLI command (target='mac'), question for opencode (target='opencode'), or line to type into a live PTY session.",
            },
            "target": {
                "type": "STRING",
                "description": "'mac' (any shell command anywhere on the Mac), 'opencode' (default CLI agent), or 'shell'.",
            },
            "mode": {
                "type": "STRING",
                "description": "'ask' (default, runs and returns output) or 'session' (types into a live PTY session).",
            },
            "cwd": {
                "type": "STRING",
                "description": "Optional working directory anywhere on this Mac, e.g. '/Users/malikv/Desktop'.",
            },
            "session_id": {
                "type": "STRING",
                "description": "Optional PTY session ID when mode='session'.",
            },
            "continue": {
                "type": "BOOLEAN",
                "description": "For opencode ask mode, continue the last opencode session.",
            },
        },
        "required": ["prompt"],
    },
    "handler": cli_bridge,
    "tier": "core",
    "brief": "Run any Mac CLI and talk to opencode",
}
