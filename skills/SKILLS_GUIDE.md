# J.A.R.V.I.S. Skills — add features without touching core code

This folder is the extension bay of the unified JARVIS Desktop. Drop a skill here
and it appears in the **SKILLS** app (and on the dock when `pinned: true`) on the
next reload — no rebuild, no restart.

## Skill card (`skills/<id>/skill.json`)

```json
{
  "id": "my_skill",
  "name": "MY SKILL",
  "icon": "✦",
  "description": "Short line shown on the skill card",
  "kind": "module",
  "entry": "panel.js",
  "pinned": true
}
```

`kind` options:
- `module` — load `entry` as an ES module from `/desktop/skills/<id>/...`.
  Export `function mount(root, api)` where `api` gives you:
  `hudAction(action)`, `cli(command)`, `post(text)`, `ws`, `notify(text)`,
  `state()`, `openApp(name)`, `setAudioLevel(level)`.
- `panel` — load `entry` as an HTML fragment into the skill window.
- `link` — `entry` is an http(s) URL opened in the Web app or externally.
- `action` — `entry` is a `/api/hud-action` action name, run immediately.

## Rules (from AGENTS.md)
- Skills run on the Qt **main thread** inside the desktop's web view; never
  touch Qt widgets from `actions/` or `plugins/` worker threads.
- Keep assets inside this folder; the server rejects any path escaping it.
- Never read, print or write `config/api_keys.json` or secrets from a skill.
- For persistent backend behaviour, add an `actions/<name>.py` with a `TOOL`
  dict (auto-discovered by `core/action_loader.py`) and expose it from a skill.
- Syntax is checked and backed up automatically when editing via the desktop
  File/Code workspace (`core/self_build.write_source`).
