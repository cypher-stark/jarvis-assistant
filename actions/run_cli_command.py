"""Gemini Live tool: run a structurally constrained CLI command on this Mac.

Replaces raw-text shell execution with constrained capabilities: the model picks
a tool from an allow-list (TOOL_MAP in core.self_build) and passes arguments as
a list — never a raw shell string. self_build._check_text still redacts secrets
and protected paths, but shell parsing can no longer change executed behaviour.
"""

from __future__ import annotations

from core import self_build


def run_cli_command(parameters: dict) -> str:
    tool = str(parameters.get("tool") or "").strip()
    args = parameters.get("args") or []
    if not isinstance(args, list):
        args = [str(args)]
    timeout = float(parameters.get("timeout") or 60)
    cwd = str(parameters.get("cwd") or "").strip() or None
    out = self_build.run_cli_constrained(tool, args, timeout=timeout, cwd=cwd)
    return f"$ {tool} {' '.join(str(a) for a in args)}\n{out}"


TOOL = {
    "name": "run_cli_command",
    "description": (
        "Run a constrained CLI command on this Mac — structured capabilities "
        "instead of raw shell text. Provide 'tool' (one of: cat, mkdir, rm, "
        "open, grep) and 'args' as a list. Protected API keys and other AI "
        "assistant workspaces stay blocked. No arbitrary shell text is executed."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "tool": {
                "type": "STRING",
                "description": "Allowed CLI tool: cat, mkdir, rm, open, or grep.",
            },
            "args": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Argument list for the tool (no shell metacharacters interpreted).",
            },
            "cwd": {
                "type": "STRING",
                "description": "Optional working directory, e.g. '/Users/malikv/Documents'.",
            },
            "timeout": {
                "type": "NUMBER",
                "description": "Timeout in seconds (default 60, max 300).",
            },
        },
        "required": ["tool", "args"],
    },
    "handler": run_cli_command,
    "tier": "core",
    "brief": "Run constrained CLI commands (tool + args list)",
}
