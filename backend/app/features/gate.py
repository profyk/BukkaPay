"""Server-side on/off switch for every BukkaPay feature (Admin → Features & providers).

A request that *starts something* (POST / PUT / PATCH / DELETE) on a path a feature gates (catalogue `gates`) is
refused with 503 `feature_unavailable` while that feature isn't live: coming soon, paused for maintenance, or switched
off. Reading (GET) keeps working, so customers still see their history. Admin routes, provider webhooks and anything
not in a feature's gates are never touched, so money already in motion always completes.

Flag statuses are cached for a few seconds per process (`invalidate()` clears it at once in the process that changed
it); fine-grained eligibility (KYC level, country, platform…) stays in the routes that call features.require.
"""
from __future__ import annotations

import re
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.features.catalogue import SEED

TTL_SECONDS = 10.0
WRITE = {"POST", "PUT", "PATCH", "DELETE"}
GATES: list[tuple[re.Pattern, str]] = [(re.compile(rx), f["key"]) for f in SEED for rx in f.get("gates", [])]
TITLES = {f["key"]: f["title"] for f in SEED}
_cache: dict = {"at": 0.0, "flags": {}}


def invalidate() -> None:
    _cache["at"] = 0.0


def feature_for(path: str) -> str | None:
    p = re.sub(r"^/api/v1(/|$)", r"/api\1", path)
    if not p.startswith("/api/") or p.startswith(("/api/admin", "/api/webhooks", "/api/board")):
        return None
    return next((key for rx, key in GATES if rx.search(p)), None)


async def _flags() -> dict[str, tuple[str, str | None]]:
    if time.monotonic() - _cache["at"] < TTL_SECONDS:
        return _cache["flags"]
    from sqlalchemy import select

    from app.db.base import get_session_factory
    from app.models.features import FeatureFlag

    async with get_session_factory()() as db:
        rows = (await db.execute(select(FeatureFlag.key, FeatureFlag.status, FeatureFlag.message))).all()
    _cache["flags"] = {k: (s, m) for k, s, m in rows}
    _cache["at"] = time.monotonic()
    return _cache["flags"]


def message(key: str, status: str, custom: str | None) -> str:
    if custom:
        return custom
    title = TITLES.get(key, "This feature")
    return {"maintenance": f"{title} is paused for maintenance. Please try again a little later.",
            "coming_soon": f"{title} is coming soon.",
            "disabled": f"{title} isn't available right now."}.get(status, f"{title} isn't available right now.")


class FeatureGateMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method in WRITE:
            key = feature_for(request.url.path)
            if key is not None:
                status, custom = (await _flags()).get(key, ("live", None))  # not seeded yet → not blocked
                if status != "live":
                    return JSONResponse(status_code=503, content={
                        "error": message(key, status, custom), "code": "feature_unavailable", "feature": key,
                        "status": status})
        return await call_next(request)
