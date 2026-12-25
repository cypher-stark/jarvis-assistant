"""Hybrid Auto-Offline Ollama AI Engine for JARVIS.

Modes:
  - "auto"   (default): Uses Gemini Live when online & connected; automatically
                        falls back to local Ollama when offline, disconnected,
                        or Gemini quota is exhausted — and returns to Live once
                        connectivity comes back.
  - "ollama": Always uses local Ollama (100% private / offline).
  - "live":   Prefers Gemini Live (still falls back to Ollama if disconnected).

Features:
  - Cached non-blocking internet probe (`is_internet_available`).
  - Auto-starts `ollama serve` if stopped (`ensure_ollama_running`).
  - Smart model routing: `qwen2.5-coder:7b` for code, `qwen3.5:4b` (`think=False`)
    for everyday chat/reasoning.
  - Shared SQLite conversation context across Online ↔ Offline switches.
  - Lightweight local tool router so apps, PDFs, volume, brightness, calendar,
    math, and memory keep working even with zero internet.
"""

from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.request
from typing import Any

from core import chat_history

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
CHAT_MODEL = "qwen3.5:4b"
CODER_MODEL = "qwen2.5-coder:7b"

VALID_MODES = ("auto", "ollama", "live")

_CODE_RE = re.compile(
    r"\b(code|cpp|c\+\+|python|java|javascript|typescript|react|sql|bash|shell|"
    r"script|function|class|algorithm|bug|error|regex|api|html|css|rust|go|"
    r"armstrong|fibonacci|palindrome|sort|binary search)\b",
    re.IGNORECASE,
)

_MODE = "auto"  # "auto" | "ollama" | "live"
_mode_lock = threading.Lock()

_net_lock = threading.Lock()
_net_cache: tuple[float, bool] = (0.0, True)


# ── Mode management ───────────────────────────────────────────────────────────
def get_mode() -> str:
    with _mode_lock:
        return _MODE


def set_mode(mode: str) -> str:
    global _MODE
    norm = (mode or "").strip().lower()
    if norm in ("ollama", "offline", "local"):
        chosen = "ollama"
    elif norm in ("live", "online", "gemini"):
        chosen = "live"
    else:
        chosen = "auto"
    with _mode_lock:
        _MODE = chosen
    return chosen


def toggle_mode() -> str:
    """Cycle cleanly: auto -> ollama -> live -> auto."""
    order = VALID_MODES
    cur = get_mode()
    idx = order.index(cur) if cur in order else 0
    return set_mode(order[(idx + 1) % len(order)])


def effective_mode(*, live_connected: bool = False, check_network: bool = True) -> str:
    """Return active execution engine: 'live' or 'ollama'."""
    mode = get_mode()
    if mode == "ollama":
        return "ollama"
    if not live_connected:
        return "ollama"
    if mode == "auto" and check_network and not is_internet_available():
        return "ollama"
    return "live"


def mode_label(mode: str | None = None) -> str:
    m = mode or get_mode()
    if m == "ollama":
        return "OLLAMA OFFLINE"
    if m == "live":
        return "ONLINE (LIVE)"
    return "AUTO (HYBRID)"


# ── Connectivity & Ollama daemon checks ───────────────────────────────────────
def is_internet_available(max_age: float = 5.0, timeout: float = 1.0) -> bool:
    """Fast, cached TCP connectivity probe (no DNS hang, thread-safe)."""
    global _net_cache
    now = time.monotonic()
    with _net_lock:
        ts, cached = _net_cache
        if now - ts < max_age:
            return cached

    ok = False
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        sock = None
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
            ok = True
            break
        except OSError:
            continue
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    with _net_lock:
        _net_cache = (now, ok)
    return ok


