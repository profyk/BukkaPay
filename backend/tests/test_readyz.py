"""/readyz tells the load balancer whether this API copy can serve (database + Redis reachable)."""
from httpx import AsyncClient


async def test_readyz_reports_dependencies(client: AsyncClient):
    r = await client.get("/readyz")
    assert r.status_code in (200, 503)
    body = r.json()
    assert set(body) == {"status", "database", "redis"} and body["database"] == "ok"
    assert r.headers["cache-control"] == "no-store"
