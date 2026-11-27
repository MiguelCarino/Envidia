# Envidia

Find out whether your GPU has been cheating on you, and how many times.

It asks three questions, gathers what the machine will admit to, and gives you a
verdict and a number. Under each accusation it prints what the signal really
means, so the joke never costs you the diagnosis.

```
SUSPECT  NVIDIA GeForce RTX 3080  (link x1 gen 1, busy 99%, temp 78°C, fan 100%)

1. Has it been passed around?  link drops, resets and re-negotiations
   ✗ Disappeared on you 2 times (Xid 79)
     NVIDIA driver error, across every boot still in the journal: GPU has fallen off the bus.
   ! Made the motherboard repeat itself 1,482 times
     PCIe replay counter: packets that arrived corrupted and were re-sent. A handful is
     noise; a climbing number means a marginal link (riser, slot, seating, power).
   ! Only giving you x1 of an x16 connection
     x1 is what mining risers run at. ...

2. Does it have a secret past?  wear, firmware and signs of a mining rig
   · Says its VBIOS is 94.02.42.00.A9
     Cannot be verified offline. Look the version up at https://www.techpowerup.com/vgabios/ ...

3. Is it working behind your back?  who is using it right now
   ✗ t-rex (pid 4242) is a known crypto miner
     /tmp/.cache/t-rex — if you did not start this, kill it and find out how it got there.

VERDICT  Caught in 4K. This is not a misunderstanding.
         Cheated on you 1,490 times as of this check.
         On the record: 1,702 times since 2026-10-02 (9 boots watched).
```

(That sample is rendered from the test fixtures, not from a real card.)

The project site is [index.html](index.html) with its assets in `web/`, laid
out like butter.carino.systems: Carino gold on black, plus pink. It is static,
has no build step and fetches nothing; the fonts are local copies (SIL OFL,
see [web/fonts/OFL.txt](web/fonts/OFL.txt)).

Licensed under AGPL-3.0-or-later, see [COPYING](COPYING).

## By hand first

You do not need Envidia to ask the question. It only runs the system's own
tools, so every check can be typed as a command. For an NVIDIA card,
`nvidia-smi` answers nearly all of it:

```bash
echo "== Replays and retrains since boot =="
nvidia-smi -q | grep -iE "replays since reset|replay number rollovers" | sed -E 's/^ +//; s/ +:/:/'
echo "== Card, VBIOS, link width now, link width max =="
nvidia-smi --query-gpu=name,vbios_version,pcie.link.width.current,pcie.link.width.max --format=csv,noheader
echo "== Processes on the card: pid, load, name =="
nvidia-smi pmon -c 1 | awk '!/^#/ && $2 != "-" {print $2, $4 "%", $NF}'
echo "== Driver errors: $(journalctl -k --no-pager -g 'NVRM: Xid' 2>/dev/null | grep -c 'NVRM: Xid') Xid lines in the journal, newest last =="
journalctl -k --no-pager -g "NVRM: Xid" 2>/dev/null | grep "NVRM: Xid" | tail -n 3
r=$(nvidia-smi -q | awk -F: '/Replays Since Reset/ {s += $2} END {print s + 0}')
o=$(nvidia-smi -q | awk -F: '/Replay Number Rollovers/ {s += $2} END {print s + 0}')
w=$(nvidia-smi --query-gpu=pcie.link.width.current,pcie.link.width.max --format=csv,noheader | awk -F', ' '$1 + 0 < $2 + 0 {n++} END {print n + 0}')
x=$(journalctl -k --no-pager -g 'NVRM: Xid' 2>/dev/null | grep -c 'NVRM: Xid')
g=$(journalctl -k --no-pager -g 'NVRM: Xid' 2>/dev/null | grep -c '): 79,')
m=$(nvidia-smi pmon -c 1 | awk '!/^#/ {print $NF}' | grep -ciE '^(xmrig|t-?rex|nbminer|lolminer|gminer|phoenixminer|ethminer|teamredminer|bzminer|rigel|srbminer|nanominer|ccminer)')
n=$((r + o + w + x + m))
if [ $((m + g)) -gt 0 ]; then v="Caught in 4K."; elif [ $o -gt 0 ] || [ $r -ge 100 ]; then v="It's complicated."; elif [ $n -gt 0 ]; then v="Flirty, but faithful where it counts."; else v="Faithful."; fi
echo "== VERDICT: $v Cheated on you $n times (replays $r, retrains $o, narrow link $w, driver errors $x, miners $m) =="
```

Each line prints a label and only the lines that matter, and the last one is
the verdict:

```
== VERDICT: Caught in 4K. Cheated on you 1491 times (replays 1482, retrains 3, narrow link 1, driver errors 4, miners 1) ==
```

