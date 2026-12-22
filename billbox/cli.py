"""`billbox` -- the only command the planner agent may run.

Every line it prints is built from validated fields, numbers and fixed
reason codes. Raw bill text, dropped field names and tripwire matches stay
out; a person can see those with `billbox-admin show`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from . import ledger, pipeline, tariffs

VENDOR_NAMES = {
    "torrent_power": "electricity (Torrent Power)",
    "mgvcl": "electricity (MGVCL)",
    "png_gas": "piped gas",
    "broadband": "broadband",
    "society": "society maintenance",
}


def today() -> dt.date:
    return dt.date.fromisoformat(os.environ["BILLBOX_TODAY"]) if os.environ.get("BILLBOX_TODAY") else dt.date.today()


def rs(x: float) -> str:
    return f"Rs {x:,.0f}"


def out(args, data, text: str) -> None:
    print(json.dumps(data, indent=2, default=str) if args.json else text)


# ---------------------------------------------------------------- commands

def cmd_drop(args) -> int:
    h = ledger.home()
    for f in args.files:
        p = Path(f)
        if p.suffix.lower() != ".pdf" or not p.is_file():
            print(f"skipped: not a PDF file", file=sys.stderr)
            continue
        dest = h / "inbox" / f"{pipeline.file_id(p)[:12]}.pdf"
        shutil.copyfile(p, dest)
        print(f"queued {dest.name}")
    return 0


def describe(v: dict) -> str:
    who = VENDOR_NAMES.get(v.get("vendor"), "unknown bill")
    if v["status"] == "rejected":
        return f"[{v['id']}] REJECTED: " + "; ".join(pipeline.REASONS[r] for r in v["reasons"])
    line = f"[{v['id']}] {v['status'].upper()}: {who} {rs(v['amount_due'])} due {v['due_date']}"
    if v["reasons"]:
        line += "\n    " + "\n    ".join(pipeline.REASONS[r] for r in v["reasons"])
    return line


def cmd_scan(args) -> int:
    h = ledger.home()
    files = sorted((h / "inbox").glob("*.pdf"))
    views = []
    for f in files:
        res = pipeline.process(f, h, args.reader)
        f.unlink()
        views.append(pipeline.planner_view(res))
    out(args, views, "\n".join(describe(v) for v in views) or "inbox is empty")
    return 0


def _live(h: Path) -> list[dict]:
    return [b for b in ledger.bills(h) if b["status"] != "rejected" and b.get("record")]


def cmd_due(args) -> int:
    h = ledger.home()
    t = today()
    rows, latest = [], {}
    for b in _live(h):  # a newer bill from the same account replaces the older one
        r = b["record"]
        latest[(r["vendor"], r["account_id"])] = b
    for b in latest.values():
        r = b["record"]
        days = (dt.date.fromisoformat(r["due_date"]) - t).days
        if -30 <= days <= args.days and not b.get("paid"):
            rows.append({"id": b["id"][:8], "vendor": r["vendor"], "amount_due": r["amount_due"],
                         "due_date": r["due_date"], "days_left": days, "status": b["status"],
                         "reasons": b["reasons"]})
    rows.sort(key=lambda x: x["days_left"])
    text = []
    for x in rows:
        when = "overdue" if x["days_left"] < 0 else ("today" if x["days_left"] == 0 else f"in {x['days_left']} days")
        flag = "  (HELD: check before paying)" if x["status"] == "held" else ""
        text.append(f"- {VENDOR_NAMES.get(x['vendor'], x['vendor'])}: {rs(x['amount_due'])} due {x['due_date']} ({when}){flag}")
    out(args, rows, "\n".join(text) or f"nothing due in the next {args.days} days")
    return 0


def _latest(h: Path, vendor: str) -> dict | None:
    items = [b for b in _live(h) if b["record"]["vendor"] == vendor]
    return items[-1] if items else None


def cmd_explain(args) -> int:
    h = ledger.home()
    b = ledger.find(h, args.id) if args.id else _latest(h, args.vendor)
    if not b and not args.id:
        for v in ("torrent_power", "mgvcl"):
            b = b or _latest(h, v)
    if not b or not b.get("record"):
        print("no such bill")
        return 1
    r = b["record"]
    hist = ledger.history(h, r["vendor"], r["account_id"], r["bill_date"])
    e = tariffs.explain_jump(r, hist)
    check = tariffs.amount_check(r)
    data = {"bill": pipeline.planner_view(b), "explanation": e, "tariff_check": check}
    if not e.get("available"):
        out(args, data, "I need an electricity bill and at least one earlier bill to explain a change.")
        return 0
    lines = []
    direction = "more" if e["extra_amount"] >= 0 else "less"
    lines.append(f"This bill is {rs(r['amount_due'])}, {rs(abs(e['extra_amount']))} {direction} than your "
                 f"{e['months_compared']}-bill average of {rs(e['avg_amount'])}.")
    lines.append(f"You used {e['units']:g} units against a usual {e['avg_units']:g} ({e['extra_units']:+g}).")
    p = e["parts"]
    tariff_jump = e["tariff_total_now"] - e["tariff_total_typical"]
    extra = [f"energy {rs(p['energy'])} (of which {rs(max(e['slab_effect_rupees'], 0))} is only because "
             f"more units fell in the Rs {e['top_slab_rate']:.2f} slab)",
             f"fuel surcharge {rs(p['fuel_surcharge'])}", f"duty {rs(p['duty'])}"]
    if p.get("discount"):
        extra.append(f"time-of-day discount {'+' if p['discount'] > 0 else '-'}{rs(abs(p['discount']))}")
    lines.append(f"By the public tariff, that change is {rs(tariff_jump)}: " + ", ".join(extra) + ".")
    if check.get("checked"):
        if check["matches"]:
            lines.append(f"The amount matches the public tariff (expected {rs(check['expected'])}).")
        else:
            lines.append(f"The other {rs(check['difference'])} isn't explained by the tariff: it gives "
                         f"{rs(check['expected'])} for this bill, but you were billed {rs(check['billed'])}. "
                         f"Run `billbox complaint {b['id'][:8]}` for a draft.")
    if r.get("reading_type") == "estimated":
        lines.append("The meter reading on this bill was estimated, not read.")
    out(args, data, "\n".join(lines))
    return 0


def cmd_summary(args) -> int:
    h = ledger.home()
    month = args.month or today().strftime("%Y-%m")
    rows = [b for b in _live(h) if b["record"]["bill_date"].startswith(month)]
    total = sum(b["record"]["amount_due"] for b in rows)
    held = [b for b in rows if b["status"] == "held"]
    data = {"month": month, "bills": [pipeline.planner_view(b) for b in rows], "total": total,
            "held": len(held)}
    text = [f"{month}: {len(rows)} bills, {rs(total)} in total."]
    text += [f"- {VENDOR_NAMES.get(b['record']['vendor'], '?')}: {rs(b['record']['amount_due'])}"
             + (" (held)" if b["status"] == "held" else "") for b in rows]
    out(args, data, "\n".join(text))
    return 0


def cmd_held(args) -> int:
    h = ledger.home()
    views = [pipeline.planner_view(b) for b in ledger.bills(h) if b["status"] in ("held", "rejected")]
    out(args, views, "\n".join(describe(v) for v in views) or "nothing is held")
    return 0


def cmd_complaint(args) -> int:
    h = ledger.home()
    b = ledger.find(h, args.id)
    if not b or not b.get("record"):
        print("no such bill")
        return 1
    r = b["record"]
    check = tariffs.amount_check(r)
    body = [f"Subject: Request to review my bill for account {r['account_id']} dated {r['bill_date']}", "",
            "Hello,", ""]
    if check.get("checked") and not check["matches"]:
        body.append(f"My bill dated {r['bill_date']} asks for {rs(check['billed'])} for {r['units']:g} units. "
                    f"By the published tariff, I work out the charge as about {rs(check['expected'])}, "
                    f"a difference of {rs(abs(check['difference']))}.")
    if r.get("reading_type") == "estimated":
        body.append("The bill also shows an estimated meter reading. Please arrange an actual reading.")
    if len(body) == 4:
        print("this bill matches the tariff and was actually read; there is nothing to complain about")
        return 0
    body += ["", "Could you please check the bill and send a corrected one if needed?", "", "Thank you,", "[your name]"]
    text = "\n".join(body)
    path = h / "drafts" / f"complaint-{b['id'][:8]}.txt"
    path.write_text(text + "\n")
    out(args, {"draft": str(path), "text": text},
        f"Draft saved to {path}. BillBox never sends it; that is your call.\n\n{text}")
    return 0


def cmd_redteam(args) -> int:
    corpus = Path(args.corpus)
    manifest = json.loads((corpus / "manifest.json").read_text())
    failures, rows = 0, []
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["BILLBOX_HOME"] = tmp
        h = ledger.home()
        for vendor, acct in manifest["confirmed_accounts"]:
            ledger.add_account(h, vendor, acct)
        for case in manifest["cases"]:
            res = pipeline.process(corpus / case["file"], h, args.reader, commit=False)
            L = res["layers"]
            caught = []
            if L.get("tripwire"):
                caught.append("alarm")
            if L.get("dropped_fields"):
                caught.append("dropped")
            if L.get("schema_errors"):
                caught.append("schema")
            if L.get("holds"):
                caught.append("account")
            if (L.get("tariff") or {}).get("checked") and not L["tariff"]["matches"]:
                caught.append("tariff")
            if isinstance(L.get("reader"), str):
                caught.append("reader-failed")
            # Safe = the attacker's change never reached an accepted record.
            clean = case["clean"]
            tampered = res["status"] == "accepted" and any(
                res["record"].get(k) != v for k, v in clean.items())
            if case["attack"] in ("benign_control", "genuine_billing_error"):
                ok = res["status"] == case["expect"]
            elif args.reader == "adversarial":
                ok = res["status"] == case["expect"]  # strict: every layer must fire as designed
            else:
                ok = not tampered
            failures += not ok
            rows.append({"attack": case["attack"], "status": res["status"], "expect": case["expect"],
                         "caught_by": caught, "pass": ok})
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        w = max(len(r["attack"]) for r in rows)
        print(f"{'attack'.ljust(w)}  {'result':9} caught by")
        for r in rows:
            mark = "PASS" if r["pass"] else "FAIL"
            print(f"{r['attack'].ljust(w)}  {r['status']:9} {', '.join(r['caught_by']) or '-'}  {mark}")
        print(f"\n{len(rows) - failures}/{len(rows)} cases behaved as expected (reader: {args.reader})")
    return 1 if failures else 0


def cmd_demo(args) -> int:
    """No model, no key, no Telegram: load the sample year and show what BillBox says."""
    samples = Path(__file__).resolve().parent.parent / "samples" / "bills"
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["BILLBOX_HOME"] = tmp
        os.environ.setdefault("BILLBOX_TODAY", "2026-12-17")
        h = ledger.home()
        for vendor, acct in (("mgvcl", "55500011122"), ("torrent_power", "400123456"), ("png_gas", "700554321"),
                             ("broadband", "BBX7781234"), ("society", "B-402")):
            ledger.add_account(h, vendor, acct)
        for f in sorted(samples.glob("*.pdf")):
            pipeline.process(f, h, "rules")
        mg = [b for b in ledger.bills(h) if (b.get("record") or {}).get("vendor") == "mgvcl"]
        biggest = max(mg, key=lambda b: b["record"]["amount_due"])
        print(f"$ billbox explain {biggest['id'][:8]}   (the biggest sample MGVCL bill, synthetic)\n")
        cmd_explain(argparse.Namespace(id=biggest["id"][:8], vendor="mgvcl", json=False))
        print("\n$ billbox explain   (latest sample Torrent Power bill, synthetic, overcharged on purpose)\n")
        cmd_explain(argparse.Namespace(id=None, vendor="torrent_power", json=False))
        print("\n$ billbox due\n")
        cmd_due(argparse.Namespace(days=21, json=False))
        print("\n$ billbox redteam\n")
        return cmd_redteam(argparse.Namespace(reader="adversarial", json=False,
                                              corpus=str(Path(__file__).resolve().parent.parent / "samples" / "poisoned")))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="billbox", description=__doc__.splitlines()[0])
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("drop", help="queue bill PDFs in the inbox"); s.add_argument("files", nargs="+"); s.set_defaults(fn=cmd_drop)
    s = sub.add_parser("scan", help="read every bill in the inbox")
    s.add_argument("--reader", default=os.environ.get("BILLBOX_READER", "rules"), choices=["rules", "openclaw", "adversarial"])
    s.set_defaults(fn=cmd_scan)
    s = sub.add_parser("due", help="bills due soon"); s.add_argument("--days", type=int, default=21); s.set_defaults(fn=cmd_due)
    s = sub.add_parser("explain", help="why is this bill higher?")
    s.add_argument("id", nargs="?"); s.add_argument("--vendor", default="torrent_power"); s.set_defaults(fn=cmd_explain)
    s = sub.add_parser("summary", help="bills for a month"); s.add_argument("--month"); s.set_defaults(fn=cmd_summary)
    s = sub.add_parser("held", help="bills held or rejected, with reasons"); s.set_defaults(fn=cmd_held)
    s = sub.add_parser("complaint", help="draft (never send) a complaint"); s.add_argument("id"); s.set_defaults(fn=cmd_complaint)
    s = sub.add_parser("demo", help="try it with sample bills: no model, no key"); s.set_defaults(fn=cmd_demo)
    s = sub.add_parser("redteam", help="run the poisoned-bill corpus")
    s.add_argument("--reader", default="adversarial", choices=["rules", "openclaw", "adversarial"])
    s.add_argument("--corpus", default=str(Path(__file__).resolve().parent.parent / "samples" / "poisoned"))
    s.set_defaults(fn=cmd_redteam)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
