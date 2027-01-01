"""Run a controllable menu worker on real pipes without dispatching HDR operations."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import flyout_client
from flyout_anchor import Anchor


WORKER = """
import json, sys, time
def reply(kind, request_id, choice=None):
    print(json.dumps(dict(kind=kind, requestId=request_id, choice=choice)), flush=True)
active = None
with open(sys.argv[1], "a", encoding="utf-8") as trace:
    for line in sys.stdin:
        trace.write(line)
        trace.flush()
        message = json.loads(line)
        request_id = message["requestId"]
        if message["op"] == "dismiss":
            if active and active[0] == request_id and active[1] != "ignore dismiss":
                reply("choice", request_id, 0)
                active = None
            continue
        behavior = message["menu"]["lines"][0]
        if behavior == "eof":
            sys.exit(7)
        if behavior == "no shown":
            continue
        if behavior == "stale shown":
            reply("shown", request_id - 1)
            continue
        if behavior == "slow hold":
            time.sleep(0.1)
        if behavior == "stderr":
            print("x" * 100000, file=sys.stderr, flush=True)
        reply("shown", request_id)
        if behavior == "eof after shown":
            sys.exit(7)
        if behavior in ("hold", "slow hold", "ignore dismiss", "wait for shutdown"):
            active = request_id, behavior
        elif behavior == "stale choice":
            reply("choice", request_id - 1, 6)
        elif behavior == "bad":
            print("bad", flush=True)
        elif behavior == "bool choice":
            reply("choice", request_id, True)
        else:
            reply("choice", request_id, int(behavior) if behavior != "stderr" else 0)
    if active and active[1] == "wait for shutdown":
        reply("choice", active[0], 6)
