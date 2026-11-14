"""macOS: everything comes from the I/O Registry, no sudo needed.

`ioreg -c IOAccelerator` exposes, per GPU, a PerformanceStatistics dictionary
(utilisation, and on Apple silicon a `recoveryCount`), and one user-client
child per process holding the GPU, with accumulated GPU time in nanoseconds.
"""

from __future__ import annotations

import plistlib
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..model import AROUND, BEHIND, BOOT, CLEAN, INFO, LOG, PAST, SUS, Evidence, Finding
from ..procs import GpuProc, findings_for
from ..shell import run, run_bytes, run_full

_CREATOR = re.compile(r"pid (\d+), (.*)")
REPORT_DIRS = ("/Library/Logs/DiagnosticReports", "~/Library/Logs/DiagnosticReports")


def parse_ioreg(data: bytes) -> List[dict]:
    """Parse `ioreg -r -c IOAccelerator -l -a` output into accelerator dicts."""
    if not data.strip():
        return []
    parsed = plistlib.loads(data)
    return parsed if isinstance(parsed, list) else [parsed]


def snapshot() -> Optional[List[dict]]:
    data = run_bytes(["ioreg", "-r", "-w", "0", "-c", "IOAccelerator", "-l", "-a"])
    if data is None:
        return None
    try:
        return parse_ioreg(data)
    except Exception:
        return None


def gpu_time_by_pid(accel: dict) -> Dict[int, Tuple[str, int]]:
    """{pid: (name, accumulated GPU nanoseconds)} for every client of this GPU."""
    usage: Dict[int, Tuple[str, int]] = {}
    for child in accel.get("IORegistryEntryChildren", []):
        m = _CREATOR.match(str(child.get("IOUserClientCreator", "")))
        if not m:
            continue
        pid, name = int(m.group(1)), m.group(2)
        ns = sum(int(u.get("accumulatedGPUTime", 0)) for u in child.get("AppUsage", []) if isinstance(u, dict))
        usage[pid] = (name, usage.get(pid, (name, 0))[1] + ns)
    return usage


def model_name(accel: dict) -> str:
    model = accel.get("model", "")
    if isinstance(model, bytes):
        model = model.rstrip(b"\0").decode("utf-8", "replace")
    return str(model) or str(accel.get("IOClass", "GPU"))


def procs_between(before: dict, after: dict, seconds: float) -> List[GpuProc]:
    """Per-process GPU share from two snapshots of the same accelerator."""
    a, b = gpu_time_by_pid(before), gpu_time_by_pid(after)
    out = []
    for pid, (name, ns) in b.items():
        delta = ns - a.get(pid, (name, ns))[1]
        pct = max(0.0, delta / (seconds * 1e9) * 100) if seconds > 0 else None
        out.append(GpuProc(pid=pid, name=name, gpu_pct=pct))
    return out


def _ps(pids: List[int], column: str) -> Dict[int, str]:
    if not pids:
        return {}
    _, out, _ = run_full(["ps", "-o", f"pid=,{column}=", "-p", ",".join(map(str, pids))])
    table = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            table[int(parts[0])] = parts[1]
    return table


def idle_seconds() -> Optional[float]:
    """Seconds since the last keyboard/mouse input."""
    out = run(["ioreg", "-c", "IOHIDSystem", "-d", "4"])
    m = re.search(r'"HIDIdleTime" = (\d+)', out or "")
    return int(m.group(1)) / 1e9 if m else None


def restart_reports() -> List[Path]:
    """Crash reports macOS files when it has to restart the GPU."""
    found = []
    for d in REPORT_DIRS:
        root = Path(d).expanduser()
        try:
            found += [p for p in root.rglob("*") if re.search(r"gpu.?(restart|event)", p.name, re.IGNORECASE)]
        except OSError:
            pass
    return found


