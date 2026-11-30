"""Проверки расчётов, сканера, истории и API. Сеть не нужна."""

from __future__ import annotations

import copy
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT))

from app import create_app
from config import CRITICAL_PERCENT, DEMO_DISK_PERCENT, DEMO_INODE_PERCENT, WARNING_PERCENT
from database.db import clear_history, init_db, list_history, save_disk_history
from services.diagnostic_service import (
    DISK_RECOMMENDATIONS,
    ENOSPC_DESCRIPTION,
    INODE_RECOMMENDATIONS,
    SAFETY_NOTICE,
    build_findings,
    calc_free,
    calc_percent,
    classify,
    human_bytes,
    status_message,
)
from services.disk_service import apply_demo_disk, collect_disk_report
from services.file_scanner import ScanRejected, scan_directory
from services.inode_service import collect_inodes, parse_df_i_output


LINUX_DF = """Filesystem       Inodes  IUsed    IFree IUse% Mounted on
/dev/vdc       10813440 270568 10542872    3% /
shm             2048416      1  2048415    1% /dev/shm
"""

WRAPPED_DF = """Filesystem     Inodes IUsed IFree IUse% Mounted on
/dev/mapper/vg-very-long-name
              1000 400 600 40% /data
"""

MACOS_DF = """Filesystem 512-blocks Used Available Capacity iused ifree %iused Mounted on
/dev/disk1s1 100 50 50 50% 1000 3000 25% /
"""


def _usage(total: int, used: int, free: int) -> SimpleNamespace:
    return SimpleNamespace(total=total, used=used, free=free, percent=0)


class CalcTests(unittest.TestCase):
    def test_free_and_percent(self) -> None:
        self.assertEqual(calc_free(1000, 250), 750)
        self.assertEqual(calc_free(10, 40), 0)
        self.assertEqual(calc_percent(250, 1000), 25.0)
        self.assertEqual(calc_percent(1, 3), 33.3)
        self.assertEqual(calc_percent(2, 3), 66.7)
        self.assertEqual(calc_percent(0, 0), 0.0)
        self.assertEqual(calc_percent(5, 0), 0.0)
        self.assertEqual(calc_percent(50, 40), 100.0)
        self.assertEqual(human_bytes(1536), "1,5 КБ")
        self.assertEqual(human_bytes(1024 ** 3), "1,0 ГБ")

    def test_negative_values_rejected(self) -> None:
        with self.assertRaises(ValueError):
            calc_free(-1, 0)
        with self.assertRaises(ValueError):
            calc_percent(-1, 10)

    def test_thresholds_and_messages(self) -> None:
        self.assertEqual(WARNING_PERCENT, 80.0)
        self.assertEqual(CRITICAL_PERCENT, 90.0)
        self.assertEqual(classify(79.9), "normal")
        self.assertEqual(classify(80), "warning")
        self.assertEqual(classify(90), "warning")
        self.assertEqual(classify(90.1), "critical")
        self.assertEqual(classify(69, warning=70, critical=90), "normal")
        self.assertEqual(classify(85, warning=70, critical=90), "warning")
        self.assertEqual(classify(95, warning=70, critical=90), "critical")
        self.assertEqual(status_message("normal"), "Дисковое пространство в норме")
        self.assertEqual(
            status_message("warning"),
            "Внимание! Использование диска превышает 80%. Рекомендуется провести диагностику",
        )
        self.assertEqual(
            status_message("critical"),
            "Критическое заполнение диска! Необходимо срочно проверить файловую систему",
        )

    def test_findings_follow_disk_inode_and_quota(self) -> None:
        critical = build_findings(96, 10, True)
        self.assertEqual(critical["level"], "critical")
        self.assertEqual(critical["alerts"][0]["text"], status_message("critical"))
        self.assertTrue(critical["causes"][0]["active"])
        self.assertFalse(next(item for item in critical["causes"] if item["id"] == "inode_full")["active"])
        self.assertEqual(critical["recommendations"][: len(DISK_RECOMMENDATIONS)], DISK_RECOMMENDATIONS)
        self.assertEqual(critical["enospc"]["description"], ENOSPC_DESCRIPTION)
        self.assertEqual(critical["safety_notice"], SAFETY_NOTICE)
        self.assertIn("квот", critical["enospc"]["note"].lower())

        inodes = build_findings(10, 95, True)
        self.assertEqual(inodes["level"], "critical")
        self.assertTrue(next(item for item in inodes["causes"] if item["id"] == "inode_full")["active"])
        self.assertFalse(next(item for item in inodes["causes"] if item["id"] == "disk_full")["active"])
        self.assertEqual(inodes["recommendations"][: len(INODE_RECOMMENDATIONS)], INODE_RECOMMENDATIONS)
        self.assertIn("Дисковое пространство в норме", inodes["alerts"][0]["text"])

        unknown = build_findings(10, None, False)
        inode_cause = next(item for item in unknown["causes"] if item["id"] == "inode_full")
        self.assertFalse(inode_cause["measurable"])
        self.assertFalse(inode_cause["active"])
        self.assertTrue(any("недоступн" in alert["text"] for alert in unknown["alerts"]))
        quota = next(item for item in unknown["causes"] if item["id"] == "quotas")
        self.assertFalse(quota["active"])
        self.assertFalse(quota["measurable"])

        peak = build_findings(10, 2, True, peak_disk_percent=96)
        self.assertEqual(peak["level"], "critical")
        self.assertEqual(peak["alerts"][0]["text"], status_message("critical"))
        self.assertTrue(any("Сводное заполнение" in alert["text"] for alert in peak["alerts"]))


