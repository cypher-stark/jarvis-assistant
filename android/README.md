# JARVIS Personal — Native Android App (Kotlin + Jetpack Compose)

100% native. **No PWABuilder, no Capacitor, no WebView, no browser wrapper.**
Works in two modes out of the box so **anyone can install the APK on Android**:
1. **Standalone Online Mode (any phone, no Mac/PC required):** Open **⚙ Settings**, paste your own Gemini API key (free from Google AI Studio), and chat + speak anywhere. Sent via `x-goog-api-key` header with automatic model fallback (`gemini-2.5-flash` → `gemini-2.5-flash-lite` → `gemini-2.0-flash`), local history persistence, and zero keys stored in the APK.
2. **Mac / PC Personal Server Mode:** Connects over Tailscale (`tailnet_only` loopback + Tailscale interface guard) or LAN (`X-App-Key`) to `personal_server/server.py` for full desktop JARVIS tools & shared history.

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

Google AI Studio's stack is layered on top as an **optional** module:
- **Retrofit 2 + Gson over OkHttp** handles all server calls (`ApiClient.kt`).
- **Firebase Firestore + Google Sign-In** (`src/firebase/java/.../FirestoreSync.kt`) activates automatically the moment you drop your real `android/app/google-services.json` in place; without it the no-op stub (`src/noFirebase/java/...`) keeps the app building and running cleanly. When enabled, ⚙ gets a *Sign in with Google* button and chat syncs through `users/{uid}/messages` with `personal_server/firestore_sync.py` on the Mac.

## Run on your phone (Android Studio)

1. Open **Android Studio** → **Open** → select this `android/` folder.
2. Let Gradle sync (Android Studio bundles JDK 17/21 + Android SDK 35; the Gradle wrapper `gradlew` + `gradle-wrapper.jar` are committed, and `local.properties` is gitignored).
3. Start your personal server on the Mac (Tailscale IP if available, else `0.0.0.0` **with an auto-generated key** at `~/.jarvis/personal_server.key`):
   ```bash
   cd /Users/malikv/jarvis-assistant
   JARVIS_PERSONAL_SERVER=1 ./start-jarvis.command   # desktop + server, or:
   ./start-personal-server.command                   # server only
   ```
4. Phone: **Developer Options → USB Debugging ON**, connect via USB, press **▶ Run** in Studio.
   - Or test on Wi-Fi without a cable via **Android Studio → Pair Devices Using Wi-Fi**.
5. In the app, tap **⚙** and set **Server URL** to `http://<your-Mac-IP>:8765` (e.g. `http://100.x.y.z:8765` on Tailscale, or `http://<LAN-IP>:8765` on Wi-Fi) and **App key** to the contents of `~/.jarvis/personal_server.key` printed by the launcher. Bare `100.x.y.z:8765` without `http://` also works — `ApiClient` adds the scheme.
   - `10.0.2.2` is the Android emulator's alias for host `localhost` (the default).
   - Auth is ON by default on shared networks so nobody else can spend your Gemini quota; there is no QR or pairing login.

### Phone connectivity

- **Tailscale (recommended, works on Wi-Fi + mobile data):** `brew install --cask tailscale` on Mac and install Tailscale on the phone, sign into both with the same account, run `tailscale ip -4` on Mac, then use `http://<100.x.y.z>:8765` in ⚙ (the launcher binds only the Tailscale IP automatically). For private HTTPS: `tailscale serve --bg 8765` and paste the `https://<mac>.<tailnet>.ts.net` URL.
- **Same Wi-Fi (no Tailscale):** `ipconfig getifaddr en0` on Mac → `http://<that-IP>:8765` in ⚙ plus the App key from `~/.jarvis/personal_server.key`. Allow Python in the macOS firewall if prompted.
- **Secure remote (Cloud Run / VPS):** set `PERSONAL_SERVER_HOST=0.0.0.0`, `PERSONAL_SERVER_KEY=$(openssl rand -hex 24)` and put the same key in ⚙, then remove `network_security_config.xml` and `android:usesCleartextTraffic="true"` from the manifest.

### Google AI Studio audit fixes applied

| Fix | File(s) |
|---|---|
| `Icons.Default.Mic` unresolved → `material-icons-extended` | `build.gradle.kts` |
| `SpeechRecognizer.isRecognitionAvailable()` false on Android 11+ → `<queries>` for `RecognitionService` | `AndroidManifest.xml` |
| `enableEdgeToEdge()` overlap → `statusBarsPadding()` + `navigationBarsPadding()` + `imePadding()` | `ChatScreen.kt` |
| Duplicate `LazyColumn` keys crash → stable `ChatMessage.key` (`local_$id` / `fs_${doc.id}`) | `ChatViewModel.kt`, `ChatScreen.kt`, `FirestoreSync.kt` |
| Double Firestore writes → `skipFirestorePush` when Android signs into Firestore | `ApiClient.kt`, `ChatViewModel.kt`, `MainActivity.kt`, `personal_server/server.py` |
| Bare `host:port` in ⚙ crashes Retrofit → auto-prepend `http://` | `ApiClient.kt` |
| Deprecated `Icons.Default.Send`, light-mode palette mismatch, TTS talking over mic | `ChatScreen.kt`, `Theme.kt`, `MainActivity.kt` |

