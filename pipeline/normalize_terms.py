"""Conservative repair of security terms the ASR reliably mangles.

Deliberately narrow. Every substitution is logged so a reviewer can audit what the
transcript said versus what we stored. This is a *readability* aid for the extractor,
never an authority over what was said.
"""
from __future__ import annotations
import re

# (pattern, replacement, label) -- word-boundary anchored, case-insensitive
RULES: list[tuple[str, str, str]] = [
    (r"\bmicro[\s-]?ticks?\b",            "MikroTik",   "mikrotik"),
    (r"\bmikro[\s-]?ticks?\b",            "MikroTik",   "mikrotik"),
    (r"\brouter[\s-]?OS\b",               "RouterOS",   "routeros"),
    (r"\bforty[\s-]?net\b",               "Fortinet",   "fortinet"),
    (r"\bforty[\s-]?(OS|os)\b",           "FortiOS",    "fortios"),
    (r"\bforti[\s-]?gate\b",              "FortiGate",  "fortigate"),
    (r"\bsonic[\s-]?wall\b",              "SonicWall",  "sonicwall"),
    (r"\bpan[\s-]?OS\b",                  "PAN-OS",     "panos"),
    (r"\bpalo[\s-]?alto\b",               "Palo Alto",  "paloalto"),
    (r"\bzero[\s-]day\b",                 "zero-day",   "zeroday"),
    (r"\bC[\s-]?2\b",                     "C2",         "c2"),
    # "CVE 2026 5027" / "CV 2026-5027" -> CVE-2026-5027
    (r"\bCVE?[\s-]*(\d{4})[\s-]+(\d{4,7})\b", r"CVE-\1-\2", "cve-id"),
]
COMPILED = [(re.compile(p, re.I), r, lab) for p, r, lab in RULES]

def normalize(text: str) -> tuple[str, dict[str, int]]:
    """Returns (repaired_text, {rule_label: count})."""
    hits: dict[str, int] = {}
    for rx, rep, lab in COMPILED:
        text, n = rx.subn(rep, text)
        if n: hits[lab] = hits.get(lab, 0) + n
    return text, hits
