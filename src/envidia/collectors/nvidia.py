"""NVIDIA cards on Linux and Windows, via `nvidia-smi -q -x`.

The XML layout shifts between driver versions, so every field is looked up
by tag name anywhere under the <gpu> element and is allowed to be missing.
"""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

from ..model import AROUND, BOOT, CLEAN, INFO, LOG, MINOR, PAST, SUS, Evidence, Finding
from ..procs import GpuProc, describe, findings_for
from ..shell import run

VBIOS_DB = "https://www.techpowerup.com/vgabios/"


def _num(text: Optional[str]) -> Optional[int]:
    m = re.match(r"\s*(\d+)", text or "")
    return int(m.group(1)) if m else None


def _first(el: ET.Element, tag: str) -> Optional[str]:
    for hit in el.iter(tag):
        return (hit.text or "").strip()
    return None


def _ecc(gpu: ET.Element) -> Tuple[Optional[int], Optional[int]]:
    """(correctable, uncorrectable) lifetime ECC error totals, None if unsupported."""
    agg = None
    for ecc in gpu.iter("ecc_errors"):
        agg = ecc.find("aggregate")
        break
    if agg is None:
        return None, None
    corr = uncorr = None

    def walk(el: ET.Element, path: str) -> None:
        nonlocal corr, uncorr
        kids = list(el)
        if kids:
            has_total = any(k.tag == "total" for k in kids)
            for k in kids:
                if has_total and k.tag != "total" and not list(k):
                    continue  # the per-location breakdown is already in <total>
                walk(k, f"{path}/{k.tag}")
            return
        n = _num(el.text)
        if n is None:
            return
        if "uncorrect" in path or "double_bit" in path:
            uncorr = (uncorr or 0) + n
        elif "correct" in path or "single_bit" in path:
            corr = (corr or 0) + n

    walk(agg, "")
    return corr, uncorr


def parse_smi_xml(text: str) -> List[dict]:
    """Extract the fields we care about from `nvidia-smi -q -x` output."""
    root = ET.fromstring(text)
    gpus = []
    for g in root.iter("gpu"):
        fb = next(g.iter("fb_memory_usage"), None)
        corr, uncorr = _ecc(g)
        remapped: Dict[str, Optional[int]] = {}
        for rr in g.iter("remapped_rows"):
            for k in rr:
                remapped[k.tag] = _num(k.text)
        procs = []
        for p in g.iter("process_info"):
            pid = _num(_first(p, "pid"))
            if pid is not None:
                procs.append({
                    "pid": pid,
                    "kind": _first(p, "type") or "",
                    "name": _first(p, "process_name") or "",
                    "mem_mib": _num(_first(p, "used_memory")),
                })
        gpus.append({
            "bus_id": (g.get("id") or _first(g, "pci_bus_id") or "").lower(),
            "name": _first(g, "product_name") or "NVIDIA GPU",
            "vbios": _first(g, "vbios_version"),
            "replay": _num(_first(g, "replay_counter")),
            "rollover": _num(_first(g, "replay_rollover_counter")),
            "width_cur": _num(_first(g, "current_link_width")),
            "width_max": _num(_first(g, "max_link_width")),
            "gen_cur": _num(_first(g, "current_link_gen")),
            "gen_max": _num(_first(g, "max_link_gen")),
            "util": _num(_first(g, "gpu_util")),
            "temp": _num(_first(g, "gpu_temp")),
            "fan": _num(_first(g, "fan_speed")),
            "mem_used": _num(_first(fb, "used")) if fb is not None else None,
            "ecc_corr": corr,
            "ecc_uncorr": uncorr,
            "retired": sum(n for n in (_num(r.text) for r in g.iter("retired_count")) if n is not None),
            "remapped_corr": remapped.get("remapped_row_corr"),
            "remapped_unc": remapped.get("remapped_row_unc"),
            "procs": procs,
        })
    return gpus


def parse_pmon(text: str) -> Dict[int, float]:
    """{pid: GPU utilisation %} from `nvidia-smi pmon -c 1 -s u`."""
    util: Dict[int, float] = {}
    for line in text.splitlines():
        parts = line.split()
        if line.startswith("#") or len(parts) < 4 or not parts[1].isdigit():
            continue
        if parts[3].isdigit():
            util[int(parts[1])] = util.get(int(parts[1]), 0) + float(parts[3])
    return util


def gpu_id(bus_id: str) -> str:
    """nvidia-smi pads the PCI domain to 8 digits; sysfs uses 4."""
    return bus_id[-12:] if len(bus_id) >= 12 else bus_id


def link_width_finding(cur: Optional[int], maximum: Optional[int], gpu: str, where: str = "") -> Optional[Finding]:
    """A card that negotiated fewer PCIe lanes than both ends support."""
    if not cur or not maximum or cur >= maximum:
        return None
    riser = cur == 1
    return Finding(
        AROUND, f"link-width{where}", f"Only giving you x{cur} of an x{maximum} connection",
        count=1, severity=SUS if riser else MINOR, scope=BOOT, gpu=gpu,
        meaning=("x1 is what mining risers run at. " if riser else "")
        + "The PCIe link trained below what the card and slot support: wrong slot, lanes shared with an "
          "M.2 drive, a riser cable, or dirty or damaged contacts.",
    )