## Files

| File | Role |
|---|---|
| `app/src/main/java/com/starrk/jarvis/MainActivity.kt` | Compose host, `SpeechRecognizer`, `TextToSpeech`, mic permission |
| `app/src/main/java/com/starrk/jarvis/ChatScreen.kt` | `LazyColumn` chat, input, thinking-level chips, settings dialog |
| `app/src/main/java/com/starrk/jarvis/ChatViewModel.kt` | State (`StateFlow`), `send()`, `refreshHealth()`, `clearChat()` |
| `app/src/main/java/com/starrk/jarvis/ApiClient.kt` | Retrofit + OkHttp `POST /api/assistant/quick`, `/health`, `/api/reset` |
| `app/src/firebase/java/.../FirestoreSync.kt` | Optional Google Sign-In + Firestore real-time sync (active with `google-services.json`) |
| `app/src/noFirebase/java/.../FirestoreSync.kt` | No-op stub when Firebase isn't configured |
| `app/src/main/java/com/starrk/jarvis/AppPrefs.kt` | SharedPreferences for server URL / device / key / level |
| `app/src/main/AndroidManifest.xml` | `INTERNET`, `RECORD_AUDIO`, cleartext LAN/Tailscale traffic |
| `app/src/main/res/xml/network_security_config.xml` | Allows `http://` to your personal server (remove when moving to HTTPS) |

### Headless build (no Android Studio GUI)

On this Mac the toolchain is bootstrapped outside the repo (`~/.jarvis/android-toolchain/jdk17`, `~/Library/Android/sdk` with platform 35 + build-tools 35, Gradle 8.13 via the committed wrapper; AGP 8.13.2):

```bash
export JAVA_HOME="$HOME/.jarvis/android-toolchain/jdk17"
export ANDROID_HOME="$HOME/Library/Android/sdk"
cd /Users/malikv/jarvis-assistant/android
./gradlew assembleDebug          # -> app/build/outputs/apk/debug/app-debug.apk
./gradlew assembleRelease        # -> app/build/outputs/apk/release/app-release-unsigned.apk
```

### Zero-config install on your own phone

`personal_server/key_setup.sh` detects Tailscale: when Tailscale is up it binds **only** your tailnet IP and auth is the tailnet itself, so the Android app needs **no App key** at all. Add the server address to the gitignored `android/local.properties` before building:

```properties
sdk.dir=/Users/malikv/Library/Android/sdk
jarvis.server=http://<tailscale-ip>:8765
# Only needed without Tailscale (shared Wi-Fi mode):
# jarvis.appKey=<contents of ~/.jarvis/personal_server.key>
```

Gradle injects `DEFAULT_SERVER` / `DEFAULT_APP_KEY` into `BuildConfig` from that local file only — no key or private IP is committed. Without Tailscale, the server binds `0.0.0.0` with a generated `X-App-Key`, so set `jarvis.appKey` or paste the key in app ⚙.

## Signed APK

In Android Studio: **Build → Generate Signed App Bundle / APK → APK → Create new keystore** (store the `.jks` safely outside the repo — it is never committed). Your app, your signing key, your code.

Or sign the unsigned release APK from the CLI with a keystore kept outside the repo:

```bash
keytool -genkeypair -v -keystore ~/.android/jarvis-release.jks -alias jarvis \
  -keyalg RSA -keysize 2048 -validity 10000
$ANDROID_HOME/build-tools/35.0.0/zipalign -v -p 4 \
  app/build/outputs/apk/release/app-release-unsigned.apk app-release-aligned.apk
$ANDROID_HOME/build-tools/35.0.0/apksigner sign --ks ~/.android/jarvis-release.jks \
  --out app-release.apk app-release-aligned.apk
$ANDROID_HOME/platform-tools/adb install -r app-release.apk
```

## Enable optional Firebase Firestore sync (Google AI Studio step 3)

1. Firebase Console → create project → **Firestore Database** + **Authentication → Google** enabled.
2. Add an Android app (`com.starrk.jarvis`), download `google-services.json` → copy to `android/app/` (gitignored).
3. From Project settings → **Web API key / Web client ID**, replace `YOUR_WEB_CLIENT_ID` in `android/app/src/firebase/res/values/firebase_strings.xml` (gitignored; Gradle auto-copies the tracked `android/app/src/firebase/firebase_strings.xml.example` template on a fresh clone). It defines `web_client_id` rather than `default_web_client_id`, so it never collides with the string generated by the google-services plugin.
4. Android Studio → **Sync Project with Gradle Files** → ⚙ now shows **Sign in with Google**.
5. On the Mac server, set `GOOGLE_SERVICE_ACCOUNT_JSON` + `FIRESTORE_UID` (see `personal_server/README.md`) to share the same Firestore collection.

## Going public later

When you host `personal_server/server.py` behind HTTPS (Cloud Run / VPS + Caddy):
- Set `PERSONAL_SERVER_KEY` on the server and enter the same value in the app's **App key** field.
- Remove `android:usesCleartextTraffic="true"` and `network_security_config.xml`.
- Add Firebase / Postgres only if you want multi-user accounts; for a personal assistant, the server's per-device history is enough.
