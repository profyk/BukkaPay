from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from app.api.router import admin_router, api_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, log
from app.core.middleware import register_middleware
from app.core.redis import close_redis, get_redis
from app.db.base import dispose_engine, get_engine

LANDING_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BukkaPay - Smart Mobile Wallet</title>
<style>
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#001A72;
color:#fff;min-height:100vh;display:flex;align-items:center;justify-content:center;margin:0}
.card{text-align:center;padding:40px}
h1{font-size:40px;font-weight:800;margin-bottom:8px}
p{color:rgba(255,255,255,.7)}
.pill{display:inline-flex;align-items:center;gap:8px;background:rgba(16,185,129,.15);color:#34D399;
padding:8px 18px;border-radius:20px;font-size:13px;font-weight:600;margin-top:20px}
</style></head><body>
<div class="card"><h1>BukkaPay</h1><p>API is running (FastAPI).</p>
<div class="pill">&#9679; Online</div></div>
</body></html>"""


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    configure_logging(settings.env)
    get_engine()
    get_redis()
    log.info("startup", env=settings.env, port=settings.port)
    yield
    await dispose_engine()
    await close_redis()
    log.info("shutdown")


class ApiVersionMiddleware:
    """Serve /api/v1/<path> from the /api/<path> routes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            if path == "/api/v1" or path.startswith("/api/v1/"):
                scope = dict(scope)
                scope["path"] = "/api" + path[len("/api/v1"):]
                raw = scope.get("raw_path")
                if raw:
                    scope["raw_path"] = b"/api" + raw[len(b"/api/v1"):]
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="BukkaPay API",
        version="2.0.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    register_middleware(app)
    register_exception_handlers(app)

    # Feature on/off switches (Admin → Features & providers): innermost, so refusals keep CORS headers.
    from app.features.gate import FeatureGateMiddleware

    app.add_middleware(FeatureGateMiddleware)

    # Inside CORS (replays keep CORS headers) and after the /api/v1 rewrite.
    from app.core.idempotency_mw import IdempotencyMiddleware

    app.add_middleware(IdempotencyMiddleware)

    from app.developer.middleware import ApiRequestLogMiddleware

    app.add_middleware(ApiRequestLogMiddleware)

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=settings.trusted_hosts_list if settings.strict else ["*"],
    )

    # Blocked IPs and security events (Admin → Security Centre): inside CORS so a blocked browser still sees why.
    from app.security.middleware import SecurityMiddleware

    app.add_middleware(SecurityMiddleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "x-admin-token", "x-api-key", "Idempotency-Key",
                       "X-Danger-Code", "X-Danger-Reason", "X-Client-Platform", "X-Turnstile-Token"],
        max_age=86400,
    )

    app.include_router(api_router)
    app.include_router(admin_router)
    # Versioned API: /api/v1/... is the canonical path; /api/... remains as an
    # alias of v1 (outermost middleware so CORS/auth see the rewritten path).
    app.add_middleware(ApiVersionMiddleware)

    @app.get("/", response_class=HTMLResponse)
    async def root() -> str:
        return LANDING_HTML

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok", "monorepoDeployCheck": "20260716"})

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        """Load-balancer readiness: 200 only when this copy can reach the database and Redis (2 s each), so Railway
        sends traffic only to healthy replicas. /healthz stays a cheap liveness check. No details leak: just ok/fail."""
        import asyncio

        from sqlalchemy import text

        checks: dict[str, str] = {}

        async def db_ok() -> None:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))

        for name, probe in (("database", db_ok), ("redis", lambda: get_redis().ping())):
            try:
                await asyncio.wait_for(probe(), timeout=2.0)
                checks[name] = "ok"
            except Exception:  # noqa: BLE001 — any failure means "don't route here"
                checks[name] = "fail"
        ok = all(v == "ok" for v in checks.values())
        return JSONResponse({"status": "ok" if ok else "unavailable", **checks}, status_code=200 if ok else 503,
                            headers={"Cache-Control": "no-store"})

    return app
