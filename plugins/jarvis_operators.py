"""OpenUltron Autonomous Operators plugin — ported from src/ultron/operators/data/.

Provides 4 specialized on-demand operator modes (zero unprompted spam!):
  - system_monitor: live CPU/RAM/Disk + VoiceGate + FactBrain + Security health
  - knowledge_curator: audits local memories, Mem0 & OpenJarvis trusted facts
  - researcher: runs web research on a topic via existing web_search action
  - news_digest: fetches fresh headlines ONLY when explicitly requested by you
"""

from __future__ import annotations

import platform
import shutil

from core import fact_brain, owner_lock, voice_id

OPERATORS = {
    "system_monitor": {
        "name": "System Monitor Operator",
        "description": "Checks Mac CPU/RAM/disk, Voice Lock, Neural VAD, Fact Brain, and Owner Lock health.",
    },
    "knowledge_curator": {
        "name": "Knowledge Curator Operator",
        "description": "Audits long-term memory, OpenJarvis provenance facts, and quarantined prompt threats.",
    },
    "researcher": {
        "name": "Research Operator",
        "description": "Researches a requested topic and returns a concise structured summary.",
    },
    "news_digest": {
        "name": "News Digest Operator",
        "description": "Produces an on-demand news digest (never fires automatically on boot).",
    },
}

PLUGIN = {
    "name": "jarvis_operators",
    "description": (
        "Run OpenUltron specialized Operator modes on demand. "
        "Actions: 'list' (show all operators), 'run' (execute one operator by id). "
        "Operator IDs: system_monitor, knowledge_curator, researcher, news_digest."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "'list' or 'run' (default: list)."},
            "operator": {
                "type": "STRING",
                "description": "system_monitor, knowledge_curator, researcher, or news_digest",
            },
            "topic": {
                "type": "STRING",
                "description": "Topic for researcher / news_digest.",
            },
        },
        "required": ["action"],
    },
}


def _run_system_monitor() -> str:
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=0.2)
        mem = psutil.virtual_memory().percent
        sys_line = f"CPU {cpu:.0f}% · RAM {mem:.0f}%"
    except Exception:
        sys_line = f"OS {platform.system()}"
    disk = shutil.disk_usage("/")
    free_gb = disk.free / (1024 ** 3)
    vid = voice_id.get_status()
    all_f = fact_brain.list_facts(include_quarantined=True)
    quar = sum(1 for f in all_f if f.trust == fact_brain.TRUST_UNTRUSTED)
    return (
        f"[System Monitor Operator]\n"
        f"- Hardware: {sys_line} · Free Disk {free_gb:.1f} GB\n"
        f"- Voice Lock: {'ON' if vid['enabled'] else 'OFF'} "
        f"(engine={vid['active_engine'].upper()}, neural_model={'ready' if vid['neural_model_ready'] else 'missing'}, "
        f"neural_enrolled={vid['neural_enrolled']})\n"
        f"- Owner Lock: {'ON' if owner_lock.locked() else 'OFF'}\n"
        f"- Fact Brain: {len(all_f) - quar} trusted/auto · {quar} quarantined"
    )


def _run_knowledge_curator() -> str:
    from memory.memory_manager import load_memory

    mem = load_memory() or {}
    mem_keys = sum(len(v) for k, v in mem.items() if isinstance(v, dict) and k != "sessions")
    sessions = len(mem.get("sessions") or [])
    all_f = fact_brain.list_facts(include_quarantined=True)
    trusted = [f for f in all_f if f.trust == fact_brain.TRUST_TRUSTED]
    quar = [f for f in all_f if f.trust == fact_brain.TRUST_UNTRUSTED]
    preview = "\n".join(f"  ★ {f.text}" for f in trusted[-5:]) or "  (none yet)"
    return (
        f"[Knowledge Curator Operator]\n"
        f"- Local memory entries: {mem_keys} across {sessions} session(s)\n"
        f"- OpenJarvis facts: {len(all_f) - len(quar)} clean ({len(trusted)} trusted), {len(quar)} quarantined\n"
        f"- Latest trusted facts:\n{preview}"
    )


def _run_researcher(topic: str) -> str:
    q = (topic or "AI agent news").strip()
    from actions.web_search import _search
    res = _search(q)
    return f"[Research Operator — {q}]\n{str(res)[:2400]}"


def _run_news_digest(topic: str) -> str:
    from actions.web_search import _news
    res = _news(topic or "technology")
    return f"[News Digest Operator]\n{str(res)[:2400]}"


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters or {}
        action = str(p.get("action", "list") or "list").strip().lower()
        op = str(p.get("operator", "") or "").strip().lower()
        topic = str(p.get("topic", "") or "").strip()

        if action == "list":
            lines = [f"- {k}: {v['description']}" for k, v in OPERATORS.items()]
            msg = "Available OpenUltron Operators:\n" + "\n".join(lines)
        elif op == "system_monitor":
            msg = _run_system_monitor()
        elif op == "knowledge_curator":
            msg = _run_knowledge_curator()
        elif op == "researcher":
            msg = _run_researcher(topic)
        elif op == "news_digest":
            msg = _run_news_digest(topic)
        else:
            msg = f"Unknown operator '{op}'. Choose: {', '.join(OPERATORS)}."

        if player:
            try:
                player.write_log(f"JARVIS: {msg.splitlines()[0]}")
            except Exception:
                pass
        return msg
    except Exception as exc:
        return f"Operator error: {exc}"
