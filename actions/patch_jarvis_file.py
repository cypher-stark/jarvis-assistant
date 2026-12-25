"""Gemini Live tool: edit/build JARVIS's own source with backup + syntax check."""
from core import self_build


def patch_jarvis_file(parameters: dict) -> str:
    path = str(parameters.get("path") or "")
    content = str(parameters.get("content") or "")
    reason = str(parameters.get("reason") or "")
    try:
        return self_build.write_source(path, content, reason=reason)
    except Exception as e:
        return f"Could not write {path}: {e}"


TOOL = {
    "name": "patch_jarvis_file",
    "description": (
        "Write or replace a source file inside JARVIS's own project "
        "(/Users/malikv/jarvis-assistant) to build features or fix bugs in "
        "yourself. Provide the FULL new file content for the given relative "
        "path. A timestamped backup is saved in .jarvis_backups/ and Python/JS/"
        "JSON syntax is checked before the live file is replaced; bad syntax is "
        "refused or rolled back automatically. Secret files "
        "(config/api_keys.json) are blocked. Follow up with run_cli_command to "
        "compile/test and restart_jarvis to load the fix."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "path": {
                "type": "STRING",
                "description": "Relative path inside /Users/malikv/jarvis-assistant, e.g. 'gui/window.py'.",
            },
            "content": {
                "type": "STRING",
                "description": "Full new text of the file.",
            },
            "reason": {
                "type": "STRING",
                "description": "Short why you are changing this file.",
            },
        },
        "required": ["path", "content"],
    },
    "handler": patch_jarvis_file,
    "tier": "core",
    "brief": "Write/fix a file in JARVIS's own project safely",
}
