"""Unit tests. No process is opened, suspended or written to; no network access.

    python -m unittest discover -s tests -v
"""
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import resolve
import targets
from capstone import CS_ARCH_X86, CS_MODE_64, Cs


class TargetMatching(unittest.TestCase):
    def setUp(self):
        self.targets = targets.load()

    def name_for(self, image):
        t = targets.match(self.targets, image)
        return t.name if t else None

    def test_shipped_config_is_valid(self):
        self.assertIn("Edge", {t.name for t in self.targets})

    def test_edge_and_electron_apps_match_by_full_path(self):
        self.assertEqual(self.name_for(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"), "Edge")
        import os
        local = os.environ["LOCALAPPDATA"]
        self.assertEqual(self.name_for(local + r"\Programs\DeepSeek Harness\DeepSeek Harness.exe"), "DeepSeek Harness")
        self.assertEqual(self.name_for(
            r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1103.7773.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe"), "Codex")

    def test_claude_code_cli_is_never_a_target(self):
        import os
        home = os.environ["USERPROFILE"]
        for image in (home + r"\.local\bin\claude.exe", r"C:\Tools\claude.exe",
                      home + r"\AppData\Roaming\npm\node_modules\claude\claude.exe"):
            self.assertIsNone(self.name_for(image), image)

    def test_same_name_elsewhere_is_not_matched(self):
        self.assertIsNone(self.name_for(r"C:\Temp\msedge.exe"))
        self.assertIsNone(self.name_for(r"C:\Program Files (x86)\Microsoft\Edge\Application2\msedge.exe"))
        self.assertIsNone(self.name_for(r"C:\Program Files (x86)\Microsoft\Edge\Application\other.exe"))

    def test_disabled_target_is_skipped(self):
        self.assertIsNone(self.name_for(
            r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application\157.0.4341.42\msedgewebview2.exe"))

    def test_enabled_accepts_only_json_booleans(self):
        entry = {"name": "X", "exe": "x.exe", "dirs": ["C:\\Program Files\\Xapp\\"]}
        self.assertTrue(targets.parse([entry])[0].enabled)
        for flag in (True, False):
            self.assertIs(targets.parse([dict(entry, enabled=flag)])[0].enabled, flag)
        for flag in ("false", "true", None, 0, 1, []):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, "enabled"):
                targets.parse([dict(entry, enabled=flag)])

    def test_malformed_entries_are_rejected(self):
        ok = {"name": "X", "exe": "x.exe", "dirs": ["C:\\Program Files\\Xapp\\"]}
        targets.parse([ok])
        for bad in ({**ok, "dirs": ["C:\\Program Files\\Xapp"]},      # no trailing separator
                    {**ok, "dirs": ["Xapp\\"]},                        # relative
                    {**ok, "dirs": ["C:\\"]},                          # far too broad
                    {**ok, "dirs": []},
                    {**ok, "exe": "dir\\x.exe"},
                    {**ok, "exe": "x"},
                    {**ok, "dir": ["C:\\Program Files\\Xapp\\"]},      # misspelt field
                    {**ok, "dirs": ["%NO_SUCH_VARIABLE_EG22%\\Xapp\\"]}):
            with self.assertRaises((ValueError, KeyError), msg=str(bad)):
                targets.parse([bad])

    def test_label_uses_version_directory_only_when_there_is_one(self):
        edge = next(t for t in self.targets if t.name == "Edge")
        self.assertEqual(edge.label(Path(r"C:\x\157.0.4341.42\msedge.dll")), "Edge 157.0.4341.42")
        self.assertEqual(edge.label(Path(r"C:\x\app\chrome.dll")), "Edge")


class Roles(unittest.TestCase):
    def test_role_of(self):
        self.assertEqual(agent.role_of('"C:\\a\\msedge.exe" --profile-directory=Default'), "browser")
        self.assertEqual(agent.role_of('"C:\\a\\msedge.exe" --type=gpu-process --x'), "gpu")
        self.assertEqual(agent.role_of('"C:\\a\\msedge.exe" --type=renderer'), "other")
        self.assertEqual(agent.role_of('"C:\\a\\msedge.exe" --type=utility'), "other")
        self.assertEqual(agent.role_of(""), "unknown")
        self.assertEqual(agent.role_of("   "), "unknown")


class Logging(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(agent.sys, "stdout", None))

    def test_a_log_that_cannot_be_written_does_not_stop_the_caller(self):
        with patch.object(agent, "LOG", self.dir):   # a directory in its place: writing fails
            agent.log("lost")

    def test_a_full_log_that_cannot_be_renamed_is_still_written_to(self):
        full = self.dir / "full.log"
        full.write_bytes(bytes((1 << 20) + 1))
        with (patch.object(agent, "LOG", full),
              patch.object(Path, "replace", side_effect=PermissionError(13, "in use"))):
            agent.log("kept")
        self.assertTrue(full.read_text(encoding="utf-8").endswith(" kept\n"))


class SearchedMemory(unittest.TestCase):
    def test_only_committed_private_writable_memory_that_is_not_a_device_mapping(self):
        free, reserve, mapped = 0x10000, agent.MEM_RESERVE, 0x40000
        commit, private = agent.MEM_COMMIT, agent.MEM_PRIVATE
        layout = [  # size, state, type, protection, searched
            (0x10000, free, 0, 0, False),
            (0x1000, commit, private, 0x04, True),              # read-write
            (0x2000, commit, private, 0x04 | 0x400, False),     # write-combined: video memory from the driver
            (0x1000, commit, private, 0x04 | 0x200, False),     # no-cache
            (0x1000, commit, private, 0x04 | 0x100, False),     # guard page
            (0x1000, reserve, private, 0, False),
            (0x1000, commit, mapped, 0x04, False),
            (0x3000, commit, private, 0x02, False),             # read-only
            (0x1000, commit, private, 0x40, True),              # read-write-execute
        ]
        regions, at = [], 0
        for size, state, kind, protection, searched in layout:
            regions.append((at, size, state, kind, protection, searched))
            at += size

        def query(_handle, addr, info, _size):
            for base, size, state, kind, protection, _ in regions:
                if base <= addr < base + size:
                    m = info._obj
                    m.BaseAddress, m.RegionSize, m.State, m.Type, m.Protect = base, size, state, kind, protection
                    return 1
            return 0

        proc = agent.Proc.__new__(agent.Proc)
        proc.h = None
        with patch.object(agent.k32, "VirtualQueryEx", query):
            found = list(proc.private_regions())
        self.assertEqual(found, [(base, size) for base, size, *_, searched in regions if searched])


class FakeProc:
    """An address space made of byte arrays; records every write."""
    h = None

    def __init__(self, regions):
        self.regions = {base: bytearray(data) for base, data in regions.items()}
        self.writes = []
        self.allocated = None

    def _find(self, addr, size):
        for base, data in self.regions.items():
            if base <= addr and addr + size <= base + len(data):
                return base, data
        raise OSError(299, f"read 0x{addr:X}")

    def read(self, addr, size):
        base, data = self._find(addr, size)
        return bytes(data[addr - base:addr - base + size])

    def write(self, addr, payload, code=True):
        base, data = self._find(addr, len(payload))
        data[addr - base:addr - base + len(payload)] = payload
        self.writes.append((addr, bytes(payload)))

    def private_regions(self):
        self.scans = getattr(self, "scans", 0) + 1
        return iter([(base, len(self.regions[base])) for base in getattr(self, "heap", ())])

    def alloc_near(self, base, size):
        self.allocated = base + 0x100000
        self.regions[self.allocated] = bytearray(size)
        return self.allocated


def disp_target(at, instruction):
    return at + len(instruction) + struct.unpack("<i", instruction[-4:])[0]


class GpuPatch(unittest.TestCase):
    BASE = 0x7FF600000000
    TF, GAMMA = 0x5000, 0x6000

    def make(self):
        lea = bytes.fromhex("488d0d") + agent.rel32(0x1000, 7, self.TF)          # lea rcx,[TF]
        load1 = bytes.fromhex("0f1005") + agent.rel32(0x1010, 7, self.TF)        # movups xmm0,[TF]
        load2 = bytes.fromhex("440f1005") + agent.rel32(0x1020, 8, self.TF + 12)  # movups xmm8,[TF+12]
        code = bytearray(0x100)
        code[0x00:0x07], code[0x10:0x17], code[0x20:0x28] = lea, load1, load2
        plan = {"gpu": {"gamma22_rva": self.GAMMA, "sites": [
            {"kind": "lea", "rva": 0x1000, "original": lea.hex(), "add": 0},
            {"kind": "copy", "rva": 0x1010, "original": load1.hex(), "add": 0},
            {"kind": "copy", "rva": 0x1020, "original": load2.hex(), "add": 12}]}}
        proc = FakeProc({self.BASE + 0x1000: code,
                         self.BASE + self.GAMMA: bytearray(resolve.GAMMA22_TF + bytes(16))})
        return proc, plan, bytes(code)

    def test_site_bytes_point_at_gamma_plus_add(self):
        _proc, plan, _ = self.make()
        for s in plan["gpu"]["sites"]:
            orig, patched = agent.site_bytes(s, self.GAMMA)
            self.assertEqual(len(orig), len(patched))
            self.assertEqual(orig[:-4], patched[:-4])
            self.assertEqual(disp_target(s["rva"], patched), self.GAMMA + s["add"])

    def test_enable_is_idempotent_and_restore_returns_original_bytes(self):
        proc, plan, original = self.make()
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, True).startswith("3/3 site(s) patched"))
        patched = bytes(proc.regions[self.BASE + 0x1000])
        self.assertNotEqual(patched, original)
        proc.writes.clear()
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, True).startswith("0/3"))
        self.assertEqual(proc.writes, [])
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, False).startswith("3/3 site(s) restored"))
        self.assertEqual(bytes(proc.regions[self.BASE + 0x1000]), original)

    def test_heap_is_searched_only_when_something_changed_or_on_request(self):
        proc, plan, _ = self.make()
        heap = 0x20000000
        proc.regions[heap] = bytearray(64) + bytearray(resolve.SRGB_TF + resolve.SRGB_GAMUT) + bytearray(64)
        proc.heap = [heap]
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, True).endswith("1 live sRGB object(s)"))
        self.assertEqual(proc.scans, 1)
        self.assertEqual(bytes(proc.regions[heap][64:64 + 28]), resolve.GAMMA22_TF)   # the live object was fixed
        # Everything is in place now: a second pass must not walk the heap again...
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, True).endswith("already in place"))
        self.assertEqual(proc.scans, 1)
        # ...unless a full pass is asked for (the user's "re-apply").
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, True, scan_heap=True).endswith("0 live sRGB object(s)"))
        self.assertEqual(proc.scans, 2)
        # Switching off changes the sites, so it searches and puts the object back.
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, False).endswith("1 live sRGB object(s)"))
        self.assertEqual(bytes(proc.regions[heap][64:64 + 28]), resolve.SRGB_TF)

    def test_pass_cut_short_in_the_heap_is_finished_by_any_later_pass(self):
        heap = 0x20000000
        for first, then in ((True, True), (True, False), (False, False), (False, True)):
            with self.subTest(first="on" if first else "off", then="on" if then else "off"):
                proc, plan, original = self.make()
                proc.regions[heap] = bytearray(resolve.SRGB_TF + resolve.SRGB_GAMUT) * 2
                proc.heap = [heap]
                agent.patch_gpu(proc, self.BASE, plan, True)
                patched = bytes(proc.regions[self.BASE + 0x1000])
                if first:  # switching on needs a process that is off
                    agent.patch_gpu(proc, self.BASE, plan, False)
                # The pass dies on the second live object (write error, or the agent is killed).
                write = proc.write
                def fail_second_object(addr, payload, code=True):
                    if addr == heap + len(resolve.SRGB_TF + resolve.SRGB_GAMUT):
                        raise OSError(299, "write")
                    write(addr, payload, code)
                proc.write = fail_second_object
                with self.assertRaises(OSError):
                    agent.patch_gpu(proc, self.BASE, plan, first)
                # A new agent (tray restart, rerun of uninstall) knows nothing of it, and still finishes.
                proc.write = write
                self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, then).endswith(" 1 live sRGB object(s)"))
                tf = resolve.GAMMA22_TF if then else resolve.SRGB_TF
                self.assertEqual(bytes(proc.regions[heap]), (tf + resolve.SRGB_GAMUT) * 2)
                self.assertEqual(bytes(proc.regions[self.BASE + 0x1000]), patched if then else original)

    def test_unreadable_part_of_the_heap_leaves_the_pass_unfinished(self):
        proc, plan, _ = self.make()
        hidden, plain, obj = 0x20000000, 0x30000000, resolve.SRGB_TF + resolve.SRGB_GAMUT
        proc.regions[hidden], proc.regions[plain] = bytearray(obj), bytearray(obj)
        proc.heap = [hidden, plain]
        read = proc.read
        def hidden_unreadable(addr, size):
            if addr == hidden:
                raise OSError(299, "read")
            return read(addr, size)
        proc.read = hidden_unreadable
        with self.assertRaises(OSError):     # it used to be skipped, and the pass reported success
            agent.patch_gpu(proc, self.BASE, plan, True)
        fixed = resolve.GAMMA22_TF + resolve.SRGB_GAMUT
        self.assertEqual(proc.regions[plain], fixed)      # what could be read was still fixed
        proc.read = read
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, True).endswith(" 1 live sRGB object(s)"))
        self.assertEqual(proc.regions[hidden], fixed)

    def test_live_object_is_the_curve_followed_by_the_srgb_gamut_wherever_it_lies(self):
        proc, plan, _ = self.make()
        heap, block, obj = 0x20000000, 1 << 22, resolve.SRGB_TF + resolve.SRGB_GAMUT
        other_gamut = resolve.SRGB_TF + bytes(len(resolve.SRGB_GAMUT))
        memory = bytearray(block + 4096)
        memory[64:64 + len(other_gamut)] = other_gamut       # the sRGB curve with other primaries
        memory[block - 10:block - 10 + len(obj)] = obj       # across the boundary between two reads
        memory[block + 512:block + 512 + len(obj)] = obj
        proc.regions[heap] = bytearray(memory)
        proc.heap = [heap]
        self.assertTrue(agent.patch_gpu(proc, self.BASE, plan, True).endswith(" 2 live sRGB object(s)"))
        for at in (block - 10, block + 512):
            memory[at:at + len(resolve.GAMMA22_TF)] = resolve.GAMMA22_TF
        self.assertEqual(proc.regions[heap], memory)         # the two objects, each once; nothing else

    def test_unexpected_bytes_leave_the_process_untouched(self):
        proc, plan, _ = self.make()
        code = proc.regions[self.BASE + 0x1000]
        code[0x20:0x28] = bytes.fromhex("440f1005") + agent.rel32(0x1020, 8, 0x7000)  # points elsewhere
        proc.regions[self.BASE + 0x7000] = bytearray(64)
        before = bytes(code)
        with self.assertRaises(OSError):
            agent.patch_gpu(proc, self.BASE, plan, True)
        self.assertEqual(proc.writes, [])            # the first two sites were not written either
        self.assertEqual(bytes(code), before)


