"""Locate the notification icon and the inner taskbar edge in physical screen pixels.

The tray UI thread is per-monitor DPI aware. Coordinates may be negative on a secondary
display; the hidden owner window's location and DPI are unrelated to the clicked icon.
"""
import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass


Rect = tuple[int, int, int, int]


@dataclass(frozen=True)
class Anchor:
    icon: Rect
    monitor: Rect
    work: Rect
    edge: str
    boundary: int
    dpi: int


class _IconIdentifier(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
                ("guidItem", ctypes.c_byte * 16)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")
shcore = ctypes.WinDLL("shcore")
shell32.Shell_NotifyIconGetRect.argtypes = [ctypes.POINTER(_IconIdentifier), ctypes.POINTER(wt.RECT)]
shell32.Shell_NotifyIconGetRect.restype = ctypes.c_long
user32.MonitorFromRect.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD]
user32.MonitorFromRect.restype = wt.HMONITOR
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HMONITOR
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(_MonitorInfo)]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowExW.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetDpiForWindow.argtypes = [wt.HWND]
user32.GetDpiForWindow.restype = wt.UINT
shcore.GetScaleFactorForMonitor.argtypes = [wt.HMONITOR, ctypes.POINTER(ctypes.c_int)]
shcore.GetScaleFactorForMonitor.restype = ctypes.c_long


def _rect(r: wt.RECT) -> Rect:
    return r.left, r.top, r.right, r.bottom


def _taskbar(monitor):
    for name in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        window = None
        while window := user32.FindWindowExW(None, window, name, None):
            if user32.MonitorFromWindow(window, 2) == monitor:  # MONITOR_DEFAULTTONEAREST
                return window
    return None


def _dock(icon: Rect, monitor: Rect, work: Rect, bar: Rect | None) -> tuple[str, int]:
    left, top, right, bottom = monitor
    if bar is not None:
        x1, y1, x2, y2 = bar
        if x2 - x1 >= y2 - y1:
            if y1 + y2 >= top + bottom:
                return "bottom", min(bottom, max(top, y1))
            return "top", max(top, min(bottom, y2))
        if x1 + x2 >= left + right:
            return "right", min(right, max(left, x1))
        return "left", max(left, min(right, x2))

    # Explorer can be rebuilding its windows. Prefer reserved work-area edges, with the
    # nearest edge to the clicked icon breaking ties (or choosing an auto-hidden edge).
    x, y = (icon[0] + icon[2]) // 2, (icon[1] + icon[3]) // 2
    edges = [("bottom", work[3], bottom - work[3], abs(bottom - y)),
             ("top", work[1], work[1] - top, abs(top - y)),
             ("right", work[2], right - work[2], abs(right - x)),
             ("left", work[0], work[0] - left, abs(left - x))]
    edge, boundary, _, _ = min(edges, key=lambda e: (e[2] <= 0, e[3]))
    return edge, boundary


def get_anchor(hwnd: int, icon_id: int = 1) -> Anchor:
    ident = _IconIdentifier(ctypes.sizeof(_IconIdentifier), hwnd, icon_id)
    r = wt.RECT()
    hr = shell32.Shell_NotifyIconGetRect(ctypes.byref(ident), ctypes.byref(r))
    if hr != 0 or r.right <= r.left or r.bottom <= r.top:
        # A click in the overflow panel can arrive as the shell is hiding that panel.
        pt = wt.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            raise ctypes.WinError(ctypes.get_last_error())
        r = wt.RECT(pt.x, pt.y, pt.x + 1, pt.y + 1)

    monitor = user32.MonitorFromRect(ctypes.byref(r), 2)
    info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    icon, bounds, work = _rect(r), _rect(info.monitor), _rect(info.work)
    window = _taskbar(monitor)
    bar = wt.RECT()
    bar_rect = _rect(bar) if window and user32.GetWindowRect(window, ctypes.byref(bar)) else None
    edge, boundary = _dock(icon, bounds, work, bar_rect)
    dpi = user32.GetDpiForWindow(window) if window else 0
    if not dpi:
        factor = ctypes.c_int()
        hr = shcore.GetScaleFactorForMonitor(monitor, ctypes.byref(factor))
        dpi = round(96 * factor.value / 100) if hr == 0 else user32.GetDpiForSystem()
    return Anchor(icon, bounds, work, edge, boundary, dpi)
