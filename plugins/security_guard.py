"""Security guard plugin — exposes OpenJarvis security & OpenUltron owner lock."""

from __future__ import annotations

from core import owner_lock
from core.security_guard import scan_injection, strip_credentials, wrap_tool_output

PLUGIN = {
    "name": "security_guard",
    "description": (
        "Inspect suspicious text, emails, web snippets, or commands for prompt "
        "injection attacks, redact leaked API keys/tokens, wrap untrusted content, "
        "or check/toggle the local owner lock. "
        "Actions: 'scan' (check text for prompt/shell injection), "
        "'redact' (strip API keys/tokens from text), "
        "'wrap' (redact and wrap untrusted tool output), "
        "'lock_status' (check whether owner lock is enabled), "
        "'lock_enable' (enable local ~/.jarvis/owner.key), "
        "'lock_disable' (disable local owner lock)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "One of: scan, redact, wrap, lock_status, lock_enable, lock_disable"
                ),
            },
            "text": {
                "type": "STRING",
                "description": "Text to scan, redact, or wrap (for scan/redact/wrap).",
            },
            "source": {
                "type": "STRING",
                "description": "Source label when wrapping untrusted text (default: 'external').",
            },
        },
        "required": ["action"],
    },
}


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {msg}")
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = str((parameters or {}).get("action", "scan")).strip().lower()
        text = str((parameters or {}).get("text", "") or "")
        source = str((parameters or {}).get("source", "external") or "external").strip()

        if action == "scan":
            res = scan_injection(text)
            if res.is_clean:
                msg = "Scan clean — no prompt injection, shell injection, or exfiltration patterns detected."
            else:
                hits = ", ".join(
                    f"{f.pattern_name} ({f.threat_level.value})" for f in res.findings[:5]
                )
                msg = (
                    f"Threat detected ({res.threat_level.value.upper()}): "
                    f"{len(res.findings)} finding(s) — {hits}."
                )
            _log(player, msg)
            return msg

        if action == "redact":
            cleaned = strip_credentials(text)
            changed = cleaned != text
            msg = (
                f"Credentials redacted:\n{cleaned}"
                if changed
                else "No credentials detected in the provided text."
            )
            _log(player, "Redacted credentials from text." if changed else msg)
            return msg

        if action == "wrap":
            wrapped = wrap_tool_output(source, text)
            _log(player, f"Wrapped untrusted content from {source}.")
            return wrapped

        if action == "lock_status":
            msg = (
                f"Owner lock is ON (key stored at {owner_lock.KEY})."
                if owner_lock.locked()
                else "Owner lock is OFF (open local mode)."
            )
            _log(player, msg)
            return msg

        if action == "lock_enable":
            owner_lock.enable()
            msg = (
                f"Owner lock enabled. Key saved privately at {owner_lock.KEY} "
                "(not printed here for safety)."
            )
            _log(player, msg)
            return msg

        if action == "lock_disable":
            owner_lock.disable()
            msg = "Owner lock disabled. Sensitive actions are now open locally."
            _log(player, msg)
            return msg

        return f"Unknown security_guard action '{action}'. Use scan, redact, wrap, lock_status, lock_enable, or lock_disable."
    except Exception as exc:
        return f"Security guard failed: {exc}"
