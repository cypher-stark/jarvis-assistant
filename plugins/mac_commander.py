"""Unified macOS App, Search, Click & System Manager plugin for JARVIS.

Gives JARVIS reliable control over every installed Mac app, Spotlight search,
web search, coordinate clicking, visible-button clicking (via System Events),
typing, hotkeys, scrolling, quitting/focusing apps, and live permission checks.

Follows AGENTS.md rules:
  - Worker-thread safe (never touches Qt widgets)
  - Never raises exceptions
  - Short natural-language spoken replies
  - Honest Accessibility check before claiming a click/keystroke succeeded
"""

from __future__ import annotations

import ctypes
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any

from core import installed_apps

PLUGIN = {
    "name": "mac_commander",
    "description": (
        "All-in-one macOS control tool: open/quit/focus/list ANY installed Mac app "
        "(Finder, VS Code, Safari, WhatsApp, Notion, Xcode, Claude, ChatGPT, Sweep, "
        "Telegram, Discord, etc.), run Spotlight search, search the web/URLs, click "
        "screen coordinates or named UI buttons, type text, press hotkeys, scroll, "
        "and check or open macOS Accessibility/Screen Recording permissions."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "One of: open_app, quit_app, list_apps, running_apps, "
                    "spotlight_search, web_search, open_url, click, click_button, "
                    "type, hotkey, scroll, permissions, open_permissions"
                ),
            },
            "target": {
                "type": "STRING",
                "description": "App name, URL, search query, button name, text to type, or hotkey (e.g. 'cmd+c').",
            },
            "x": {"type": "NUMBER", "description": "Screen X coordinate for click."},
            "y": {"type": "NUMBER", "description": "Screen Y coordinate for click."},
            "amount": {"type": "NUMBER", "description": "Scroll amount (negative = down, positive = up)."},
        },
        "required": ["action"],
    },
}


def check_permissions() -> dict[str, bool]:
    try:
        app_svc = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        app_svc.AXIsProcessTrusted.restype = ctypes.c_bool
        ax_ok = bool(app_svc.AXIsProcessTrusted())
    except Exception:
        ax_ok = False
    try:
        cg = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        sr_ok = bool(cg.CGPreflightScreenCaptureAccess())
    except Exception:
        sr_ok = False
    return {"accessibility": ax_ok, "screen_recording": sr_ok}


def _ax_missing_msg() -> str:
    return (
        "Accessibility permission is OFF in macOS System Settings -> Privacy & Security -> "
        "Accessibility. Please enable Terminal and Python 3.13 so I can click and type."
    )


def _open_app(name: str) -> str:
    clean = name.strip()
    if not clean:
        return "Tell me which app to open."
    app = installed_apps.find(clean)
    if app is not None:
        ok = installed_apps.launch(app)
        if ok:
            return f"Opened {app.name}."
    # Direct macOS fallback via `open -a`
    r = subprocess.run(["open", "-a", clean], capture_output=True, text=True)
    if r.returncode == 0:
        return f"Opened {clean}."
    near = installed_apps.closest(clean, n=4)
    hint = f" Closest installed apps: {', '.join(near)}." if near else ""
    return f"Could not find an app named '{clean}'.{hint}"


def _quit_app(name: str) -> str:
    clean = name.strip().replace("\\", "").replace('"', "").replace("\n", "").replace("\r", "")
    if not clean:
        return "Tell me which app to quit."
    r = subprocess.run(
        ["osascript", "-e", f'tell application "{clean}" to quit'],
        capture_output=True,
        text=True,
    )
    if r.returncode == 0:
        return f"Quit {clean}."
    return f"Could not quit '{clean}': {(r.stderr or '').strip()[:120]}"


def _list_running() -> str:
    r = subprocess.run(
        ["osascript", "-e", 'tell application "System Events" to get name of (processes where background only is false)'],
        capture_output=True,
        text=True,
    )
    if r.returncode == 0 and r.stdout.strip():
        return f"Running apps: {r.stdout.strip()}"
    return "Could not list running apps."


