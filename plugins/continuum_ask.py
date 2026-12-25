"""Drop-in JARVIS plugin to send quick queries to your Continuum cloud assistant."""

import os
from pathlib import Path

import requests

CONTINUUM_URL = os.environ.get(
    "CONTINUUM_URL",
    "https://ais-pre-kqefeo7s57x3ujo43q4mqi-925349980056.asia-east1.run.app",
).rstrip("/")


def _app_key() -> str:
    """Shared key for the local personal server (no pairing, just one Mac-side key)."""
    key = (os.environ.get("CONTINUUM_KEY") or os.environ.get("PERSONAL_SERVER_KEY") or "").strip()
    if not key:
        try:
            key = (Path.home() / ".jarvis" / "personal_server.key").read_text(encoding="utf-8").strip()
        except OSError:
            key = ""
    return key

PLUGIN = {
    "name": "continuum_ask",
    "description": (
        "Send a quick prompt or follow-up question to the user's cloud Continuum "
        "assistant (the same assistant synced with their Android phone and web app). "
        "Use when the user says 'ask Continuum', 'sync with Continuum', or 'send to "
        "my phone assistant'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "prompt": {
                "type": "STRING",
                "description": "The question or instruction to send to Continuum.",
            },
            "thinking_level": {
                "type": "STRING",
                "description": "Optional depth: 'minimal', 'medium', or 'high'. Defaults to 'minimal'.",
            },
        },
        "required": ["prompt"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    prompt = str(parameters.get("prompt", "")).strip()
    if not prompt:
        return "Sir, I need a message to send to Continuum."

    thinking_level = str(parameters.get("thinking_level", "minimal")).strip().lower()
    if thinking_level not in {"minimal", "medium", "high"}:
        thinking_level = "minimal"

    if player:
        try:
            player.write_log("JARVIS: Sending request to Continuum...")
        except Exception:
            pass

    try:
        key = _app_key()
        headers = {"X-App-Key": key} if key else {}
        resp = requests.post(
            f"{CONTINUUM_URL}/api/assistant/quick",
            json={
                "prompt": prompt,
                "deviceLabel": "Mac JARVIS",
                "thinkingLevel": thinking_level,
            },
            headers=headers,
            timeout=15,
        )
        if not resp.ok:
            return f"Continuum returned an error status {resp.status_code}."

        data = resp.json()
        reply = str(data.get("reply", "")).strip()
        if not reply:
            return "Continuum replied, but the response was empty."

        if player:
            try:
                player.show_content("Continuum Reply", reply)
            except Exception:
                pass

        # Keep the spoken response short; full text is shown on the HUD panel
        short_reply = reply.replace("\n", " ").strip()
        if len(short_reply) > 260:
            short_reply = short_reply[:257].rsplit(" ", 1)[0] + "..."
        return short_reply

    except requests.exceptions.Timeout:
        return "Continuum took too long to respond. Please try again."
    except requests.exceptions.ConnectionError:
        return "I couldn't reach Continuum right now. Check your internet connection."
    except Exception as exc:
        return f"Sir, continuum_ask failed: {exc}"
