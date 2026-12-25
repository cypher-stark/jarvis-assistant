#!/usr/bin/env python3
"""JARVIS Terminal — talk to JARVIS, run CLI commands, and let him repair himself.

Works even when the desktop HUD / voice is stuck:
  jarvis "fix your mic"          chat with the running JARVIS Live session
  jarvis chat                    interactive terminal chat
  jarvis cli "git status"        run a shell command in JARVIS's project
  jarvis file read main.py       read a JARVIS source file
  jarvis status / doctor         check whether JARVIS is alive or stuck
  jarvis restart / heal          restart JARVIS cleanly
  jarvis log 40                  tail the live startup log
  jarvis wake / stop / mute      send a desktop HUD action
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import self_build  # noqa: E402

BASE = f"http://127.0.0.1:{self_build.PORT}"


def _get(path: str, token: str = "", timeout: float = 4.0):
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = urllib.request.Request(BASE + path, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _post(path: str, payload: dict, token: str = "", timeout: float = 8.0):
    data = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _session() -> dict | None:
    try:
        return _get("/api/local-session")
    except Exception:
        return None


def _dashboard_alive() -> bool:
    return _session() is not None


# ── chat with the running JARVIS Live session ───────────────────────────────────

def _ws_collect(token: str, ready: threading.Event, out: queue.Queue) -> None:
    async def run():
        try:
            import websockets
            async with websockets.connect(f"ws://127.0.0.1:{self_build.PORT}/ws?token={token}") as ws:
                # dashboard/server.py replays up to 50 old log entries on connect,
                # followed by a `sync` marker. Ignore that backlog so a reply is
                # always fresh, never a stale desktop line.
                async for raw in ws:
                    try:
                        m = json.loads(raw)
                    except Exception:
                        continue
                    t = m.get("type")
                    if t == "sync":
                        ready.set()
                        continue
                    if not ready.is_set():
                        continue
                    if t == "log" and m.get("text"):
                        sp = str(m.get("speaker", "")).lower()
                        if sp in ("jarvis", "assistant", "jarvis"):
                            out.put(("jarvis", m["text"]))
                        elif sp == "sys":
                            out.put(("sys", m["text"]))
                    elif t == "sys" and m.get("text"):
                        out.put(("sys", m["text"]))
        except Exception as e:
            out.put(("err", str(e)))
        finally:
            ready.set()
    try:
        asyncio.run(run())
    except RuntimeError:
        # Interactive REPL may already own an event loop in exotic shells.
        threading.Thread(target=lambda: asyncio.run(run()), daemon=True).start()


def chat_via_dashboard(text: str, timeout: float = 40.0) -> bool:
    sess = _session()
    if not sess or not sess.get("token"):
        return False
    token = sess["token"]
    ready = threading.Event()
    replies: queue.Queue = queue.Queue()
    threading.Thread(target=_ws_collect, args=(token, ready, replies), daemon=True).start()
    if not ready.wait(5):
        return False
    try:
        _post("/api/command", {"text": text}, token)
    except Exception as e:
        print(f"[terminal] Could not send to JARVIS: {e}")
        return True
    end = time.monotonic() + timeout
    saw_sys = []
    while time.monotonic() < end:
        try:
            kind, msg = replies.get(timeout=max(0.1, end - time.monotonic()))
        except queue.Empty:
            break
        if kind == "jarvis":
            print(f"JARVIS: {msg}")
            return True
        if kind == "sys":
            saw_sys.append(msg)
            print(f"SYS:  {msg}")
        elif kind == "err":
            print(f"[ws] {msg}")
            break
    print("[terminal] JARVIS did not answer in time. Try `jarvis restart` or `jarvis heal`.")
    if saw_sys:
        print("[terminal] Last system lines above may explain why.")
    return True


# ── offline fallback: JARVIS talks & uses CLI tools without the desktop app ─────

OFFLINE_SYSTEM = f"""You are J.A.R.V.I.S. talking directly in the user's Terminal.
Your desktop app is not reachable right now, but you still have full terminal
control over your own project ({ROOT}) and can build, inspect and repair yourself.

Reply ONLY with a JSON object (no markdown fences):
{{"say": "short spoken-style reply to the user", "tool": null or one of:
 run_cli | read_file | write_file | compile_self | restart_self,
 "args": {{}}, "done": true/false}}

Available tools:
- run_cli {{"command": "...", "timeout": 60}} — run an allowed CLI tool in your project
- read_file {{"path": "main.py"}} — read a file in your project
- write_file {{"path": "gui/window.py", "content": "FULL file content", "reason": "..."}}
  — safely write a file with backup + syntax check
- compile_self {{}} — run compileall on your own project
- restart_self {{"reason": "..."}} — restart the desktop app (call last, with done:true)

