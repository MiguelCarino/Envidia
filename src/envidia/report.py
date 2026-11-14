"""Render the evidence as a terminal report or as JSON."""

from __future__ import annotations

import json
import textwrap
from dataclasses import asdict
from typing import List, Optional

from . import __version__
from .model import CATEGORIES, CAUGHT, CLEAN, INFO, MINOR, SEVERITY_ORDER, SUS, Evidence, Finding, Verdict

MARKS = {CLEAN: ("✓", "32"), INFO: ("·", "2"), MINOR: ("~", "33"), SUS: ("!", "35"), CAUGHT: ("✗", "31;1")}
VERDICT_COLOR = {CLEAN: "32;1", MINOR: "33;1", SUS: "35;1", CAUGHT: "31;1"}


class Paint:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text


def _times(n: int) -> str:
    return f"{n:,} time{'s' if n != 1 else ''}"


def _sorted(findings: List[Finding]) -> List[Finding]:
    return sorted(findings, key=lambda f: -SEVERITY_ORDER.index(f.severity))


def render(ev: Evidence, verdict: Verdict, lifetime: Optional[dict], color: bool = False, width: int = 88) -> str:
    paint = Paint(color)
    names = {g.id: g.name for g in ev.gpus}
    lines = [paint(f"envidia {__version__}", "1") + "  did your GPU have an affair?", ""]

    for g in ev.gpus:
        extra = ", ".join(f"{k} {v}" for k, v in g.details.items())
        lines.append(paint("SUSPECT  ", "2") + paint(g.name, "1") + (paint(f"  ({extra})", "2") if extra else ""))
    if not ev.gpus:
        lines.append(paint("SUSPECT  ", "2") + "none found")
    lines.append("")

    for number, (cat, (title, subtitle)) in enumerate(CATEGORIES.items(), 1):
        lines.append(paint(f"{number}. {title}", "1") + paint(f"  {subtitle}", "2"))
        found = _sorted([f for f in ev.findings if f.category == cat])
        if not found:
            lines.append(paint("   ? nothing this machine could tell us", "2"))
        for f in found:
            mark, code = MARKS[f.severity]
            who = f"[{names.get(f.gpu, f.gpu)}] " if f.gpu and len(ev.gpus) > 1 else ""
            tally = paint(f"  ×{f.count:,}", code) if f.count > 1 and f"{f.count:,}" not in f.title else ""
            lines.append(f"   {paint(mark, code)} {who}{f.title}{tally}")
            if f.meaning:
                for wrapped in textwrap.wrap(f.meaning, width - 5):
                    lines.append(paint(f"     {wrapped}", "2"))
        lines.append("")

    lines.append(paint("VERDICT  ", "2") + paint(verdict.headline, VERDICT_COLOR[verdict.severity]) + f" {verdict.blurb}")
    lines.append(f"         Cheated on you {paint(_times(verdict.times), '1')} as of this check.")
    if lifetime:
        boots = f"{lifetime['boots']} boot{'s' if lifetime['boots'] != 1 else ''}"
        lines.append(paint(f"         On the record: {_times(lifetime['times'])} since {lifetime['since']} ({boots} watched).", "2"))

    if ev.notes:
        lines.append("")
        lines.append(paint("Could not check:", "2"))
        for note in ev.notes:
            for i, wrapped in enumerate(textwrap.wrap(note, width - 4)):
                lines.append(paint(("  - " if i == 0 else "    ") + wrapped, "2"))
    return "\n".join(lines)


def to_json(ev: Evidence, verdict: Verdict, lifetime: Optional[dict]) -> str:
    return json.dumps({
        "version": __version__,
        "verdict": {"times": verdict.times, "severity": verdict.severity, "headline": verdict.headline},
        "lifetime": lifetime,
        "gpus": [asdict(g) for g in ev.gpus],
        "findings": [asdict(f) for f in ev.findings],
        "notes": ev.notes,
    }, indent=2)
