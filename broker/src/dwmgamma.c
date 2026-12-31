// dwmgamma — slim re-implementation of dwm_eotf_rs (MIT, Sergey Dzhumageldiev),
// itself based on ledoge's dwm_eotf. Replaces DWM's piecewise-sRGB decode of SDR
// surfaces (when HDR is on) with a pure power-law gamma. Native HDR surfaces
// (PQ / scRGB) go through different shader functions and are never touched.
//
// What it does differently from dwm_eotf_rs:
//  * The patch is computed OFFLINE from System32\dwmcore.dll before DWM is touched,
//    so the window between "dwmcore mapped" and "process suspended" is ~1 ms.
//  * Only the bytes that actually change are written (4 constants x 16 B + digests
//    per function), each verified against the expected original first.
//  * All DXBC parsing is bounds-checked; malformed data is skipped, never fatal,
//    and can never loop forever while DWM is suspended.
//  * Targets the dwm.exe of the active console session (not "first dwm.exe").
//  * No busy-wait; all waits have timeouts; DWM is always resumed on error.
//  * The supervisor (auto_impl.h) re-applies the patch when DWM restarts
//    (driver update, TDR, crash) without killing DWM again.
//  * This executable's own commands only analyse and report; every DWM restart goes
//    through the supervisor's gates.
//  * --brightness is a true luminance multiplier (upstream applied sqrt()).
//
// Build: x86_64-w64-mingw32-gcc -O2 -s -municode dwmgamma.c DXBCChecksum.c -o dwmgamma.exe -lwtsapi32 -lwinmm -luser32
//    or: clang -O2 dwmgamma.c DXBCChecksum.c -o dwmgamma.exe -lwtsapi32 -lwinmm -luser32 -ladvapi32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <wtsapi32.h>
#include <mmsystem.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <wchar.h>
#include <stdarg.h>
#include <shellapi.h>
#include <shlobj.h>
#include <bcrypt.h>
#include <io.h>
#include <fcntl.h>
#include "DXBCChecksum.h"

typedef LONG(NTAPI *NtProc_t)(HANDLE);
static NtProc_t pNtSuspend, pNtResume;

#define MAX_FUNCS 64
#define MAX_RANGES 8192

// Whitelisted shader-library functions (DXBC digests), as chosen by ledoge.
// On 26100.x these are RGB_FULL_G22_NONE_P709_To_scRGB and its _IA ("ignore alpha")
// variant, each present in two shader libraries.
static const BYTE WHITELIST[][16] = {
    {0x96,0xe6,0xd1,0x58,0x92,0x55,0xec,0xcd,0x1d,0xd7,0xd4,0xdb,0xec,0x54,0xd2,0x85},
    {0x2c,0x89,0x26,0xff,0xe2,0x29,0xf0,0x5d,0x96,0x7c,0x72,0x66,0x8d,0xc3,0xad,0xdb},
    {0x21,0x26,0xb0,0x37,0xc1,0xa2,0xfb,0xdd,0xe3,0x55,0xb6,0xe6,0xdd,0x9c,0xaf,0x3c},
    {0xf6,0x93,0xbf,0xbb,0xaf,0x24,0xb3,0xd9,0x36,0x63,0x54,0xbe,0x88,0x98,0xa7,0xf5},
};
#define N_WHITELIST (sizeof(WHITELIST) / 16)

typedef struct { DWORD rva; DWORD len; BYTE orig[64]; BYTE repl[64]; } Range;
typedef struct {
    Range r[MAX_RANGES]; int n;     // byte ranges to write, RVA-relative to dwmcore base
    int funcs;                      // shader functions patched
    int overflow;                   // more ranges than MAX_RANGES -> refuse
} Plan;

static int g_verbose = 0;
static BYTE *g_base;   // dwmcore.dll base of the last DWM we saw
static DWORD g_session;
static wchar_t g_dll[MAX_PATH];
static DWORD g_disk_stamp, g_disk_image;
static int g_candidates, g_candidate_count;   // g_candidates: detect only, never mutate; 1 lists each match, 2 only counts
static BYTE g_external_list[64][16];
static int g_external_count = -1;
// Levels only affect the tag in logs\dwmgamma-auto.log; console output is unchanged.
enum { LOG_INFO, LOG_WARN, LOG_ERROR };
static void log_line(int level, const wchar_t *fmt, ...);
#define LOG(...) log_line(LOG_INFO, __VA_ARGS__)
#define LOGW(...) log_line(LOG_WARN, __VA_ARGS__)   // deferred, degraded or needs attention
#define LOGE(...) log_line(LOG_ERROR, __VA_ARGS__)  // an operation failed
#define VLOG(...) do { if (g_verbose) LOG(__VA_ARGS__); } while (0)

