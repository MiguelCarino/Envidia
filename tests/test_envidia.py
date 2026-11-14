import contextlib
import io
import json
import os
import plistlib
import re
import tempfile
import unittest
from pathlib import Path

from envidia import ledger
from envidia.collectors import linux, macos, nvidia, windows
from envidia.inspection import QUESTIONS, interview
from envidia.model import AROUND, BOOT, CAUGHT, CLEAN, LOG, MINOR, PAST, SUS, Evidence, Finding, judge
from envidia.procs import GpuProc, findings_for, suspicion
from envidia.report import render, to_json

FIXTURES = Path(__file__).parent / "fixtures"


def by_key(findings):
    return {f.key: f for f in findings}


class Nvidia(unittest.TestCase):
    def setUp(self):
        self.gpus = nvidia.parse_smi_xml((FIXTURES / "nvidia-smi-miner.xml").read_text())

    def test_parses_both_cards(self):
        a, b = self.gpus
        self.assertEqual(a["name"], "NVIDIA GeForce RTX 3080")
        self.assertEqual((a["replay"], a["rollover"]), (1482, 3))
        self.assertEqual((a["width_cur"], a["width_max"]), (1, 16))
        self.assertEqual((a["util"], a["temp"], a["fan"], a["mem_used"]), (99, 78, 100, 9876))
        self.assertEqual([p["pid"] for p in a["procs"]], [1201, 4242])
        self.assertEqual(nvidia.gpu_id(a["bus_id"]), "0000:01:00.0")
        self.assertEqual(b["procs"], [])

    def test_unsupported_fields_are_none_not_zero(self):
        a = self.gpus[0]
        self.assertIsNone(a["ecc_corr"])
        self.assertIsNone(a["ecc_uncorr"])
        self.assertIsNone(a["remapped_unc"])
        self.assertEqual(a["retired"], 0)

    def test_ecc_and_remapped_rows(self):
        b = self.gpus[1]
        self.assertEqual((b["ecc_corr"], b["ecc_uncorr"]), (7, 1))
        self.assertEqual((b["remapped_corr"], b["remapped_unc"]), (4, 1))

    def test_old_style_ecc_uses_totals_only(self):
        xml = """<nvidia_smi_log><gpu id="0"><ecc_errors><aggregate>
            <single_bit><device_memory>3</device_memory><register_file>1</register_file><total>4</total></single_bit>
            <double_bit><device_memory>2</device_memory><total>2</total></double_bit>
        </aggregate></ecc_errors></gpu></nvidia_smi_log>"""
        g = nvidia.parse_smi_xml(xml)[0]
        self.assertEqual((g["ecc_corr"], g["ecc_uncorr"]), (4, 2))

    def test_findings_for_the_riser_card(self):
        f = by_key(nvidia.findings_for_gpu(self.gpus[0], "g0"))
        self.assertEqual((f["pcie-replays"].count, f["pcie-replays"].severity), (1482, SUS))
        self.assertEqual(f["pcie-rollovers"].count, 3)
        self.assertEqual(f["link-width"].severity, SUS)  # x1 is a mining riser
        self.assertEqual(f["vbios"].count, 0)
        self.assertNotIn("link-width", by_key(nvidia.findings_for_gpu(self.gpus[0], "g0", include_link=False)))

    def test_findings_for_the_worn_workstation_card(self):
        f = by_key(nvidia.findings_for_gpu(self.gpus[1], "g1"))
        self.assertEqual(f["pcie-replays"].severity, CLEAN)
        self.assertNotIn("link-width", f)
        self.assertEqual((f["remapped-unc"].count, f["remapped-unc"].scope, f["remapped-unc"].category), (1, LOG, PAST))
        self.assertEqual(f["ecc-corr"].severity, MINOR)

    def test_pmon(self):
        self.assertEqual(nvidia.parse_pmon((FIXTURES / "pmon.txt").read_text()), {1201: 1.0, 4242: 98.0})


