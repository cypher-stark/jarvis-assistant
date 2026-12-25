"""plugins/pdf_maker.py — Real styled PDF creator & research-to-PDF plugin for JARVIS.

Replaces fake placeholder `.txt` files and broken `file://` browser tabs with
real, verified, multi-page styled PDFs saved to `~/Downloads/` and opened in
macOS Preview.
"""

from __future__ import annotations

from core import pdf_builder

PLUGIN = {
    "name": "pdf_maker",
    "description": (
        "Creates a REAL, beautifully formatted, multi-page PDF document saved to "
        "~/Downloads/ (or output_path), verifies it exists and is readable, and "
        "automatically opens it in Preview. ALWAYS use this tool whenever the user "
        "asks to create/make/generate/export a PDF, roadmap PDF, study guide PDF, "
        "report PDF, or notes PDF (e.g. 'make a pdf how to learn ai/ml', 'pdf bnao "
        "aur open kro'). Do NOT use file_controller create_file with a placeholder "
        "or browser_control to open a PDF you haven't created yet. If content is "
        "omitted or short, set research=true (or leave it unset) and this tool "
        "automatically researches the web and synthesizes the full guide before "
        "building the PDF."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "title": {
                "type": "STRING",
                "description": "Clear title/topic for the PDF (e.g. 'AI and ML Learning Roadmap 2027').",
            },
            "content": {
                "type": "STRING",
                "description": (
                    "Optional Markdown body or notes. If omitted or short (<160 chars), "
                    "JARVIS automatically researches the topic and writes a complete guide."
                ),
            },
            "output_path": {
                "type": "STRING",
                "description": "Optional filename or absolute path. Defaults to ~/Downloads/<Title>.pdf.",
            },
            "subtitle": {
                "type": "STRING",
                "description": "Optional short subtitle shown on the cover banner.",
            },
            "research": {
                "type": "BOOLEAN",
                "description": "If true, gather live web sources and synthesize the full document.",
            },
            "open_after": {
                "type": "BOOLEAN",
                "description": "Open the verified PDF in macOS Preview after creating it (default true).",
            },
        },
        "required": ["title"],
    },
}


def _emit_log(player, text: str) -> None:
    if player is None:
        return
    try:
        player.write_log(text)
    except Exception:
        pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    title = str(params.get("title") or "").strip()
    if not title:
        return "Please provide a title or topic for the PDF."

    content = str(params.get("content") or "")
    output_path = str(params.get("output_path") or "")
    subtitle = str(params.get("subtitle") or "")
    raw_research = params.get("research")
    research = bool(raw_research) if isinstance(raw_research, bool) else None
    raw_open = params.get("open_after")
    open_after = True if raw_open is None else bool(raw_open)

    try:
        result = pdf_builder.create_pdf(
            title,
            content=content,
            output_path=output_path,
            subtitle=subtitle,
            research=research,
            open_after=open_after,
            on_status=lambda msg: _emit_log(player, f"SYS: {msg}"),
        )
    except Exception as exc:
        err = f"Failed to create PDF '{title}': {exc}"
        _emit_log(player, f"ERR: {err}")
        return err

    path = result["path"]
    pages = result["pages"]
    kb = result["kb"]
    opened = result.get("opened", False)
    open_msg = result.get("open_message", "")

    summary = (
        f"PDF created and verified: {path} "
        f"({pages} {'page' if pages == 1 else 'pages'}, {kb} KB)"
    )
    if open_after:
        summary += " and opened in Preview." if opened else f" (could not auto-open: {open_msg})."
    else:
        summary += "."

    _emit_log(player, f"FILE: {summary}")
    if player is not None:
        try:
            player.show_content(
                f"PDF READY — {result['title']}",
                f"File: {path}\n"
                f"Pages: {pages}  |  Size: {kb} KB  |  "
                f"Sources: {result.get('sources_count', 0)}\n"
                f"Status: {'Opened in Preview' if opened else 'Saved to Downloads'}",
            )
        except Exception:
            pass
    return summary
