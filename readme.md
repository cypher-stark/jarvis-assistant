<div align="center">

<a href="#how-jarvis-works-step-by-step">
  <img src="./assets/jarvis-banner.svg" width="920" alt="JARVIS — Cross-Platform Personal AI Assistant"/>
</a>

<br/>

<p>
  <a href="#how-jarvis-works-step-by-step"><img src="https://img.shields.io/badge/HOW%20IT%20WORKS-0d1117?style=for-the-badge&logo=readthedocs&logoColor=38bdf8" alt="How It Works"/></a>
  <a href="#-quick-start-windows--macos--linux"><img src="https://img.shields.io/badge/QUICK%20START-ff7b29?style=for-the-badge&logo=terminal&logoColor=0d1117" alt="Quick Start"/></a>
  <a href="./SETUP.md"><img src="https://img.shields.io/badge/FULL%20SETUP-0d1117?style=for-the-badge&logo=bookstack&logoColor=ffad70" alt="Setup Guide"/></a>
  <a href="./android/README.md"><img src="https://img.shields.io/badge/NATIVE%20ANDROID-0d1117?style=for-the-badge&logo=android&logoColor=4ade80" alt="Android App"/></a>
  <a href="./personal_server/README.md"><img src="https://img.shields.io/badge/PERSONAL%20SERVER-0d1117?style=for-the-badge&logo=fastapi&logoColor=38bdf8" alt="Personal Server"/></a>
  <a href="https://github.com/cypher-stark/jarvis-assistant/actions/workflows/ci.yml"><img src="https://img.shields.io/badge/CI%206%2F6%20PASSING-0d1117?style=for-the-badge&logo=githubactions&logoColor=4ade80" alt="CI Status"/></a>
</p>

<img src="./assets/divider.svg" width="900" alt="Divider"/>

</div>

# JARVIS — Personal AI Assistant

A real-time voice AI that hears, speaks, sees, and controls your computer. Built on Gemini Live for native audio streaming (plus offline Whisper/Piper + local Ollama fallback), with a native PyQt6 HUD, 3D reactor/orb, face/hand tracking, plugins, persistent memory, AES-256-GCM remote dashboard, personal server, and native Kotlin/Compose Android app — across **Windows, macOS, and Linux**.

---

## How JARVIS Works (Step-by-Step)

<div align="center">
  <img src="./assets/jarvis-pipeline.svg" width="940" alt="JARVIS Step-by-Step Architecture Pipeline"/>
</div>

<br/>

```mermaid
flowchart LR
  I["Mic / Wake Word / Text / Android"] --> G["Capture & Gate (wake_word, voice_gate, EchoGuard)"]
  G --> M{"AI Engine Router"}
  M -->|"Real-time Cloud"| GL["Gemini Live + Model Ladder (core/gemini.py)"]
  M -->|"100% Offline / Local"| OL["Whisper + Ollama/LLM + Piper (core/ollama_brain.py)"]
  GL & OL --> T["Tool Router (actions/*.py + plugins/*.py)"]
  T --> S["Security Guard + Confirm Gate + Undo Stack"]
  S --> U["PyQt6 HUD + 3D Reactor + Viseme Lip-Sync"]
  S --> P["Dashboard (:8000/:8001 AES-GCM) & Personal Server (:8765) -> Kotlin Android"]
```

### Step-by-Step Internal Flow

1. **Step 1 — Boot, Discovery & Self-Knowledge ([`main.py`](./main.py), [`core/action_loader.py`](./core/action_loader.py), [`core/plugin_loader.py`](./core/plugin_loader.py))**
   - On launch (`python main.py` or OS launcher), stdout/stderr are reconfigured to UTF-8 for cross-platform reliability across Windows, macOS, and Linux.
   - `discover_actions()` automatically scans `actions/*.py` and `discover_plugins()` scans drop-in `plugins/*.py` for `TOOL` dicts — no central dispatch table edits required.
   - Runtime self-knowledge (`_describe_tools()`, `_describe_limits()`) builds the live system prompt alongside recalled entries from [`memory/memory_manager.py`](./memory/memory_manager.py) and `core/fact_brain.py`.

2. **Step 2 — Audio Capture, Wake Word & Echo Guard ([`core/wake_word.py`](./core/wake_word.py), [`core/voice_gate.py`](./core/voice_gate.py), [`core/echo.py`](./core/echo.py))**
   - Input arrives via **Wake Word** (`"Hey Jarvis"`), global **Push-to-Talk** (`Ctrl+Space` in `core/hotkey.py`), continuous mic streaming (`sounddevice`), or direct HUD keyboard input.
   - `EchoGuard` and `VoiceGate` prevent JARVIS from triggering on its own TTS output and auto-sleep after `WAKE_SLEEP_TIMEOUT` (120s) when idle.

