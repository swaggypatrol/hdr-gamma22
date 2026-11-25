"""Read-only check of running target apps: is each browser/GPU process actually patched?

Reads the patch sites back from process memory and compares them with the plan. Opens the
processes for reading only; nothing is written or suspended.

Run it from an administrator terminal: an ordinary one cannot look into applications that
were started as administrator, and those are then reported as not checked (exit code 1).
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent, resolve, targets

READ_ONLY = 0x0010 | 0x0400 | 0x1000  # VM_READ | QUERY_INFORMATION | QUERY_LIMITED_INFORMATION


def main() -> int:
    all_targets = targets.load()
    names = {t.exe for t in all_targets if t.enabled}
    bad = 0
    seen = 0
    procs = agent.processes(names)
    for pid, (ppid, exe) in sorted(procs.items()):
        try:
            p = agent.Proc(pid, READ_ONLY)
        except OSError as e:
            if e.errno == 5:   # elevated or protected; may be a target, so do not call it fine
                print(f"PID {pid} {exe}: cannot be opened (access denied) - not checked; "
                      f"run this from an administrator terminal")
                bad += 1
            continue
        try:
            target = targets.match(all_targets, p.image())
            role = agent.role_of(p.command_line())
            if target is None or role == "other":
                continue
            if role == "unknown":
                print(f"PID {pid} {exe}: could not verify process role - not checked")
                bad += 1
                continue
            mod = p.module(target.module or exe)
            if mod is None:
                continue
            base, module = mod
            plan = resolve.resolve(module, agent.CACHE, lambda *_: None)
            seen += 1
            if role == "gpu":
                gamma = plan["gpu"]["gamma22_rva"]
                patched = original = other = 0
                for s in plan["gpu"]["sites"]:
                    orig, want = agent.site_bytes(s, gamma)
                    cur = p.read(base + s["rva"], len(orig))
                    patched += cur == want
                    original += cur == orig
                    other += cur not in (want, orig)
                total = len(plan["gpu"]["sites"])
                verdict = "gamma 2.2" if patched == total else "sRGB (unpatched)" if original == total else "MIXED"
                bad += patched != total
                print(f"PID {pid} {target.label(module)} gpu: {patched}/{total} sites read gamma 2.2, "
                      f"{original} original, {other} other -> {verdict}")
            else:
                redirected = original = other = 0
                for c in plan["browser"]["callers"]:
                    orig = bytes.fromhex(c["original"])
                    at = base + c["rva"]
                    cur = p.read(at, 5)
                    if cur == orig:
                        original += 1
                        continue
                    to = at + 5 + struct.unpack("<i", cur[1:])[0]
                    try:
                        is_stub = cur[0] == orig[0] and p.read(to, 4) == agent.STUB_PREFIX
                    except OSError:
                        is_stub = False
                    redirected += is_stub
                    other += not is_stub
                total = len(plan["browser"]["callers"])
                # Same rule as the agent: a same-exe child with no --type is a Node helper.
                helper = target.embedded and procs.get(ppid, (0, ""))[1] == exe
                if helper and redirected == 0 and other == 0:
                    note = " (Electron Node helper: left alone by design)"
                else:
                    note = ""
                    bad += redirected != total
                print(f"PID {pid} {target.label(module)} browser: {redirected}/{total} setter calls redirected, "
                      f"{original} original, {other} other{note}")
        except Exception as e:
            print(f"PID {pid} {exe}: could not check - {type(e).__name__}: {e}")
            bad += 1
        finally:
            p.close()
    if not seen:
        print("no target browser/GPU process is running")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
