"""Exercise Electron discovery with local package fixtures and fake process snapshots."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import targets


class ElectronDiscovery(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.image = root / "Example.exe"
        self.resources = root / "resources"
        self.resources.mkdir()
        for file in ("icudtl.dat", "resources.pak", "v8_context_snapshot.bin", "resources/app.asar"):
            (root / file).touch()
        self.snapshot = {10: (1, "example.exe"), 11: (10, "example.exe")}
        self.procs = {}
        for pid, args in [(10, ""), (11, "--type=gpu-process"), (12, "--type=renderer"), (13, "--node")]:
            p = self.procs[pid] = Mock(pid=pid)
            p.image.return_value = str(self.image)
            p.command_line.return_value = f'"{self.image}" {args}'
            p.created.return_value = pid
        self.open = self.enterContext(patch.object(agent, "Proc", side_effect=lambda pid, access: self.procs[pid]))
        self.session = self.enterContext(patch.object(agent, "session_id", return_value=2))
        self.enterContext(patch.object(agent.k32, "GetDriveTypeW", return_value=3))
        self.enterContext(patch.object(agent, "processes", return_value=self.snapshot))
        self.app = agent.Agent()

    def test_legacy_and_disabled_config_never_opt_in_by_accident(self):
        config = self.image.with_suffix(".json")
        for suffix in ("", ', "auto_electron": false'):
            config.write_text('{"targets": []' + suffix + '}')
            self.assertEqual(targets.load_config(config), ([], False))
        config.write_text('{"targets": [], "auto_electron": "false"}')
        with self.assertRaisesRegex(ValueError, "auto_electron"):
            targets.load(config)

    def test_unpackaged_chromium_cef_and_incomplete_layouts_are_skipped(self):
        (self.resources / "app.asar").unlink()
        self.assertIsNone(targets.electron_app(self.image))
        (self.resources / "app").mkdir()
        (self.resources / "app/package.json").touch()
        self.assertTrue(targets.electron_app(self.image).embedded)
        (self.image.parent / "chrome.dll").touch()
        self.assertEqual(targets.electron_app(self.image).module, "chrome.dll")
        (self.image.parent / "libcef.dll").touch()
        self.assertIsNone(targets.electron_app(self.image))
        (self.image.parent / "libcef.dll").unlink()
        (self.image.parent / "icudtl.dat").unlink()
        self.assertIsNone(targets.electron_app(self.image))

    def test_new_gpu_after_launch_and_restart_only_queries_new_pairs(self):
        child = self.snapshot.pop(11)
        self.assertEqual(self.app.running(), {})
        self.snapshot[11] = child
        self.assertEqual(set(self.app.running()), {10, 11})
        self.assertEqual(self.app.target_for(self.procs[10], str(self.image)).name, "Example")
        self.assertIsNone(self.app.target_for(self.procs[11], str(self.resources / self.image.name)))
        self.procs[11].created.return_value += 1
        self.assertIsNone(self.app.target_for(self.procs[11], str(self.image)))
        self.assertTrue(all(c.args[1] == 0x1000 for c in self.open.call_args_list))
        self.open.reset_mock()
        self.app.running()
        self.open.assert_not_called()
        del self.snapshot[11]
        self.assertEqual(set(self.app.running()), {10})
        self.procs[21] = self.procs[11]
        self.snapshot[21] = child
        self.assertEqual(set(self.app.running()), {10, 21})
        self.snapshot.clear()
        self.assertFalse(self.app.running())
        self.assertFalse(self.app.detected)
        self.assertFalse(self.app.checks_left)

    def test_startup_race_retries_and_manual_rescan_reopens_exhausted_pairs(self):
        cmd = self.procs[11].command_line
        cmd.side_effect = ["", "--type=gpu-process"]
        self.assertFalse(self.app.running())
        self.assertEqual(set(self.app.running()), {10, 11})
        app = agent.Agent()
        cmd.reset_mock()
        cmd.side_effect = PermissionError()
        for _ in range(agent.MAX_ATTEMPTS + 2):
            self.assertFalse(app.running())
        self.assertEqual(cmd.call_count, agent.MAX_ATTEMPTS)
        cmd.side_effect = None
        app.set_enabled(True, full=True)
        self.assertEqual(set(app.running()), {10, 11})

    def test_renderer_confirms_browser_but_only_gpu_and_browser_are_handled(self):
        self.snapshot[12] = self.snapshot[13] = self.snapshot.pop(11)
        self.assertEqual(set(self.app.running()), {10})
        self.snapshot[11] = (10, "example.exe")
        with patch.object(self.app, "handle") as handle, patch.object(agent, "JOURNAL") as journal:
            journal.exists.return_value = False
            for enabled in (True, False):
                self.app.set_enabled(enabled)
                self.app.tick()
                self.assertEqual([c.args[0] for c in handle.call_args_list], [10, 11])
                handle.reset_mock()

    def test_configured_names_cannot_fall_through_even_at_other_paths(self):
        for enabled in (True, False):
            rule = targets.Target("Example", "example.exe", ("c:\\elsewhere\\",), "", enabled)
            with patch.object(targets, "load_config", return_value=([rule], True)):
                app = agent.Agent()
            self.assertEqual(bool(app.running()), enabled)
            self.assertIsNone(app.target_for(self.procs[10], str(self.image)))
        self.open.assert_not_called()

    def test_foreign_session_inaccessible_mismatched_or_older_child_is_ignored(self):
        self.session.side_effect = lambda pid: 3 if pid == 11 else 2
        self.assertFalse(self.app.running())
        self.open.assert_not_called()
        self.session.side_effect = None
        self.procs[11].image.side_effect = PermissionError()
        self.assertFalse(agent.Agent().running())
        self.procs[11].image.side_effect = None
        self.procs[11].image.return_value = str(self.resources / self.image.name)
        self.assertFalse(agent.Agent().running())
        self.procs[11].image.return_value = str(self.image)
        self.procs[11].created.return_value = 9
        self.assertFalse(agent.Agent().running())

    def test_unsupported_auto_build_warns_but_does_not_block_uninstall(self):
        self.image.touch()
        self.open.side_effect = lambda pid, access=None: self.procs[pid]
        for p in self.procs.values():
            p.module.return_value = (1, self.image)
            p.exited.return_value = False
        with (patch.object(agent.resolve, "resolve", side_effect=agent.resolve.ResolveError("unknown")),
              patch.object(agent, "log"), patch.object(agent, "JOURNAL") as journal):
            journal.exists.return_value = False
            self.app.tick()
            self.assertEqual(self.app.status[10][3], "unsupported")
            restore = agent.Agent(enable=False)
            restore.strict_restore = True
            restore.tick()
            self.assertEqual(restore.done, {10, 11})
            self.assertFalse(restore.status)
            for p in self.procs.values():
                p.suspend.assert_not_called()
