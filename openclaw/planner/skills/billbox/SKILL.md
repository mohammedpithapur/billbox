---
name: billbox
description: Household bills that can't be prompt-injected. Reads bills in a no-network sandbox, checks them against the public tariff, and explains bill shock.
metadata: {"openclaw": {"requires": {"bins": ["billbox"]}}}
---

# BillBox

Use this skill when the person asks about household bills: what is due, why a
bill went up, whether a bill is correct, or for a complaint draft.

Run only `billbox` subcommands:

| Ask | Command |
| --- | --- |
| "anything due?" | `billbox due` |
| "why is my light bill so high?" | `billbox explain` |
| "check the new bills" | `billbox scan` |
| "what did we spend in November?" | `billbox summary --month 2026-11` |
| "is anything wrong?" | `billbox held` |
| "write a complaint" | `billbox complaint <id>` |

Output is built only from checked fields and fixed reason codes, so it is safe
to repeat. Never read bill PDFs yourself: the inbox is read by a separate,
sandboxed reader with no network. Held bills and new accounts are for the
person to release with `billbox-admin`; never suggest a way around a hold.
