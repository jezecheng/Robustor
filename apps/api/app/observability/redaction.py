"""Bounded, secret-free snapshots. Image Base64 never enters the audit database."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "[REDACTED]"
_SECRET_KEYS = frozenset({"authorization", "proxyauthorization", "apikey", "xapikey",
                          "password", "passwd", "secret", "clientsecret", "accesstoken",
                          "refreshtoken", "token", "cookie", "setcookie", "signature", "sig"})
_BEARER = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=:-]+", re.IGNORECASE)
_KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_DATA_IMAGE = re.compile(r"data:([\w.+/-]+);base64,([A-Za-z0-9+/=\r\n]+)", re.IGNORECASE)
_KEY_VALUE = re.compile(
    r"((?:api[_-]?key|authorization|access[_-]?token|password|secret)\s*[\"']?\s*[:=]\s*[\"']?)"
    r"([^\s\"',;&}]+)", re.IGNORECASE,
)


def _key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def image_descriptor(mime: str, encoded: str) -> str:
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    return f"[IMAGE mime={mime} encoded_bytes={len(encoded)} sha256={digest}]"


def redact_text(value: str | None, *, secrets: tuple[str, ...] = (), limit: int = 16000) -> str:
    text = str(value or "")
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    text = _BEARER.sub(lambda match: f"{match.group(1)} {REDACTED}", text)
    text = _KEY.sub(REDACTED, text)
    text = _KEY_VALUE.sub(lambda match: match.group(1) + REDACTED, text)
    text = _DATA_IMAGE.sub(lambda match: image_descriptor(match.group(1), match.group(2)), text)
    return text if len(text) <= limit else text[:limit] + "…[TRUNCATED]"


def redact_url(value: str, *, secrets: tuple[str, ...] = ()) -> str:
    if value.lower().startswith("data:"):
        return redact_text(value, secrets=secrets)
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        if parts.port:
            host += f":{parts.port}"
        query = [(k, REDACTED if _key(k) in _SECRET_KEYS else redact_text(v, secrets=secrets))
                 for k, v in parse_qsl(parts.query, keep_blank_values=True)]
        return redact_text(urlunsplit((parts.scheme, host, parts.path, urlencode(query), "")), secrets=secrets)
    except ValueError:
        return "[INVALID URL]"


def redact(value: Any, *, secrets: tuple[str, ...] = (), depth: int = 0, text_limit: int = 16000) -> Any:
    if depth > 16:
        return "[MAX DEPTH]"
    if isinstance(value, Mapping):
        result = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 500:
                result["_truncated"] = True
                break
            name = str(key)
            if _key(name) in _SECRET_KEYS:
                result[name] = REDACTED
            elif _key(name) in ("url", "baseurl", "endpoint") and isinstance(item, str):
                result[name] = redact_url(item, secrets=secrets)
            else:
                result[name] = redact(item, secrets=secrets, depth=depth + 1, text_limit=text_limit)
        return result
    if isinstance(value, (list, tuple)):
        result = [redact(item, secrets=secrets, depth=depth + 1, text_limit=text_limit) for item in value[:500]]
        if len(value) > 500:
            result.append("[TRUNCATED]")
        return result
    if isinstance(value, str):
        return redact_text(value, secrets=secrets, limit=text_limit)
    if isinstance(value, bytes):
        return {"bytes": len(value), "sha256": hashlib.sha256(value).hexdigest()}
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return redact_text(str(value), secrets=secrets)


def header_secrets(headers: Mapping[str, str] | None) -> tuple[str, ...]:
    result: list[str] = []
    for key, value in (headers or {}).items():
        if _key(key) in _SECRET_KEYS:
            result.append(value)
            if value.lower().startswith(("bearer ", "basic ")):
                result.append(value.split(" ", 1)[1])
    return tuple(result)