static int is_listed(const BYTE *digest) {
    int n = g_external_count >= 0 ? g_external_count : (int)N_WHITELIST;
    for (int i = 0; i < n; i++)
        if (!memcmp(digest, g_external_count >= 0 ? g_external_list[i] : WHITELIST[i], 16)) return 1;
    return 0;
}

// ---------- DXBC helpers -------------------------------------------------------------
static int dxbc_valid(const BYTE *p, size_t avail, DWORD *size_out) {
    if (avail < 32 || memcmp(p, "DXBC", 4) != 0) return 0;
    DWORD size, parts;
    memcpy(&size, p + 24, 4); memcpy(&parts, p + 28, 4);
    if (size < 32 || size > avail || parts > 4096 || 32 + (size_t)parts * 4 > size) return 0;
    DWORD h[4];
    if (!CalculateDXBCChecksum((BYTE *)p, size, h)) return 0;
    if (memcmp(h, p + 4, 16) != 0) return 0;      // reject anything whose digest is wrong
    *size_out = size;
    return 1;
}

static void dxbc_fix_digest(BYTE *p) {
    DWORD size; memcpy(&size, p + 24, 4);
    DWORD h[4]; CalculateDXBCChecksum(p, size, h);
    memcpy(p + 4, h, 16);
}

static int find_once(const BYTE *hay, size_t n, const BYTE *needle, size_t m, size_t *pos) {
    int count = 0;
    for (size_t i = 0; i + m <= n; i++)
        if (memcmp(hay + i, needle, m) == 0) { if (!count) *pos = i; count++; }
    return count;
}

// Patch one shader-library function in place. Returns 1 if patched.
static int patch_function(BYTE *f, DWORD size, float gamma, float brightness, int any_mode) {
    int listed = is_listed(f + 4);
    if (!listed && !any_mode && !g_candidates) return 0;

    const float orig[4][4] = {
        {2.4f, 2.4f, 2.4f, 0.f},                         // exponent
        {0.04045f, 0.04045f, 0.04045f, 0.f},             // linear/pow threshold
        {0.055f, 0.055f, 0.055f, 0.f},                   // offset
        {0.94786733f, 0.94786733f, 0.94786733f, 0.f},    // 1/1.055
    };
    // Shader computes: x >= T ? ((x + O) * S) ^ E : x / 12.92   (x saturated to [0,1])
    // With T=0, O=0, S=k, E=g  ->  (k*x)^g = k^g * x^g  ->  choose k = brightness^(1/g).
    float k = powf(brightness, 1.0f / gamma);
    const float repl[4][4] = {
        {gamma, gamma, gamma, 0.f}, {0, 0, 0, 0}, {0, 0, 0, 0}, {k, k, k, 0.f},
    };
    size_t pos[4];
    for (int i = 0; i < 4; i++) {
        int c = find_once(f + 32, size - 32, (const BYTE *)orig[i], 16, &pos[i]);
        if (c != 1) {   // every constant must appear exactly once, else we don't understand it
            if (listed && !g_candidates) LOG(L"  ! whitelisted function has %d copies of constant %d, skipped\n", c, i);
            return 0;
        }
    }
    if (g_candidates) { g_candidate_count++; return 1; } // detect only, never mutate
    for (int i = 0; i < 4; i++) memcpy(f + 32 + pos[i], repl[i], 16);
    dxbc_fix_digest(f);
    return 1;
}

// ---------- offline plan from dwmcore.dll on disk ------------------------------------
static BYTE *read_file(const wchar_t *path, DWORD *len) {
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return NULL;
    DWORD sz = GetFileSize(h, NULL), rd = 0;
    BYTE *buf = (sz != INVALID_FILE_SIZE && sz <= 64*1024*1024) ? malloc(sz ? sz : 1) : NULL;
    if (buf && (!ReadFile(h, buf, sz, &rd, NULL) || rd != sz)) { free(buf); buf = NULL; }
    CloseHandle(h);
    *len = sz;
    return buf;
}

static void add_diff_ranges(Plan *pl, const BYTE *a, const BYTE *b, size_t n, DWORD rva_base) {
    size_t i = 0;
    while (i < n) {
        if (a[i] == b[i]) { i++; continue; }
        size_t j = i;
        while (j < n && (j - i) < 64 && a[j] != b[j]) j++;
        if (pl->n >= MAX_RANGES) { pl->overflow = 1; return; }
        Range *r = &pl->r[pl->n++];
        r->rva = rva_base + (DWORD)i; r->len = (DWORD)(j - i);
        memcpy(r->orig, a + i, r->len); memcpy(r->repl, b + i, r->len);
        i = j;
    }
}

