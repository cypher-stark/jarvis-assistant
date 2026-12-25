"""Drop-in JARVIS plugin for explicit Mem0 Platform memory operations.

Respects AGENTS.md rules:
  - Worker-thread safe (never touches Qt widgets)
  - Returns a short spoken string
  - Never raises exceptions
  - Handles player=None cleanly
  - Opt-in behind MEM0_ENABLED=1
"""

from __future__ import annotations

from memory import mem0_adapter

PLUGIN = {
    "name": "mem0_memory",
    "description": (
        "Access JARVIS's optional Mem0 cloud memory layer (shared with the `mem0` CLI "
        "and other AI agents). Supports action='status', 'add', 'search', or 'list'. "
        "Use save_memory / recall_memory for local long_term.json memory; use mem0_memory "
        "only when the user explicitly asks about Mem0 or cross-agent cloud memory."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: status, add, search, list",
            },
            "query": {
                "type": "STRING",
                "description": "Search query (used when action='search').",
            },
            "text": {
                "type": "STRING",
                "description": "Memory text to save (used when action='add').",
            },
            "category": {
                "type": "STRING",
                "description": "Optional category label (default: notes).",
            },
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action", "status")).strip().lower()
    try:
        if action == "status":
            reply = mem0_adapter.status_summary()
        elif not mem0_adapter.is_enabled():
            reply = mem0_adapter.status_summary()
        elif action == "add":
            text = str(parameters.get("text", "")).strip()
            category = str(parameters.get("category", "notes")).strip() or "notes"
            if not text:
                reply = "Sir, please tell me what you would like me to store in Mem0."
            elif mem0_adapter.save_fact(category, "plugin", text):
                reply = "Saved to Mem0 cloud memory."
            else:
                reply = "Could not save to Mem0 right now — check your connection and API key."
        elif action == "search":
            query = str(parameters.get("query", "")).strip()
            hits = mem0_adapter.search_facts(query, limit=5)
            if hits:
                formatted = mem0_adapter.format_hits_for_recall(hits)
                reply = f"From Mem0:\n{formatted}"
            else:
                reply = "No matching memories found in Mem0."
        elif action == "list":
            items = mem0_adapter.list_facts(limit=10)
            if items:
                formatted = mem0_adapter.format_hits_for_recall(items)
                reply = f"Stored in Mem0 ({len(items)}):\n{formatted}"
            else:
                reply = "Mem0 has no memories stored for your user yet."
        else:
            reply = f"Unknown Mem0 action '{action}'. Use status, add, search, or list."
    except Exception as exc:
        reply = f"Sir, mem0_memory failed: {exc}"

    if player:
        try:
            player.write_log(f"JARVIS: {reply}")
        except Exception:
            pass
    return reply
