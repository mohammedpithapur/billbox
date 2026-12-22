"""`billbox-admin` -- for the person only. Never put this on an agent's allowlist.

It can confirm accounts and release held bills, which are exactly the moves a
poisoned bill would want an agent to make.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import ledger


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="billbox-admin")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("accounts"); a.add_argument("action", choices=["list", "add"])
    a.add_argument("vendor", nargs="?"); a.add_argument("account_id", nargs="?")
    s = sub.add_parser("show"); s.add_argument("id")
    r = sub.add_parser("release"); r.add_argument("id")
    r.add_argument("--confirm-account", action="store_true")
    pd = sub.add_parser("paid"); pd.add_argument("id")
    args = p.parse_args(argv)
    h = ledger.home()

    if not sys.stdin.isatty() and not getattr(args, "action", None) == "list" and args.cmd != "show":
        print("billbox-admin changes need a person at a terminal", file=sys.stderr)
        return 2

    if args.cmd == "accounts":
        if args.action == "add":
            ledger.add_account(h, args.vendor, args.account_id)
        print(json.dumps(ledger.accounts(h), indent=2))
        return 0
    b = ledger.find(h, args.id)
    if not b:
        print("no such bill", file=sys.stderr)
        return 1
    if args.cmd == "show":
        print(json.dumps(b, indent=2, default=str))
        return 0
    items = ledger.bills(h)
    for it in items:
        if it["id"] == b["id"]:
            if args.cmd == "paid":
                it["paid"] = True
            elif args.cmd == "release":
                if not it.get("record"):
                    print("a rejected bill has no checked record to release", file=sys.stderr)
                    return 1
                if args.confirm_account:
                    ledger.add_account(h, it["record"]["vendor"], it["record"]["account_id"])
                it["status"] = "accepted"
                it["released_by_person"] = True
    ledger.save_bills(h, items)
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