class ScannerTests(unittest.TestCase):
    def test_skips_unreadable_file_and_does_not_return_content(self) -> None:
        secret = "SECRET_CONTENT_XYZ"
        with tempfile.TemporaryDirectory() as tmp:
            visible = Path(tmp) / "visible.bin"
            hidden = Path(tmp) / "hidden.bin"
            visible.write_bytes(b"abc")
            hidden.write_text(secret, encoding="utf-8")

            def stat_func(path: str):
                if str(path).endswith("hidden.bin"):
                    raise PermissionError("denied")
                return os.lstat(path)

            result = scan_directory(tmp, 2, stat_func=stat_func)
            names = [item["name"] for item in result["files"]]
            self.assertIn("visible.bin", names)
            self.assertNotIn("hidden.bin", names)
            self.assertGreaterEqual(result["skipped_errors"], 1)
            self.assertNotIn(secret, json.dumps(result))
            self.assertEqual(result["files"][0]["size_bytes"], 3)

    def test_walk_onerror_skips_locked_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            visible = Path(tmp) / "ok.bin"
            visible.write_bytes(b"z" * 10)

            def walk(root, topdown=True, onerror=None, followlinks=False):
                self.assertFalse(followlinks)
                self.assertTrue(topdown)
                if onerror:
                    onerror(PermissionError(13, "denied", os.path.join(root, "locked")))
                yield root, [], ["ok.bin"]

            result = scan_directory(tmp, 2, walk_func=walk)
            self.assertEqual([item["name"] for item in result["files"]], ["ok.bin"])
            self.assertGreaterEqual(result["skipped_errors"], 1)

    def test_chmod_directory_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            visible = Path(tmp) / "visible.bin"
            visible.write_bytes(b"visible")
            blocked = Path(tmp) / "locked"
            blocked.mkdir()
            hidden = blocked / "hidden.bin"
            hidden.write_bytes(b"hidden")
            blocked.chmod(0)
            try:
                probe = os.access(blocked, os.R_OK | os.X_OK)
                result = scan_directory(tmp, 4)
                names = [item["name"] for item in result["files"]]
                self.assertIn("visible.bin", names)
                if not probe:
                    self.assertNotIn("hidden.bin", names)
                    self.assertGreaterEqual(result["skipped_errors"], 1)
            finally:
                blocked.chmod(stat.S_IRWXU)

    def test_depth_limit_and_top_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "root.bin").write_bytes(b"a" * 50)
            (root / "sub").mkdir()
            (root / "sub" / "mid.bin").write_bytes(b"b" * 40)
            (root / "sub" / "deep").mkdir()
            (root / "sub" / "deep" / "deep.bin").write_bytes(b"c" * 30)

            only_root = {item["name"] for item in scan_directory(tmp, 0)["files"]}
            self.assertEqual(only_root, {"root.bin"})
            two_levels = {item["name"] for item in scan_directory(tmp, 1)["files"]}
            self.assertEqual(two_levels, {"root.bin", "mid.bin"})
            all_files = {item["name"] for item in scan_directory(tmp, 2)["files"]}
            self.assertEqual(all_files, {"root.bin", "mid.bin", "deep.bin"})

            for index in range(25):
                (root / f"n{index:02d}.bin").write_bytes(b"x" * (index + 1))
            top = scan_directory(tmp, 0)["files"]
            self.assertEqual(len(top), 20)
            self.assertEqual(top[0]["size_bytes"], 50)
            self.assertEqual([item["size_bytes"] for item in top], sorted((item["size_bytes"] for item in top), reverse=True))

    def test_file_cap_stops_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for index in range(6):
                (Path(tmp) / f"f{index}.bin").write_bytes(b"x" * (index + 1))
            with patch("services.file_scanner.MAX_SCAN_FILES", 3):
                result = scan_directory(tmp, 1)
            self.assertTrue(result["truncated"])
            self.assertEqual(result["files_seen"], 3)
            self.assertLessEqual(len(result["files"]), 3)
            self.assertEqual(result["stopped_reason"], "Достигнут лимит просмотренных файлов")

    def test_rejects_root_devices_missing_and_file(self) -> None:
        with self.assertRaises(ScanRejected) as root_error:
            scan_directory("/", 1)
        self.assertEqual(root_error.exception.code, "forbidden_path")
        for blocked in ("/proc", "/sys", "/dev"):
            if not Path(blocked).exists():
                continue
            with self.assertRaises(ScanRejected) as error:
                scan_directory(blocked, 0)
            self.assertEqual(error.exception.code, "forbidden_path")
        with self.assertRaises(ScanRejected) as missing:
            scan_directory("/no/such/diskguard/path", 1)
        self.assertEqual(missing.exception.code, "not_found")
        with tempfile.NamedTemporaryFile() as handle:
            with self.assertRaises(ScanRejected) as file_error:
                scan_directory(handle.name, 1)
            self.assertEqual(file_error.exception.code, "not_directory")

    def test_symlink_to_proc_is_forbidden_and_not_walked(self) -> None:
        if not Path("/proc").is_dir():
            self.skipTest("на этой ОС нет /proc")
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "proc-link"
            link.symlink_to("/proc")
            (Path(tmp) / "local.bin").write_bytes(b"local")
            with self.assertRaises(ScanRejected) as error:
                scan_directory(str(link), 2)
            self.assertEqual(error.exception.code, "forbidden_path")
            result = scan_directory(tmp, 2)
            self.assertTrue(all(not item["path"].startswith("/proc") for item in result["files"]))
            self.assertIn("local.bin", [item["name"] for item in result["files"]])


