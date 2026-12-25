# JARVIS — Cross-Platform Setup (Windows · macOS · Linux · Cloud)

Everything in this file is **online in this GitHub repo** (`https://github.com/cypher-stark/jarvis-assistant`), so you can clone it on any machine and get the same setup. CI tests all 6 combinations automatically: **Windows / macOS / Linux × Python 3.11 / 3.13**.

---

## 1. First-time setup (any OS)

```bash
git clone https://github.com/cypher-stark/jarvis-assistant.git
cd jarvis-assistant
python -m venv .venv
```

| OS | Activate venv | Install deps |
|---|---|---|
| **macOS / Linux** | `source .venv/bin/activate` | `pip install -r requirements.txt` |
| **Windows (PowerShell)** | `.venv\Scripts\Activate.ps1` | `pip install -r requirements.txt` |
| **Windows (CMD)** | `.venv\Scripts\activate.bat` | `pip install -r requirements.txt` |

Put your Gemini key in **`config/api_keys.json`** (gitignored — read by `memory/config_manager.py`; never commit it, never put it in the Android APK).

Linux extras (audio/X11): `sudo apt-get install -y xvfb ffmpeg portaudio19-dev libpulse0 libegl1 libgl1 libxkbcommon0 libxcb-cursor0`.
macOS extras: `brew install ffmpeg portaudio`.

---

## 2. Launch desktop JARVIS + personal server

All launchers use the **same private-by-default setup** (`personal_server/key_setup.sh` on macOS/Linux, `personal_server/key_setup.bat` on Windows):
- **Tailscale up → binds only your Tailscale IP.** Tailscale *is* the auth boundary (private tailnet), so **no App key is needed** on Android — install the APK and talk. `auth_enabled: false` means "tailnet-only", not "open to the internet".
- **No Tailscale → binds `0.0.0.0` with an auto-generated 48-hex key** at `~/.jarvis/personal_server.key` (`%USERPROFILE%\.jarvis\personal_server.key` on Windows, chmod 600 / ACL user-only). Auth is ON on shared Wi-Fi: `POST /api/assistant/quick` returns **401** without `X-App-Key`. `/health` stays public.
- Desktop `plugins/continuum_ask.py` sends that key automatically when `CONTINUUM_URL` points to the local server.

| OS | Desktop JARVIS + personal server | Personal server only |
|---|---|---|
| **macOS** | `JARVIS_PERSONAL_SERVER=1 ./start-jarvis.command` | `./start-personal-server.command` |
| **Linux** | `JARVIS_PERSONAL_SERVER=1 ./start-jarvis.sh` | `./start-personal-server.sh` |
| **Windows** | `set JARVIS_PERSONAL_SERVER=1` then `start-jarvis.bat` | `start-personal-server.bat` |

Check it: `curl http://127.0.0.1:8765/health` (or `http://<tailscale-ip>:8765/health` in tailnet mode).
Useful CLI: `./jarvis status` (or `python jarvis_cli.py status`), `mem`, `doctor`, `compile`, `tools`.

### Low-RAM mode ( laptops / 8 GB machines )

Chrome/Chromium inside QtWebEngine is the single biggest JARVIS memory consumer (the embedded 3D orb). Three options, no code edits:

| Env var | Effect | Typical saving |
|---|---|---|
| `JARVIS_ORB=0` | Skip the 3D Chromium orb; native painted HUD core stays | **~300–900 MB** |
| `JARVIS_LOW_MEM=1` | Same as above + HUD animation throttled to 20 Hz | **~300–900 MB + less CPU** |
| *(default)* | Orb stays, but Chromium runs with lean flags, no HTTP/disk cache, freezes when hidden and discards its renderer after 45 s | ~100–300 MB vs. before |

Example: `JARVIS_LOW_MEM=1 JARVIS_PERSONAL_SERVER=1 ./start-jarvis.sh` (macOS/Linux) or
`set JARVIS_LOW_MEM=1` + `set JARVIS_PERSONAL_SERVER=1` + `start-jarvis.bat` (Windows).
Measure with `./jarvis mem`. Chromium flags can still be overridden via `QTWEBENGINE_CHROMIUM_FLAGS`.

