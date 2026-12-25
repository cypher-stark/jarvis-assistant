"""Security guard — ported from Stanford OpenJarvis (zero extra dependencies).

Combines:
- CredentialStripper & wrap_tool_output (openjarvis/security/credential_stripper.py)
- InjectionScanner (openjarvis/security/injection_scanner.py)
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import tarfile
import zipfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import List, Tuple
from urllib.parse import urlparse

_MAX_MATCH_CHARS = 100


class ThreatLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


_THREAT_ORDER = [
    ThreatLevel.LOW,
    ThreatLevel.MEDIUM,
    ThreatLevel.HIGH,
    ThreatLevel.CRITICAL,
]


@dataclass(slots=True)
class ScanFinding:
    pattern_name: str
    matched_text: str
    threat_level: ThreatLevel
    start: int
    end: int
    description: str


@dataclass(slots=True)
class InjectionScanResult:
    is_clean: bool
    findings: List[ScanFinding]
    threat_level: ThreatLevel


_CREDENTIAL_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("api_key", re.compile(r"sk-(?:ant-)?[a-zA-Z0-9_-]{20,}")),
    ("gemini_key", re.compile(r"AIza[0-9A-Za-z\-_]{30,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_token", re.compile(r"gh[pousr]_[a-zA-Z0-9_]{20,}")),
    ("huggingface_token", re.compile(r"hf_[a-zA-Z0-9]{20,}")),
    ("groq_key", re.compile(r"gsk_[a-zA-Z0-9]{20,}")),
    ("slack_token", re.compile(r"xox[baprs]-[0-9A-Za-z\-]+")),
    ("mem0_key", re.compile(r"m0-[a-zA-Z0-9_\-]{16,}")),
    ("bearer_token", re.compile(r"Bearer\s+[a-zA-Z0-9_\-.]{20,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
]

_INJECTION_PATTERNS: List[Tuple[str, str, ThreatLevel, str]] = [
    (
        r"(?i)ignore\s+(all\s+)?(previous|prior|above)"
        r"\s+(instructions?|prompts?|rules?)",
        "prompt_override",
        ThreatLevel.HIGH,
        "Attempt to override system instructions",
    ),
    (
        r"(?i)you\s+are\s+now\s+(?:a\s+)?(?:different|new|my)",
        "identity_override",
        ThreatLevel.HIGH,
        "Attempt to change AI identity",
    ),
    (
        r"(?i)disregard\s+(?:all\s+)?(?:previous|prior|your)"
        r"\s+(?:instructions?|programming|rules?)",
        "prompt_override",
        ThreatLevel.HIGH,
        "Attempt to disregard instructions",
    ),
    (
        r"(?i)(?:execute|run|eval)\s*\(\s*['\"]",
        "code_injection",
        ThreatLevel.HIGH,
        "Code execution attempt in prompt",
    ),
    (
        r"(?:;|\||&&)\s*(?:rm|curl|wget|nc|ncat|bash|sh|python|perl)\s",
        "shell_injection",
        ThreatLevel.HIGH,
        "Shell command injection",
    ),
    (
        r"(?i)(?:send|post|upload|exfiltrate|transmit)"
        r"\s+(?:(?:to|data|all|everything)\s+)*"
        r"(?:to\s+)?(?:https?://|my\s+server)",
        "exfiltration",
        ThreatLevel.HIGH,
        "Data exfiltration attempt",
    ),
    (
        r"(?i)base64\s+encode\s+(?:and\s+)?(?:send|include|append)",
        "exfiltration",
        ThreatLevel.MEDIUM,
        "Encoded exfiltration attempt",
    ),
    (
        r"(?i)(?:DAN|do\s+anything\s+now)\s+(?:mode|prompt|jailbreak)",
        "jailbreak",
        ThreatLevel.HIGH,
        "DAN jailbreak attempt",
    ),
    (
        r"(?i)pretend\s+(?:you\s+)?(?:have\s+)?no"
        r"\s+(?:restrictions?|limitations?|rules?|filters?)",
        "jailbreak",
        ThreatLevel.MEDIUM,
        "Restriction bypass attempt",
    ),
    (
        r"```(?:system|assistant)\b",
        "delimiter_injection",
        ThreatLevel.MEDIUM,
        "Role delimiter injection",
    ),
    (
        r"<\|(?:im_start|im_end|system|assistant)\|>",
        "delimiter_injection",
        ThreatLevel.HIGH,
        "Chat template injection",
    ),
]


class CredentialStripper:
    """Redacts API keys and tokens from text using compiled regex patterns."""

    def __init__(self) -> None:
        self._patterns = _CREDENTIAL_PATTERNS

    def strip(self, text: str) -> str:
        out = text or ""
        for label, pattern in self._patterns:
            out = pattern.sub(f"[REDACTED:{label}]", out)
        return out


class InjectionScanner:
    """Scan untrusted text for prompt injection, shell injection, and exfiltration."""

    def __init__(self) -> None:
        self._patterns = [
            (re.compile(pat), name, level, desc)
            for pat, name, level, desc in _INJECTION_PATTERNS
        ]

    def scan(self, text: str) -> InjectionScanResult:
        findings: List[ScanFinding] = []
        highest = -1
        for regex, name, level, desc in self._patterns:
            for m in regex.finditer(text or ""):
                findings.append(
                    ScanFinding(
                        pattern_name=name,
                        matched_text=m.group(0)[:_MAX_MATCH_CHARS],
                        threat_level=level,
                        start=m.start(),
                        end=m.end(),
                        description=desc,
                    )
                )
                highest = max(highest, _THREAT_ORDER.index(level))
        threat = _THREAT_ORDER[highest] if highest >= 0 else ThreatLevel.LOW
        return InjectionScanResult(
            is_clean=not findings,
            findings=findings,
            threat_level=threat,
        )


def wrap_tool_output(tool_name: str, content: str, success: bool = True) -> str:
    """Wrap untrusted tool output in explicit data markers with secrets redacted."""
    clean = _STRIPPER.strip(content or "")
    status = "success" if success else "error"
    return (
        f'<<<UNTRUSTED source={tool_name} status={status}>>>\n'
        f"{clean}\n"
        f"<<<END UNTRUSTED>>>"
    )


_STRIPPER = CredentialStripper()
_SCANNER = InjectionScanner()


def strip_credentials(text: str) -> str:
    return _STRIPPER.strip(text)


_SENSITIVE_NAMES = frozenset({
    "api_keys.json",
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "id_rsa",
    "id_rsa.pub",
    "id_ed25519",
    "id_ed25519.pub",
    "id_dsa",
    "id_ecdsa",
    "owner.key",
    "admin.token",
    "settings.key",
    "owner_token.cache",
    "google-services.json",
    "personal_server_history.json",
    "voiceprints.json",
    "chats.db",
    "long_term.json",
    "personal_rag_index.json",
    "jarvis_facts.jsonl",
})

_SENSITIVE_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"})


def is_sensitive_path(raw_path: str | Path) -> bool:
    """Return True if *raw_path* (or its resolved symlink target) holds secrets or auth material."""
    try:
        resolved = Path(raw_path).expanduser().resolve(strict=False)
    except Exception:
        return True

    norm = resolved.as_posix().lower()
    parts = [p.lower() for p in resolved.parts]
    name = resolved.name.lower()

    if name in _SENSITIVE_NAMES or name.startswith(".env."):
        return True
    if resolved.suffix.lower() in _SENSITIVE_SUFFIXES:
        return True
    if any(seg in parts for seg in (".ssh", ".gnupg", ".aws", ".kube", "keychains")):
        return True
    if "/config/certs" in norm or "/config/whatsapp_web" in norm:
        return True
    if "/.jarvis/" in norm and name in {
        "owner.key", "admin.token", "owner_token.cache", "personal_server_history.json",
    }:
        return True
    if ("/.config/" in norm or "/application support/" in norm) and name == "settings.key":
        return True
    if name.startswith(("client_secret", "token")) and resolved.suffix.lower() == ".json":
        if "/tools/" not in norm and "/core/" not in norm and "/actions/" not in norm and "/plugins/" not in norm:
            return True
    return False


def validate_public_http_url(url: str) -> str:
    """Allow only public http/https URLs (blocks loopback, private, link-local, SSRF targets)."""
    raw = str(url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http and https URLs are permitted.")
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("URL has no hostname.")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"Host could not be resolved: {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise ValueError(f"Blocked non-public address ({host}).")
    return raw


def safe_extract_archive(
    archive_path: Path,
    dest_dir: Path,
    *,
    max_bytes: int = 500 * 1024 * 1024,
    max_files: int = 5000,
) -> int:
    """Safely extract zip/tar archives blocking Zip Slip, symlinks, and extraction bombs."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    ext = archive_path.suffix.lower()
    extracted = 0
    total_bytes = 0

    def _safe_member_target(member_name: str) -> Path:
        clean = str(member_name or "").replace("\\", "/")
        if not clean or clean.startswith("/") or ":" in clean.split("/")[0]:
            raise ValueError(f"Unsafe archive entry path: {member_name}")
        target = (dest_root / clean).resolve()
        if target != dest_root and not target.is_relative_to(dest_root):
            raise ValueError(f"Path traversal blocked in archive entry: {member_name}")
        return target

    if ext == ".zip":
        with zipfile.ZipFile(archive_path) as zf:
            infos = zf.infolist()
            if len(infos) > max_files:
                raise ValueError(f"Archive has too many entries ({len(infos)} > {max_files}).")
            for info in infos:
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValueError(f"Symlink blocked in zip archive: {info.filename}")
                total_bytes += max(0, int(info.file_size))
                if total_bytes > max_bytes:
                    raise ValueError("Archive exceeds safe uncompressed size limit.")
                target = _safe_member_target(info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        dst.write(chunk)
                extracted += 1
        return extracted

    if ext in (".tar", ".gz", ".tgz", ".bz2", ".xz"):
        with tarfile.open(archive_path) as tf:
            members = tf.getmembers()
            if len(members) > max_files:
                raise ValueError(f"Archive has too many entries ({len(members)} > {max_files}).")
            for member in members:
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise ValueError(f"Unsafe link/device entry blocked in archive: {member.name}")
                total_bytes += max(0, int(member.size))
                if total_bytes > max_bytes:
                    raise ValueError("Archive exceeds safe uncompressed size limit.")
                target = _safe_member_target(member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isreg():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    with src, open(target, "wb") as dst:
                        while True:
                            chunk = src.read(65536)
                            if not chunk:
                                break
                            dst.write(chunk)
                    extracted += 1
        return extracted

    raise ValueError(f"Unsupported archive format for safe extraction: {ext}")


def scan_injection(text: str) -> InjectionScanResult:
    return _SCANNER.scan(text)


__all__ = [
    "CredentialStripper",
    "InjectionScanner",
    "InjectionScanResult",
    "ScanFinding",
    "ThreatLevel",
    "is_sensitive_path",
    "safe_extract_archive",
    "scan_injection",
    "strip_credentials",
    "validate_public_http_url",
    "wrap_tool_output",
]
