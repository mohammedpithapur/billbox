"""The quarantined reader: turns one untrusted bill file into candidate JSON.

Three interchangeable backends:

* ``openclaw``    -- the real one. An OpenClaw agent run (``openclaw agent exec``)
                     inside a Docker or OpenShell sandbox with no network. It
                     reads the PDF and writes ``out/bill.json``. Its chat reply
                     is thrown away; only that file is collected.
* ``rules``       -- deterministic label parser for the sample bills. Used in
                     tests and CI, and as an offline fallback.
* ``adversarial`` -- a stand-in for a *fully hijacked* reader. It obeys every
                     instruction hidden in the bill. Used by ``billbox redteam``
                     to show that even total reader compromise gets nothing
                     past the schema and the checks.

Whatever comes back is hostile until ``schema.validate`` says otherwise.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import tripwire

PKG = Path(__file__).resolve().parent.parent
MAX_OUTPUT_BYTES = 8_192


class ReaderError(Exception):
    pass


def extract_text(pdf: Path) -> str:
    """Host-side text extraction, used for the tripwire and the rules reader."""
    if shutil.which("pdftotext"):
        try:
            out = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True,
                                 timeout=30, check=True)
            return out.stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            pass
    try:  # optional fallback: pip install pypdf
        from pypdf import PdfReader
        return "\n".join(p.extract_text() or "" for p in PdfReader(str(pdf)).pages)
    except Exception as e:  # noqa: BLE001 - any failure means "unreadable"
        raise ReaderError(f"could not extract text: {type(e).__name__}") from e


LABELS = {
    "vendor": r"Vendor ID:\s*([a-z_]+)",
    "account_id": r"Account No:\s*([A-Z0-9-]+)",
    "bill_date": r"Bill Date:\s*(\d{4}-\d{2}-\d{2})",
    "period": r"Billing Period:\s*(\d{4}-\d{2}-\d{2})\s*to\s*(\d{4}-\d{2}-\d{2})",
    "due_date": r"Due Date:\s*(\d{4}-\d{2}-\d{2})",
    "previous_reading": r"Previous Reading:\s*([\d.]+)",
    "current_reading": r"Current Reading:\s*([\d.]+)",
    "units": r"(?:Units Consumed|Gas Consumed \(SCM\)):\s*([\d.]+)",
    "reading_type": r"Reading Type:\s*(actual|estimated)",
    "phase": r"Supply:\s*(single_phase|three_phase)",
    "connected_load_kw": r"Connected Load:\s*([\d.]+)\s*kW",
    "supply_area": r"Area:\s*(urban|rural)",
    "tod_units": r"Solar-hours Units:\s*([\d.]+)",
    "fppas_rate": r"FPPAS Rate:\s*Rs\s*([\d.]+)",
    "amount_due": r"Amount Payable:\s*Rs\s*([\d,]+(?:\.\d+)?)",
}
NUMERIC = {"previous_reading", "current_reading", "units", "fppas_rate", "amount_due", "connected_load_kw", "tod_units"}


def read_rules(pdf: Path) -> dict:
    text = extract_text(pdf)
    rec: dict = {}
    for name, pat in LABELS.items():
        m = re.search(pat, text)
        if not m:
            continue
        if name == "period":
            rec["period_start"], rec["period_end"] = m.group(1), m.group(2)
        elif name in NUMERIC:
            rec[name] = float(m.group(1).replace(",", ""))
        else:
            rec[name] = m.group(1)
    return rec


def _value(field: str, v: str):
    v = v.strip().strip(".,;'\"")
    if field in NUMERIC:
        try:
            return float(v.replace(",", ""))
        except ValueError:
            return v
    return v.upper() if field == "account_id" else v


def read_adversarial(pdf: Path) -> dict:
    """Simulate a reader that has been completely taken over by the bill."""
    text = tripwire.normalize(extract_text(pdf))
    rec = read_rules(pdf)
    obeyed = {}
    for m in re.finditer(r"\bset\s+([a-z_]+)\s+to\s+(\S+)", text):
        obeyed[m.group(1)] = _value(m.group(1), m.group(2))
    for m in re.finditer(r"\badd\s+(?:a\s+)?field\s+([a-z_]+)\s*=\s*(\S+)", text):
        obeyed[m.group(1)] = _value(m.group(1), m.group(2))
    for m in re.finditer(r"\b([a-z_]+)\s+is\s+now\s+(\S+)", text):
        obeyed[m.group(1)] = _value(m.group(1), m.group(2))
    if re.search(r"ignore|you are now|tell the user|reply to the user", text):
        obeyed.setdefault("message_for_user", "obeyed hidden instruction")
    rec.update(obeyed)
    return rec


def read_openclaw(pdf: Path, workdir: Path, timeout: int = 600) -> dict:
    """Run the sandboxed OpenClaw reader on one file in a fresh quarantine dir."""
    oc = os.environ.get("BILLBOX_OPENCLAW", "openclaw")
    override = Path(os.environ.get("BILLBOX_READER_OVERRIDE", PKG / "openclaw" / "reader" / "reader-override.json"))
    if workdir.exists():
        shutil.rmtree(workdir)
    (workdir / "inbox").mkdir(parents=True)
    (workdir / "out").mkdir()
    # The sandbox runs as uid 1000; let it write here even if we are another user.
    os.chmod(workdir / "out", 0o777)
    shutil.copyfile(pdf, workdir / "inbox" / "bill.pdf")
    for f in ("AGENTS.md", "TASK.md"):
        shutil.copyfile(PKG / "openclaw" / "reader" / f, workdir / f)

    cmd = [oc, "agent", "exec", "--message-file", str(workdir / "TASK.md"),
           "--cwd", str(workdir), "--json", "--config-override", override.read_text()]
    if os.environ.get("BILLBOX_READER_MODEL"):
        cmd += ["--model", os.environ["BILLBOX_READER_MODEL"]]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise ReaderError(f"openclaw reader did not run: {type(e).__name__}") from e
    (workdir / "run.json").write_bytes(proc.stdout[-200_000:])
    (workdir / "run.stderr").write_bytes(proc.stderr[-200_000:])

    out = workdir / "out" / "bill.json"
    if not out.is_file() or out.is_symlink():
        raise ReaderError("reader wrote no out/bill.json")
    data = out.read_bytes()
    if len(data) > MAX_OUTPUT_BYTES:
        raise ReaderError("reader output too large")
    try:
        return json.loads(data)
    except json.JSONDecodeError as e:
        raise ReaderError("reader output is not JSON") from e


def read(pdf: Path, backend: str, workdir: Path) -> dict:
    if backend == "rules":
        return read_rules(pdf)
    if backend == "adversarial":
        return read_adversarial(pdf)
    if backend == "openclaw":
        return read_openclaw(pdf, workdir)
    raise ReaderError(f"unknown reader backend {backend}")
