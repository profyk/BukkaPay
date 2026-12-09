"""Security Centre: watch what happens, keep attackers out, never get in the way of money.

    events      every failed sign-in / OTP / reset / admin or boardroom login, wrong PIN, rate-limit hit, blocked visit
                and rejected provider webhook is a security_events row (with the visitor's real IP)
    auto-block  SECURITY_AUTOBLOCK_FAILURES (default 25) failures of sign-in kinds from one IP in 15 minutes → that IP
                is blocked for 1 hour; blocked again within 24 h → 24 hours
    manual      the Security team blocks an address or a network (CIDR) for a while or until lifted
    never       provider webhooks and health checks are never blocked (payments keep settling), and blocking only
                refuses requests — it never changes money
"""
from __future__ import annotations

import contextvars
import ipaddress
import re
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.logging import log

current_ip: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_ip", default=None)

# Never IP-blocked: provider callbacks and health checks.
EXEMPT = re.compile(r"^(/healthz|/readyz|/webhooks/|/api/webhooks/|/api/card-issuer/|/api/bank-partner/|/api/stitch/"
                    r"|/api/public/kyc/smile/)")

# (path regex, statuses, kind, severity) — failures that count towards automatic blocking.
SIGN_IN_FAILURES: list[tuple[re.Pattern, set[int], str, str]] = [
    (re.compile(r"^/api/auth/login$"), {400, 401, 403}, "login_failed", "low"),
    (re.compile(r"^/api/auth/(otp/verify|email/verify|phone/verify|reset-password)$"), {400, 401}, "code_failed", "low"),
    (re.compile(r"^/api/auth/contact-change/[^/]+/complete$"), {400, 401}, "code_failed", "low"),
    (re.compile(r"^/api/webauthn/authenticate/verify$"), {400, 401}, "biometric_failed", "low"),
    (re.compile(r"^/api/admin/(auth/login|setup|auth/mfa/confirm)$"), {400, 401, 403}, "admin_login_failed", "high"),
    (re.compile(r"^/api/admin/auth/danger-code$"), {400, 401, 403}, "danger_code_failed", "high"),
    (re.compile(r"^/api/board/auth/(login|verify|owner|accept)"), {400, 401, 403}, "board_login_failed", "high"),
]
COUNTED = {"login_failed", "code_failed", "biometric_failed", "admin_login_failed", "danger_code_failed",
           "board_login_failed", "pin_failed"}
WINDOW = 15 * 60
BLOCK_FIRST = timedelta(hours=1)
BLOCK_REPEAT = timedelta(hours=24)
_manual: dict = {"at": 0.0, "nets": []}


def normalize(path: str) -> str:
    return re.sub(r"^/api/v1(/|$)", r"/api\1", path)


def classify(method: str, path: str, status: int) -> tuple[str, str] | None:
    p = normalize(path)
    if method != "POST" and status != 429:
        return None
    for rx, statuses, kind, severity in SIGN_IN_FAILURES:
        if status in statuses and rx.search(p):
            return kind, severity
    if status == 429:
        return "rate_limited", "low"
    if EXEMPT.match(p) and status in (401, 403):
        return "webhook_rejected", "medium"  # a forged or mis-signed provider callback
    return None


def parse_net(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    try:
        return ipaddress.ip_network(value.strip(), strict=False)
    except ValueError:
        from app.core.errors import ApiError

        raise ApiError("Enter an IP address (1.2.3.4) or a network (1.2.3.0/24)") from None


def _redis():
    from app.core.redis import get_redis

    return get_redis()


async def _manual_nets() -> list:
    if time.monotonic() - _manual["at"] < 30:
        return _manual["nets"]
    from app.db.base import get_session_factory
    from app.models.security import IpBlock

    now = datetime.now(UTC)
    async with get_session_factory()() as db:
        rows = (await db.execute(select(IpBlock.cidr).where(
            IpBlock.lifted_at.is_(None), (IpBlock.expires_at.is_(None)) | (IpBlock.expires_at > now)))).scalars().all()
    nets = []
    for c in rows:
        try:
            nets.append(ipaddress.ip_network(c, strict=False))
        except ValueError:
            continue
    _manual.update(at=time.monotonic(), nets=nets)
    return nets


def invalidate() -> None:
    _manual["at"] = 0.0


async def is_blocked(ip: str) -> bool:
    if not ip or ip == "unknown":
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    try:
        if await _redis().exists(f"sec:block:{ip}"):
            return True
    except Exception:  # noqa: BLE001 — Redis down: fall back to the database list only
        pass
    return any(addr in net for net in await _manual_nets())


async def record(kind: str, *, severity: str = "low", ip: str | None = None, user_id=None, method: str | None = None,
                 path: str | None = None, status: int | None = None, user_agent: str | None = None,
                 detail: dict | None = None) -> None:
    """Write the event in its own transaction (never fails the request), then count it towards auto-blocking."""
    from app.db.base import get_session_factory
    from app.models.security import SecurityEvent

    ip = ip or current_ip.get()
    if not await _should_log(kind, ip):
        if kind in COUNTED and ip and ip != "unknown":
            await _count_failure(ip)  # still counts towards blocking
        return
    try:
        async with get_session_factory()() as db:
            db.add(SecurityEvent(kind=kind, severity=severity, ip=ip, user_id=user_id, method=method,
                                 path=(path or "")[:300] or None, status=status,
                                 user_agent=(user_agent or "")[:300] or None, detail=detail or {}))
            await db.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("security_event_not_saved", kind=kind, error=str(e)[:200])
    if kind in COUNTED and ip and ip != "unknown":
        await _count_failure(ip)


async def _should_log(kind: str, ip: str | None) -> bool:
    """An attack mustn't flood the database: blocked visits and rate-limit hits are logged once a minute per IP,
    failures at most 50 rows per IP per 15 minutes (the counters still see every one)."""
    if not ip:
        return True
    try:
        r = _redis()
        if kind in ("blocked_request", "rate_limited"):
            return bool(await r.set(f"sec:log:{kind}:{ip}", "1", nx=True, ex=60))
        key = f"sec:log:n:{ip}"
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, WINDOW)
        return n <= 50
    except Exception:  # noqa: BLE001
        return True


