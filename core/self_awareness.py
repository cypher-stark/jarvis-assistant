"""Grounded self-awareness for JARVIS — read-only view of its own state.

Everything here comes from the real running system: config (whitelisted,
non-secret keys only), voice lock, noise gate, mic/HUD state, permissions,
installed tools and durable memory. No API keys, tokens or embeddings ever
enter the snapshot, the prompt block or a spoken reply.

Used by:
  * main.py — injects `[SELF STATE]` into the live system instruction
  * core/ollama_brain.py — injects the same block offline
  * actions/self_awareness.py — on-demand tool for live introspection
"""

from __future__ import annotations

import os
import platform
import re
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from memory import config_manager

BASE = Path(__file__).resolve().parent.parent
_START_T = time.monotonic()

# Only these non-secret config keys are ever read or reported. Anything holding
# a credential (gemini_api_key, tokens, passwords, ...) is excluded by design.
SAFE_SETTING_KEYS: tuple[str, ...] = (
    "assistant_name", "user_name", "voice_name", "wake_word_enabled",
    "push_to_talk_enabled", "hud_style", "ui_scale", "ui_color",
    "thinking_enabled", "proactive_audio", "media_resolution",
    "morning_brief_enabled", "owner_lock_enabled", "llm_mode",
)

_SECRET_VALUE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{20,}|sk-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"Bearer\s+[A-Za-z0-9._\-]{16,})",
    re.IGNORECASE,
)


def _scrub(value: Any) -> Any:
    """Last line of defence: never emit anything that looks like a secret."""
    if isinstance(value, str):
        return _SECRET_VALUE.sub("[REDACTED]", value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()
                if not any(t in k.lower() for t in ("key", "token", "secret", "password"))}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def safe_settings() -> dict[str, Any]:
    """Read only whitelisted, non-secret settings from config."""
    try:
        cfg = config_manager.load_api_keys()
        if not isinstance(cfg, dict):
            return {}
        return _scrub({k: cfg[k] for k in SAFE_SETTING_KEYS if k in cfg})
    except Exception:
        return {}


@lru_cache(maxsize=1)
def _discovered_tool_names() -> tuple[str, ...]:
    """Cached exact model-visible catalog; local_only plugins stay out."""
    try:
        base = Path(__file__).resolve().parents[1]
        from core.action_loader import discover_actions
        from core.plugin_loader import discover_plugins
        acts = discover_actions(actions_dir=base / "actions")
        plugs = discover_plugins(plugins_dir=base / "plugins",
                                 core_tool_names=acts.names())
        names = [str(d.get("name")) for d in acts.get_tool_declarations()]
        names += [str(d.get("name")) for d in plugs.get_tool_declarations()]
        return tuple(sorted(set(n for n in names if n)))
    except Exception:
        return ()


def _tool_names(player: Any = None) -> list[str]:
    getter = getattr(player, "get_tool_catalog", None) if player else None
    if callable(getter):
        try:
            decls = getter() or []
            return sorted(str(d.get("name")) for d in decls
                          if isinstance(d, dict) and d.get("name"))
        except Exception:
            pass
    return list(_discovered_tool_names())


