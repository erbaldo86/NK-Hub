#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Fail-closed loopback URL parser and builder for Language Server anti-SSRF protection.
"""Parser fail-closed per URL loopback Language Server (anti-SSRF e anti-userinfo)."""

from __future__ import annotations

from typing import Tuple
from urllib.parse import urlsplit

_ALLOWED_LOOPBACK_HOSTS = frozenset(("127.0.0.1", "localhost", "::1"))


def parse_loopback_ls_url(raw: str) -> Tuple[str, str, int]:
    """Valida strict che raw punti solo a http(s) loopback (127.0.0.1, localhost, [::1]) con porta
    valida.
    """
    txt = str(raw or "").strip()
    if not txt or "\x00" in txt or any(ch.isspace() for ch in txt) or "@" in txt:
        raise ValueError("Invalid loopback LS address")
    cand = txt if "://" in txt else f"http://{txt}"
    parts = urlsplit(cand)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported LS scheme: {scheme!r}")
    if parts.username is not None or parts.password is not None:
        raise ValueError("Userinfo is forbidden in LS URL")
    if parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ValueError("Path, query and fragment are forbidden in LS URL")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("Invalid port in LS URL") from exc
    if port is None or port < 1 or port > 65535:
        raise ValueError(f"Missing or out-of-range port in LS URL: {port!r}")
    host = (parts.hostname or "").strip().lower()
    if host not in _ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Non-loopback LS host rejected: {host!r}")
    host_fmt = "[::1]" if host == "::1" else host
    return scheme, host_fmt, int(port)


def build_loopback_ls_base_url(raw: str) -> str:
    """Restituisce l'URL base canonico http(s)://host:port verificato loopback."""
    scheme, host_fmt, port = parse_loopback_ls_url(raw)
    return f"{scheme}://{host_fmt}:{port}"


__all__ = [
    "build_loopback_ls_base_url",
    "parse_loopback_ls_url",
]
