"""Regression checks for failed recovery, uninstall and the tray's worker; all process operations are mocked."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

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
    t.agent, t.hwnd = Mock(enable=True, idle=False, status={}, unsupported={}, versions=[]), None
    def switch(enabled, **kwargs):
        t.agent.enable, t.agent.idle = enabled, not enabled
    t.agent.set_enabled.side_effect = switch
    t.wake = Mock()
    t.settings = {"enabled": True}
    t.desired_enabled = t.saved_enabled = True
    t.settings_error = ""
    t.stopping = t.rescan = False
    t.flyout = Mock()
    t.flyout.take_choice.return_value = None
    t.worker_error, t.dwm, t.started = "", ("ok", "Corrected"), 0.0
    t.icons = {"on": 1, "off": 2, "error": 3, "pending": 4}
    t.icon_added, t.shown = False, None
    t.taskbar_created = 0xC000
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

    def test_unwritable_log_does_not_hide_startup_error(self):
        with (patch.object(tray.Path, "open", side_effect=OSError("log locked")),
              patch.object(tray.ctypes.windll.user32, "MessageBoxW") as box):
            tray._startup_failure(RuntimeError("settings problem"))
        box.assert_called_once()
        self.assertIn("settings problem", box.call_args.args[1])

    def test_selecting_exit_in_the_menu_closes_the_tray_window(self):
        t = bare_tray()
        t.hwnd = 42
        with patch.object(tray, "user32") as ui:
            t.flyout.take_choice.side_effect = [None, (tray.ID_EXIT, "off"), None]
            t.menu()
            t.flyout.open.assert_called_once()
            t.wndproc(42, tray.WM_MENU_CLOSED, tray.ID_EXIT, 0)
            ui.DestroyWindow.assert_not_called()
            t.wndproc(42, tray.WM_MENU_CLOSED, 0, 0)
            t.wndproc(42, tray.WM_MENU_CLOSED, 0, 0)
        ui.DestroyWindow.assert_called_once_with(42)

    def test_cancel_or_owner_shutdown_discards_menu_action(self):
        t = bare_tray()
        for choice, stopping in ((0, False), (tray.ID_TOGGLE, True)):
            t.stopping = stopping
            t.flyout.take_choice.return_value = choice, "off"
            with patch.object(t, "apply_menu_choice") as apply:
                t.wndproc(42, tray.WM_MENU_CLOSED, 0, 0)
                apply.assert_not_called()

    def test_regular_refresh_also_consumes_a_completed_menu_reply(self):
        t = bare_tray()
        t.notify = Mock()
        t.flyout.take_choice.return_value = tray.ID_DWM, "off"
        t.wndproc(None, tray.WM_REFRESH, 0, 0)
        self.assertEqual(t.pending_dwm, "off")

    def test_menu_captures_the_desktop_action_behind_its_visible_label(self):
        t = bare_tray()
        for level, expected, label in (("down", "start", "Start"), ("off", "on", "Enable"),
                                       ("error", "on", "Retry"), ("ok", "off", "Disable")):
            with self.subTest(level=level):
                t.dwm = (level, "")
                commands, action = t.menu_commands()
                self.assertEqual({command.id for command in commands},
                                 {tray.ID_DWM, tray.ID_TOGGLE, tray.ID_RESCAN, tray.ID_LOG, tray.ID_DWM_LOG, tray.ID_EXIT})
                by_id = {command.id: command for command in commands}
                self.assertTrue(by_id[tray.ID_DWM].label.startswith(label))
                self.assertEqual(by_id[tray.ID_DWM].hint, {
                    "down": None, "off": "The screen will blink", "error": "The screen may blink", "ok": "The screen will blink"
                }[level])
                self.assertEqual([c.id for c in commands if c.separator_before], [tray.ID_TOGGLE, tray.ID_LOG, tray.ID_EXIT])
                self.assertTrue(all(c.icon for c in commands))
                self.assertEqual(action, expected)
                t.apply_menu_choice(tray.ID_DWM, action)
                self.assertEqual(t.pending_dwm, expected)
        t.desired_enabled = False
        self.assertEqual(t.menu_commands()[0][0].label, "Enable app correction")

    def test_menu_uses_structured_heading_and_body(self):
        t = bare_tray()
        t.menu()
        _, state, word, lines, commands, action, _ = t.flyout.open.call_args.args
        self.assertEqual((state, word), ("on", "On"))
        self.assertEqual(lines[0], "Desktop: Corrected")
        self.assertEqual(commands[0].label, "Disable app correction")
        self.assertEqual(action, "off")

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
        t.flyout.close.assert_called_once()

    def test_message_loop_failure_is_an_abnormal_exit(self):
        t = bare_tray()
        t.worker = Mock()
        with patch.object(tray.user32, "GetMessageW", return_value=-1):
            with self.assertRaises(OSError):
                t.run()
        self.assertTrue(t.stopping)


class TrayWorker(unittest.TestCase):
    """A round of the worker that fails must neither repeat its side effects nor go unnoticed."""

    def test_off_sleeps_until_desktop_poll_and_actions_wake_worker(self):
        t = bare_tray()
        t.notify = Mock()
        t.desired_enabled = t.saved_enabled = t.agent.enable = False
        t.agent.idle = True
        t.serve_desktop = Mock()
        t.wake.wait.side_effect = lambda _: setattr(t, "stopping", True)
        with patch.object(tray.user32, "PostMessageW"):
            t.worker()
        t.wake.wait.assert_called_once_with(tray.BROKER_POLL_S)
        for cmd in (tray.ID_RESCAN, tray.ID_DWM, tray.ID_TOGGLE):
            t.wake.reset_mock()
            t.apply_menu_choice(cmd, "on")
            t.wake.set.assert_called_once()
        self.assertTrue(t.desired_enabled)

    def test_failed_settings_save_retries_without_toggling_back_or_blocking_worker(self):
        t = bare_tray()
        t.desired_enabled = False
        rounds = []
        def serve():
            rounds.append((t.saved_enabled, t.summary()))
            t.stopping = len(rounds) == 3
        t.serve_desktop = serve
        failures = [OSError("settings.json is locked"), OSError("settings.json is locked"), None]
        with (patch.object(tray, "save_settings", side_effect=failures) as save,
              patch.object(tray.agent, "log") as log, patch.object(tray.time, "sleep"),
              patch.object(tray.user32, "PostMessageW")):
            t.worker()
        t.agent.set_enabled.assert_called_once_with(False)
        self.assertEqual(save.call_count, 3)
        self.assertEqual(t.agent.tick.call_count, 2)
        self.assertEqual([saved for saved, _ in rounds], [True, True, False])
        self.assertEqual([view[0] for _, view in rounds], ["error", "error", "off"])
        self.assertIn("settings.json is locked", rounds[0][1][2][-1])
        self.assertEqual(t.settings_error, "")
        self.assertEqual(t.worker_error, "")
        self.assertEqual([c.args[0] for c in log.call_args_list], [
            "fix disabled from tray", "settings save failed: OSError: settings.json is locked",
            "settings saved again",
        ])

    def test_click_during_worker_switch_is_not_lost(self):
        t = bare_tray()
        t.notify = Mock()
        t.toggle()

        def apply(enabled):
            if not enabled:
                t.toggle()  # simulate the UI changing its mind during the worker's operation
            t.agent.enable = enabled

        t.agent.set_enabled.side_effect = apply
        with patch.object(tray, "save_settings"), patch.object(tray.agent, "log"):
            t.converge_settings()
            self.assertTrue(t.desired_enabled)
            self.assertFalse(t.agent.enable)
            t.converge_settings()
        self.assertEqual(t.agent.set_enabled.call_args_list, [call(False), call(True)])
        self.assertTrue(t.agent.enable)
        self.assertTrue(t.saved_enabled)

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
        state, _, lines = shown[2]                 # after two failed rounds
        self.assertEqual(state, "error")
        self.assertIn("unresolved hold", lines[-1])
        self.assertEqual(shown[3][0], "on")        # after the round that ran through

    def test_format_tip_keeps_short_and_prioritizes_errors(self):
        short = ["HDR Gamma 2.2: On", "Desktop: Corrected · HDR on"]
        self.assertEqual(tray.format_tip(short), "\n".join(short))
        long_lines = [
            "HDR Gamma 2.2: Needs attention",
            "Desktop: Corrected · HDR on",
            "Edge 158.0.4370.33: Browser 1 · GPU 1 Corrected",
            "DeepSeek Harness: Browser 1 · GPU 1 Corrected",
            "Codex unsupported: setter signature matched 0 functions",
        ]
        tip = tray.format_tip(long_lines)
        self.assertLessEqual(len(tip), 127)
        self.assertIn("Codex unsupported", tip)

    def test_format_tip_counts_utf16_without_splitting_surrogate_pairs(self):
        tip = tray.format_tip(["Status", "\U0001f600" * 100])
        self.assertLessEqual(len(tip.encode("utf-16-le")) // 2, 127)
        self.assertTrue(tip.endswith("…"))
        data = tray.NOTIFYICONDATAW()
        data.szTip = tip  # the actual WCHAR[128] accepts it

    def test_summary_clears_stale_unsupported_and_deduplicates_rows(self):
        t = bare_tray()
        t.agent.versions = ["Edge 158"]
        t.agent.unsupported = {"Edge 158": "setter signature matched 0 functions"}
        t.agent.status = {
            10: ("Edge 158", "browser", False, "unsupported"),
            11: ("Edge 158", "gpu", False, "unsupported"),
        }
        state, _, lines = t.summary()
        self.assertEqual(state, "error")
        self.assertEqual([l for l in lines if "unsupported" in l], ["Edge 158 unsupported: setter signature matched 0 functions"])
        self.assertFalse(any("failed" in l for l in lines))
        # Once the unsupported app exits, the stale error disappears.
        t.agent.status.clear()
        state, _, lines = t.summary()
        self.assertEqual(state, "on")
        self.assertFalse(any("unsupported" in l for l in lines))

    def test_toggle_changes_desired_state_and_save_settings_is_atomic(self):
        t = bare_tray()
        t.notify = Mock()
        t.toggle()
        self.assertFalse(t.desired_enabled)
        t.toggle()
        self.assertTrue(t.desired_enabled)
        t.agent.set_enabled.assert_not_called()
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        with patch.object(tray, "SETTINGS", tmp):
            self.assertEqual(tray.load_settings(), {"enabled": True})
            tray.save_settings({"enabled": False})
            self.assertEqual(tray.load_settings(), {"enabled": False})
        self.assertEqual(tmp.read_text(), '{"enabled": false}')
        self.assertFalse(tmp.with_suffix(".tmp").exists())

    def test_bad_existing_settings_are_rejected_instead_of_enabling_the_fix(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        with patch.object(tray, "SETTINGS", tmp):
            for value in ("null", "[]", '{"enabled":"false"}', '{"enabled":0}', "{"):
                with self.subTest(value=value):
                    tmp.write_text(value, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "settings.json"):
                        tray.load_settings()


class TrayIcon(unittest.TestCase):
    def test_waiting_and_restore_have_a_distinct_icon_but_faults_win(self):
        t = bare_tray()
        t.dwm = ("pending", "Waiting for a safe time")
        self.assertEqual(t.summary()[:2], ("pending", "Desktop pending"))
        t.dwm, t.started = ("down", ""), time.monotonic()
        self.assertEqual(t.summary()[0], "pending")
        t.dwm = ("ok", "Corrected")
        t.desired_enabled = False
        self.assertEqual(t.summary()[:2], ("pending", "Restoring"))
        t.worker_error = "interrupted"
        self.assertEqual(t.summary()[0], "error")
        t.worker_error = ""
        t.agent.enable, t.agent.idle = False, True
        self.assertEqual(t.summary()[0], "off")

    def test_initial_add_failure_is_retried_without_a_status_change(self):
        t = bare_tray()
        with patch.object(tray.shell32, "Shell_NotifyIconW", side_effect=[0, 0, 1]) as notify:
            t.notify(tray.NIM_ADD)
            self.assertIsNone(t.shown)
            self.assertFalse(t.icon_added)
            t.wndproc(None, tray.WM_REFRESH, 0, 0)
            self.assertFalse(t.icon_added)
            t.wndproc(None, tray.WM_REFRESH, 0, 0)
            self.assertTrue(t.icon_added)
            t.wndproc(None, tray.WM_REFRESH, 0, 0)
        self.assertEqual([c.args[0] for c in notify.call_args_list], [tray.NIM_ADD] * 3)
        self.assertEqual(t.shown, t.summary())

    def test_modify_failure_readds_and_explorer_restart_invalidates_registration(self):
        t = bare_tray()
        t.load_icons = Mock()
        with patch.object(tray.shell32, "Shell_NotifyIconW", side_effect=[1, 0, 1, 0, 1]) as notify:
            t.notify(tray.NIM_ADD)
            t.toggle()
            self.assertTrue(t.icon_added)
            t.wndproc(None, t.taskbar_created, 0, 0)
            self.assertFalse(t.icon_added)
            t.wndproc(None, tray.WM_REFRESH, 0, 0)
            self.assertTrue(t.icon_added)
        self.assertEqual([c.args[0] for c in notify.call_args_list],
                         [tray.NIM_ADD, tray.NIM_MODIFY, tray.NIM_ADD, tray.NIM_ADD, tray.NIM_ADD])

    def test_delete_uses_only_icon_identity(self):
        t = bare_tray()
        t.icon_added = True
        t.summary = Mock(side_effect=AssertionError("no status needed"))
        with patch.object(tray.shell32, "Shell_NotifyIconW", return_value=1) as notify:
            t.notify(tray.NIM_DELETE)
            t.notify(tray.NIM_DELETE)
        self.assertEqual([c.args[0] for c in notify.call_args_list], [tray.NIM_DELETE])
        self.assertFalse(t.icon_added)


class DisabledAgent(unittest.TestCase):
    def setUp(self):
        self.agent = agent.Agent(enable=False, targets=[])
        self.journal = self.enterContext(patch.object(agent, "JOURNAL"))
        self.journal.exists.return_value = False
        self.procs = {42: (1, "app.exe")}
        self.scan = self.enterContext(patch.object(agent, "processes", return_value=self.procs))
        self.handle = self.enterContext(patch.object(self.agent, "handle", side_effect=self.finish))

    def finish(self, pid, procs):
        self.agent.done.add(pid)
        self.agent.status[pid] = ("X", "gpu", True, "restored")

    def test_one_snapshot_even_at_startup_then_idle_until_manual_retry_or_enable(self):
        a = self.agent
        a.tick()
        self.assertTrue(a.idle)
        self.assertFalse(a.status)
        self.procs[43] = (1, "app.exe")
        a.tick()
        self.scan.assert_called_once()
        self.handle.assert_called_once_with(42, self.procs)
        a.set_enabled(False, full=True)
        a.tick()
        self.assertTrue(a.idle)
        self.assertEqual(self.scan.call_count, 2)
        a.set_enabled(True)
        self.assertFalse(a.idle)
        a.tick()
        self.assertEqual(self.scan.call_count, 3)
        self.assertEqual(set(a.status), {42, 43})

    def test_unfinished_batch_keeps_retrying_but_ignores_new_apps_and_helpers(self):
        a = self.agent
        self.procs[44] = (42, "app.exe")
        a.waiting[44] = 42
        self.handle.side_effect = lambda pid, _: a.retry_at.update({pid: time.monotonic() + 10})
        a.tick()
        self.assertFalse(a.idle)
        self.procs[43] = (1, "app.exe")
        a.tick()
        self.assertFalse(a.idle)
        self.handle.side_effect = self.finish
        a.retry_at[42] = 0
        a.tick()
        self.assertTrue(a.idle)
        self.assertEqual([c.args[0] for c in self.handle.call_args_list], [42, 42])

    def test_failed_restore_remains_visible_until_target_exits(self):
        a = self.agent
        a.done.add(42)
        a.status[42] = ("X", "gpu", False, "failed")
        a.tick()
        self.assertFalse(a.idle)
        self.assertIn(42, a.status)
        self.procs.clear()
        a.tick()
        self.assertTrue(a.idle)
        self.assertFalse(a.status)

    def test_idle_still_checks_recovery_journal(self):
        self.agent.tick()
        self.journal.exists.return_value = True
        with patch.object(agent, "recover_suspended", side_effect=OSError("unresolved hold")):
            with self.assertRaises(OSError):
                self.agent.tick()
        self.scan.assert_called_once()

    def test_uninstaller_retains_results_and_retry_semantics(self):
        self.agent.strict_restore = True
        self.agent.tick()
        self.assertFalse(self.agent.idle)
        self.assertIn(42, self.agent.status)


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
            state, _, lines = t.summary()
            self.assertEqual(state, "error")
            self.assertTrue(any("101" in line and "Could not determine process role" in line for line in lines))
            self.assertFalse(any("No supported apps" in line for line in lines))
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