class Processes(unittest.TestCase):
    def test_known_miner_by_name(self):
        self.assertEqual(suspicion(GpuProc(1, "/tmp/.cache/t-rex"))[0], CAUGHT)
        self.assertEqual(suspicion(GpuProc(1, "XMRig.exe"))[0], CAUGHT)

    def test_pool_address_on_command_line(self):
        p = GpuProc(1, "svchost64.exe", cmdline="svchost64.exe -o stratum+tcp://pool:4444")
        self.assertEqual(suspicion(p)[0], CAUGHT)

    def test_temp_dir_and_deleted_binaries(self):
        self.assertEqual(suspicion(GpuProc(1, "x", exe="/dev/shm/x"))[0], SUS)
        self.assertEqual(suspicion(GpuProc(1, "x", exe="/usr/bin/x (deleted)"))[0], SUS)

    def test_ordinary_processes_are_left_alone(self):
        for name in ("/usr/lib/xorg/Xorg", "WindowServer", "blender", "python3", "Terminal", "ollama"):
            self.assertIsNone(suspicion(GpuProc(1, name)), name)

    def test_findings(self):
        out = findings_for([GpuProc(1, "Xorg", gpu_pct=1), GpuProc(2, "/opt/lolMiner", gpu_pct=97)], "g0")
        self.assertEqual(out[0].count, 0)
        self.assertIn("lolMiner (97%)", out[0].meaning)
        self.assertEqual((out[1].key, out[1].count, out[1].severity), ("proc:lolminer:2", 1, CAUGHT))
        self.assertEqual(findings_for([], "g0")[0].severity, CLEAN)


