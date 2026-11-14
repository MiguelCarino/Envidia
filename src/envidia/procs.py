"""Who is the GPU seeing? Shared logic for judging processes that hold it."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .model import BEHIND, CAUGHT, INFO, NOW, SUS, Finding

# Executable names of well-known GPU/CPU miners (matched on the basename,
# case-insensitive, without ".exe"). "miner" on its own is GMiner's binary.
MINER_NAMES = re.compile(
    r"^("
    r"xmrig.*|xmr-stak.*|t-?rex|nbminer.*|lolminer|gminer|miner|phoenixminer|"
    r"ethminer|ethdcrminer64|teamredminer|bzminer|rigel|srbminer.*|nanominer|"
    r"kawpowminer|cgminer|bfgminer|ccminer.*|bminer|claymore.*|excavator|"
    r"nicehash.*|miniz|wildrig.*|onezerominer|cpuminer.*|minerd|cryptodredge|"
    r"nheqminer|z-enemy|kryptex.*|minergate.*|easyminer|awesomeminer.*"
    r")$",
    re.IGNORECASE,
)

# Things that only show up on a miner's command line.
POOL_HINTS = re.compile(
    r"stratum\d?(\+(tcp|ssl|tls))?://|--donate-level|nicehash\.com|ethermine\.org|"
    r"2miners\.com|nanopool\.org|f2pool\.com|herominers\.com|unmineable\.com|"
    r"supportxmr\.com|minexmr\.com",
    re.IGNORECASE,
)

TEMP_DIRS = ("/tmp/", "/var/tmp/", "/dev/shm/", "/private/tmp/", "\\appdata\\local\\temp\\", "\\windows\\temp\\")

BROWSERS = re.compile(r"chrome|chromium|firefox|msedge|brave|opera|vivaldi|safari|webkit", re.IGNORECASE)


@dataclass
class GpuProc:
    pid: int
    name: str
    cmdline: str = ""
    exe: str = ""
    gpu_pct: Optional[float] = None
    mem_mib: Optional[float] = None
    kind: str = ""  # "C" compute / "G" graphics, where the driver says


def basename(path: str) -> str:
    base = re.split(r"[\\/]", path.strip())[-1]
    return re.sub(r"\.exe$", "", base, flags=re.IGNORECASE)


def describe(pid: int) -> Tuple[str, str]:
    """(exe, cmdline) for a pid on Linux; empty strings where unreadable."""
    exe = cmdline = ""
    try:
        exe = os.readlink(f"/proc/{pid}/exe")
    except OSError:
        pass
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            cmdline = fh.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except OSError:
        pass
    return exe, cmdline


def suspicion(p: GpuProc) -> Optional[Tuple[str, str]]:
    """Return (severity, reason) if this process looks like it should not be here."""
    for candidate in (p.exe, p.name, p.cmdline.split(" ")[0] if p.cmdline else ""):
        if candidate and MINER_NAMES.match(basename(candidate)):
            return CAUGHT, "is a known crypto miner"
    if p.cmdline and POOL_HINTS.search(p.cmdline):
        return CAUGHT, "was started with a mining-pool address"
    exe = p.exe.lower()
    if exe.endswith(" (deleted)"):
        return SUS, "is running from a binary that has since been deleted"
    if any(t in exe for t in TEMP_DIRS):
        return SUS, "is running out of a temp directory"
    return None


def _label(p: GpuProc) -> str:
    bits = []
    if p.gpu_pct is not None:
        bits.append(f"{p.gpu_pct:.0f}%")
    if p.mem_mib:
        bits.append(f"{p.mem_mib:.0f} MiB")
    name = basename(p.name) or f"pid {p.pid}"
    return f"{name} ({', '.join(bits)})" if bits else name


def findings_for(procs: List[GpuProc], gpu: str = "", window: Optional[float] = None) -> List[Finding]:
    """Turn the list of processes holding a GPU into findings."""
    if not procs:
        return [Finding(BEHIND, "procs", "Not seeing anyone right now", severity="clean", gpu=gpu,
                        meaning="No process has the GPU open.")]

    ranked = sorted(procs, key=lambda p: (p.gpu_pct or 0, p.mem_mib or 0), reverse=True)
    active = [p for p in ranked if (p.gpu_pct or 0) >= 0.5 or p.mem_mib]
    shown = (active or ranked)[:6]
    over = f" over {window:.0f}s" if window else ""
    measured = any(p.gpu_pct is not None for p in procs)
    busy = f" ({sum(1 for p in procs if (p.gpu_pct or 0) >= 0.5)} actually busy)" if measured else ""
    out = [Finding(
        BEHIND, "procs", f"Seeing {len(procs)} process{'es' if len(procs) != 1 else ''} right now{busy}",
        severity=INFO, gpu=gpu,
        meaning=f"Busiest{over}: " + ", ".join(_label(p) for p in shown) + ". Being used is not cheating; "
                "anything you do not recognise in this list is worth a look.",
    )]

    for p in ranked:
        verdict = suspicion(p)
        if verdict:
            sev, reason = verdict
            name = basename(p.name) or basename(p.exe)
            where = p.exe or p.cmdline or p.name
            out.append(Finding(
                BEHIND, f"proc:{name.lower()}:{p.pid}", f"{name} (pid {p.pid}) {reason}",
                count=1, severity=sev, scope=NOW, gpu=gpu,
                meaning=f"{where[:160]} — if you did not start this, kill it and find out how it got there.",
            ))
        elif BROWSERS.search(basename(p.name)) and (p.gpu_pct or 0) >= 60:
            out.append(Finding(
                BEHIND, f"browser:{p.pid}", f"{basename(p.name)} is working the GPU hard ({p.gpu_pct:.0f}%)",
                severity=INFO, gpu=gpu,
                meaning="Fine if you are watching video or running WebGL. If not, a tab may be mining; "
                        "the browser's own task manager shows which one.",
            ))
    return out
