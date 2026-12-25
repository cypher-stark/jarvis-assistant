# J.A.R.V.I.S. Terminal — CLI access & self-build

`jarvis` is available on your PATH (`~/.local/bin/jarvis` → `jarvis-assistant/jarvis`).
It works **even when the desktop HUD or voice session is stuck**, because it can
talk to JARVIS through the local dashboard, or fall back to JARVIS's own Gemini
brain directly in Terminal with full CLI tools.

```bash
jarvis "why aren't you speaking?"     # chat with running JARVIS Live session
jarvis chat                           # interactive Terminal chat
jarvis build "fix the stall watchdog" # JARVIS inspects his code, fixes & verifies
jarvis cli "git status --short"       # run any shell/CLI command in JARVIS's folder
jarvis file read gui/window.py        # read a JARVIS project file
jarvis file write gui/window.py /tmp/window.py   # write with backup + syntax check
jarvis compile                        # compileall on JARVIS's Python sources
jarvis status | jarvis doctor           # health check (PID, Live session, HUD state)
jarvis heal | jarvis restart            # auto-recover / restart JARVIS cleanly
jarvis wake | stop | mute | unmute | focus | orb
jarvis log 40                         # tail /tmp/jarvis-start.log
jarvis tools                          # list self-build tools
```

## Built-in Live tools (voice and Terminal)
Registered automatically from `actions/` via `core/action_loader.py`:
- `run_cli_command` — run zsh commands in `/Users/malikv/jarvis-assistant` (timeout, capped output)
- `read_jarvis_file` — read JARVIS's own source files
- `patch_jarvis_file` — write/edit JARVIS's own files with a timestamped backup in
  `.jarvis_backups/` and automatic Python/JS/JSON syntax check + rollback
- `restart_jarvis` — restart the desktop process after a self-fix or when stuck

## Guard rails
- Only paths inside `/Users/malikv/jarvis-assistant` are readable/writable.
- Secrets (`config/api_keys.json`, `.env`, SSH keys) and other assistant
  workspaces (`Mark-LVIII`, `STARK`, `starrk-assistant`) are blocked.
- Destructive commands (`rm -rf /`, `sudo`, `mkfs`, `dd if=`, `shutdown`) are
  blocked; environment variables containing keys/tokens are stripped.
- Source writes are backed up and syntax-checked before replacing the live file.
