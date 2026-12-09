"""Admin → Launch readiness lists exactly which secrets are still missing, accepting either name where two work."""
from httpx import AsyncClient

from app.core.config import get_settings


async def test_readiness_reports_missing_secrets(client: AsyncClient, admin: dict, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", None)
    monkeypatch.setattr(s, "google_client_ids", None)
    monkeypatch.setattr(s, "turnstile_secret_key", "")
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_IDS", raising=False)
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
    r = (await client.get("/api/admin/launch/readiness", headers=admin["headers"])).json()
    assert r["missingPlatformSecrets"]["Sign-in"] == ["GOOGLE_CLIENT_ID or GOOGLE_CLIENT_IDS"]
    assert r["missingPlatformSecrets"]["Security"] == ["TURNSTILE_SECRET_KEY"]
    assert {p["provider"] for p in r["partners"]} >= {"yellowcard", "stitch", "dpo", "paynow", "smile_id", "rain"}

    monkeypatch.setattr(s, "google_client_ids", "web-client.apps.googleusercontent.com")
    monkeypatch.setattr(s, "turnstile_secret_key", "set")
    r = (await client.get("/api/admin/launch/readiness", headers=admin["headers"])).json()
    assert "Sign-in" not in r["missingPlatformSecrets"] and "Security" not in r["missingPlatformSecrets"]