def findings_for_accel(accel: dict, gpu_id: str) -> List[Finding]:
    """Hardware-side findings from one accelerator's registry entry."""
    out = []
    stats = accel.get("PerformanceStatistics", {}) or {}
    recoveries = stats.get("recoveryCount")
    if recoveries is None:
        pass
    elif recoveries > 0:
        out.append(Finding(
            AROUND, "recoveries", f"Blacked out and had to be recovered {recoveries} time{'s' if recoveries != 1 else ''} this boot",
            count=int(recoveries), severity=SUS, scope=BOOT, gpu=gpu_id,
            meaning="The driver found the GPU hung and reset it. Usually a driver or app bug; repeated "
                    "recoveries under light load point at hardware.",
        ))
    else:
        out.append(Finding(AROUND, "recoveries", "No GPU recoveries this boot", severity=CLEAN, gpu=gpu_id,
                           meaning="The driver has not had to reset the GPU since startup."))
    return out


def collect(ev: Evidence, sample_seconds: float = 2.0) -> None:
    first = snapshot()
    if not first:
        ev.note("ioreg returned no IOAccelerator entries, so there was nothing to question.")
        return
    started = time.time()
    time.sleep(max(0.2, sample_seconds))
    second = snapshot() or first
    elapsed = time.time() - started

    boot = run(["sysctl", "-n", "kern.boottime"])
    m = re.search(r"sec = (\d+)", boot or "")
    ev.boot_id = m.group(1) if m else None

    by_id = {a.get("IORegistryEntryID"): a for a in first}
    idle = idle_seconds()

    for accel in second:
        gpu_id = f"ioreg:{accel.get('IORegistryEntryID', 0):x}"
        name = model_name(accel)
        apple = "apple" in name.lower()
        gpu = ev.gpu(gpu_id, name, "Apple" if apple else "")
        stats = accel.get("PerformanceStatistics", {}) or {}
        util = stats.get("Device Utilization %")
        if accel.get("gpu-core-count"):
            gpu.details["cores"] = str(accel["gpu-core-count"])
        if util is not None:
            gpu.details["busy"] = f"{util}%"

        ev.add(*findings_for_accel(accel, gpu_id))

        if apple:
            ev.add(Finding(PAST, "builtin", "Built into the chip: it has only ever been with this Mac", severity=CLEAN,
                           gpu=gpu_id, meaning="An integrated GPU has no VBIOS to reflash and cannot have been pulled "
                                               "from a mining rig. Its history is the Mac's history."))
        else:
            ev.add(Finding(PAST, "discrete", "A discrete card in a Mac: its past cannot be read from here", severity=INFO,
                           gpu=gpu_id, meaning="macOS does not expose VBIOS or PCIe error counters. Run with --inspect "
                                               "to go through the physical checks."))

        procs = procs_between(by_id.get(accel.get("IORegistryEntryID"), accel), accel, elapsed)
        pids = [p.pid for p in procs]
        exes, args = _ps(pids, "comm"), _ps(pids, "args")
        for p in procs:
            p.exe, p.cmdline = exes.get(p.pid, ""), args.get(p.pid, "")
            if p.exe:
                p.name = p.exe  # the registry truncates names to 16 characters
        ev.add(*findings_for(procs, gpu_id, window=elapsed))

        if util is not None and idle is not None and idle >= 60 and util >= 50:
            top = max(procs, key=lambda p: p.gpu_pct or 0, default=None)
            who = f", mostly for {Path(top.name).name}" if top and top.gpu_pct else ""
            ev.add(Finding(
                BEHIND, "busy-while-idle", f"{util}% busy while you have not touched the machine for {idle:.0f}s{who}",
                count=1, severity=SUS, gpu=gpu_id,
                meaning="Sustained GPU load with nobody at the keyboard. Legitimate for renders, exports, "
                        "local AI models and video playback; otherwise find out what it is doing.",
            ))

    reports = restart_reports()
    if reports:
        ev.add(Finding(
            AROUND, "restart-reports", f"macOS filed {len(reports)} GPU restart report{'s' if len(reports) != 1 else ''}",
            count=len(reports), severity=SUS, scope=LOG,
            meaning="Found in DiagnosticReports, newest: " + max(reports, key=lambda p: p.stat().st_mtime).name,
        ))