---

## 3. Phone / Android client (all OS hosts)

1. **Tailscale (recommended — zero-config):** install on host + phone, sign in with the same account. Launch JARVIS; it binds only `100.x.y.z` and needs **no key**. Put `jarvis.server=http://<100.x.y.z>:8765` in gitignored `android/local.properties`, build a signed APK, install → app shows **ONLINE** and works immediately (no typing in ⚙). Private HTTPS: `tailscale serve --bg 8765` and paste `https://…ts.net`.
2. **Same Wi-Fi without Tailscale:** find host IP (`ipconfig getifaddr en0` / `hostname -I` / `ipconfig`), put `jarvis.server=http://<host-IP>:8765` and `jarvis.appKey=<key file>` in `android/local.properties`, or set both in app **⚙** (App key = `cat ~/.jarvis/personal_server.key` / `type %USERPROFILE%\.jarvis\personal_server.key`). Emulator uses `http://10.0.2.2:8765`.
3. Build: open `android/` in **Android Studio** (AGP 8.13.2 / Gradle 8.13) → Gradle Sync → USB Debugging ON → **▶ Run**, or `./gradlew assembleRelease` + `zipalign`/`apksigner` with a keystore outside the repo (`~/.android/jarvis-release.jks`), then `adb install -r app-release.apk`.

---

## 4. Online / cloud setup (optional)

When exposing the server beyond your own devices, **always set a key and use HTTPS**:

```bash
export PERSONAL_SERVER_HOST=0.0.0.0
export PERSONAL_SERVER_KEY=$(openssl rand -hex 24)
export PORT=8765          # Cloud Run sets PORT itself and takes precedence
python personal_server/server.py
```

- **Tailscale (recommended for one personal setup):** `tailscale up` on Mac/PC + phone, then `tailscale serve --bg 8765` for private HTTPS; full commands in [`personal_server/README.md`](personal_server/README.md#remote-access-tailscale-recommended-vs-cloud-run--https).
- **Cloud Run / VPS + Caddy:** build with [`personal_server/Dockerfile`](personal_server/Dockerfile) (`.dockerignore` excludes all secrets), deploy with `PERSONAL_SERVER_KEY` from Secret Manager; put the same key in Android ⚙ **App key**; then delete `network_security_config.xml` and `android:usesCleartextTraffic="true"` from `android/app/src/main/AndroidManifest.xml` so the app only uses HTTPS.
- **GitHub online:** every push to `main` runs `.github/workflows/ci.yml` (strict `pip install -r requirements.txt`, `compileall`, unittest, pytest, providers self-test, headless smoke, `py_compile`) on Linux/macOS/Windows × Python 3.11/3.13. Manual retry: Actions → **CI** → **Run workflow** (`workflow_dispatch`).

---

## 5. Optional Firebase sync

Firebase is a source-set switch, active only when `android/app/google-services.json` exists (gitignored). `firebase_strings.xml` is also gitignored; Gradle copies the tracked `firebase_strings.xml.example` automatically on a fresh clone. Put your **Web client ID** in `android/app/src/firebase/res/values/firebase_strings.xml`; set `GOOGLE_SERVICE_ACCOUNT_JSON` + `FIRESTORE_UID` on the server to share `users/{uid}/messages` in real time. Android sends `skipFirestorePush: true` so messages are never saved twice.

Deploy the owner-only rules from [`personal_server/firestore.rules`](personal_server/firestore.rules) (`firebase deploy --only firestore:rules`): deny-all by default, only `users/{uid}/messages` readable/writable by `request.auth.uid == uid`.

---

## 6. Rules (see `AGENTS.md`)

`actions/` and `plugins/` run on worker threads and must **never** touch Qt widgets; all model calls go through `core.gemini`; child output goes through `core.child_log.logged_output()`; never commit `config/api_keys.json`, `google-services.json`, `firebase_strings.xml`, `*.jks`, `memory/*.jsonl` runtime state, or `.jarvis_backup*/`.
