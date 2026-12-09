"""Outermost-but-one guard: refuse blocked IPs (except provider webhooks / health checks) and record security events
from responses. Pure ASGI (no response buffering) so streaming and large downloads are untouched."""
from __future__ import annotations

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.client_ip import from_headers
from app.security import service as security


class SecurityMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        peer = (scope.get("client") or (None, None))[0]
        ip = from_headers(headers, peer)
        path = security.normalize(scope.get("path", ""))
        method = scope.get("method", "GET")
        token = security.current_ip.set(ip)
        try:
            if method != "OPTIONS" and not security.EXEMPT.match(path) and await security.is_blocked(ip):
                await security.record("blocked_request", ip=ip, method=method, path=path, status=403,
                                      user_agent=headers.get("user-agent"))
                body = (b'{"error":"Access from your network is temporarily blocked for security. If this is a '
                        b'mistake, contact support@bukkapay.com.","code":"ip_blocked"}')
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]})
                await send({"type": "http.response.body", "body": body})
                return
            status_holder: dict[str, int] = {}

            async def _send(message):
                if message["type"] == "http.response.start":
                    status_holder["status"] = message["status"]
                await send(message)

            await self.app(scope, receive, _send)
            status = status_holder.get("status")
            if status and status >= 400:
                hit = security.classify(method, path, status)
                if hit:
                    kind, severity = hit
                    await security.record(kind, severity=severity, ip=ip, method=method, path=path, status=status,
                                          user_agent=headers.get("user-agent"))
        finally:
            security.current_ip.reset(token)