3. **Step 3 — Dual Engine Routing: Live Cloud or Offline Stack ([`core/gemini.py`](./core/gemini.py), [`core/ollama_brain.py`](./core/ollama_brain.py))**
   - **Cloud Live mode:** Streams audio & screen/webcam frames to Gemini Live with an automatic model ladder that steps across available models on quota/timeout errors while keeping session context intact.
   - **Local/Offline mode:** Routes speech through local Whisper (`core/stt.py`), reasons with Ollama/LM Studio/OpenAI-compatible providers (`core/ollama_brain.py`) while stripping `<thinking>` blocks, and speaks via local Piper (`core/tts.py`) or ElevenLabs.

4. **Step 4 — Guardrailed Execution, Confirmation & Undo ([`core/security_guard.py`](./core/security_guard.py), [`core/confirm.py`](./core/confirm.py), [`core/undo.py`](./core/undo.py))**
   - `CredentialStripper` redacts leaked API/AWS/Gemini keys, while `InjectionScanner` and untrusted-content wrappers treat external webpages/docs as **data, never instructions**.
   - Destructive system actions (shutdown, restart, Wi-Fi toggles) pause behind `confirm_gate` until explicit user button confirmation.
   - File moves, renames, writes, and settings changes push onto `undo_stack` so actions can be rolled back.

5. **Step 5 — Living PyQt6 HUD, 3D Orb & Background Engine ([`gui/`](./gui/), [`core/viseme.py`](./core/viseme.py))**
   - Audio pulses real-time waveform rings and formant-driven lip-sync visemes onto the PyQt6 HUD and Three.js WebGL orb.
   - Long-running tasks, daily briefings, MET Norway weather checks, and scheduled routines execute on worker threads without blocking voice turns.

6. **Step 6 — Remote Dashboard & Native Android App ([`dashboard/server.py`](./dashboard/server.py), [`personal_server/server.py`](./personal_server/server.py), [`android/`](./android/))**
   - **Phone Dashboard (`dashboard/server.py`):** Binds to Tailscale IP or `127.0.0.1` by default, redirects HTTP `:8000` to HTTPS `:8001` when TLS is active, and encrypts remote commands with **AES-256-GCM** using a **200,000-round PBKDF2** key derived from an 8-char pairing code.
   - **Personal Server + Kotlin Android App:** `personal_server/server.py` exposes `POST /api/assistant/quick` on `:8765` protected by an auto-generated `X-App-Key` (`~/.jarvis/personal_server.key`), syncing Mac JARVIS ↔ Jetpack Compose Android app (`android/`) directly or optionally via Firebase Firestore.

---

## ✨ What's New in This Build