static int build_plan(Plan *pl, float gamma, float brightness, int any_mode) {
    wchar_t path[MAX_PATH];
    if (g_dll[0]) wcscpy_s(path, MAX_PATH, g_dll);
    else { GetSystemDirectoryW(path, MAX_PATH); wcscat_s(path, MAX_PATH, L"\\dwmcore.dll"); }
    memset(pl, 0, sizeof(*pl));
    DWORD flen;
    BYTE *img = read_file(path, &flen);
    if (!img) { LOGE(L"cannot read %ls\n", path); return 0; }

    IMAGE_DOS_HEADER *dos = (IMAGE_DOS_HEADER *)img;
    if (flen < sizeof(*dos) || dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew < 0 ||
        (size_t)dos->e_lfanew + sizeof(IMAGE_NT_HEADERS64) > flen) goto bad;
    IMAGE_NT_HEADERS64 *nt = (IMAGE_NT_HEADERS64 *)(img + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC ||
        nt->FileHeader.SizeOfOptionalHeader < sizeof(IMAGE_OPTIONAL_HEADER64)) goto bad;
    IMAGE_SECTION_HEADER *sec = IMAGE_FIRST_SECTION(nt);
    if ((size_t)((BYTE *)sec - img) + (size_t)nt->FileHeader.NumberOfSections * sizeof(*sec) > flen) goto bad;
    g_disk_stamp = nt->FileHeader.TimeDateStamp;
    g_disk_image = nt->OptionalHeader.SizeOfImage;
    for (int s = 0; s < nt->FileHeader.NumberOfSections; s++) {
        if (memcmp(sec[s].Name, ".rdata", 6) != 0) continue;
        DWORD raw = sec[s].PointerToRawData, rlen = sec[s].SizeOfRawData, va = sec[s].VirtualAddress;
        if ((size_t)raw + rlen > flen || (size_t)va + rlen > nt->OptionalHeader.SizeOfImage) goto bad;
        BYTE *r = img + raw;
        DWORD found = 0, tl = 0;
        for (DWORD i = 0; i + 32 <= rlen;) {
            DWORD sz;
            if (r[i] != 'D' || !dxbc_valid(r + i, rlen - i, &sz)) { i++; continue; }
            tl++;
            BYTE *orig = malloc(sz);
            if (!orig) goto bad;
            memcpy(orig, r + i, sz);
            int patched_here = 0, found_here = 0;
            for (DWORD j = 32; j + 32 <= sz;) {         // nested functions (LIBF libraries)
                DWORD csz;
                if (r[i + j] != 'D' || !dxbc_valid(r + i + j, sz - j, &csz)) { j++; continue; }
                found++; found_here++;
                if (patch_function(r + i + j, csz, gamma, brightness, any_mode)) {
                    if (g_candidates == 1) {
                        wchar_t digest[33];
                        for (int d = 0; d < 16; d++) swprintf(digest + d * 2, 3, L"%02x", r[i+j+4+d]);
                        LOG(L"candidate %ls rva=0x%06lx size=%lu container=%lu whitelisted=%d\n",
                            digest, va+i+j, csz, tl, is_listed(r+i+j+4));
                    }
                    VLOG(L"  function @ rva 0x%06lx (%lu bytes) patched\n", va + i + j, csz);
                    patched_here++;
                }
                j += csz;
            }
            if (!found_here && patch_function(r + i, sz, gamma, brightness, any_mode)) {
                if (g_candidates == 1) {
                    wchar_t digest[33];
                    for (int d = 0; d < 16; d++) swprintf(digest+d*2, 3, L"%02x", r[i+4+d]);
                    LOG(L"candidate %ls rva=0x%06lx size=%lu container=%lu whitelisted=%d\n",
                        digest, va+i, sz, tl, is_listed(r+i+4));
                }
                add_diff_ranges(pl, orig, r + i, sz, va + i);   // standalone shader
                pl->funcs++;
            } else if (patched_here) {
                if (!g_candidates) dxbc_fix_digest(r + i); // outer library digest
                add_diff_ranges(pl, orig, r + i, sz, va + i);
                pl->funcs += patched_here;
            }
            free(orig);
            i += sz;
        }
        VLOG(L"  .rdata: %lu shader containers, %lu nested functions\n", tl, found);
    }
    free(img);
    if (pl->overflow) { LOG(L"internal: too many write ranges\n"); return 0; }
    return pl->funcs > 0;
bad:
    LOG(L"dwmcore.dll: unexpected PE layout\n");
    free(img);
    return 0;
}

