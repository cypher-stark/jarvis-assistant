# Goal: Additive Mem0 Platform Integration for JARVIS

- **Product:** Mem0 Platform (`MemoryClient`, `mem0ai>=2.0.0,<3.0.0`)
- **Delegated skill:** https://raw.githubusercontent.com/mem0ai/mem0/main/skills/mem0/SKILL.md
- **What gets stored:** `save_memory` entries mirrored asynchronously (category/key/value) + explicit `mem0_memory` plugin `add` calls.
- **When it is retrieved:** On `recall_memory` calls when `MEM0_ENABLED=1` (augmenting local `memory/long_term.json` search), and explicit `mem0_memory` plugin `search`/`list` calls.
- **Why:** Give JARVIS cross-session, cross-agent semantic memory shared with the authenticated `mem0` CLI and `app.mem0.ai`.
- **Feature flag:** `MEM0_ENABLED=1` (off by default — zero behavior change and zero network calls when unset).
- **Out of scope:** Replacing `memory/memory_manager.py`, touching `config/api_keys.json`, modifying existing tests, or committing unrelated dirty files.
