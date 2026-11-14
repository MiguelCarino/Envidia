# Doing it by hand

Envidia does not need to be built, and for most cards it does not need to be
installed either. It is a pure Python script that runs the system's own tools
and reads the system's own files. The standalone executables only save you
installing Python.

This page is every check as a command you can type. What Envidia adds on top is
remembering the counters across reboots (most reset at boot), matching the
process list against known miners, and printing one verdict.

Each command prints a label and filters the tool's output down to the lines
that matter, and the main block for each GPU ends with a verdict and a count,
so it can be pasted whole and read at a glance.

Where the commands come from: the NVIDIA ones follow NVIDIA's `nvidia-smi`
documentation and the AMD and kernel ones follow the Linux kernel's. This
project has run only the macOS commands on real hardware (an Apple M2); the
filters on the others were tried against sample output, not a card.

- [NVIDIA](#nvidia): everything, with `nvidia-smi` and the system log
- [AMD Radeon cards](#amd-radeon-cards-linux)
- [Intel Arc cards](#intel-arc-cards-linux)
- [Integrated graphics and APUs](#integrated-graphics-and-apus)
- [Apple silicon](#apple-silicon)
- [Windows, any GPU](#windows-any-gpu)
- [Arm boards and laptops](#arm-boards-and-laptops)
- [The verdict](#the-verdict)
- [Summary](#summary)

## NVIDIA

`nvidia-smi` comes with the driver on Linux and Windows. It answers almost
everything; the two things it does not hold are the kernel's own PCIe error
counters and the driver's error log.

**All of it at once**, on Linux:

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
It prints something like this:

```
== Replays and retrains since boot ==
Replays Since Reset: 1482
Replay Number Rollovers: 3
== Card, VBIOS, link width now, link width max ==
NVIDIA GeForce RTX 3080, 94.02.42.00.A9, 1, 16
== Processes on the card: pid, load, name ==
1201 1% Xorg
4242 98% t-rex
== Driver errors: 4 Xid lines in the journal, newest last ==
NVRM: Xid (PCI:0000:01:00): 79, pid='<unknown>', name=<unknown>, GPU has fallen off the bus.
== VERDICT: Caught in 4K. Cheated on you 1491 times (replays 1482, retrains 3, narrow link 1, driver errors 4, miners 1) ==
```

The lines after the driver errors work out [the verdict](#the-verdict). The
same checks one at a time, with what each means:

### 1. Has it been passed around?

**Replays and retrains.**

```bash
echo "== Replays and retrains since boot =="
nvidia-smi -q | grep -iE "replays since reset|replay number rollovers" | sed -E 's/^ +//; s/ +:/:/'
```
- `Replays Since Reset` is the number of packets that arrived corrupted and
  were re-sent. A handful is noise. A number that keeps climbing is a marginal
  link: riser, slot, seating or power.
- `Replay Number Rollovers` counts the times the same packet failed four times
  in a row, which makes the link retrain. This is the card and the slot losing
  each other. Anything above zero deserves attention.

Both reset when the machine reboots or the driver reloads.

**Link width.**

```bash
echo "== Card, link width now, link width max =="
nvidia-smi --query-gpu=name,pcie.link.width.current,pcie.link.width.max --format=csv,noheader
```
A current width below the maximum means fewer lanes than the card and slot
support. x1 is what mining risers run at. The link generation is left out on
purpose: cards drop it at idle to save power and raise it under load.

**The kernel's PCIe error counters (Linux).** The first line turns the card's
address into its folder under `/sys`; the last keeps only the totals:

```bash
d=/sys/bus/pci/devices/$(nvidia-smi --query-gpu=pci.bus_id --format=csv,noheader | head -n 1 | cut -c5- | tr 'A-F' 'a-f')
echo "== Kernel PCIe error totals for ${d##*/} =="
grep -h TOTAL $d/aer_dev_correctable $d/aer_dev_nonfatal $d/aer_dev_fatal 2>/dev/null || echo "not reported: AER is off in the firmware"
```
`TOTAL_ERR_COR` is recovered errors (the replays are among them),
`TOTAL_ERR_NONFATAL` is lost transactions, `TOTAL_ERR_FATAL` is the link going
down.

**Driver errors (Linux).** Every NVIDIA driver error is an "Xid" line in the
kernel log. This counts them across every boot still in the journal and shows
the last three:

```bash
echo "== Driver errors: $(journalctl -k --no-pager -g 'NVRM: Xid' 2>/dev/null | grep -c 'NVRM: Xid') Xid lines in the journal, newest last =="
journalctl -k --no-pager -g "NVRM: Xid" 2>/dev/null | grep "NVRM: Xid" | tail -n 3
```
Without a journal, `sudo dmesg | grep "NVRM: Xid"` covers the current boot.
Xid 79 is "GPU has fallen off the bus": the card vanished. 48, 63, 64, 94 and
95 are memory errors. 13, 31 and 43 are usually an application's fault.

### 2. Does it have a secret past?

**VBIOS.** Print it, then compare it by eye with the stock versions listed for
your exact card in [TechPowerUp's VGA BIOS collection](https://www.techpowerup.com/vgabios/):

```bash
echo "== Card and VBIOS =="
nvidia-smi --query-gpu=name,vbios_version --format=csv,noheader
```
**Worn memory.** Stored on the card itself, so it survives reboots and owners.
Consumer cards mostly report `N/A`; workstation and datacenter cards answer.
The filter drops the report's header:

```bash
echo "== Memory wear recorded on the card =="
nvidia-smi -q -d PAGE_RETIREMENT,ROW_REMAPPER,ECC | grep -vE "^(=|Timestamp|Driver Version|CUDA Version|Attached GPUs)|^$"
```
Under ECC, read the *aggregate* counts: they are lifetime totals. The
*volatile* ones only cover the time since the driver loaded.

Nothing in software proves mining. The rest is physical: oily residue around
the memory chips, heat-tinted PCB, worn or replaced fans, broken stickers.

### 3. Is it working behind your back?

```bash
echo "== Processes on the card: pid, load, name =="
nvidia-smi pmon -c 1 | awk '!/^#/ && $2 != "-" {print $2, $4 "%", $NF}'
```
Plain `nvidia-smi` shows the same processes with their memory. Look for names
you do not recognise, and check where one runs from by its pid:

```bash
p=4242
echo "Runs from:  $(readlink /proc/$p/exe)"
echo "Started as: $(tr '\0' ' ' < /proc/$p/cmdline)"
```
A binary in `/tmp` or `/dev/shm`, one marked `(deleted)`, or a command line with
`stratum+tcp://` in it is a miner until proven otherwise.

### On Windows

The same `nvidia-smi` queries work in PowerShell, with `Select-String` in
place of `grep`:

```powershell
echo "== NVIDIA: replays and retrains since boot =="
nvidia-smi -q | Select-String "Replays Since Reset|Replay Number Rollovers" | ForEach-Object { $_.Line.Trim() }
echo "== NVIDIA: card, VBIOS, link width now, link width max =="
nvidia-smi --query-gpu=name,vbios_version,pcie.link.width.current,pcie.link.width.max --format=csv,noheader
```
Windows does not show per-process GPU memory through `nvidia-smi`; use Task
Manager for that. Driver resets are in the event log: see
[Windows, any GPU](#windows-any-gpu).

## AMD Radeon cards (Linux)

There is no single tool like `nvidia-smi` on every system, but the `amdgpu`
driver publishes the same facts as files. Replace `card1` with your card
(`ls /sys/class/drm`).

```bash
c=/sys/class/drm/card1/device
echo "PCIe replays since boot: $(cat $c/pcie_replay_count 2>/dev/null || echo 'not reported')"
echo "Link width: x$(cat $c/current_link_width) of x$(cat $c/max_link_width)"
echo "VBIOS: $(cat $c/vbios_version)"
echo "Driver resets in the journal: $(journalctl -k --no-pager -g 'amdgpu.*GPU reset begin' 2>/dev/null | grep -c 'GPU reset')"
r=$(cat $c/pcie_replay_count 2>/dev/null || echo 0)
w=$([ "$(cat $c/current_link_width 2>/dev/null)" -lt "$(cat $c/max_link_width 2>/dev/null)" ] 2>/dev/null && echo 1 || echo 0)
x=$(journalctl -k --no-pager -g 'amdgpu.*GPU reset begin' 2>/dev/null | grep -c 'GPU reset')
n=$((r + w + x))
if [ $x -gt 0 ] || [ $r -ge 100 ]; then v="It's complicated."; elif [ $n -gt 0 ]; then v="Flirty, but faithful where it counts."; else v="Faithful."; fi
echo "== VERDICT: $v Cheated on you $n times (replays $r, narrow link $w, driver resets $x) =="
```

The kernel's own error totals for the same card:

```bash
echo "== Kernel PCIe error totals =="
grep -h TOTAL $c/aer_dev_correctable $c/aer_dev_nonfatal $c/aer_dev_fatal 2>/dev/null || echo "not reported"
```

A Radeon card sits behind its own small PCIe switch, so the link to the slot
belongs to the bridge above it. `lspci -tv` shows the chain; read the same
`current_link_width` and `aer_dev_*` files on the bridge too.

Who is using it: any process with a DRM client. As root, to see everyone's:

```bash
echo "== Processes with the GPU open: pid, user, name =="
sudo grep -ls "drm-client-id" /proc/[0-9]*/fdinfo/* | cut -d/ -f3 | sort -un | xargs -r ps -o pid=,user=,comm= -p
```

Where AMD's ROCm tools are installed, `amd-smi monitor -e` prints a
`PCIE_REPLAY` column and `amd-smi metric` prints the ECC counts.

Envidia reads all of this. Where the kernel's AER counters are present it
counts those and shows the driver's replay count without adding it twice.

## Intel Arc cards (Linux)

The driver (`i915` or `xe`) publishes no replay counter and no VBIOS version.
What is left is the kernel's view of the link and the driver's log:

```bash
echo "== Intel display devices =="
lspci -d 8086: -nn | grep -iE "vga|display"
```

Put the address from its first column into the first line of the next one:

```bash
d=/sys/bus/pci/devices/0000:03:00.0
echo "== Kernel PCIe error totals =="
grep -h TOTAL $d/aer_dev_correctable $d/aer_dev_nonfatal $d/aer_dev_fatal 2>/dev/null || echo "not reported"
echo "GPU hangs in the journal: $(journalctl -k --no-pager -g '(i915|xe).*(GPU HANG|Resetting)' 2>/dev/null | grep -cE 'GPU HANG|Resetting')"
```

An Arc card also sits behind its own switch, and the GPU function itself
reports a nominal x1 link. Read the width on the bridge above it.

Who is using it, live:

```bash
sudo intel_gpu_top
```

## Integrated graphics and APUs

An integrated GPU (Intel UHD/Iris/Xe, AMD Radeon in a Ryzen APU) is part of the
processor. Two of the three questions mostly fall away:

- **Passed around:** there is no slot, no riser and no cable. Any PCIe link the
  kernel shows for it is inside the chip. Driver resets and hangs still happen
  and are in the kernel log, with the same commands as above.
- **Secret past:** it cannot have been pulled from a mining rig, and its video
  BIOS is part of the motherboard's firmware. Its history is the computer's.
- **Behind your back:** fully applies. Use the same process commands as for the
  discrete card of that brand.

Envidia reports the kernel log and the processes for these, and says that the
kernel exposes no error counters.

## Apple silicon

Everything is in the I/O Registry, with no sudo: recoveries (the driver
resetting a hung GPU), the load right now, and which processes hold the GPU.

```bash
echo "== GPU recoveries this boot, and load now =="
ioreg -r -d 1 -w 0 -c IOAccelerator | grep -o '"PerformanceStatistics" = {[^}]*}' | tr ',' '\n' | grep -E "recoveryCount|Device Utilization" | tr -d '"' | sed 's/=/: /'
echo "== Processes holding the GPU: handles, name =="
ioreg -r -w 0 -c IOAccelerator -l | grep -o '"IOUserClientCreator" = "[^"]*"' | sed -E 's/.*, (.*)"/\1/' | sort | uniq -c | sort -rn | head -n 15
r=$(ioreg -r -d 1 -w 0 -c IOAccelerator | grep -o '"recoveryCount"=[0-9]*' | cut -d= -f2 | awk '{s += $1} END {print s + 0}')
m=$(ioreg -r -w 0 -c IOAccelerator -l | grep -o '"IOUserClientCreator" = "[^"]*"' | grep -ciE ', (xmrig|t-?rex|nbminer|lolminer|gminer|phoenixminer|ethminer|teamredminer|bzminer|rigel|srbminer|nanominer|ccminer)')
if [ $m -gt 0 ]; then v="Caught in 4K."; elif [ $r -gt 0 ]; then v="It's complicated."; else v="Faithful."; fi
echo "== VERDICT: $v Cheated on you $((r + m)) times (recoveries $r, miners $m) =="
```

It prints something like this:

```
== GPU recoveries this boot, and load now ==
recoveryCount: 0
Device Utilization %: 25
== Processes holding the GPU: handles, name ==
   5 com.apple.WebKit
   2 WindowServer
== VERDICT: Faithful. Cheated on you 0 times (recoveries 0, miners 0) ==
```

For load per process, Activity Monitor has it: *Window ▸ GPU History*, and the
*% GPU* column in the CPU tab. Envidia computes the same share by reading each
process's accumulated GPU time twice, which is tedious by hand.

As on any integrated GPU, there is no VBIOS and no mining past to look for.

## Windows, any GPU

**Who is using it.** Task Manager (`Ctrl+Shift+Esc`) ▸ *Details* ▸ right-click a
column header ▸ *Select columns* ▸ tick *GPU* and *Dedicated GPU memory*, then
sort. Or in PowerShell, the eight busiest:

```powershell
echo "== Busiest GPU engines: process id, load =="
(Get-Counter '\GPU Engine(*)\Utilization Percentage').CounterSamples | Where-Object CookedValue -gt 1 | Sort-Object CookedValue -Descending | Select-Object -First 8 @{n='pid';e={($_.InstanceName -split '_')[1]}}, @{n='percent';e={[math]::Round($_.CookedValue, 1)}}
```

`Get-Process -Id 1234` names a process id from that list.

**Driver resets.** Each time Windows had to restart the display driver:

```powershell
echo ("Display driver resets (event 4101): " + @(Get-WinEvent -FilterHashtable @{LogName='System'; Id=4101} -ErrorAction SilentlyContinue).Count)
```

**PCIe hardware errors.** The five most recent; open one in Event Viewer and
look for your card's `VEN_` and `DEV_` in its message:

```powershell
echo "== PCI Express hardware errors, newest first =="
Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-WHEA-Logger'} -ErrorAction SilentlyContinue | Where-Object Message -match 'PCI Express' | Select-Object -First 5 TimeCreated, Id
```

**The verdict.** From the resets, the NVIDIA counters if there is an NVIDIA
card, and the names of the running processes:

```powershell
$t = @(Get-WinEvent -FilterHashtable @{LogName='System'; Id=4101} -ErrorAction SilentlyContinue).Count
$q = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { nvidia-smi -q }
$r = [int]($q | Select-String 'Replays Since Reset\s*:\s*(\d+)' | ForEach-Object { [int]$_.Matches[0].Groups[1].Value } | Measure-Object -Sum).Sum
$o = [int]($q | Select-String 'Replay Number Rollovers\s*:\s*(\d+)' | ForEach-Object { [int]$_.Matches[0].Groups[1].Value } | Measure-Object -Sum).Sum
$m = @(Get-Process | Where-Object Name -match '^(xmrig|t-?rex|nbminer|lolminer|gminer|phoenixminer|ethminer|teamredminer|bzminer|rigel|srbminer|nanominer|ccminer)').Count
$n = $t + $r + $o + $m
$v = if ($m -gt 0) { "Caught in 4K." } elseif ($t -gt 0 -or $o -gt 0 -or $r -ge 100) { "It's complicated." } elseif ($n -gt 0) { "Flirty, but faithful where it counts." } else { "Faithful." }
echo "== VERDICT: $v Cheated on you $n times (driver resets $t, replays $r, retrains $o, miners $m) =="
```

**What needs another program.** Windows has no built-in view of PCIe replay
counters for AMD or Intel cards: HWiNFO64's sensor window shows *PCIe
Correctable Errors*. GPU-Z shows the VBIOS version for any card.

## Arm boards and laptops

The GPU in a Raspberry Pi, an NVIDIA Jetson, a Snapdragon laptop or an Apple
silicon Mac running Linux is part of the system chip. It is not a PCIe device,
so there are no link counters to read, by hand or otherwise. What is left is
the driver's hang messages and the process list:

```bash
echo "GPU hangs in the journal: $(journalctl -k --no-pager -g 'hangcheck detected gpu lockup|gpu sched timeout|Resetting GPU for hang' 2>/dev/null | grep -cE 'lockup|timeout|Resetting')"
```

Those are the messages of the Snapdragon (`msm`), Mali (`panfrost`) and
Raspberry Pi (`v3d`) drivers. Envidia finds these GPUs through their DRM render
node and reports exactly that: hangs and processes, nothing about a link. On a Jetson, `nvidia-smi` is
present on recent releases but leaves several queries unsupported; `tegrastats`
is the native tool.

The Linux arm64 executable is therefore most useful on Arm servers and
workstations with a real PCIe graphics card; on a board or laptop it has less
to say. The executables in release 0.1.0 predate the system-chip support. The macOS arm64 one covers Apple silicon as above, and
the Windows arm64 one covers the event log and process counters on Snapdragon
PCs.

## The verdict

The last lines of each block add up what the lines above found and print a
verdict, by a short version of Envidia's own rules:

| Verdict | When |
| --- | --- |
| Caught in 4K. | A process named like a known miner is on the GPU, or the card fell off the bus (NVIDIA Xid 79). |
| It's complicated. | The link retrained, 100 or more replays, or the driver had to reset or recover the GPU. |
| Flirty, but faithful where it counts. | Anything else was counted: a few replays, a narrow link, a minor driver error. |
| Faithful. | Nothing was counted. |

The number is the sum of the counts shown in brackets. It is this boot's
number: these commands remember nothing, so a reboot clears most of it, and the
miner check knows a dozen names and nothing else. Keeping the count across
reboots and looking at command lines and paths is what Envidia itself is for.

## Summary

| GPU | One vendor tool? | Passed around | Secret past | Behind your back |
| --- | --- | --- | --- | --- |
| NVIDIA card | Yes, `nvidia-smi` | By hand | By hand (VBIOS by eye) | By hand |
| AMD Radeon card | Files in `/sys`; `amd-smi` with ROCm | By hand | VBIOS only | By hand, as root |
| Intel Arc card | No | Kernel counters and log only | Nothing readable | `intel_gpu_top` |
| Integrated or APU | No | Resets only; no slot | Does not apply | By hand |
| Apple silicon | `ioreg` | Recoveries only | Does not apply | By hand, load via Activity Monitor |
| Arm system-chip GPU | No | Driver hangs only; no slot | Does not apply | By hand, as root |
| Any, on Windows | Task Manager, event log | Resets and WHEA; replays need HWiNFO64 | GPU-Z | By hand |