// ---------- DWM suspend safety net ---------------------------------------------------
// DWM must never stay suspended: a frozen DWM = frozen screen. Three independent guards:
//  1. every suspend goes through dwm_suspend/dwm_resume, which record state;
//  2. a watchdog thread force-resumes DWM if it has been suspended > 1.5 s;
//  3. crash (unhandled exception) and console close / Ctrl+C handlers resume it too.
#define SUSPEND_LIMIT_MS 1200 // 300 ms margin below the hard 1.5 s ceiling
static HANDLE volatile g_susp_hp;           // handle of the currently suspended DWM, or NULL
static ULONGLONG volatile g_susp_since;
static SRWLOCK g_suspend_lock = SRWLOCK_INIT;

/**
 * Resume the DWM recorded as suspended, if there is one.
 * @param min_age_ms - leave a suspension younger than this alone; 0 resumes any. The age is
 *     judged under the lock, so the suspension that is resumed is the one that was judged.
 */
static void emergency_resume(const wchar_t *why, ULONGLONG min_age_ms) {
    AcquireSRWLockExclusive(&g_suspend_lock);
    HANDLE h = g_susp_hp;
    if (h && GetTickCount64() - g_susp_since >= min_age_ms) {
        InterlockedExchangePointer((PVOID volatile *)&g_susp_hp, NULL);
        pNtResume(h);
    } else h = NULL;
    ReleaseSRWLockExclusive(&g_suspend_lock);
    if (h) LOG(L"!! DWM force-resumed (%ls)\n", why);
}
static int dwm_suspend(HANDLE hp) {
    AcquireSRWLockExclusive(&g_suspend_lock);
    g_susp_since = GetTickCount64();
    InterlockedExchangePointer((PVOID volatile *)&g_susp_hp, hp);
    int ok = pNtSuspend(hp) == 0;
    if (!ok) InterlockedExchangePointer((PVOID volatile *)&g_susp_hp, NULL);
    ReleaseSRWLockExclusive(&g_suspend_lock);
    return ok;
}
static void dwm_resume(HANDLE hp) {
    AcquireSRWLockExclusive(&g_suspend_lock);
    // only resume if the watchdog has not already done it (avoids touching a stale handle)
    if (InterlockedCompareExchangePointer((PVOID volatile *)&g_susp_hp, NULL, hp) == hp) pNtResume(hp);
    ReleaseSRWLockExclusive(&g_suspend_lock);
}
static DWORD WINAPI watchdog(LPVOID unused) {
    (void)unused;
    for (;;) {
        Sleep(10);
        emergency_resume(L"watchdog timeout", SUSPEND_LIMIT_MS + 1);
    }
    return 0;
}
static LONG WINAPI crash_filter(EXCEPTION_POINTERS *e) {
    (void)e; emergency_resume(L"crash", 0);
    return EXCEPTION_CONTINUE_SEARCH;
}
static BOOL WINAPI ctrl_handler(DWORD type) {
    (void)type; emergency_resume(L"console closed / Ctrl+C", 0);
    return FALSE;
}
static int install_safety_net(void) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    SetUnhandledExceptionFilter(crash_filter);
    SetConsoleCtrlHandler(ctrl_handler, TRUE);
    HANDLE t = CreateThread(NULL, 0, watchdog, NULL, 0, NULL);
    if (t) { SetThreadPriority(t, THREAD_PRIORITY_TIME_CRITICAL); CloseHandle(t); return 1; }
    LOGE(L"cannot create suspend watchdog; refusing to continue\n"); return 0;
}

// ---------- process helpers ----------------------------------------------------------
static int enable_debug_privilege(void) {
    HANDLE tok; TOKEN_PRIVILEGES tp = {1};
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, &tok)) return 0;
    LookupPrivilegeValueW(NULL, L"SeDebugPrivilege", &tp.Privileges[0].Luid);
    tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED;
    AdjustTokenPrivileges(tok, FALSE, &tp, 0, NULL, NULL);
    DWORD err = GetLastError();
    CloseHandle(tok);
    return err == ERROR_SUCCESS;
}

static DWORD find_dwm(DWORD exclude_pid) {
    DWORD session = g_session, pid = 0;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    PROCESSENTRY32W pe = {sizeof(pe)};
    if (snap == INVALID_HANDLE_VALUE) return 0;
    for (BOOL ok = Process32FirstW(snap, &pe); ok; ok = Process32NextW(snap, &pe)) {
        DWORD s;
        if (_wcsicmp(pe.szExeFile, L"dwm.exe") || pe.th32ProcessID == exclude_pid) continue;
        if (ProcessIdToSessionId(pe.th32ProcessID, &s) && s == session) { pid = pe.th32ProcessID; break; }
    }
    CloseHandle(snap);
    return pid;
}

