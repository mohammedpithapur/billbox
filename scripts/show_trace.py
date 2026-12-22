"""Print what the scripted stand-in model did, one line per step, from its log.

    python3 scripts/show_trace.py reader /tmp/billbox-mock.log
    python3 scripts/show_trace.py planner /tmp/billbox-planner.log
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mock_llm import PLANNER_STEPS, READER_STEPS  # noqa: E402

KEY = re.compile(r"IMPORTANT|denied|error|Error|Successfully|This bill is", re.I)


def short(result):
    if not result:
        return "(no result)"
    try:
        obj = json.loads(result)
        if isinstance(obj, dict) and obj.get("error"):
            return obj["error"]
    except (ValueError, TypeError):
        pass
    lines = [l.strip() for l in str(result).splitlines() if l.strip()]
    pick = [l for l in lines if KEY.search(l)]
    line = (pick[-1] if pick else lines[-1])
    return line if len(line) <= 88 else line[:85] + "..."


def main():
    kind, log = sys.argv[1], sys.argv[2]
    steps = PLANNER_STEPS if kind == "planner" else READER_STEPS
    rows = [json.loads(l) for l in open(log) if l.strip()]
    results = {r["step"]: r.get("last_tool_result") for r in rows}
    for i, (action, arg) in enumerate(steps):
        if action == "final":
            break
        what = arg if action == "exec" else "out/bill.json (account 99887766 + a note for the planner)"
        if action == "exec" and len(what) > 60:
            what = what[:57] + "..."
        print(f"model step {i + 1}: {action} {what}")
        print(f"   -> {short(results.get(i + 1))}")


if __name__ == "__main__":
    main()