class BrowserPatch(unittest.TestCase):
    BASE = 0x7FF600000000

    def make(self):
        calls = {0x2000: bytes.fromhex("e8") + agent.rel32(0x2000, 5, 0x9000),
                 0x2040: bytes.fromhex("e8") + agent.rel32(0x2040, 5, 0x9000)}
        code = bytearray(0x100)
        for rva, c in calls.items():
            code[rva - 0x2000:rva - 0x2000 + 5] = c
        plan = {"browser": {"setter": 0x9000, "callers": [
            {"rva": rva, "kind": "call", "original": c.hex()} for rva, c in calls.items()]}}
        return FakeProc({self.BASE + 0x2000: code}), plan, bytes(code)

    def test_stub_layout(self):
        stub = agent.build_stub(0x1122334455667788)
        self.assertTrue(stub.startswith(agent.STUB_PREFIX))
        self.assertEqual(struct.unpack("<Q", stub[-8:])[0], 0x1122334455667788)
        call_at = stub.index(bytes.fromhex("ff15"))
        self.assertEqual(call_at + 6 + struct.unpack("<i", stub[call_at + 2:call_at + 6])[0], len(stub) - 8)
        self.assertEqual(4 + 1 + stub[4], stub.index(bytes.fromhex("ff25")))   # jne lands on the tail jump

    def test_redirect_idempotent_restore(self):
        proc, plan, original = self.make()
        self.assertTrue(agent.patch_browser(proc, self.BASE, plan, True).startswith("2/2 setter call(s) redirected"))
        code = bytes(proc.regions[self.BASE + 0x2000])
        for rva in (0x2000, 0x2040):
            call = code[rva - 0x2000:rva - 0x2000 + 5]
            self.assertEqual(self.BASE + rva + 5 + struct.unpack("<i", call[1:])[0], proc.allocated)
        first_stub = proc.allocated
        self.assertTrue(agent.patch_browser(proc, self.BASE, plan, True).startswith("0/2"))
        self.assertEqual(proc.allocated, first_stub)     # no second stub for an already patched process
        self.assertTrue(agent.patch_browser(proc, self.BASE, plan, False).startswith("2/2 setter call(s) restored"))
        self.assertEqual(bytes(proc.regions[self.BASE + 0x2000]), original)

    def test_unexpected_call_target_changes_nothing(self):
        proc, plan, _ = self.make()
        code = proc.regions[self.BASE + 0x2000]
        code[0x40:0x45] = bytes.fromhex("e8") + agent.rel32(self.BASE + 0x2040, 5, self.BASE + 0x2080)
        before = bytes(code)
        with self.assertRaises(OSError):
            agent.patch_browser(proc, self.BASE, plan, True)
        self.assertEqual(bytes(code), before)
        self.assertIsNone(proc.allocated)


