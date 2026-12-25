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

import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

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


_TAILSCALE_IP = _tailscale_ip()
HOST = os.environ.get("PERSONAL_SERVER_HOST", "").strip() or _TAILSCALE_IP or "127.0.0.1"
TAILNET_ONLY = (
    os.environ.get("PERSONAL_SERVER_TAILNET_ONLY", "").strip() == "1"
    and _TAILSCALE_IP is not None
)
_TAILNET_NET = ipaddress.ip_network("100.64.0.0/10")


def _tailnet_allowed(req: Request) -> bool:
    """Loopback (desktop JARVIS) or a Tailscale tailnet address arriving on the Tailscale interface."""
    who = getattr(getattr(req, "client", None), "host", "") or ""
    try:
        ip = ipaddress.ip_address(who)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if ip not in _TAILNET_NET:
        return False
    # Guard against shared Wi-Fi / ISP CGNAT addresses in 100.64.0.0/10 arriving on en0:
    # when socket local address is known and not wildcard, require loopback or the exact Tailscale IP.
    server_meta = req.scope.get("server") if isinstance(getattr(req, "scope", None), dict) else None
    if server_meta and len(server_meta) >= 1:
        local_ip = str(server_meta[0] or "").strip()
        if local_ip and local_ip not in ("0.0.0.0", "::", "testserver", _TAILSCALE_IP or ""):
            try:
                if not ipaddress.ip_address(local_ip).is_loopback:
                    return False
            except ValueError:
                pass
    return True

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
MAX_DEVICES = 50
MAX_PROMPT_CHARS = 32_000

_lock = threading.Lock()
_histories: dict[str, list[dict]] = {}
_auth_fails: dict[str, list[float]] = {}
_auth_lock = threading.Lock()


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
        try:
            os.chmod(HISTORY_FILE.parent, 0o700)
        except OSError:
            pass
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_histories, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(HISTORY_FILE)
        try:
            os.chmod(HISTORY_FILE, 0o600)
        except OSError:
            pass
    except Exception as exc:
        print(f"[Personal Server] Could not save history: {exc}")


_load_history()

_ALLOWED_ORIGINS = [
    o.strip() for o in os.environ.get("PERSONAL_SERVER_ALLOWED_ORIGINS", "").split(",")
    if o.strip()
]

app = FastAPI(title="JARVIS Personal Server", version="1.0", docs_url=None, redoc_url=None)
if _ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-App-Key", "Authorization"],
    )


@app.middleware("http")
async def _security_headers_and_origin(req: Request, call_next):
    if req.url.path.startswith("/api/"):
        sfs = str(req.headers.get("sec-fetch-site") or "").strip().lower()
        origin = str(req.headers.get("origin") or "").strip()
        if sfs == "cross-site":
            return JSONResponse({"error": "Cross-origin request blocked"}, status_code=403)
        if origin:
            if origin.lower() == "null":
                return JSONResponse({"error": "Cross-origin request blocked"}, status_code=403)
            if origin not in _ALLOWED_ORIGINS:
                orig_host = (urlparse(origin).hostname or "").lower()
                req_host = str(req.headers.get("host") or "").split(":")[0].strip("[]").lower()
                if orig_host not in {"127.0.0.1", "localhost", "::1", HOST.lower(), req_host}:
                    return JSONResponse({"error": "Cross-origin request blocked"}, status_code=403)
    resp = await call_next(req)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if req.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


def _clean_device(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9 _.\-]", "", str(raw or "")).strip()[:64]
    return cleaned or "Android"


def _blocked_for(who: str) -> float:
    now = time.time()
    with _auth_lock:
        tries = [t for t in _auth_fails.get(who, []) if now - t < 300.0]
        _auth_fails[who] = tries
        if len(tries) < 6:
            return 0.0
        return max(0.0, 300.0 - (now - tries[-1]))


def _authorized(req: Request) -> tuple[bool, int]:
    if not APP_KEY:
        return True, 200  # no pairing by default — personal Tailscale/loopback server
    who = getattr(getattr(req, "client", None), "host", "") or "unknown"
    wait = _blocked_for(who)
    if wait > 0:
        return False, 429
    given = (
        req.headers.get("x-app-key", "")
        or req.headers.get("authorization", "").removeprefix("Bearer ")
    ).strip()
    if given and secrets.compare_digest(given, APP_KEY):
        with _auth_lock:
            _auth_fails.pop(who, None)
        return True, 200
    with _auth_lock:
        _auth_fails.setdefault(who, []).append(time.time())
    return False, 401


@app.middleware("http")
async def _tailnet_guard(req: Request, call_next):
    if TAILNET_ONLY and not _tailnet_allowed(req):
        return JSONResponse({"error": "Forbidden — tailnet only"}, status_code=403)
    return await call_next(req)


@app.get("/health")
async def health():
    return {
        "ok": True,
        "service": "jarvis-personal-server",
        "host": HOST,
        "port": PORT,
        "url": f"http://{HOST}:{PORT}",
        "auth_enabled": bool(APP_KEY),
        "tailnet_only": TAILNET_ONLY,
        "firestore_sync": firestore_sync.enabled(),
        "devices": list(_histories),
    }


@app.post("/api/assistant/quick")
async def assistant_quick(req: Request):
    """Same contract as Continuum: {"prompt", "deviceLabel", "thinkingLevel"} -> {"reply"}."""
    ok, code = _authorized(req)
    if not ok:
        msg = "Too many attempts" if code == 429 else "Unauthorized"
        return JSONResponse({"error": msg}, status_code=code)
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    prompt = str(body.get("prompt", "")).strip()
    if not prompt:
        return JSONResponse({"error": "Missing prompt"}, status_code=400)
    if len(prompt) > MAX_PROMPT_CHARS:
        return JSONResponse({"error": f"Prompt too long (max {MAX_PROMPT_CHARS} chars)"}, status_code=413)

    device = _clean_device(body.get("deviceLabel", "Android"))
    level = str(body.get("thinkingLevel", "minimal")).strip().lower()
    skip_fs = bool(body.get("skipFirestorePush", False))
    tier, timeout_ms, guidance = _LEVELS.get(level, _LEVELS["minimal"])

    with _lock:
        if device not in _histories and len(_histories) >= MAX_DEVICES:
            oldest = next(iter(_histories))
            _histories.pop(oldest, None)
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
    ok, code = _authorized(req)
    if not ok:
        return JSONResponse({"error": "Too many attempts" if code == 429 else "Unauthorized"}, status_code=code)
    clean_dev = _clean_device(deviceLabel)
    with _lock:
        return {"deviceLabel": clean_dev, "turns": _histories.get(clean_dev, [])}


@app.post("/api/reset")
async def reset_history(req: Request):
    ok, code = _authorized(req)
    if not ok:
        return JSONResponse({"error": "Too many attempts" if code == 429 else "Unauthorized"}, status_code=code)
    try:
        body = await req.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    device = _clean_device(body.get("deviceLabel", "")) if str(body.get("deviceLabel", "")).strip() else ""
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
    print(f"  Auth    : {'X-App-Key required' if APP_KEY else ('tailnet-only (loopback + Tailscale)' if TAILNET_ONLY else 'off (personal network)')}")
    if not APP_KEY and not TAILNET_ONLY and HOST not in ("127.0.0.1", "localhost", "::1") and not HOST.startswith("100."):
        print("  [SECURITY WARNING] Listening on non-loopback/non-Tailscale host without PERSONAL_SERVER_KEY!")
    print("=" * 62)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
