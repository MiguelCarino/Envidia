"""Linux, any vendor: PCIe state from sysfs, driver drama from the kernel log,
and (for everything but NVIDIA) per-process usage from DRM fdinfo. GPUs that
are part of a system chip (Raspberry Pi, Snapdragon, Mali) are not PCIe
devices; they are found through their DRM render node instead.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..model import AROUND, BOOT, CAUGHT, CLEAN, INFO, LOG, MINOR, PAST, SUS, Evidence, Finding
from ..procs import GpuProc, describe, findings_for
from ..shell import run, run_full
from .nvidia import VBIOS_DB, link_width_finding

VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
_BDF = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$")

# NVIDIA Xid codes that point at hardware rather than at a misbehaving app.
XID_MEANING = {
    13: "graphics engine exception (usually an application or driver bug)",
    31: "GPU memory page fault (usually an application bug)",
    43: "an application crashed the GPU channel",
    45: "channel torn down after another error",
    48: "double-bit ECC error",
    62: "internal micro-controller halt",
    63: "memory page retired / row remapped",
    64: "page retirement or row remap failed",
    74: "NVLink error",
    79: "GPU has fallen off the bus",
    94: "contained ECC error",
    95: "uncontained ECC error",
    119: "GSP firmware timeout",
}
XID_HARDWARE = {48, 62, 63, 64, 74, 94, 95, 119}
XID_GONE = 79

# Hang messages of the system-chip drivers: msm (Adreno), panfrost (Mali), v3d (Raspberry Pi).
SOC_HANG = r"hangcheck detected gpu lockup|gpu sched timeout|Resetting GPU for hang"
LOG_PATTERN = (r"NVRM: Xid|fallen off the bus|amdgpu.*GPU reset|amdgpu.*ring .* timeout|i915.*GPU HANG|i915.*Resetting|"
               + SOC_HANG)
SOC_VENDORS = {"brcm": "Broadcom", "qcom": "Qualcomm", "arm": "Arm", "nvidia": "NVIDIA", "apple": "Apple",
               "rockchip": "Rockchip", "amlogic": "Amlogic", "mediatek": "MediaTek", "img": "Imagination"}


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return None


def _int(text: Optional[str]) -> Optional[int]:
    m = re.match(r"\s*(\d+)", text or "")
    return int(m.group(1)) if m else None


def parse_aer(text: Optional[str]) -> Dict[str, int]:
    """Parse an aer_dev_* file: one `Name count` pair per line."""
    counts = {}
    for line in (text or "").splitlines():
        parts = line.rsplit(None, 1)
        if len(parts) == 2 and parts[1].isdigit():
            counts[parts[0]] = int(parts[1])
    return counts


def pci_chain(dev: Path) -> List[Path]:
    """The device followed by every bridge between it and the root complex."""
    real = dev.resolve()
    return [real] + [p for p in real.parents if _BDF.match(p.name)]


def sysfs_gpus(sys_root: Path = Path("/sys")) -> List[dict]:
    gpus = []
    for dev in sorted((sys_root / "bus/pci/devices").glob("*")):
        if not (_read(dev / "class") or "").startswith("0x03"):
            continue  # not a display controller
        chain = pci_chain(dev)
        aer = {"correctable": {}, "nonfatal": {}, "fatal": {}}
        for hop in chain:
            for kind in aer:
                for name, n in parse_aer(_read(hop / f"aer_dev_{kind}")).items():
                    aer[kind][name] = aer[kind].get(name, 0) + n
        links = []
        for hop, parent in zip(chain, chain[1:] + [None]):
            cur, own_max = _int(_read(hop / "current_link_width")), _int(_read(hop / "max_link_width"))
            parent_max = _int(_read(parent / "max_link_width")) if parent else None
            if cur and own_max and parent is not None:
                links.append((hop.name, cur, min(own_max, parent_max) if parent_max else own_max))
        vendor_id = _read(dev / "vendor") or ""
        gpus.append({
            "bdf": dev.name,
            "vendor": VENDORS.get(vendor_id, vendor_id),
            "device_id": _read(dev / "device") or "",
            "has_aer": any((hop / "aer_dev_correctable").exists() for hop in chain),
            "aer": aer,
            "links": links,
            "speed": _read(dev / "current_link_speed"),
            "vbios": _read(dev / "vbios_version"),
            "replays": _int(_read(dev / "pcie_replay_count")),  # amdgpu only
            "busy": _int(_read(dev / "gpu_busy_percent")),
        })
    return gpus


def findings_for_pci(d: dict) -> List[Finding]:
    gpu, out = d["bdf"], []
    aer = d["aer"]
    cor = aer["correctable"].get("TOTAL_ERR_COR", 0)
    nonfatal = aer["nonfatal"].get("TOTAL_ERR_NONFATAL", 0)
    fatal = aer["fatal"].get("TOTAL_ERR_FATAL", 0)

    if not d["has_aer"]:
        pass
    elif cor:
        detail = ", ".join(f"{k} {v}" for k, v in aer["correctable"].items() if v and not k.startswith("TOTAL"))
        out.append(Finding(
            AROUND, "aer-correctable", f"Had {cor:,} awkward moment{'s' if cor != 1 else ''} with the motherboard",
            count=cor, severity=SUS if cor >= 100 else MINOR, scope=BOOT, gpu=gpu,
            meaning=f"PCIe correctable errors this boot ({detail}). Recovered automatically; a climbing "
                    "count means a marginal link (riser, slot, seating, power).",
        ))
    else:
        out.append(Finding(AROUND, "aer-correctable", "No PCIe link errors this boot", severity=CLEAN, gpu=gpu,
                           meaning="The kernel's AER counters for the card and its bridges are all zero."))
    replays = d.get("replays")
    if replays:
        out.append(Finding(
            AROUND, "pcie-replays", f"Made the motherboard repeat itself {replays:,} time{'s' if replays != 1 else ''}",
            count=replays, severity=SUS if replays >= 100 else MINOR, scope=BOOT, gpu=gpu,
            meaning="The driver's PCIe replay counter: packets that arrived corrupted and were re-sent. A handful "
                    "is noise; a climbing number means a marginal link (riser, slot, seating, power).",
        ))
    elif replays == 0 and not d["has_aer"]:
        out.append(Finding(AROUND, "pcie-replays", "Zero PCIe replays this boot", severity=CLEAN, gpu=gpu,
                           meaning="Every packet between card and motherboard arrived intact first time."))
    if nonfatal:
        out.append(Finding(
            AROUND, "aer-nonfatal", f"Dropped the conversation {nonfatal:,} time{'s' if nonfatal != 1 else ''}",
            count=nonfatal, severity=SUS, scope=BOOT, gpu=gpu,
            meaning="PCIe uncorrectable (non-fatal) errors: transactions were lost but the link survived.",
        ))
    if fatal:
        out.append(Finding(
            AROUND, "aer-fatal", f"Walked out {fatal:,} time{'s' if fatal != 1 else ''}",
            count=fatal, severity=CAUGHT, scope=BOOT, gpu=gpu,
            meaning="PCIe fatal errors: the link went down and had to be reset.",
        ))
    for hop, cur, expected in d["links"]:
        f = link_width_finding(cur, expected, gpu, where=f":{hop}")
        if f:
            out.append(f)
    if d.get("vbios") and d["vendor"] != "NVIDIA":
        out.append(Finding(
            PAST, "vbios", f"Says its VBIOS is {d['vbios']}", severity=INFO, gpu=gpu,
            meaning=f"Cannot be verified offline. Compare against the stock versions for your exact card "
                    f"at {VBIOS_DB}; a mismatch suggests a reflash.",
        ))
    return out


def soc_gpus(sys_root: Path = Path("/sys")) -> List[dict]:
    """GPUs that are not PCI devices: anything with a DRM render node whose
    parent is a platform device rather than a PCI address."""
    found: Dict[str, dict] = {}
    for node in sorted((sys_root / "class/drm").glob("renderD*")):
        try:
            dev = (node / "device").resolve()
        except OSError:
            continue
        if _BDF.match(dev.name) or not dev.is_dir():
            continue  # a PCI card: sysfs_gpus() has it
        uevent = dict(line.split("=", 1) for line in (_read(dev / "uevent") or "").splitlines() if "=" in line)
        compatible = uevent.get("OF_COMPATIBLE_0", "")
        found[dev.name] = {
            "id": dev.name,
            "driver": uevent.get("DRIVER", ""),
            "compatible": compatible,
            "vendor": SOC_VENDORS.get(compatible.split(",")[0], ""),
        }
    return list(found.values())


def findings_for_soc(d: dict) -> List[Finding]:
    return [
        Finding(AROUND, "soc", "Part of the system chip: there is no slot to lose touch with", severity=CLEAN, gpu=d["id"],
                meaning="Not a PCIe device, so there are no link counters to read. Driver hangs, if any, "
                        "are counted from the kernel log."),
        Finding(PAST, "builtin", "Built into the chip: it has only ever been with this board", severity=CLEAN, gpu=d["id"],
                meaning="An integrated GPU has no VBIOS to reflash and cannot have been pulled from a mining "
                        "rig. Its history is the board's history."),
    ]


def parse_kernel_log(text: str) -> Dict[str, object]:
    """Count the GPU-related lines that matter in kernel log text."""
    xids: Dict[int, int] = {}
    for m in re.finditer(r"NVRM: Xid \([^)]*\): (\d+)", text):
        xids[int(m.group(1))] = xids.get(int(m.group(1)), 0) + 1
    return {
        "xids": xids,
        "amd_resets": len(re.findall(r"amdgpu.*GPU reset begin", text)),
        "amd_timeouts": len(re.findall(r"amdgpu.*ring \S+ timeout", text)),
        "intel_hangs": len(re.findall(r"i915.*GPU HANG", text)),
        "soc_hangs": len(re.findall(SOC_HANG, text)),
    }


def findings_for_log(parsed: dict, scope: str, span: str) -> List[Finding]:
    out = []
    xids: Dict[int, int] = parsed["xids"]  # type: ignore[assignment]
    for code, n in sorted(xids.items()):
        what = XID_MEANING.get(code, "see NVIDIA's Xid table")
        if code == XID_GONE:
            title, sev = f"Disappeared on you {n:,} time{'s' if n != 1 else ''} (Xid 79)", CAUGHT
        elif code in XID_HARDWARE:
            title, sev = f"Had {n:,} hardware scare{'s' if n != 1 else ''} (Xid {code})", SUS
        else:
            title, sev = f"Made {n:,} scene{'s' if n != 1 else ''} (Xid {code})", MINOR
        out.append(Finding(AROUND, f"xid-{code}", title, count=n, severity=sev, scope=scope,
                           meaning=f"NVIDIA driver error, {span}: {what}."))
    for key, label, sev, why in (
        ("amd_resets", "had to be reset by the driver", SUS, "amdgpu logged a GPU reset after a hang"),
        ("amd_timeouts", "stopped answering the driver", MINOR, "amdgpu ring timeouts, each usually followed by a reset"),
        ("intel_hangs", "hung", SUS, "i915 logged a GPU hang"),
        ("soc_hangs", "locked up and had to be reset", SUS, "the system-chip GPU driver (msm, panfrost or v3d) logged a hang"),
    ):
        n = parsed[key]
        if n:
            out.append(Finding(AROUND, key, f"{label.capitalize()} {n:,} time{'s' if n != 1 else ''}",
                               count=n, severity=sev, scope=scope, meaning=f"{why}, {span}."))  # type: ignore[arg-type]
    return out


def kernel_log() -> Tuple[Optional[str], str, str]:
    """(text, ledger scope, human description of the period covered)."""
    rc, out, err = run_full(["journalctl", "-k", "--no-pager", "-o", "cat", "-g", LOG_PATTERN], timeout=60)
    if rc is not None and "pattern matching" not in err and "not supported" not in err and (rc == 0 or not err.strip()):
        return out, LOG, "across every boot still in the journal"
    out = run(["dmesg"])
    if out is not None:
        return out, BOOT, "this boot"
    return None, BOOT, ""


def drm_engine_ns(proc_root: Path = Path("/proc")) -> Dict[int, int]:
    """{pid: total GPU engine nanoseconds} from DRM fdinfo (amdgpu, i915, xe)."""
    usage: Dict[int, int] = {}
    for fdinfo in proc_root.glob("[0-9]*/fdinfo"):
        clients: Dict[str, int] = {}
        try:
            entries = list(fdinfo.iterdir())
        except OSError:
            continue
        for entry in entries:
            text = _read(entry) or ""
            m = re.search(r"^drm-client-id:\s*(\d+)", text, re.MULTILINE)
            if m:
                ns = sum(int(x) for x in re.findall(r"^drm-engine-\w+:\s*(\d+) ns", text, re.MULTILINE))
                clients[m.group(1)] = ns  # several fds can share one client
        if clients:
            usage[int(fdinfo.parent.name)] = sum(clients.values())
    return usage


def collect(ev: Evidence, sample_seconds: float = 2.0, nvidia_answered: bool = False) -> None:
    ev.boot_id = _read(Path("/proc/sys/kernel/random/boot_id"))
    gpus = sysfs_gpus()
    socs = soc_gpus()
    if not gpus and not socs and not nvidia_answered:
        ev.note("No GPU found: nothing under /sys/bus/pci/devices is a display controller, and no DRM render node exists.")
    for d in socs:
        name = " ".join(x for x in (d["compatible"] or d["id"], f"({d['driver']})" if d["driver"] else "") if x)
        ev.gpu(d["id"], name, d["vendor"])
        ev.add(*findings_for_soc(d))
    for d in gpus:
        name = f"PCI {d['vendor']} {d['device_id']}"
        lspci = run(["lspci", "-s", d["bdf"]])
        if lspci and ": " in lspci:
            name = lspci.split(": ", 1)[1].strip()
        gpu = ev.gpu(d["bdf"], name, d["vendor"])
        if d["speed"]:
            gpu.details.setdefault("speed", d["speed"])
        if d["busy"] is not None:
            gpu.details.setdefault("busy", f"{d['busy']}%")
        if not d["has_aer"]:
            ev.note(f"{d['bdf']}: the kernel exposes no AER counters (integrated GPU, or AER disabled in firmware).")
        ev.add(*findings_for_pci(d))

    text, scope, span = kernel_log()
    if text is None:
        ev.note("Could not read the kernel log (try running as root); driver resets and Xid errors were not counted.")
    else:
        found = findings_for_log(parse_kernel_log(text), scope, span)
        ev.add(*(found or [Finding(AROUND, "kernel-log", f"No GPU driver errors in the kernel log, {span}",
                                   severity=CLEAN,
                                   meaning="No NVIDIA Xid, amdgpu reset, i915 hang or system-chip GPU hang messages.")]))

    # nvidia-smi already listed processes for NVIDIA cards; fdinfo covers the rest.
    if socs or any(d["vendor"] != "NVIDIA" for d in gpus):
        before, started = drm_engine_ns(), time.time()
        time.sleep(max(0.2, sample_seconds))
        after, elapsed = drm_engine_ns(), time.time() - started
        procs = []
        for pid, ns in after.items():
            exe, cmdline = describe(pid)
            pct = max(0.0, (ns - before.get(pid, ns)) / (elapsed * 1e9) * 100)
            procs.append(GpuProc(pid=pid, name=exe or cmdline.split(" ")[0], exe=exe, cmdline=cmdline, gpu_pct=pct))
        ev.add(*findings_for(procs, "", window=elapsed))
        ev.note("Per-process GPU usage through DRM only covers processes you are allowed to inspect; run as root to see all of them.")
