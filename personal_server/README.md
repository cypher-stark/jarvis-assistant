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

The launchers (`start-personal-server.command` and `JARVIS_PERSONAL_SERVER=1 ./start-jarvis.command`) bind to `0.0.0.0` by default, so your phone can reach the server over Tailscale **or** the same Wi-Fi. Running `personal_server/server.py` directly auto-detects a Tailscale IP, else `127.0.0.1`. Set `PERSONAL_SERVER_KEY` whenever the server is reachable beyond your own devices.

Optional env:

| Var | Default | Meaning |
|---|---|---|
| `PERSONAL_SERVER_HOST` | `0.0.0.0` in launchers; Tailscale IP else `127.0.0.1` direct | Bind address |
| `PERSONAL_SERVER_PORT` / `PORT` | `8765` | Port (`PORT` wins for Cloud Run) |
| `PERSONAL_SERVER_KEY` | *(unset = auth off)* | Optional constant-time `X-App-Key` check for public deployments |
| `PERSONAL_SYSTEM_PROMPT` | JARVIS persona | Custom assistant instructions |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | *(unset)* | Optional Firestore sync: path to a Google service account JSON |
| `FIRESTORE_UID` | *(unset)* | The Firebase Auth UID from Google Sign-In in the Android app |
| `FIRESTORE_PROJECT_ID` | from service account | Firestore project override |

## Use from your Android app

- **Native Kotlin/Compose app (`android/`):** call `POST /api/assistant/quick` with `{"prompt": "...", "deviceLabel": "Android", "thinkingLevel": "minimal"}`. Parse `reply`. No pairing, no auth handshake unless `PERSONAL_SERVER_KEY` is set. Send `"skipFirestorePush": true` when Android writes to Firestore itself, so no message is saved twice.
- **From JARVIS desktop plugin too:** `CONTINUUM_URL=http://127.0.0.1:8765` makes `plugins/continuum_ask.py` hit this server instead of the cloud URL.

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
Both sides read/write `users/{FIRESTORE_UID}/messages` — so a chat started on Android appears in Mac JARVIS's next prompt and vice versa. `pull_messages()` queries `:runQuery` with `ts DESCENDING` and reverses the result, so you always get the **latest** 50 messages, not the oldest. Uses only `requests` + `cryptography` (no new Python dependency).

Recommended owner-only Firestore rules:

```javascript
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /{document=**} { allow read, write: if false; }
    match /users/{uid}/messages/{msgId} {
      allow read, create, delete: if request.auth != null && request.auth.uid == uid;
    }
  }
}
```

## If you host it on a personal VPS / Cloud Run

```bash
openssl rand -hex 24   # generate a strong key
PERSONAL_SERVER_HOST=0.0.0.0 PERSONAL_SERVER_PORT=8080 \
PERSONAL_SERVER_KEY=your-long-random-key \
.venv/bin/python personal_server/server.py
```
On Cloud Run, `PORT` is injected automatically and `PORT` takes precedence over `PERSONAL_SERVER_PORT`. Behind Caddy/Tailscale Serve you get automatic HTTPS; then point the Android app's **Server URL** at `https://...` and enter the same key in **App key**, and remove cleartext HTTP from `android/`.