class InodeParseTests(unittest.TestCase):
    def test_linux_and_macos_tables(self) -> None:
        rows = parse_df_i_output(LINUX_DF)
        self.assertEqual(rows[0]["inodes_total"], 10813440)
        self.assertEqual(rows[0]["percent"], calc_percent(270568, 10813440))
        self.assertEqual(rows[1]["mountpoint"], "/dev/shm")
        wrapped = parse_df_i_output(WRAPPED_DF)
        self.assertEqual(wrapped[0]["filesystem"], "/dev/mapper/vg-very-long-name")
        self.assertEqual(wrapped[0]["mountpoint"], "/data")
        self.assertEqual(wrapped[0]["percent"], 40.0)
        macos = parse_df_i_output(MACOS_DF)
        self.assertEqual(macos[0]["inodes_used"], 1000)
        self.assertEqual(macos[0]["inodes_free"], 3000)
        self.assertEqual(macos[0]["percent"], 25.0)

    def test_df_invocation_is_fixed(self) -> None:
        completed = SimpleNamespace(returncode=0, stdout=LINUX_DF, stderr="")
        with patch("services.inode_service.subprocess.run", return_value=completed) as run:
            payload = collect_inodes()
        argv = run.call_args.args[0]
        self.assertEqual(list(argv), ["df", "-i"])
        self.assertIs(run.call_args.kwargs["shell"], False)
        self.assertTrue(payload["supported"])
        self.assertEqual(payload["entries"][0]["percent"], 2.5)

    def test_unsupported_format_and_missing_binary(self) -> None:
        with patch(
            "services.inode_service.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="Filesystem Size\n/dev/a 10\n", stderr=""),
        ):
            unknown = collect_inodes()
        self.assertFalse(unknown["supported"])
        self.assertTrue(unknown["message"])
        self.assertIsNone(unknown["summary"])
        with patch("services.inode_service.subprocess.run", side_effect=FileNotFoundError):
            missing = collect_inodes()
        self.assertFalse(missing["supported"])
        self.assertIn("df", missing["message"])