def is_available(timeout: float = 1.2) -> bool:
    try:
        with urllib.request.urlopen(OLLAMA_TAGS_URL, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_ollama_running(timeout: int = 12) -> bool:
    """Return True if Ollama API responds, attempting auto-start if stopped."""
    if is_available(timeout=1.0):
        return True
    try:
        from core.llm_client import ensure_ollama_running as _llm_ensure

        return bool(_llm_ensure(timeout=timeout))
    except Exception:
        return is_available(timeout=1.0)


def pick_model(prompt: str) -> str:
    return CODER_MODEL if _CODE_RE.search(prompt or "") else CHAT_MODEL


# ── Shared history context (Online ↔ Offline continuity) ─────────────────────
def _recent_context(limit: int = 6) -> list[dict[str, str]]:
    """Load recent user/assistant turns from SQLite so switching keeps context."""
    try:
        rows = chat_history.recent_messages(limit=limit)
    except Exception:
        return []
    msgs: list[dict[str, str]] = []
    for row in rows:
        role = str(row.get("role") or "").lower()
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        mapped = "assistant" if role in ("jarvis", "assistant", "jarvis") else "user"
        msgs.append({"role": mapped, "content": content[:800]})
    return msgs


# ── Lightweight local tool router (works 100% offline) ────────────────────────
_OPEN_APP_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start)\s+([a-zA-Z0-9][a-zA-Z0-9 .+\-]{1,40})$"
    r"|^([a-zA-Z0-9][a-zA-Z0-9 .+\-]{1,40})\s+(?:kholo|khol|chalu karo|open karo)$",
    re.IGNORECASE,
)
_PDF_RE = re.compile(
    r"\b(?:make|create|generate|build|bnao|banao)\b.*\bpdf\b|\bpdf\b.*\b(?:make|create|generate|bnao|banao)\b",
    re.IGNORECASE,
)
_VOL_NUM_RE = re.compile(r"\bvolume\b.*?\b(\d{1,3})\s*%?", re.IGNORECASE)
_BRI_NUM_RE = re.compile(r"\bbrightness\b.*?\b(\d{1,3})\s*%?", re.IGNORECASE)
_CALC_RE = re.compile(r"^(?:calc|calculate|solve)\s+([0-9+\-*/().,^\s%a-zA-Z_]+)$", re.IGNORECASE)
_PURE_MATH_RE = re.compile(r"^\s*[\d\s+\-*/().^%]+\s*$")
_RECALL_RE = re.compile(
    r"^(?:what do you remember about|recall|memory search)\s+(.+)$",
    re.IGNORECASE,
)


def _strip_pdf_topic(text: str) -> str:
    cleaned = re.sub(
        r"\b(please|can you|could you|make|create|generate|build|a|an|the|me|for|on|about|of|to|pdf|bnao|banao|aur|and|open|karo|kro|it)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .:-")
    return cleaned or "JARVIS Offline Notes"


