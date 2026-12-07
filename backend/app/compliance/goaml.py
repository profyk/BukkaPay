"""goAML XML for the FIC (South Africa): one file per CTR, STR or SAR from an aml_alerts record, for the compliance
officer to upload on the FIC's goAML portal (Reports → XML upload).

Structure: the goAML standard reporting schema — <report> with the reporting-entity header, reporting person,
location, reason and action, then <transaction> elements (CTR / STR) or an <activity> (SAR: no completed
transaction), then <report_indicators>. Element order follows the schema's sequences.

What makes a file valid is the FIC's own XSD and lookups, which the FIC gives registered reporters (goAML portal;
FIC compliance contact centre 012 641 6000). They are configured once in Admin → Compliance → goAML settings:
  * the XSD: every file is validated against it before it can be marked ready;
  * the reporting entity id (org id), branch, reporting person and address;
  * the FIC code lists this generator uses (transaction modes, funds types, identification types, account
    type, gender, address/phone types) and the indicator codes officers can pick.
Nothing is guessed: a missing setting or particular is reported as an error with what to fill in.

Rules from FIC Guidance Note 4B / 5C applied here:
  * "Reason" and "Action" are always required (the FIC rejects reports without them).
  * a mandatory particular that isn't held is reported as "not obtained" (GN 4B §94), never left blank;
  * a person is never on both the "from" and "to" side of a transaction (GN 4B §87): money is shown moving
    between the customer and their BukkaPay wallet account;
  * CTR: each cash transaction in excess of R49 999.99, the cash portion only (GN 5C).
"""
from __future__ import annotations

import hashlib
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.alerts import is_ctr_amount
from app.core.errors import ApiError
from app.models.regulatory import AmlAlert, GoamlSettings

NOT_OBTAINED = "not obtained"

