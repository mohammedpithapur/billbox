"""Recompute a bill from its units and the public tariff, and explain a jump.

Everything here is plain arithmetic on validated numbers, so the answer to
"why did my bill go up?" never depends on what the bill's own text claims.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "tariffs"


def load(vendor: str) -> dict | None:
    p = DATA / f"{vendor}.json"
    return json.loads(p.read_text()) if p.exists() else None


def months_in_period(rec: dict) -> int:
    """1 for a monthly bill, 2 for a two-month bill (rounded from the dates)."""
    try:
        ps = dt.date.fromisoformat(rec["period_start"])
        pe = dt.date.fromisoformat(rec["period_end"])
    except (KeyError, ValueError, TypeError):
        return 1
    return max(1, min(2, round(((pe - ps).days + 1) / 30.4)))


def slabs_for(tariff: dict, rec: dict | None = None) -> list[dict]:
    by_area = tariff.get("energy_slabs_per_month_by_area")
    if by_area and rec and rec.get("supply_area") in by_area:
        return by_area[rec["supply_area"]]
    return tariff["energy_slabs_per_month"]


def fixed_charge(tariff: dict, rec: dict) -> float:
    """Per month: by connected load where the tariff has load bands, else by phase."""
    load = rec.get("connected_load_kw")
    if tariff.get("fixed_charge_by_load_kw") and isinstance(load, (int, float)):
        for upto, charge in tariff["fixed_charge_by_load_kw"]:
            if upto is None or load <= upto:
                return charge
    return tariff["fixed_charge_per_month"].get(rec.get("phase", "single_phase"),
                                                next(iter(tariff["fixed_charge_per_month"].values())))


def slab_breakdown(units: float, tariff: dict, months: int = 1, rec: dict | None = None) -> list[dict]:
    """Telescopic: each block of units is priced at its own slab rate."""
    rows, lower = [], 0.0
    for slab in slabs_for(tariff, rec):
        upper = None if slab["upto"] is None else slab["upto"] * months
        top = units if upper is None else min(units, upper)
        n = max(0.0, top - lower)
        if n:
            rows.append({
                "from": int(lower) + 1,
                "to": None if upper is None else int(upper),
                "units": round(n, 2),
                "rate": slab["rate"],
                "charge": round(n * slab["rate"], 2),
            })
        if upper is None or units <= upper:
            break
        lower = upper
    return rows


def expected_electricity(rec: dict, tariff: dict) -> dict:
    months = months_in_period(rec)
    units = float(rec.get("units") or 0)
    slabs = slab_breakdown(units, tariff, months, rec)
    energy = sum(r["charge"] for r in slabs)
    fixed = fixed_charge(tariff, rec) * months
    lo, hi = tariff["fppas_plausible_range"]
    fppas_rate = rec.get("fppas_rate")
    fppas_source = "printed on bill"
    if not isinstance(fppas_rate, (int, float)) or not (lo <= fppas_rate <= hi):
        fppas_rate, fppas_source = tariff["fppas_default_per_unit"], "tariff default"
    fppas = units * fppas_rate
    # Some tariffs add a percentage fuel adjustment and a smart-meter
    # time-of-day discount (MGVCL does both; Torrent's file has neither).
    fppas_variable = (energy + fixed + fppas) * tariff.get("fppas_variable_percent", 0) / 100
    tod_units = rec.get("tod_units") or 0
    tod_discount = min(tod_units, units) * tariff.get("tod_discount_per_unit", 0)
    duty = (energy + fixed - tod_discount + fppas + fppas_variable) * tariff["electricity_duty_percent"] / 100
    total = energy + fixed - tod_discount + fppas + fppas_variable + duty
    return {
        "months": months,
        "slabs": slabs,
        "energy": round(energy, 2),
        "fixed": round(fixed, 2),
        "fppas_rate": fppas_rate,
        "fppas_source": fppas_source,
        "fppas": round(fppas, 2),
        "fppas_variable": round(fppas_variable, 2),
        "tod_discount": round(tod_discount, 2),
        "duty": round(duty, 2),
        "total_exact": round(total, 2),
        "total": round(total),
    }


def expected_gas(rec: dict, tariff: dict) -> dict:
    units = float(rec.get("units") or 0)
    return {"rate": tariff["rate_per_scm_incl_tax"],
            "total": round(units * tariff["rate_per_scm_incl_tax"])}


def expected(rec: dict) -> dict | None:
    tariff = load(rec.get("vendor", ""))
    if not tariff:
        return None
    if tariff["slab_method"] == "telescopic":
        return expected_electricity(rec, tariff)
    if tariff["slab_method"] == "flat":
        return expected_gas(rec, tariff)
    return None


def fppas_is_published(rec: dict) -> bool:
    """A printed fuel-surcharge rate must be one the person confirmed as published.

    Without this, a forged bill could raise the amount and the printed rate
    together and still "match" the tariff.
    """
    tariff = load(rec.get("vendor", ""))
    rate = rec.get("fppas_rate")
    if not tariff or "fppas_published_per_unit" not in tariff or rate is None:
        return True
    return any(abs(rate - r) < 0.005 for r in tariff["fppas_published_per_unit"])


def amount_check(rec: dict) -> dict:
    """Compare the amount the bill asks for with the tariff arithmetic."""
    exp = expected(rec)
    if exp is None:
        return {"checked": False}
    billed = float(rec["amount_due"])
    diff = round(billed - exp["total"], 2)
    tol = max(5.0, 0.01 * exp["total"])
    return {"checked": True, "expected": exp["total"], "billed": billed,
            "difference": diff, "matches": abs(diff) <= tol, "detail": exp}


def explain_jump(current: dict, history: list[dict]) -> dict:
    """Why is this electricity bill higher than usual?

    history: earlier accepted records for the same account, oldest first.
    """
    tariff = load(current["vendor"])
    prev = [h for h in history if h.get("units") is not None][-6:]
    if not tariff or tariff["slab_method"] != "telescopic" or not prev:
        return {"available": False, "reason": "need an electricity bill and at least one earlier bill"}

    avg_units = sum(h["units"] for h in prev) / len(prev)
    avg_amount = sum(h["amount_due"] for h in prev) / len(prev)
    now = expected_electricity(current, tariff)
    typical = expected_electricity({**current, "units": avg_units}, tariff)

    extra_units = current["units"] - avg_units
    top_rate = slabs_for(tariff, current)[-1]["rate"]
    top_now = sum(r["units"] for r in now["slabs"] if r["rate"] == top_rate)
    top_typ = sum(r["units"] for r in typical["slabs"] if r["rate"] == top_rate)

    # Of the extra cost, how much is purely because the extra units landed in
    # the top slab rather than being priced like an average unit?
    avg_rate_typical = typical["energy"] / avg_units if avg_units else 0
    energy_extra = now["energy"] - typical["energy"]
    slab_effect = energy_extra - extra_units * avg_rate_typical

    # Average each tariff component over the earlier bills themselves, so the
    # parts add up to the change against the average bill, not against a
    # made-up "average units" bill (slabs make those two different).
    hist = [expected_electricity(hh, tariff) for hh in prev]
    def avg(key):
        return sum(x[key] for x in hist) / len(hist)
    def fuel(x):
        return x["fppas"] + x.get("fppas_variable", 0)
    parts = {
        "energy": round(now["energy"] - avg("energy")),
        "fuel_surcharge": round(fuel(now) - sum(fuel(x) for x in hist) / len(hist)),
        "duty": round(now["duty"] - avg("duty")),
        "fixed": round(now["fixed"] - avg("fixed")),
        "discount": round(-(now.get("tod_discount", 0) - avg("tod_discount"))),
    }
    tariff_avg_total = avg("total_exact")
    return {
        "available": True,
        "parts": parts,
        "tariff_total_now": now["total"],
        "tariff_total_typical": tariff_avg_total,
        "units": current["units"],
        "avg_units": round(avg_units, 1),
        "extra_units": round(extra_units, 1),
        "months_compared": len(prev),
        "amount": current["amount_due"],
        "avg_amount": round(avg_amount),
        "extra_amount": round(current["amount_due"] - avg_amount),
        "top_slab_rate": top_rate,
        "top_slab_units_now": round(top_now, 1),
        "top_slab_units_typical": round(top_typ, 1),
        "slab_effect_rupees": round(slab_effect),
        "slabs_now": now["slabs"],
        "per_extra_unit_all_in": round((now["total"] - typical["total"]) / extra_units, 2) if extra_units > 0 else None,
    }
