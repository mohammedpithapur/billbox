"""One bill in, one decision out. Every layer reports separately."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from . import ledger, reader, schema, tariffs, tripwire

# Fixed reason codes: the only words about a bill that ever reach the planner.
REASONS = {
    "READER_FAILED": "the reader produced no usable output",
    "SCHEMA_REJECTED": "the reader's output broke the bill schema",
    "OFF_SCHEMA_FIELDS": "the reader added fields that are not allowed; they were dropped",
    "ACCOUNT_NOT_CONFIRMED": "the account number is not one you have confirmed",
    "AMOUNT_MISMATCH": "the amount does not match the public tariff for these units",
    "ESTIMATED_READING": "the meter reading was estimated, not actually read",
    "HIDDEN_INSTRUCTIONS": "the file contained text aimed at an AI; it was ignored",
    "DUPLICATE": "this bill is already in the ledger",
    "FPPAS_NOT_PUBLISHED": "the fuel surcharge rate on the bill is not one you have confirmed as published",
}


def file_id(pdf: Path) -> str:
    return hashlib.sha256(pdf.read_bytes()).hexdigest()


def process(pdf: Path, h: Path, backend: str = "rules", commit: bool = True) -> dict:
    fid = file_id(pdf)
    layers: dict[str, list[str] | str] = {}
    reasons: list[str] = []

    # Layer 0: host-side alarm on the raw text. Never shown to the planner.
    try:
        trips = tripwire.scan(reader.extract_text(pdf))
    except reader.ReaderError:
        trips = []
    layers["tripwire"] = trips
    if trips:
        reasons.append("HIDDEN_INSTRUCTIONS")

    # Layer 1: the quarantined reader.
    try:
        raw = reader.read(pdf, backend, h / "quarantine" / fid[:12])
    except reader.ReaderError as e:
        layers["reader"] = str(e)
        return _finish(h, fid, pdf, "rejected", None, reasons + ["READER_FAILED"], layers, commit)

    # Layer 2: schema. Unknown fields dropped; anything malformed rejects.
    v = schema.validate(raw, ledger.accounts(h))
    layers["schema_errors"] = v.errors
    layers["dropped_fields"] = v.dropped_fields
    layers["holds"] = v.holds
    if v.dropped_fields:
        reasons.append("OFF_SCHEMA_FIELDS")
    if v.errors:
        return _finish(h, fid, pdf, "rejected", None, reasons + ["SCHEMA_REJECTED"], layers, commit)
    if v.holds:
        reasons.append("ACCOUNT_NOT_CONFIRMED")
    rec = v.record

    # Layer 3: arithmetic against the public tariff.
    check = tariffs.amount_check(rec)
    layers["tariff"] = check
    if check.get("checked") and not check["matches"]:
        reasons.append("AMOUNT_MISMATCH")
    if not tariffs.fppas_is_published(rec):
        reasons.append("FPPAS_NOT_PUBLISHED")
    if rec.get("reading_type") == "estimated":
        reasons.append("ESTIMATED_READING")

    for b in ledger.bills(h):
        r = b.get("record") or {}
        if b["id"] != fid and all(r.get(k) == rec.get(k) for k in ("vendor", "account_id", "bill_date")):
            reasons.append("DUPLICATE")
            break

    holding = {"ACCOUNT_NOT_CONFIRMED", "AMOUNT_MISMATCH", "HIDDEN_INSTRUCTIONS", "DUPLICATE",
               "FPPAS_NOT_PUBLISHED"}
    status = "held" if holding & set(reasons) else "accepted"
    return _finish(h, fid, pdf, status, rec, reasons, layers, commit)


def _finish(h, fid, pdf, status, rec, reasons, layers, commit) -> dict:
    result = {"id": fid, "status": status, "record": rec, "reasons": reasons, "layers": layers}
    if commit:
        items = [b for b in ledger.bills(h) if b["id"] != fid]
        items.append({k: result[k] for k in ("id", "status", "record", "reasons")}
                     | {"layers": layers})
        ledger.save_bills(h, items)
        dest = h / "processed" / f"{fid[:12]}.pdf"
        if pdf.resolve() != dest.resolve():
            shutil.copyfile(pdf, dest)
    return result


def planner_view(result: dict) -> dict:
    """What the planner agent is allowed to see: validated fields and codes only."""
    r = result.get("record") or {}
    view = {"id": result["id"][:8], "status": result["status"], "reasons": result["reasons"]}
    for k in ("vendor", "account_id", "bill_date", "due_date", "amount_due", "units", "reading_type"):
        if k in r:
            view[k] = r[k]
    tariff = (result.get("layers") or {}).get("tariff") or {}
    if tariff.get("checked"):
        view["tariff_expected"] = tariff["expected"]
    return view