def _click_button_by_name(label: str) -> str:
    perms = check_permissions()
    if not perms["accessibility"]:
        return _ax_missing_msg()
    clean = label.strip().replace("\\", "").replace('"', "").replace("\n", "").replace("\r", "")
    if not clean:
        return "Tell me the name of the button to click."
    script = (
        'tell application "System Events"\n'
        '  set frontApp to first application process whose frontmost is true\n'
        '  tell frontApp\n'
        f'    try\n      click button "{clean}" of window 1\n      return "clicked"\n    end try\n'
        f'    try\n      click menu item "{clean}" of menu 1 of menu bar item 1 of menu bar 1\n      return "clicked"\n    end try\n'
        '  end tell\n'
        'end tell\n'
        'return "not_found"'
    )
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode == 0 and "clicked" in r.stdout:
        return f"Clicked '{clean}'."
    return f"Could not find a button named '{clean}' in the front window."


def run(parameters: dict[str, Any], player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action", "permissions")).strip().lower()
    target = str(p.get("target", "") or "").strip()

    try:
        if action == "open_app":
            reply = _open_app(target)
        elif action == "quit_app":
            reply = _quit_app(target)
        elif action == "list_apps":
            apps = sorted({a.name for a in installed_apps.catalog()})
            preview = ", ".join(apps[:30])
            reply = f"Found {len(apps)} installed apps (e.g. {preview}{'…' if len(apps) > 30 else ''})."
        elif action == "running_apps":
            reply = _list_running()
        elif action == "web_search":
            if not target:
                reply = "Tell me what to search."
            else:
                url = f"https://www.google.com/search?q={urllib.parse.quote_plus(target)}"
                subprocess.run(["open", url], check=False)
                reply = f"Searching the web for '{target}'."
        elif action == "open_url":
            low_t = target.lower().strip()
            if not target or any(low_t.startswith(b) for b in ("javascript:", "vbscript:", "data:", "file:", "-")):
                reply = "Refused unsafe URL."
            else:
                url = target if low_t.startswith(("http://", "https://")) else f"https://{target}"
                subprocess.run(["open", "--", url], check=False)
                reply = f"Opened {url}."
        elif action == "spotlight_search":
            if not check_permissions()["accessibility"]:
                return _ax_missing_msg()
            import pyautogui, time

            pyautogui.hotkey("command", "space")
            time.sleep(0.35)
            if target:
                pyautogui.write(target, interval=0.02)
            reply = f"Opened Spotlight for '{target}'." if target else "Opened Spotlight."
        elif action == "click":
            if not check_permissions()["accessibility"]:
                return _ax_missing_msg()
            import pyautogui

            x, y = p.get("x"), p.get("y")
            if x is None or y is None:
                reply = "Provide x and y coordinates to click."
            else:
                pyautogui.click(int(x), int(y))
                reply = f"Clicked at ({int(x)}, {int(y)})."
        elif action == "click_button":
            reply = _click_button_by_name(target)
        elif action == "type":
            if not check_permissions()["accessibility"]:
                return _ax_missing_msg()
            import pyautogui

            pyautogui.write(target, interval=0.015)
            reply = f"Typed {len(target)} character(s)."
        elif action == "hotkey":
            if not check_permissions()["accessibility"]:
                return _ax_missing_msg()
            import pyautogui

            keys = [k.strip().lower().replace("cmd", "command") for k in target.replace("-", "+").split("+") if k.strip()]
            if not keys:
                reply = "Provide a hotkey like cmd+c or cmd+tab."
            else:
                pyautogui.hotkey(*keys)
                reply = f"Pressed {'+'.join(keys)}."
        elif action == "scroll":
            if not check_permissions()["accessibility"]:
                return _ax_missing_msg()
            import pyautogui

            amt = int(p.get("amount", -5))
            pyautogui.scroll(amt)
            reply = f"Scrolled {'up' if amt > 0 else 'down'}."
        elif action == "permissions":
            perms = check_permissions()
            reply = (
                f"Accessibility: {'ON' if perms['accessibility'] else 'OFF'}; "
                f"Screen Recording: {'ON' if perms['screen_recording'] else 'OFF'}."
            )
        elif action == "open_permissions":
            subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"], check=False)
            reply = "Opened System Settings Privacy & Security -> Accessibility."
        else:
            reply = f"Unknown mac_commander action '{action}'."
    except Exception as exc:
        reply = f"Sir, mac_commander failed: {exc}"

    if player:
        try:
            player.write_log(f"JARVIS: {reply}")
        except Exception:
            pass
    return reply
