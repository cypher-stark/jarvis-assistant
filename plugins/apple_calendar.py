"""Apple Calendar & Reminders plugin — adapted from Stanford OpenJarvis.

Uses OpenJarvis's read-only macOS Calendar SQLite connector (handling recurring
occurrences and wall-clock timezones) when Full Disk Access is granted, and
gracefully falls back to AppleScript (`osascript`) for Calendar & Reminders.
"""

from __future__ import annotations

import platform
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_CAL_DB = (
    Path.home()
    / "Library"
    / "Group Containers"
    / "group.com.apple.calendar"
    / "Calendar.sqlitedb"
)
_APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

_EVENT_COLUMNS = """\
SELECT
    ci.ROWID,
    ci.summary,
    ci.description,
    ci.start_date,
    ci.end_date,
    ci.all_day,
    ci.start_tz,
    c.title AS calendar_title
"""

_EVENTS_QUERY = (
    _EVENT_COLUMNS
    + """\
FROM CalendarItem ci
JOIN Calendar c ON ci.calendar_id = c.ROWID
WHERE ci.start_date BETWEEN ? AND ?
  AND ci.summary IS NOT NULL
  AND ci.hidden = 0
ORDER BY ci.start_date ASC
LIMIT ?
"""
)

_SEARCH_QUERY = (
    _EVENT_COLUMNS
    + """\
FROM CalendarItem ci
JOIN Calendar c ON ci.calendar_id = c.ROWID
WHERE ci.summary LIKE ?
  AND ci.hidden = 0
ORDER BY ci.start_date DESC
LIMIT ?
"""
)

PLUGIN = {
    "name": "apple_calendar",
    "description": (
        "Read upcoming events, search Apple Calendar events, or list incomplete "
        "Apple Reminders on macOS. "
        "Modes: 'upcoming' (events for the next N days, default 7), "
        "'search' (keyword search in event titles), "
        "'reminders' (incomplete macOS Reminders)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {
                "type": "STRING",
                "description": "One of: upcoming, search, reminders (default: upcoming).",
            },
            "days_ahead": {
                "type": "INTEGER",
                "description": "Days ahead to fetch for mode='upcoming' (default: 7).",
            },
            "query": {
                "type": "STRING",
                "description": "Search keyword for mode='search'.",
            },
            "max_results": {
                "type": "INTEGER",
                "description": "Maximum items to return (default: 15).",
            },
        },
        "required": [],
    },
}


def _apple_ts(seconds: float) -> datetime:
    return _APPLE_EPOCH + timedelta(seconds=seconds)


def _to_apple_ts(dt: datetime) -> float:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (dt - _APPLE_EPOCH).total_seconds()


def _display_dt(
    start_ts: float,
    end_ts: Optional[float],
    start_tz: Optional[str],
    all_day: bool,
) -> str:
    start_dt = _apple_ts(start_ts)
    end_dt = _apple_ts(end_ts) if end_ts else None
    if all_day or not start_tz or start_tz == "_float":
        start_dt = start_dt.replace(tzinfo=None)
        end_dt = end_dt.replace(tzinfo=None) if end_dt else None
    else:
        try:
            zone = ZoneInfo(start_tz)
            start_dt = start_dt.astimezone(zone)
            end_dt = end_dt.astimezone(zone) if end_dt else None
        except ZoneInfoNotFoundError:
            pass
    if all_day:
        return start_dt.strftime("%a, %b %-d %Y (all day)")
    label = start_dt.strftime("%a, %b %-d %Y at %-I:%M %p")
    if end_dt:
        label += end_dt.strftime(" – %-I:%M %p")
    return label


def _open_ro_db(path: Path) -> Optional[sqlite3.Connection]:
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.execute("SELECT 1 FROM Calendar LIMIT 1").fetchone()
        return conn
    except (sqlite3.Error, OSError):
        return None


def _run_osascript(script: str, timeout: int = 8) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
        return None
    except Exception:
        return None


