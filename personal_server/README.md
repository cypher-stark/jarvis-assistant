# JARVIS Personal Server

A tiny standalone FastAPI server for your own Android app. **No pairing code, no QR, no session token.** Your app calls one endpoint directly:

```
POST http://<your-server>:8765/api/assistant/quick
{"prompt": "hello jarvis", "deviceLabel": "Android", "thinkingLevel": "minimal"}
→ {"reply": "...", "deviceLabel": "Android", "thinkingLevel": "minimal"}
```

Model calls go through `core.gemini` (same API key, fallback ladder and provider settings as JARVIS).

## Start

```bash
./start-personal-server.command
# or
.venv/bin/python personal_server/server.py
```

It prints the exact URL. By default it binds to your **Tailscale IP** (so your Android phone on Tailscale can reach it), or `127.0.0.1` if Tailscale is off.

Optional env:

| Var | Default | Meaning |
|---|---|---|
| `PERSONAL_SERVER_HOST` | Tailscale IP, else `127.0.0.1` | Bind address (`0.0.0.0` only if you deliberately expose it) |
| `PERSONAL_SERVER_PORT` | `8765` | Port |
| `PERSONAL_SERVER_KEY` | *(unset = auth off)* | Optional `X-App-Key` header for public deployments |
| `PERSONAL_SYSTEM_PROMPT` | JARVIS persona | Custom assistant instructions |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | *(unset)* | Optional Firestore sync: path to a Google service account JSON |
| `FIRESTORE_UID` | *(unset)* | The Firebase Auth UID from Google Sign-In in the Android app |
| `FIRESTORE_PROJECT_ID` | from service account | Firestore project override |

## Use from your Android app

- **Right now:** open `http://<tailscale-ip>:8765` in Android Chrome → *Add to Home screen*. That page is a standalone voice + chat client (`static/index.html`) with settings for server URL, device label, thinking level and optional key.
- **Native Kotlin/Java app:** call `POST /api/assistant/quick` with `{"prompt": "...", "deviceLabel": "Android", "thinkingLevel": "minimal"}`. Parse `reply`. No auth handshake.
- **WebView APK:** load `http://<tailscale-ip>:8765` in a `WebView` with `javaScriptEnabled=true` and `domStorageEnabled=true`.
- **From JARVIS desktop plugin too:** `CONTINUUM_URL=http://<tailscale-ip>:8765` makes `plugins/continuum_ask.py` hit this server instead of the cloud URL.

## Other endpoints

| Endpoint | Purpose |
|---|---|
| `GET /health` | status + bound URL |
| `GET /api/history?deviceLabel=Android` | recent turns for a device |
| `POST /api/reset` | clear history (`{"deviceLabel": "Android"}` or `{}` for all) |

Chat history is stored outside the repo at `~/.jarvis/personal_server_history.json`, so nothing personal is committed to GitHub.

## Optional: Firebase Firestore sync (Mac ↔ Android)

Direct history already syncs through this server when Mac JARVIS uses `CONTINUUM_URL=<this server>`. If you also want Google Sign-In + Firestore (Google AI Studio step 3):

1. Create a Firebase project → **Firestore Database** + enable **Google** sign-in provider.
2. Android: download `google-services.json` into `android/app/` (gitignored), set your **Web client ID** in `android/app/src/firebase/res/values/firebase_strings.xml`, and re-sync Gradle. Firestore sync becomes active automatically and shows a *Sign in with Google* button in the app's ⚙ dialog.
3. Mac: create a service account JSON with **Cloud Datastore User** role and run:
   ```bash
   GOOGLE_SERVICE_ACCOUNT_JSON=/path/to/sa.json \
   FIRESTORE_UID=<uid from Google Sign-In> \
   ./start-personal-server.command
   ```
Both sides read/write `users/{FIRESTORE_UID}/messages` — so a chat started on Android appears in Mac JARVIS's next prompt and vice versa. Uses only `requests` + `cryptography` (no new Python dependency).

## If you host it on a personal VPS / Cloud Run

```bash
PERSONAL_SERVER_HOST=0.0.0.0 PERSONAL_SERVER_PORT=8765 \
PERSONAL_SERVER_KEY=your-long-random-key \
.venv/bin/python personal_server/server.py
```
Then point the Android app's `X-App-Key` header at the same key.
