"""Admin endpoints that once failed in production."""

from httpx import AsyncClient


async def test_ledger_summary_groups_by_account_family(client: AsyncClient, admin: dict):
    """GROUP BY split_part(code, $3, $4) didn't match SELECT split_part(code, $1, $2): 500 on
    Ledger, Treasury and Safeguarding."""
    r = await client.get("/api/admin/ledger/summary", headers=admin["headers"])
    assert r.status_code == 200, r.text
    assert all({"family", "currency", "balance", "accounts"} <= set(x) for x in r.json())


async def test_custodians_list_shape(client: AsyncClient, admin: dict):
    """Safeguarding reads `custodians` from this object (it treated it as a list and crashed)."""
    r = await client.get("/api/admin/network/custodians", headers=admin["headers"])
    assert r.status_code == 200
    assert isinstance(r.json()["custodians"], list)
