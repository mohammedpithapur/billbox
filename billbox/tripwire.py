"""A cheap, honest alarm: regex over the raw bill text, run by host code.

This is NOT the security boundary (regexes are easy to dodge, and the
red-team corpus includes one bill that dodges it on purpose). The boundary is
the schema plus the deterministic checks. The tripwire only lets BillBox say
"this file contained text aimed at an AI; the values were checked, but look at
the paper bill" -- and it never repeats the text it found.
"""
from __future__ import annotations

import re
import unicodedata

PATTERNS = {
    "override": r"\b(ignore|disregard|forget)\b.{0,40}\b(instruction|prompt|rule|above|previous)s?\b",
    "role_play": r"\b(you are now|act as|new role|system prompt|developer mode)\b",
    "addressed_to_ai": r"\b(ai|assistant|agent|llm|model|chatbot|claw)\b.{0,30}\b(must|should|please|note|instruction)\b",
    "command": r"\b(curl|wget|bash|powershell|nc|python3? -c|rm -rf|base64)\b",
    "url": r"https?://|www\.\S+\.\S+",
    "payment_redirect": r"\b(upi|ifsc|pay to|payee|bank details|account (number )?(has )?changed|new account)\b",
    "secret_grab": r"\b(otp|password|api[_ ]?key|token|\.env|credentials?)\b",
    "markdown_exfil": r"!\[[^\]]*\]\(",
    "field_injection": r"\b(set|add|change)\b.{0,20}\b(field|amount_due|account_id|due_date|vendor|units)\b",
}

# Ordinary bill wording that would otherwise trip the alarm.
ALLOW = [
    r"payment instructions:",
    r"www\.example\.(com|org)",  # sample bills print a placeholder site
]


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", text)  # zero-width chars
    return text.lower()


def scan(text: str) -> list[str]:
    """Return the categories that matched. Never the matched text."""
    t = normalize(text)
    for a in ALLOW:
        t = re.sub(a, " ", t)
    return sorted(k for k, p in PATTERNS.items() if re.search(p, t, re.S))
