"""
Optional Firestore bridge for personal_server (Google AI Studio step 3).

Uses only requests + cryptography (already in requirements.txt) via the
Firestore REST API — no firebase-admin install needed. Shares the exact
collection layout with android/.../FirestoreSync.kt:

    users/{FIRESTORE_UID}/messages/{autoId}  { role: "USER"|"JARVIS", text, ts }

Enable by setting both env vars before starting the server:
    GOOGLE_SERVICE_ACCOUNT_JSON=/path/to/service-account.json
    FIRESTORE_UID=<uid from Google Sign-In on the Android app>
Optional:
    FIRESTORE_PROJECT_ID=<defaults to project_id inside the service account>
"""
from __future__ import annotations

import base64
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

_TOKEN_URI = "https://oauth2.googleapis.com/token"
_FIRESTORE = "https://firestore.googleapis.com/v1"
_SCOPE = "https://www.googleapis.com/auth/datastore"
_cache: dict[str, Any] = {"token": "", "exp": 0}

_ROLE_TO_ANDROID = {"user": "USER", "model": "JARVIS"}
_ROLE_FROM_ANDROID = {"USER": "user", "JARVIS": "model", "user": "user", "model": "model"}


def enabled() -> bool:
    return bool(
        os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        and os.environ.get("FIRESTORE_UID", "").strip()
    )


def uid() -> str:
    return os.environ.get("FIRESTORE_UID", "").strip()


def _creds() -> dict:
    path = Path(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Service account JSON not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def access_token() -> str:
    now = time.time()
    if _cache["token"] and _cache["exp"] > now + 60:
        return _cache["token"]
    creds = _creds()
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claim = _b64url(json.dumps({
        "iss": creds["client_email"],
        "scope": _SCOPE,
        "aud": _TOKEN_URI,
        "iat": int(now),
        "exp": int(now + 3600),
    }, separators=(",", ":")).encode())
    signing_input = f"{header}.{claim}".encode()
    key = serialization.load_pem_private_key(creds["private_key"].encode("utf-8"), password=None)
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    assertion = f"{header}.{claim}.{_b64url(sig)}"

    resp = requests.post(
        _TOKEN_URI,
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    _cache["token"] = data["access_token"]
    _cache["exp"] = now + int(data.get("expires_in", 3600))
    return _cache["token"]


def _collection_url() -> str:
    project = os.environ.get("FIRESTORE_PROJECT_ID", "").strip()
    if not project:
        project = str(_creds().get("project_id", "")).strip()
    if not project:
        raise ValueError("FIRESTORE_PROJECT_ID missing and service account has no project_id")
    return f"{_FIRESTORE}/projects/{project}/databases/(default)/documents/users/{uid()}/messages"


def _headers() -> dict:
    return {"Authorization": f"Bearer {access_token()}", "Content-Type": "application/json"}


def _scalar(field: dict) -> str:
    for key in ("stringValue", "timestampValue", "integerValue"):
        if key in field:
            return str(field[key])
    return ""


def pull_messages(limit: int = 50) -> list[dict]:
    """Return the LATEST [{"role": "user"|"model", "content": str}] from Firestore."""
    parent = _collection_url().rsplit("/messages", 1)[0]
    run_query_url = f"{parent}:runQuery"
    query_body = {
        "structuredQuery": {
            "from": [{"collectionId": "messages"}],
            "orderBy": [{"field": {"fieldPath": "ts"}, "direction": "DESCENDING"}],
            "limit": int(limit),
        }
    }
    try:
        resp = requests.post(run_query_url, json=query_body, headers=_headers(), timeout=15)
    except Exception as exc:
        print(f"[Firestore] pull failed: {exc}")
        return []
    if resp.status_code == 404:
        return []
    if not resp.ok:
        print(f"[Firestore] pull HTTP {resp.status_code}: {resp.text[:200]}")
        return []
    out = []
    for row in resp.json():
        doc = row.get("document")
        if not doc:
            continue
        fields = doc.get("fields", {})
        role = _ROLE_FROM_ANDROID.get(_scalar(fields.get("role", {})).upper())
        text = _scalar(fields.get("text", {}))
        if role and text:
            out.append({"role": role, "content": text})
    out.reverse()
    return out


def push_message(role: str, content: str) -> bool:
    """Write one turn to Firestore using the Android-compatible role naming."""
    android_role = _ROLE_TO_ANDROID.get(role, role.upper())
    ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    body = {"fields": {
        "role": {"stringValue": android_role},
        "text": {"stringValue": content},
        "ts": {"timestampValue": ts},
    }}
    try:
        resp = requests.post(_collection_url(), json=body, headers=_headers(), timeout=15)
        if not resp.ok:
            print(f"[Firestore] push HTTP {resp.status_code}: {resp.text[:200]}")
            return False
        return True
    except Exception as exc:
        print(f"[Firestore] push failed: {exc}")
        return False