If a task needs multiple steps, set done:false and I will give you the tool output.
Never touch config/api_keys.json or protected external assistant workspaces.
"""


def _offline_tool(name: str, args: dict) -> str:
    args = args or {}
    try:
        if name == "run_cli":
            return self_build.run_cli(str(args.get("command") or ""),
                                      timeout=float(args.get("timeout") or 60))
        if name == "read_file":
            return self_build.read_source(str(args.get("path") or ""))
        if name == "write_file":
            return self_build.write_source(str(args.get("path") or ""),
                                           str(args.get("content") or ""),
                                           reason=str(args.get("reason") or ""))
        if name == "compile_self":
            return self_build.compile_self()
        if name == "restart_self":
            return self_build.restart_self(delayed=True)
    except Exception as e:
        return f"Tool error: {e}"
    return "Unknown tool."


def chat_offline(text: str) -> None:
    try:
        from core import gemini
    except Exception as e:
        print(f"[terminal] Offline brain unavailable: {e}")
        return
    history = [OFFLINE_SYSTEM, f"User: {text}"]
    for step in range(5):
        try:
            raw = gemini.text("\n\n".join(history), tier=gemini.SMART)
        except Exception as e:
            print(f"JARVIS: Offline call failed: {e}")
            return
        try:
            import re
            data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip()))
        except Exception:
            print(f"JARVIS: {raw}")
            return
        say = data.get("say") or ""
        if say:
            print(f"JARVIS: {say}")
        tool = data.get("tool")
        if not tool or data.get("done", True):
            return
        result = _offline_tool(str(tool), data.get("args") or {})
        print(f"[tool {tool}] {result[:600]}")
        history.append(f"Assistant: {say}\nTool {tool} output:\n{result[:8000]}\nUser: continue")


# ── commands ──────────────────────────────────────────────────────────────────

def cmd_chat(text: str) -> None:
    text = text.strip()
    if not text:
        print("JARVIS Terminal · type 'exit' to quit, 'help' for commands.")
        while True:
            try:
                text = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if not text:
                continue
            if text.lower() in ("exit", "quit", "bye"):
                return
            if text.lower() == "help":
                print_help()
                continue
            if _dashboard_alive():
                chat_via_dashboard(text)
            else:
                print("[terminal] Desktop offline — JARVIS is answering from Terminal directly.")
                chat_offline(text)
        return
    if _dashboard_alive():
        chat_via_dashboard(text)
    else:
        print("[terminal] Desktop offline — JARVIS is answering from Terminal directly.")
        chat_offline(text)


def cmd_hud(action: str) -> None:
    sess = _session()
    if not sess:
        print("JARVIS desktop is not running. Start it with `jarvis restart`.")
        return
    try:
        r = _post("/api/hud-action", {"action": action}, sess["token"])
        print(f"OK: {action} → {r}")
    except Exception as e:
        print(f"HUD action failed: {e}")


def cmd_status() -> None:
    s = self_build.status()
    pid = s.get("pid")
    print(f"JARVIS root   : {s['root']}")
    print(f"Port {s['port']}   : {'LISTENING' if pid else 'DOWN'}")
    print(f"PID         : {pid or '-'}")
    print(f"Log         : {s['log']}")
    hud = s.get("hud") or {}
    if hud:
        print("HUD state   : " + ", ".join(
            f"{k}={hud.get(k)}" for k in ("state", "session", "engine", "muted", "awake", "wake_enabled", "ptt")
        ))
    else:
        print("HUD state   : unavailable (" + s.get("hud_error", "?") + ")")
    if s.get("hud_error") or not pid:
        print("Verdict     : STUCK / DOWN → run `jarvis heal` or `jarvis restart`")
    elif hud.get("session") is False:
        print("Verdict     : NO LIVE SESSION → run `jarvis heal`")
    else:
        print("Verdict     : OK")


def cmd_mem() -> None:
    """Report RAM used by JARVIS processes and show the low-memory option."""
    try:
        import psutil
    except ImportError:
        print("psutil is required for `jarvis mem`.")
        return
    keys = ("jarvis-assistant", "main.py", "personal_server/server.py", "QtWebEngine")
    rows = []
    for p in psutil.process_iter(("pid", "name", "cmdline", "memory_info")):
        try:
            cmd = " ".join(p.info.get("cmdline") or [])
            if any(k in cmd for k in keys) and "jarvis_cli.py" not in cmd:
                rss = p.info["memory_info"].rss / (1024 * 1024)
                rows.append((rss, p.info["pid"], (p.info.get("name") or "?")))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    rows.sort(reverse=True)
    if not rows:
        print("No JARVIS process is running.")
    else:
        print(f"{'PID':>7}  {'RSS':>9}  Process")
        for rss, pid, name in rows:
            print(f"{pid:>7}  {rss:>7.1f} MB  {name}")
        print(f"{'TOTAL':>7}  {sum(r[0] for r in rows):>7.1f} MB")
    vm = psutil.virtual_memory()
    print(f"System RAM : {vm.percent:.0f}% used ({vm.available / (1024**3):.1f} GB free)")
    print("Low-RAM mode: JARVIS_LOW_MEM=1 JARVIS_PERSONAL_SERVER=1 ./start-jarvis.sh")
    print("              (or JARVIS_ORB=0 to disable the 3D Chromium orb only)")


def cmd_log(lines: int = 30) -> None:
    p = self_build.LOG_PATH
    if not p.is_file():
        print("No log file yet:", p)
        return
    data = p.read_text(encoding="utf-8", errors="replace").splitlines()
    print("\n".join(data[-max(1, lines):]))


def cmd_thinking(arg: str) -> None:
    """Toggle native Gemini Live thinking budget (persisted, non-secret config)."""
    from memory import config_manager
    val = (arg or "").lower().strip()
    if not val or val == "status":
        print(f"Native thinking: {'ON' if config_manager.get_thinking_enabled() else 'OFF'}")
        print("Deliberate reasoning layer (working memory + reflection): always ON.")
        return
    if val in ("on", "enable", "true", "1"):
        config_manager.save_thinking_enabled(True)
        print("Native thinking ON — restart JARVIS to apply to the live session.")
    elif val in ("off", "disable", "false", "0"):
        config_manager.save_thinking_enabled(False)
        print("Native thinking OFF — restart JARVIS to apply.")
    else:
        print("Usage: jarvis thinking on | off | status")


def cmd_tools() -> None:
    from core.action_loader import discover_actions
    reg = discover_actions(ROOT / "actions", logger=lambda _m: None)
    print("Self-build / CLI actions registered for the Live session:")
    for name in sorted(reg.names()):
        if name in ("run_cli_command", "read_jarvis_file", "patch_jarvis_file", "restart_jarvis"):
            print("  *", name)
    print("Other actions:", len(reg.names()))


def print_help() -> None:
    print(f"""JARVIS Terminal — talk, run CLI, self-build
  jarvis "message" | jarvis chat          chat with JARVIS (offline brain if desktop is down)
  jarvis build "task"                   tell JARVIS to build/fix himself and verify
  jarvis cli "command"                  run a shell command in JARVIS's project
  jarvis file read <path>               read a project file
  jarvis file write <path> <localfile>  write a project file (backup + syntax check)
  jarvis compile                        compileall JARVIS's Python sources
  jarvis thinking on|off|status          toggle native Gemini thinking budget
  jarvis status | jarvis doctor           health check
  jarvis mem                             RAM used by JARVIS + low-memory tip
  jarvis restart | jarvis heal            restart / auto-recover JARVIS
  jarvis wake | stop | mute | unmute | focus | orb
  jarvis log [lines]                    tail {self_build.LOG_PATH}
  jarvis tools                          list self-build tools
  jarvis help""")


def main(argv: list[str]) -> int:
    if not argv:
        cmd_chat("")
        return 0
    cmd = argv[0]
    rest = argv[1:]
    low = cmd.lower()

    if low in ("help", "-h", "--help"):
        print_help()
    elif low in ("chat", "say", "ask", "talk"):
        cmd_chat(" ".join(rest))
    elif low in ("build", "self", "fix"):
        task = " ".join(rest).strip()
        if not task:
            print("Usage: jarvis build \"what to build or fix in your own code\"")
            return 2
        cmd_chat("Inspect your own project, build or fix this yourself, verify with "
                 "CLI/tests, and report what you changed: " + task)
    elif low in ("cli", "shell", "exec", "run"):
        if not rest:
            print("Usage: jarvis cli \"command\"")
            return 2
        try:
            print(self_build.run_cli(" ".join(rest)))
        except self_build.SafetyError as e:
            print(f"JARVIS refused: {e}")
            return 3
    elif low == "file":
        if len(rest) >= 2 and rest[0].lower() == "read":
            try:
                print(self_build.read_source(" ".join(rest[1:])))
            except self_build.SafetyError as e:
                print(f"JARVIS refused: {e}")
                return 3
            except Exception as e:
                print("Read failed:", e)
        elif len(rest) >= 3 and rest[0].lower() == "write":
            src = Path(rest[2]).expanduser()
            if not src.is_file():
                print("Local file not found:", src)
                return 2
            try:
                print(self_build.write_source(rest[1], src.read_text(encoding="utf-8", errors="replace")))
            except self_build.SafetyError as e:
                print(f"JARVIS refused: {e}")
                return 3
        else:
            print("Usage: jarvis file read <path> | jarvis file write <path> <localfile>")
            return 2
    elif low == "compile":
        print(self_build.compile_self())
    elif low in ("status", "doctor"):
        cmd_status()
    elif low == "mem":
        cmd_mem()
    elif low in ("restart", "heal"):
        print(self_build.restart_self())
        if low == "heal":
            for _ in range(20):
                time.sleep(0.5)
                s = self_build.status()
                if s.get("pid") and (s.get("hud") or {}).get("session"):
                    print("JARVIS recovered — Live session is up.")
                    break
            else:
                print("JARVIS restarted but the Live session has not answered yet; check `jarvis log 40`.")
    elif low in ("wake", "stop", "interrupt", "mute", "unmute", "focus", "orb"):
        action = "interrupt" if low == "stop" else low
        cmd_hud(action)
    elif low == "log":
        cmd_log(int(rest[0]) if rest and rest[0].isdigit() else 30)
    elif low == "tools":
        cmd_tools()
    elif low == "thinking":
        cmd_thinking(" ".join(rest))
    else:
        # Natural shorthand: `jarvis why are you stuck?`
        cmd_chat(" ".join(argv))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print()
