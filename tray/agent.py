"""Apply the gamma 2.2 fix to running Chromium-based applications (see targets.json).

    pythonw agent.py run        watch the target apps and patch every new browser/GPU process
    python  agent.py once       patch what is running now, then exit
    python  agent.py restore    undo everything in running target processes

Patches live only in process memory; nothing on disk is modified.
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import struct
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

import resolve
import targets as targets_mod

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
LOG = HERE / "edge-gamma22.log"
JOURNAL = HERE / "suspended.json"   # the one process this agent currently holds suspended

MAX_ATTEMPTS = 3        # tries per process before it is reported as failed
RETRY_DELAY_S = 2.0     # multiplied by the attempt number

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
psapi = ctypes.WinDLL("psapi", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

PROCESS_ACCESS = 0x0008 | 0x0010 | 0x0020 | 0x0400 | 0x0800 | 0x1000  # VM_OP|READ|WRITE|QUERY|SUSPEND|QUERY_LIMITED
PROCESS_RESUME_ACCESS = 0x0800 | 0x1000                               # SUSPEND_RESUME|QUERY_LIMITED
MEM_COMMIT, MEM_RESERVE, MEM_PRIVATE = 0x1000, 0x2000, 0x20000
PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE = 0x20, 0x40
WRITABLE = {0x04, 0x08, 0x40, 0x80}
TH32CS_SNAPPROCESS = 0x2
STILL_ACTIVE = 259

k32.OpenProcess.restype = wintypes.HANDLE
k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.argtypes = k32.ReadProcessMemory.argtypes
k32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.FlushInstructionCache.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t]
k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
ntdll.NtSuspendProcess.restype = ctypes.c_long
ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
ntdll.NtResumeProcess.restype = ctypes.c_long
ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
psapi.EnumProcessModulesEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
psapi.GetModuleFileNameExW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wintypes.DWORD), ("PartitionId", wintypes.WORD),
                ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD)]


_log_lock = threading.Lock()


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    with _log_lock:
        # Neither step may stop the agent. A program that has the log open can block the
        # rename (the file then just keeps growing) or the write (this line is then lost).
        with contextlib.suppress(OSError):
            if LOG.exists() and LOG.stat().st_size > 1 << 20:
                LOG.replace(LOG.with_suffix(".old.log"))
        with contextlib.suppress(OSError), LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    if sys.stdout:
        try:
            print(line, flush=True)
        except Exception:
            pass


# ------------------------------------------------------------------ process io


class Proc:
    def __init__(self, pid: int, access: int = PROCESS_ACCESS):
        self.pid = pid
        self.h = k32.OpenProcess(access, False, pid)
        if not self.h:
            raise OSError(ctypes.get_last_error(), f"OpenProcess({pid})")

    def close(self):
        if self.h:
            k32.CloseHandle(self.h)
            self.h = None

    def read(self, addr: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        n = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.h, addr, buf, size, ctypes.byref(n)) or n.value != size:
            raise OSError(ctypes.get_last_error(), f"read 0x{addr:X}")
        return buf.raw

    def write(self, addr: int, data: bytes, code: bool = True) -> None:
        old = wintypes.DWORD()
        prot = PAGE_EXECUTE_READWRITE if code else 0x04
        if not k32.VirtualProtectEx(self.h, addr, len(data), prot, ctypes.byref(old)):
            raise OSError(ctypes.get_last_error(), f"protect 0x{addr:X}")
        try:
            n = ctypes.c_size_t()
            if not k32.WriteProcessMemory(self.h, addr, data, len(data), ctypes.byref(n)) or n.value != len(data):
                raise OSError(ctypes.get_last_error(), f"write 0x{addr:X}")
        finally:
            k32.VirtualProtectEx(self.h, addr, len(data), old.value, ctypes.byref(wintypes.DWORD()))
        if code:
            k32.FlushInstructionCache(self.h, addr, len(data))

    def suspend(self):
        """@throws OSError when the process could not be suspended: it must then not be written to."""
        status = ntdll.NtSuspendProcess(self.h)
        if status < 0:
            raise OSError(f"NtSuspendProcess failed (0x{status & 0xFFFFFFFF:08X})")

    def resume(self):
        """@throws OSError when the process is alive and could not be resumed. One that ended
        while it was held cannot be resumed either, and needs no resuming."""
        status = ntdll.NtResumeProcess(self.h)
        if status < 0 and not self.exited():
            raise OSError(f"NtResumeProcess({self.pid}) failed (0x{status & 0xFFFFFFFF:08X})")

    def exited(self) -> bool:
        code = wintypes.DWORD()
        return bool(k32.GetExitCodeProcess(self.h, ctypes.byref(code))) and code.value != STILL_ACTIVE

    def created(self) -> int:
        """Creation time as a FILETIME integer; with the pid it identifies one process for good."""
        times = [ctypes.c_uint64() for _ in range(4)]
        if not k32.GetProcessTimes(self.h, *[ctypes.byref(t) for t in times]):
            raise OSError(ctypes.get_last_error(), "GetProcessTimes")
        return times[0].value

    def image(self) -> str:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        return buf.value if k32.QueryFullProcessImageNameW(self.h, 0, buf, ctypes.byref(n)) else ""

    def command_line(self) -> str:
        size = wintypes.ULONG()
        ntdll.NtQueryInformationProcess(self.h, 60, None, 0, ctypes.byref(size))
        if not size.value:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if ntdll.NtQueryInformationProcess(self.h, 60, buf, size, ctypes.byref(size)) != 0:
            return ""
        length = struct.unpack_from("<H", buf.raw, 0)[0]
        if len(buf.raw) < 16 + length:
            return ""
        return buf.raw[16:16 + length].decode("utf-16-le", "replace")

    def module(self, name: str):
        mods = (wintypes.HMODULE * 1024)()
        needed = wintypes.DWORD()
        if not psapi.EnumProcessModulesEx(self.h, mods, ctypes.sizeof(mods), ctypes.byref(needed), 3):
            return None
        path = ctypes.create_unicode_buffer(1024)
        for m in mods[: needed.value // ctypes.sizeof(wintypes.HMODULE)]:
            if m and psapi.GetModuleFileNameExW(self.h, m, path, 1024) and path.value.lower().endswith("\\" + name):
                return int(m), Path(path.value)
        return None

    def alloc_near(self, base: int, size: int) -> int:
        """Executable memory within rel32 reach of the module."""
        for step in range(1, 4096):
            for addr in (base - step * 0x10000, base + 0x30000000 + step * 0x10000):
                if addr <= 0:
                    continue
                p = k32.VirtualAllocEx(self.h, addr, size, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE)
                if p:
                    return int(p)
        raise OSError("no memory within rel32 range of the module")

    def private_regions(self):
        """Committed, private, writable memory: where heap objects can be.

        Left out besides guard pages (0x100): no-cache and write-combined pages (0x200, 0x400).
        Those are device memory mapped in by the graphics driver. No heap is ever there,
        reading it is about twenty times slower (268 against 4,744 MB/s on an Edge GPU
        process under WebGL load, 2026-11-20), and the driver can unmap it at any moment.
        """
        addr = 0
        mbi = MBI()
        while addr < 0x7FFFFFFFFFFF and k32.VirtualQueryEx(self.h, addr, ctypes.byref(mbi), ctypes.sizeof(mbi)):
            base, size = int(mbi.BaseAddress or 0), int(mbi.RegionSize)
            if (mbi.State == MEM_COMMIT and mbi.Type == MEM_PRIVATE and not mbi.Protect & 0x700
                    and (mbi.Protect & 0xFF) in WRITABLE):
                yield base, size
            if base + size <= addr:
                break
            addr = base + size


def processes(names: set[str] | None = None) -> dict[int, tuple[int, str]]:
    """One process snapshot, optionally filtered by executable name."""
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    entry = PROCESSENTRY32W(dwSize=ctypes.sizeof(PROCESSENTRY32W))
    out = {}
    ok = k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        exe = entry.szExeFile.lower()
        if names is None or exe in names:
            out[entry.th32ProcessID] = (entry.th32ParentProcessID, exe)
        ok = k32.Process32NextW(snap, ctypes.byref(entry))
    error = ctypes.get_last_error()
    k32.CloseHandle(snap)
    if error != 18:  # ERROR_NO_MORE_FILES is the normal end of the snapshot
        raise ctypes.WinError(error)
    return out


def role_of(cmdline: str) -> str:
    if not cmdline.strip():
        return "unknown"
    if "--type=gpu-process" in cmdline:
        return "gpu"
    if "--type=" not in cmdline:
        return "browser"
    return "other"


def session_id(pid: int) -> int | None:
    session = wintypes.DWORD()
    if k32.ProcessIdToSessionId(pid, ctypes.byref(session)):
        return session.value
    return None


def electron_pair(parent: int, child: int, exe: str, session: int):
    """Only query metadata until a local Electron browser and its own child agree."""
    if session_id(parent) != session or session_id(child) != session:
        return None
    with contextlib.closing(Proc(parent, 0x1000)) as browser:
        image = Path(browser.image())
        if not image.name:
            raise OSError("browser path not ready")
        if (image.name.lower() != exe or not image.is_absolute() or len(image.drive) != 2
                or k32.GetDriveTypeW(image.anchor) != 3):  # DRIVE_FIXED
            return None
        target = targets_mod.electron_app(image)
        if not target:
            return None
        role = role_of(browser.command_line())
        if role == "unknown":
            raise OSError("browser role not ready")
        if role != "browser":
            return None
        with contextlib.closing(Proc(child, 0x1000)) as p:
            child_image = Path(p.image())
            if not child_image.name:
                raise OSError("child path not ready")
            started, spawned = browser.created(), p.created()
            if child_image != image or spawned < started:
                return None
            args = p.command_line().split()
            if not args:
                raise OSError("child role not ready")
            types = [arg for arg in args if arg.startswith("--type=")]
            if types == ["--type=gpu-process"]:
                return {parent: (image, target, started), child: (image, target, spawned)}
            if types == ["--type=renderer"]:
                return {parent: (image, target, started)}  # evidence for the browser only
    return None


# --------------------------------------------------------- suspension journal
#
# A target is suspended while it is patched. If this agent dies in that window (killed,
# logoff, crash) nothing would ever resume it and the app would hang for good. The journal
# names the process being held; the next start of the agent resumes it.


def journal_hold(p: Proc) -> None:
    record = json.dumps({"pid": p.pid, "created": p.created()})
    pending = JOURNAL.with_suffix(".tmp")
    pending.write_text(record)
    pending.rename(JOURNAL)  # atomic on Windows; refuses to replace an unresolved hold


def journal_release() -> None:
    JOURNAL.unlink(missing_ok=True)


def recover_suspended() -> None:
    """Resume the process a previous agent left suspended, if it is still the same process.

    Its patch may be half done; the next pass finds that out by itself (see patch_gpu).
    """
    try:
        held = json.loads(JOURNAL.read_text())
        pid, created = int(held["pid"]), int(held["created"])
    except FileNotFoundError:
        return
    try:
        p = Proc(pid, PROCESS_RESUME_ACCESS)
    except OSError as e:
        if e.errno != 87:  # OpenProcess: ERROR_INVALID_PARAMETER for a vanished PID
            raise
        log(f"recovery: PID {pid} from an interrupted patch no longer exists")
        journal_release()
        return
    try:
        if p.created() == created:
            p.resume()
            journal_release()
            log(f"recovery: resumed PID {pid}, left suspended by an interrupted patch")
        else:
            log(f"recovery: PID {pid} now belongs to another process; nothing to resume")
            journal_release()
    finally:
        p.close()


# ---------------------------------------------------------------------- stub


def build_stub(setter: int) -> bytes:
    """When usage (dl) == 2 (HDR), also apply the same output to usage 0 (sRGB)."""
    body = bytes.fromhex(
        "51 52 4150 4151"              # push rcx, rdx, r8, r9
        "4883ec38"                     # sub rsp, 0x38
        "488b842480000000"             # mov rax, [rsp+0x80]   (caller's 5th argument)
        "4889442420"                   # mov [rsp+0x20], rax
        "31d2"                         # xor edx, edx          (usage = sRGB)
        "ff15" "00000000")             # call [rip+X] -> setter (patched below)
    after_call = bytes.fromhex("4883c438 4159 4158 5a 59")  # add rsp; pop r9, r8, rdx, rcx
    tail = bytes.fromhex("ff2500000000") + struct.pack("<Q", setter)  # jmp [rip+0]; dq setter
    head = bytes.fromhex("80fa02 75") + bytes([len(body) + len(after_call)])  # cmp dl,2; jne tail
    code = bytearray(head + body + after_call + tail)
    call_disp_at = len(head) + len(body) - 4
    qword_at = len(code) - 8
    struct.pack_into("<i", code, call_disp_at, qword_at - (call_disp_at + 4))
    return bytes(code)


STUB_PREFIX = bytes.fromhex("80fa0275")


# ---------------------------------------------------------------------- patch


def rel32(at: int, size: int, target: int) -> bytes:
    d = target - (at + size)
    if not -2**31 <= d < 2**31:
        raise OSError("rel32 out of range")
    return struct.pack("<i", d)


def site_bytes(site: dict, gamma: int) -> tuple[bytes, bytes]:
    """(original, patched) instruction bytes for one GPU site.

    A site is a single instruction ending in a disp32. Patched, the disp32 refers to
    gamma + add (add is 12 for the second half of an inlined 28-byte copy).
    """
    orig = bytes.fromhex(site["original"])
    return orig, orig[:-4] + rel32(site["rva"], len(orig), gamma + site.get("add", 0))


def patch_gpu(p: Proc, base: int, plan: dict, enable: bool, scan_heap: bool = False) -> str:
    """Point every GPU site at the gamma 2.2 constant (or back) and fix up live objects.

    The heap is searched for already-built sRGB colour spaces only when a site is about to
    change, or when `scan_heap` asks for it. A process whose sites are all in the wanted
    state was handled before, and searching a long-running GPU process again would hold it
    suspended for seconds for nothing. That is only sound if the sites also tell whether
    the heap was finished, so the last site is written after the heap and the others before
    it: a pass cut short in between leaves one site out of step with the rest, and every
    later pass, switching on or off, in this agent or a new one, sees work to do. (It takes
    two sites; every image seen so far has at least 53.) A part of the heap that cannot be
    read leaves the pass unfinished in the same way, after everything readable was fixed.
    """
    gpu = plan["gpu"]
    gamma = gpu["gamma22_rva"]
    if gamma is None:
        raise resolve.ResolveError("image has no gamma 2.2 TF constant")
    # Check every site before writing any, so an unexpected byte leaves the process untouched.
    writes = []
    for s in gpu["sites"]:
        at = base + s["rva"]
        orig, patched = site_bytes(s, gamma)
        cur = p.read(at, len(orig))
        want, other = (patched, orig) if enable else (orig, patched)
        if cur == want:
            continue
        if cur != other:
            # Also accept a read already pointing at some other gamma 2.2 copy.
            target = at + len(cur) + struct.unpack("<i", cur[-4:])[0] - s.get("add", 0)
            if cur[:-4] != orig[:-4] or p.read(target, len(resolve.GAMMA22_TF)) != resolve.GAMMA22_TF:
                raise OSError(f"unexpected bytes at site 0x{s['rva']:X}: {cur.hex()}")
            if enable:
                continue
        writes.append((at, want))
    done = f"{len(writes)}/{len(gpu['sites'])} site(s) {'patched' if enable else 'restored'}"
    if not writes and not scan_heap:
        return done + ", already in place"
    for at, data in writes[:-1]:
        p.write(at, data)
    src, dst = (resolve.SRGB_TF, resolve.GAMMA22_TF) if enable else (resolve.GAMMA22_TF, resolve.SRGB_TF)
    needle = src + resolve.SRGB_GAMUT
    # A heap is mostly zero bytes (88% of an Edge GPU process, measured 2026-11-20), and
    # bytes.find advances through those one byte at a time when the needle contains zeros
    # itself. So search for the needle's zero-free start (four times faster on that process
    # when switching on) and compare the rest only there.
    start = needle.split(b"\0", 1)[0]
    live = searched = 0
    unread = []
    for rbase, rsize in p.private_regions():
        off = 0
        while off < rsize:
            n = min(1 << 22, rsize - off)
            # Each read overlaps the next by one byte less than the needle: an object across
            # the boundary is whole in the first of the two and incomplete in the second.
            try:
                chunk = p.read(rbase + off, n + (len(needle) - 1 if off + n < rsize else 0))
            except OSError as e:
                unread.append(e)
                off += n
                continue
            i = -1
            while (i := chunk.find(start, i + 1)) >= 0:
                if chunk.startswith(needle, i):
                    p.write(rbase + off + i, dst, code=False)
                    live += 1
            off += n
        searched += rsize
    if unread:
        raise OSError(f"{len(unread)} part(s) of the heap could not be read, the first: {unread[0]}")
    for at, data in writes[-1:]:
        p.write(at, data)
    return f"{done}, {searched >> 20} MB searched, {live} live sRGB object(s)"


def patch_browser(p: Proc, base: int, plan: dict, enable: bool) -> str:
    b = plan["browser"]
    setter = base + b["setter"]
    # Classify every call site before changing any.
    todo = []
    for c in b["callers"]:
        at = base + c["rva"]
        orig = bytes.fromhex(c["original"])
        cur = p.read(at, 5)
        if cur == orig:
            if enable:
                todo.append((at, orig))
            continue
        target = at + 5 + struct.unpack("<i", cur[1:])[0]
        if cur[0] != orig[0] or p.read(target, 4) != STUB_PREFIX:
            raise OSError(f"unexpected bytes at setter call 0x{c['rva']:X}: {cur.hex()}")
        if not enable:
            todo.append((at, orig))
    if enable and todo:
        stub = p.alloc_near(base, 0x1000)
        p.write(stub, build_stub(setter))
        old = wintypes.DWORD()
        k32.VirtualProtectEx(p.h, stub, 0x1000, PAGE_EXECUTE_READ, ctypes.byref(old))
        for at, orig in todo:
            p.write(at, orig[:1] + rel32(at, 5, stub))
    elif not enable:
        for at, orig in todo:
            p.write(at, orig)
    return f"{len(todo)}/{len(b['callers'])} setter call(s) {'redirected' if enable else 'restored'}"


WM_DISPLAYCHANGE = 0x007E
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def refresh_displays(pid: int) -> int:
    hwnds = []

    def cb(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            hwnds.append(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    res = ctypes.c_size_t()
    for h in hwnds:
        user32.SendMessageTimeoutW(h, WM_DISPLAYCHANGE, 0, 0, 2, 2000, ctypes.byref(res))
    return len(hwnds)


# ---------------------------------------------------------------------- driver


class Agent:
    def __init__(self, enable: bool = True, targets: list | None = None):
        self.enable = enable
        self.targets, auto = targets_mod.load_config() if targets is None else (targets, False)
        self.names = {t.exe for t in self.targets if t.enabled}
        self.reserved = {t.exe for t in self.targets}
        self.session = session_id(os.getpid()) if auto else None
        self.checks_left: dict[tuple[int, int, str], int] = {}
        self.detected: dict[int, tuple[Path, targets_mod.Target, int]] = {}
        self.plans: dict[tuple, dict | None] = {}
        self.done: set[int] = set()
        self.attempts: dict[int, int] = {}      # waits for the process role or Chromium module
        self.failures: dict[int, int] = {}      # failed patch attempts
        self.retry_at: dict[int, float] = {}
        self.waiting: dict[int, int] = {}       # helper pid -> the same-exe parent it is waiting out
        self.denied: set[str] = set()           # exe names already reported as not openable
        self.full_pass: set[int] = set()        # pids whose heap must be searched even if no site changes
        self.full_pass_all = False              # ... or every process, once (user asked to re-apply)
        # pid -> (label, role, ok, text) for the tray; label -> error for unsupported images
        self.status: dict[int, tuple[str, str, bool, str]] = {}
        self.unsupported: dict[str, str] = {}
        self.versions: set[str] = set()
        self.strict_restore = False  # uninstall needs an explicit result for unverifiable candidates
        # Off: restore one snapshot, including after a restart mid-restore. None means
        # not yet sampled; an empty batch means no more process enumeration until asked.
        self._restore_batch: set[int] | None = None

    @property
    def idle(self) -> bool:
        return not self.enable and not self.strict_restore and self._restore_batch == set()

    def set_enabled(self, enable: bool, full: bool = False) -> None:
        """Re-reconcile every running process in the new mode on the next tick.
        @param full - also search every GPU heap again, even where nothing else changes,
            and retry any previously failed plan resolutions.
        """
        self.enable = enable
        self._restore_batch = None
        self.full_pass_all = self.full_pass_all or full
        if full:
            self.checks_left.clear()
            self.plans = {k: v for k, v in self.plans.items() if v is not None}
            self.unsupported.clear()
            self.attempts.clear()
        self.done.clear()
        self.status.clear()
        self.failures.clear()
        self.retry_at.clear()

    def running(self) -> dict[int, tuple[int, str]]:
        if self.session is None:
            return processes(self.names)
        snapshot = processes()
        # Keep a confirmed browser across GPU restarts. Never promote its name
        # or directory to a persistent rule for other processes.
        self.detected = {pid: entry for pid, entry in self.detected.items()
                         if pid in snapshot and snapshot[pid][1] == entry[1].exe}
        checks = {}
        for child, (parent, exe) in snapshot.items():
            if exe in self.reserved or parent not in snapshot or snapshot[parent][1] != exe:
                continue
            pair = (parent, child, exe)
            left = self.checks_left.get(pair, MAX_ATTEMPTS)
            checks[pair] = 0  # cache both matches and definitive misses until exit
            if not left:
                continue
            try:
                found = electron_pair(parent, child, exe, self.session)
            except OSError:  # a newly spawned child may not have a readable command line yet
                checks[pair] = left - 1
                continue
            if found:
                self.detected.update(found)
        self.checks_left = checks
        return {pid: info for pid, info in snapshot.items()
                if info[1] in self.names or pid in self.detected}

    def target_for(self, p: Proc, image: str):
        if p.pid in self.detected:
            path, target, started = self.detected[p.pid]
            return target if path == Path(image) and p.created() == started else None
        return targets_mod.match(self.targets, image)

    def plan_for(self, module: Path, target, label: str):
        st = module.stat()
        key = (str(module).lower(), st.st_size, st.st_mtime_ns)
        if key not in self.plans:
            try:
                t = time.time()
                plan = resolve.resolve(module, CACHE, log)
                g, b = plan["gpu"], plan["browser"]
                log(f"{label}: resolved in {time.time() - t:.1f}s - {len(g['sites'])} GPU site(s) in "
                    f"{g['constructions']} sRGB construction(s), setter 0x{b['setter']:X} via "
                    f"{b['setter_source']}, {len(b['callers'])} call site(s)")
                self.plans[key] = plan
                self.unsupported.pop(label, None)
            except resolve.ResolveError as e:  # transient I/O errors use the normal retry path
                log(f"{label}: UNSUPPORTED - {e}")
                self.unsupported[label] = str(e)
                self.plans[key] = None
        return self.plans[key]

    def handle(self, pid: int, procs: dict[int, tuple[int, str]]) -> None:
        ppid, exe = procs[pid]
        try:
            p = Proc(pid)
        except OSError as e:
            self.done.add(pid)  # not ours to touch (other user / protected)
            if self.strict_restore and e.errno != 87:
                self.status[pid] = (exe, "?", False, str(e))
            if exe not in self.denied and e.errno == 5:
                self.denied.add(exe)
                log(f"PID {pid} {exe}: cannot be opened (access denied); processes like it are skipped")
            return
        label, role = exe, "?"
        try:
            image = p.image()
            if self.strict_restore and not image:
                raise OSError("could not verify image path")
            target = self.target_for(p, image)
            if target is None:
                self.done.add(pid)  # same file name, different program
                return
            label = target.name
            cmdline = p.command_line()
            if self.strict_restore and not cmdline.strip():
                raise OSError("could not verify process role")
            role = role_of(cmdline)
            if role == "unknown":
                self.attempts[pid] = self.attempts.get(pid, 0) + 1
                if self.attempts[pid] >= 60:
                    self.done.add(pid)
                    self.status[pid] = (label, "?", False, "Could not determine process role")
                    log(f"PID {pid} ({label}): could not verify process role after 60 checks")
                return
            if role == "other":
                self.done.add(pid)
                return
            if role == "browser" and target.embedded and procs.get(ppid, (0, ""))[1] == exe:
                # An Electron executable also runs as plain Node helpers (no --type), always
                # as children of the app itself. Leave those alone; look again only if the
                # parent goes away (a relaunch hands over that way).
                self.waiting[pid] = ppid
                return
            self.waiting.pop(pid, None)
            mod = p.module(target.module or exe)
            if mod is None:
                if self.strict_restore:
                    raise OSError("target module unavailable")
                self.attempts[pid] = self.attempts.get(pid, 0) + 1
                if self.attempts[pid] > 60:
                    self.done.add(pid)
                return
            base, module = mod
            label = target.label(module)
            self.versions.add(label)
            plan = self.plan_for(module, target, label)
            if plan is None:
                self.done.add(pid)
                # An unrecognised auto-discovered build never received a plan.
                # It must not block switching off or uninstalling the correction.
                if self.enable or pid not in self.detected:
                    self.status[pid] = (label, role, False, "unsupported")
                return
            journal_hold(p)
            started = time.perf_counter()
            try:
                p.suspend()
            except OSError:
                journal_release()
                raise
            try:
                if role == "gpu":
                    result = patch_gpu(p, base, plan, self.enable, scan_heap=pid in self.full_pass)
                else:
                    result = patch_browser(p, base, plan, self.enable)
            finally:
                p.resume()
                held_ms = (time.perf_counter() - started) * 1000  # the suspension itself, not the journal's file work
                journal_release()
            if role == "browser":
                result += f", refreshed {refresh_displays(pid)} window(s)"
            self.done.add(pid)
            self.failures.pop(pid, None)
            self.full_pass.discard(pid)
            log(f"PID {pid} {role} ({label}): {result}, suspended {held_ms:.0f} ms")
            self.status[pid] = (label, role, True, result)
        except Exception as e:
            if p.exited():
                # Short-lived launcher processes exit while being looked at; that is not a fault.
                self.done.add(pid)
                self.status.pop(pid, None)
                log(f"PID {pid} {role} ({label}): exited during patching - {e}")
                return
            n = self.failures[pid] = self.failures.get(pid, 0) + 1
            if n < MAX_ATTEMPTS:
                self.retry_at[pid] = time.monotonic() + RETRY_DELAY_S * n
                log(f"PID {pid} {role} ({label}): attempt {n} failed, will retry - {e}")
            else:
                self.done.add(pid)
                log(f"PID {pid} {role} ({label}): FAILED after {n} attempts - {e}")
                self.status[pid] = (label, role, False, str(e))
        finally:
            p.close()

    def tick(self) -> None:
        if JOURNAL.exists():
            recover_suspended()
        if self.idle:
            return
        procs = self.running()
        live = set(procs)
        if not self.enable and not self.strict_restore:
            # New launches are already uncorrected. Don't pull them into an older
            # batch just because one of its members is still waiting for a retry.
            if self._restore_batch is not None:
                live &= self._restore_batch
            self._restore_batch = live
        self.done &= live
        for table in (self.status, self.attempts, self.failures, self.retry_at, self.waiting):
            for pid in set(table) - live:
                del table[pid]
        self.full_pass &= live
        if self.full_pass_all:
            self.full_pass |= live
            self.full_pass_all = False
        now = time.monotonic()
        for pid in sorted(live - self.done):
            if self.waiting.get(pid) in live:
                continue
            if self.retry_at.get(pid, 0) > now:
                continue
            self.handle(pid, procs)
            if JOURNAL.exists():
                # A resume or journal cleanup failed. Do not start another hold.
                return
        if self._restore_batch is not None:
            # A helper waiting on its parent is intentionally ignored, not an
            # unfinished restore. Keep errors visible until exit or manual retry.
            pending = any(self.waiting.get(pid) not in live for pid in live - self.done)
            if not pending and all(ok for _, _, ok, _ in self.status.values()):
                self._restore_batch.clear()
                self.status.clear()  # no stale "running" rows once we stop polling


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd not in ("run", "once", "restore"):
        print(__doc__)
        return 2
    mutex = k32.CreateMutexW(None, False, "Local\\EdgeGamma22Agent")
    if not mutex or ctypes.get_last_error() == 183:
        log("could not acquire the agent mutex; stop the tray before using once/restore")
        return 1
    agent = Agent(enable=cmd != "restore")
    if cmd == "run":
        log(f"agent started (pid {os.getpid()}); targets: {', '.join(t.name for t in agent.targets if t.enabled)}")
        while True:
            agent.tick()
            time.sleep(0.5)
    agent.strict_restore = cmd == "restore"
    # A failed attempt is retried on a later tick; give the retries time to happen.
    deadline = time.monotonic() + RETRY_DELAY_S * MAX_ATTEMPTS * 2
    agent.tick()
    while agent.retry_at.keys() - agent.done and time.monotonic() < deadline:
        time.sleep(0.5)
        agent.tick()
    if agent.strict_restore:
        if JOURNAL.exists():
            log(f"restore incomplete: unresolved hold in {JOURNAL}")
            return 1
        incomplete = []
        for pid, (label, role, ok, reason) in agent.status.items():
            if not ok:
                incomplete.append(f"{label} PID {pid} ({role}): {reason}")
        for pid in agent.retry_at.keys() - agent.done:
            incomplete.append(f"PID {pid} still awaiting retry")
        for reason in incomplete:
            log(f"restore incomplete: {reason}")
        return int(bool(incomplete))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