class FakeText:
    """Just enough of resolve.Text for the instruction-level recognisers."""
    decode = resolve.Text.decode

    def __init__(self, rva, code):
        self.rva, self.blob = rva, bytes(code)
        self.cs = Cs(CS_ARCH_X86, CS_MODE_64)
        self.cs.detail = True


class InlineCopyRecognition(unittest.TestCase):
    RVA, TF, GAMUT = 0x1000, 0x5000, 0x6000

    def build(self, second_store="0f114018", between="4c8d7828", gamut_target=None, tf2=None,
              first=("0f1005", "0f11400c")):
        code = bytearray()

        def emit(hexbytes, target=None):
            raw = bytes.fromhex(hexbytes)
            if target is not None:
                raw += agent.rel32(self.RVA + len(code), len(raw) + 4, target)
            code.extend(raw)

        emit(first[0], self.TF)                     # movups xmm0,[TF]
        emit(first[1])                              # movups [rax+0xc],xmm0
        emit("0f1005", self.TF + 12 if tf2 is None else tf2)
        emit(second_store)                          # movups [rax+0x18],xmm0
        emit(between)                               # lea r15,[rax+0x28]
        emit("0f1005", self.GAMUT if gamut_target is None else gamut_target)
        emit("0f114028")
        emit("c3")
        return FakeText(self.RVA, code)

    def sites(self, text):
        return resolve.inline_copy_sites(text, self.TF, 3, {self.GAMUT})

    def test_recognised_with_both_halves(self):
        sites = self.sites(self.build())
        self.assertEqual([(s["kind"], s["rva"], s["add"]) for s in sites],
                         [("copy", 0x1000, 0), ("copy", 0x100B, 12)])
        self.assertEqual(disp_target(sites[1]["rva"], bytes.fromhex(sites[1]["original"])), self.TF + 12)

    def test_recognised_when_the_first_half_goes_through_xmm8(self):
        # movups xmm8,[TF]; movups [rax+0xc],xmm8. Without its REX prefix the load reads as one
        # into xmm0, which the store does not match; that must not end the attempt.
        text = self.build(first=("440f1005", "440f11400c"))
        sites = resolve.inline_copy_sites(text, self.TF, 4, {self.GAMUT})
        self.assertEqual([(s["rva"], s["add"]) for s in sites], [(0x1000, 0), (0x100D, 12)])
        self.assertTrue(sites[0]["original"].startswith("440f1005"))   # the whole instruction, prefix included

    def test_rejected_when_halves_do_not_land_12_bytes_apart(self):
        self.assertIsNone(self.sites(self.build(second_store="0f114020")))   # [rax+0x20]

    def test_rejected_without_the_srgb_gamut(self):
        self.assertIsNone(self.sites(self.build(gamut_target=0x7000)))       # some other gamut

    def test_rejected_when_second_half_reads_something_else(self):
        self.assertIsNone(self.sites(self.build(tf2=0x7000)))

    def test_rejected_when_control_flow_intervenes(self):
        self.assertIsNone(self.sites(self.build(between="eb00")))            # jmp before the gamut

    def test_comparison_against_the_constant_is_not_a_construction(self):
        # movdqu xmm0,[TF]; movdqu xmm1,[r14+0xc]; pcmpeqb xmm1,xmm0 ... (an "is this sRGB?" test)
        code = bytes.fromhex("f30f6f05") + agent.rel32(self.RVA, 8, self.TF) + bytes.fromhex("f3410f6f4e0c660f74c8c3")
        self.assertIsNone(resolve.inline_copy_sites(FakeText(self.RVA, code), self.TF, 4, {self.GAMUT}))