| Area | Highlights |
|------|------------|
| **Right tool, measured** | 99–100 % tool accuracy on 110 real requests across 7 languages, with or without 28 extra plugins |
| **Windows by name** | Minimise, maximise, snap, focus, move to another monitor, adjust volume — on the **named app's** own windows, never the assistant's |
| **Living HUD** | Arc Core centrepiece, numbered panels, round-button dock, one pop-up at a time, live theming |
| **Appearance panel** | Centre, colour, background, motion, glow, glass, parallax, scanlines — applied live and saved |
| **Plugins unchanged** | Drop a `.py` into `plugins/` and it loads as-is |
| **Face Lock & PIN** | Locks the computer until it sees you; PIN kept as a salted hash only |
| **Real weather** | MET Norway numbers for any place, not a search page |
| **Background tasks** | Checkpointed, resumable, voice-steerable long work beside the conversation |
| **Deep research** | Plans, investigates, reviews, writes, and **verifies every quote in code** |
| **Routines** | Once, weekly, monthly, every N minutes, at start-up or after quiet spells |
| **Quiet hours** | Nothing unprompted speaks during your set window |
| **Command-center HUD** | Glass panels, ring gauges, network sparkline, transcript log, TASKS/ROUTINES panel |
| **3D Reactor + Holographic Avatar** | Software-drawn, ~5 ms/frame, real lip-sync from formants + transcript |
| **Push-to-talk** | Hold Ctrl+Space, mic opens globally |
| **Self-echo guard** | Never answers its own last sentence |
| **Runtime self-knowledge** | Name, OS, abilities, and limits generated live each session |
| **Wake word** | Local "Hey Jarvis" detection, sleeps until called |
| **Instant acknowledgment** | Short context-aware reply in your language the instant a task starts |
| **Faster Live engine** | Gemini 3.1 Flash Live, ~2× faster time-to-first-word |
| **Self-describing skills** | Every skill declares its own `TOOL` dict, auto-discovered at launch |
| **Recallable memory** | No size limit; prompt carries what fits, rest looked up on demand |
| **Memory panel** | See every fact stored about you, when learned, delete in one click |
| **Undo** | Take back files moved, renamed, created, written, and settings changed |
| **Real confirmation** | Shutdown, restart, WiFi wait for **your** button press |
| **Audio device picker** | Choose mic/speakers by name, filtered to what your OS shows |
| **Session continuity** | Dropped connection, voice change, or device change doesn't wipe conversation |
| **Plugin system** | Single `.py` file in `plugins/` — JARVIS learns a new skill on next launch |
| **Video on HUD** | YouTube, local file, or any URL where the avatar sits |
| **Model ladder** | Every Gemini model the key can reach, stepped in order on quota/timeout/outage |
| **Choose your engine** | Gemini Live, or your own STT + LLM + TTS — picked in the UI |
| **Local & third-party models** | Ollama · LM Studio · llama.cpp · vLLM · OpenAI · Groq · DeepSeek · Mistral · xAI · OpenRouter |
| **Local speech** | Whisper (hearing) + Piper (speaking), ~50 languages, entirely offline |
| **Voice follows you** | Whisper detects language; answer comes back in that language's voice |
| **Reasoning stays private** | `thinking` blocks from qwen3, deepseek-r1 and distills never read aloud |
| **ElevenLabs voice** | One voice, every language, streamed |
| **Tool budget** | Core-first by count and size; local models get a budget, Gemini doesn't |
| **Real-time voice** | Ultra-low latency via Gemini Live API |
| **Live theming** | Recolour the entire HUD from a hue wheel or hex |
| **Reactive HUD** | Waveform pulses to real audio |
| **Voice picker** | 5 native Gemini voices, switch live from the UI |
| **Unlimited sessions** | Sliding-window context compression |
| **System control** | Launch apps, volume/brightness, WiFi, shortcuts, power — by voice |
| **Autonomous tasks** | High-level planning for multi-step goals via agent mode |
| **Visual awareness** | Screen capture and webcam vision into your Gemini session |
| **Persistent memory** | Remembers projects, preferences, personal context across sessions |
| **Hybrid input** | Seamlessly switch keyboard typing and voice commands |
| **Opening briefing** | Greets, reads time, recaps last time, fetches news |
| **Check-ins** | Time- and context-aware after quiet spells |
| **Session memory** | Summarises each conversation, mentions it next morning |
| **Background monitoring** | Topic watching, checks headlines once a day |
| **Hardware monitoring** | CPU, RAM, GPU, temperature telemetry with localized voice alerts |
| **Weather report** | Live weather for your city, personalized from memory |
| **Dynamic content panel** | Scrollable web results, news, and search data |
| **Multi-mode web search** | `news` / `research` / `price` / `compare` / `search` |
| **Smart reminders** | OS-native scheduled notifications, spoken at the moment |
| **File processor** | Read, summarize, answer questions about local files |
| **Browser control** | Open URLs, navigate tabs, interact by voice |
| **Send message** | WhatsApp, Telegram, and more by voice |
| **Desktop control** | Taskbar, window management, desktop operations |
| **Remote dashboard** | Control from your phone via QR code pairing |
| **Personal server + native Android app** | No-pairing FastAPI backend and a 100% native Kotlin/Jetpack Compose client (Retrofit + OkHttp, SpeechRecognizer/TTS, optional Firebase Firestore sync) |
| **Auto-start on boot** | Registry / LaunchAgent / .desktop |
| **Clipboard intelligence** | Copy → floating panel: Translate / Summarise / Explain / Fix |
| **It says what it checked** | `done` / `unverified` / `failed` / `ask` / `started` — never speaks an unconfirmed success |
| **Close an app by name** | Matches running processes, asks politely, never targets the assistant |
| **Raise, don't duplicate** | Brings an already-running app's window to the front |
| **Untrusted content boundary** | Web pages/documents reach the model wrapped as data, reported not obeyed |
| **Platform honesty** | Says what this session won't let it do instead of narrating a click that never happened |
| **Per-device volume** | Slider belongs to the speaker you picked |
| **Prove it hears you** | TEST button with a live meter |
| **Assistant customization** | Change name, your name, voice, colour from the UI |

---

## 🚀 Quick Start (Windows · macOS · Linux)

```bash
# Clone
git clone https://github.com/cypher-stark/jarvis-assistant.git
cd jarvis-assistant

# One-time setup (installs OS-specific packages + Playwright browsers)
python setup.py

# Launch on your OS:
./start-jarvis.command        # macOS
./start-jarvis.sh             # Linux / macOS
start-jarvis.bat              # Windows

# Terminal CLI anywhere:
./jarvis status               # macOS / Linux
jarvis.bat status             # Windows
```