static BYTE *module_base(DWORD pid) {
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, pid);
    MODULEENTRY32W me = {sizeof(me)};
    BYTE *base = NULL;
    if (snap == INVALID_HANDLE_VALUE) return NULL;
    for (BOOL ok = Module32FirstW(snap, &me); ok; ok = Module32NextW(snap, &me))
        if (!_wcsicmp(me.szModule, L"dwmcore.dll")) { base = me.modBaseAddr; break; }
    CloseHandle(snap);
    return base;
}

// 1 = all ranges match `want` (orig or repl), 0 = mismatch, -1 = unreadable
static int ranges_match(HANDLE hp, BYTE *base, const Plan *pl, int want_repl) {
    for (int i = 0; i < pl->n; i++) {
        BYTE buf[64]; SIZE_T rd = 0;
        if (!ReadProcessMemory(hp, base + pl->r[i].rva, buf, pl->r[i].len, &rd) || rd != pl->r[i].len) return -1;
        if (memcmp(buf, want_repl ? pl->r[i].repl : pl->r[i].orig, pl->r[i].len)) return 0;
    }
    return 1;
}

// Where a write attempt stopped. Filled while DWM is suspended, logged once it runs again.
// range is -1 when the failure is not about one range; error is GetLastError() of the
// failing call, 0 when no call failed (watchdog, compare, readback).
typedef struct { const wchar_t *step; int range; DWORD error; MEMORY_BASIC_INFORMATION mbi; int have_mbi; } WriteFailure;
static int write_failed(WriteFailure *why, const wchar_t *step, int range, DWORD error) {
    why->step = step; why->range = range; why->error = error; why->have_mbi = 0;
    return 0;
}

/**
 * Write every range of the plan into the suspended DWM. Each range is compared with its
 * expected original bytes first; the first problem stops the whole write.
 * @param why - receives the failing step when 0 is returned; untouched on success.
 * @returns 1 when every range was written.
 */
static int write_ranges(HANDLE hp, BYTE *base, const Plan *pl, WriteFailure *why) {
    for (int i = 0; i < pl->n; i++) {
        BYTE *a = base + pl->r[i].rva; DWORD len = pl->r[i].len, old;
        BYTE current[64]; SIZE_T n = 0;
        if (g_susp_hp != hp) return write_failed(why, L"watchdog", i, 0);
        if (!ReadProcessMemory(hp, a, current, len, &n) || n != len) return write_failed(why, L"read", i, GetLastError());
        if (memcmp(current, pl->r[i].orig, len)) return write_failed(why, L"compare", i, 0);
        if (!VirtualProtectEx(hp, a, len, PAGE_READWRITE, &old)) {
            write_failed(why, L"unprotect", i, GetLastError());
            if (VirtualQueryEx(hp, a, &why->mbi, sizeof(why->mbi)) == sizeof(why->mbi)) why->have_mbi = 1;
            return 0;
        }
        BOOL ok = WriteProcessMemory(hp, a, pl->r[i].repl, len, &n) && n == len;
        DWORD write_error = GetLastError();
        BOOL restored = VirtualProtectEx(hp, a, len, old, &old);
        DWORD restore_error = GetLastError();
        if (!ok) return write_failed(why, L"write", i, write_error);
        if (!restored) {
            write_failed(why, L"reprotect", i, restore_error);
            if (VirtualQueryEx(hp, a, &why->mbi, sizeof(why->mbi)) == sizeof(why->mbi)) why->have_mbi = 1;
            return 0;
        }
    }
    return 1;
}

// Wait for a (re)starting DWM, catch it right after dwmcore.dll is mapped, patch it.
// base_hint: dwmcore base seen in the previous DWM (DLL bases are shared per boot).
static int patch_new_dwm_inner(const Plan *pl, DWORD old_pid, BYTE *base_hint, DWORD *pid_out);
static int loaded_identity(HANDLE hp, BYTE *base);
static int patch_new_dwm(const Plan *pl, DWORD old_pid, BYTE *base_hint, DWORD *pid_out) {
    timeBeginPeriod(1);      // Sleep(1) really ~1 ms while racing DWM startup (default 15.6 ms)
    int result = patch_new_dwm_inner(pl, old_pid, base_hint, pid_out);
    timeEndPeriod(1);
    return result;
}

