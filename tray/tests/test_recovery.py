"""Regression checks for failed recovery, uninstall and the tray's worker; all process operations are mocked."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import tray


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.record = Path(tmp) / "suspended.json"
        self.enterContext(patch.object(agent, "JOURNAL", self.record))
        self.enterContext(patch.object(agent, "log"))
        self.proc = Mock(pid=42)
        self.proc.created.return_value = 123
        self.open = self.enterContext(patch.object(agent, "Proc", return_value=self.proc))
        agent.journal_hold(self.proc)

    def test_access_denied_blocks_next_tick_without_overwriting_record(self):
        original = self.record.read_bytes()
        self.open.side_effect = OSError(5, "access denied")
        with patch.object(agent, "processes") as enumerate_pids:
            with self.assertRaises(OSError):
                agent.Agent(targets=[]).tick()
            enumerate_pids.assert_not_called()
        with self.assertRaises(FileExistsError):
            agent.journal_hold(self.proc)
        self.assertEqual(self.record.read_bytes(), original)

    def test_resume_failure_can_be_retried(self):
        self.proc.resume.side_effect = [OSError("resume failed"), None]
        with self.assertRaises(OSError):
            agent.recover_suspended()
        self.assertTrue(self.record.exists())
        agent.recover_suspended()
        self.assertEqual(self.proc.resume.call_count, 2)
        self.assertFalse(self.record.exists())

    def test_reused_pid_is_not_resumed(self):
        self.proc.created.return_value = 124
        agent.recover_suspended()
        self.proc.resume.assert_not_called()
        self.assertFalse(self.record.exists())

    def test_vanished_pid_releases_record(self):
        self.open.side_effect = OSError(87, "process gone")
        agent.recover_suspended()
        self.assertFalse(self.record.exists())

    def test_restore_exit_code_tracks_target_outcome(self):
        self.record.unlink()
        worker = agent.Agent(targets=[])
        with (patch.object(agent, "Agent", return_value=worker),
              patch.object(agent.k32, "CreateMutexW", return_value=1),
              patch.object(agent.ctypes, "get_last_error", return_value=0),
              patch.object(worker, "tick")):
            worker.status[42] = ("Edge", "gpu", False, "unsupported")
            self.assertEqual(agent.main(["agent.py", "restore"]), 1)
            worker.status[42] = ("Edge", "gpu", True, "restored")
            self.assertEqual(agent.main(["agent.py", "restore"]), 0)


class Resume(unittest.TestCase):
    """A target can die while it is held: about once every few days in the log."""

    def held(self, exited):
        p = agent.Proc.__new__(agent.Proc)
        p.pid, p.h = 42, None
        self.enterContext(patch.object(agent.ntdll, "NtResumeProcess", return_value=-0x3FFFFEF6))  # 0xC000010A: terminating
        self.enterContext(patch.object(agent.Proc, "exited", return_value=exited))
        return p

    def test_process_that_ended_while_held_needs_no_resume(self):
        self.held(exited=True).resume()   # raising here left its suspended.json behind

    def test_live_process_that_cannot_be_resumed_is_an_error(self):
        with self.assertRaises(OSError):
            self.held(exited=False).resume()


def bare_tray():
    """A Tray without window, icon or settings file, whose agent is a mock with nothing running."""
    t = tray.Tray.__new__(tray.Tray)
    t.agent, t.hwnd = Mock(enable=True, status={}, unsupported={}, versions=[]), None
    t.stopping = t.pending_toggle = t.rescan = False
    t.worker_error, t.dwm, t.started = "", ("ok", "已修正"), 0.0
    return t


class TrayExit(unittest.TestCase):
    """Leaving the tray must not end the process with a target still suspended."""

    def test_runtime_exception_writes_a_traceback_and_returns_failure(self):
        log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "edge-gamma22.log"
        with (patch.object(tray.k32, "CreateMutexW", return_value=1),
              patch.object(tray.ctypes, "get_last_error", return_value=0),
              patch.object(tray.user32, "SetProcessDpiAwarenessContext"),
              patch.object(agent, "recover_suspended"),
              patch.object(agent, "LOG", log), patch.object(sys, "stdout", None),
              patch.object(tray, "Tray") as ctor):
            ctor.return_value.agent.targets = []
            ctor.return_value.run.side_effect = RuntimeError("simulated loop failure")
            self.assertEqual(tray.main(), 1)
        text = log.read_text(encoding="utf-8")
        self.assertIn("Traceback (most recent call last):", text)
        self.assertIn("tray.run()", text)
        self.assertIn("RuntimeError: simulated loop failure", text)
        self.assertNotIn("tray exited", text)

    def test_selecting_exit_in_the_menu_closes_the_tray_window(self):
        t = bare_tray()
        t.hwnd = 42
        with patch.object(tray, "user32") as ui:
            ui.TrackPopupMenu.return_value = tray.ID_EXIT
            t.menu()
        ui.DestroyWindow.assert_called_once_with(42)

    def test_exit_asked_while_waiting_for_the_broker_starts_no_patch(self):
        t = bare_tray()
        def busy_broker():
            t.stopping = True
        t.serve_desktop = busy_broker
        t.worker()
        t.agent.tick.assert_not_called()

    def test_run_returns_only_after_the_worker_has_finished(self):
        t = bare_tray()
        finished = []
        def worker():
            while not t.stopping:
                time.sleep(0.01)
            time.sleep(0.2)  # a patch still in progress
            finished.append(True)
        t.worker = worker
        with patch.object(tray.user32, "GetMessageW", return_value=0):
            t.run()
        self.assertEqual(finished, [True])

    def test_message_loop_failure_is_an_abnormal_exit(self):
        t = bare_tray()
        t.worker = Mock()
        with patch.object(tray.user32, "GetMessageW", return_value=-1):
            with self.assertRaises(OSError):
                t.run()
        self.assertTrue(t.stopping)


class TrayWorker(unittest.TestCase):
    """A round of the worker that fails must neither repeat its side effects nor go unnoticed."""

    def test_failed_settings_save_does_not_toggle_back(self):
        t = bare_tray()
        t.settings, t.pending_toggle = {}, True
        def stop():
            t.stopping = True
        t.serve_desktop = stop
        with (patch.object(tray, "save_settings", side_effect=[OSError("settings.json is locked"), None]),
              patch.object(tray.agent, "log"), patch.object(tray.time, "sleep")):
            t.worker()
        t.agent.set_enabled.assert_called_once()   # a second call would have switched the fix back

    def test_fault_that_stays_is_logged_once_and_shown_until_it_clears(self):
        t = bare_tray()
        t.agent.tick.side_effect = [OSError("unresolved hold"), OSError("unresolved hold"), None]
        shown = []
        def serve():
            shown.append(t.summary())
            t.stopping = len(shown) > 3
        t.serve_desktop = serve
        with patch.object(tray.agent, "log") as log, patch.object(tray.time, "sleep"):
            t.worker()
        self.assertEqual([call.args[0] for call in log.call_args_list],
                         ["worker error: OSError: unresolved hold", "worker running again"])
        state, lines = shown[2]                    # after two failed rounds
        self.assertEqual(state, "error")
        self.assertIn("unresolved hold", lines[-1])
        self.assertEqual(shown[3][0], "on")        # after the round that ran through

    def test_format_tip_keeps_short_and_prioritizes_errors(self):
        short = ["HDR Gamma 2.2：开", "桌面：已修正 · HDR 开"]
        self.assertEqual(tray.format_tip(short), "\n".join(short))
        long_lines = [
            "HDR Gamma 2.2：需要处理",
            "桌面：已修正 · HDR 开",
            "Edge 158.0.4370.33：浏览器 1 · GPU 1 已修正",
            "DeepSeek Harness：浏览器 1 · GPU 1 已修正",
            "Codex 不支持: setter signature matched 0 functions",
        ]
        tip = tray.format_tip(long_lines)
        self.assertLessEqual(len(tip), 127)
        self.assertIn("Codex 不支持", tip)

    def test_summary_clears_stale_unsupported_and_deduplicates_rows(self):
        t = bare_tray()
        t.agent.versions = ["Edge 158"]
        t.agent.unsupported = {"Edge 158": "setter signature matched 0 functions"}
        t.agent.status = {
            10: ("Edge 158", "browser", False, "unsupported"),
            11: ("Edge 158", "gpu", False, "unsupported"),
        }
        state, lines = t.summary()
        self.assertEqual(state, "error")
        self.assertEqual([l for l in lines if "不支持" in l], ["Edge 158 不支持: setter signature matched 0 functions"])
        self.assertFalse(any("失败" in l for l in lines))
        # Once the unsupported app exits, the stale error disappears.
        t.agent.status.clear()
        state, lines = t.summary()
        self.assertEqual(state, "on")
        self.assertFalse(any("不支持" in l for l in lines))

    def test_toggle_flips_pending_toggle_and_save_settings_is_atomic(self):
        t = bare_tray()
        t.notify = Mock()
        t.toggle()
        self.assertTrue(t.pending_toggle)
        t.toggle()
        self.assertFalse(t.pending_toggle)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        with patch.object(tray, "SETTINGS", tmp):
            tray.save_settings({"enabled": False})
        self.assertEqual(tmp.read_text(), '{"enabled": false}')
        self.assertFalse(tmp.with_suffix(".tmp").exists())


class AgentResilience(unittest.TestCase):
    def test_unknown_role_is_reported_and_can_be_retried_from_the_menu(self):
        import targets
        tgt = targets.parse([{"name": "X", "exe": "x.exe", "dirs": ["C:\\Program Files\\Xapp\\"], "module": ""}])[0]
        a = agent.Agent(targets=[tgt])
        proc = Mock()
        proc.image.return_value = r"C:\Program Files\Xapp\x.exe"
        proc.command_line.return_value = ""
        proc.exited.return_value = False
        processes = {101: (1, "x.exe")}
        t = bare_tray()
        t.agent = a
        with (patch.object(agent, "Proc", return_value=proc),
              patch.object(agent, "log"),
              patch.object(agent, "processes", return_value=processes),
              patch.object(agent, "JOURNAL") as journal):
            journal.exists.return_value = False
            for _ in range(59):
                a.tick()
            self.assertNotIn(101, a.done)
            a.tick()
            self.assertIn(101, a.done)
            state, lines = t.summary()
            self.assertEqual(state, "error")
            self.assertTrue(any("101" in line and "无法确认进程角色" in line for line in lines))
            self.assertFalse(any("没有目标应用" in line for line in lines))
            a.tick()
            self.assertEqual(proc.command_line.call_count, 60)

            a.set_enabled(a.enable, full=True)
            a.tick()
            self.assertNotIn(101, a.done)
            self.assertEqual(a.attempts[101], 1)
            proc.command_line.return_value = "x.exe --type=renderer"
            a.tick()
            self.assertIn(101, a.done)
            self.assertNotIn(101, a.status)
            self.assertEqual(t.summary()[0], "on")
        proc.suspend.assert_not_called()
        self.assertEqual(proc.close.call_count, proc.command_line.call_count)

    def test_full_rescan_clears_failed_plans_only(self):
        a = agent.Agent(targets=[])
        a.plans = {("bad.dll", 1, 1): None, ("good.dll", 2, 2): {"gpu": {}}}
        a.unsupported = {"BadApp": "transient error"}
        a.set_enabled(True, full=True)
        self.assertEqual(a.plans, {("good.dll", 2, 2): {"gpu": {}}})
        self.assertEqual(a.unsupported, {})
