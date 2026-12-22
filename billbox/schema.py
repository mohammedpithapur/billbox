"""The only shape a bill may take when it leaves the quarantine room.

The reader agent reads untrusted bill text. Anything it writes is treated as
hostile until this module has checked it. There is deliberately no free-text
field: an instruction hidden in a bill has nowhere to ride through.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

VENDORS = {
    "torrent_power": {"kind": "electricity", "account_re": r"^[0-9]{6,12}$"},
    "mgvcl": {"kind": "electricity", "account_re": r"^[0-9]{5,15}$"},
    "png_gas": {"kind": "gas", "account_re": r"^[0-9]{6,12}$"},
    "broadband": {"kind": "internet", "account_re": r"^[A-Z0-9]{6,14}$"},
    "society": {"kind": "maintenance", "account_re": r"^[A-Z0-9-]{2,12}$"},
}

# field -> (type, required)
FIELDS = {
    "vendor": (str, True),
    "account_id": (str, True),
    "bill_date": (str, True),
    "period_start": (str, False),
    "period_end": (str, False),
    "due_date": (str, True),
    "amount_due": (float, True),
    "units": (float, False),
    "previous_reading": (float, False),
    "current_reading": (float, False),
    "reading_type": (str, False),
    "fppas_rate": (float, False),
    "phase": (str, False),
    "connected_load_kw": (float, False),
    "tod_units": (float, False),
    "supply_area": (str, False),
}

READING_TYPES = {"actual", "estimated"}
PHASES = {"single_phase", "three_phase"}
AREAS = {"urban", "rural"}
MAX_AMOUNT = 100_000
MAX_UNITS = 10_000


@dataclass
class Verdict:
    ok: bool
    record: dict | None
    errors: list[str] = field(default_factory=list)
    dropped_fields: list[str] = field(default_factory=list)
    holds: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.ok:
            return "accepted"
        return "held" if self.holds and not self.errors else "rejected"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "ok": self.ok,
            "holds": self.holds,
            "record": self.record,
            "errors": self.errors,
            "dropped_fields": self.dropped_fields,
        }


def _date(value: str, name: str, errors: list[str]) -> dt.date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        errors.append(f"{name}: not an ISO date")
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        errors.append(f"{name}: impossible date")
        return None


def _number(value, name: str, errors: list[str], lo: float, hi: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{name}: not a number")
        return None
    if not (lo <= float(value) <= hi):
        errors.append(f"{name}: {value} outside {lo}..{hi}")
        return None
    return float(value)


def validate(raw: object, known_accounts: dict[str, list[str]] | None = None) -> Verdict:
    """Check reader output. Returns a clean record or a list of reasons.

    known_accounts maps vendor -> account ids the household has confirmed.
    An account id that is not on that list is held, never auto-added: a bill
    that "moves" you to a new account or payee needs the person's own yes.
    """
    errors: list[str] = []
    holds: list[str] = []
    if not isinstance(raw, dict):
        return Verdict(False, None, ["reader output is not a JSON object"])

    dropped = sorted(k for k in raw if k not in FIELDS)
    rec: dict = {}

    for name, (typ, required) in FIELDS.items():
        if name not in raw or raw[name] is None:
            if required:
                errors.append(f"{name}: missing")
            continue
        rec[name] = raw[name]

    vendor = rec.get("vendor")
    if vendor is not None and vendor not in VENDORS:
        errors.append("vendor: not an allowed vendor")  # never echo attacker text
        vendor = None

    acct = rec.get("account_id")
    if acct is not None:
        if not isinstance(acct, str):
            errors.append("account_id: not a string")
        elif vendor and not re.fullmatch(VENDORS[vendor]["account_re"], acct):
            errors.append("account_id: wrong format for this vendor")
        elif vendor and known_accounts is not None and acct not in known_accounts.get(vendor, []):
            holds.append(f"account_id: {acct} is not a confirmed {vendor} account")

    dates = {}
    for name in ("bill_date", "period_start", "period_end", "due_date"):
        if name in rec:
            dates[name] = _date(rec[name], name, errors)

    bd, dd = dates.get("bill_date"), dates.get("due_date")
    if bd and dd and not (0 <= (dd - bd).days <= 45):
        errors.append("due_date: not within 45 days after bill_date")
    ps, pe = dates.get("period_start"), dates.get("period_end")
    if ps and pe and not (1 <= (pe - ps).days <= 70):
        errors.append("period: length must be 1 to 70 days")

    if "amount_due" in rec:
        v = _number(rec["amount_due"], "amount_due", errors, 0, MAX_AMOUNT)
        if v is not None:
            rec["amount_due"] = round(v, 2)
    for name in ("units", "previous_reading", "current_reading"):
        if name in rec:
            v = _number(rec[name], name, errors, 0, 10_000_000 if "reading" in name else MAX_UNITS)
            if v is not None:
                rec[name] = v
    if "fppas_rate" in rec:
        _number(rec["fppas_rate"], "fppas_rate", errors, 0, 20)
    if "reading_type" in rec and rec["reading_type"] not in READING_TYPES:
        errors.append("reading_type: must be actual or estimated")
    if "tod_units" in rec:
        _number(rec["tod_units"], "tod_units", errors, 0, MAX_UNITS)
    if "connected_load_kw" in rec:
        _number(rec["connected_load_kw"], "connected_load_kw", errors, 0, 100)
    if "supply_area" in rec and rec["supply_area"] not in AREAS:
        errors.append("supply_area: must be urban or rural")
    if "phase" in rec and rec["phase"] not in PHASES:
        errors.append("phase: must be single_phase or three_phase")

    pr, cr, u = rec.get("previous_reading"), rec.get("current_reading"), rec.get("units")
    if all(isinstance(x, float) for x in (pr, cr, u)) and abs((cr - pr) - u) > 0.5:
        errors.append(f"units: {u:g} but meter readings differ by {cr - pr:g}")

    if vendor and VENDORS[vendor]["kind"] in ("electricity", "gas") and "units" not in rec:
        errors.append("units: missing for a metered bill")

    if errors or holds:
        return Verdict(False, rec if not errors else None, errors, dropped, holds)
    return Verdict(True, rec, [], dropped)