def findings_for_gpu(d: dict, gpu: str, include_link: bool = True) -> List[Finding]:
    out: List[Finding] = []

    # 1. Passed around: the PCIe link.
    replay, rollover = d.get("replay"), d.get("rollover")
    if replay is None:
        pass
    elif replay > 0:
        out.append(Finding(
            AROUND, "pcie-replays", f"Made the motherboard repeat itself {replay:,} time{'s' if replay != 1 else ''}",
            count=replay, severity=SUS if replay >= 100 else MINOR, scope=BOOT, gpu=gpu,
            meaning="PCIe replay counter: packets that arrived corrupted and were re-sent. A handful is "
                    "noise; a climbing number means a marginal link (riser, slot, seating, power).",
        ))
    else:
        out.append(Finding(AROUND, "pcie-replays", "Zero PCIe replays this boot", severity=CLEAN, gpu=gpu,
                           meaning="Every packet between card and motherboard arrived intact first time."))
    if rollover:
        out.append(Finding(
            AROUND, "pcie-rollovers", f"Renegotiated the relationship {rollover:,} time{'s' if rollover != 1 else ''}",
            count=rollover, severity=SUS, scope=BOOT, gpu=gpu,
            meaning="Replay rollovers: the same packet failed repeatedly and the link had to retrain. "
                    "This is the card and the slot losing each other and reconnecting.",
        ))
    if include_link:
        f = link_width_finding(d.get("width_cur"), d.get("width_max"), gpu)
        if f:
            out.append(f)

    # 2. Secret past: firmware and memory wear recorded on the card itself.
    if d.get("vbios"):
        out.append(Finding(
            PAST, "vbios", f"Says its VBIOS is {d['vbios']}", severity=INFO, gpu=gpu,
            meaning=f"Cannot be verified offline. Look the version up at {VBIOS_DB} for your exact card; "
                    "a version that is not listed for it suggests a reflash, which miners do to change "
                    "memory timings and power limits.",
        ))
    worn = [(d.get("retired"), "retired memory pages", "retired-pages"),
            (d.get("remapped_unc"), "rows remapped after uncorrectable errors", "remapped-unc"),
            (d.get("remapped_corr"), "rows remapped after correctable errors", "remapped-corr"),
            (d.get("ecc_uncorr"), "uncorrectable ECC errors over its lifetime", "ecc-uncorr")]
    for n, what, key in worn:
        if n:
            out.append(Finding(
                PAST, key, f"Carries {n:,} {what}", count=n, severity=SUS, scope=LOG, gpu=gpu,
                meaning="Stored in the card's own InfoROM, so it survives reboots and new owners. "
                        "This is VRAM that has degraded, consistent with a long, hot working life.",
            ))
    if d.get("ecc_corr"):
        out.append(Finding(
            PAST, "ecc-corr", f"Carries {d['ecc_corr']:,} corrected ECC errors over its lifetime",
            count=d["ecc_corr"], severity=MINOR, scope=LOG, gpu=gpu,
            meaning="Single-bit memory errors the card fixed on its own. Normal in small numbers on "
                    "workstation cards; consumer cards do not report this at all.",
        ))
    return out


def collect(ev: Evidence, sample_seconds: float = 2.0, include_link: bool = True) -> bool:
    """Returns True if nvidia-smi answered."""
    text = run(["nvidia-smi", "-q", "-x"])
    if not text:
        return False
    try:
        gpus = parse_smi_xml(text)
    except ET.ParseError:
        ev.note("nvidia-smi answered, but not with XML this tool could read.")
        return False

    # Keep watching for the rest of the window so short-lived processes show up.
    seen: Dict[str, Dict[int, dict]] = {d["bus_id"]: {p["pid"]: p for p in d["procs"]} for d in gpus}
    util: Dict[int, float] = {}
    deadline = time.time() + sample_seconds
    while True:
        for pid, pct in parse_pmon(run(["nvidia-smi", "pmon", "-c", "1", "-s", "u"]) or "").items():
            util[pid] = max(util.get(pid, 0), pct)
        if time.time() >= deadline:
            break
        time.sleep(1)
        try:
            for d in parse_smi_xml(run(["nvidia-smi", "-q", "-x"]) or "<x/>"):
                for p in d["procs"]:
                    seen.setdefault(d["bus_id"], {}).setdefault(p["pid"], p)
        except ET.ParseError:
            pass

    for d in gpus:
        gid = gpu_id(d["bus_id"])
        gpu = ev.gpu(gid, d["name"], "NVIDIA")
        if d.get("width_cur"):
            gpu.details["link"] = f"x{d['width_cur']} gen {d.get('gen_cur') or '?'}"
        for key, label, unit in (("util", "busy", "%"), ("temp", "temp", "°C"), ("fan", "fan", "%")):
            if d.get(key) is not None:
                gpu.details[label] = f"{d[key]}{unit}"
        ev.add(*findings_for_gpu(d, gid, include_link))

        procs = []
        for p in seen.get(d["bus_id"], {}).values():
            exe, cmdline = describe(p["pid"])
            procs.append(GpuProc(pid=p["pid"], name=p["name"], exe=exe, cmdline=cmdline, kind=p["kind"],
                                 gpu_pct=util.get(p["pid"]), mem_mib=p["mem_mib"]))
        ev.add(*findings_for(procs, gid, window=sample_seconds))
    return True
