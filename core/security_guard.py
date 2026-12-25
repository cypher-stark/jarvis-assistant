"""Security guard — ported from Stanford OpenJarvis (zero extra dependencies).

Combines:
- CredentialStripper & wrap_tool_output (openjarvis/security/credential_stripper.py)
- InjectionScanner (openjarvis/security/injection_scanner.py)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import List, Tuple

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
    ("api_key", re.compile(r"sk-[a-zA-Z0-9_-]{20,}")),
    ("gemini_key", re.compile(r"AIza[0-9A-Za-z\-_]{30,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_token", re.compile(r"ghp_[a-zA-Z0-9]{36}")),
    ("github_token", re.compile(r"gho_[a-zA-Z0-9]{36}")),
    ("slack_token", re.compile(r"xoxb-[0-9A-Za-z\-]+")),
    ("mem0_key", re.compile(r"m0-[a-zA-Z0-9_\-]{16,}")),
    ("bearer_token", re.compile(r"Bearer\s+[a-zA-Z0-9_\-.]{20,}")),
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


def scan_injection(text: str) -> InjectionScanResult:
    return _SCANNER.scan(text)


__all__ = [
    "CredentialStripper",
    "InjectionScanner",
    "InjectionScanResult",
    "ScanFinding",
    "ThreatLevel",
    "scan_injection",
    "strip_credentials",
    "wrap_tool_output",
]
