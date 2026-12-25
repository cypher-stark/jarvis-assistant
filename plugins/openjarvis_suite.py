"""OpenJarvis Tool Suite plugin — safe Calculator, Git, SQLite, File Reader & PDF.

Ported cleanly from Stanford OpenJarvis (tools/calculator.py, git_tool.py,
db_query.py, file_read.py, pdf_tool.py) with automatic credential redaction
from core.security_guard.
"""

from __future__ import annotations

import ast
import math
import operator
import sqlite3
import subprocess
from pathlib import Path

from core.security_guard import is_sensitive_path
from core.security_guard import strip_credentials

PLUGIN = {
    "name": "openjarvis_tools",
    "description": (
        "Stanford OpenJarvis utility suite for exact math, git inspection, "
        "read-only SQLite queries, secret-redacted file reading, and PDF text extraction. "
        "Actions: 'calc' (safe math expression), "
        "'git' (status, log, branch, diff on a repo path), "
        "'sqlite' (read-only SELECT/PRAGMA query on a .db file), "
        "'read_file' (read text file safely with secrets redacted)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: calc, git, sqlite, read_file",
            },
            "expression": {
                "type": "STRING",
                "description": "Math expression for action='calc' (e.g. 'sqrt(144) + 2**8').",
            },
            "path": {
                "type": "STRING",
                "description": "Repo/file/database path for git, sqlite, or read_file.",
            },
            "subcommand": {
                "type": "STRING",
                "description": "For git: status, log, branch, or diff (default: status).",
            },
            "query": {
                "type": "STRING",
                "description": "Read-only SQL SELECT/PRAGMA query for sqlite.",
            },
        },
        "required": ["action"],
    },
}

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_SAFE_MATH = {
    k: getattr(math, k)
    for k in (
        "abs", "sqrt", "sin", "cos", "tan", "asin", "acos", "atan",
        "log", "log10", "exp", "floor", "ceil", "pi", "e", "pow", "hypot",
    )
    if hasattr(math, k)
}
_SAFE_MATH["abs"] = abs
_SAFE_MATH["round"] = round


def _eval_node(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id in _SAFE_MATH:
        return _SAFE_MATH[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval_node(node.left), _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(float(right)) > 1000:
            raise ValueError("Exponent too large")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_MATH:
        fn = _SAFE_MATH[node.func.id]
        if callable(fn):
            args = [_eval_node(a) for a in node.args]
            return fn(*args)
    raise ValueError(f"Unsupported expression element: {type(node).__name__}")


def _safe_calc(expr: str) -> str:
    tree = ast.parse(expr.strip(), mode="eval")
    val = _eval_node(tree.body)
    return f"{expr.strip()} = {val}"


def _git_inspect(repo_path: str, sub: str) -> str:
    cwd = Path(repo_path or Path.cwd()).expanduser().resolve()
    if not cwd.is_dir():
        return f"Directory not found: {cwd}"
    cmds = {
        "status": ["git", "status", "--short", "--branch"],
        "log": ["git", "log", "--oneline", "-n", "10"],
        "branch": ["git", "branch", "-vv"],
        "diff": ["git", "diff", "--stat"],
    }
    cmd = cmds.get(sub.lower().strip(), cmds["status"])
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=6, check=False)
    out = strip_credentials((proc.stdout or proc.stderr or "").strip())
    if not out:
        return f"git {sub} returned no output (clean)."
    return f"git {sub} ({cwd.name}):\n{out[:2500]}"


def _sqlite_query(db_path: str, query: str) -> str:
    q = (query or "").strip()
    if not q or not q.lower().lstrip().startswith(("select", "pragma", "with", "explain")):
        return "Only read-only SELECT / PRAGMA / WITH / EXPLAIN queries are permitted."
    p = Path(db_path).expanduser().resolve()
    if is_sensitive_path(p):
        return f"Access refused: protected sensitive database ({p.name})."
    if not p.is_file():
        return f"SQLite DB not found: {p}"
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    try:
        cur = conn.execute(q)
        rows = cur.fetchmany(25)
        cols = [d[0] for d in (cur.description or [])]
        if not rows:
            return "Query returned 0 rows."
        lines = [" | ".join(cols)] if cols else []
        lines.extend(" | ".join(str(v) for v in r) for r in rows)
        return strip_credentials("\n".join(lines)[:2500])
    finally:
        conn.close()


def _safe_read_file(file_path: str) -> str:
    p = Path(file_path).expanduser().resolve()
    if is_sensitive_path(p):
        return f"Access refused: protected sensitive file ({p.name})."
    if not p.is_file():
        return f"File not found: {p}"
    if p.stat().st_size > 2_000_000:
        return f"File too large ({p.stat().st_size} bytes) — showing skipped."
    if p.suffix.lower() == ".pdf":
        try:
            import pypdf
            reader = pypdf.PdfReader(str(p))
            txt = "\n".join((pg.extract_text() or "") for pg in reader.pages[:8])
            return strip_credentials(txt.strip()[:3000]) or "PDF had no extractable text."
        except Exception:
            return "PDF reading needs pypdf installed."
    text = p.read_text(encoding="utf-8", errors="replace")
    return strip_credentials(text[:3000])


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {msg}")
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters or {}
        action = str(p.get("action", "") or "").strip().lower()
        if action == "calc":
            msg = _safe_calc(str(p.get("expression", "")))
        elif action == "git":
            msg = _git_inspect(str(p.get("path", "")), str(p.get("subcommand", "status")))
        elif action == "sqlite":
            msg = _sqlite_query(str(p.get("path", "")), str(p.get("query", "")))
        elif action == "read_file":
            msg = _safe_read_file(str(p.get("path", "")))
        else:
            msg = "Unknown openjarvis_tools action. Use calc, git, sqlite, or read_file."
        _log(player, msg.splitlines()[0][:140])
        return msg
    except Exception as exc:
        return f"OpenJarvis tool error: {exc}"
