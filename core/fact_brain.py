"""Durable Fact Brain — ported from Stanford OpenJarvis (zero extra deps).

Combines:
- OpenJarvis LocalFactStore (memory/store.py) with cross-process flock safety
  and provenance trust tiers (trusted / auto / untrusted quarantine).
- OpenJarvis FactExtractor (memory/extractor.py) wired to JARVIS's core.gemini
  ladder (works with Gemini OR local Ollama).
- Security guard integration: every fact is scanned for prompt injections and
  scrubbed of API keys/tokens BEFORE it can ever enter JARVIS's prompt.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator, List

from core.security_guard import scan_injection, strip_credentials

try:
    import fcntl
except ImportError:  # Windows fallback
    fcntl = None

log = logging.getLogger("jarvis.fact_brain")

BASE_DIR = Path(__file__).resolve().parent.parent
FACTS_PATH = BASE_DIR / "memory" / "jarvis_facts.jsonl"

TRUST_AUTO = "auto"
TRUST_TRUSTED = "trusted"
TRUST_UNTRUSTED = "untrusted"
RECALLABLE_TRUST_TIERS = frozenset({"", TRUST_AUTO, TRUST_TRUSTED})

_MAX_FACTS = 400
_MAX_FACT_CHARS = 220
_thread_lock = threading.RLock()

_EXTRACT_PROMPT = (
    "Extract durable, long-term facts about the user from this exchange: "
    "preferences, identity, goals, ongoing projects, rules, or relationships. "
    "Ignore one-off commands, small talk, or assistant chatter. "
    "Return ONLY a JSON array of short strings (max 180 chars each). "
    "If nothing durable, return []."
)


@dataclass(slots=True)
class FactRecord:
    text: str
    trust: str = TRUST_AUTO
    source: str = "conversation"
    created_at: str = ""
    quarantine_reason: str = ""


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    lock_path = path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as f:
        if fcntl is not None:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _load_all(path: Path = FACTS_PATH) -> List[FactRecord]:
    if not path.is_file():
        return []
    out: List[FactRecord] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and obj.get("text"):
                out.append(
                    FactRecord(
                        text=str(obj["text"])[:_MAX_FACT_CHARS],
                        trust=str(obj.get("trust", TRUST_AUTO)),
                        source=str(obj.get("source", "conversation")),
                        created_at=str(obj.get("created_at", "")),
                        quarantine_reason=str(obj.get("quarantine_reason", "")),
                    )
                )
    except Exception as exc:
        log.debug("Fact brain read failed: %s", exc)
    return out


def _save_all(facts: List[FactRecord], path: Path = FACTS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    lines = [json.dumps(asdict(f), ensure_ascii=False) for f in facts[-_MAX_FACTS:]]
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    os.replace(tmp, path)


def add_fact(
    text: str,
    *,
    trusted: bool = False,
    source: str = "conversation",
    path: Path = FACTS_PATH,
) -> FactRecord | None:
    """Validate, redact secrets, scan for prompt injection, and persist a fact."""
    cleaned = strip_credentials((text or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned)[:_MAX_FACT_CHARS]
    if len(cleaned) < 4:
        return None

    scan = scan_injection(cleaned)
    if not scan.is_clean:
        trust = TRUST_UNTRUSTED
        reason = ", ".join(f.pattern_name for f in scan.findings[:3])
    else:
        trust = TRUST_TRUSTED if trusted else TRUST_AUTO
        reason = ""

    rec = FactRecord(
        text=cleaned,
        trust=trust,
        source=source,
        created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        quarantine_reason=reason,
    )

    with _thread_lock, _file_lock(path):
        facts = _load_all(path)
        key = cleaned.lower()
        for existing in facts:
            if existing.text.lower() == key:
                # Promote auto -> trusted if user explicitly vouches for it.
                if trusted and existing.trust == TRUST_AUTO:
                    existing.trust = TRUST_TRUSTED
                    _save_all(facts, path)
                return existing
        facts.append(rec)
        _save_all(facts, path)
    return rec


def list_facts(*, include_quarantined: bool = False, path: Path = FACTS_PATH) -> List[FactRecord]:
    with _thread_lock:
        facts = _load_all(path)
    if include_quarantined:
        return facts
    return [f for f in facts if f.trust in RECALLABLE_TRUST_TIERS]


def search_facts(query: str, limit: int = 8, path: Path = FACTS_PATH) -> List[FactRecord]:
    tokens = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(t) > 1]
    facts = list_facts(include_quarantined=False, path=path)
    if not tokens:
        return facts[-limit:]
    scored: List[tuple[int, FactRecord]] = []
    for f in facts:
        low = f.text.lower()
        hits = sum(1 for t in tokens if t in low)
        if hits:
            scored.append((hits, f))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [f for _, f in scored[:limit]]


def format_for_prompt(max_items: int = 18, path: Path = FACTS_PATH) -> str:
    """Return safe, recallable durable facts formatted for the system prompt."""
    facts = list_facts(include_quarantined=False, path=path)[-max_items:]
    if not facts:
        return ""
    lines = ["[VERIFIED BRAIN FACTS — OpenJarvis Provenance Store]"]
    for f in facts:
        tag = "★" if f.trust == TRUST_TRUSTED else "•"
        lines.append(f"{tag} {f.text}")
    return "\n".join(lines)


def _parse_fact_array(raw: str) -> List[str]:
    text = (raw or "").strip()
    m = re.search(r"\[.*\]", text, re.DOTALL)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    out: List[str] = []
    seen: set[str] = set()
    for item in arr:
        s = str(item).strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s[:_MAX_FACT_CHARS])
    return out[:6]


def extract_and_store_async(user_text: str, assistant_text: str = "") -> None:
    """Background OpenJarvis FactExtractor via JARVIS's core.gemini ladder."""
    user_text = (user_text or "").strip()
    if len(user_text) < 12:
        return

    def _worker() -> None:
        try:
            from core import gemini

            exchange = f"User: {user_text}"
            if assistant_text.strip():
                exchange += f"\nAssistant: {assistant_text.strip()[:500]}"
            prompt = f"{_EXTRACT_PROMPT}\n\n{exchange}"
            resp = gemini.text(prompt, tier=gemini.FAST, timeout_ms=12_000)
            for fact in _parse_fact_array(resp):
                add_fact(fact, trusted=False, source="auto_extract")
        except Exception as exc:
            log.debug("Fact extract skipped: %s", exc)

    threading.Thread(target=_worker, daemon=True, name="JarvisFactExtract").start()