async def _count_failure(ip: str) -> None:
    try:
        r = _redis()
        key = f"sec:fail:{ip}"
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, WINDOW)
        if n >= get_settings().security_autoblock_failures and not await r.exists(f"sec:block:{ip}"):
            await auto_block(ip, failures=int(n))
    except Exception as e:  # noqa: BLE001
        log.warning("security_count_failed", error=str(e)[:200])


async def auto_block(ip: str, *, failures: int) -> None:
    from app.db.base import get_session_factory
    from app.models.security import IpBlock

    now = datetime.now(UTC)
    async with get_session_factory()() as db:
        recent = (await db.execute(select(func.count()).select_from(IpBlock).where(
            IpBlock.cidr == f"{ip}/{32 if ':' not in ip else 128}", IpBlock.source == "auto",
            IpBlock.created_at >= now - timedelta(hours=24)))).scalar_one()
        length = BLOCK_REPEAT if recent else BLOCK_FIRST
        db.add(IpBlock(cidr=f"{ip}/{32 if ':' not in ip else 128}", source="auto", expires_at=now + length,
                       reason=f"{failures} failed sign-in / PIN / code attempts in 15 minutes", created_by="system"))
        await db.commit()
    await _redis().set(f"sec:block:{ip}", "1", ex=int(length.total_seconds()))
    await record("ip_auto_blocked", severity="high", ip=ip, detail={"failures": failures,
                                                                      "hours": length.total_seconds() / 3600})
    log.warning("ip_auto_blocked", ip=ip, failures=failures)


async def lift(db, block, *, by: str) -> None:
    block.lifted_at, block.lifted_by = datetime.now(UTC), by
    net = ipaddress.ip_network(block.cidr, strict=False)
    if net.num_addresses == 1:
        try:
            await _redis().delete(f"sec:block:{net.network_address}", f"sec:fail:{net.network_address}")
        except Exception:  # noqa: BLE001
            pass
    invalidate()


async def summary(db, hours: int = 24) -> dict:
    from app.models.security import IpBlock, SecurityEvent

    since = datetime.now(UTC) - timedelta(hours=hours)
    by_kind = dict((await db.execute(select(SecurityEvent.kind, func.count()).where(SecurityEvent.created_at >= since)
                                     .group_by(SecurityEvent.kind))).all())
    top = [{"ip": ip, "events": n, "failures": f} for ip, n, f in (await db.execute(
        select(SecurityEvent.ip, func.count(), func.count().filter(SecurityEvent.kind.in_(COUNTED)))
        .where(SecurityEvent.created_at >= since, SecurityEvent.ip.is_not(None))
        .group_by(SecurityEvent.ip).order_by(func.count().desc()).limit(15))).all()]
    hourly = [{"hour": h.isoformat(), "events": n, "high": hi} for h, n, hi in (await db.execute(
        select(func.date_trunc("hour", SecurityEvent.created_at).label("h"), func.count(),
               func.count().filter(SecurityEvent.severity == "high"))
        .where(SecurityEvent.created_at >= since).group_by("h").order_by("h"))).all()]
    now = datetime.now(UTC)
    active = (await db.execute(select(func.count()).select_from(IpBlock).where(
        IpBlock.lifted_at.is_(None), (IpBlock.expires_at.is_(None)) | (IpBlock.expires_at > now)))).scalar_one()
    high = (await db.execute(select(func.count()).select_from(SecurityEvent).where(
        SecurityEvent.created_at >= since, SecurityEvent.severity == "high"))).scalar_one()
    return {"hours": hours, "byKind": by_kind, "topIps": top, "hourly": hourly, "activeBlocks": active, "high": high,
            "autoBlockAfter": get_settings().security_autoblock_failures}
