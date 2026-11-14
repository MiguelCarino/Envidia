"""Thin subprocess helpers. A missing or failing tool is never fatal."""

from __future__ import annotations

import subprocess
from typing import List, Optional, Tuple


def run_full(cmd: List[str], timeout: float = 30) -> Tuple[Optional[int], str, str]:
    """Return (returncode, stdout, stderr); returncode is None if it could not run."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None, "", ""
    return (
        p.returncode,
        p.stdout.decode("utf-8", "replace"),
        p.stderr.decode("utf-8", "replace"),
    )


def run(cmd: List[str], timeout: float = 30) -> Optional[str]:
    """Return stdout, or None if the command is missing, failed or timed out."""
    rc, out, _ = run_full(cmd, timeout)
    return out if rc == 0 else None


def run_bytes(cmd: List[str], timeout: float = 30) -> Optional[bytes]:
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None
