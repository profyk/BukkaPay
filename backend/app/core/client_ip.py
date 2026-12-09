"""The visitor's IP address, as seen through Railway's edge proxy.

The socket peer (`request.client.host`) is Railway's proxy, so keying rate limits on it would put every visitor in one
bucket. Railway passes the visitor's address in `X-Real-IP`; we fall back to the right-most `X-Forwarded-For` entry
(the one the nearest proxy appended — earlier entries are client-controlled), then the socket. Headers are only
trusted when TRUST_PROXY_HEADERS is on (the default; turn it off when the API is reached directly).
"""
from __future__ import annotations

import ipaddress

from starlette.requests import HTTPConnection

from app.core.config import get_settings


def _valid(v: str | None) -> str | None:
    if not v:
        return None
    v = v.strip()
    try:
        return str(ipaddress.ip_address(v))
    except ValueError:
        return None


def from_headers(headers, peer: str | None) -> str:
    if get_settings().trust_proxy_headers:
        real = _valid(headers.get("x-real-ip"))
        if real:
            return real
        fwd = [p for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]
        if fwd and (last := _valid(fwd[-1])):
            return last
    return _valid(peer) or "unknown"


def client_ip(request: HTTPConnection) -> str:
    return from_headers(request.headers, request.client.host if request.client else None)