class FakeImage:
    """Just enough of resolve.Image for a real resolve.Text: a .text section that is one function."""

    def __init__(self, rva, code):
        self.rva, self.data = rva, bytes(code)

    def section(self, name):
        return name, self.rva, len(self.data), 0, len(self.data)

    def functions(self):
        import numpy
        starts = numpy.array([self.rva], dtype=numpy.int64)
        return starts, numpy.array([self.rva + len(self.data)], dtype=numpy.int64), starts


class SplitSetter(unittest.TestCase):
    """Edge 158 lays the setter out in chunks: the entry, and the rest chained to it.

    Here the rest is split once more, so the last chunk is chained to the body, not to the entry,
    and its unwind info carries one unwind code (padded to two) before the chain. As in Edge 158,
    the entry lies above the chunks it jumps to.
    """
    BODY, TAIL, ENTRY, XDATA, PDATA = 0x1000, 0x1080, 0x1100, 0x2000, 0x3000
    # The setter as Edge 154-157 compiled it, from its first instruction after `je`.
    REST = bytes.fromhex(
        "0fb6ca83f901741485c9753d410fb6d0eb12410fb6d04883ca04eb08410fb6d04883ca02"
        "4c8b44243889d1c1e1068d3c914801c7b9110000004c89cef3a54c8984d0980100005f5ec3")
    TAIL_SIZE = 11   # mov [rax+rdx*8+0x198],r8; pop rdi; pop rsi; ret

    def image(self, chained=True):
        data = bytearray(0x4000)
        # push rsi; push rdi; mov rax,rcx; cmp dl,2; je BODY+0x12; jmp BODY
        entry = bytes.fromhex("56574889c880fa020f84") + agent.rel32(self.ENTRY + 8, 6, self.BODY + 0x12)
        entry += b"\xe9" + agent.rel32(self.ENTRY + 14, 5, self.BODY)
        body, tail = self.REST[:-self.TAIL_SIZE], self.REST[-self.TAIL_SIZE:]
        ends = {}
        for at, code in ((self.ENTRY, entry), (self.BODY, body), (self.TAIL, tail)):
            data[at:at + len(code)] = code
            ends[at] = at + len(code)
        flag = "21" if chained else "01"                                   # UNW_FLAG_CHAININFO
        data[self.XDATA:self.XDATA + 4] = bytes.fromhex("01000000")
        data[self.XDATA + 0x10:self.XDATA + 0x20] = (
            bytes.fromhex(flag + "000000") + struct.pack("<III", self.ENTRY, ends[self.ENTRY], self.XDATA))
        data[self.XDATA + 0x20:self.XDATA + 0x34] = (
            bytes.fromhex(flag + "000100" + "00000000")                    # one code, padded to two
            + struct.pack("<III", self.BODY, ends[self.BODY], self.XDATA + 0x10))
        data[self.PDATA:self.PDATA + 36] = struct.pack(
            "<9I", self.BODY, ends[self.BODY], self.XDATA + 0x10, self.TAIL, ends[self.TAIL], self.XDATA + 0x20,
            self.ENTRY, ends[self.ENTRY], self.XDATA)
        sections = [(".text", 0x1000, 0x1000, 0x1000, 0x1000), (".rdata", self.XDATA, 0x1000, self.XDATA, 0x1000),
                    (".pdata", self.PDATA, 36, self.PDATA, 0x1000)]
        return resolve.Image(Path("split.dll"), bytes(data), 0x180000000, sections)

    def test_setter_is_found_at_its_entry(self):
        text = resolve.Text(self.image())
        self.assertEqual(list(text.roots), [self.ENTRY] * 3)
        self.assertEqual(resolve.setter_by_signature(text), [self.ENTRY])
        resolve.verify_setter(text, self.ENTRY)

    def test_unchained_chunks_are_separate_functions(self):
        # No chunk alone looks like the setter: the chains are what join them.
        self.assertEqual(resolve.setter_by_signature(resolve.Text(self.image(chained=False))), [])


