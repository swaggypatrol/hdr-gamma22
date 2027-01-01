"""hdr-gamma22's one front end: a tray icon.

It does two jobs. It is the console for the broker (..\\broker, the DWM supervisor), which
it reaches over a named pipe; and it runs the application agent itself (Edge and the other
Chromium apps in targets.json). It is started elevated by the scheduled task that
install.ps1 registers: an ordinary process may not open an application that was started as
administrator, and such an application would otherwise be left half patched.

A click (either button) shows the status of both halves and the menu. Nothing is switched by
the click itself: toggling the application fix re-processes every running app, and switching
the desktop half restarts DWM, so both are deliberate menu choices.
Icon: γ = everything on, γ in a broken ring = waiting, γ in a grey disc = some part switched off,
γ in a grey triangle = some part needs attention.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import traceback
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _startup_failure(error: BaseException) -> None:
    """pythonw has no console: without this a missing package means a silent no-show."""
    try:
        with (HERE / "edge-gamma22.log").open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} tray could not start - "
                    f"{type(error).__name__}: {error}\n{traceback.format_exc()}\n")
    except OSError:
        pass  # a locked log must not hide a startup error
    ctypes.windll.user32.MessageBoxW(
        None, f"HDR Gamma 2.2 could not start:\n{type(error).__name__}: {error}\n\n"
              f"Check requirements.txt and edge-gamma22.log for details.", "edge-gamma22", 0x30)


try:
    # NumPy loads OpenBLAS through agent -> resolve. This tray needs no BLAS
    # thread pool. Restore the environment before launching any child process.
    _previous_threads = os.environ.get("OPENBLAS_NUM_THREADS")
    try:
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
        import agent
    finally:
        if _previous_threads is None:
            os.environ.pop("OPENBLAS_NUM_THREADS", None)
        else:
            os.environ["OPENBLAS_NUM_THREADS"] = _previous_threads
    import broker
    from flyout_client import FlyoutHost, MenuCommand
    import icons
except Exception as _e:  # capstone / numpy missing, or targets.json malformed
    _startup_failure(_e)
    raise SystemExit(1)

SETTINGS = HERE / "settings.json"

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_APP = 0x8000
WM_TRAY, WM_REFRESH, WM_MENU_CLOSED = WM_APP + 1, WM_APP + 2, WM_APP + 3
WM_QUERYENDSESSION, WM_ENDSESSION = 0x0011, 0x0016
WM_SETTINGCHANGE = 0x001A
WM_DESTROY, WM_LBUTTONUP, WM_RBUTTONUP = 0x0002, 0x0202, 0x0205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
ID_TOGGLE, ID_LOG, ID_RESCAN, ID_EXIT, ID_DWM, ID_DWM_LOG = 1, 2, 3, 5, 6, 7

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
k32.CreateMutexW.restype = wintypes.HANDLE
k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
k32.GetModuleHandleW.restype = wintypes.HMODULE
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, wintypes.LPVOID]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


def load_settings() -> dict:
    try:
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"enabled": True}
    except ValueError as error:
        raise ValueError("Invalid JSON in settings.json") from error
    # A damaged existing file must not silently turn a previously disabled fix on.
    if not isinstance(settings, dict) or type(settings.get("enabled", True)) is not bool:
        raise ValueError("settings.json must be an object with a boolean enabled field")
    return settings


def save_settings(settings: dict) -> None:
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings), encoding="utf-8")
    tmp.replace(SETTINGS)


def format_tip(lines: list[str], limit: int = 127) -> str:
    """Fit the tooltip into szTip's UTF-16 buffer without hiding problems."""
    def units(s: str) -> int:
        return len(s.encode("utf-16-le", errors="surrogatepass")) // 2

    text = "\n".join(lines)
    if units(text) <= limit:
        return text
    head = lines[:2]
    rest = lines[2:]
    urgent = [l for l in rest if any(k in l for k in ("unsupported", "failed", "error"))]
    normal = [l for l in rest if l not in urgent]
    kept = []
    for line in head + urgent + normal:
        cand = "\n".join(kept + [line])
        if units(cand) <= limit:
            kept.append(line)
        else:
            avail = limit - units("\n".join(kept)) - (1 if kept else 0)
            if avail >= 6:
                prefix = line.encode("utf-16-le", errors="surrogatepass")[:2 * (avail - 1)]
                kept.append(prefix.decode("utf-16-le", errors="ignore") + "…")
            break
    return "\n".join(kept)


BROKER_POLL_S = 2.0
BROKER_GRACE_S = 60.0   # at logon the tray can be up before the broker's task has started it


