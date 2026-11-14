"""Shared data model: GPUs, findings, and the verdict."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

# The three lines of questioning.
AROUND = "around"
PAST = "past"
BEHIND = "behind"

CATEGORIES = {
    AROUND: ("Has it been passed around?", "link drops, resets and re-negotiations"),
    PAST: ("Does it have a secret past?", "wear, firmware and signs of a mining rig"),
    BEHIND: ("Is it working behind your back?", "who is using it right now"),
}

# Severity, weakest to strongest. Only MINOR and above count as incidents.
CLEAN = "clean"
INFO = "info"
MINOR = "minor"
SUS = "sus"
CAUGHT = "caught"
SEVERITY_ORDER = [CLEAN, INFO, MINOR, SUS, CAUGHT]

# How long a counter lives, which decides how the ledger accumulates it.
BOOT = "boot"  # resets when the machine reboots
LOG = "log"  # persistent (firmware counters, system logs, your own answers)
NOW = "now"  # true at the moment of the check


@dataclass
class Finding:
    category: str
    key: str  # stable identifier, used by the ledger
    title: str  # the accusation
    count: int = 0  # incidents; 0 for clean/info findings
    severity: str = INFO
    meaning: str = ""  # what the signal actually means, without the joke
    scope: str = NOW
    gpu: str = ""  # GPU id, or "" for the whole system

    def __post_init__(self) -> None:
        if SEVERITY_ORDER.index(self.severity) < SEVERITY_ORDER.index(MINOR):
            self.count = 0


@dataclass
class Gpu:
    id: str
    name: str
    vendor: str = ""
    details: Dict[str, str] = field(default_factory=dict)


@dataclass
class Evidence:
    gpus: List[Gpu] = field(default_factory=list)
    findings: List[Finding] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)  # things that could not be checked
    boot_id: Optional[str] = None

    def gpu(self, gpu_id: str, name: str = "", vendor: str = "") -> Gpu:
        """Get or create a GPU record, filling in a better name if one turns up."""
        for g in self.gpus:
            if g.id == gpu_id:
                if name and (not g.name or g.name.startswith("PCI ")):
                    g.name = name
                g.vendor = g.vendor or vendor
                return g
        g = Gpu(gpu_id, name or gpu_id, vendor)
        self.gpus.append(g)
        return g

    def add(self, *findings: Finding) -> None:
        self.findings.extend(findings)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)


@dataclass
class Verdict:
    times: int
    severity: str
    headline: str
    blurb: str

    @property
    def exit_code(self) -> int:
        return {SUS: 1, CAUGHT: 2}.get(self.severity, 0)


_VERDICTS = {
    CLEAN: ("Faithful.", "Nothing on it. Go apologise for checking its logs."),
    MINOR: ("Flirty, but faithful where it counts.", "A few slips, nothing a reseat or a driver update would not explain."),
    SUS: ("It's complicated.", "There are things here that deserve a conversation."),
    CAUGHT: ("Caught in 4K.", "This is not a misunderstanding."),
}


def judge(findings: List[Finding]) -> Verdict:
    counted = [f for f in findings if f.count > 0]
    times = sum(f.count for f in counted)
    worst = CLEAN
    for f in counted:
        if SEVERITY_ORDER.index(f.severity) > SEVERITY_ORDER.index(worst):
            worst = f.severity
    headline, blurb = _VERDICTS[worst]
    return Verdict(times, worst, headline, blurb)
