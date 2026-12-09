"""Danger code: a second, personal secret every admin must type — with a
written reason — before an action that deletes, blocks, cancels, reverses or
otherwise can't simply be undone.

The admin panel sends both on the retry of a refused request:

    X-Danger-Code:   the admin's own 6–8 digit code (stored only as a hash)
    X-Danger-Reason: why (at least 10 characters), copied into the audit log

A missing code answers 428 with ``code: "danger_code_required"`` so the panel
can ask for it; an admin who never set one gets ``danger_code_setup_required``
in production (outside production the check is skipped until a code is set,
like MFA). Five wrong codes lock that admin's dangerous actions for 15
minutes. The master key is already limited to the owner's recovery invite in
production, so it is never asked.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import unquote

from fastapi import Request

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.redis import get_redis
from app.core.security import hash_secret, verify_secret

if TYPE_CHECKING:
    from app.api.admin.deps import AdminContext

CODE_HEADER = "x-danger-code"
REASON_HEADER = "x-danger-reason"
MIN_REASON = 10
MAX_REASON = 500
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60

# (method, route path relative to /api/admin). Every DELETE is dangerous too.
DANGEROUS: set[tuple[str, str]] = {
    # People and access
    ("PATCH", "/admins/{admin_id}"),
    ("PATCH", "/users/{user_id}/freeze"),
    ("POST", "/users/{user_id}/phone/release"),
    ("PUT", "/sms/settings"),
    ("PATCH", "/feature-flags/{key}"),
    # Marketplace: approving/rejecting/suspending sellers and publishing/suspending products; cancelling a
    # customer's subscription.
    ("POST", "/marketplace/sellers/{merchant_id}/review"),
    ("POST", "/marketplace/products/{product_id}/review"),
    ("POST", "/subscriptions/{sub_id}/cancel"),
    ("POST", "/marketplace/refund-requests/{request_id}/decide"),
    ("POST", "/contributions/{campaign_id}/suspend"),
    # Merchant global payouts: BukkaPay's release/rejection of large payouts, and the review thresholds.
    ("POST", "/global-payouts/{payout_id}/review"),
    # Sponsor-bank rail: a payment file instructs the bank to pay; an imported bank file settles or reverses payouts;
    # the accounts are where money is paid from.
    ("POST", "/bank-rail/files"),
    ("POST", "/bank-rail/imports"),
    ("POST", "/bank-rail/accounts"),
    ("PATCH", "/bank-rail/accounts/{account_id}"),
    # Manual money moves: settling a withdrawal by hand, and failing (refunding) a cross-border transfer — a wrong
    # refund pays the sender twice if the rail did deliver.
    ("POST", "/withdrawal-requests/{withdrawal_id}/confirm"),
    ("POST", "/cross-border-transfers/{reference}/fail"),
    ("PUT", "/global-payouts/thresholds"),
    ("POST", "/kyc/{user_id}/reject"),
    ("POST", "/merchants/{merchant_id}/kyb"),
    ("POST", "/broadcast"),
    # Cards and wallets
    ("POST", "/cards/{card_id}/freeze"),
    ("POST", "/cards/{card_id}/cancel"),
    ("POST", "/cards/disputes/{dispute_id}"),  # deciding a dispute: "won" credits the customer
    ("PATCH", "/wallets/{card_id}/freeze"),
    ("PATCH", "/wallets/{card_id}/block"),
    ("PATCH", "/payment-links/{link_id}/status"),
    # Money movement and money rules
    ("POST", "/settlements/run"),
    ("POST", "/treasury/rebalance"),
    ("POST", "/treasury/rebalance/{log_id}/complete"),
    ("POST", "/settlement-lines/{line_id}/sent"),
    ("POST", "/settlement-lines/{line_id}/cancel"),
    ("POST", "/settlements/{batch_id}/cancel"),
    ("POST", "/withdrawal-requests/{withdrawal_id}/confirm"),
    ("POST", "/cross-border-transfers/{reference}/fail"),
    ("POST", "/trade/escrows/{reference}/resolve"),
    ("POST", "/approvals/{request_id}/decide"),
    ("PATCH", "/adjustments/controls"),
    ("POST", "/network/fees/{fee_id}/retire"),
    ("POST", "/network/limits/{limit_id}/retire"),
    ("POST", "/merchant-plans/{code}/retire"),
    ("POST", "/merchant-plans/{code}/unpublish"),
    # What customers agree to
    ("POST", "/legal/{slug}/publish"),
    ("PUT", "/legal-details"),
    # Board portal
    ("POST", "/board/members/{member_id}/revoke"),
}

_WEAK = {"12345678", "87654321", "01234567", "123456", "654321", "1234567", "7654321", "000000", "0000000"}


# Approval requests whose action is dangerous on its own: asking to open, pause or close a
# country (so opening a country needs the danger code of the admin who asks AND of the one who approves).
DANGEROUS_APPROVAL_ACTIONS = {"country.set_status"}


def is_dangerous(method: str, admin_path: str, body: dict | None = None) -> bool:
    if method == "DELETE" or (method, admin_path) in DANGEROUS:
        return True
    if (method, admin_path) == ("POST", "/approvals") and isinstance(body, dict):
        return body.get("action") in DANGEROUS_APPROVAL_ACTIONS
    return False


def admin_route_path(request: Request) -> str | None:
    route = request.scope.get("route")
    path = getattr(route, "path", None) or getattr(route, "path_format", None)
    if not path:
        return None
    return path.removeprefix("/api/admin")


def validate_new_code(code: str) -> str:
    code = (code or "").strip()
    if not re.fullmatch(r"\d{6,8}", code):
        raise ApiError("Your danger code must be 6 to 8 digits", status_code=422)
    if len(set(code)) == 1 or code in _WEAK or code in "0123456789" or code in "9876543210":
        raise ApiError("Choose a less guessable code: no repeated or sequential digits", status_code=422)
    return code


def hash_code(code: str) -> str:
    return hash_secret(validate_new_code(code))


def _err(message: str, code: str, status: int = 428) -> ApiError:
    e = ApiError(message, status_code=status)
    e.code = code  # type: ignore[attr-defined]
    return e


async def confirm(request: Request, ctx: AdminContext) -> str | None:
    """Raise unless this request carries the admin's danger code and a reason.
    Returns the reason (for the audit log), or None when no check applied."""
    if ctx.is_master_key or ctx.admin is None:
        return None
    admin = ctx.admin
    if not admin.danger_code_hash:
        if get_settings().strict:
            raise _err("Set your danger code (Security → Danger code) before doing this.",
                       "danger_code_setup_required")
        return None

    redis = get_redis()
    lock_key, fail_key = f"danger_lock:{admin.id}", f"danger_fail:{admin.id}"
    ttl = await redis.ttl(lock_key)
    if ttl and ttl > 0:
        raise _err(f"Dangerous actions are locked after too many wrong codes. Try again in {-(-ttl // 60)} "
                   "minute(s).", "danger_code_locked", status=429)

    code = (request.headers.get(CODE_HEADER) or "").strip()
    reason = unquote(request.headers.get(REASON_HEADER) or "").strip()
    if not code or len(reason) < MIN_REASON:
        raise _err("This action needs your danger code and a reason.", "danger_code_required")
    if len(reason) > MAX_REASON:
        raise _err(f"Keep the reason under {MAX_REASON} characters.", "danger_code_required", status=422)

    valid, _ = verify_secret(code, admin.danger_code_hash)
    if not valid:
        failures = await redis.incr(fail_key)
        if failures == 1:
            await redis.expire(fail_key, LOCK_SECONDS)
        if failures >= MAX_FAILURES:
            await redis.set(lock_key, "1", ex=LOCK_SECONDS)
            await redis.delete(fail_key)
            raise _err("Too many wrong danger codes: dangerous actions are locked for 15 minutes.",
                       "danger_code_locked", status=429)
        raise _err(f"Wrong danger code ({MAX_FAILURES - failures} attempt(s) left).", "danger_code_invalid",
                   status=403)
    await redis.delete(fail_key)
    return reason
