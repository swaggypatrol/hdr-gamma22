"""hdr-gamma22's one front end: a tray icon.

It does two jobs. It is the console for the broker (..\\broker, the DWM supervisor), which
it reaches over a named pipe; and it runs the application agent itself (Edge and the other
Chromium apps in targets.json). It is started elevated by the scheduled task that
install.ps1 registers: an ordinary process may not open an application that was started as
administrator, and such an application would otherwise be left half patched.

A click (either button) shows the status of both halves and the menu. Nothing is switched by
the click itself: toggling the application fix re-processes every running app, and switching
the desktop half restarts DWM, so both are deliberate menu choices.
Icon: γ = everything on, γ in a grey disc = some part switched off,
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
    with (HERE / "edge-gamma22.log").open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} tray could not start - "
                f"{type(error).__name__}: {error}\n{traceback.format_exc()}\n")
    ctypes.windll.user32.MessageBoxW(
        None, f"Gamma 2.2 修正未能启动：\n{type(error).__name__}: {error}\n\n"
              f"依赖见 requirements.txt，详情见 edge-gamma22.log。", "edge-gamma22", 0x30)


try:
    import agent
    import broker
    import icons
except Exception as _e:  # capstone / numpy / Pillow missing, or targets.json malformed
    _startup_failure(_e)
    raise SystemExit(1)

SETTINGS = HERE / "settings.json"

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_APP = 0x8000
WM_TRAY, WM_REFRESH = WM_APP + 1, WM_APP + 2
WM_QUERYENDSESSION, WM_ENDSESSION = 0x0011, 0x0016
WM_SETTINGCHANGE = 0x001A
WM_DESTROY, WM_COMMAND, WM_LBUTTONUP, WM_RBUTTONUP, WM_NULL = 0x0002, 0x0111, 0x0202, 0x0205, 0x0000
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_GRAYED, MF_SEPARATOR, MF_CHECKED = 0x0, 0x1, 0x800, 0x8
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
ID_TOGGLE, ID_LOG, ID_RESCAN, ID_EXIT, ID_DWM, ID_DWM_LOG = 1, 2, 3, 5, 6, 7

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
k32.CreateMutexW.restype = wintypes.HANDLE
k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.LPVOID]
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, wintypes.LPVOID]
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
        return json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        return {"enabled": True}


def save_settings(settings: dict) -> None:
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings))
    tmp.replace(SETTINGS)


def format_tip(lines: list[str], limit: int = 127) -> str:
    """Fit the tooltip into Windows' 127-char szTip buffer without hiding problems."""
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    head = lines[:2]
    rest = lines[2:]
    urgent = [l for l in rest if any(k in l for k in ("不支持", "失败", "出错"))]
    normal = [l for l in rest if l not in urgent]
    kept = []
    for line in head + urgent + normal:
        cand = "\n".join(kept + [line])
        if len(cand) <= limit:
            kept.append(line)
        else:
            avail = limit - len("\n".join(kept)) - (1 if kept else 0)
            if avail >= 6:
                kept.append(line[:avail - 1] + "…")
            break
    return "\n".join(kept)[:limit]


BROKER_POLL_S = 2.0
BROKER_GRACE_S = 60.0   # at logon the tray can be up before the broker's task has started it


