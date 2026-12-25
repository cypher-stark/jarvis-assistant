"""
personal_server/server.py — standalone JARVIS personal server for your Android app.

No pairing code, no QR, no session token. Your own app calls
POST /api/assistant/quick directly, and the same endpoint also works as the
backend for plugins/continuum_ask.py (set CONTINUUM_URL to this server).

Model calls go through core.gemini — deadlines, fallback ladder, and the
provider configured in JARVIS settings all apply.

Run:
    .venv/bin/python personal_server/server.py
    # or: ./start-personal-server.command

Config (env, all optional):
    PERSONAL_SERVER_HOST   bind address; default Tailscale IP if present, else 127.0.0.1
    PERSONAL_SERVER_PORT   default 8765
    PERSONAL_SERVER_KEY    optional shared key (X-App-Key header) if exposed publicly
    PERSONAL_SYSTEM_PROMPT optional assistant persona
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import gemini  # noqa: E402
from personal_server import firestore_sync  # noqa: E402

try:
    from fastapi import FastAPI, Request
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import FileResponse, JSONResponse
    import uvicorn
except ImportError as exc:
    raise SystemExit(
        "Missing server dependency: pip install fastapi 'uvicorn[standard]'"
    ) from exc

STATIC_DIR = Path(__file__).resolve().parent / "static"
HISTORY_FILE = Path.home() / ".jarvis" / "personal_server_history.json"
APP_KEY = os.environ.get("PERSONAL_SERVER_KEY", "").strip()
PORT = int(os.environ.get("PORT") or os.environ.get("PERSONAL_SERVER_PORT", "8765"))


def _tailscale_ip() -> str | None:
    ts = shutil.which("tailscale")
    if not ts:
        return None
    try:
        out = subprocess.run([ts, "ip", "-4"], capture_output=True, text=True, timeout=2)
        if out.returncode == 0:
            for line in out.stdout.splitlines():
                ip = line.strip()
                try:
                    if ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10"):
                        return ip
                except ValueError:
                    continue
    except (OSError, subprocess.SubprocessError):
        pass
    return None


HOST = os.environ.get("PERSONAL_SERVER_HOST", "").strip() or _tailscale_ip() or "127.0.0.1"

SYSTEM_PROMPT = os.environ.get(
    "PERSONAL_SYSTEM_PROMPT",
    "You are JARVIS, Mallikarjuna Verma (StarrK)'s personal AI assistant. "
    "Be direct, sharp, practical, and warm. Match the user's language "
    "(English or Hinglish). Keep short answers short; explain properly when "
    "asked. Never claim you did something you did not do. No filler intros.",
)

# thinkingLevel -> (gemini tier, timeout_ms, extra guidance)
_LEVELS = {
    "minimal": (gemini.FAST, 20_000, "Answer in 1-4 sentences unless asked for detail."),
    "medium":  (gemini.FAST, 35_000, "Give a clear, useful answer with brief structure if needed."),
    "high":    (gemini.SMART, 60_000, "Think carefully and give a thorough, well-structured answer."),
}
MAX_HISTORY = 16  # turns per device kept in memory and on disk

_lock = threading.Lock()
_histories: dict[str, list[dict]] = {}


def _load_history() -> None:
    try:
        if HISTORY_FILE.is_file():
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for device, turns in data.items():
                    if isinstance(device, str) and isinstance(turns, list):
                        _histories[device] = [
                            {"role": str(t.get("role", "")), "content": str(t.get("content", ""))}
                            for t in turns[-MAX_HISTORY:]
                            if t.get("role") in ("user", "model") and t.get("content")
                        ]
    except Exception as exc:
        print(f"[Personal Server] Could not load history: {exc}")


def _save_history() -> None:
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_histories, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(HISTORY_FILE)
    except Exception as exc:
        print(f"[Personal Server] Could not save history: {exc}")


_load_history()

app = FastAPI(title="JARVIS Personal Server", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


def _authorized(req: Request) -> bool:
    if not APP_KEY:
        return True  # no pairing by default — personal Tailscale/loopback server
    given = req.headers.get("x-app-key", "") or req.query_params.get("key", "")
    return hmac.compare_digest(given, APP_KEY)


@app.get("/health")
async def health():
    return {
        "ok": True,
        "service": "jarvis-personal-server",
        "host": HOST,
        "port": PORT,
        "url": f"http://{HOST}:{PORT}",
        "auth_enabled": bool(APP_KEY),
        "firestore_sync": firestore_sync.enabled(),
        "devices": list(_histories),
    }


@app.post("/api/assistant/quick")
async def assistant_quick(req: Request):
    """Same contract as Continuum: {"prompt", "deviceLabel", "thinkingLevel"} -> {"reply"}."""
    if not _authorized(req):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    prompt = str(body.get("prompt", "")).strip()
    if not prompt:
        return JSONResponse({"error": "Missing prompt"}, status_code=400)

    device = str(body.get("deviceLabel", "Android")).strip()[:64] or "Android"
    level = str(body.get("thinkingLevel", "minimal")).strip().lower()
    skip_fs = bool(body.get("skipFirestorePush", False))
    tier, timeout_ms, guidance = _LEVELS.get(level, _LEVELS["minimal"])

    with _lock:
        turns = _histories.setdefault(device, [])
        history = list(turns)

    # Optional Google AI Studio step 3: shared Firestore history with the Android app.
    if firestore_sync.enabled():
        remote = firestore_sync.pull_messages()
        if remote:
            history = remote

    lines = [f"SYSTEM: {SYSTEM_PROMPT}", f"STYLE: {guidance}"]
    if history:
        lines.append("RECENT CONVERSATION:")
        for turn in history:
            who = "USER" if turn["role"] == "user" else "JARVIS"
            lines.append(f"{who}: {turn['content']}")
    lines.append("USER: " + prompt)
    lines.append("JARVIS:")
    prompt_text = "\n".join(lines)

    reply = gemini.text(prompt_text, tier=tier, timeout_ms=timeout_ms, default="")
    if not reply:
        return JSONResponse(
            {"error": "No model answered — check the Gemini API key / quota or configured provider."},
            status_code=503,
        )

    with _lock:
        turns = _histories.setdefault(device, [])
        turns.extend([
            {"role": "user", "content": prompt},
            {"role": "model", "content": reply},
        ])
        _histories[device] = turns[-MAX_HISTORY:]
        _save_history()

    if firestore_sync.enabled() and not skip_fs:
        threading.Thread(
            target=lambda: (
                firestore_sync.push_message("user", prompt),
                firestore_sync.push_message("model", reply),
            ),
            daemon=True,
        ).start()

    return {"reply": reply, "deviceLabel": device, "thinkingLevel": level}


@app.get("/api/history")
async def get_history(req: Request, deviceLabel: str = "Android"):
    if not _authorized(req):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    with _lock:
        return {"deviceLabel": deviceLabel, "turns": _histories.get(deviceLabel, [])}


@app.post("/api/reset")
async def reset_history(req: Request):
    if not _authorized(req):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    try:
        body = await req.json()
    except Exception:
        body = {}
    device = str(body.get("deviceLabel", "")).strip()
    with _lock:
        if device:
            _histories.pop(device, None)
        else:
            _histories.clear()
        _save_history()
    return {"ok": True, "cleared": device or "all"}


@app.get("/")
async def app_index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    print("=" * 62)
    print("  JARVIS Personal Server — no pairing, direct app access")
    print(f"  App URL : http://{HOST}:{PORT}")
    print(f"  API     : POST http://{HOST}:{PORT}/api/assistant/quick")
    print(f"  Auth    : {'X-App-Key required' if APP_KEY else 'off (personal network)'}")
    print("=" * 62)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