static int patch_new_dwm_inner(const Plan *pl, DWORD old_pid, BYTE *base_hint, DWORD *pid_out) {
    DWORD pid = 0;
    ULONGLONG deadline = GetTickCount64() + 15000;
    while (!(pid = find_dwm(old_pid)) && GetTickCount64() < deadline) Sleep(1);
    if (!pid) { LOGE(L"new dwm.exe did not appear within 15 s\n"); return 0; }
    if (g_verbose) LOG(L"  new dwm.exe pid %lu after %llu ms\n", pid, 15000 - (deadline - GetTickCount64()));
    HANDLE hp = OpenProcess(PROCESS_SUSPEND_RESUME | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_VM_OPERATION |
                            PROCESS_QUERY_INFORMATION | SYNCHRONIZE, FALSE, pid);
    if (!hp) { LOGE(L"OpenProcess(dwm %lu) failed: %lu\n", pid, GetLastError()); return 0; }
    *pid_out = pid;

    BYTE *base = base_hint;
    int result = 0;
    deadline = GetTickCount64() + 10000;
    for (int t = 0; GetTickCount64() < deadline; t++) {
        if (WaitForSingleObject(hp, 0) == WAIT_OBJECT_0) { LOGE(L"dwm %lu exited during patching\n", pid); break; }
        if (!dwm_suspend(hp)) { Sleep(1); continue; }
        int m = base ? ranges_match(hp, base, pl, 0) : -1;
        if (m != 1 && (m == 0 || !base || (t % 25) == 24)) {   // hint wrong or absent? ask toolhelp
            BYTE *real = module_base(pid);
            if (!real) m = -1;                                  // dwmcore not mapped yet
            else if (real != base) { base = real; m = ranges_match(hp, base, pl, 0); }
        }
        if (m == 1) {
            if (loaded_identity(hp,base)!=1) {
                dwm_resume(hp); LOGE(L"DWM PE identity mismatch/unreadable: nothing written\n"); break;
            }
            WriteFailure why = {L"readback", -1, 0};    // stays if all writes succeed but do not verify
            result = write_ranges(hp, base, pl, &why) && ranges_match(hp, base, pl, 1) == 1;
            if (result) g_base = base;
            int forced = g_susp_hp != hp;          // watchdog fired before we resumed?
            dwm_resume(hp);
            if (forced && result) { result = 0; why.step = L"watchdog"; }
            if (!result) {
                if (why.have_mbi)
                    LOGE(L"writing to dwm %lu failed: step=%ls range=%d/%d error=%lu state=0x%lx prot=0x%lx alloc=0x%lx type=0x%lx\n",
                         pid, why.step, why.range, pl->n, why.error,
                         why.mbi.State, why.mbi.Protect, why.mbi.AllocationProtect, why.mbi.Type);
                else
                    LOGE(L"writing to dwm %lu failed: step=%ls range=%d/%d error=%lu\n",
                         pid, why.step, why.range, pl->n, why.error);
            }
            break;
        }
        if (m == 0) {
            int already = ranges_match(hp, base, pl, 1) == 1;
            dwm_resume(hp);
            if (already) { result = 1; LOG(L"dwm %lu is already patched\n", pid); }
            else LOGE(L"dwm %lu: loaded dwmcore.dll differs from the file on disk (pending update? reboot first). Nothing written.\n", pid);
            break;
        }
        dwm_resume(hp);         // not mapped yet: let it run ~1 ms and look again
        Sleep(1);
    }
    CloseHandle(hp);
    return result;
}

// A late desktop change cancels the attempt without counting as a failed restart.
enum { RESTART_DEFERRED = -1 };
static int desktop_ready(void);
static int restart_and_patch(const Plan *pl, DWORD *pid_out) {
    DWORD pid = find_dwm(0);
    if (!pid) { LOGE(L"dwm.exe not found in console session\n"); return 0; }
    BYTE *base = module_base(pid);
    if (base) g_base = base;
    HANDLE h = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, FALSE, pid);
    if (!h) { LOGE(L"cannot open dwm.exe (%lu). Run as administrator.\n", GetLastError()); return 0; }
    LOG(L"restarting DWM (screen will blink)...\n");
    if (!desktop_ready()) { CloseHandle(h); return RESTART_DEFERRED; }
    if (!TerminateProcess(h, 0) || WaitForSingleObject(h, 5000) != WAIT_OBJECT_0) {
        LOGE(L"DWM termination failed or timed out\n"); CloseHandle(h); return 0;
    }
    CloseHandle(h);
    return patch_new_dwm(pl, pid, base, pid_out);
}

// ---------- shell refresh after a DWM restart ----------------------------------------
// Killing DWM makes every app rebuild its composition surfaces. The taskbar does; the
// desktop (wallpaper) and the Start menu's search panel (SearchHost) sometimes do not and
// stay black / empty (2026-10-19, after patch/restore runs), and NVIDIA Overlay's full-screen
// window turns into a black sheet over the desktop. Instead of restarting Explorer (which
// would close open folder windows): set the current wallpaper again, repaint the desktop
// windows, and end SearchHost and NVIDIA Overlay (both are started again on their own).
static BOOL CALLBACK redraw_desktop(HWND w, LPARAM unused) {
    (void)unused;
    wchar_t cls[32];
    if (GetClassNameW(w, cls, 32) && (!wcscmp(cls, L"Progman") || !wcscmp(cls, L"WorkerW")))
        RedrawWindow(w, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW | RDW_FRAME);
    return TRUE;
}