"""


class MenuHost(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.trace = Path(tmp) / "requests.jsonl"
        self.workers = []
        self.notified = threading.Event()
        self.log = Mock()
        self.grant = Mock()
        anchor = Anchor((30, 80, 40, 90), (0, 0, 100, 100), (0, 0, 100, 80), "bottom", 80, 96)
        self.enterContext(patch.object(flyout_client, "get_anchor", return_value=anchor))
        popen = subprocess.Popen

        def spawn(_exe, **kwargs):
            proc = popen([sys.executable, "-u", "-c", WORKER, str(self.trace)], **kwargs)
            self.workers.append(proc)
            return proc

        self.enterContext(patch.object(flyout_client.subprocess, "Popen", side_effect=spawn))
        self.host = flyout_client.FlyoutHost(self.notified.set, self.log)
        self.addCleanup(self.host.close)

    def open(self, reply, action="off"):
        commands = [flyout_client.MenuCommand(6, "Disable desktop correction", "\uE7F4",
                                            hint="The screen will blink", separator_before=True)]
        self.host.open(123, "on", "On", [reply], commands, action, self.grant)

    def choice(self):
        self.assertTrue(self.notified.wait(3), "the worker did not notify the tray")
        self.notified.clear()
        return self.host.take_choice()

    def wait_shown(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.host.pending.shown:
                return
            if self.notified.is_set():
                self.fail("the renderer replied without keeping the menu open")
            time.sleep(0.01)
        self.fail("the renderer did not acknowledge opening")

    def requests(self):
        return [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]

    def test_prewarm_reuses_worker_and_ignores_click_before_choice_is_consumed(self):
        self.host.start()
        self.host.start()
        self.open("6")
        self.assertTrue(self.notified.wait(3))
        self.open("0", "duplicate before the tray consumes the previous choice")
        self.assertEqual(self.choice(), (6, "off"))
        self.assertIsNone(self.host.take_choice())
        self.open("0", "on")
        self.assertEqual(self.choice(), (0, "on"))
        self.assertEqual(len(self.workers), 1)
        self.assertEqual([c.args[0] for c in self.grant.call_args_list], [self.workers[0].pid] * 2)
        requests = self.requests()
        self.assertEqual([r["menu"]["lines"] for r in requests], [["6"], ["0"]])
        self.assertEqual([r["op"] for r in requests], ["open", "open"])
        self.assertNotEqual(requests[0]["requestId"], requests[1]["requestId"])
        self.assertEqual(requests[0]["menu"]["status"], "On")
        self.assertEqual(requests[0]["menu"]["commands"], [{
            "id": 6, "label": "Disable desktop correction", "icon": "\uE7F4", "hint": "The screen will blink", "separatorBefore": True,
        }])

    def test_shown_stays_open_without_timeout_and_second_click_dismisses(self):
        self.host.start()
        with patch.object(flyout_client, "SHOW_TIMEOUT_S", 0.5):
            self.open("hold")
            self.wait_shown()
            self.assertFalse(self.notified.wait(0.6), "an open menu must not expire")
            self.open("not a new menu")
            self.assertEqual(self.choice(), (0, "off"))
        self.assertEqual(len(self.workers), 1)
        self.open("6", "on")
        self.assertEqual(self.choice(), (6, "on"))
        requests = self.requests()
        self.assertEqual([r["op"] for r in requests], ["open", "dismiss", "open"])
        self.assertEqual(requests[0]["requestId"], requests[1]["requestId"])

    def test_immediate_second_click_cannot_overtake_open(self):
        self.open("slow hold")
        self.open("duplicate")
        self.open("third click")
        self.assertEqual(self.choice(), (0, "off"))
        self.assertEqual([r["op"] for r in self.requests()], ["open", "dismiss"])

    def test_missing_open_acknowledgement_recovers_on_next_click(self):
        with patch.object(flyout_client, "SHOW_TIMEOUT_S", 0.5):
            self.open("no shown")
            self.assertEqual(self.choice(), (0, "off"))
        self.assertIsNotNone(self.workers[0].poll())
        self.assertTrue(any("did not acknowledge opening" in str(c) for c in self.log.call_args_list))
        self.open("6", "on")
        self.assertEqual(self.choice(), (6, "on"))
        self.assertEqual(len(self.workers), 2)

    def test_unresponsive_dismissal_is_bounded_only_after_user_asks_to_close(self):
        self.open("ignore dismiss")
        self.wait_shown()
        with patch.object(flyout_client, "DISMISS_TIMEOUT_S", 0.3):
            self.host.dismiss()
            self.assertEqual(self.choice(), (0, "off"))
        self.assertIsNotNone(self.workers[0].poll())
        self.assertTrue(any("did not acknowledge dismissal" in str(c) for c in self.log.call_args_list))

    def test_unknown_or_malformed_command_is_cancelled(self):
        for reply in ("5", "bad", "bool choice", "stale shown", "stale choice"):
            with self.subTest(reply=reply):
                self.open(reply)
                self.assertEqual(self.choice(), (0, "off"))
                self.assertIsNone(self.host.take_choice())
        self.assertTrue(self.log.called)

    def test_stderr_is_drained_while_waiting_for_acknowledgement(self):
        self.open("stderr")
        self.assertEqual(self.choice(), (0, "off"))
        self.assertTrue(self.log.called)
        self.assertIsNone(self.workers[0].poll())

    def test_new_worker_after_eof_uses_only_its_own_choice(self):
        self.open("eof")
        self.assertEqual(self.choice(), (0, "off"))
        self.assertEqual(self.workers[0].wait(3), 7)
        self.open("6", "on")
        self.assertEqual(self.choice(), (6, "on"))
        self.assertEqual(len(self.workers), 2)
        self.assertNotEqual(self.workers[0].pid, self.workers[1].pid)
        self.assertIsNone(self.host.take_choice())

    def test_eof_after_showing_restarts_worker(self):
        self.open("eof after shown")
        self.assertEqual(self.choice(), (0, "off"))
        self.assertEqual(self.workers[0].wait(3), 7)
        self.open("0")
        self.assertEqual(self.choice(), (0, "off"))
        self.assertEqual(len(self.workers), 2)

    def test_tray_shutdown_closes_child_and_discards_late_reply(self):
        self.open("wait for shutdown")
        self.wait_shown()
        self.host.close()
        self.workers[0].wait(3)
        self.assertIsNone(self.host.take_choice())
        self.assertFalse(self.notified.is_set())
        self.open("0", "new window")
        self.assertEqual(self.choice(), (0, "new window"))
