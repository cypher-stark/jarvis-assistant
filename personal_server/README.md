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

The launchers (`start-personal-server.command` and `JARVIS_PERSONAL_SERVER=1 ./start-jarvis.command`) source `personal_server/key_setup.sh`:
- **Tailscale up** → bind **only your Tailscale IP** (private to your tailnet). Tailscale is the auth boundary, so **no `X-App-Key` is required** — the Android app works out of the box on any device in your tailnet.
- **No Tailscale** → bind `0.0.0.0` **with an auto-generated shared key** at `~/.jarvis/personal_server.key` (chmod 600). Paste that key once into Android ⚙ **App key**; desktop `plugins/continuum_ask.py` reads it automatically.

Running `personal_server/server.py` directly auto-detects a Tailscale IP, else `127.0.0.1`, with auth off unless `PERSONAL_SERVER_KEY` is set.

Optional env:

| Var | Default | Meaning |
|---|---|---|
| `PERSONAL_SERVER_HOST` | Tailscale IP else `0.0.0.0` in launchers; Tailscale IP else `127.0.0.1` direct | Bind address |
| `PERSONAL_SERVER_PORT` / `PORT` | `8765` | Port (`PORT` wins for Cloud Run) |
| `PERSONAL_SERVER_KEY` | auto-generated `~/.jarvis/personal_server.key` without Tailscale; empty in tailnet-only mode | Constant-time `X-App-Key` check (required on shared Wi-Fi) |
| `PERSONAL_SYSTEM_PROMPT` | JARVIS persona | Custom assistant instructions |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | *(unset)* | Optional Firestore sync: path to a Google service account JSON |
| `FIRESTORE_UID` | *(unset)* | The Firebase Auth UID from Google Sign-In in the Android app |
| `FIRESTORE_PROJECT_ID` | from service account | Firestore project override |

## Use from your Android app

- **Native Kotlin/Compose app (`android/`):** call `POST /api/assistant/quick` with `{"prompt": "...", "deviceLabel": "Android", "thinkingLevel": "minimal"}` and `X-App-Key: <contents of ~/.jarvis/personal_server.key>`. Parse `reply`. No pairing, no QR login — just the one Mac-generated key. Send `"skipFirestorePush": true` when Android writes to Firestore itself, so no message is saved twice.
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
2. Android: download `google-services.json` into `android/app/` (gitignored), set your **Web client ID** in `android/app/src/firebase/res/values/firebase_strings.xml` (gitignored; on a fresh clone Gradle copies the tracked `.example` template automatically), and re-sync Gradle. Firestore sync becomes active automatically and shows a *Sign in with Google* button in the app's ⚙ dialog.
3. Mac: create a service account JSON with **Cloud Datastore User** role and run:
   ```bash
   GOOGLE_SERVICE_ACCOUNT_JSON=/path/to/sa.json \
   FIRESTORE_UID=<uid from Google Sign-In> \
   ./start-personal-server.command
   ```
Both sides read/write `users/{FIRESTORE_UID}/messages` — so a chat started on Android appears in Mac JARVIS's next prompt and vice versa. `pull_messages()` queries `:runQuery` with `ts DESCENDING` and reverses the result, so you always get the **latest** 50 messages, not the oldest. Uses only `requests` + `cryptography` (no new Python dependency).

Recommended owner-only Firestore rules are committed as **`personal_server/firestore.rules`** (deny-all default, only `users/{uid}/messages` for the signed-in UID). Deploy them with `firebase deploy --only firestore:rules` after `firebase init firestore` and selecting that file.

## Remote access: Tailscale (recommended) vs. Cloud Run + HTTPS

### Option A — Tailscale (personal, private, Mac stays awake)
```bash
brew install --cask tailscale          # macOS; Windows/Linux: https://tailscale.com/download
tailscale up                           # sign in with the SAME account on Mac + phone
tailscale ip -4                        # e.g. 100.x.y.z -> Android Server URL: http://100.x.y.z:8765
```
`personal_server/key_setup.sh` automatically binds the Tailscale IP when present (private to your tailnet) and disables `X-App-Key`, so the Android APK works with zero configuration on your tailnet. Set `jarvis.server=http://<tailscale-ip>:8765` in gitignored `android/local.properties` before building. For private HTTPS without opening any firewall port:
```bash
tailscale serve --bg 8765
# Android Server URL becomes https://<your-machine>.<tailnet>.ts.net
```
Once on HTTPS, remove `network_security_config.xml` and `android:usesCleartextTraffic="true"` from `android/app/src/main/AndroidManifest.xml`.

### Option B — Cloud Run + HTTPS (works even when the Mac is asleep)
```bash
# 1. Store your Gemini config (config/api_keys.json) and app key as secrets.
#    Never commit or bake either into the image.
gcloud secrets create jarvis-config --data-file=config/api_keys.json
gcloud secrets create jarvis-app-key --data-file=~/.jarvis/personal_server.key

# 2. Build & push from the repo root (uses personal_server/Dockerfile + .dockerignore).
gcloud builds submit --tag gcr.io/$PROJECT_ID/jarvis-personal-server

# 3. Deploy (PORT=8080 is injected by Cloud Run and takes precedence).
gcloud run deploy jarvis-personal-server \
  --image gcr.io/$PROJECT_ID/jarvis-personal-server \
  --region us-central1 --no-allow-unauthenticated \
  --set-secrets=/app/config/api_keys.json=jarvis-config:latest \
  --set-secrets="PERSONAL_SERVER_KEY=jarvis-app-key:latest"
```
Cloud Run's `--no-allow-unauthenticated` requires an IAM identity token; for a simple `X-App-Key` call from Android use `--allow-unauthenticated` **with** `PERSONAL_SERVER_KEY` enforced by the app (the server returns 401 without it). Point Android **Server URL** at the `https://…run.app` URL and **App key** at the 48-hex secret, then remove cleartext HTTP from `android/`.