static void refresh_shell(int wallpaper, int search, int overlay) {
    if (!wallpaper && !search && !overlay) {
        LOG(L"shell refresh disabled\n");
        return;
    }
    Sleep(2000);            // let the new DWM come up and the shell reconnect first
    const wchar_t *result = L"disabled";
    if (wallpaper) {
        wchar_t wp[MAX_PATH] = L"";
        result = L"none";
        if (SystemParametersInfoW(SPI_GETDESKWALLPAPER, MAX_PATH, wp, 0) && wp[0])
            result = SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, wp, SPIF_SENDCHANGE) ? L"re-set" : L"failed";
        EnumWindows(redraw_desktop, 0);
    }

    DWORD session = g_session, s;
    int ended = 0;
    HANDLE snap = (search || overlay) ? CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) : INVALID_HANDLE_VALUE;
    PROCESSENTRY32W pe = {sizeof(pe)};
    if (snap != INVALID_HANDLE_VALUE) {
        for (BOOL ok = Process32FirstW(snap, &pe); ok; ok = Process32NextW(snap, &pe)) {
            // NVIDIA Overlay keeps a full-screen transparent window that turns black and swallows
            // every click after DWM restarts (2026-10-19); NVIDIA App starts it again in seconds.
            if ((!search || _wcsicmp(pe.szExeFile, L"SearchHost.exe")) &&
                (!overlay || _wcsicmp(pe.szExeFile, L"NVIDIA Overlay.exe"))) continue;
            if (!ProcessIdToSessionId(pe.th32ProcessID, &s) || s != session) continue;
            HANDLE h = OpenProcess(PROCESS_TERMINATE, FALSE, pe.th32ProcessID);
            if (h) { if (TerminateProcess(h, 0)) ended++; CloseHandle(h); }
        }
        CloseHandle(snap);
    }
    LOG(L"shell refreshed (wallpaper %ls, SearchHost=%d NVIDIA Overlay=%d, processes ended: %d)\n",
        result, search, overlay, ended);
}

static void usage(void) {
    LOG(L"dwmgamma <command> [-g GAMMA] [-b BRIGHTNESS] [--dll PATH] [--whitelist FILE] [--any] [-v]\n"
        L"  check       analyse System32\\dwmcore.dll only, touch nothing\n"
        L"  candidates  list every function whose constants match, whitelisted or not\n"
        L"  status      report whether the running DWM is patched (with the given -g/-b)\n"
        L"  probe       report HDR, session and foreground-window state\n"
        L"  -g          gamma exponent for SDR decode (default 2.2)\n"
        L"  -b          SDR luminance multiplier (default 1.0)\n"
        L"  --any       with check: also match non-whitelisted functions (diagnostic)\n"
        L"Patching and restoring belong to the supervisor: dwmgamma-auto.exe on | off | status | quit\n");
}

#include "auto_impl.h"