def try_local_tool(text: str, player=None) -> dict[str, Any] | None:
    """Handle common local macOS/JARVIS tasks directly without cloud access.

    Returns ``{"tool": name, "reply": str}`` if matched and executed, else None.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    low = raw.lower()

    # 1) Create PDF (uses local Ollama + ReportLab when offline!)
    if _PDF_RE.search(raw):
        topic = _strip_pdf_topic(raw)
        try:
            from plugins import pdf_maker

            reply = pdf_maker.run(
                {"title": topic.title(), "research": True, "open_after": True},
                player=player,
            )
            return {"tool": "pdf_maker", "reply": reply}
        except Exception as exc:
            return {"tool": "pdf_maker", "reply": f"Offline PDF failed: {exc}"}

    # 2) Open macOS app
    m = _OPEN_APP_RE.match(raw)
    if m:
        app_name = (m.group(1) or m.group(2) or "").strip()
        if app_name and app_name.lower() not in ("pdf", "it", "this", "file", "tab"):
            try:
                from actions.open_app import open_app

                reply = open_app(parameters={"app_name": app_name}, player=player)
                return {"tool": "open_app", "reply": str(reply)}
            except Exception as exc:
                return {"tool": "open_app", "reply": f"Could not open {app_name}: {exc}"}

    # 3) Exact math via safe OpenJarvis calculator
    cm = _CALC_RE.match(raw)
    if cm or (_PURE_MATH_RE.match(raw) and any(op in raw for op in "+-*/^")):
        expr = (cm.group(1) if cm else raw).replace("^", "**").strip()
        try:
            from plugins import openjarvis_suite

            reply = openjarvis_suite.run({"action": "calc", "expression": expr}, player=player)
            return {"tool": "calc", "reply": str(reply)}
        except Exception:
            pass

    # 4) Volume / Brightness / Dark Mode / Screenshot
    if any(k in low for k in ("volume", "mute", "unmute", "brightness", "dark mode", "light mode", "screenshot")):
        try:
            from actions.computer_settings import computer_settings

            params: dict[str, Any] | None = None
            if "unmute" in low:
                params = {"action": "unmute"}
            elif "mute" in low:
                params = {"action": "mute"}
            elif (vm := _VOL_NUM_RE.search(raw)):
                params = {"action": "volume_set", "value": max(0, min(100, int(vm.group(1))))}
            elif "volume" in low and any(w in low for w in ("up", "increase", "badhao", "louder", "high")):
                params = {"action": "volume_up"}
            elif "volume" in low and any(w in low for w in ("down", "decrease", "kam", "lower", "quiet")):
                params = {"action": "volume_down"}
            elif (bm := _BRI_NUM_RE.search(raw)):
                params = {"action": "brightness_set", "value": max(0, min(100, int(bm.group(1))))}
            elif "brightness" in low and any(w in low for w in ("up", "increase", "badhao")):
                params = {"action": "brightness_up"}
            elif "brightness" in low and any(w in low for w in ("down", "decrease", "kam")):
                params = {"action": "brightness_down"}
            elif "dark mode" in low or "light mode" in low:
                params = {"action": "dark_mode"}
            elif "screenshot" in low:
                params = {"action": "screenshot"}

            if params:
                reply = computer_settings(parameters=params, player=player)
                return {"tool": "computer_settings", "reply": str(reply)}
        except Exception as exc:
            return {"tool": "computer_settings", "reply": f"Setting failed: {exc}"}

    # 5) Calendar / Reminders (local macOS SQLite / EventKit)
    if any(k in low for k in ("calendar", "my schedule", "today's meetings", "upcoming events", "reminders")):
        try:
            from plugins import apple_calendar

            cal_mode = "reminders" if "reminder" in low else "upcoming"
            reply = apple_calendar.run({"mode": cal_mode, "days_ahead": 7}, player=player)
            return {"tool": "apple_calendar", "reply": str(reply)}
        except Exception as exc:
            return {"tool": "apple_calendar", "reply": f"Calendar unavailable: {exc}"}

    # 5b) Grounded self-awareness (offline, read-only — never mutates settings)
    if any(k in low for k in (
        "your settings", "your status", "who are you", "what can you do",
        "your capabilities", "are you muted", "voice lock", "noise gate",
        "diagnostics", "tumhare settings", "tum kya kar sakte", "apne settings",
    )):
        try:
            from core import self_awareness as _sa
            if "settings" in low:
                act = "settings"
            elif "capabilit" in low or "what can you do" in low or "kar sakte" in low:
                act = "capabilities"
            elif "diagnostic" in low or "permission" in low:
                act = "diagnostics"
            else:
                act = "status"
            return {"tool": "self_awareness", "reply": _sa.describe(act)}
        except Exception as exc:
            return {"tool": "self_awareness", "reply": f"Self-check unavailable: {exc}"}

    # 5c) Personal document recall (offline local RAG)
    if any(k in low for k in ("in my documents", "in my files", "my notes", "my pdf",
                              "search my files", "find in my documents", "mere documents")):
        try:
            from core import personal_rag
            q = re.sub(r"^(?:please\s+)?(?:find|search|look for|check|tell me about)\s+", "", raw,
                       flags=re.IGNORECASE).strip()
            res = personal_rag.search(q)
            if not res.get("matches"):
                return {"tool": "personal_rag", "reply": f"No local document passages matched '{q[:80]}'."}
            lines = [f"Found {len(res['matches'])} relevant passage(s) in your files:"]
            for m in res["matches"]:
                lines.append(f"- {m['path']}: {m['text']}")
            return {"tool": "personal_rag", "reply": "\n".join(lines)}
        except Exception as exc:
            return {"tool": "personal_rag", "reply": f"Document search failed: {exc}"}

    # 5d) Explicit user correction / standing rule (offline self-critique)
    if re.match(r"^(?:please\s+)?(?:remember|note|yaad\s+rakho)\s*:", raw, re.IGNORECASE):
        try:
            from core import critique
            entry = critique.observe_user_correction(raw)
            return {"tool": "self_critique", "reply": (
                f"Noted: {entry['lesson']}" if entry else "Noted, but nothing durable to save."
            )}
        except Exception as exc:
            return {"tool": "self_critique", "reply": f"Could not save that rule: {exc}"}

    # 6) Memory recall
    rm = _RECALL_RE.match(raw)
    if rm:
        try:
            from plugins import brain_memory

            reply = brain_memory.run({"action": "search", "query": rm.group(1).strip()}, player=player)
            return {"tool": "brain_memory", "reply": str(reply)}
        except Exception:
            pass

    return None


# ── Generation API ────────────────────────────────────────────────────────────
def _self_state_block() -> str:
    """Grounded self-awareness + operating lessons + critiques (offline)."""
    try:
        from core import self_awareness
        from core import reasoning
        from core import critique
        return (self_awareness.format_for_prompt()
                + reasoning.lessons_block()
                + critique.format_for_prompt())
    except Exception:
        return ""


def _post_chat(messages: list[dict[str, str]], model: str, *, num_predict: int, timeout: int) -> str:
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.35, "num_predict": int(num_predict)},
        "messages": messages,
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return ((data.get("message") or {}).get("content") or "").strip()


def ask_raw(
    prompt: str,
    *,
    model: str | None = None,
    system: str = "",
    timeout: int = 45,
    num_predict: int = 1024,
) -> str:
    """Stateless local Ollama generation (returns '' on failure)."""
    text = (prompt or "").strip()
    if not text or not ensure_ollama_running(timeout=10):
        return ""
    chosen = model or pick_model(text)
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    msgs.append({"role": "user", "content": text})
    try:
        return _post_chat(msgs, chosen, num_predict=num_predict, timeout=timeout)
    except Exception:
        return ""


def ask(
    prompt: str,
    *,
    model: str | None = None,
    timeout: int = 45,
    include_history: bool = True,
    num_predict: int = 1024,
    save: bool = True,
) -> dict[str, Any]:
    """Ask local Ollama with shared SQLite context & auto-save history."""
    text = (prompt or "").strip()
    if not text:
        return {"ok": False, "error": "Empty prompt"}

    chosen = model or pick_model(text)
    if not ensure_ollama_running(timeout=12):
        return {
            "ok": False,
            "error": "Ollama server is not running. Start Ollama or run `ollama serve`.",
            "model": chosen,
        }

    t0 = time.monotonic()
    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "You are JARVIS, a crisp, calm, high-signal personal AI assistant running "
                "locally offline on macOS. Match the user's language (English or Hinglish). "
                "Show code directly inside fenced backticks (```lang ... ```). "
                "Format answers cleanly with short bullets. Be honest if live web data is unavailable offline. "
                "Never guess your own settings, permissions or voice-lock status — use the "
                "[SELF STATE] facts below, and never try to reset or re-enroll your voice identity.\n\n"
                + _self_state_block()
            ),
        }
    ]
    if include_history:
        messages.extend(_recent_context(limit=6))
    messages.append({"role": "user", "content": text})

    try:
        reply = _post_chat(messages, chosen, num_predict=num_predict, timeout=timeout)
        ms = int((time.monotonic() - t0) * 1000)
        if save and reply:
            chat_history.save_message("user", text, engine="ollama", model=chosen)
            chat_history.save_message("jarvis", reply, engine="ollama", model=chosen, latency_ms=ms)
        return {"ok": True, "reply": reply, "model": chosen, "latency_ms": ms}
    except Exception as exc:
        return {"ok": False, "error": f"Ollama unavailable: {exc}", "model": chosen}
