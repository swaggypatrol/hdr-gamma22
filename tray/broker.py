"""Client for the privileged broker: the DWM supervisor in ..\\broker.

Both the broker and this front end run elevated; the split is a division of labour (the
broker is the only part that touches DWM), not a privilege boundary. They talk over a
named pipe whose ACL admits this user and LocalSystem, and denies network access. One
request, one response, each a 4-byte little-endian length followed by UTF-8 JSON. The
verbs are a closed list with no arguments: status, on, off.
"""
from __future__ import annotations

import ctypes
import json
import struct
import time
from ctypes import wintypes
from pathlib import Path

PIPE = r"\\.\pipe\HdrGamma22.Broker"
BROKER_DIR = Path(__file__).resolve().parent.parent / "broker"
EXE = BROKER_DIR / "dwmgamma-auto.exe"
LOG = BROKER_DIR / "logs" / "dwmgamma-auto.log"
MAX_REPLY = 1 << 16
STALE_AFTER_S = 180     # state.json is refreshed at least once a minute while the broker lives

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_k32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_k32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_INVALID = wintypes.HANDLE(-1).value
_GENERIC_READ_WRITE, _OPEN_EXISTING = 0xC0000000, 3
_FILE_NOT_FOUND, _PIPE_BUSY = 2, 231


class Unreachable(Exception):
    """The broker is not running, not answering, or answered with something unusable."""


def _read(handle, size: int) -> bytes:
    data = b""
    while len(data) < size:
        buf = ctypes.create_string_buffer(size - len(data))
        got = wintypes.DWORD()
        if not _k32.ReadFile(handle, buf, len(buf), ctypes.byref(got), None) or got.value == 0:
            raise Unreachable("the broker closed the connection")
        data += buf.raw[:got.value]
    return data


def request(op: str) -> dict:
    """Send one verb and return the decoded reply.

    The broker answers or disconnects within a few seconds, so this cannot block for long.
    @throws Unreachable when there is no broker, it is busy for too long, or the reply is bad.
    """
    payload = json.dumps({"op": op}).encode()
    for _ in range(6):
        handle = _k32.CreateFileW(PIPE, _GENERIC_READ_WRITE, 0, None, _OPEN_EXISTING, 0, None)
        if handle == _INVALID:
            error = ctypes.get_last_error()
            if error == _PIPE_BUSY:                 # one client at a time: wait for our turn
                _k32.WaitNamedPipeW(PIPE, 500)
                continue
            raise Unreachable("the broker is not running" if error == _FILE_NOT_FOUND else f"cannot open the pipe (error {error})")
        try:
            message = struct.pack("<I", len(payload)) + payload
            sent = wintypes.DWORD()
            if not _k32.WriteFile(handle, message, len(message), ctypes.byref(sent), None) or sent.value != len(message):
                raise Unreachable("the broker did not accept the request")
            size = struct.unpack("<I", _read(handle, 4))[0]
            if not 0 < size <= MAX_REPLY:
                raise Unreachable(f"reply length {size} is out of range")
            try:
                reply = json.loads(_read(handle, size))
            except ValueError as e:
                raise Unreachable(f"malformed reply: {e}") from e
            if not isinstance(reply, dict):
                raise Unreachable("malformed reply")
            return reply
        finally:
            _k32.CloseHandle(handle)
    raise Unreachable("the broker is busy")


def status() -> dict | None:
    """The broker's published state, or None when it cannot be reached."""
    try:
        reply = request("status")
    except Unreachable:
        return None
    state = reply.get("state")
    return state if reply.get("ok") and isinstance(state, dict) else None


_HDR = {"ON": "HDR on", "OFF": "HDR off"}
_BLOCKED = {
    "BLOCKED_UNSUPPORTED": "Unsupported Windows build. See broker\\docs\\recovery.md",
    "BLOCKED_PENDING_REBOOT": "Restart Windows to finish updating. Correction is inactive",
    "BLOCKED_FAILED": "Stopped after repeated failures. Retry from the menu",
    "BLOCKED_CONFIG": "Invalid config.json",
    "STOPPED": "Broker stopped",
}


def describe(state: dict | None, now: float | None = None) -> tuple[str, str]:
    """Reduce the broker's state to (level, text) for the tray.

    level: "ok" corrected; "pending" on but not corrected yet (gated, cooling down, waiting);
    "off" switched off by the user; "error" needs attention; "down" broker unreachable.
    """
    if state is None:
        return "down", "Broker not running"
    name, actual = state.get("state", "?"), state.get("actual", "?")
    hdr = _HDR.get(state.get("hdr_state"), "HDR unknown")
    try:
        age = (time.time() if now is None else now) - time.mktime(time.strptime(state["updated_at"], "%Y-%m-%dT%H:%M:%S"))
    except (KeyError, ValueError, TypeError, OverflowError):
        age = None
    if name != "STOPPED" and (age is None or age > STALE_AFTER_S):
        return "error", "Broker status is stale"
    if name == "PAUSED":
        return "off", f"Off ({'Restored' if actual == 'ORIGINAL' else 'Waiting to restore'}) · {hdr}"
    if name == "BLOCKED_PENDING_REBOOT" and actual == "PATCHED":
        return "ok", f"Corrected (Windows restart pending) · {hdr}"
    if name in _BLOCKED:
        return "error", _BLOCKED[name]
    if actual == "PATCHED":
        return "ok", f"Corrected{' (remote session)' if name == 'REMOTE' else ''} · {hdr}"
    waiting = {"HOLD": "Cooling down", "REMOTE": "Remote session"}.get(name, "Waiting for a safe time")
    return "pending", f"Pending ({waiting}) · {hdr}"


def start() -> bool:
    """Ask Windows to start the broker's scheduled task. The tray is already elevated;
    dwmgamma-auto.exe launch starts the task, stays silent on success and shows a message
    box otherwise."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    shell32.ShellExecuteW.restype = wintypes.HINSTANCE
    return (shell32.ShellExecuteW(None, "open", str(EXE), "launch", str(BROKER_DIR), 0) or 0) > 32
