"""Exercise the watcher's exit policy with harmless child processes."""
import ctypes
from ctypes import wintypes
import importlib.util
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest.mock import patch


entry = Path(__file__).resolve().parents[1] / "watch.pyw"
spec = importlib.util.spec_from_loader("tray_watch", SourceFileLoader("tray_watch", str(entry)))
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)


class TrayWatch(unittest.TestCase):
    def run_children(self, exits, maintenance=False, log_blocked=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "edge-gamma22.log"
            if log_blocked:
                log.mkdir()
            (root / "tray.py").write_text(
                "from pathlib import Path\n"
                "count = Path(__file__).with_name('starts')\n"
                "i = int(count.read_text()) if count.exists() else 0\n"
                "count.write_text(str(i + 1))\n"
                f"raise SystemExit({exits!r}[i])\n"
            )
            with (patch.object(watch, "__file__", str(root / "watch.pyw")),
                  patch.object(watch, "maintenance_active", side_effect=[False, True] if maintenance else None,
                               return_value=False),
                  patch.object(watch.time, "sleep") as sleep):
                code = watch.main()
            starts = int((root / "starts").read_text())
            messages = ([line.split(" ", 2)[2] for line in log.read_text(encoding="utf-8").splitlines()]
                        if log.is_file() else [])
            self.assertTrue(all(call.args == (5,) for call in sleep.call_args_list))
            return code, starts, sleep.call_count, messages

    def test_normal_exit_stays_stopped(self):
        self.assertEqual(self.run_children([0]), (0, 1, 0, []))

    def test_failure_restarts_then_normal_exit_stays_stopped(self):
        self.assertEqual(self.run_children([9, 0]), (0, 2, 1, [
            "watch: tray exit code 9, restart 1/3 scheduled in 5s",
        ]))

    def test_stops_after_three_restarts(self):
        self.assertEqual(self.run_children([2, 3, 4, 5]), (5, 4, 3, [
            "watch: tray exit code 2, restart 1/3 scheduled in 5s",
            "watch: tray exit code 3, restart 2/3 scheduled in 5s",
            "watch: tray exit code 4, restart 3/3 scheduled in 5s",
            "watch: tray exit code 5, restart limit reached (3/3)",
        ]))

    def test_maintenance_during_retry_stops_without_launching_a_child(self):
        self.assertEqual(self.run_children([9], maintenance=True), (0, 1, 1, [
            "watch: tray exit code 9, restart 1/3 scheduled in 5s",
        ]))

    def test_unwritable_log_does_not_prevent_retry(self):
        self.assertEqual(self.run_children([9, 0], log_blocked=True), (0, 2, 1, []))

    def test_real_maintenance_event_matches_task_script(self):
        event_name = "Local\\HdrGamma22TrayMaintenance"
        script = (Path(__file__).resolve().parents[1] / "task-functions.ps1").read_text(encoding="utf-8")
        self.assertIn(event_name, script)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateEventW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.assertFalse(watch.maintenance_active())
        handle = k32.CreateEventW(None, True, False, event_name)
        self.assertTrue(handle)
        try:
            self.assertTrue(watch.maintenance_active())
        finally:
            k32.CloseHandle(handle)
        self.assertFalse(watch.maintenance_active())
