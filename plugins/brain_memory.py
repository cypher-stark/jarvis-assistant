"""OpenJarvis Brain Memory plugin — trusted facts, quarantine audit & voice lock."""

from __future__ import annotations

from core import fact_brain, voice_id

PLUGIN = {
    "name": "jarvis_brain",
    "description": (
        "Manage JARVIS's OpenJarvis-powered durable fact brain (with trust tiers "
        "and prompt-injection quarantine) and check owner voice-lock status. "
        "Actions: 'remember' (save a trusted durable fact), "
        "'recall' (search verified facts), "
        "'list' (show trusted facts), "
        "'audit' (show quarantined/untrusted threats + voice lock status)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: remember, recall, list, audit.",
            },
            "text": {
                "type": "STRING",
                "description": "Fact text for 'remember' or search query for 'recall'.",
            },
        },
        "required": ["action"],
    },
}


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {msg}")
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = str((parameters or {}).get("action", "list") or "list").strip().lower()
        text = str((parameters or {}).get("text", "") or "").strip()

        if action == "remember":
            if not text:
                return "Tell me what fact to store in JARVIS Brain."
            rec = fact_brain.add_fact(text, trusted=True, source="user_explicit")
            if rec is None:
                return "Fact was too short to store."
            if rec.trust == fact_brain.TRUST_UNTRUSTED:
                msg = f"Quarantined suspicious fact ({rec.quarantine_reason}); not injected into prompt."
            else:
                msg = f"Stored trusted fact: {rec.text}"
            _log(player, msg)
            return msg

        if action == "recall":
            hits = fact_brain.search_facts(text)
            if not hits:
                return "No matching trusted facts found in JARVIS Brain."
            msg = "Brain facts:\n" + "\n".join(f"- [{f.trust}] {f.text}" for f in hits)
            _log(player, f"Recalled {len(hits)} trusted fact(s).")
            return msg

        if action == "list":
            facts = fact_brain.list_facts(include_quarantined=False)
            if not facts:
                return "JARVIS Brain has no durable facts saved yet."
            msg = "Trusted facts:\n" + "\n".join(f"- [{f.trust}] {f.text}" for f in facts[-15:])
            _log(player, f"Listed {len(facts)} trusted fact(s).")
            return msg

        if action == "audit":
            all_f = fact_brain.list_facts(include_quarantined=True)
            quarantined = [f for f in all_f if f.trust == fact_brain.TRUST_UNTRUSTED]
            vid = voice_id.get_status()
            msg = (
                f"Memory: {len(all_f) - len(quarantined)} saved, "
                f"{len(quarantined)} blocked. "
                f"Voice Lock: {'ON' if vid['enabled'] else 'OFF'}."
            )
            _log(player, msg)
            return msg

        return f"Unknown jarvis_brain action '{action}'. Use remember, recall, list, or audit."
    except Exception as exc:
        return f"JARVIS Brain error: {exc}"