class HistoryDbTests(unittest.TestCase):
    def test_save_list_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "history.db")
            init_db(db_path)
            report = {
                "partitions": [
                    {
                        "device": "/dev/sda1",
                        "mountpoint": "/",
                        "total_bytes": 1000,
                        "free_bytes": 400,
                        "percent": 60.0,
                        "status": "normal",
                        "error": None,
                    },
                    {
                        "device": "/dev/sdb1",
                        "mountpoint": "/mnt/bad",
                        "total_bytes": None,
                        "free_bytes": None,
                        "percent": None,
                        "error": "Раздел недоступен для чтения",
                    },
                ]
            }
            saved = save_disk_history(db_path, report, source="real")
            self.assertEqual(saved, 1)
            items = list_history(db_path)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["disk_name"], "/dev/sda1")
            self.assertEqual(items[0]["free_bytes"], 400)
            self.assertEqual(items[0]["percent"], 60.0)
            self.assertEqual(items[0]["source"], "real")
            self.assertEqual(clear_history(db_path), 1)
            self.assertEqual(list_history(db_path), [])


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = create_app(str(Path(self.tmp.name) / "history.db"))
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_index_and_static(self) -> None:
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("DiskGuard", html)
        self.assertIn("Мониторинг и диагностика дискового пространства", html)
        self.assertIn("Состояние дисковой системы", html)
        self.assertIn("Проверить сейчас", html)
        self.assertIn('id="server-proof"', html)
        self.assertIn("no-store", page.headers.get("Cache-Control", ""))
        self.assertTrue(
            "реальные измерения" in html or "не отдал измерение" in html
        )
        self.assertIn("Демонстрационные данные", html)
        self.assertIn("История диагностики", html)
        self.assertIn(SAFETY_NOTICE, html)
        self.assertIn(ENOSPC_DESCRIPTION, html)
        css = self.client.get("/static/css/style.css")
        script = self.client.get("/static/js/app.js")
        self.assertEqual(css.status_code, 200)
        self.assertEqual(script.status_code, 200)
        css.close()
        script.close()
        self.assertIn("confirm(", (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8"))

    def test_live_disks_inodes_history_and_scan(self) -> None:
        disks = self.client.get("/api/disks")
        self.assertEqual(disks.status_code, 200)
        disk_body = disks.get_json()
        self.assertTrue(disk_body["ok"])
        self.assertFalse(disk_body["demo"])
        self.assertIn("summary", disk_body)
        self.assertIsInstance(disk_body["partitions"], list)
        self.assertGreaterEqual(disk_body["summary"]["percent"], 0)
        self.assertLessEqual(disk_body["summary"]["percent"], 100)
        self.assertEqual(round(disk_body["summary"]["percent"], 1), disk_body["summary"]["percent"])
        self.assertEqual(disk_body["diagnosis"]["safety_notice"], SAFETY_NOTICE)
        self.assertEqual(self.client.get("/api/history").get_json()["items"], [])

        demo = self.client.get("/api/disks?demo=true")
        self.assertEqual(demo.status_code, 200)
        self.assertEqual(demo.get_json()["summary"]["percent"], DEMO_DISK_PERCENT)
        self.assertIn("не реальное состояние диска", demo.get_json()["banner"])
        self.assertEqual(self.client.get("/api/history").get_json()["items"], [])

        inodes = self.client.get("/api/inodes")
        self.assertEqual(inodes.status_code, 200)
        inode_body = inodes.get_json()
        self.assertTrue(inode_body["ok"])
        if inode_body["supported"]:
            self.assertGreaterEqual(inode_body["summary"]["inodes_total"], 0)
            self.assertLessEqual(inode_body["summary"]["percent"], 100)
        else:
            self.assertTrue(inode_body["message"])
        demo_inodes = self.client.get("/api/inodes?demo=1").get_json()
        self.assertTrue(demo_inodes["demo"])
        self.assertEqual(demo_inodes["summary"]["percent"], DEMO_INODE_PERCENT)

        checked = self.client.post("/api/check", json={"demo": True})
        self.assertEqual(checked.status_code, 200)
        checked_body = checked.get_json()
        self.assertTrue(checked_body["demo"])
        self.assertEqual(checked_body["summary"]["percent"], 96)
        self.assertEqual(checked_body["history_source"], "real")
        self.assertGreaterEqual(checked_body["history_saved"], 1)
        items = self.client.get("/api/history").get_json()["items"]
        self.assertEqual(len(items), checked_body["history_saved"])
        real_by_key = {
            (part["device"], part["mountpoint"]): part["percent"]
            for part in disk_body["partitions"]
            if not part.get("error") and part.get("percent") is not None
        }
        for item in items:
            self.assertEqual(item["source"], "real")
            self.assertIn("total_human", item)
            self.assertIn("free_human", item)
            key = (item["disk_name"], item["mountpoint"])
            if key in real_by_key and real_by_key[key] != 96:
                self.assertNotEqual(item["percent"], 96)
                self.assertAlmostEqual(item["percent"], real_by_key[key], delta=1.0)

        keep = Path(self.tmp.name) / "keep.txt"
        keep.write_text("keep-me", encoding="utf-8")
        stamp = keep.stat().st_mtime_ns
        cleared = self.client.delete("/api/history")
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.get_json()["deleted"], len(items))
        self.assertEqual(self.client.get("/api/history").get_json()["items"], [])
        self.assertEqual(keep.read_text(encoding="utf-8"), "keep-me")
        self.assertEqual(keep.stat().st_mtime_ns, stamp)

        with tempfile.TemporaryDirectory() as folder:
            secret = "DO_NOT_LEAK_FILE_BODY"
            (Path(folder) / "note.txt").write_text(secret, encoding="utf-8")
            (Path(folder) / "blob.bin").write_bytes(b"y" * 80)
            scanned = self.client.post("/api/scan", json={"path": folder, "max_depth": 2})
            self.assertEqual(scanned.status_code, 200)
            body = scanned.get_json()
            self.assertTrue(body["ok"])
            self.assertGreaterEqual(len(body["files"]), 1)
            self.assertNotIn(secret, json.dumps(body))

        tmp_scan = self.client.post("/api/scan", json={"path": "/tmp", "max_depth": 0})
        self.assertEqual(tmp_scan.status_code, 200)
        self.assertEqual(tmp_scan.get_json()["path"], str(Path("/tmp").resolve()))

    def test_scan_rejects_bad_paths(self) -> None:
        root = self.client.post("/api/scan", json={"path": "/", "max_depth": 1})
        self.assertEqual(root.status_code, 400)
        self.assertEqual(root.get_json()["error"]["code"], "forbidden_path")
        self.assertTrue(root.get_json()["error"]["message"])
        if Path("/proc").exists():
            proc = self.client.post("/api/scan", json={"path": "/proc", "max_depth": 0})
            self.assertEqual(proc.status_code, 400)
            self.assertEqual(proc.get_json()["error"]["code"], "forbidden_path")
        missing = self.client.post("/api/scan", json={"path": "/no/such/diskguard", "max_depth": 1})
        self.assertEqual(missing.get_json()["error"]["code"], "not_found")
        depth = self.client.post("/api/scan", json={"path": "/tmp", "max_depth": 99})
        self.assertEqual(depth.status_code, 400)
        self.assertEqual(depth.get_json()["error"]["code"], "invalid_depth")
        broken = self.client.post("/api/scan", data="not-json", content_type="application/json")
        self.assertEqual(broken.status_code, 400)
        self.assertEqual(broken.get_json()["error"]["code"], "invalid_json")

    def test_partition_error_and_demo_do_not_change_usage(self) -> None:
        parts = [
            SimpleNamespace(device="/dev/sda1", mountpoint="/", fstype="ext4", opts="rw"),
            SimpleNamespace(device="/dev/sdb1", mountpoint="/data", fstype="ext4", opts="rw"),
            SimpleNamespace(device="/dev/sdc1", mountpoint="/mnt/bad", fstype="ext4", opts="rw"),
        ]
        usage_root = _usage(10000, 1000, 9000)
        usage_data = _usage(20000, 16000, 4000)

        def usage(path: str):
            if path == "/":
                return usage_root
            if path == "/data":
                return usage_data
            raise PermissionError("denied")

        inode = {
            "ok": True,
            "supported": True,
            "demo": False,
            "summary": {
                "percent": 2.0,
                "peak_percent": 2.0,
                "status": "normal",
                "inodes_total": 100,
                "inodes_used": 2,
                "inodes_free": 98,
            },
            "entries": [],
        }
        with (
            patch("services.disk_service.psutil.disk_partitions", return_value=parts),
            patch("services.disk_service.psutil.disk_usage", side_effect=usage),
            patch("services.disk_service.collect_inodes", return_value=inode),
        ):
            listed = self.client.get("/api/disks")
            self.assertEqual(self.client.get("/api/history").get_json()["items"], [])
            demo = self.client.get("/api/disks?demo=true")
            checked = self.client.post("/api/check", json={"demo": True})
        self.assertEqual(listed.status_code, 200)
        listed_body = listed.get_json()
        self.assertEqual(listed_body["summary"]["percent"], calc_percent(17000, 30000))
        self.assertEqual(listed_body["summary"]["status"], "normal")
        self.assertEqual(listed_body["alert_level"], "warning")
        errors = [part for part in listed_body["partitions"] if part["error"]]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["mountpoint"], "/mnt/bad")
        self.assertEqual(demo.get_json()["summary"]["percent"], 96.0)
        self.assertFalse(demo.get_json()["history_saved"] if "history_saved" in demo.get_json() else False)
        self.assertEqual(usage_root.used, 1000)
        self.assertEqual(usage_root.total, 10000)
        self.assertEqual(usage_data.used, 16000)
        checked_body = checked.get_json()
        self.assertEqual(checked_body["summary"]["percent"], 96.0)
        self.assertEqual(checked_body["history_saved"], 2)
        items = self.client.get("/api/history").get_json()["items"]
        self.assertEqual({item["percent"] for item in items}, {10.0, 80.0})
        self.assertTrue(all(item["source"] == "real" for item in items))
        self.assertNotIn("/mnt/bad", {item["mountpoint"] for item in items})

    def test_apply_demo_does_not_mutate_report(self) -> None:
        with (
            patch("services.disk_service.psutil.disk_partitions", return_value=[
                SimpleNamespace(device="/dev/sda1", mountpoint="/", fstype="ext4", opts="rw"),
            ]),
            patch("services.disk_service.psutil.disk_usage", return_value=_usage(10000, 1000, 9000)),
        ):
            report = collect_disk_report()
        before = copy.deepcopy(report)
        demo = apply_demo_disk(report)
        self.assertEqual(report["summary"], before["summary"])
        self.assertEqual(report["partitions"][0]["percent"], before["partitions"][0]["percent"])
        self.assertEqual(demo["summary"]["percent"], 96.0)
        self.assertNotEqual(report["summary"]["percent"], 96.0)
        self.assertFalse(report["demo"])
        self.assertTrue(demo["demo"])


class SourceGuardTests(unittest.TestCase):
    def test_sources_are_diagnostic_only(self) -> None:
        banned = ("shell=True", "os.remove", "os.unlink", "shutil.rmtree", "shutil.move")
        for path in ROOT.rglob("*.py"):
            if any(part in {"venv", ".venv", "tests"} for part in path.parts):
                continue
            text = path.read_text(encoding="utf-8")
            for token in banned:
                self.assertNotIn(token, text, f"{path.name} содержит {token}")
        for path in (ROOT / "services").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            if path.name == "inode_service.py":
                self.assertIn('["df", "-i"]', text)
                self.assertIn("shell=False", text)
            else:
                self.assertNotIn("subprocess", text)
        scanner = (ROOT / "services" / "file_scanner.py").read_text(encoding="utf-8")
        self.assertNotIn("subprocess", scanner)
        self.assertNotIn(".read_text(", scanner)
        self.assertNotIn(".read_bytes(", scanner)


if __name__ == "__main__":
    unittest.main()