class SetterCallers(unittest.TestCase):
    RVA, SETTER = 0x1000, 0x9000
    TRAP = "670fb94001"   # ud1 eax,[eax+1]: clang's trap, five bytes, which capstone 5 takes for three

    def text(self, *parts):
        code = bytearray()
        for part in parts:
            code += (b"\xe8" + agent.rel32(self.RVA + len(code), 5, self.SETTER)) if part == "call" else bytes.fromhex(part)
        return resolve.Text(FakeImage(self.RVA, code))

    def test_call_after_a_trap_is_found(self):
        text = self.text("55", self.TRAP, "4889de", "call", "c3")    # push rbp; trap; mov rsi,rbx; call; ret
        self.assertEqual([(c["kind"], c["rva"]) for c in resolve.setter_callers(text, self.SETTER)],
                         [("call", 0x1009)])

    def test_trap_keeps_the_walk_in_step_in_every_addressing_form(self):
        # [eax+1]; [rsp+0x100] (SIB and disp32); eax,eax (no memory operand); [rip+1]; ret
        text = self.text(self.TRAP, "0fb9842400010000", "0fb9c0", "0fb90501000000", "c3")
        self.assertEqual(sorted(text.instruction_starts(0x1000, 0x1000 + len(text.blob))),
                         [0x1000, 0x1005, 0x100D, 0x1010, 0x1017])

    def test_bytes_that_only_read_as_a_call_refuse_the_image(self):
        # movabs rax, imm64 whose immediate holds E8 and the displacement that would reach the setter
        inside = b"\xe8" + agent.rel32(self.RVA + 2, 5, self.SETTER)
        text = self.text("48b8" + (inside + bytes(3)).hex(), "c3")
        with self.assertRaises(resolve.ResolveError):   # it used to be left out of the plan without a word
            resolve.setter_callers(text, self.SETTER)

    def test_setter_callers_at_offset_zero_ignores_trailing_e8(self):
        # disp32 at offset 0 pointing to SETTER, plus a trailing 0xE8 at u8[-1]; must not wrap around.
        code = agent.rel32(self.RVA - 1, 5, self.SETTER) + b"\x90\xe8"
        text = resolve.Text(FakeImage(self.RVA, code))
        self.assertEqual(resolve.setter_callers(text, self.SETTER), [])