class Linux(unittest.TestCase):
    def make_sysfs(self, root: Path, gpu_cor="TOTAL_ERR_COR 0", gpu_width="4", replays="37"):
        port = root / "devices/pci0000:00/0000:00:01.0"
        gpu = port / "0000:01:00.0"
        igpu = root / "devices/pci0000:00/0000:00:02.0"
        nic = root / "devices/pci0000:00/0000:00:1f.6"
        for d in (gpu, igpu, nic):
            d.mkdir(parents=True)
        files = {
            port: {"class": "0x060400", "max_link_width": "16", "current_link_width": gpu_width,
                   "aer_dev_correctable": "RxErr 2\nTOTAL_ERR_COR 2", "aer_dev_fatal": "TOTAL_ERR_FATAL 1"},
            gpu: {"class": "0x030000", "vendor": "0x1002", "device": "0x67df", "max_link_width": "16",
                  "current_link_width": gpu_width, "current_link_speed": "8.0 GT/s PCIe",
                  "aer_dev_correctable": f"RxErr 0\nBadTLP 5\nRollover 1\n{gpu_cor}",
                  "aer_dev_nonfatal": "TOTAL_ERR_NONFATAL 0", "aer_dev_fatal": "TOTAL_ERR_FATAL 0",
                  "vbios_version": "113-D0003400_100", "gpu_busy_percent": "97", "pcie_replay_count": replays},
            igpu: {"class": "0x030000", "vendor": "0x8086", "device": "0x3e92"},
            nic: {"class": "0x020000", "vendor": "0x8086", "device": "0x15bb"},
        }
        for d, entries in files.items():
            for name, text in entries.items():
                (d / name).write_text(text + "\n")
        bus = root / "bus/pci/devices"
        bus.mkdir(parents=True)
        for d in (port, gpu, igpu, nic):
            (bus / d.name).symlink_to(d)

    @unittest.skipIf(os.name == "nt", "sysfs device names contain colons, which Windows paths cannot")
    def test_sysfs_walk_and_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_sysfs(Path(tmp), gpu_cor="TOTAL_ERR_COR 6")
            gpus = linux.sysfs_gpus(Path(tmp))
        self.assertEqual([g["bdf"] for g in gpus], ["0000:00:02.0", "0000:01:00.0"])
        igpu, card = gpus
        self.assertFalse(igpu["has_aer"])
        self.assertEqual(linux.findings_for_pci(igpu), [])
        self.assertEqual((card["vendor"], card["busy"], card["replays"]), ("AMD", 97, 37))
        self.assertIsNone(igpu["replays"])
        self.assertEqual(card["aer"]["correctable"]["TOTAL_ERR_COR"], 8)  # card + its root port
        self.assertEqual(card["links"], [("0000:01:00.0", 4, 16)])

        f = by_key(linux.findings_for_pci(card))
        self.assertEqual((f["aer-correctable"].count, f["aer-correctable"].severity), (8, MINOR))
        self.assertIn("BadTLP 5", f["aer-correctable"].meaning)
        self.assertEqual((f["aer-fatal"].count, f["aer-fatal"].severity), (1, CAUGHT))
        self.assertEqual((f["pcie-replays"].count, f["pcie-replays"].severity, f["pcie-replays"].scope), (37, MINOR, BOOT))
        self.assertNotIn("aer-nonfatal", f)
        self.assertEqual(f["link-width:0000:01:00.0"].severity, MINOR)
        self.assertIn("113-D0003400_100", f["vbios"].title)

    @unittest.skipIf(os.name == "nt", "sysfs device names contain colons, which Windows paths cannot")
    def test_full_width_link_is_not_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_sysfs(Path(tmp), gpu_width="16")
            card = linux.sysfs_gpus(Path(tmp))[1]
        self.assertFalse([f for f in linux.findings_for_pci(card) if f.key.startswith("link-width")])

    def test_amd_replay_counter(self):
        base = {"bdf": "g", "vendor": "AMD", "aer": {"correctable": {}, "nonfatal": {}, "fatal": {}}, "links": []}
        heavy = by_key(linux.findings_for_pci({**base, "has_aer": False, "replays": 250}))["pcie-replays"]
        self.assertEqual((heavy.count, heavy.severity), (250, SUS))
        clean = by_key(linux.findings_for_pci({**base, "has_aer": False, "replays": 0}))["pcie-replays"]
        self.assertEqual((clean.count, clean.severity), (0, CLEAN))
        # with AER present, a zero replay count adds no second "all clear" line
        self.assertNotIn("pcie-replays", by_key(linux.findings_for_pci({**base, "has_aer": True, "replays": 0})))
        # no such file (NVIDIA, Intel): nothing to say
        self.assertEqual(linux.findings_for_pci({**base, "has_aer": False, "replays": None}), [])

    @unittest.skipIf(os.name == "nt", "builds a sysfs tree out of symlinks")
    def test_system_chip_gpus_are_found_by_render_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_sysfs(root)
            v3d = root / "devices/platform/soc/fec00000.v3d"
            v3d.mkdir(parents=True)
            (v3d / "uevent").write_text("DRIVER=v3d\nOF_NAME=v3d\nOF_COMPATIBLE_0=brcm,2711-v3d\nOF_COMPATIBLE_N=1\n")
            drm = root / "class/drm"
            drm.mkdir(parents=True)
            (drm / "renderD128").mkdir()
            (drm / "renderD128/device").symlink_to(v3d)
            (drm / "card0").mkdir()
            (drm / "card0/device").symlink_to(v3d)  # not a render node: must not add a second entry
            (drm / "renderD129").mkdir()
            (drm / "renderD129/device").symlink_to(root / "devices/pci0000:00/0000:00:01.0/0000:01:00.0")  # a PCI card
            (drm / "renderD130").mkdir()  # no device link at all
            socs = linux.soc_gpus(root)
        self.assertEqual(socs, [{"id": "fec00000.v3d", "driver": "v3d", "compatible": "brcm,2711-v3d", "vendor": "Broadcom"}])
        found = linux.findings_for_soc(socs[0])
        self.assertEqual([(f.key, f.severity, f.count, f.gpu) for f in found],
                         [("soc", CLEAN, 0, "fec00000.v3d"), ("builtin", CLEAN, 0, "fec00000.v3d")])

    def test_no_drm_class_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(linux.soc_gpus(Path(tmp)), [])

    def test_system_chip_hangs_in_the_kernel_log(self):
        log = """msm_dpu ae01000.display-controller: [drm:hangcheck_handler] *ERROR* 7.3.0.1: hangcheck detected gpu lockup rb 0!
msm_dpu ae01000.display-controller: [drm:recover_worker] *ERROR* 7.3.0.1: hangcheck recover!
panfrost ff9a0000.gpu: gpu sched timeout, js=1, config=0x7300, status=0x8, head=0x2a01980, tail=0x2a01980, sched_job=0000000012345678
v3d fec00000.v3d: [drm] *ERROR* Resetting GPU for hang.
v3d fec00000.v3d: [drm] *ERROR* V3D_ERR_STAT: 0x00001000
"""
        parsed = linux.parse_kernel_log(log)
        self.assertEqual(parsed["soc_hangs"], 3)
        f = by_key(linux.findings_for_log(parsed, LOG, "all boots"))["soc_hangs"]
        self.assertEqual((f.count, f.severity, f.title), (3, SUS, "Locked up and had to be reset 3 times"))
        # the journal is searched with LOG_PATTERN first, so it has to let the same three lines through
        lines = log.splitlines()
        self.assertEqual([bool(re.search(linux.LOG_PATTERN, x)) for x in lines], [True, False, True, True, False])

    def test_kernel_log(self):
        parsed = linux.parse_kernel_log((FIXTURES / "kernel.log").read_text())
        self.assertEqual(parsed, {"xids": {31: 1, 79: 2, 63: 1}, "amd_resets": 1, "amd_timeouts": 1, "intel_hangs": 1, "soc_hangs": 0})
        f = by_key(linux.findings_for_log(parsed, LOG, "across every boot"))
        self.assertEqual((f["xid-79"].count, f["xid-79"].severity), (2, CAUGHT))
        self.assertEqual(f["xid-63"].severity, SUS)
        self.assertEqual(f["xid-31"].severity, MINOR)
        self.assertEqual(f["amd_resets"].count, 1)
        self.assertEqual(linux.findings_for_log(linux.parse_kernel_log("nothing here"), BOOT, ""), [])

    def test_drm_fdinfo(self):
        with tempfile.TemporaryDirectory() as tmp:
            fdinfo = Path(tmp) / "321/fdinfo"
            fdinfo.mkdir(parents=True)
            client = "drm-driver:\tamdgpu\ndrm-client-id:\t7\ndrm-engine-gfx:\t1500 ns\ndrm-engine-compute:\t500 ns\n"
            (fdinfo / "5").write_text(client)
            (fdinfo / "6").write_text(client)  # a dup of the same client must not double count
            (fdinfo / "1").write_text("pos:\t0\nflags:\t02\n")
            (Path(tmp) / "999/fdinfo").mkdir(parents=True)
            self.assertEqual(linux.drm_engine_ns(Path(tmp)), {321: 2000})