def snapshot(player: Any = None, runtime: dict[str, Any] | None = None,
             tool_names: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
    """Build a complete, truthful, secret-free snapshot of JARVIS right now."""
    rt = dict(runtime or {})
    # Pull live values off the UI object when the caller didn't pass them.
    for key in ("muted", "awake", "wake_enabled", "ptt", "state", "engine"):
        if key not in rt and player is not None:
            val = getattr(player, key, None)
            if val is not None:
                rt[key] = val

    try:
        from core import voice_id
        vid = voice_id.get_status()
        voice = {
            "enabled": bool(vid.get("enabled")),
            "engine": vid.get("active_engine"),
            "grade": vid.get("quality_grade"),
            "templates": vid.get("segments"),
            "speech_seconds": vid.get("speech_seconds"),
            "threshold": vid.get("threshold"),
            "model_ready": bool(vid.get("neural_model_ready")),
            "calibrating": bool(vid.get("calibrating")),
        }
    except Exception as exc:
        voice = {"error": str(exc)}

    try:
        from core import owner_lock
        owner = {"locked": bool(owner_lock.locked())}
    except Exception:
        owner = {}

    try:
        from core import fact_brain
        facts = len(fact_brain.list_facts(include_quarantined=False))
    except Exception:
        facts = None

    try:
        from core import ollama_brain
        offline_mode = ollama_brain.get_mode()
    except Exception:
        offline_mode = None

    try:
        from core import critique
        critiques = len(critique.recent(200))
    except Exception:
        critiques = None

    try:
        from core import personal_rag
        docs = personal_rag.status()
    except Exception:
        docs = {}

    try:
        from core.voice_gate import VoiceGate
        gate = VoiceGate().stats()
    except Exception:
        try:
            gate = dict(rt.get("voice_gate") or {})
        except Exception:
            gate = {}

    try:
        from plugins.mac_commander import check_permissions
        perms = check_permissions()
    except Exception:
        perms = {}

    settings = safe_settings()
    tools = sorted(set(str(n) for n in tool_names)) if tool_names is not None else _tool_names(player)
    enabled_plugins: list[str] = []
    try:
        getter = getattr(player, "get_plugins", None) if player else None
        if callable(getter):
            enabled_plugins = [p["name"] for p in (getter() or [])
                               if isinstance(p, dict) and p.get("enabled") and p.get("valid")]
    except Exception:
        pass

    snap: dict[str, Any] = {
        "identity": {
            "name": settings.get("assistant_name") or "JARVIS",
            "user": settings.get("user_name") or "",
            "platform": f"{platform.system()} {platform.release()}".strip(),
            "uptime_sec": round(time.monotonic() - _START_T, 1),
        },
        "runtime": {
            "engine": rt.get("engine", "gemini"),
            "state": rt.get("state", "LISTENING"),
            "muted": bool(rt.get("muted", False)),
            "awake": bool(rt.get("awake", True)),
            "wake_enabled": bool(rt.get("wake_enabled", False)),
            "ptt": bool(rt.get("ptt", False)),
            "offline_mode": offline_mode,
            "dashboard_port": 8000,
        },
        "voice": voice,
        "noise_and_speaker_gate": gate,
        "owner_lock": owner,
        "permissions": perms,
        "settings": settings,
        "memory": {"trusted_facts": facts, "critiques": critiques},
        "personal_documents": docs,
        "tools": {"count": len(tools), "names": tools, "enabled_plugins": enabled_plugins},
    }
    return _scrub(snap)


def format_for_prompt(
    player: Any = None,
    runtime: dict[str, Any] | None = None,
    snap: dict[str, Any] | None = None,
    tool_names: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Compact `[SELF STATE]` block injected into the model's system instruction."""
    s = snap or snapshot(player, runtime, tool_names=tool_names)
    ident, rt, voice, gate = s["identity"], s["runtime"], s["voice"], s["noise_and_speaker_gate"]
    perms, settings, mem, tools = s["permissions"], s["settings"], s["memory"], s["tools"]
    flags = (
        f"state={rt['state']}, muted={rt['muted']}, awake={rt['awake']}, "
        f"wake_word={rt['wake_enabled']}, push_to_talk={rt['ptt']}, "
        f"engine={rt['engine']}, offline_mode={rt['offline_mode'] or 'auto'}"
    )
    voice_txt = (
        f"Voice Lock {'ON' if voice.get('enabled') else 'OFF'}, "
        f"grade={voice.get('grade') or 'NONE'}, engine={voice.get('engine') or 'none'}, "
        f"threshold={voice.get('threshold') or 'N/A'}"
    )
    gate_txt = (
        f"Noise Gate {'ON' if gate.get('noise_gate') else 'OFF'}, "
        f"Silero VAD {'ON' if gate.get('silero_vad') else 'OFF'}"
    )
    perm_txt = (
        f"Accessibility={perms.get('accessibility', 'unknown')}, "
        f"Screen Recording={perms.get('screen_recording', 'unknown')}"
    ) if perms else "macOS permissions unknown"
    cfg_txt = ", ".join(f"{k}={v}" for k, v in settings.items()
                        if k not in ("api_keys",) and v is not None) or "defaults"
    return (
        "[SELF STATE — live facts about you, not guesses]\n"
        f"You are {ident['name']} on {ident['platform']} (up {ident['uptime_sec']}s), "
        f"dashboard on 127.0.0.1:{rt['dashboard_port']}. Local-only desktop control needs no passcode.\n"
        f"Runtime: {flags}.\n"
        f"Voice identity: {voice_txt}. {gate_txt}.\n"
        f"Memory: {mem['trusted_facts'] if mem['trusted_facts'] is not None else '?'} trusted facts. "
        f"Tools: {tools['count']} available. {perm_txt}.\n"
        f"Current settings: {cfg_txt}.\n"
        "Voice enrollment, calibration and voice-lock are local HUD controls — "
        "read this block for their status, never try to change or repair them yourself.\n\n"
    )


def describe(action: str = "status", player: Any = None,
             runtime: dict[str, Any] | None = None) -> str:
    """Natural-language answers for the `self_awareness` tool and offline router."""
    act = (action or "status").strip().lower()
    s = snapshot(player, runtime)
    ident, rt, voice, gate = s["identity"], s["runtime"], s["voice"], s["noise_and_speaker_gate"]
    settings, tools, mem, perms = s["settings"], s["tools"], s["memory"], s["permissions"]

    if act in ("status", "state", "self"):
        return (
            f"I am {ident['name']} on {ident['platform']}, running {rt['engine']} "
            f"({rt['state']}, {'muted' if rt['muted'] else 'mic live'}, "
            f"{'awake' if rt['awake'] else 'asleep'}). "
            f"Voice Lock {'ON' if voice.get('enabled') else 'OFF'} "
            f"({voice.get('grade') or 'no grade'}, {voice.get('templates') or 0} templates, "
            f"threshold {voice.get('threshold') or 'N/A'}), "
            f"Noise Gate {'ON' if gate.get('noise_gate') else 'OFF'}, "
            f"Silero VAD {'ON' if gate.get('silero_vad') else 'OFF'}. "
            f"{tools['count']} tools, {mem['trusted_facts'] if mem['trusted_facts'] is not None else '?'} "
            f"trusted facts, {len(tools['enabled_plugins'])} active plugins."
        )
    if act in ("settings", "config", "preferences"):
        if not settings:
            return "No custom settings saved yet — I am running on defaults."
        items = ", ".join(f"{k}: {v}" for k, v in settings.items() if v is not None)
        return f"My current non-secret settings — {items}."
    if act in ("capabilities", "tools", "can_you"):
        return (
            f"I have {tools['count']} live tools covering full Mac control (apps, windows, "
            "clicks, typing, Spotlight, whole-Mac file search, files, shell/terminal, "
            "screen and camera, browser, calendar, messaging, memory and desktop HUD). "
            "Active tools: " + ", ".join(tools["names"]) + "."
        )
    if act in ("diagnostics", "health", "permissions"):
        return (
            f"Engine={rt['engine']}, offline_mode={rt['offline_mode']}, "
            f"Voice model ready={voice.get('model_ready')}, "
            f"noise_floor_rms={gate.get('noise_floor_rms')}, "
            f"dropped_noise_frames={gate.get('dropped_noise_frames')}, "
            f"dropped_non_owner={gate.get('dropped_non_owner')}, "
            f"accepted_owner={gate.get('accepted_owner')}, "
            f"Accessibility={perms.get('accessibility', 'unknown')}, "
            f"Screen Recording={perms.get('screen_recording', 'unknown')}."
        )
    if act in ("memory", "facts"):
        return (f"I hold {mem['trusted_facts'] if mem['trusted_facts'] is not None else '?'} "
                f"trusted facts and {mem.get('critiques') if mem.get('critiques') is not None else '?'} "
                "self-critique lessons in my durable brain.")
    if act in ("critiques", "lessons", "mistakes"):
        try:
            from core import critique
            items = critique.recent(6)
            if not items:
                return "No self-critique lessons recorded yet."
            return "My recorded lessons:\n" + "\n".join(f"- {e['lesson']}" for e in items)
        except Exception as exc:
            return f"Self-critique journal unavailable: {exc}"
    if act in ("documents", "personal_rag"):
        d = s.get("personal_documents") or {}
        if not d.get("indexed"):
            return "No personal document index built yet; it builds on the first search."
        return (f"Personal document index: {d.get('chunks', 0)} passages from "
                f"{d.get('files', 0)} files, {d.get('age_hours', '?')}h old "
                f"(stale={d.get('stale', '?')}).")
    if act == "plan":
        try:
            from core import plan_board
            d = plan_board.PLAN_BOARD.to_dict()
            if not d["steps"]:
                return "No active multi-step plan right now."
            return (f"Active plan: {d['done']}/{d['total']} done — "
                    + "; ".join(f"{i}. [{s['status']}] {s['label']}"
                                for i, s in enumerate(d["steps"], 1)))
        except Exception as exc:
            return f"Plan state unavailable: {exc}"
    if act in ("reasoning", "thinking"):
        try:
            from core import reasoning
            wm = reasoning.WORKING_MEMORY.format_prompt_block().strip()
            lessons = "; ".join(reasoning.OPERATING_LESSONS)
            return (wm + "\n" if wm else "No active multi-step goal right now.\n") + f"Operating lessons: {lessons}"
        except Exception as exc:
            return f"Reasoning state unavailable: {exc}"
    if act in ("work", "todo", "pending", "check_work"):
        try:
            return _check_work_for_user()
        except Exception as exc:
            return f"Work check unavailable: {exc}"
    return ("Unknown self_awareness action. Use status, settings, capabilities, "
            "diagnostics, memory, reasoning or work.")


def _check_work_for_user() -> str:
    """Proactive scan: what needs attention on this Mac / in JARVIS right now."""
    items: list[str] = []

    # 1) Voice calibration health
    try:
        from core import voice_id
        vid = voice_id.get_status()
        if not vid.get("enabled"):
            items.append("Voice Lock is OFF — calibrate your voice from the HUD for owner-lock.")
        elif vid.get("quality_grade") in (None, "NONE"):
            items.append("Voice print not enrolled — run 60s calibration from HUD.")
    except Exception:
        items.append("Voice system status unknown.")

    # 2) Test health
    try:
        import subprocess
        r = subprocess.run(
            [str(BASE / ".venv" / "bin" / "python"), "-m", "unittest", "discover",
             "-s", "tools", "-p", "test_*.py"],
            capture_output=True, text=True, timeout=60,
        )
        if "FAILED" in r.stdout or "ERROR" in r.stdout:
            items.append("Some tests are failing — run `./jarvis compile` and check `./jarvis log`.")
    except Exception:
        pass

    # 3) Personal document index staleness
    try:
        from core import personal_rag
        d = personal_rag.status()
        if d.get("stale"):
            items.append("Personal document index is stale — run a search to reindex.")
    except Exception:
        pass

    # 4) Self-improvement opportunities
    try:
        from core import self_improvement as si
        findings = si.scan_improvements()
        if findings:
            items.append(f"{len(findings)} code improvement(s) found — use self_improvement scan/apply.")
    except Exception:
        pass

    # 5) Memory facts count
    try:
        from core import fact_brain
        n = len(fact_brain.list_facts())
        if n == 0:
            items.append("No durable facts saved yet — I can remember things you tell me.")
    except Exception:
        pass

    # 6) macOS permissions
    try:
        from plugins.mac_commander import check_permissions
        perms = check_permissions()
        if perms.get("accessibility") != True:
            items.append("Accessibility permission not granted — System Settings → Privacy & Security.")
        if perms.get("screen_recording") != True:
            items.append("Screen Recording permission not granted — needed for vision/screenshot.")
    except Exception:
        pass

    if not items:
        return ("Everything looks good right now — no pending work for you. "
                "I'm listening whenever you need something.")
    return ("Here's what needs your attention:\n" + "\n".join(f"• {i}" for i in items))

