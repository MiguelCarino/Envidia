"""Command line entry point."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__, ledger
from .model import CLEAN, INFO, Evidence, Finding, Verdict, judge
from .report import render, to_json


def gather(sample_seconds: float) -> Evidence:
    """Run every collector that applies to this machine."""
    ev = Evidence()
    system = platform.system()
    if system == "Darwin":
        from .collectors import macos
        macos.collect(ev, sample_seconds)
    elif system == "Linux":
        from .collectors import linux, nvidia
        answered = nvidia.collect(ev, sample_seconds, include_link=False)  # sysfs covers link width
        linux.collect(ev, sample_seconds, nvidia_answered=answered)
    elif system == "Windows":
        from .collectors import nvidia, windows
        nvidia.collect(ev, sample_seconds)
        windows.collect(ev)
    else:
        ev.note(f"{system} is not supported.")

    ev.findings = dedupe(ev.findings)
    return ev


def dedupe(findings: List[Finding]) -> List[Finding]:
    """Stop the same incident being counted twice by two different sources."""
    # A process can be reported by more than one source.
    seen, unique = set(), []
    for f in findings:
        if f.key.startswith(("proc:", "browser:")):
            if f.key in seen:
                continue
            seen.add(f.key)
        unique.append(f)
    # Every PCIe replay is also a correctable error in the kernel's AER counters.
    aer = {f.gpu for f in unique if f.key == "aer-correctable" and f.count}
    for f in unique:
        if f.key == "pcie-replays" and f.count and f.gpu in aer:
            f.severity, f.count = INFO, 0
            f.meaning += " Not added to the total: these are already in the kernel's PCIe error count."
    return unique


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="envidia",
        description="Find out whether your GPU has been cheating on you, and how many times.",
        epilog="Exit status: 0 faithful, 1 it's complicated, 2 caught.",
    )
    ap.add_argument("--stakeout", type=float, default=2.0, metavar="SECONDS",
                    help="how long to watch who uses the GPU (default 2; try 60 and keep your hands off)")
    ap.add_argument("--inspect", action="store_true", help="also walk through the physical signs of a mining past")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--no-ledger", action="store_true", help="do not read or update the running tally")
    ap.add_argument("--ledger", type=Path, default=None, metavar="PATH", help="where to keep the running tally")
    ap.add_argument("--forgive", action="store_true", help="wipe the running tally and exit")
    ap.add_argument("--no-color", action="store_true", help="plain output")
    ap.add_argument("--version", action="version", version=f"envidia {__version__}")
    args = ap.parse_args(argv)

    # A piped Windows console is not UTF-8; lose a check mark rather than crash on it.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    ledger_path = args.ledger or ledger.default_path()
    if args.forgive:
        print("Forgiven. The record is clean." if ledger.forgive(ledger_path) else "There was nothing on record.")
        return 0

    ev = gather(max(0.0, args.stakeout))
    if args.inspect:
        from .inspection import interview
        ev.add(*interview())

    verdict = judge(ev.findings)
    if not ev.gpus and not verdict.times:
        # "Faithful" would be a claim about a card nobody found
        verdict = Verdict(0, CLEAN, "Nobody to question.", "No GPU was found on this machine.")
    lifetime = None if args.no_ledger else ledger.update(ledger_path, ev.boot_id, ev.findings)

    if args.json:
        print(to_json(ev, verdict, lifetime))
    else:
        color = sys.stdout.isatty() and not args.no_color and "NO_COLOR" not in os.environ
        print(render(ev, verdict, lifetime, color=color, width=min(100, shutil.get_terminal_size().columns)))
    return verdict.exit_code


if __name__ == "__main__":
    sys.exit(main())
