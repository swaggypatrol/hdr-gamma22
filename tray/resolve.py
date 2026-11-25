"""Version-independent discovery of the gamma 2.2 patch sites in a Chromium image (read-only).

Works on msedge.dll, chrome.dll and Electron executables (Chromium linked into the .exe).

Core principle (from Browser Gamma Fix, re-derived without byte layouts):

* GPU process: every place that builds Skia's sRGB colour space reads the skcms sRGB
  transfer function (TF) constant. Point those reads at the gamma 2.2 TF constant instead.
  Found from the float constants, which are fixed by the sRGB / skcms specs, not from
  instruction bytes. Two compiled shapes are recognised:
    "lea"   lea rcx, [sRGB TF]; lea rdx, [sRGB gamut]; call make; mov [singleton], rax
            (Edge, Electron: the factory is called with pointers)
    "copy"  movups xmm, [sRGB TF]; movups [obj+d], xmm; movups xmm, [sRGB TF+12];
            movups [obj+d+12], xmm; ... movups xmm, [sRGB gamut]
            (Chrome-style official builds: the constructor is inlined and the 28-byte TF
            is copied with two overlapping 16-byte moves)
* Browser process: gfx::DisplayColorSpaces::SetOutputColorSpaceAndFormat
  (SetOutputColorSpaceAndFormat; usage in dl, needs_alpha in r8b, ColorSpace* in r9, format on the stack).
  ScreenWin sets usage 1/2 (WCG/HDR) to the scRGB F16 output but leaves usage 0
  (sRGB) on the SDR path.  Redirect every call site to a stub that, when usage
  == 2 (HDR), also performs the same call with usage 0.  This does not depend on
  how the caller's loop is compiled.

The setter is located by a semantic signature. An ambiguous signature is a hard failure:
nothing is downloaded, nothing is guessed.

Anything not recognised with certainty raises ResolveError: callers must patch nothing.
"""
from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG

SRGB_TF = bytes.fromhex("9a9919406ea7723f1989553d91839e3de6ae253d0000000000000000")
SRGB_GAMUT = bytes.fromhex(
    "0044df3e0032c53e0080123e00d4633e0085373f0040783d0000643c00d0c63d00cf363f")
GAMMA22_TF = bytes.fromhex("cdcc0c400000803f0000000000000000000000000000000000000000")
SETTER_NAMES = ("gfx::DisplayColorSpaces::SetOutputColorSpaceAndFormat",
                "gfx::DisplayColorSpaces::SetOutputColorSpaceAndBufferFormat")
# 2: sites carry kind/add (inline "copy" constructions).
# 3: every call to the setter is in the plan or the image is refused (four were missing from
#    each Codex plan); inline copies through xmm8-xmm15 are recognised.
# 4: include a four-byte displacement ending exactly at the section boundary.
RESOLVER_VERSION = 4
VECTOR_MOVES = ("movups", "movaps", "movdqu", "movdqa")


class ResolveError(Exception):
    pass


