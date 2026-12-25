
"""Connection failure classification shared by the Live reconnect loop."""

from __future__ import annotations

import socket


_RETRYABLE_STATUS_CODES = {408, 425, 500, 502, 503, 504, 522, 524}
_NETWORK_MARKERS = (
    "connection reset",
    "connection refused",
    "connection closed",
    "connection lost",
    "network is unreachable",
    "temporarily unavailable",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "server disconnected",
    "websocket",
    "timed out",
    "timeout",
    "getaddrinfo",
    "name or service not known",
    "temporary failure in name resolution",
    "remote end closed",
    "broken pipe",
    "unexpected eof",
    "could not resolve host",
)


def is_network_error(error: BaseException) -> bool:
    """Recognize transient network/socket/API failures, including wrapped errors."""
    pending = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))

        if isinstance(current, (ConnectionError, TimeoutError, socket.gaierror)):
            return True
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)

        name = type(current).__name__.lower()
        if any(token in name for token in (
            "connection", "timeout", "socket", "websocket", "network",
            "serverdisconnected", "remoteprotocol", "brokenpipe",
        )):
            return True

        response = getattr(current, "response", None)
        status = (
            getattr(current, "status_code", None)
            or getattr(response, "status_code", None)
            or getattr(current, "code", None)
        )
        try:
            if int(status) in _RETRYABLE_STATUS_CODES:
                return True
        except (TypeError, ValueError):
            pass

        message = str(current).lower()
        if any(marker in message for marker in _NETWORK_MARKERS):
            return True
        pending.extend(
            nested for nested in (current.__cause__, current.__context__)
            if nested is not None
        )
    return False