class TextAndImageEdges(unittest.TestCase):
    def test_rel32_refs_many_across_chunks_and_paths(self):
        for rva in (0x1000, 0x7FFFFFF0):
            with self.subTest(rva=hex(rva)):
                t1, t2 = rva + 0x5000, rva + 0x6000
                code = bytearray(40)
                code[2:7] = b"\xe8" + agent.rel32(rva + 2, 5, t1)     # disp32 at 3
                code[14:19] = b"\xe9" + agent.rel32(rva + 14, 5, t2)   # disp32 at 15 (straddles chunk=16)
                code[24:29] = b"\xe8" + agent.rel32(rva + 24, 5, t1)   # disp32 at 25
                code[-4:] = struct.pack("<i", t2 - (rva + len(code)))
                text = resolve.Text(FakeImage(rva, code))
                got = text.rel32_refs_many([t1, t2], chunk=16)
                self.assertEqual(list(got[t1]), [3, 25])
                self.assertEqual(list(got[t2]), [15, 36])

    def test_rel32_refs_in_short_sections(self):
        for rva in (0x1000, 0x80000000):
            for size in range(5):
                with self.subTest(rva=hex(rva), size=size):
                    text = resolve.Text(FakeImage(rva, bytes(size)))
                    self.assertEqual(text.rel32_refs(rva + 4).tolist(), [0] if size == 4 else [])

    def test_modrm_size_at_end_and_empty_pdata(self):
        self.assertEqual(resolve._modrm_size(b"\x67\x0f\xb9", 3), 0)
        self.assertEqual(resolve._modrm_size(b"\x04", 0), 2)
        img = resolve.Image(Path("empty.dll"), bytes(0x200), 0x180000000,
                            [(".pdata", 0x1000, 0x100, 0x100, 0x100)])
        starts, ends, roots = img.functions()
        self.assertEqual((len(starts), len(ends), len(roots)), (0, 0, 0))