@dataclass
class Image:
    path: Path
    data: bytes
    image_base: int
    sections: list  # (name, rva, vsize, raw_off, raw_size)

    @classmethod
    def load(cls, path: Path) -> "Image":
        data = path.read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            raise ResolveError("not a PE file")
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        opt = pe + 24
        if struct.unpack_from("<H", data, opt)[0] != 0x20B:
            raise ResolveError("not PE32+")
        image_base = struct.unpack_from("<Q", data, opt + 24)[0]
        sections = []
        for i in range(nsec):
            off = opt + opt_size + 40 * i
            name = data[off:off + 8].rstrip(b"\0").decode("latin-1")
            vsize, rva, raw_size, raw_off = struct.unpack_from("<IIII", data, off + 8)
            sections.append((name, rva, vsize, raw_off, raw_size))
        return cls(path, data, image_base, sections)

    def section(self, name):
        for s in self.sections:
            if s[0] == name:
                return s
        raise ResolveError(f"no {name} section")

    def bytes_at(self, rva: int, size: int) -> bytes:
        for _n, va, vsize, raw, rsize in self.sections:
            if va <= rva < va + max(vsize, rsize):
                off = raw + rva - va
                return self.data[off:off + size]
        raise ResolveError(f"RVA 0x{rva:X} not mapped")

    def find_all(self, needle: bytes, section: str) -> list[int]:
        _n, va, _vs, raw, rsize = self.section(section)
        out, pos, end = [], raw, raw + rsize
        while (pos := self.data.find(needle, pos, end)) >= 0:
            out.append(va + pos - raw)
            pos += 1
        return out

    def functions(self):
        """(starts, ends, roots) of every .pdata entry, sorted by start.

        A function can be laid out as several chunks, each with its own entry (Edge 158 does
        this to most of its functions). The unwind info of a chunk that continues another
        is chained to that chunk's entry; roots[i] is where the function chunk i belongs to
        begins, its own start when it is not chained.
        """
        _n, va, _vs, raw, rsize = self.section(".pdata")
        ent = self.data[raw:raw + rsize]
        arr = np.frombuffer(ent[: len(ent) // 12 * 12], dtype="<u4").reshape(-1, 3)
        arr = arr[(arr[:, 0] != 0) & (arr[:, 1] > arr[:, 0])]
        arr = arr[np.argsort(arr[:, 0])]
        starts, ends = arr[:, 0].astype(np.int64), arr[:, 1].astype(np.int64)
        if not len(starts):
            return starts, ends, starts
        up = np.arange(len(starts))
        u8 = np.frombuffer(self.data, dtype=np.uint8)
        info = np.full(len(starts), -1, dtype=np.int64)        # file offset of each UNWIND_INFO
        rvas = arr[:, 2].astype(np.int64)
        for _n, sva, _vs, sraw, srsize in self.sections:
            inside = (rvas >= sva) & (rvas + 4 <= sva + srsize)
            info[inside] = sraw + rvas[inside] - sva
        known = np.flatnonzero(info >= 0)
        chained = known[(u8[info[known]] >> 3) & 4 != 0]      # UNW_FLAG_CHAININFO
        # The parent's RUNTIME_FUNCTION follows the unwind codes, whose count is padded to even.
        at = info[chained] + 4 + 2 * ((u8[info[chained] + 2].astype(np.int64) + 1) & ~1)
        ok = at + 4 <= len(u8)
        chained, at = chained[ok], at[ok]
        parent = (u8[at].astype(np.int64) | u8[at + 1].astype(np.int64) << 8
                  | u8[at + 2].astype(np.int64) << 16 | u8[at + 3].astype(np.int64) << 24)
        k = np.minimum(np.searchsorted(starts, parent), len(starts) - 1)
        hit = starts[k] == parent                              # only a parent that is an entry
        up[chained[hit]] = k[hit]
        for _ in range(6):                                     # chains up to 64 deep
            up = up[up]
        return starts, ends, starts[up]



class Text:
    """.text with chunked rel32 cross-reference search."""

    def __init__(self, image: Image):
        _n, self.rva, _vs, raw, rsize = image.section(".text")
        self.blob = memoryview(image.data)[raw:raw + rsize]
        self.u8 = np.frombuffer(self.blob, dtype=np.uint8)
        self.cs = Cs(CS_ARCH_X86, CS_MODE_64)
        self.cs.detail = True
        self.starts, self.ends, self.roots = image.functions()

    def rel32_refs_many(self, targets: list[int], tail: int = 0, chunk: int = 1 << 21) -> dict[int, np.ndarray]:
        """Offsets of every disp32 whose next-instruction address hits any target."""
        unique = list(dict.fromkeys(targets))
        out = {t: [] for t in unique}
        n = len(self.blob) - 3  # valid starts run from 0 through len(blob) - 4, inclusive
        if n <= 0 or not unique:
            return {t: np.empty(0, dtype=np.int64) for t in unique}
        wants = [(t, t - tail) for t in unique]
        if self.rva >= 0 and self.rva + len(self.blob) < 0x80000000 and all(0 <= w < 0x80000000 for _, w in wants):
            step = min(chunk, n)
            nxt = np.empty(step, dtype=np.uint32)
            base_pos = np.arange(step, dtype=np.uint32)
            wvals = [(t, np.uint32(w)) for t, w in wants]
            for off in range(0, n, step):
                m = min(step, n - off)
                disp = np.ndarray(shape=(m,), dtype="<u4", buffer=self.blob, offset=off, strides=(1,))
                buf = nxt[:m]
                np.add(disp, base_pos[:m], out=buf)
                np.add(buf, np.uint32(self.rva + 4 + off), out=buf)
                for t, w in wvals:
                    idx = np.flatnonzero(buf == w)
                    if len(idx):
                        out[t].append(idx + off)
        else:
            for off in range(0, n, chunk):
                m = min(chunk, n - off)
                disp = np.ndarray(shape=(m,), dtype="<i4", buffer=self.blob, offset=off, strides=(1,))
                buf = disp.astype(np.int64)
                buf += np.arange(self.rva + 4 + off, self.rva + 4 + off + m, dtype=np.int64)
                for t, w in wants:
                    idx = np.flatnonzero(buf == w)
                    if len(idx):
                        out[t].append(idx + off)
        return {t: (np.concatenate(v) if v else np.empty(0, dtype=np.int64)) for t, v in out.items()}

    def rel32_refs(self, target: int, tail: int = 0) -> np.ndarray:
        """Offsets of every disp32 whose next-instruction address hits target."""
        return self.rel32_refs_many([target], tail)[target]

    def decode(self, rva: int, count: int):
        off = rva - self.rva
        if off < 0 or off >= len(self.blob):
            return []
        return list(self.cs.disasm(self.blob[off:off + count * 15], rva, count))

    def function_of(self, rva: int):
        k = int(np.searchsorted(self.starts, rva, side="right")) - 1
        if k >= 0 and self.starts[k] <= rva < self.ends[k]:
            return int(self.starts[k]), int(self.ends[k])
        return None

    def instruction_starts(self, start: int, end: int) -> set[int]:
        """Addresses at which an instruction begins in [start, end), walking on from `start`.

        The walk ends at bytes capstone cannot decode; what lies beyond them is not in the result.
        """
        starts, at = set(), start
        while at < end:
            for address, size, mnemonic, operands in self.cs.disasm_lite(self.blob[at - self.rva:end - self.rva], at):
                starts.add(address)
                at = address + size
                if mnemonic == "ud1" and not operands:
                    # capstone 5 ends ud1 after its opcode, but the ModRM byte and what that
                    # brings along belong to it: clang's trap `67 0f b9 40 xx` is five bytes,
                    # not three. Taken as three, everything after it is decoded out of step.
                    at += _modrm_size(self.blob, at - self.rva)
                    break
            else:
                break
        return starts

    def is_instruction(self, rva: int) -> bool:
        fn = self.function_of(rva)
        return bool(fn) and rva in self.instruction_starts(*fn)


def _modrm_size(code: bytes | memoryview, at: int) -> int:
    """Length of the ModRM byte at code[at] plus the SIB byte and displacement it calls for."""
    if at >= len(code):
        return 0
    mod, rm = code[at] >> 6, code[at] & 7
    size = 1
    if mod != 3 and rm == 4:                       # a SIB byte follows
        size += 1
        if mod == 0 and at + 1 < len(code) and code[at + 1] & 7 == 5:     # no base register: disp32
            size += 4
    if mod == 1:
        size += 1
    elif mod == 2 or (mod == 0 and rm == 5):
        size += 4
    return size


def reg(ins, op):
    return ins.reg_name(op.reg)


# --------------------------------------------------------------------------- GPU


def _rip_target(ins):
    """Address a rip-relative memory operand of `ins` refers to, or None."""
    for op in ins.operands:
        if op.type == X86_OP_MEM and ins.reg_name(op.mem.base) == "rip":
            return ins.address + ins.size + op.mem.disp
    return None


def _vector_load(ins) -> bool:
    """xmm <- [rip + disp32]; the displacement is the instruction's last four bytes."""
    ops = ins.operands
    return (ins.mnemonic in VECTOR_MOVES and len(ops) == 2 and ops[0].type == X86_OP_REG
            and ops[1].type == X86_OP_MEM and ins.reg_name(ops[1].mem.base) == "rip"
            and ops[1].mem.index == 0)


def _vector_store(ins):
    """(source xmm, base register, displacement) for [base + disp] <- xmm, else None."""
    ops = ins.operands
    if (ins.mnemonic in VECTOR_MOVES and len(ops) == 2 and ops[0].type == X86_OP_MEM
            and ops[1].type == X86_OP_REG and ops[0].mem.index == 0
            and ins.reg_name(ops[0].mem.base) not in (None, "rip")):
        return reg(ins, ops[1]), ins.reg_name(ops[0].mem.base), ops[0].mem.disp
    return None


def inline_copy_sites(text: Text, tf: int, off: int, gamut_rvas: set) -> list[dict] | None:
    """Recognise an inlined sRGB colour-space construction at the disp32 found at `off`.

    Shape: the 28-byte TF is copied into the new object with two overlapping 16-byte moves
    (bytes 0-15, then 12-27), and the sRGB gamut is copied right after. All three parts must
    be present, the two TF halves must land exactly 12 bytes apart in the same object, and
    nothing may branch in between.
    @param tf - RVA of the sRGB TF constant being referenced.
    @param off - offset into .text of the referencing disp32.
    @returns the two patch sites (first and second half), or None when this is some other use.
    """
    for back in (3, 4):  # opcode bytes before the disp32: without / with a REX prefix
        if off < back:
            continue
        start = text.rva + off - back
        seq = text.decode(start, 16)
        if not seq or seq[0].address != start or seq[0].size != back + 4 or not _vector_load(seq[0]):
            continue
        # A load into xmm8-xmm15 also decodes without its REX prefix, as a load into xmm0-xmm7
        # that the following store does not match: go on to the reading with the prefix.
        if len(seq) < 2:
            continue
        first_store = _vector_store(seq[1])
        if not first_store or first_store[0] != reg(seq[0], seq[0].operands[0]):
            continue
        second = None
        gamut = False
        for k in range(2, len(seq)):
            ins = seq[k]
            if ins.mnemonic.startswith("j") or ins.mnemonic in ("call", "ret", "int3"):
                break
            if not _vector_load(ins):
                continue
            target = _rip_target(ins)
            if target == tf + 12 and second is None and k + 1 < len(seq):
                store = _vector_store(seq[k + 1])
                if (store and store[0] == reg(ins, ins.operands[0]) and store[1] == first_store[1]
                        and store[2] == first_store[2] + 12):
                    second = ins
            elif target in gamut_rvas:
                gamut = True
        if second is None or not gamut:
            return None
        return [dict(kind="copy", rva=seq[0].address, original=seq[0].bytes.hex(), add=0, tf=tf),
                dict(kind="copy", rva=second.address, original=second.bytes.hex(), add=12, tf=tf)]
    return None


def find_srgb_initializers(image: Image, text: Text, refs: dict[int, np.ndarray] | None = None) -> dict:
    """Every site that must read the gamma 2.2 TF instead of the sRGB TF.

    Each site is one instruction whose trailing disp32 is rewritten to point at
    gamma22_rva + add; `original` holds the whole instruction for verification and restore.
    @returns sites, the number of distinct constructions, and how many other TF references
        were left alone (plain uses of the constant that do not build an sRGB colour space).
    @throws ResolveError when the image has no recognisable sRGB construction.
    """
    tf_rvas = image.find_all(SRGB_TF, ".rdata")
    gamut_rvas = set(image.find_all(SRGB_GAMUT, ".rdata"))
    gamma_rvas = image.find_all(GAMMA22_TF, ".rdata")
    if refs is None:
        refs = text.rel32_refs_many(tf_rvas)
    sites, others, copies = [], 0, 0
    for tf in tf_rvas:
        for off in refs.get(tf, ()):
            off = int(off)
            start = text.rva + off - 3
            first = text.decode(start, 1) if off >= 3 else []
            if not (first and first[0].address == start and first[0].size == 7
                    and first[0].mnemonic == "lea" and first[0].operands[0].type == X86_OP_REG):
                copy = inline_copy_sites(text, tf, off, gamut_rvas)
                if copy:
                    sites.extend(copy)
                    copies += 1
                else:
                    others += 1
                continue
            seq = text.decode(start, 8)
            regs = {reg(seq[0], seq[0].operands[0]): "tf"}
            factory = singleton = None
            for k, ins in enumerate(seq[1:], 1):
                ops = ins.operands
                if ins.mnemonic == "lea" and ops[1].type == X86_OP_MEM and ins.reg_name(ops[1].mem.base) == "rip":
                    tgt = ins.address + ins.size + ops[1].mem.disp
                    regs[reg(ins, ops[0])] = "gamut" if tgt in gamut_rvas else "other"
                    continue
                if ins.mnemonic == "call" and ops[0].type == X86_OP_IMM:
                    if regs.get("rcx") == "tf" and regs.get("rdx") == "gamut":
                        factory = ops[0].imm
                        nxt = seq[k + 1] if k + 1 < len(seq) else None
                        if (nxt and nxt.mnemonic == "mov" and nxt.operands[0].type == X86_OP_MEM
                                and nxt.reg_name(nxt.operands[0].mem.base) == "rip"
                                and nxt.operands[1].type == X86_OP_REG and reg(nxt, nxt.operands[1]) == "rax"):
                            singleton = nxt.address + nxt.size + nxt.operands[0].mem.disp
                    break
                if ins.mnemonic.startswith("j") or ins.mnemonic in ("ret", "call"):
                    break
                # any other write to rcx/rdx invalidates the argument tracking
                for r in ins.regs_access()[1]:
                    regs.pop(ins.reg_name(r), None)
            if factory and singleton:
                sites.append(dict(kind="lea", rva=start, original=seq[0].bytes.hex(), add=0, tf=tf,
                                  factory=factory, singleton=singleton))
            else:
                others += 1
    if not sites:
        raise ResolveError("no sRGB colour-space construction found")
    sites.sort(key=lambda s: s["rva"])
    if len({s["rva"] for s in sites}) != len(sites):
        raise ResolveError("the same instruction was recognised twice")
    pairs = {(s["factory"], s["singleton"]) for s in sites if s["kind"] == "lea"}
    leas = sum(1 for s in sites if s["kind"] == "lea")
    return dict(sites=sites, other_tf_refs=others, singletons=len(pairs),
                constructions=leas + copies, lea_sites=leas, copy_constructions=copies,
                gamma22_rva=gamma_rvas[0] if gamma_rvas else None)


# ----------------------------------------------------------------------- browser


def setter_by_signature(text: Text) -> list[int]:
    """Entry of every function that looks like the setter.

    A short leaf that branches on dl == 2 / 1, copies a ColorSpace with rep movsd and stores
    the buffer format to [obj + index*8 + disp]. A function is all of its chunks, each decoded
    from its own start: Edge 158 puts the setter's first five instructions in one chunk and
    the rest in another.
    """
    order = np.lexsort((text.starts, text.roots))
    roots, starts, ends = text.roots[order], text.starts[order], text.ends[order]
    first = np.flatnonzero(np.r_[True, roots[1:] != roots[:-1]])
    last = np.r_[first[1:], len(roots)]
    sizes = np.add.reduceat(ends - starts, first)
    out = []
    for g in np.flatnonzero((sizes >= 0x30) & (sizes <= 0x90)):
        chunks = [(int(s), bytes(text.blob[s - text.rva:e - text.rva]))
                  for s, e in zip(starts[first[g]:last[g]], ends[first[g]:last[g]])]
        if not (any(b"\xf3\xa5" in body for _s, body in chunks)
                and any(b"\x80\xfa\x02" in body for _s, body in chunks)):
            continue
        ins = [i for s, body in chunks for i in text.cs.disasm(body, s)]
        stores = [i for i in ins if i.mnemonic == "mov" and len(i.operands) == 2
                  and i.operands[0].type == X86_OP_MEM and i.operands[0].mem.scale == 8
                  and i.operands[0].size == 8 and i.operands[1].type == X86_OP_REG]
        stack_arg = [i for i in ins if i.mnemonic == "mov" and len(i.operands) == 2
                     and i.operands[1].type == X86_OP_MEM and i.reg_name(i.operands[1].mem.base) == "rsp"
                     and i.operands[1].mem.disp in (0x28, 0x30, 0x38, 0x40)]
        if len(stores) == 1 and stack_arg and any(i.mnemonic == "ret" for i in ins):
            out.append(int(roots[first[g]]))
    return out


def verify_setter(text: Text, rva: int):
    """The stub relies on usage in dl and the 5th argument on the stack."""
    head = text.decode(rva, 12)
    if not any(i.mnemonic == "cmp" and i.op_str.startswith("dl, 2") for i in head):
        raise ResolveError(f"setter 0x{rva:X} does not take the usage in dl")


def setter_callers(text: Text, setter: int, refs: np.ndarray | None = None) -> list[dict]:
    """Every call and jump to the setter.

    @throws ResolveError when bytes that read as one cannot be confirmed as an instruction of
        a known function. Leaving such a place out would leave the fix half applied, with
        nothing to show for it: the Codex plans were four calls short that way.
    """
    if refs is None:
        refs = text.rel32_refs(setter)
    sites = []
    for opcode, kind in ((0xE8, "call"), (0xE9, "jmp")):
        for off in refs:
            i = int(off)
            if i < 1 or text.u8[i - 1] != opcode:
                continue
            at = text.rva + i - 1
            if not text.is_instruction(at):
                raise ResolveError(f"cannot confirm the {kind} to the setter at 0x{at:X}")
            sites.append(dict(rva=at, kind=kind, original=bytes(text.blob[i - 1:i + 4]).hex()))
    return sites


# ----------------------------------------------------------------------- plan


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    return h.hexdigest()


def resolve(dll: Path, cache: Path | None, log=print) -> dict:
    """Build (or load from cache) the patch plan for one Chromium image.

    @param dll - msedge.dll, chrome.dll or an Electron executable.
    @param cache - directory for plans/; None disables both reading and writing.
    @param log - kept for callers; resolving itself reports through the returned plan.
    @throws ResolveError when anything is not recognised with certainty.
    """
    digest = sha256(dll)
    cached = cache / "plans" / f"{digest}.json" if cache else None
    if cached and cached.exists():
        try:
            plan = json.loads(cached.read_text())
        except ValueError:  # e.g. cut short by a power loss; the cache can always be rebuilt
            plan = None
        if isinstance(plan, dict) and plan.get("resolver") == RESOLVER_VERSION:
            return plan
    image = Image.load(dll)
    text = Text(image)
    tf_rvas = image.find_all(SRGB_TF, ".rdata")
    found = setter_by_signature(text)
    scan_targets = tf_rvas + ([found[0]] if len(found) == 1 else [])
    refs = text.rel32_refs_many(scan_targets)
    gpu = find_srgb_initializers(image, text, refs=refs)
    if gpu["gamma22_rva"] is None:
        raise ResolveError("image has no gamma 2.2 TF constant")
    source = "signature"
    if len(found) != 1:
        raise ResolveError(f"setter signature matched {len(found)} functions")
    setter = found[0]
    verify_setter(text, setter)
    callers = setter_callers(text, setter, refs=refs[setter])
    if not callers:
        raise ResolveError("setter has no direct callers")
    plan = dict(resolver=RESOLVER_VERSION, dll=str(dll), sha256=digest,
                image_base=image.image_base, gpu=gpu,
                browser=dict(setter=setter, setter_source=source, callers=callers))
    if cached:
        cached.parent.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(".part")
        tmp.write_text(json.dumps(plan, indent=1))
        tmp.replace(cached)
    return plan


if __name__ == "__main__":
    import sys, time
    t = time.time()
    # Dry run: nothing is cached, no process is touched.
    p = resolve(Path(sys.argv[1]), None)
    g, b = p["gpu"], p["browser"]
    print(f"{time.time() - t:.1f}s  sites={len(g['sites'])} constructions={g['constructions']} "
          f"(lea {g['lea_sites']}, copy {g['copy_constructions']}) "
          f"other_tf_refs={g['other_tf_refs']} gamma22=0x{g['gamma22_rva'] or 0:X}")
    print(f"setter=0x{b['setter']:X} ({b['setter_source']}) callers=" +
          ", ".join(f"{c['kind']}@0x{c['rva']:X}" for c in b["callers"]))
