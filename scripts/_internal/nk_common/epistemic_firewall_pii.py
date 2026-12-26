# [ROLE]: Deterministic PII, secret, DSN, and live endpoint redaction helpers (pure stdlib).
"""Oscuramento deterministico PII, secret, DSN ed endpoint live per Epistemic Firewall."""

from __future__ import annotations

import re
import urllib.parse
from typing import Callable, Optional, Tuple

_PEM_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?"
    r"(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|(?=\n\n)|\Z)"
)
_DSN_PASS_RE = re.compile(
    r"\b(?:postgres(?:ql)?|mysql|mongodb|redis|amqp|smtp)s?(?:\+[a-z0-9_]+)?://[^:\s\"'`<>]*:(?!\[REDACTED_SECRET\])[^\s@\"'`<>]+@[^\s\"'`<>]+",
    re.IGNORECASE,
)
_HTTP_CRED_RE = re.compile(
    r"\bhttps?://[^:\s\"'`<>/?#]+:(?!\[REDACTED_SECRET\])[^\s@\"'`<>/?#]+@[^\s\"'`<>]+",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(
    r"\bBearer\s+(?!\[REDACTED_SECRET\])[A-Za-z0-9._~+/-]{10,}=*", re.IGNORECASE
)
_SECRET_PREFIX_RE = re.compile(
    r"\b(?:sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|xox[baprs]-[0-9A-Za-z-]{10,}|AKIA[0-9A-Z]{16})\b"
)
_KV_SECRET_RE = re.compile(
    r'(?i)(["\']?\b(?:api_key|apikey|oauth_token|access_token|refresh_token|client_secret|smtp_pass(?:word)?|db_pass(?:word)?|'
    r'secret_key|password|passwd|db_pwd|user_pwd|smtp_pwd|jwt_secret|private_key|auth_token|signing_key|webhook_secret)\b["\']?\s*)([:=])(\s*)(["\']?)'
    r"(?!\[REDACTED_SECRET\]|<[^>]+>|YOUR_[A-Z_]+|\$\{?[A-Z0-9_]+\}?|None\b|null\b|true\b|false\b|str\b|Optional\b|"
    r'os\.environ\b|(?:os\.)?getenv\(|request\.|self\.|settings\.|config\.|Field\(|env\.)([^\s"\',;}\])]{6,})(["\']?)'
)
_EMAIL_RE = re.compile(
    r"\b(?!git@[A-Za-z0-9.-]+:)([A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|localhost))\b(?!:[A-Za-z0-9_./~-])"
)
_PHONE_CTX_RE = re.compile(
    r"((?:tel:|whatsapp:|wa\.me/|\b(?:tel|telefono|phone|cell|cellulare|mobile|whatsapp|wa)(?:\s*[:=]\s*|\s+)))(\+?\d[\d\s().-]{6,18}\d)",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SAFE_DOMAINS = (
    "localhost",
    "example.com",
    "example.org",
    "example.net",
    "test.local",
    "invalid",
    "json-schema.org",
    "w3.org",
    "www.w3.org",
)
_DSN_ANY_RE = re.compile(
    r"\b(?:postgres(?:ql)?|mysql|mongodb|redis|amqp|smtp)s?(?:\+[a-z0-9_]+)?://([^\s\"'`<>/?#]+)",
    re.IGNORECASE,
)
_HTTP_URL_RE = re.compile(r"\bhttps?://([^/\s\"'`<>?#]+)([^\s\"'`<>]*)", re.IGNORECASE)
_LIVE_URL_HINT_RE = re.compile(
    r"(?:/api/|/v\d+/|/webhook|/oauth|/token|/graphql|hooks\.slack\.com|discord\.com/api/webhooks|^(?:api|webhook|prod|live|smtp|mail)\.|[?&](?:key|token|api_key)=|\b\d{1,3}(?:\.\d{1,3}){3}\b)",
    re.IGNORECASE,
)


class _CountedReplacer:
    """Callback stateful pure-stdlib per conteggiare sostituzioni regex senza nested def."""

    def __init__(self, transform: Callable[[re.Match[str]], Optional[str]]) -> None:
        self._transform = transform
        self.count = 0

    def __call__(self, match: re.Match[str]) -> str:
        replacement = self._transform(match)
        if replacement is None:
            return match.group(0)
        self.count += 1
        return replacement


def _is_safe_host(host: str) -> bool:
    if not host or "\\" in host:
        return False
    try:
        parsed_host = urllib.parse.urlsplit(f"//{host}").hostname
    except ValueError:
        return False
    if not parsed_host:
        return False
    clean_host = parsed_host.rstrip(".").lower()
    if clean_host in ("127.0.0.1", "0.0.0.0", "::1"):
        return True
    return any(
        clean_host == d or clean_host.endswith("." + d) for d in _SAFE_DOMAINS
    ) or clean_host.endswith((".example", ".test", ".invalid"))


def _is_secret_like_val(val: str) -> bool:
    return (
        any(c.isdigit() for c in val)
        or "_" in val
        or any(not c.isalnum() for c in val)
        or (any(c.islower() for c in val) and any(c.isupper() for c in val[1:]))
    )


def _transform_kv_secret(m: re.Match[str]) -> Optional[str]:
    prefix, sep, space, quote, val, end_q = (
        m.group(1),
        m.group(2),
        m.group(3),
        m.group(4),
        m.group(5),
        m.group(6),
    )
    if sep == ":" and not (bool(quote and end_q == quote) or _is_secret_like_val(val)):
        return None
    return f"{prefix}{sep}{space}{quote}[REDACTED_SECRET]{end_q}"


def _transform_email(m: re.Match[str]) -> Optional[str]:
    return None if _is_safe_host(m.group(2)) else "[REDACTED_EMAIL]"


def _transform_phone(m: re.Match[str]) -> Optional[str]:
    raw_num = m.group(2).strip()
    if _ISO_DATE_RE.fullmatch(raw_num) or not (7 <= sum(ch.isdigit() for ch in raw_num) <= 15):
        return None
    return f"{m.group(1)}[REDACTED_PHONE]"


def _redact_static_secret_patterns(out: str) -> Tuple[str, int]:
    total = 0
    if "PRIVATE KEY" in out:
        out, n = _PEM_KEY_RE.subn("[REDACTED_SECRET]", out)
        total += n
    if "://" in out:
        out, n_dsn = _DSN_PASS_RE.subn("[REDACTED_SECRET]", out)
        out, n_http = _HTTP_CRED_RE.subn("[REDACTED_SECRET]", out)
        total += n_dsn + n_http
    if "bearer" in out.lower():
        out, n = _BEARER_RE.subn("[REDACTED_SECRET]", out)
        total += n
    out, n = _SECRET_PREFIX_RE.subn("[REDACTED_SECRET]", out)
    return out, total + n


def redact_pii_deterministic(text: str) -> Tuple[str, int]:
    """Oscura deterministicamente DSN, secret, credenziali HTTP, email reali e telefoni."""
    if not text:
        return "", 0
    out, total = _redact_static_secret_patterns(text)
    kv_sub = _CountedReplacer(_transform_kv_secret)
    out = _KV_SECRET_RE.sub(kv_sub, out)
    total += kv_sub.count
    if "@" in out:
        email_sub = _CountedReplacer(_transform_email)
        out = _EMAIL_RE.sub(email_sub, out)
        total += email_sub.count
    phone_sub = _CountedReplacer(_transform_phone)
    return _PHONE_CTX_RE.sub(phone_sub, out), total + phone_sub.count


def _is_unsafe_dsn_auth(auth: str) -> bool:
    if "\\" in auth:
        return True
    if "@" in auth:
        userinfo, _, hostpart = auth.partition("@")
        if "@" in hostpart or any(ch in userinfo for ch in ("/", "\\", ".")):
            return True
    return not _is_safe_host(auth)


def _has_unsafe_dsn(clean: str) -> bool:
    return any(_is_unsafe_dsn_auth(m_dsn.group(1)) for m_dsn in _DSN_ANY_RE.finditer(clean))


def _has_unsafe_http_url(clean: str, strict_registered: bool) -> bool:
    for m_url in _HTTP_URL_RE.finditer(clean):
        host, path = m_url.group(1), m_url.group(2)
        if "@" in host:
            return True
        if not _is_safe_host(host) and (strict_registered or _LIVE_URL_HINT_RE.search(host + path)):
            return True
    return False


def _has_unguarded_live_endpoint(clean: str, strict_registered: bool) -> bool:
    if "://" not in clean:
        return False
    if _HTTP_CRED_RE.search(clean) or _has_unsafe_dsn(clean):
        return True
    return _has_unsafe_http_url(clean, strict_registered)


__all__ = [
    "_BEARER_RE",
    "_CountedReplacer",
    "_DSN_ANY_RE",
    "_DSN_PASS_RE",
    "_EMAIL_RE",
    "_HTTP_CRED_RE",
    "_HTTP_URL_RE",
    "_ISO_DATE_RE",
    "_KV_SECRET_RE",
    "_LIVE_URL_HINT_RE",
    "_PEM_KEY_RE",
    "_PHONE_CTX_RE",
    "_SAFE_DOMAINS",
    "_SECRET_PREFIX_RE",
    "_has_unguarded_live_endpoint",
    "_has_unsafe_dsn",
    "_has_unsafe_http_url",
    "_is_safe_host",
    "_is_secret_like_val",
    "_is_unsafe_dsn_auth",
    "_redact_static_secret_patterns",
    "_transform_email",
    "_transform_kv_secret",
    "_transform_phone",
    "redact_pii_deterministic",
]
