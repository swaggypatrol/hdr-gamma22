"""Keep the Fluent renderer warm. Opening is bounded; waiting for a user's choice is not."""
import json
import subprocess
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from flyout_anchor import get_anchor


EXE = Path(__file__).resolve().parent / "flyout/bin/installed/HdrFlyout.exe"
SHOW_TIMEOUT_S = 1.5
DISMISS_TIMEOUT_S = 2.0  # only after the tray explicitly asked the visible menu to close


@dataclass(frozen=True)
class MenuCommand:
    id: int
    label: str
    icon: str
    hint: str | None = None
    separator_before: bool = False

    def wire(self):
        return dict(id=self.id, label=self.label, icon=self.icon, hint=self.hint,
                    separatorBefore=self.separator_before)


@dataclass
class _Pending:
    request_id: int
    process: subprocess.Popen
    action: str
    commands: set[int]
    sent: threading.Event = field(default_factory=threading.Event)
    shown: bool = False
    result: tuple[int, str, Exception | None] | None = None
    show_timer: threading.Timer | None = None
    dismiss_timer: threading.Timer | None = None

    def cancel_timers(self):
        for timer in (self.show_timer, self.dismiss_timer):
            if timer is not None:
                timer.cancel()


class FlyoutHost:
    def __init__(self, notify, log):
        self.notify = notify
        self.log = log
        self.process = None
        self.pending = None
        self._serial = 0
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._stderr_thread = None

    def start(self):
        if self.process is not None:
            if self.process.poll() is None:
                return
            self.close()
        self.process = subprocess.Popen([str(EXE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        self._stderr_thread = threading.Thread(target=self._drain_errors, args=(self.process,),
                                               name="tray-menu-log", daemon=True)
        self._stderr_thread.start()

    def _drain_errors(self, process):
        # Never let an unread stderr pipe prevent the renderer from exiting.
        try:
            for line in process.stderr:
                self.log(f"tray menu: {line.rstrip()}")
        except (OSError, ValueError):
            pass

    def _send(self, pending, message):
        line = json.dumps(message) + "\n"
        with self._write_lock:
            pending.process.stdin.write(line)
            pending.process.stdin.flush()

    @staticmethod
    def _read(pending, kind):
        line = pending.process.stdout.readline()
        if not line:
            raise EOFError("menu process closed the reply pipe")
        reply = json.loads(line)
        if (not isinstance(reply, dict) or reply.get("kind") != kind
                or type(reply.get("requestId")) is not int or reply["requestId"] != pending.request_id):
            raise ValueError(f"unexpected menu reply (expected {kind} for request {pending.request_id})")
        return reply

    def _finish(self, pending, choice=0, error=None, *, if_not_shown=False):
        with self._lock:
            if self.pending is not pending or pending.result is not None or (if_not_shown and pending.shown):
                return
            pending.cancel_timers()
            pending.result = choice, pending.action, error
            self.notify()

    def _exchange(self, pending, message):
        try:
            try:
                self._send(pending, message)
            finally:
                pending.sent.set()
            self._read(pending, "shown")
            with self._lock:
                if self.pending is not pending or pending.result is not None:
                    return
                pending.shown = True
                pending.show_timer.cancel()
            reply = self._read(pending, "choice")  # the menu can stay open as long as the user wants
            choice = reply.get("choice")
            if type(choice) is not int or (choice and choice not in pending.commands):
                raise ValueError(f"unknown menu command {choice!r}")
            self._finish(pending, choice)
        except (OSError, EOFError, ValueError) as error:
            self._finish(pending, error=error)

    def open(self, hwnd, state, status, lines, commands, dwm_action, allow_foreground):
        if self.pending is not None:
            self.dismiss()
            return
        anchor = get_anchor(hwnd)
        self.start()
        process = self.process
        allow_foreground(process.pid)
        self._serial += 1
        pending = _Pending(self._serial, process, dwm_action, {c.id for c in commands})
        message = dict(op="open", requestId=pending.request_id,
                       menu=dict(asdict(anchor), state=state, status=status, lines=lines,
                                 commands=[c.wire() for c in commands]))
        with self._lock:
            self.pending = pending
            pending.show_timer = threading.Timer(
                SHOW_TIMEOUT_S, self._finish, args=(pending,),
                kwargs=dict(error=TimeoutError("menu did not acknowledge opening"), if_not_shown=True))
            pending.show_timer.daemon = True
            pending.show_timer.start()
        threading.Thread(target=self._exchange, args=(pending, message),
                         name="tray-menu", daemon=True).start()

    def dismiss(self):
        with self._lock:
            pending = self.pending
            if pending is None or pending.result is not None or pending.dismiss_timer is not None:
                return
            pending.dismiss_timer = threading.Timer(
                DISMISS_TIMEOUT_S, self._finish, args=(pending,),
                kwargs=dict(error=TimeoutError("menu did not acknowledge dismissal")))
            pending.dismiss_timer.daemon = True
            pending.dismiss_timer.start()

        def send_dismiss():
            # An immediate second click must not overtake the open message.
            pending.sent.wait()
            with self._lock:
                if self.pending is not pending or pending.result is not None:
                    return
            try:
                self._send(pending, dict(op="dismiss", requestId=pending.request_id))
            except (OSError, ValueError) as error:
                self._finish(pending, error=error)

        threading.Thread(target=send_dismiss, name="tray-menu-dismiss", daemon=True).start()

    def take_choice(self):
        with self._lock:
            if self.pending is None or self.pending.result is None:
                return None
            choice, action, error = self.pending.result
            self.pending = None
        if error is not None:
            self.log(f"tray menu failed: {error}")
            self.close(abort=isinstance(error, TimeoutError))
        return choice, action

    def close(self, *, abort=False):
        with self._lock:
            process, self.process = self.process, None
            if self.pending is not None:
                self.pending.cancel_timers()
            self.pending = None
            stderr, self._stderr_thread = self._stderr_thread, None
        if process is None:
            return

        def close_input():
            try:
                process.stdin.close()  # EOF reaches the dispatcher even while a menu is visible.
            except (OSError, ValueError):
                pass

        # A failed renderer may be stuck in a pipe read/write. Kill only this owned
        # menu child on error; never wait on a locked stdin before the bounded wait.
        if abort and process.poll() is None:
            process.kill()
        closer = threading.Thread(target=close_input, name="tray-menu-eof", daemon=True)
        closer.start()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        closer.join()
        if stderr is not None:
            stderr.join()
        if process.returncode:
            self.log(f"tray menu exited with code {process.returncode}")
        process.stdout.close()
        process.stderr.close()