Replays are packets re-sent to the motherboard and a rollover is the link
retraining. A width below the maximum means fewer lanes than card and slot
support. `pmon` lists every process on the card. Xid 79 is the card falling off
the bus.

[docs/MANUAL.md](docs/MANUAL.md) has every command for NVIDIA, AMD, Intel,
integrated graphics, Apple silicon and Windows, and says which questions do not
apply to which GPU.

## Or let Envidia do it

Envidia runs those checks for you, keeps the count across reboots, compares the
processes with known miners and gives a verdict.

### Download

Each [release](https://github.com/MiguelCarino/Envidia/releases/latest) has one standalone file per system, with no Python and
nothing to install:

| System | File |
| --- | --- |
| Linux x86_64 / arm64 (glibc 2.35 or newer) | `envidia-0.1.0-linux-x86_64`, `envidia-0.1.0-linux-arm64` |
| macOS, Intel / Apple silicon | `envidia-0.1.0-macos-x86_64`, `envidia-0.1.0-macos-arm64` |
| Windows x64 / Arm | `envidia-0.1.0-windows-x86_64.exe`, `envidia-0.1.0-windows-arm64.exe` |

```bash
chmod +x envidia-0.1.0-linux-x86_64 && ./envidia-0.1.0-linux-x86_64
```

On a Mac, run `xattr -d com.apple.quarantine` on the file first (it is signed ad
hoc, not notarised). On Windows, run the `.exe` from PowerShell; it is not
code-signed, so SmartScreen may warn. Check the files against `SHA256SUMS-x86_64`
and `SHA256SUMS-arm64`.

The 0.1.0 files predate the support for system-chip GPUs (Raspberry Pi,
Snapdragon, Mali), where Envidia can only report driver hangs and processes
anyway; install from source for that.

### From source

No dependencies, Python 3.9+ and Git. This is the way to get the latest code.

```bash
pipx install git+https://github.com/MiguelCarino/Envidia
```

```bash
envidia
```

From a clone, `python3 -m pip install .` does the same.

Or without installing, from the repo root:

```bash
PYTHONPATH=src python3 -m envidia
```

| Option | What it does |
| --- | --- |
| `--stakeout SECONDS` | How long to watch who uses the GPU. Default 2. Try 60 and keep your hands off. |
| `--inspect` | Adds a yes/no walk through the physical signs of a mining past. |
| `--json` | Machine-readable output. |
| `--no-ledger` / `--ledger PATH` | Skip, or relocate, the running tally. |
| `--forgive` | Wipe the running tally. |

Exit status is `0` faithful, `1` it's complicated, `2` caught, so it can sit in a
cron job or a login script.

## What it actually checks

| Accusation | Real signal | Where it comes from |
| --- | --- | --- |
| Made the motherboard repeat itself | PCIe replay counter, AER correctable errors | `nvidia-smi -q -x`; amdgpu `pcie_replay_count`; Linux `/sys/bus/pci/devices/*/aer_dev_*` |
| Renegotiated the relationship | Replay rollovers (link retrain) | `nvidia-smi -q -x` |
| Walked out / dropped the conversation | PCIe fatal and non-fatal errors | Linux AER counters, for the card and every bridge above it |
| Only giving you x*N* of an x16 | Link trained below what both ends support | sysfs link width on Linux, `nvidia-smi` on Windows |
| Disappeared on you | NVIDIA Xid 79, "fallen off the bus" | Kernel log (`journalctl -k`, else `dmesg`) |
| Had to be reset / revived | amdgpu resets, i915 hangs, system-chip GPU hangs (msm, panfrost, v3d), Windows TDR event 4101, Apple `recoveryCount` | Kernel log; Windows System event log; macOS I/O Registry |
| Carries retired pages / remapped rows | VRAM that has degraded, stored on the card itself | `nvidia-smi -q -x` (workstation and datacenter cards) |
| Says its VBIOS is ... | Firmware version, for you to compare against stock | `nvidia-smi`; sysfs `vbios_version` for AMD |
| Is a known crypto miner | Process name, or a mining-pool address on its command line | Whoever holds the GPU right now |
| Running out of a temp directory | Executable in `/tmp`, `%TEMP%`, or deleted after launch | Same |
| Busy while you were away | High utilisation with no keyboard or mouse input for 60s+ | macOS only, for now |

Severity decides the verdict, the counts decide the number: `~` minor slips
keep it "faithful", `!` suspicious findings make it "complicated", and a `✗`
(a miner, a fatal link error, a card that fell off the bus) is "caught".

### The running tally

Most hardware counters reset when the machine reboots. The ledger keeps the
highest value seen per boot and adds them up, so "how many times" grows across
reboots instead of starting over, and re-running the check does not double
count. It only knows about boots during which you ran the tool. It lives at
`~/.local/state/envidia/ledger.json` (Linux),
`~/Library/Application Support/envidia/ledger.json` (macOS) or
`%LOCALAPPDATA%\envidia\ledger.json` (Windows). Nothing leaves the machine.

## What it cannot tell you

- **Mining leaves no flag.** Nothing in software proves a card was mined on.
  Retired pages, a reflashed VBIOS and an x1 link are circumstantial; `--inspect`
  asks about the physical evidence (oily thermal pads, heat-tinted PCB, swapped
  fans) and records your answers the same way.
- **VBIOS is reported, not verified.** The tool never goes online. Compare the
  version against TechPowerUp's VGA BIOS collection yourself.
- **A marginal PCIe link is not a history of owners.** Replays and AER errors
  mean signal trouble today: a riser, a tired slot, bad seating, weak power.
- **In-browser miners hide inside the browser process.** A browser pinning the
  GPU is flagged as worth a look; the browser's own task manager names the tab.
- **Unknown miners are unknown.** Detection is a name list plus command-line and
  path heuristics. A renamed miner started without arguments from a normal path
  shows up only as a busy process you do not recognise.

## Platform status

| Platform | What works | Tested on real hardware |
| --- | --- | --- |
| macOS, Apple silicon | Recoveries, restart reports, per-process GPU share, idle check | Yes (M2) |
| Linux, NVIDIA | Replays, AER, link width, Xid log, ECC and row remaps, processes | Yes (RTX 4090, Fedora) |
| Linux, AMD / Intel | AER, link width, replay count (AMD), reset and hang log, VBIOS (AMD), DRM fdinfo processes | No, fixtures only |
| Linux, system-chip GPUs (Raspberry Pi, Snapdragon, Mali) | Driver hangs and DRM fdinfo processes | No, fixtures only |
| Windows | TDR and driver events, WHEA PCIe errors, per-process GPU counters, `nvidia-smi` | No, fixtures only |

The NVIDIA XML fixture is reconstructed from the documented layout. If a real
card disagrees with it, `nvidia-smi -q -x` output in an issue is the fix.

## Building the executables

Build instructions: [BUILDING.md](BUILDING.md).

A `v*` tag builds them natively with PyInstaller, starts each one once and
attaches it, with a `.sha256` beside it, to the tag's release: Linux x86_64 and
macOS arm64 on our own machines (`.forgejo/workflows/release.yml`), and, once the
release is published to GitHub, Linux arm64, macOS Intel and both Windows files on
GitHub's (`.github/workflows/arm.yml` and `.github/workflows/x86.yml`). The tag must
be `v` plus the version in `pyproject.toml`. To try a release file on your own
machine:

```bash
gh release download v0.1.0 -p 'envidia-0.1.0-linux-x86_64*'
sha256sum -c envidia-0.1.0-linux-x86_64.sha256
chmod +x envidia-0.1.0-linux-x86_64
./envidia-0.1.0-linux-x86_64 --no-ledger --stakeout 2; echo "exit $?"
```

`--no-ledger` keeps the test out of your running tally. Exit 0, 1 or 2 is a
verdict; anything else is a crash. The Windows `.exe` also starts under Wine,
where the PowerShell checks are skipped.

To build one locally (for your own system only, PyInstaller cannot cross-build):

```bash
python3 -m venv .venv && .venv/bin/pip install --require-hashes --only-binary=:all: -r packaging/build-requirements.txt
.venv/bin/python -m PyInstaller --onefile --name envidia --paths src packaging/entry.py
dist/envidia --version
```

## Dependencies per platform

| | Run a release file | Run from source, test | Build the executable (PyInstaller 6.22) |
|---|---|---|---|
| **Linux** | glibc 2.35+, x86_64 or arm64 | Python 3.9+ | Python 3.9+ (the releases use 3.12), binutils (`objdump`) |
| **macOS** | nothing | Python 3.9+ | Python 3.9+; with Homebrew's Python the file runs only on that macOS or newer |
| **Windows** | Windows 10 or 11, x64; Windows 11 on Arm | Python 3.9+ | Python 3.9+ |

No Python packages at run time: the standard library only. What it reads, all optional (a missing tool
means fewer checks, never a crash): on Linux `nvidia-smi` (comes with NVIDIA's driver), `journalctl` or
`dmesg`, and `lspci` for the card's name; on macOS `ioreg`, `sysctl` and `ps`, built in; on Windows
Windows PowerShell, built in, and `nvidia-smi`.

```
# Fedora (on an Atomic desktop, inside a toolbox)
sudo dnf install python3 pipx git-core pciutils binutils
# Debian 12+ / Ubuntu 22.04+
sudo apt install python3 python3-venv pipx git pciutils binutils
```

On a Mac, with Homebrew only:

```
brew install python pipx git
```

On Windows:

```
winget install --id Python.Python.3.12
winget install --id Git.Git
```

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
```