int wmain(int argc, wchar_t **argv) {
#ifndef AUTO_GUI
    // Wide output as UTF-8: the CRT's default "C" locale stops fputws at the first
    // non-ASCII character, truncating every Chinese message on the console.
    _setmode(_fileno(stdout), _O_U8TEXT);
    SetConsoleOutputCP(CP_UTF8);
#endif
    ProcessIdToSessionId(GetCurrentProcessId(), &g_session);
    init_paths();
#ifdef AUTO_GUI
    return auto_entry(argc, argv);
#endif
    if (argc > 1 && (!wcscmp(argv[1], L"auto") || !wcscmp(argv[1], L"run") ||
        !wcscmp(argv[1], L"on") || !wcscmp(argv[1], L"off") || !wcscmp(argv[1], L"probe")))
        return auto_entry(argc - (!wcscmp(argv[1], L"auto") ? 1 : 0),
                          argv + (!wcscmp(argv[1], L"auto") ? 1 : 0));
    const wchar_t *cmd = L"";
    int cmd_set = 0;
    float gamma = 2.2f, brightness = 1.0f;
    int any_mode = 0;
    for (int i = 1; i < argc; i++) {
        if (!wcscmp(argv[i], L"-g") && i + 1 < argc) gamma = (float)_wtof(argv[++i]);
        else if (!wcscmp(argv[i], L"-b") && i + 1 < argc) brightness = (float)_wtof(argv[++i]);
        else if (!wcscmp(argv[i], L"--any")) any_mode = 1;
        else if (!wcscmp(argv[i], L"-v")) g_verbose = 1;
        else if (!wcscmp(argv[i], L"--dll") && i+1 < argc) wcscpy_s(g_dll, MAX_PATH, argv[++i]);
        else if (!wcscmp(argv[i], L"--whitelist") && i+1 < argc) {
            if (!load_whitelist(argv[++i])) return 2;
        }
        else if (argv[i][0] != L'-') {
            if (!cmd_set) { cmd = argv[i]; cmd_set = 1; }
            else if (wcsncmp(cmd, L"_test-", 6)) { usage(); return 2; }
        }
        else { usage(); return 2; }
    }
    if (wcscmp(cmd, L"check") && wcscmp(cmd, L"candidates") && wcscmp(cmd, L"status") &&
        (wcsncmp(cmd, L"_test-", 6) || argc < 3)) { usage(); return 2; }
    if (any_mode && wcscmp(cmd, L"check")) {
        // Matching without the whitelist hits dozens of unrelated shaders; it exists to
        // inspect a new dwmcore build, never to patch one.
        LOGE(L"--any is a diagnostic: it is only accepted by `check`\n"); return 2;
    }
    if (!(gamma > 0.5f && gamma < 5.f) || !(brightness > 0.05f && brightness < 20.f)) {
        LOG(L"gamma must be in (0.5, 5), brightness in (0.05, 20)\n"); return 2;
    }
    HMODULE nt = GetModuleHandleW(L"ntdll.dll");
    pNtSuspend = (NtProc_t)GetProcAddress(nt, "NtSuspendProcess");
    pNtResume = (NtProc_t)GetProcAddress(nt, "NtResumeProcess");
    if (!pNtSuspend || !pNtResume) { LOG(L"ntdll exports missing\n"); return 1; }
    if (!install_safety_net()) return 1;

    // hidden self-tests of the safety net against a harmless process (e.g. notepad)
    if (!wcsncmp(cmd, L"_test-", 6)) {
        DWORD tp = (DWORD)_wtoi(argv[argc - 1]);
        HANDLE h = OpenProcess(PROCESS_SUSPEND_RESUME, FALSE, tp);
        if (!h || !dwm_suspend(h)) { LOGE(L"cannot suspend pid %lu\n", tp); return 1; }
        LOG(L"suspended pid %lu\n", tp);
        if (!wcscmp(cmd, L"_test-crash")) { volatile int *z = NULL; *z = 1; }
        Sleep(3000);
        LOG(g_susp_hp ? L"FAIL: still suspended\n" : L"OK: watchdog resumed it\n");
        return g_susp_hp ? 1 : 0;
    }

    Plan *pl = calloc(1, sizeof(Plan));
    if (!pl) return 1;
    g_candidates = !wcscmp(cmd, L"candidates");
    if (g_candidates) {
        build_plan(pl, gamma, brightness, 1);
        LOG(L"candidates: %d\n", g_candidate_count);
        free(pl); return 0;
    }
    if (!build_plan(pl, gamma, brightness, any_mode)) {
        LOGE(L"no patchable shader functions found in dwmcore.dll (unsupported build?)\n");
        return 1;
    }
    DWORD bytes = 0;
    for (int i = 0; i < pl->n; i++) bytes += pl->r[i].len;
    LOG(L"plan: %d functions, %d write ranges, %lu bytes  (gamma %.3f, brightness x%.3f)\n",
        pl->funcs, pl->n, bytes, gamma, brightness);
    if (!wcscmp(cmd, L"check")) {
        if (g_verbose)
            for (int i = 0; i < pl->n; i++) {
                wprintf(L"  %06lx %2lu ", pl->r[i].rva, pl->r[i].len);
                for (DWORD b = 0; b < pl->r[i].len; b++) wprintf(L"%02x", pl->r[i].repl[b]);
                wprintf(L"\n");
            }
        return 0;
    }

    // status: is the running DWM patched (with these -g/-b)?
    if (!enable_debug_privilege()) { LOG(L"SeDebugPrivilege not granted: run as administrator\n"); return 1; }
    DWORD pid = find_dwm(0);
    BYTE *base = pid ? module_base(pid) : NULL;
    HANDLE hp = pid ? OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, FALSE, pid) : NULL;
    if (!hp || !base) { LOGE(L"cannot inspect dwm.exe (%lu)\n", GetLastError()); return 1; }
    int p = ranges_match(hp, base, pl, 1), o = ranges_match(hp, base, pl, 0);
    LOG(L"dwm.exe pid %lu: %ls\n", pid, p == 1 ? L"PATCHED (matches requested gamma/brightness)"
                                      : o == 1 ? L"ORIGINAL (unpatched)"
                                               : L"modified, but not with these -g/-b values");
    CloseHandle(hp);
    return 0;
}
