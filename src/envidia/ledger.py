"""The ledger: a running tally across runs and reboots.

Most hardware counters reset at boot, so "how many times" would otherwise
only ever mean "since you last restarted". The ledger keeps, per boot, the
highest value seen for each counter, and adds persistent counters on top.
"""

from __future__ import annotations

import json
import os
import platform
import time
from pathlib import Path
from typing import Dict, List, Optional

from .model import LOG, Finding


def default_path() -> Path:
    system = platform.system()
    if system == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    elif system == "Darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base / "envidia" / "ledger.json"


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        if isinstance(data, dict) and data.get("version") == 1:
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "since": time.strftime("%Y-%m-%d"), "boots": {}, "persistent": {}}


def record(data: dict, boot_id: Optional[str], findings: List[Finding]) -> dict:
    """Fold this run's counted findings into the ledger data (in place)."""
    boot: Dict[str, int] = data["boots"].setdefault(boot_id or "unknown", {})
    for f in findings:
        if f.count <= 0:
            continue
        key = f"{f.gpu}|{f.key}"
        table = data["persistent"] if f.scope == LOG else boot
        table[key] = max(table.get(key, 0), f.count)
    return data


def summary(data: dict) -> dict:
    total = sum(data["persistent"].values()) + sum(sum(b.values()) for b in data["boots"].values())
    return {"times": total, "since": data["since"], "boots": len(data["boots"])}


def update(path: Path, boot_id: Optional[str], findings: List[Finding]) -> Optional[dict]:
    """Record this run and return the lifetime summary; None if it cannot be saved."""
    data = record(load(path), boot_id, findings)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
        tmp.replace(path)
    except OSError:
        return None
    return summary(data)


def forgive(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except OSError:
        return False