def _upcoming_sqlite(days_ahead: int, limit: int) -> Optional[str]:
    conn = _open_ro_db(_CAL_DB)
    if conn is None:
        return None
    try:
        now = datetime.now(tz=timezone.utc)
        rows = conn.execute(
            _EVENTS_QUERY,
            (_to_apple_ts(now), _to_apple_ts(now + timedelta(days=days_ahead)), limit),
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not rows:
        return f"No Apple Calendar events in the next {days_ahead} day(s)."
    lines = [
        f"- {r[1]} | {_display_dt(r[3], r[4], r[6], bool(r[5]))} [{r[7]}]"
        for r in rows
    ]
    return "Upcoming Apple Calendar events:\n" + "\n".join(lines)


def _search_sqlite(query: str, limit: int) -> Optional[str]:
    conn = _open_ro_db(_CAL_DB)
    if conn is None:
        return None
    try:
        rows = conn.execute(_SEARCH_QUERY, (f"%{query}%", limit)).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not rows:
        return f"No Apple Calendar events matched '{query}'."
    lines = [
        f"- {r[1]} | {_display_dt(r[3], r[4], r[6], bool(r[5]))} [{r[7]}]"
        for r in rows
    ]
    return f"Calendar matches for '{query}':\n" + "\n".join(lines)


def _upcoming_applescript(days_ahead: int, limit: int) -> str:
    script = f"""
    set startDate to (current date)
    set endDate to startDate + ({days_ahead} * days)
    set out to {{}}
    tell application "Calendar"
        repeat with cal in calendars
            set evs to (every event of cal whose start date ≥ startDate and start date ≤ endDate)
            repeat with ev in evs
                if (count of out) ≥ {limit} then exit repeat
                set end of out to ("- " & (summary of ev) & " | " & ((start date of ev) as string) & " [" & (name of cal) & "]")
            end repeat
            if (count of out) ≥ {limit} then exit repeat
        end repeat
    end tell
    if (count of out) is 0 then
        return "No Apple Calendar events in the next {days_ahead} day(s)."
    end if
    set AppleScript's text item delimiters to linefeed
    return out as string
    """
    res = _run_osascript(script)
    if res is None:
        return (
            "Apple Calendar could not be read. Grant Full Disk Access or allow "
            "Calendar automation in System Settings → Privacy & Security."
        )
    return "Upcoming Apple Calendar events:\n" + res if res.startswith("-") else res


def _search_applescript(query: str, limit: int) -> str:
    safe_q = query.replace("\\", "\\\\").replace('"', '\\"')
    script = f"""
    set out to {{}}
    tell application "Calendar"
        repeat with cal in calendars
            set evs to (every event of cal whose summary contains "{safe_q}")
            repeat with ev in evs
                if (count of out) ≥ {limit} then exit repeat
                set end of out to ("- " & (summary of ev) & " | " & ((start date of ev) as string) & " [" & (name of cal) & "]")
            end repeat
            if (count of out) ≥ {limit} then exit repeat
        end repeat
    end tell
    if (count of out) is 0 then
        return "No Apple Calendar events matched '{safe_q}'."
    end if
    set AppleScript's text item delimiters to linefeed
    return out as string
    """
    res = _run_osascript(script)
    if res is None:
        return (
            "Apple Calendar search failed. Allow Calendar automation or grant "
            "Full Disk Access in System Settings → Privacy & Security."
        )
    return f"Calendar matches for '{query}':\n" + res if res.startswith("-") else res


def _list_reminders(limit: int) -> str:
    script = f"""
    set out to {{}}
    tell application "Reminders"
        repeat with rem in (every reminder whose completed is false)
            if (count of out) ≥ {limit} then exit repeat
            set d to ""
            try
                if due date of rem is not missing value then
                    set d to " | due " & ((due date of rem) as string)
                end if
            end try
            set end of out to ("- " & (name of rem) & d)
        end repeat
    end tell
    if (count of out) is 0 then
        return "No incomplete Apple Reminders found."
    end if
    set AppleScript's text item delimiters to linefeed
    return out as string
    """
    res = _run_osascript(script)
    if res is None:
        return (
            "Apple Reminders could not be read. Allow Reminders automation in "
            "System Settings → Privacy & Security."
        )
    return "Incomplete Reminders:\n" + res if res.startswith("-") else res


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {msg}")
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        if platform.system() != "Darwin":
            return "Apple Calendar & Reminders are only available on macOS."

        params = parameters or {}
        mode = str(params.get("mode", "upcoming") or "upcoming").strip().lower()
        days_ahead = max(1, min(int(params.get("days_ahead", 7) or 7), 90))
        limit = max(1, min(int(params.get("max_results", 15) or 15), 50))
        query = str(params.get("query", "") or "").strip()

        if mode == "upcoming":
            msg = _upcoming_sqlite(days_ahead, limit) or _upcoming_applescript(days_ahead, limit)
        elif mode == "search":
            if not query:
                return "Please provide a search keyword for Apple Calendar."
            msg = _search_sqlite(query, limit) or _search_applescript(query, limit)
        elif mode == "reminders":
            msg = _list_reminders(limit)
        else:
            msg = f"Unknown apple_calendar mode '{mode}'. Use upcoming, search, or reminders."

        _log(player, msg.splitlines()[0])
        return msg
    except Exception as exc:
        return f"Apple Calendar error: {exc}"