class Windows(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((FIXTURES / "windows.json").read_text())

    def test_event_log_findings(self):
        f = by_key(windows.findings_from(self.data))
        self.assertEqual((f["tdr"].count, f["tdr"].severity, f["tdr"].scope), (7, SUS, LOG))
        self.assertEqual(f["driver-events:amdkmdag"].count, 12)
        self.assertEqual(f["whea-pcie"].count, 1)  # the root-port error for another device is ignored

    def test_clean_machine(self):
        f = windows.findings_from({"gpus": [], "tdr": 0})
        self.assertEqual([(x.key, x.severity) for x in f], [("tdr", CLEAN)])

    def test_processes(self):
        procs = {p.pid: p for p in windows.procs_from(self.data)}
        self.assertEqual(procs[5150].gpu_pct, 91.0)
        self.assertAlmostEqual(procs[5150].mem_mib, 7168.0)
        self.assertEqual(suspicion(procs[5150])[0], CAUGHT)
        self.assertIsNone(suspicion(procs[900]))


class MacOS(unittest.TestCase):
    def accel(self, wm_ns, miner_ns, recoveries=0):
        return {
            "IORegistryEntryID": 0x3CB, "model": "Apple M2", "gpu-core-count": 8,
            "PerformanceStatistics": {"Device Utilization %": 80, "recoveryCount": recoveries},
            "IORegistryEntryChildren": [
                {"IOUserClientCreator": "pid 479, WindowServer", "AppUsage": []},
                {"IOUserClientCreator": "pid 479, WindowServer",
                 "AppUsage": [{"API": "Metal", "accumulatedGPUTime": wm_ns}, {"API": "Metal", "accumulatedGPUTime": 10}]},
                {"IOUserClientCreator": "pid 777, xmrig", "AppUsage": [{"API": "Metal", "accumulatedGPUTime": miner_ns}]},
                {"IOObjectClass": "SomethingElse"},
            ],
        }

    def test_plist_round_trip_and_usage(self):
        accels = macos.parse_ioreg(plistlib.dumps([self.accel(1_000, 2_000)]))
        self.assertEqual(macos.model_name(accels[0]), "Apple M2")
        self.assertEqual(macos.gpu_time_by_pid(accels[0]), {479: ("WindowServer", 1_010), 777: ("xmrig", 2_000)})
        self.assertEqual(macos.parse_ioreg(b""), [])

    def test_share_between_snapshots(self):
        before, after = self.accel(0, 0), self.accel(500_000_000, 1_500_000_000)
        procs = {p.pid: p for p in macos.procs_between(before, after, seconds=2.0)}
        self.assertAlmostEqual(procs[479].gpu_pct, 25.0)
        self.assertAlmostEqual(procs[777].gpu_pct, 75.0)
        self.assertEqual(suspicion(procs[777])[0], CAUGHT)

    def test_recoveries(self):
        clean = macos.findings_for_accel(self.accel(0, 0), "g")[0]
        self.assertEqual((clean.severity, clean.count), (CLEAN, 0))
        bad = macos.findings_for_accel(self.accel(0, 0, recoveries=2), "g")[0]
        self.assertEqual((bad.severity, bad.count, bad.scope, bad.category), (SUS, 2, BOOT, AROUND))

    def test_model_as_bytes(self):
        self.assertEqual(macos.model_name({"model": b"AMD Radeon Pro 5500M\0"}), "AMD Radeon Pro 5500M")


class VerdictAndLedger(unittest.TestCase):
    def test_verdict_tiers(self):
        self.assertEqual((judge([]).times, judge([]).exit_code), (0, 0))
        minor = Finding(AROUND, "a", "t", count=3, severity=MINOR)
        sus = Finding(AROUND, "b", "t", count=10, severity=SUS)
        caught = Finding(AROUND, "c", "t", count=1, severity=CAUGHT)
        self.assertEqual((judge([minor]).times, judge([minor]).exit_code), (3, 0))
        self.assertEqual((judge([minor, sus]).times, judge([minor, sus]).exit_code), (13, 1))
        self.assertEqual((judge([minor, sus, caught]).times, judge([caught]).exit_code), (14, 2))

    def test_info_findings_never_count(self):
        self.assertEqual(Finding(PAST, "v", "t", count=5).count, 0)

    def test_ledger_accumulates_across_boots_without_double_counting(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "ledger.json"
            replays = lambda n: Finding(AROUND, "pcie-replays", "t", count=n, severity=MINOR, scope=BOOT, gpu="g0")
            worn = Finding(PAST, "retired-pages", "t", count=4, severity=SUS, scope=LOG, gpu="g0")
            self.assertEqual(ledger.update(path, "boot1", [replays(5), worn])["times"], 9)
            self.assertEqual(ledger.update(path, "boot1", [replays(8), worn])["times"], 12)  # same boot, counter grew
            self.assertEqual(ledger.update(path, "boot1", [replays(8), worn])["times"], 12)  # re-running adds nothing
            after_reboot = ledger.update(path, "boot2", [replays(2), worn])
            self.assertEqual((after_reboot["times"], after_reboot["boots"]), (14, 2))  # counter reset, total did not
            self.assertTrue(ledger.forgive(path))
            self.assertFalse(ledger.forgive(path))
            self.assertEqual(ledger.update(path, "boot3", [])["times"], 0)

    def test_corrupt_ledger_is_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            path.write_text("{not json")
            self.assertEqual(ledger.update(path, "b", [])["times"], 0)


class Dedupe(unittest.TestCase):
    def test_replays_are_not_counted_on_top_of_aer(self):
        from envidia.cli import dedupe
        make = lambda key, gpu: Finding(AROUND, key, "t", count=5, severity=MINOR, gpu=gpu)  # NVIDIA or AMD replays
        miner = lambda: Finding("behind", "proc:xmrig:9", "t", count=1, severity=CAUGHT)
        out = dedupe([make("pcie-replays", "a"), make("aer-correctable", "a"), make("pcie-replays", "b"), miner(), miner()])
        self.assertEqual([(f.key, f.gpu, f.count) for f in out], [
            ("pcie-replays", "a", 0), ("aer-correctable", "a", 5), ("pcie-replays", "b", 5), ("proc:xmrig:9", "", 1)])


class Reporting(unittest.TestCase):
    def evidence(self):
        ev = Evidence()
        for d in nvidia.parse_smi_xml((FIXTURES / "nvidia-smi-miner.xml").read_text()):
            gid = nvidia.gpu_id(d["bus_id"])
            ev.gpu(gid, d["name"], "NVIDIA")
            ev.add(*nvidia.findings_for_gpu(d, gid))
            ev.add(*findings_for([GpuProc(p["pid"], p["name"], mem_mib=p["mem_mib"]) for p in d["procs"]], gid))
        ev.add(*linux.findings_for_log(linux.parse_kernel_log((FIXTURES / "kernel.log").read_text()), LOG, "all boots"))
        ev.note("Something we could not look at.")
        return ev

    def test_text_report(self):
        ev = self.evidence()
        verdict = judge(ev.findings)
        text = render(ev, verdict, {"times": 2000, "since": "2026-11-13", "boots": 3})
        self.assertEqual(verdict.severity, CAUGHT)
        self.assertIn("Caught in 4K.", text)
        self.assertIn(f"Cheated on you {verdict.times:,} times", text)
        self.assertIn("[NVIDIA GeForce RTX 3080] t-rex (pid 4242) is a known crypto miner", text)
        self.assertIn("2,000 times since 2026-11-13 (3 boots watched)", text)
        self.assertIn("Something we could not look at.", text)
        self.assertNotIn("\033[", text)
        self.assertIn("\033[", render(ev, verdict, None, color=True))

    def test_json_report(self):
        ev = self.evidence()
        data = json.loads(to_json(ev, judge(ev.findings), None))
        self.assertEqual(data["verdict"]["severity"], CAUGHT)
        self.assertEqual(len(data["gpus"]), 2)
        self.assertEqual(sum(f["count"] for f in data["findings"]), data["verdict"]["times"])

    def test_empty_report(self):
        text = render(Evidence(), judge([]), None)
        self.assertIn("none found", text)
        self.assertIn("Faithful.", text)


class Inspection(unittest.TestCase):
    def test_yes_answers_become_findings(self):
        answers = iter(["y", "", "YES", "n", "no", "y"])
        with contextlib.redirect_stdout(io.StringIO()):
            found = interview(ask=lambda _: next(answers))
        self.assertEqual([f.key for f in found], ["inspect:oil", "inspect:vbios", "inspect:dust"])
        self.assertTrue(all(f.count == 1 and f.scope == LOG and f.category == PAST for f in found))
        self.assertEqual(len(QUESTIONS), 6)


if __name__ == "__main__":
    unittest.main()