DEFAULTS: dict = {
    "rentity_id": "", "rentity_branch": "", "submission_code": "E", "currency_code_local": "ZAR",
    "institution_name": "BukkaPay", "institution_code": "", "branch": "",
    "reporting_person": {"title": "", "first_name": "", "last_name": "", "email": "", "occupation": "",
                         "phone_country_prefix": "27", "phone_number": ""},
    "location": {"address": "", "city": "", "zip": "", "country_code": "ZA"},
    "codes": {
        # FIC lookup values (goAML portal → lookups). Left empty until the compliance officer fills them in.
        "transmode": {"cash_in": "", "cash_out": "", "payout": "", "journal": ""},
        "funds": {"cash": "", "electronic": ""},
        "id_type": {"national_id": "", "passport": "", "driver_license": ""},
        "account_type": {"wallet": ""},
        "gender": {"M": "", "F": ""},
        "address_type": {"residential": "", "business": ""},
        "phone_contact_type": "", "phone_comm_type": "",
    },
    "indicators": [],  # [{"code": "...", "label": "..."}] from the FIC's indicator list
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(base.get(k), dict) and isinstance(v, dict) else v
    return out


async def settings(db: AsyncSession) -> tuple[dict, GoamlSettings | None]:
    row = await db.get(GoamlSettings, "default")
    return _merge(DEFAULTS, row.values if row else {}), row


async def save_settings(db: AsyncSession, *, values: dict | None, xsd: str | None, xsd_name: str | None,
                        by: str) -> dict:
    row = await db.get(GoamlSettings, "default")
    if row is None:
        row = GoamlSettings(key="default", values={})
        db.add(row)
    if values is not None:
        row.values = _merge(DEFAULTS, values)
    if xsd is not None:
        if xsd.strip():
            _schema(xsd)  # refuse a file that isn't a usable XSD
            row.xsd, row.xsd_name = xsd, (xsd_name or "goAML.xsd")[:200]
        else:
            row.xsd, row.xsd_name = None, None
    row.updated_by, row.updated_at = by[:80], datetime.now(UTC)
    await db.flush()
    return {"values": row.values, "xsdName": row.xsd_name, "updatedAt": row.updated_at.isoformat()}


def _schema(xsd: str):
    import xmlschema

    try:
        return xmlschema.XMLSchema(xsd)
    except Exception as e:  # noqa: BLE001 - any parse failure means an unusable schema
        raise ApiError(f"That isn't a valid XSD file: {str(e)[:200]}") from e


# ─── building ──────────────────────────────────────────────────────────────


@dataclass
class Build:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _sub(parent: ET.Element, tag: str, value=None) -> ET.Element:
    el = ET.SubElement(parent, tag)
    if value is not None:
        el.text = str(value)
    return el


def _dt(v: datetime | str | None) -> str | None:
    if v is None:
        return None
    d = datetime.fromisoformat(v) if isinstance(v, str) else v
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def _money(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _code(cfg: dict, b: Build, path: tuple[str, ...], what: str) -> str:
    v = cfg["codes"]
    for p in path:
        v = v.get(p, "") if isinstance(v, dict) else ""
    if not v:
        b.errors.append(f"Set the FIC code for {what} (goAML settings → codes → {'.'.join(path)})")
        return NOT_OBTAINED
    return str(v)


def _sa_id_facts(number: str | None) -> tuple[date | None, str | None]:
    """Date of birth and gender from a South African ID number (YYMMDD SSSS C A Z)."""
    n = "".join(ch for ch in (number or "") if ch.isdigit())
    if len(n) != 13:
        return None, None
    yy, mm, dd = int(n[:2]), int(n[2:4]), int(n[4:6])
    century = 1900 if yy > date.today().year % 100 else 2000
    try:
        born = date(century + yy, mm, dd)
    except ValueError:
        return None, None
    return born, ("F" if int(n[6:10]) < 5000 else "M")


def _names(full: str | None) -> tuple[str, str]:
    parts = (full or "").split()
    if len(parts) >= 2:
        return " ".join(parts[:-1]), parts[-1]
    return (parts[0] if parts else NOT_OBTAINED), NOT_OBTAINED


async def _person(db: AsyncSession, parent: ET.Element, tag: str, user, cfg: dict, b: Build) -> None:
    from app.kyc import records

    sub = await records.latest(db, user.id) if user is not None else None
    number = (records.document_number(sub) if sub else None) or (user.kyc_document_number if user else None)
    doc_type = (sub.document_type if sub else None) or (str(user.kyc_document_type) if user and user.kyc_document_type
                                                        else None)
    p = _sub(parent, tag)
    born, gender = _sa_id_facts(number) if doc_type == "national_id" else (None, None)
    if gender:
        _sub(p, "gender", _code(cfg, b, ("gender", gender), f"gender {gender}"))
    first, last = _names((sub.full_name if sub else None) or (user.kyc_full_name if user else None)
                         or (user.name if user else None))
    _sub(p, "first_name", first)
    _sub(p, "last_name", last)
    if born:
        _sub(p, "birthdate", f"{born.isoformat()}T00:00:00")
    if doc_type == "passport" and number:
        _sub(p, "passport_number", number)
        _sub(p, "passport_country", (sub.country if sub else None) or user.residence_country or NOT_OBTAINED)
    elif number:
        _sub(p, "id_number", number)
    else:
        b.warnings.append("The customer has no verified ID number on record: reported as \"not obtained\"")
        _sub(p, "id_number", NOT_OBTAINED)
    if user is not None and user.residence_country:
        _sub(p, "residence", user.residence_country)
    if user is not None and user.phone:
        phones = _sub(p, "phones")
        ph = _sub(phones, "phone")
        _sub(ph, "tph_contact_type", _code(cfg, b, ("phone_contact_type",), "phone contact type"))
        _sub(ph, "tph_communication_type", _code(cfg, b, ("phone_comm_type",), "phone communication type"))
        digits = "".join(ch for ch in user.phone if ch.isdigit())
        _sub(ph, "tph_country_prefix", digits[:2] if user.phone.startswith("+") else "27")
        _sub(ph, "tph_number", digits[2:] if user.phone.startswith("+") else digits)
    if user is not None and user.email and not user.email.endswith("@bukkapay.internal"):
        _sub(p, "email", user.email)
    _sub(p, "occupation", NOT_OBTAINED)
    if number and doc_type in ("national_id", "passport", "driver_license"):
        ident = _sub(p, "identification")
        _sub(ident, "type", _code(cfg, b, ("id_type", doc_type), f"identification type {doc_type}"))
        _sub(ident, "number", number)
        _sub(ident, "issue_country", (sub.country if sub else None) or user.residence_country or "ZA")


async def _wallet_account(db: AsyncSession, parent: ET.Element, tag: str, tx: dict, user, cfg: dict, b: Build) -> None:
    from app.models.wallet import WalletCard

    wallet = None
    if tx.get("wallet_card_id"):
        try:
            wallet = await db.get(WalletCard, uuid.UUID(tx["wallet_card_id"]))
        except ValueError:
            wallet = None
    a = _sub(parent, tag)
    _sub(a, "institution_name", cfg["institution_name"] or "BukkaPay")
    if cfg["institution_code"]:
        _sub(a, "institution_code", cfg["institution_code"])
    if cfg["branch"]:
        _sub(a, "branch", cfg["branch"])
    _sub(a, "account", (getattr(user, "wallet_id", None) or (str(wallet.id) if wallet else None) or NOT_OBTAINED))
    _sub(a, "currency_code", (wallet.currency if wallet else tx.get("currency")) or "ZAR")
    _sub(a, "account_name", (getattr(user, "kyc_full_name", None) or getattr(user, "name", None) or NOT_OBTAINED))
    _sub(a, "client_number", str(user.id) if user is not None else NOT_OBTAINED)
    _sub(a, "personal_account_type", _code(cfg, b, ("account_type", "wallet"), "account type (e-wallet)"))
    if user is not None and getattr(user, "created_at", None):
        _sub(a, "opened", _dt(user.created_at))


async def _local_amount(db: AsyncSession, tx: dict, b: Build) -> tuple[Decimal, dict | None]:
    amount = Decimal(str(tx.get("amount") or "0"))
    ccy = (tx.get("currency") or "ZAR").upper()
    if ccy == "ZAR":
        return amount, None
    from app.network.settlement import rate

    r = await rate(db, ccy, "ZAR")
    if r is None:
        b.errors.append(f"No {ccy}→ZAR rate to state transaction {tx.get('reference')} in rand")
        return amount, None
    return amount * r, {"foreign_currency_code": ccy, "foreign_amount": _money(amount),
                        "foreign_exchange_rate": str(r.quantize(Decimal("0.000001")))}


def _foreign(parent: ET.Element, tag: str, fx: dict | None) -> None:
    if fx:
        f = _sub(parent, tag)
        for k in ("foreign_currency_code", "foreign_amount", "foreign_exchange_rate"):
            _sub(f, k, fx[k])


async def _transaction(db: AsyncSession, root: ET.Element, tx: dict, user, cfg: dict, b: Build, i: int) -> None:
    kind, direction = tx.get("kind"), tx.get("direction")
    t = _sub(root, "transaction")
    _sub(t, "transactionnumber", tx.get("reference") or f"{i}")
    _sub(t, "internal_ref_number", tx.get("id") or tx.get("reference") or f"{i}")
    _sub(t, "transaction_location", (f"BukkaPay cash agent: {tx['agent_name']}" if tx.get("agent_name")
                                     else "BukkaPay (electronic)"))
    desc = {"agent_cash": "Cash deposit at a BukkaPay agent into the customer's wallet" if direction == "in"
            else "Cash withdrawal at a BukkaPay agent from the customer's wallet",
            "payout": f"Transfer abroad ({tx.get('country')}, {tx.get('method')}), purpose: {tx.get('purpose') or NOT_OBTAINED}",
            "journal": tx.get("description") or "Wallet transaction"}.get(kind or "", "Wallet transaction")
    _sub(t, "transaction_description", desc)
    _sub(t, "date_transaction", _dt(tx.get("occurred_at")) or NOT_OBTAINED)
    _sub(t, "value_date", _dt(tx.get("occurred_at")) or NOT_OBTAINED)
    mode = "cash_in" if kind == "agent_cash" and direction == "in" else "cash_out" if kind == "agent_cash" \
        else "payout" if kind == "payout" else "journal"
    _sub(t, "transmode_code", _code(cfg, b, ("transmode", mode), f"transaction mode '{mode}'"))
    local, fx = await _local_amount(db, tx, b)
    _sub(t, "amount_local", _money(local))
    cash_code = lambda: _code(cfg, b, ("funds", "cash"), "funds type 'cash'")  # noqa: E731
    elec_code = lambda: _code(cfg, b, ("funds", "electronic"), "funds type 'electronic'")  # noqa: E731
    if kind == "agent_cash" and direction == "in":      # customer (person, cash) → their wallet account
        f = _sub(t, "t_from_my_client")
        _sub(f, "from_funds_code", cash_code())
        _foreign(f, "from_foreign_currency", fx)
        await _person(db, f, "from_person", user, cfg, b)
        _sub(f, "from_country", "ZA")
        to = _sub(t, "t_to_my_client")
        _sub(to, "to_funds_code", elec_code())
        await _wallet_account(db, to, "to_account", tx, user, cfg, b)
        _sub(to, "to_country", "ZA")
    elif kind == "agent_cash":                          # wallet account → customer (person, cash)
        f = _sub(t, "t_from_my_client")
        _sub(f, "from_funds_code", elec_code())
        await _wallet_account(db, f, "from_account", tx, user, cfg, b)
        _sub(f, "from_country", "ZA")
        to = _sub(t, "t_to_my_client")
        _sub(to, "to_funds_code", cash_code())
        _foreign(to, "to_foreign_currency", fx)
        await _person(db, to, "to_person", user, cfg, b)
        _sub(to, "to_country", "ZA")
    else:                                               # wallet account → someone else (abroad or another wallet)
        f = _sub(t, "t_from_my_client")
        _sub(f, "from_funds_code", elec_code())
        _foreign(f, "from_foreign_currency", fx)
        await _wallet_account(db, f, "from_account", tx, user, cfg, b)
        _sub(f, "from_country", "ZA")
        cp = tx.get("counterparty") or {}
        to = _sub(t, "t_to")
        _sub(to, "to_funds_code", elec_code())
        if cp.get("account_number") or cp.get("msisdn"):
            acc = _sub(to, "to_account")
            _sub(acc, "institution_name", cp.get("bank_name") or cp.get("operator") or NOT_OBTAINED)
            _sub(acc, "account", cp.get("account_number") or cp.get("msisdn"))
            _sub(acc, "account_name", f"{cp.get('first_name', '')} {cp.get('last_name', '')}".strip() or NOT_OBTAINED)
        else:
            tp = _sub(to, "to_person")
            _sub(tp, "first_name", cp.get("first_name") or NOT_OBTAINED)
            _sub(tp, "last_name", cp.get("last_name") or NOT_OBTAINED)
        _sub(to, "to_country", (tx.get("country") or cp.get("country") or "ZA"))


async def build(db: AsyncSession, alert: AmlAlert) -> tuple[bytes, Build]:
    from app.models.user import User

    cfg, _row = await settings(db)
    b = Build()
    rtype = alert.report_type
    if rtype not in ("CTR", "STR", "SAR"):
        raise ApiError("Choose the report type (CTR, STR or SAR) first", status_code=409)
    if not cfg["rentity_id"]:
        b.errors.append("Set the reporting entity id (your FIC goAML org id) in goAML settings")
    rp, loc = cfg["reporting_person"], cfg["location"]
    for k in ("first_name", "last_name", "email"):
        if not rp.get(k):
            b.errors.append(f"Set the reporting person's {k.replace('_', ' ')} in goAML settings")
    for k in ("address", "city"):
        if not loc.get(k):
            b.errors.append(f"Set the reporting location's {k} in goAML settings")
    if not (alert.reason or "").strip():
        b.errors.append("Write the reason for reporting (the FIC rejects reports without it)")
    if not (alert.action or "").strip():
        b.errors.append("Write the action taken (the FIC rejects reports without it)")
    user = await db.get(User, alert.user_id) if alert.user_id else None
    if user is None:
        b.errors.append("Link the alert to the customer it concerns")
    txs = list(alert.transactions or [])
    if rtype == "CTR":
        cash = [t for t in txs if t.get("method") == "cash"
                and is_ctr_amount(Decimal(str(t.get("amount") or 0)), t.get("currency") or "")]
        if not cash:
            b.errors.append("A CTR needs a cash transaction in excess of R49 999.99")
        txs = cash
    if rtype == "STR" and not txs:
        b.errors.append("An STR reports completed transactions: add them, or make this a SAR (activity)")

    root = ET.Element("report")
    _sub(root, "rentity_id", cfg["rentity_id"] or NOT_OBTAINED)
    if cfg["rentity_branch"]:
        _sub(root, "rentity_branch", cfg["rentity_branch"])
    _sub(root, "submission_code", cfg["submission_code"] or "E")
    _sub(root, "report_code", rtype)
    _sub(root, "entity_reference", alert.reference)
    _sub(root, "submission_date", _dt(datetime.now(UTC)))
    _sub(root, "currency_code_local", cfg["currency_code_local"] or "ZAR")
    person = _sub(root, "reporting_person")
    for k in ("title", "first_name", "last_name"):
        if rp.get(k):
            _sub(person, k, rp[k])
    if rp.get("phone_number"):
        phones = _sub(person, "phones")
        ph = _sub(phones, "phone")
        _sub(ph, "tph_contact_type", _code(cfg, b, ("phone_contact_type",), "phone contact type"))
        _sub(ph, "tph_communication_type", _code(cfg, b, ("phone_comm_type",), "phone communication type"))
        _sub(ph, "tph_country_prefix", rp.get("phone_country_prefix") or "27")
        _sub(ph, "tph_number", rp["phone_number"])
    _sub(person, "email", rp.get("email") or NOT_OBTAINED)
    _sub(person, "occupation", rp.get("occupation") or "Compliance Officer")
    location = _sub(root, "location")
    _sub(location, "address_type", _code(cfg, b, ("address_type", "business"), "address type 'business'"))
    _sub(location, "address", loc.get("address") or NOT_OBTAINED)
    _sub(location, "city", loc.get("city") or NOT_OBTAINED)
    if loc.get("zip"):
        _sub(location, "zip", loc["zip"])
    _sub(location, "country_code", loc.get("country_code") or "ZA")
    _sub(root, "reason", (alert.reason or "").strip() or NOT_OBTAINED)
    _sub(root, "action", (alert.action or "").strip() or NOT_OBTAINED)
    if rtype == "SAR":
        activity = _sub(root, "activity")
        parties = _sub(activity, "report_parties")
        party = _sub(parties, "report_party")
        await _person(db, party, "person", user, cfg, b)
        _sub(party, "reason", (alert.reason or "").strip() or NOT_OBTAINED)
    else:
        for i, tx in enumerate(txs, 1):
            await _transaction(db, root, tx, user, cfg, b, i)
    if alert.indicators:
        ind = _sub(root, "report_indicators")
        for code in alert.indicators:
            _sub(ind, "indicator", code)
    elif rtype in ("STR", "SAR"):
        b.warnings.append("No FIC indicators selected")

    ET.indent(root)
    xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")
    return xml, b


async def generate(db: AsyncSession, alert: AmlAlert, *, by: str) -> dict:
    """Build the file, validate it (our checks, then the FIC XSD when configured) and record its fingerprint.
    The alert becomes "ready" only when there are no errors and the XSD validation passed."""
    from app.models.regulatory import ComplianceExport

    if alert.status in ("dismissed",):
        raise ApiError("This alert was dismissed", status_code=409)
    xml, b = await build(db, alert)
    _cfg, row = await settings(db)
    schema_checked = False
    if row is not None and row.xsd:
        schema = _schema(row.xsd)
        for err in list(schema.iter_errors(xml.decode("utf-8")))[:20]:
            b.errors.append(f"FIC schema: {str(err.reason or err)[:300]} (at {err.path})")
        schema_checked = True
    else:
        b.warnings.append("Not checked against the FIC XSD: upload it in goAML settings")
    sha = hashlib.sha256(xml).hexdigest()
    if alert.status != "filed":
        if not b.errors and schema_checked:
            alert.status, alert.xml_sha256, alert.xml_generated_at = "ready", sha, datetime.now(UTC)
        elif alert.status == "ready":
            alert.status, alert.xml_sha256 = "reviewing", None
        db.add(ComplianceExport(kind="goaml_xml", files={f"{alert.reference}.xml": sha}, manifest_sha256=sha,
                                totals={"alert": alert.reference, "reportType": alert.report_type,
                                        "errors": len(b.errors)}, generated_by=by[:80]))
        await db.flush()
    return {"xml": xml, "sha256": sha, "errors": b.errors, "warnings": b.warnings, "schemaChecked": schema_checked,
            "ready": alert.status == "ready", "filename": f"{alert.reference}-{alert.report_type}.xml"}


async def indicator_options(db: AsyncSession) -> list[dict]:
    cfg, _ = await settings(db)
    return [i for i in cfg.get("indicators") or [] if isinstance(i, dict) and i.get("code")]


async def config_status(db: AsyncSession) -> dict:
    cfg, row = await settings(db)
    b = Build()
    for path, what in ((("transmode", "cash_in"), "cash deposit"), (("transmode", "cash_out"), "cash withdrawal"),
                       (("transmode", "payout"), "transfer abroad"), (("funds", "cash"), "funds: cash"),
                       (("funds", "electronic"), "funds: electronic"), (("account_type", "wallet"), "account type"),
                       (("id_type", "national_id"), "ID type: national ID"), (("id_type", "passport"), "ID type: passport"),
                       (("address_type", "business"), "address type: business")):
        _code(cfg, b, path, what)
    if not cfg["rentity_id"]:
        b.errors.insert(0, "Reporting entity id (FIC org id) not set")
    return {"values": cfg, "xsdName": row.xsd_name if row else None, "complete": not b.errors, "missing": b.errors,
            "updatedAt": row.updated_at.isoformat() if row and row.updated_at else None,
            "updatedBy": row.updated_by if row else None}


async def alerts_needing_files(db: AsyncSession) -> int:
    return len((await db.execute(select(AmlAlert.id).where(AmlAlert.status == "reviewing"))).all())
