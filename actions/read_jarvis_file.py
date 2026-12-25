"""Gemini Live tool: read a source file from JARVIS's own project."""
from core import self_build


def read_jarvis_file(parameters: dict) -> str:
    path = str(parameters.get("path") or "")
    try:
        return self_build.read_source(path)
    except Exception as e:
        return f"Could not read {path}: {e}"


TOOL = {
    "name": "read_jarvis_file",
    "description": (
        "Read a source/config file inside JARVIS's own project "
        "(/Users/malikv/jarvis-assistant) so you can inspect your own code, find "
        "bugs and fix yourself. Give a relative path such as 'main.py' or "
        "'gui/window.py'. Secret files (config/api_keys.json) are blocked."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "path": {
                "type": "STRING",
                "description": "Relative path to a file inside /Users/malikv/jarvis-assistant.",
            },
        },
        "required": ["path"],
    },
    "handler": read_jarvis_file,
    "tier": "core",
    "brief": "Read a file in JARVIS's own project",
}