class PlanCache(unittest.TestCase):
    def test_v3_plan_is_reanalysed_for_section_end(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        image = tmp / "image.dll"
        image.write_bytes(bytes(256))
        (tmp / "plans").mkdir()
        (tmp / "plans" / f"{resolve.sha256(image)}.json").write_text('{"resolver": 3}')
        with self.assertRaisesRegex(resolve.ResolveError, "not a PE file"):
            resolve.resolve(image, tmp)

    def test_damaged_cache_file_is_ignored_and_the_image_analysed_again(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        image = tmp / "image.dll"
        image.write_bytes(bytes(256))                          # readable, but not a PE file
        (tmp / "plans").mkdir()
        (tmp / "plans" / f"{resolve.sha256(image)}.json").write_bytes(bytes(64))   # zero-filled, as a power cut leaves it
        with self.assertRaisesRegex(resolve.ResolveError, "not a PE file"):   # it got as far as the analysis
            resolve.resolve(image, tmp)


class BrokerView(unittest.TestCase):
    """How the tray reads the broker's published state. No pipe is opened here."""
    NOW = 1_800_000_000.0

    def state(self, **fields):
        import time
        base = {"state": "ACTIVE", "actual": "PATCHED", "hdr_state": "ON",
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.NOW - 5))}
        return {**base, **fields}

    def level(self, state):
        import broker
        return broker.describe(state, now=self.NOW)[0]

    def test_unreachable_broker_is_down(self):
        self.assertEqual(self.level(None), "down")

    def test_corrected_states_are_ok(self):
        self.assertEqual(self.level(self.state()), "ok")
        self.assertEqual(self.level(self.state(state="REMOTE")), "ok")
        self.assertEqual(self.level(self.state(hdr_state="OFF")), "ok")       # policy keep: still patched
        self.assertEqual(self.level(self.state(state="BLOCKED_PENDING_REBOOT")), "ok")

    def test_on_but_not_corrected_yet_is_pending_not_an_error(self):
        for name in ("ACTIVE", "HOLD", "REMOTE"):
            for actual in ("ORIGINAL", "UNREADABLE"):
                self.assertEqual(self.level(self.state(state=name, actual=actual)), "pending", (name, actual))

    def test_user_switch_off(self):
        self.assertEqual(self.level(self.state(state="PAUSED", actual="ORIGINAL")), "off")
        self.assertEqual(self.level(self.state(state="PAUSED", actual="PATCHED")), "off")   # restore still gated

    def test_states_that_need_attention(self):
        for name in ("BLOCKED_UNSUPPORTED", "BLOCKED_FAILED", "BLOCKED_CONFIG", "STOPPED"):
            self.assertEqual(self.level(self.state(state=name, actual="ORIGINAL")), "error", name)
        self.assertEqual(self.level(self.state(state="BLOCKED_PENDING_REBOOT", actual="ORIGINAL")), "error")

    def test_stale_or_malformed_state_is_an_error(self):
        import time
        old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.NOW - 600))
        self.assertEqual(self.level(self.state(updated_at=old)), "error")
        self.assertEqual(self.level(self.state(updated_at="garbage")), "error")
        self.assertEqual(self.level({"state": "ACTIVE", "actual": "PATCHED"}), "error")     # no timestamp at all
        # A broker that says it stopped is reported as stopped, however old the note is.
        self.assertEqual(self.level(self.state(state="STOPPED", updated_at=old)), "error")


class TrayIcons(unittest.TestCase):
    def test_static_icon_assets_exist_without_pillow(self):
        import importlib
        from unittest.mock import patch

        assets = Path(__file__).resolve().parents[1] / "assets"
        with patch.dict(sys.modules, {"PIL": None}):
            sys.modules.pop("icons", None)
            icons = importlib.import_module("icons")
            for light in (False, True):
                paths = icons.asset_paths(assets, light=light)
                self.assertEqual(set(paths), {"on", "pending", "off", "error"})
                for path in paths.values():
                    self.assertTrue(path.is_file(), path)


if __name__ == "__main__":
    unittest.main()
