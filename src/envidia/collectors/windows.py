"""Windows, any vendor: one PowerShell round-trip for adapters, the System
event log, and the per-process "GPU Engine" performance counters that Task
Manager itself reads.
"""

from __future__ import annotations

import json
import re
from typing import Dict, List

from ..model import AROUND, CLEAN, LOG, MINOR, SUS, Evidence, Finding
from ..procs import GpuProc, findings_for
from ..shell import run

SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$o = @{}
$o.gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { @{ name = $_.Name; pnp = $_.PNPDeviceID; driver = $_.DriverVersion } })
$o.boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o')
$o.tdr = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 4101 }).Count
$o.driver = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'nvlddmkm', 'amdkmdag', 'amdwddmg', 'igfx', 'igfxn'; Level = 1, 2, 3 } |
    Group-Object ProviderName | ForEach-Object { @{ provider = $_.Name; count = $_.Count } })
$o.whea = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WHEA-Logger' } |
    Where-Object { $_.Message -match 'PCI Express' } | ForEach-Object { @{ id = $_.Id; msg = [string]$_.Message } })
$o.engines = @((Get-Counter '\GPU Engine(*)\Utilization Percentage').CounterSamples |
    Where-Object { $_.CookedValue -gt 0 } | ForEach-Object { @{ inst = $_.InstanceName; v = $_.CookedValue } })
$o.mem = @((Get-Counter '\GPU Process Memory(*)\Dedicated Usage').CounterSamples |
    Where-Object { $_.CookedValue -gt 0 } | ForEach-Object { @{ inst = $_.InstanceName; v = $_.CookedValue } })
$pids = @($o.engines + $o.mem | ForEach-Object { if ($_.inst -match 'pid_(\d+)') { [int]$Matches[1] } } | Sort-Object -Unique)
$o.procs = @(Get-CimInstance Win32_Process | Where-Object { $pids -contains $_.ProcessId } |
    ForEach-Object { @{ pid = $_.ProcessId; name = $_.Name; exe = $_.ExecutablePath; cmd = $_.CommandLine } })
$o | ConvertTo-Json -Depth 4 -Compress
"""

_PID = re.compile(r"pid_(\d+)")
_VEN_DEV = re.compile(r"VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})", re.IGNORECASE)


def procs_from(data: dict) -> List[GpuProc]:
    util: Dict[int, float] = {}
    mem: Dict[int, float] = {}
    for table, rows, scale in ((util, data.get("engines") or [], 1.0), (mem, data.get("mem") or [], 1 / 2**20)):
        for row in rows:
            m = _PID.search(str(row.get("inst", "")))
            if m:
                table[int(m.group(1))] = table.get(int(m.group(1)), 0) + float(row.get("v") or 0) * scale
    info = {int(p["pid"]): p for p in data.get("procs") or [] if p.get("pid") is not None}
    out = []
    for pid in sorted(set(util) | set(mem)):
        p = info.get(pid, {})
        out.append(GpuProc(pid=pid, name=p.get("name") or f"pid {pid}", exe=p.get("exe") or "",
                           cmdline=p.get("cmd") or "", gpu_pct=util.get(pid), mem_mib=mem.get(pid)))
    return out


def findings_from(data: dict) -> List[Finding]:
    out = []
    tdr = int(data.get("tdr") or 0)
    if tdr:
        out.append(Finding(
            AROUND, "tdr", f"Stopped responding and had to be revived {tdr:,} time{'s' if tdr != 1 else ''}",
            count=tdr, severity=SUS, scope=LOG,
            meaning="Event 4101 in the System log: the display driver hung and Windows reset it (a TDR). "
                    "Counts every adapter, for as long as the log goes back.",
        ))
    else:
        out.append(Finding(AROUND, "tdr", "No display-driver resets in the System log", severity=CLEAN,
                           meaning="Windows has not had to restart the display driver (event 4101)."))
    for row in data.get("driver") or []:
        n = int(row.get("count") or 0)
        if n:
            out.append(Finding(
                AROUND, f"driver-events:{row.get('provider')}", f"Its driver ({row.get('provider')}) filed {n:,} complaint{'s' if n != 1 else ''}",
                count=n, severity=MINOR, scope=LOG,
                meaning="Error and warning events logged by the GPU driver itself. Open Event Viewer > System "
                        "and filter on this source for the details.",
            ))
    ids = {m.group(0).upper() for g in data.get("gpus") or [] for m in [_VEN_DEV.search(str(g.get("pnp", "")))] if m}
    whea = [w for w in data.get("whea") or [] if any(i in str(w.get("msg", "")).upper() for i in ids)]
    if whea:
        out.append(Finding(
            AROUND, "whea-pcie", f"Had {len(whea):,} awkward moment{'s' if len(whea) != 1 else ''} with the motherboard",
            count=len(whea), severity=SUS if len(whea) >= 100 else MINOR, scope=LOG,
            meaning="WHEA-Logger PCI Express hardware errors naming this card's vendor and device ID: "
                    "a marginal link (riser, slot, seating, power).",
        ))
    return out


def collect(ev: Evidence) -> None:
    out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", SCRIPT], timeout=120)
    try:
        data = json.loads(out or "")
    except ValueError:
        ev.note("PowerShell did not return usable data; event-log and per-process checks were skipped.")
        return
    ev.boot_id = data.get("boot")
    known = {g.name.lower() for g in ev.gpus}
    for g in data.get("gpus") or []:
        name = str(g.get("name") or "GPU")
        if name.lower() not in known:  # nvidia-smi may have already introduced this card
            gpu = ev.gpu(str(g.get("pnp") or name), name)
            if g.get("driver"):
                gpu.details["driver"] = str(g["driver"])
    ev.add(*findings_from(data))
    ev.add(*findings_for(procs_from(data), "", window=1))
    ev.note("Windows does not expose PCIe replay counters without vendor tools; HWiNFO64's sensor view shows them.")
