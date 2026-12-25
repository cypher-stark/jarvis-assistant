# JARVIS Personal — Native Android App (Kotlin + Jetpack Compose)

100% native. **No PWABuilder, no Capacitor, no WebView, no browser wrapper.**
The Gemini API key never enters the APK — it stays on your personal server (`personal_server/server.py`).

## Architecture

```
Android (Kotlin + Compose)  ──HTTP POST /api/assistant/quick──►  personal_server/server.py
   SpeechRecognizer (mic)                                          │
   TextToSpeech (speaker)                                          ├─ core.gemini (your key + ladder)
   OkHttp (direct, no pairing)                                     └─ ~/.jarvis/personal_server_history.json
                                                                        ▲
Mac JARVIS (plugins/continuum_ask.py with CONTINUUM_URL=this server) ──┘
```

Shared chat history per `deviceLabel` means a conversation started on Mac continues on Android and vice versa — **no Firebase / Google Sign-In setup required** for the personal version.

## Run on your phone (Android Studio)

1. Open **Android Studio** → **Open** → select this `android/` folder.
2. Let Gradle sync (Android Studio will generate the Gradle wrapper on first open; JDK 17 is bundled with Studio).
3. Start your personal server on the Mac:
   ```bash
   cd jarvis-assistant
   PERSONAL_SERVER_HOST=<your-Mac-LAN-IP-or-Tailscale-IP> ./start-personal-server.command
   ```
4. Phone: **Developer Options → USB Debugging ON**, connect via USB, press **▶ Run** in Studio.
   - Or test on Wi-Fi without a cable via **Android Studio → Pair Devices Using Wi-Fi**.
5. In the app, tap **⚙** and set **Server URL** to `http://<your-Mac-IP>:8765` (e.g. `http://100.x.y.z:8765` on Tailscale, or `http://192.168.1.42:8765` on home Wi-Fi).
   - `10.0.2.2` is the Android emulator's alias for host `localhost`.
   - Leave **App key** blank unless you set `PERSONAL_SERVER_KEY` on the server.

## Files

| File | Role |
|---|---|
| `app/src/main/java/com/starrk/jarvis/MainActivity.kt` | Compose host, `SpeechRecognizer`, `TextToSpeech`, mic permission |
| `app/src/main/java/com/starrk/jarvis/ChatScreen.kt` | `LazyColumn` chat, input, thinking-level chips, settings dialog |
| `app/src/main/java/com/starrk/jarvis/ChatViewModel.kt` | State (`StateFlow`), `send()`, `refreshHealth()`, `clearChat()` |
| `app/src/main/java/com/starrk/jarvis/ApiClient.kt` | OkHttp `POST /api/assistant/quick`, `/health`, `/api/reset` |
| `app/src/main/java/com/starrk/jarvis/AppPrefs.kt` | SharedPreferences for server URL / device / key / level |
| `app/src/main/AndroidManifest.xml` | `INTERNET`, `RECORD_AUDIO`, cleartext LAN/Tailscale traffic |
| `app/src/main/res/xml/network_security_config.xml` | Allows `http://` to your personal server (remove when moving to HTTPS) |

## Signed APK

In Android Studio: **Build → Generate Signed App Bundle / APK → APK → Create new keystore** (store the `.jks` safely outside the repo — it is never committed). Your app, your signing key, your code.

## Going public later

When you host `personal_server/server.py` behind HTTPS (Cloud Run / VPS + Caddy):
- Set `PERSONAL_SERVER_KEY` on the server and enter the same value in the app's **App key** field.
- Remove `android:usesCleartextTraffic="true"` and `network_security_config.xml`.
- Add Firebase / Postgres only if you want multi-user accounts; for a personal assistant, the server's per-device history is enough.