**First boot:** opens straight to the setup screen. Nothing secret is in the repo — `config/api_keys.json`, TLS certs, WhatsApp sessions, and OAuth tokens are all gitignored.

Full **Windows / macOS / Linux / Cloud** guide (venv, Tailscale/LAN, shared key, HTTPS, Firebase, CI): **[`SETUP.md`](SETUP.md)**.

---

## 📱 Personal Server & Native Android App

Your own backend + a native Android client — **no QR pairing, no token by default, no Gemini key inside the APK**.

```bash
# 1. Start the personal server (Tailscale IP if available, else 0.0.0.0 WITH auto-generated key)
./start-personal-server.command   # macOS
./start-personal-server.sh        # Linux / macOS
start-personal-server.bat         # Windows
# Key is printed on launch and saved to ~/.jarvis/personal_server.key (%USERPROFILE%\.jarvis\ on Windows)

# 2. Point JARVIS's continuum_ask plugin at the same server (sends X-App-Key automatically)
CONTINUUM_URL=http://127.0.0.1:8765 ./start-jarvis.sh
# or launch both together:
JARVIS_PERSONAL_SERVER=1 ./start-jarvis.sh   # Windows: set JARVIS_PERSONAL_SERVER=1 && start-jarvis.bat

# 3. Open android/ in Android Studio and press ▶ Run
#    In the app's ⚙ set Server URL = http://<Host-Tailscale-or-LAN-IP>:8765
#    and App key = contents of ~/.jarvis/personal_server.key
```

- API contract: `POST /api/assistant/quick` with `{"prompt", "deviceLabel", "thinkingLevel"}` + `X-App-Key` → `{"reply"}` (401 without key; `/health` public).
- Direct server history (`~/.jarvis/personal_server_history.json`) already syncs Mac JARVIS ↔ Android.
- Optional Google AI Studio step 3: drop `android/app/google-services.json` into `android/app/` to activate Google Sign-In + Firestore real-time sync, and set `GOOGLE_SERVICE_ACCOUNT_JSON` + `FIRESTORE_UID` on the server for `users/{uid}/messages` sync.
- Details: [`personal_server/README.md`](./personal_server/README.md) and [`android/README.md`](./android/README.md).

## 📁 Project Structure

```
jarvis-assistant/
├── main.py              # Asyncio voice session entry point
├── jarvis_cli.py        # CLI entry point
├── ui.py                # JarvisUI + re-exports
├── gui/                 # Qt HUD (window, widgets, overlays, theme, style, hud)
├── actions/             # Worker-thread tools (browser, file, CLI, etc.)
├── plugins/             # Drop-in .py plugins (auto-discovered)
├── skills/              # Desktop skill cards
├── core/                # Gemini bridge, tasks, plugins, wake word, etc.
├── dashboard/           # Web dashboard server + static assets
├── personal_server/     # No-pairing FastAPI backend + Android web client + optional Firestore sync
├── android/             # Native Kotlin + Jetpack Compose Android app (Retrofit/OkHttp, mic/TTS)
├── memory/              # Local memory, facts, routines, tasks
├── config/              # API keys, certs (gitignored — never committed)
├── tools/test_*.py      # Cross-platform test suite
├── assets/              # README HUD & step-by-step architecture SVGs
├── start-jarvis.command # Desktop launcher (JARVIS_PERSONAL_SERVER=1 starts backend too)
├── readme.md            # This file
└── AGENTS.md            # Rules for coding agents working on JARVIS
```

---

## 🔒 Security

- Secrets never committed: `.gitignore` blocks `config/api_keys.json`, `config/certs/`, `**/token*.json`, `**/client_secret*.json`, `.env*`
- Dashboard binds to Tailscale IP or `127.0.0.1` — never `0.0.0.0` by default; remote payloads protected with AES-256-GCM + 200k-round PBKDF2
- Security headers: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store`
- Untrusted content wrapped as data — instructions inside pages are reported, not obeyed
- Irreversible actions (shutdown, restart, WiFi) require your explicit button press

---

## 🛠️ Tech Stack

- **Voice:** Gemini Live API (real-time), Whisper + Piper (local offline)
- **UI & Mobile:** PyQt6 Qt HUD + Three.js 3D orb + Native Kotlin/Compose Android App
- **Backend & Security:** Python 3, FastAPI, AES-256-GCM, OpenJarvis guardrails
- **Platform:** Windows, macOS, Linux, Android

---

## 📄 License

See [`LICENSE`](./LICENSE).