class Tray:
    def __init__(self):
        self.settings = load_settings()
        self.agent = agent.Agent(enable=self.settings.get("enabled", True))
        self.stopping = False
        self.pending_toggle = False
        self.rescan = False
        self.worker_error = ""          # what stopped the worker's latest round; "" when it ran through
        # The desktop half lives in the privileged broker; this is our last view of it.
        self.dwm = ("pending", "正在连接后台…")
        self.pending_dwm: str | None = None    # "on" | "off" | "start", carried out by the worker
        self.next_dwm_poll = 0.0
        self.dwm_misses = 0
        self.started = time.monotonic()
        self.icons = {}
        self.load_icons()
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.proc = WNDPROC(self.wndproc)
        wc = WNDCLASSW(lpfnWndProc=self.proc, hInstance=k32.GetModuleHandleW(None), lpszClassName="EdgeGamma22Tray")
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, "EdgeGamma22Tray", "HDR Gamma 2.2", 0, 0, 0, 0, 0, None, None, wc.hInstance, None)
        self.shown = None
        self.notify(NIM_ADD)

    def load_icons(self) -> None:
        """Match the taskbar theme (white/black glyph) and the real small-icon size."""
        dpi = user32.GetDpiForSystem()
        size = user32.GetSystemMetricsForDpi(49, dpi)  # SM_CXSMICON at this DPI
        old = self.icons
        self.icons = {state: user32.LoadImageW(None, str(path), IMAGE_ICON, size, size, LR_LOADFROMFILE)
                      for state, path in icons.build(HERE / "assets").items()}
        for h in old.values():
            user32.DestroyIcon(h)

    # ---------------------------------------------------------------- status

    def summary(self) -> tuple[str, list[str]]:
        a = self.agent
        for _ in range(5):  # lock-free snapshot; the worker may be mid-resolve for a while
            try:
                st, unsupported, versions = dict(a.status), dict(a.unsupported), sorted(a.versions)
                break
            except RuntimeError:
                time.sleep(0.01)
        else:
            st, unsupported, versions = {}, {}, []
        apps_on = a.enable != self.pending_toggle      # show a click at once, before the worker acts
        worker_error = self.worker_error
        apps_error = bool(worker_error) or any(not ok for _l, _r, ok, _t in st.values())
        level, dwm_text = self.dwm
        if level == "down" and time.monotonic() - self.started < BROKER_GRACE_S:
            level, dwm_text = "pending", "正在等待后台启动…"
        # γ only when both halves are on; the grey disc when either was switched off;
        # the triangle when either needs attention.
        if apps_error or level in ("error", "down"):
            state, word = "error", "需要处理"
        elif not apps_on or level == "off":
            state, word = "off", "已关闭" if not apps_on and level == "off" else "部分关闭"
        else:
            state, word = "on", "开"
        lines = [f"HDR Gamma 2.2：{word}", f"桌面：{dwm_text}"]
        done = "已修正" if a.enable else "已还原"
        running = 0
        for label in versions:  # one line per running app: "Edge 157.0.1: 浏览器 1 · GPU 1 已修正"
            browsers = sum(1 for l, r, ok, _ in st.values() if l == label and r == "browser" and ok)
            gpus = sum(1 for l, r, ok, _ in st.values() if l == label and r == "gpu" and ok)
            if browsers or gpus:
                running += 1
                lines.append(f"{label}：浏览器 {browsers} · GPU {gpus} {done}")
        if not running and not st:
            lines.append("应用：已关闭" if not apps_on else "应用：没有目标应用在运行")
        live_unsupported = {l for l, _r, ok, t in st.values() if not ok and t == "unsupported"}
        for label, err in unsupported.items():
            if label in live_unsupported:
                lines.append(f"{label} 不支持: {err[:60]}")
        for pid, (label, role, ok, text) in st.items():
            if not ok:
                if text == "unsupported" and label in unsupported:
                    continue
                lines.append(f"{label} PID {pid} ({role}) 失败: {text[:50]}")
        if worker_error:
            lines.append(f"托盘工作线程出错: {worker_error[:60]}")
        return state, lines

    def notify(self, action: int) -> None:
        state, lines = self.summary()
        nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=self.hwnd, uID=1,
                              uFlags=NIF_MESSAGE | NIF_ICON | NIF_TIP, uCallbackMessage=WM_TRAY,
                              hIcon=self.icons[state])
        nid.szTip = format_tip(lines)
        shell32.Shell_NotifyIconW(action, ctypes.byref(nid))
        self.shown = (state, lines)

    # ---------------------------------------------------------------- actions

    def toggle(self) -> None:
        self.pending_toggle = not self.pending_toggle
        self.notify(NIM_MODIFY)

    def menu(self) -> None:
        _state, lines = self.summary()
        m = user32.CreatePopupMenu()
        for line in lines:
            user32.AppendMenuW(m, MF_STRING | MF_GRAYED, 0, line)
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        apps_on = self.agent.enable != self.pending_toggle
        user32.AppendMenuW(m, MF_STRING, ID_TOGGLE, "关闭应用修正" if apps_on else "开启应用修正")
        # Switching the desktop half restarts DWM, so it is a deliberate menu choice,
        # never the casual left click.
        level = self.dwm[0]
        dwm_action, dwm_label = {
            "down": ("start", "启动桌面后台"),
            "off": ("on", "开启桌面修正（屏幕会闪一下）"),
            "error": ("on", "重新开启桌面修正（屏幕可能闪一下）"),
        }.get(level, ("off", "关闭桌面修正（屏幕会闪一下）"))
        user32.AppendMenuW(m, MF_STRING, ID_DWM, dwm_label)
        user32.AppendMenuW(m, MF_STRING, ID_RESCAN, "重新应用到所有目标进程")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, ID_LOG, "打开应用日志")
        user32.AppendMenuW(m, MF_STRING, ID_DWM_LOG, "打开桌面日志")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, ID_EXIT, "退出托盘（下次登录时启动，桌面后台继续运行）")
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(m)
        if cmd == ID_TOGGLE:
            self.toggle()
        elif cmd == ID_RESCAN:
            self.rescan = True
        elif cmd == ID_DWM:
            self.pending_dwm = dwm_action
        elif cmd == ID_LOG:
            shell32.ShellExecuteW(None, "open", str(agent.LOG), None, None, 1)
        elif cmd == ID_DWM_LOG:
            shell32.ShellExecuteW(None, "open", str(broker.LOG), None, None, 1)
        elif cmd == ID_EXIT:
            user32.DestroyWindow(self.hwnd)

    def wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            if lparam in (WM_LBUTTONUP, WM_RBUTTONUP):
                self.menu()
            return 0
        if msg == WM_REFRESH:
            if self.summary() != self.shown:
                self.notify(NIM_MODIFY)
            return 0
        if msg == self.taskbar_created:  # Explorer restarted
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
            return 0
        if msg == WM_DESTROY:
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

    def worker(self) -> None:
        while not self.stopping:
            error = ""
            try:
                if self.pending_toggle:
                    self.agent.set_enabled(not self.agent.enable)
                    self.pending_toggle = False  # before anything that can fail: the next round must not toggle back
                    self.settings["enabled"] = self.agent.enable
                    save_settings(self.settings)
                    agent.log(f"fix {'enabled' if self.agent.enable else 'disabled'} from tray")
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
            time.sleep(0.5)

    def run(self) -> None:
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