class Tray:
    def __init__(self):
        self.settings = load_settings()
        self.agent = agent.Agent(enable=self.settings.get("enabled", True))
        self.stopping = False
        self.wake = threading.Event()
        self.flyout = FlyoutHost(lambda: user32.PostMessageW(self.hwnd, WM_MENU_CLOSED, 0, 0), agent.log)
        # The UI owns the desired state; only the worker updates the agent or saves settings.
        self.desired_enabled = self.saved_enabled = self.agent.enable
        self.settings_error = ""
        self.rescan = False
        self.worker_error = ""          # what stopped the worker's latest round; "" when it ran through
        # The desktop half lives in the privileged broker; this is our last view of it.
        self.dwm = ("pending", "Connecting to desktop broker…")
        self.pending_dwm: str | None = None    # "on" | "off" | "start", carried out by the worker
        self.next_dwm_poll = 0.0
        self.dwm_misses = 0
        self.started = time.monotonic()
        self.icons = {}
        self.shown = None
        self.icon_added = False
        self.load_icons()
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.proc = WNDPROC(self.wndproc)
        wc = WNDCLASSW(lpfnWndProc=self.proc, hInstance=k32.GetModuleHandleW(None), lpszClassName="EdgeGamma22Tray")
        if not user32.RegisterClassW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = user32.CreateWindowExW(0, "EdgeGamma22Tray", "HDR Gamma 2.2", 0, 0, 0, 0, 0, None, None, wc.hInstance, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.notify(NIM_ADD)

    def load_icons(self) -> None:
        """Match the taskbar theme (white/black glyph) and the real small-icon size."""
        dpi = user32.GetDpiForSystem()
        size = user32.GetSystemMetricsForDpi(49, dpi)  # SM_CXSMICON at this DPI
        new_icons = {}
        try:
            for state, path in icons.asset_paths(HERE / "assets").items():
                handle = user32.LoadImageW(None, str(path), IMAGE_ICON, size, size, LR_LOADFROMFILE)
                if not handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                new_icons[state] = handle
        except Exception:
            for h in new_icons.values():
                user32.DestroyIcon(h)
            raise
        old, self.icons = self.icons, new_icons
        for h in old.values():
            user32.DestroyIcon(h)

    # ---------------------------------------------------------------- status

    def summary(self) -> tuple[str, str, list[str]]:
        a = self.agent
        for _ in range(5):  # lock-free snapshot; the worker may be mid-resolve for a while
            try:
                st, unsupported, versions = dict(a.status), dict(a.unsupported), sorted(a.versions)
                break
            except RuntimeError:
                time.sleep(0.01)
        else:
            st, unsupported, versions = {}, {}, []
        apps_on = self.desired_enabled      # show a click at once, before the worker acts
        worker_error = self.worker_error
        settings_error = self.settings_error
        apps_error = bool(worker_error or settings_error) or any(not ok for _l, _r, ok, _t in st.values())
        level, dwm_text = self.dwm
        if level == "down" and time.monotonic() - self.started < BROKER_GRACE_S:
            level, dwm_text = "pending", "Waiting for desktop broker…"
        restoring = not apps_on and not a.idle
        if apps_error or level in ("error", "down"):
            state, word = "error", "Needs attention"
        elif restoring:
            state, word = "pending", "Restoring"
        elif level == "pending":
            state, word = "pending", "Desktop pending"
        elif not apps_on or level == "off":
            state, word = "off", "Off" if not apps_on and level == "off" else "Partly off"
        else:
            state, word = "on", "On"
        lines = [f"Desktop: {dwm_text}"]
        done = "Corrected" if a.enable else "Restored"
        running = 0
        for label in versions:  # one line per running app: "Edge 157.0.1: Browser 1 · GPU 1 Corrected"
            browsers = sum(1 for l, r, ok, _ in st.values() if l == label and r == "browser" and ok)
            gpus = sum(1 for l, r, ok, _ in st.values() if l == label and r == "gpu" and ok)
            if browsers or gpus:
                running += 1
                lines.append(f"{label}: Browser {browsers} · GPU {gpus} {done}")
        if restoring:
            lines.append("Apps: Restoring…")
        elif not running and not st:
            lines.append("Apps: Off" if not apps_on else "Apps: No supported apps running")
        live_unsupported = {l for l, _r, ok, t in st.values() if not ok and t == "unsupported"}
        for label, err in unsupported.items():
            if label in live_unsupported:
                lines.append(f"{label} unsupported: {err[:60]}")
        for pid, (label, role, ok, text) in st.items():
            if not ok:
                if text == "unsupported" and label in unsupported:
                    continue
                lines.append(f"{label} PID {pid} ({role}) failed: {text[:50]}")
        if worker_error:
            lines.append(f"Tray worker error: {worker_error[:60]}")
        if settings_error:
            lines.append(f"Save failed: {settings_error[:60]}")
        return state, word, lines

    def notify(self, action: int) -> None:
        if action == NIM_DELETE:
            # Do not build a status snapshot or tooltip while the window is being destroyed.
            if self.icon_added:
                nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=self.hwnd, uID=1)
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            self.icon_added, self.shown = False, None
            return
        state, word, lines = self.summary()
        nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=self.hwnd, uID=1,
                              uFlags=NIF_MESSAGE | NIF_ICON | NIF_TIP, uCallbackMessage=WM_TRAY,
                              hIcon=self.icons[state])
        nid.szTip = format_tip([f"HDR Gamma 2.2: {word}", *lines])
        action = NIM_ADD if action == NIM_ADD or not self.icon_added else NIM_MODIFY
        added = shell32.Shell_NotifyIconW(action, ctypes.byref(nid))
        if not added and action == NIM_MODIFY:
            added = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self.icon_added = bool(added)
        self.shown = (state, word, lines) if self.icon_added else None

    # ---------------------------------------------------------------- actions

    def toggle(self) -> None:
        self.desired_enabled = not self.desired_enabled
        self.wake.set()
        self.notify(NIM_MODIFY)

    def menu_commands(self):
        apps_on = self.desired_enabled
        # Switching the desktop half restarts DWM, so it is a deliberate menu choice,
        # never the casual left click.
        level = self.dwm[0]
        dwm_action, dwm_label, dwm_hint = {
            "down": ("start", "Start desktop broker", None),
            "off": ("on", "Enable desktop correction", "The screen will blink"),
            "error": ("on", "Retry desktop correction", "The screen may blink"),
        }.get(level, ("off", "Disable desktop correction", "The screen will blink"))
        commands = [
            MenuCommand(ID_TOGGLE, "Disable app correction" if apps_on else "Enable app correction", "\uECAA", separator_before=True),
            MenuCommand(ID_DWM, dwm_label, "\uE7F4", hint=dwm_hint),
            MenuCommand(ID_RESCAN, "Reapply to all target apps" if apps_on else "Check and restore apps", "\uE72C"),
            MenuCommand(ID_LOG, "Open app log", "\uE8A5", separator_before=True),
            MenuCommand(ID_DWM_LOG, "Open desktop log", "\uE8A5"),
            MenuCommand(ID_EXIT, "Exit tray", "\uE8BB", hint="Returns at sign-in. The desktop broker keeps running.", separator_before=True),
        ]
        return commands, dwm_action

    def menu(self) -> None:
        if self.stopping:
            return
        state, word, lines = self.summary()
        commands, dwm_action = self.menu_commands()

        def allow_foreground(pid):
            user32.SetForegroundWindow(self.hwnd)
            user32.AllowSetForegroundWindow(pid)

        try:
            self.flyout.open(self.hwnd, state, word, lines, commands, dwm_action, allow_foreground)
        except OSError as error:
            agent.log(f"tray menu could not open: {error}")

    def apply_menu_choice(self, cmd: int, dwm_action: str) -> None:
        if cmd == ID_TOGGLE:
            self.toggle()
        elif cmd == ID_RESCAN:
            self.rescan = True
            self.wake.set()
        elif cmd == ID_DWM:
            self.pending_dwm = dwm_action
            self.wake.set()
        elif cmd == ID_LOG:
            shell32.ShellExecuteW(None, "open", str(agent.LOG), None, None, 1)
        elif cmd == ID_DWM_LOG:
            shell32.ShellExecuteW(None, "open", str(broker.LOG), None, None, 1)
        elif cmd == ID_EXIT:
            user32.DestroyWindow(self.hwnd)

    def consume_menu_choice(self) -> None:
        result = self.flyout.take_choice()
        if result and result[0] and not self.stopping:
            self.apply_menu_choice(*result)

    def wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            if lparam in (WM_LBUTTONUP, WM_RBUTTONUP):
                self.menu()
            return 0
        if msg == WM_REFRESH:
            if not self.icon_added or self.summary() != self.shown:
                self.notify(NIM_MODIFY)
            self.consume_menu_choice()  # also recover a completed reply if PostMessage failed
            return 0
        if msg == WM_MENU_CLOSED:
            self.consume_menu_choice()
            return 0
        if msg == self.taskbar_created:  # Explorer restarted
            self.icon_added = False
            self.load_icons()
            self.notify(NIM_ADD)
            return 0
        if msg == WM_SETTINGCHANGE and lparam and ctypes.wstring_at(lparam) == "ImmersiveColorSet":
            self.load_icons()  # light/dark theme switched
            self.notify(NIM_MODIFY)
            return 0
        if msg == WM_QUERYENDSESSION:
            return 1
        if msg == WM_ENDSESSION:
            if wparam:
                self.stopping = True
                self.wake.set()
            return 0
        if msg == WM_DESTROY:
            self.stopping = True
            self.notify(NIM_DELETE)
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ---------------------------------------------------------------- worker

    def serve_desktop(self) -> None:
        """Pass a pending desktop command to the broker and refresh our view of it."""
        command, self.pending_dwm = self.pending_dwm, None
        if command == "start":
            agent.log(f"desktop: asked Windows to start the broker - {'requested' if broker.start() else 'could not be requested'}")
            self.next_dwm_poll = 0.0
        elif command:
            try:
                reply = broker.request(command)
                outcome = "accepted" if reply.get("ok") else f"refused - {reply.get('error')}"
            except broker.Unreachable as e:
                outcome = f"not delivered - {e}"
            agent.log(f"desktop: '{command}' sent to the broker: {outcome}")
            self.next_dwm_poll = 0.0
        now = time.monotonic()
        if now < self.next_dwm_poll:
            return
        self.next_dwm_poll = now + BROKER_POLL_S
        view = broker.describe(broker.status())
        # A rebuild or restart of the broker takes a couple of seconds: one missed poll is
        # not "down". Keep the previous view until it has been unreachable three times running.
        self.dwm_misses = self.dwm_misses + 1 if view[0] == "down" else 0
        if view[0] == "down" and self.dwm_misses < 3 and self.dwm[0] != "down":
            return
        if view != self.dwm:
            if view[0] != self.dwm[0]:      # the level changed: worth a line in the log
                agent.log(f"desktop: {view[0]} - {view[1]}")
            self.dwm = view

    def converge_settings(self) -> None:
        desired = self.desired_enabled
        if self.agent.enable != desired:
            self.agent.set_enabled(desired)
            agent.log(f"fix {'enabled' if desired else 'disabled'} from tray")
        # Saving is independent of reconciling the running state. Retry a failed save
        # without repeating the switch or blocking the rest of the worker's round.
        enabled = self.agent.enable
        self.settings["enabled"] = enabled
        error = ""
        if self.saved_enabled != enabled:
            try:
                save_settings(self.settings)
            except OSError as e:
                error = f"{type(e).__name__}: {e}"
            else:
                self.saved_enabled = enabled
        if error != self.settings_error:
            agent.log(f"settings save failed: {error}" if error else "settings saved again")
            self.settings_error = error

    def worker(self) -> None:
        while True:
            # Clear before reading the UI's requests, never after processing them:
            # a click during a round must wake the next one immediately.
            self.wake.clear()
            if self.stopping:
                return
            error = ""
            try:
                self.converge_settings()
                if self.rescan:
                    self.agent.set_enabled(self.agent.enable, full=True)
                    self.rescan = False
                self.serve_desktop()  # can wait seconds for a busy broker
                if self.stopping:     # asked to exit meanwhile: start no new patch
                    return
                self.agent.tick()
            except Exception as e:  # keep the tray alive whatever happens
                error = f"{type(e).__name__}: {e}"
            if error != self.worker_error:
                # A fault that stays (an unresolved suspended.json stops every round) is logged
                # once, not twice a second, and the tray shows it until a round runs through.
                agent.log(f"worker error: {error}" if error else "worker running again")
                self.worker_error = error
            user32.PostMessageW(self.hwnd, WM_REFRESH, 0, 0)
            idle = self.agent.idle and not (error or self.settings_error)
            self.wake.wait(BROKER_POLL_S if idle else 0.5)

    def run(self) -> None:
        try:
            self.flyout.start()
        except OSError as error:
            agent.log(f"tray menu could not prewarm: {error}")
        worker = threading.Thread(target=self.worker, daemon=True)
        worker.start()
        msg = wintypes.MSG()
        try:
            while (result := user32.GetMessageW(ctypes.byref(msg), None, 0, 0)) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if result == -1:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self.stopping = True
            self.wake.set()
            self.flyout.close()
            worker.join()  # finish the current operation before either exit path


def main() -> int:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2: crisp icon at any scale
    mutex = k32.CreateMutexW(None, False, "Local\\EdgeGamma22Agent")
    if not mutex:
        return 1
    if ctypes.get_last_error() == 183:
        return 0  # an existing instance already owns the tray or agent
    try:
        agent.recover_suspended()  # before anything else; if it cannot be resolved, say so and stop
        tray = Tray()
    except Exception as e:  # e.g. a malformed targets.json
        _startup_failure(e)
        return 1
    agent.log(f"tray started (pid {os.getpid()}); targets: "
              f"{', '.join(t.name for t in tray.agent.targets if t.enabled)}")
    try:
        tray.run()
    except Exception:
        agent.log(f"tray crashed (pid {os.getpid()})\n{traceback.format_exc().rstrip()}")
        return 1
    agent.log("tray exited")
    return 0


if __name__ == "__main__":
    sys.exit(main())
