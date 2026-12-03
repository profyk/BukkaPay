"""Logs every merchant-API call (app.developer.service.log_request) once the response is known:
method, path, status, duration, key prefix, IP. Never bodies, headers or secrets."""
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


class ApiRequestLogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if "/merchant-api/" not in request.url.path:
            return await call_next(request)
        started = time.perf_counter()
        response = await call_next(request)
        merchant_id = getattr(request.state, "api_merchant_id", None)
        if merchant_id is not None:  # only calls made with a valid key belong to a merchant's log
            from app.developer import service as dev

            await dev.log_request(
                merchant_id=merchant_id, key_id=getattr(request.state, "api_key_id", None),
                prefix=getattr(request.state, "api_key_prefix", None), method=request.method,
                path=request.url.path, status_code=response.status_code,
                duration_ms=int((time.perf_counter() - started) * 1000),
                ip=request.client.host if request.client else None,
                error=None if response.status_code < 400 else f"HTTP {response.status_code}")
        return response
