// Included once by dwmgamma.c: both executables share the exact patch engine.
#include <time.h>
#include <errno.h>
#include <ctype.h>

#define APP_VERSION_A "0.3.11"         // the one place the version is written
#define APP_VERSION L"" APP_VERSION_A
#define WM_TRACK (WM_APP + 1)
static wchar_t g_root[MAX_PATH], g_version[80] = L"unknown", g_sha[65] = L"unknown";
static SRWLOCK g_log_lock = SRWLOCK_INIT, g_plan_lock = SRWLOCK_INIT;
static int g_file_log;
static HANDLE g_ctl, g_tracker_ctl, g_exit;
static HWND g_window;
static volatile LONG g_early, g_quitting;
static volatile LONG g_rebind;
static Plan *g_plan;
static WIN32_FILE_ATTRIBUTE_DATA g_plan_signature;
static int file_signature(WIN32_FILE_ATTRIBUTE_DATA *d);
static int same_signature(const WIN32_FILE_ATTRIBUTE_DATA *a,const WIN32_FILE_ATTRIBUTE_DATA *b) {
    return a->nFileSizeHigh==b->nFileSizeHigh && a->nFileSizeLow==b->nFileSizeLow &&
           CompareFileTime(&a->ftLastWriteTime,&b->ftLastWriteTime)==0;
}
static int plan_file_unchanged(void) {
    WIN32_FILE_ATTRIBUTE_DATA current;
    return file_signature(&current) && same_signature(&current,&g_plan_signature);
}

static void init_paths(void) {
    GetModuleFileNameW(NULL, g_root, MAX_PATH);
    wchar_t *p = wcsrchr(g_root, L'\\');
    if (p) *p = 0;
}
static void full_path(wchar_t *out, const wchar_t *leaf) {
    swprintf(out, MAX_PATH, L"%ls\\%ls", g_root, leaf);
}
static void log_line(int level, const wchar_t *fmt, ...) {
    static const wchar_t *const tags[] = { L"INFO", L"WARN", L"ERROR" };
    const wchar_t *tag = tags[level >= LOG_INFO && level <= LOG_ERROR ? level : LOG_INFO];
    wchar_t msg[4096]; va_list ap;
    va_start(ap, fmt); _vsnwprintf_s(msg, 4096, _TRUNCATE, fmt, ap); va_end(ap);
    AcquireSRWLockExclusive(&g_log_lock);
#ifndef AUTO_GUI
    fputws(msg, stdout); fflush(stdout);
#endif
    if (g_file_log) {
        wchar_t path[MAX_PATH], old[MAX_PATH]; full_path(path, L"logs\\dwmgamma-auto.log");
        full_path(old, L"logs\\dwmgamma-auto.log.old");
        WIN32_FILE_ATTRIBUTE_DATA info;
        if (GetFileAttributesExW(path, GetFileExInfoStandard, &info) &&
            (info.nFileSizeHigh || info.nFileSizeLow > 1024*1024)) MoveFileExW(path, old, MOVEFILE_REPLACE_EXISTING);
        HANDLE h = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_DELETE,
                               NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (h != INVALID_HANDLE_VALUE) {
            SYSTEMTIME t; GetLocalTime(&t);
            wchar_t line[4300];
            swprintf(line, 4300, L"%04u-%02u-%02u %02u:%02u:%02u  [%ls] %ls",
                t.wYear,t.wMonth,t.wDay,t.wHour,t.wMinute,t.wSecond,tag,msg);
            char utf[18000]; int n = WideCharToMultiByte(CP_UTF8, 0, line, -1, utf, sizeof(utf), NULL, NULL);
            DWORD wr;
            if (n > 1) WriteFile(h, utf, n-1, &wr, NULL);
            CloseHandle(h);
        }
    }
    ReleaseSRWLockExclusive(&g_log_lock);
}
static int atomic_write(const wchar_t *leaf, const char *data) {
    wchar_t path[MAX_PATH], tmp[MAX_PATH]; full_path(path, leaf);
    if (swprintf(tmp, MAX_PATH, L"%ls.tmp", path) < 0) return 0;
    HANDLE h = CreateFileW(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    DWORD n = (DWORD)strlen(data), wr = 0;
    int ok = WriteFile(h, data, n, &wr, NULL) && wr == n && FlushFileBuffers(h);
    CloseHandle(h);
    return ok && MoveFileExW(tmp, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
}
static ULONGLONG wall_s(void) {
    FILETIME ft; GetSystemTimeAsFileTime(&ft);
    ULARGE_INTEGER u; u.LowPart = ft.dwLowDateTime; u.HighPart = ft.dwHighDateTime;
    return u.QuadPart / 10000000 - 11644473600ULL;
}
static void stamp(wchar_t *out, size_t n) {
    SYSTEMTIME t; GetLocalTime(&t);
    swprintf(out,n,L"%04u-%02u-%02uT%02u:%02u:%02u",t.wYear,t.wMonth,t.wDay,t.wHour,t.wMinute,t.wSecond);
}

// Strict, bounded flat-JSON reader: no substring matching, duplicate keys or NaN.
// Strings support JSON escapes and UTF-8. Nested values are deliberately rejected.
typedef struct { char key[64], value[1024]; int kind; } JField;
typedef struct { JField f[40]; int n; } JObject;
static void jspace(const char **p) { while (**p && isspace((unsigned char)**p)) ++*p; }
static int jstring(const char **p, char *out, size_t cap) {
    if (*(*p)++ != '"') return 0;
    size_t n = 0;
    while (**p && **p != '"') {
        unsigned char c = (unsigned char)*(*p)++;
        if (c < 32) return 0;
        if (c == '\\') {
            c = (unsigned char)*(*p)++;
            if (c == 'n') c = '\n'; else if (c == 'r') c = '\r'; else if (c == 't') c = '\t';
            else if (c == 'b') c = '\b'; else if (c == 'f') c = '\f';
            else if (c != '"' && c != '\\' && c != '/') return 0;
        }
        if (n+1 >= cap) return 0;
        out[n++] = (char)c;
    }
    if (**p != '"') return 0;
    ++*p; out[n] = 0; return 1;
}
/**
 * Parse one flat JSON object held in memory.
 * @param text - the document; text[len] must be a NUL terminator.
 * @returns 1 when the whole of text is exactly one valid flat object, otherwise -1.
 */
static int json_parse(const char *text, size_t len, JObject *obj) {
    memset(obj,0,sizeof(*obj));
    const char *p = text;
    if (len >= 3 && !memcmp(p,"\xef\xbb\xbf",3)) p += 3;
    int ok = 0;
    jspace(&p); if (*p++ != '{') goto end;
    jspace(&p);
    if (*p == '}') { p++; goto done; }
    for (;;) {
        if (obj->n >= 40) goto end;
        JField *f = &obj->f[obj->n];
        if (!jstring(&p,f->key,sizeof(f->key))) goto end;
        for (int i=0;i<obj->n;i++) if (!strcmp(obj->f[i].key,f->key)) goto end;
        jspace(&p); if (*p++ != ':') goto end; jspace(&p);
        if (*p == '"') { f->kind=1; if (!jstring(&p,f->value,sizeof(f->value))) goto end; }
        else {
            const char *start = p;
            while (*p && *p != ',' && *p != '}' && !isspace((unsigned char)*p)) p++;
            size_t n = (size_t)(p-start);
            if (!n || n >= sizeof(f->value)) goto end;
            memcpy(f->value,start,n); f->value[n]=0;
            f->kind = (!strcmp(f->value,"true") || !strcmp(f->value,"false")) ? 2 : 3;
        }
        obj->n++; jspace(&p);
        if (*p == '}') { p++; break; }
        if (*p++ != ',') goto end;
        jspace(&p);
    }
done:
    jspace(&p); ok = *p == 0 && (size_t)(p-text) == len;
end:
    return ok ? 1 : -1;
}
/** @returns 1 parsed, 0 when the file does not exist, -1 unreadable, oversized or malformed. */
static int json_read(const wchar_t *leaf, JObject *obj) {
    wchar_t path[MAX_PATH]; full_path(path, leaf);
    DWORD len = 0; BYTE *buf = read_file(path, &len);
    memset(obj,0,sizeof(*obj));
    if (!buf) return GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES &&
                       GetLastError() == ERROR_FILE_NOT_FOUND ? 0 : -1;
    if (len > 32768) { free(buf); return -1; }
    char *text = malloc((size_t)len+1);
    if (!text) { free(buf); return -1; }
    memcpy(text,buf,len); text[len] = 0; free(buf);
    int r = json_parse(text, len, obj);
    free(text); return r;
}
static int wide_utf8(wchar_t *out, int cap, const char *v) {
    return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, v, -1, out, cap) > 0;
}
static int load_whitelist(const wchar_t *path) {
    DWORD n; BYTE *buf = read_file(path,&n);
    if (!buf || n > 16384) { free(buf); LOGE(L"invalid/unreadable whitelist\n"); return 0; }
    char *txt = malloc((size_t)n+1); if (!txt) { free(buf); return 0; }
    memcpy(txt,buf,n); txt[n]=0; free(buf);
    BYTE list[64][16]; int count=0,ok=1;
    char *p=txt;
    if (n>=3 && !memcmp(p,"\xef\xbb\xbf",3)) p+=3;   // the BOM PowerShell 5.1 writes with -Encoding utf8
    while (*p) {
        char *end=strchr(p,'\n'); if (end) *end=0;
        char *comment=strchr(p,'#'); if (comment) *comment=0;
        while (isspace((unsigned char)*p)) p++;
        size_t len=strlen(p); while (len && isspace((unsigned char)p[len-1])) p[--len]=0;
        if (len) {
            if (len!=32 || count==64) { ok=0; break; }
            for (int i=0;i<16;i++) {
                if (!isxdigit((unsigned char)p[2*i]) || !isxdigit((unsigned char)p[2*i+1])) { ok=0; break; }
                char pair[3]={p[2*i],p[2*i+1],0}; list[count][i]=(BYTE)strtoul(pair,NULL,16);
            }
            if (!ok) break;
            for (int i=0;i<count;i++) if (!memcmp(list[i],list[count],16)) ok=0;
            count++;
        }
        if (!end) break; p=end+1;
    }
    free(txt);
    if (!ok || !count) { LOGE(L"whitelist must contain unique 32-hex digests\n"); return 0; }
    memcpy(g_external_list,list,sizeof(list)); g_external_count=count; return 1;
}

typedef struct {
    double gamma, brightness;
    int restore;
    int refresh_wallpaper, restart_searchhost, restart_nvidia_overlay;
    int startup_delay_s, debounce_hdr_s, debounce_topology_s, debounce_sdr_s;
    int max_kills_per_window, kill_window_min, hold_min, poll_hdr_s, heartbeat_s;
    wchar_t whitelist_file[MAX_PATH], dll_override[MAX_PATH];
    int simulate_pending, observe_only;
} Config;
static Config cfg;
static int config_field(const char *key, const char *v, int kind) {
    if (!strcmp(key,"policy")) {
        if (kind != 1 || (strcmp(v,"keep") && strcmp(v,"restore"))) return 0;
        cfg.restore=!strcmp(v,"restore"); return 1;
    }
    if (!strcmp(key,"dll_override") || !strcmp(key,"whitelist_file")) {
        return kind == 1 && wide_utf8(!strcmp(key,"dll_override") ? cfg.dll_override : cfg.whitelist_file,MAX_PATH,v);
    }
    // Existing installations keep config.json on upgrade. Never honor a legacy override.
    if (!strcmp(key,"allow_when_locked"))
        return kind==2 && (!strcmp(v,"true") || !strcmp(v,"false"));
    struct { const char *key; int *value; } flags[] = {
        {"refresh_wallpaper",&cfg.refresh_wallpaper},
        {"restart_searchhost",&cfg.restart_searchhost},
        {"restart_nvidia_overlay",&cfg.restart_nvidia_overlay},
    };
    for (size_t i=0;i<sizeof(flags)/sizeof(flags[0]);i++) if (!strcmp(key,flags[i].key)) {
        if (kind!=2 || (strcmp(v,"true") && strcmp(v,"false"))) return 0;
        *flags[i].value=!strcmp(v,"true");
        return 1;
    }
    if (kind!=3) return 0;
    char *end; errno=0; double d=strtod(v,&end);
    if (errno || *end || !isfinite(d)) return 0;
    if (!strcmp(key,"gamma")) { cfg.gamma=d; return d>0.5 && d<5; }
    if (!strcmp(key,"brightness")) { cfg.brightness=d; return d>0.05 && d<20; }
    struct { const char *key; int *value, min, max; } nums[] = {
        {"startup_delay_s",&cfg.startup_delay_s,0,3600},
        {"debounce_hdr_s",&cfg.debounce_hdr_s,1,600},
        {"debounce_topology_s",&cfg.debounce_topology_s,1,600},
        {"debounce_sdr_s",&cfg.debounce_sdr_s,1,600},
        {"max_kills_per_window",&cfg.max_kills_per_window,1,3},
        {"kill_window_min",&cfg.kill_window_min,10,1440},
        {"hold_min",&cfg.hold_min,1,1440},
        {"poll_hdr_s",&cfg.poll_hdr_s,1,60},
        {"heartbeat_s",&cfg.heartbeat_s,1,600},
    };
    for (size_t i=0;i<sizeof(nums)/sizeof(nums[0]);i++) if (!strcmp(key,nums[i].key)) {
        if (d<nums[i].min || d>nums[i].max || floor(d)!=d) return 0;
        *nums[i].value=(int)d; return 1;
    }
    return 0;
}
static void config_defaults(void) {
    memset(&cfg,0,sizeof(cfg));
    cfg.gamma=2.2; cfg.brightness=1;
    cfg.refresh_wallpaper=cfg.restart_searchhost=cfg.restart_nvidia_overlay=1;
    cfg.startup_delay_s=10; cfg.debounce_hdr_s=5; cfg.debounce_topology_s=10; cfg.debounce_sdr_s=20;
    cfg.max_kills_per_window=3; cfg.kill_window_min=10; cfg.hold_min=30; cfg.poll_hdr_s=2; cfg.heartbeat_s=60;
}
static int load_config_inner(int argc, wchar_t **argv) {
    config_defaults();
    JObject obj; int r=json_read(L"config.json",&obj);
    if (r<0) { LOGE(L"config.json invalid JSON\n"); return 0; }
    for (int i=0;i<obj.n;i++)
        if (!config_field(obj.f[i].key,obj.f[i].value,obj.f[i].kind)) {
            LOGE(L"invalid config field: %hs\n",obj.f[i].key); return 0;
        }
    for (int i=2;i<argc;i++) {
        if (!wcscmp(argv[i],L"--simulate-pending-reboot")) { cfg.simulate_pending=1; continue; }
        if (!wcscmp(argv[i],L"--observe-only")) { cfg.observe_only=1; continue; }
        if (!wcscmp(argv[i],L"-v")) { g_verbose=1; continue; }
        if (wcsncmp(argv[i],L"--",2) || i+1>=argc) return 0;
        char key[64],v[1024];
        WideCharToMultiByte(CP_UTF8,0,argv[i]+2,-1,key,sizeof(key),NULL,NULL);
        WideCharToMultiByte(CP_UTF8,0,argv[++i],-1,v,sizeof(v),NULL,NULL);
        if (!strcmp(key,"dll")) strcpy_s(key,sizeof(key),"dll_override");
        int kind=(!strcmp(key,"policy") || !strcmp(key,"dll_override") || !strcmp(key,"whitelist_file")) ? 1 :
            (!strcmp(v,"true") || !strcmp(v,"false")) ? 2 : 3;
        if (!config_field(key,v,kind)) return 0;
    }
    wcscpy_s(g_dll,MAX_PATH,cfg.dll_override);
    g_external_count=-1;
    if (cfg.whitelist_file[0] && !load_whitelist(cfg.whitelist_file)) return 0;
    return 1;
}
// Transactional: a rejected file leaves the previous (valid) settings fully in force.
static int load_config(int argc, wchar_t **argv) {
    static Config prev; static wchar_t dll[MAX_PATH]; static BYTE list[64][16];
    prev=cfg; wcscpy_s(dll,MAX_PATH,g_dll);
    memcpy(list,g_external_list,sizeof(list)); int count=g_external_count;
    if (load_config_inner(argc,argv)) return 1;
    cfg=prev; wcscpy_s(g_dll,MAX_PATH,dll);
    memcpy(g_external_list,list,sizeof(list)); g_external_count=count;
    return 0;
}

typedef struct { int state, mode, paths, available; } HDRInfo; // -1 unknown, 0 off, 1 on
typedef struct { DISPLAYCONFIG_DEVICE_INFO_HEADER header; UINT32 value, encoding, bpc, mode; } ACI2;
static HDRInfo hdr_query(void) {
    HDRInfo h={-1,-1,0,0};
    for (int tries=0;tries<3;tries++) {
        UINT32 np=0,nm=0;
        if (GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS,&np,&nm) || !np || np>128 || nm>512) return h;
        DISPLAYCONFIG_PATH_INFO *p=calloc(np,sizeof(*p));
        DISPLAYCONFIG_MODE_INFO *m=calloc(nm ? nm : 1,sizeof(*m));
        if (!p || !m) { free(p); free(m); return h; }
        LONG r=QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS,&np,p,&nm,m,NULL);
        if (r==ERROR_INSUFFICIENT_BUFFER) { free(p); free(m); continue; }
        if (r) { free(p); free(m); return h; }
        h.paths=(int)np; int known=0,failed=0;
        for (UINT32 i=0;i<np;i++) {
            if (!p[i].targetInfo.targetAvailable) { failed=1; continue; }
            h.available++;
            ACI2 a={0}; a.header.type=(DISPLAYCONFIG_DEVICE_INFO_TYPE)15; a.header.size=sizeof(a);
            a.header.adapterId=p[i].targetInfo.adapterId; a.header.id=p[i].targetInfo.id;
            int mode=-1;
            if (!DisplayConfigGetDeviceInfo(&a.header)) mode=(int)a.mode;
            else {
                DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO old={0};
                old.header=a.header; old.header.type=(DISPLAYCONFIG_DEVICE_INFO_TYPE)9; old.header.size=sizeof(old);
                if (!DisplayConfigGetDeviceInfo(&old.header)) mode=old.advancedColorEnabled ?
                    (old.wideColorEnforced ? 1 : 2) : 0;
            }
            if (mode<0 || mode>2) { failed=1; continue; }
            known++; if (mode>h.mode) h.mode=mode;
            if (mode==2) h.state=1;
        }
        if (h.state!=1 && known && !failed) h.state=0;
        free(p); free(m); return h;
    }
    return h;
}
#ifdef UNIT_TEST
static int g_test_remote=-1; // unit tests only: 0/1 replaces the Windows answer, -1 asks Windows
#endif
static int session_remote(void) {
#ifdef UNIT_TEST
    if (g_test_remote>=0) return g_test_remote;
#endif
    if (g_session != WTSGetActiveConsoleSessionId()) return 1;
    LPWSTR data=NULL; DWORD n=0;
    // WTSIsRemoteSession returns a BOOLEAN (one byte on this Windows), not necessarily BOOL.
    if (!WTSQuerySessionInformationW(WTS_CURRENT_SERVER_HANDLE,g_session,WTSIsRemoteSession,&data,&n)) return 1;
    int remote=n<1 || *(BYTE *)data!=0; WTSFreeMemory(data); return remote;
}
/**
 * Wall-clock second at which this logon session began.
 * @returns 0 when Windows cannot say; callers then treat every recorded restart as their own.
 */
static ULONGLONG session_logon_s(void) {
    WTSINFOW *info=NULL; DWORD n=0; ULONGLONG s=0;
    if (!WTSQuerySessionInformationW(WTS_CURRENT_SERVER_HANDLE,g_session,WTSSessionInfo,(LPWSTR *)&info,&n)) return 0;
    if (info && n>=sizeof(*info) && info->LogonTime.QuadPart>0) {
        ULONGLONG t=(ULONGLONG)info->LogonTime.QuadPart/10000000;
        if (t>11644473600ULL && t-11644473600ULL<=wall_s()) s=t-11644473600ULL;
    }
    if (info) WTSFreeMemory(info);
    return s;
}
enum { ACT_UNREADABLE, ACT_ORIGINAL, ACT_PATCHED, ACT_OTHER };
static const wchar_t *actual_name(int v) {
    return v==ACT_PATCHED ? L"PATCHED" : v==ACT_ORIGINAL ? L"ORIGINAL" : v==ACT_OTHER ? L"OTHER" : L"UNREADABLE";
}
static int plan_status(HANDLE hp, BYTE *base, const Plan *pl) {
    if (!hp || !base || !pl || !pl->n) return ACT_UNREADABLE;
    int p=ranges_match(hp,base,pl,1),o=ranges_match(hp,base,pl,0);
    return p==1 ? ACT_PATCHED : o==1 ? ACT_ORIGINAL : p<0 || o<0 ? ACT_UNREADABLE : ACT_OTHER;
}
static int loaded_identity(HANDLE hp, BYTE *base) {
    IMAGE_DOS_HEADER dos; SIZE_T rd;
    IMAGE_NT_HEADERS64 nt;
    if (!ReadProcessMemory(hp,base,&dos,sizeof(dos),&rd) || rd!=sizeof(dos) ||
        dos.e_magic!=IMAGE_DOS_SIGNATURE || dos.e_lfanew<0 || dos.e_lfanew>1048576) return -1;
    if (!ReadProcessMemory(hp,base+dos.e_lfanew,&nt,sizeof(nt),&rd) || rd!=sizeof(nt) ||
        nt.Signature!=IMAGE_NT_SIGNATURE) return -1;
    return nt.FileHeader.TimeDateStamp==g_disk_stamp && nt.OptionalHeader.SizeOfImage==g_disk_image;
}
static void disk_path(wchar_t *path) {
    if (g_dll[0]) wcscpy_s(path,MAX_PATH,g_dll);
    else { GetSystemDirectoryW(path,MAX_PATH); wcscat_s(path,MAX_PATH,L"\\dwmcore.dll"); }
}
// Publish the on-disk dwmcore's version label and SHA-256. Both are for display only;
// decisions use the PE identity and the plan.
static void disk_identity(void) {
    wchar_t path[MAX_PATH]; disk_path(path);
    wcscpy_s(g_version,80,L"unknown"); wcscpy_s(g_sha,65,L"unknown");
    DWORD z=GetFileVersionInfoSizeW(path,NULL);
    BYTE *ver=z && z<1048576 ? malloc(z) : NULL;
    if (ver && GetFileVersionInfoW(path,0,z,ver)) {
        // The fixed resource carries the serviced revision. The FileVersion string does not:
        // two different builds (...9949 and ...9974) both said 10.0.26100.9278.
        VS_FIXEDFILEINFO *v; UINT n;
        if (VerQueryValueW(ver,L"\\",(LPVOID *)&v,&n) && n>=sizeof(*v))
            swprintf(g_version,80,L"%u.%u.%u.%u",HIWORD(v->dwFileVersionMS),LOWORD(v->dwFileVersionMS),
                HIWORD(v->dwFileVersionLS),LOWORD(v->dwFileVersionLS));
    }
    free(ver);
    DWORD len=0; BYTE *buf=read_file(path,&len);
    if (buf) {
        BCRYPT_ALG_HANDLE alg=NULL; BYTE hash[32];
        if (BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,NULL,0)>=0) {
            if (BCryptHash(alg,NULL,0,buf,len,hash,sizeof(hash))>=0)
                for (int i=0;i<32;i++) swprintf(g_sha+2*i,3,L"%02x",hash[i]);
            BCryptCloseAlgorithmProvider(alg,0);
        }
        free(buf);
    }
    LOG(L"dwmcore version=%ls sha256=%ls identity=%08lx/%08lx\n",g_version,g_sha,g_disk_stamp,g_disk_image);
}

static DWORD WINAPI notify_thread(void *arg) {
    wchar_t *msg=arg;
    MessageBoxW(NULL,msg,L"dwmgamma-auto",MB_OK|MB_ICONWARNING|MB_TOPMOST|MB_SETFOREGROUND);
    free(msg); return 0;
}
static unsigned g_notified;
static void notify_now(const wchar_t *msg) {
    LOGW(L"notification: %ls\n",msg);
    wchar_t *copy=_wcsdup(msg); HANDLE t=copy ? CreateThread(NULL,0,notify_thread,copy,0,NULL) : NULL;
    if (t) CloseHandle(t); else free(copy);
}
static void notify_once(int kind, const wchar_t *msg) {
    if (g_notified & (1u<<kind)) return;
    g_notified |= 1u<<kind; notify_now(msg);
}
// For errors that end the process: an asynchronous box would vanish with the process.
// Callers must not hold the singleton mutex (the task's IgnoreNew prevents duplicates).
static void fatal_notice(const wchar_t *msg) {
    LOGW(L"notification: %ls\n",msg);
    MessageBoxW(NULL,msg,L"dwmgamma-auto",MB_OK|MB_ICONWARNING|MB_TOPMOST|MB_SETFOREGROUND);
}
static WIN32_FILE_ATTRIBUTE_DATA g_cfg_seen,g_cfg_loaded,g_cfg_notified;
static int g_config_bad;
static void config_signature(WIN32_FILE_ATTRIBUTE_DATA *d) {
    wchar_t path[MAX_PATH]; full_path(path,L"config.json");
    memset(d,0,sizeof(*d)); GetFileAttributesExW(path,GetFileExInfoStandard,d);
}
// One box per distinct broken file, not per process: a second, different mistake is reported too.
static void config_invalid(int have_previous) {
    WIN32_FILE_ATTRIBUTE_DATA cur; config_signature(&cur);
    if (same_signature(&cur,&g_cfg_notified)) return;
    g_cfg_notified=cur;
    notify_now(have_previous ?
        L"Invalid config.json. See logs\\dwmgamma-auto.log. Keeping the last valid settings until you fix the file." :
        L"Invalid config.json. See logs\\dwmgamma-auto.log. Desktop changes are paused until you fix the file.");
}
// Caller has already quiesced early capture. Returns 1 when new settings took effect.
static int reload_config(int argc, wchar_t **argv, const wchar_t *why) {
    config_signature(&g_cfg_loaded); g_cfg_seen=g_cfg_loaded;
    if (!load_config(argc,argv)) {
        LOGW(L"config reload (%ls) rejected: %ls\n",why,g_config_bad?L"still BLOCKED_CONFIG":L"previous settings kept");
        config_invalid(!g_config_bad);
        return 0;
    }
    if (g_config_bad) LOG(L"config.json valid again: leaving BLOCKED_CONFIG\n");
    g_config_bad=0;
    LOG(L"config gamma=%.3f brightness=%.3f policy=%ls observe=%d dll_override=%ls\n",
        cfg.gamma,cfg.brightness,cfg.restore?L"restore":L"keep",cfg.observe_only,g_dll[0]?g_dll:L"(system)");
    return 1;
}
static wchar_t g_state[48]=L"INIT", g_reason[80]=L"startup", g_last_action[80]=L"none";
static wchar_t g_started[40],g_action_time[40]=L"",g_error[256]=L"";
static int g_plan_ok,g_actual,g_pending,g_unreadable,g_failures,g_fail_stop,g_remote,g_paused,g_restore_request;
// An explicit on/off/launch is pending. It never trips the 30-min HOLD: when the sliding
// window is full it just waits (<= kill_window_min) for the oldest restart to age out.
static int g_user_request;
static int g_desired=1,g_verify_hdr;
static DWORD g_pid,g_verified_pid; // g_verified_pid: last DWM we saw PATCHED with a matching identity
static HDRInfo g_hdr={-1,-1,0,0};
static ULONGLONG g_start_tick,g_topology_tick,g_hdr_tick,g_next_status,g_hold_until;
static ULONGLONG g_kills[3];
static int g_kill_n,g_budget_bad;
static ULONGLONG g_logon_s; // start of this logon session (wall seconds); 0 = unknown
/**
 * Restarts recorded since this logon began. Earlier ones (a previous logon or boot) still
 * occupy the hard sliding window, but every logon starts with an unpatched DWM that needs
 * exactly one restart, so they are not evidence of a restart storm in this session.
 */
static int kills_this_logon(void) {
    int n=0;
    for (int i=0;i<g_kill_n;i++) if (g_kills[i]>=g_logon_s) n++;
    return n;
}
static wchar_t g_deferred[128];
static void transition(const wchar_t *state,const wchar_t *reason) {
    if (wcscmp(g_state,state) || wcscmp(g_reason,reason))
        LOG(L"state %ls -> %ls reason=%ls\n",g_state,state,reason);
    wcscpy_s(g_state,48,state); wcscpy_s(g_reason,80,reason);
}
static void budget_prune(void) {
    ULONGLONG now=wall_s(); int n=0;
    for (int i=0;i<g_kill_n;i++)
        if (g_kills[i]>now || now-g_kills[i]<(ULONGLONG)cfg.kill_window_min*60) g_kills[n++]=g_kills[i];
    g_kill_n=n;
}
static int budget_save(void) {
    char b[512];
    snprintf(b,sizeof(b),"{\"k0\":%llu,\"k1\":%llu,\"k2\":%llu,\"hold_until\":%llu}\n",
        g_kill_n>0?g_kills[0]:0,g_kill_n>1?g_kills[1]:0,g_kill_n>2?g_kills[2]:0,g_hold_until);
    // Not latched: the restart that needed this write is not made (see do_action), and the next
    // attempt writes again. One failed write used to disable restarts until the supervisor restarted.
    if (!atomic_write(L"budget.json",b)) { LOGE(L"budget.json could not be written (error %lu)\n",GetLastError()); return 0; }
    return 1;
}
static int budget_record_kill(void) {
    if (g_kill_n>=3) return 0;
    g_kills[g_kill_n++]=wall_s();
    if (!budget_save()) { g_kill_n--; return 0; }
    return 1;
}
static void budget_load(void) {
    JObject o; int r=json_read(L"budget.json",&o);
    if (!r) return;
    if (r<0 || o.n!=4) { g_budget_bad=1; return; }
    for (int i=0;i<o.n;i++) {
        JField *f=&o.f[i]; char *end;
        if (f->kind!=3 || !isdigit((unsigned char)f->value[0])) { g_budget_bad=1; return; }
        errno=0; ULONGLONG n=_strtoui64(f->value,&end,10);
        if (*end || errno) { g_budget_bad=1; return; }
        if (!strcmp(f->key,"hold_until")) g_hold_until=n;
        else if (!strcmp(f->key,"k0") || !strcmp(f->key,"k1") || !strcmp(f->key,"k2")) {
            if (n) g_kills[g_kill_n++]=n;
        } else g_budget_bad=1;
    }
    budget_prune();
}
static void json_escape(char *out,size_t cap,const wchar_t *str) {
    char utf[2048]; int n=WideCharToMultiByte(CP_UTF8,0,str,-1,utf,sizeof(utf),NULL,NULL);
    size_t j=0;
    if (!n) { out[0]=0; return; }
    for (int i=0;utf[i] && j+7<cap;i++) {
        unsigned char c=(unsigned char)utf[i];
        if (c=='"' || c=='\\') { out[j++]='\\'; out[j++]=(char)c; }
        else if (c<32) { snprintf(out+j,cap-j,"\\u%04x",c); j+=6; }
        else out[j++]=(char)c;
    }
    out[j]=0;
}
// How long an unchanged state.json may go without a rewrite. updated_at is the liveness
// proof for readers, so it must stay fresher than this plus one publish interval.
#define STATE_REFRESH_MS 60000
static void state_format(char *b,size_t cap,const char *upd) {
    char st[128],re[256],er[1024],ve[256],sh[256],start[128],action[256],at[128],act[64];
    json_escape(st,sizeof(st),g_state); json_escape(re,sizeof(re),g_reason);
    json_escape(er,sizeof(er),g_error); json_escape(ve,sizeof(ve),g_version); json_escape(sh,sizeof(sh),g_sha);
    json_escape(start,sizeof(start),g_started);
    json_escape(action,sizeof(action),g_last_action); json_escape(at,sizeof(at),g_action_time);
    json_escape(act,sizeof(act),actual_name(g_actual));
    snprintf(b,cap,
        "{\n \"version\":\"" APP_VERSION_A "\", \"state\":\"%s\", \"reason\":\"%s\", \"policy\":\"%s\",\n"
        " \"gamma\":%.6g, \"brightness\":%.6g, \"hdr_state\":\"%s\", \"active_color_mode\":%d,\n"
        " \"dwm_pid\":%lu, \"actual\":\"%s\", \"desired\":\"%s\", \"dwmcore_version\":\"%s\",\n"
        " \"dwmcore_sha256\":\"%s\", \"plan_funcs\":%d, \"candidates\":%d,\n"
        " \"kills_in_window\":%d, \"hold_until\":%llu, \"last_action\":\"%s\", \"last_action_time\":\"%s\",\n"
        " \"last_error\":\"%s\", \"started_at\":\"%s\", \"updated_at\":\"%s\", \"observe_only\":%s\n}\n",
        st,re,cfg.restore?"restore":"keep",cfg.gamma,cfg.brightness,g_hdr.state==1?"ON":g_hdr.state==0?"OFF":"UNKNOWN",
        g_hdr.mode,g_pid,act,g_desired?"PATCHED":"ORIGINAL",ve,sh,g_plan_ok?g_plan->funcs:0,g_candidate_count,
        g_kill_n,g_hold_until,action,at,er,start,upd,cfg.observe_only?"true":"false");
}
/**
 * Publish state.json. Written when the content changed, when `force` is set, or once per
 * STATE_REFRESH_MS; every write is flushed to disk, so an unconditional 2 s cadence cost
 * ~43,000 flushed writes a day for a file that rarely changes.
 * @returns 1 when the file was written, 0 when skipped or the write failed.
 */
static int state_write(int force) {
    static char last[6000]; static ULONGLONG last_tick;
    char sig[6000]; state_format(sig,sizeof(sig),"");
    ULONGLONG now=GetTickCount64();
    if (!force && last_tick && !strcmp(sig,last) && now-last_tick<STATE_REFRESH_MS) return 0;
    wchar_t updated[40]; stamp(updated,40);
    char upd[128]; json_escape(upd,sizeof(upd),updated);
    char b[6000]; state_format(b,sizeof(b),upd);
    if (!atomic_write(L"state.json",b)) { LOGE(L"state.json write failed: %lu\n",GetLastError()); return 0; }
    strcpy_s(last,sizeof(last),sig); last_tick=now;
    return 1;
}
static int flag_exists(void) {
    wchar_t path[MAX_PATH]; full_path(path,L"paused.flag");
    return GetFileAttributesW(path)!=INVALID_FILE_ATTRIBUTES;
}

typedef struct { DWORD old_pid,new_pid; int ok,captured; ULONGLONG elapsed; } TrackResult;
/**
 * Final gate for early capture, evaluated by the tracker under the plan lock just before it
 * would touch a new DWM. g_early can lag a session transition by one poll, so the remote
 * check is live; session_remote() fails closed.
 */
static int capture_permitted(void) {
    return g_early && !flag_exists() && !g_quitting && !session_remote();
}
static DWORD WINAPI track_thread(void *unused) {
    (void)unused; DWORD pid=find_dwm(0);
    while (!g_quitting) {
        HANDLE h=pid ? OpenProcess(SYNCHRONIZE,FALSE,pid) : NULL;
        HANDLE waits[3]={g_exit,g_tracker_ctl,h};
        DWORD r=WaitForMultipleObjects(h?3:2,waits,FALSE,h?INFINITE:100);
        if (h) CloseHandle(h);
        if (r==WAIT_OBJECT_0) break;
        if (r==WAIT_OBJECT_0+1) {
            if (InterlockedExchange(&g_rebind,0)) pid=find_dwm(0);
            continue;
        }
        if (!h) { pid=find_dwm(0); continue; }
        if (r!=WAIT_OBJECT_0+2) { Sleep(100); continue; }
        TrackResult *v=calloc(1,sizeof(*v));
        if (!v) { pid=find_dwm(0); continue; }
        v->old_pid=pid; ULONGLONG t=GetTickCount64();
        AcquireSRWLockShared(&g_plan_lock);
        if (InterlockedExchange(&g_rebind,0)) {
            ReleaseSRWLockShared(&g_plan_lock); free(v); pid=find_dwm(0); continue;
        }
        // Controls are rechecked *after* obtaining the lock and immediately before capture.
        if (capture_permitted()) {
            v->captured=1;
            v->ok=patch_new_dwm(g_plan,pid,g_base,&v->new_pid);
        }
        ReleaseSRWLockShared(&g_plan_lock);
        if (!v->new_pid) v->new_pid=find_dwm(pid);
        pid=v->new_pid; v->elapsed=GetTickCount64()-t;
        if (!PostMessageW(g_window,WM_TRACK,0,(LPARAM)v)) free(v);
    }
    return 0;
}
static void set_capture(void) {
    // Not while remote: a DWM starting during a session transition must not be suspended (G6).
    int allowed=g_plan_ok && !g_paused && g_desired && !g_remote && !cfg.observe_only && !g_quitting &&
                !g_config_bad && !g_fail_stop;
    LONG old=InterlockedExchange(&g_early,allowed);
    if (g_tracker_ctl && old!=allowed) SetEvent(g_tracker_ctl);
}
static void rebuild_plan(void) {
    InterlockedExchange(&g_early,0);
    AcquireSRWLockExclusive(&g_plan_lock); // tracker must finish/resume before the plan can change
    file_signature(&g_plan_signature);
    g_plan_ok=build_plan(g_plan,(float)cfg.gamma,(float)cfg.brightness,0);   // whitelist only, always
    if (!plan_file_unchanged()) {
        LOGW(L"dwmcore changed while planning; refusing this plan until retry\n"); g_plan_ok=0;
    }
    disk_identity();
    g_pending=0; g_candidate_count=0;
    if (!g_plan_ok) {
        // List the candidates once per file. This branch runs again every 30 minutes for as long
        // as the file stays unsupported, and 79 lines each time would push everything else out
        // of the log within days. `dwmgamma.exe candidates` lists them on request.
        static WIN32_FILE_ATTRIBUTE_DATA listed;
        g_candidates=same_signature(&g_plan_signature,&listed) ? 2 : 1;
        listed=g_plan_signature;
        build_plan(g_plan,(float)cfg.gamma,(float)cfg.brightness,1);
        g_candidates=0; memset(g_plan,0,sizeof(*g_plan));
        wchar_t msg[1000];
        swprintf(msg,1000,L"No supported shader match for dwmcore.dll %ls (%d candidates). Desktop correction stopped."
            L"\nRecovery guide: %ls\\docs\\recovery.md",
            g_version,g_candidate_count,g_root);
        notify_once(0,msg);
    } else LOG(L"plan: %d functions, %d write ranges\n",g_plan->funcs,g_plan->n);
    ReleaseSRWLockExclusive(&g_plan_lock);
}
static void record_image_status(int actual, int identity) {
    g_pending=identity==0; // identity is checked even if the ranges happen to match
    g_actual=identity<0 ? ACT_UNREADABLE : actual;
    if (identity==1 && actual==ACT_PATCHED) g_verified_pid=g_pid;
}
static void inspect(void) {
    g_pid=find_dwm(0);
    BYTE *base=g_pid?module_base(g_pid):NULL;
    HANDLE h=g_pid?OpenProcess(PROCESS_VM_READ|PROCESS_QUERY_INFORMATION,FALSE,g_pid):NULL;
    int actual=plan_status(h,base,g_plan);
    int id=h && base ? loaded_identity(h,base) : -1;
    if (cfg.simulate_pending && h && base) id=0;
    record_image_status(actual,id);
    if (h) CloseHandle(h);
    if (base) g_base=base;
    // Pending update while the SAME DWM we verified is still running: the fix is still in
    // effect (nobody else writes it), so this is not a user-visible problem. Log only.
    if (g_pending && !(g_pid && g_pid==g_verified_pid))
        notify_once(1,L"Windows update pending. The loaded dwmcore.dll differs from the file on disk. Desktop correction is inactive. Restart Windows to resume.");
    // A disconnected session legitimately has no DWM; that is not a permission problem.
    if (g_actual==ACT_UNREADABLE && g_pid && !g_remote) {
        if (++g_unreadable>=3) notify_once(4,L"Cannot read DWM in this session. Check administrator privileges, the active session and the broker logs.");
    } else g_unreadable=0;
}
static void fail_action(void) {
    g_failures++;
    wcscpy_s(g_error,256,L"patch failed; plan rebuilt; see log");
    rebuild_plan();
    // Bounded: at most one retry after a 10-minute cool-down, then a hard stop. No endless
    // "cool down, blink, fail" cycle. Cleared only by an explicit control (on/off) or next logon.
    if (g_failures>=3) {
        if (!g_fail_stop) LOGE(L"%d consecutive failures: all DWM operations stopped until on/off or next logon\n",g_failures);
        g_fail_stop=1; InterlockedExchange(&g_early,0);
        notify_once(5,L"Desktop correction stopped after three consecutive failures. No further DWM restarts will be attempted.\n"
            L"See logs\\dwmgamma-auto.log. After resolving the issue, run dwmgamma-auto.exe on or sign in again.");
    } else if (g_failures>=2) {
        ULONGLONG until=wall_s()+10*60;
        if (until>g_hold_until) g_hold_until=until;   // never cut a longer HOLD short
        budget_save();
        LOGW(L"2 consecutive failures: HOLD 10 min, one more attempt afterwards\n");
    }
}
static void refresh_state(void) {
    if (g_config_bad) transition(L"BLOCKED_CONFIG",L"config_invalid");
    else if (!g_plan_ok) transition(L"BLOCKED_UNSUPPORTED",L"unsupported");
    else if (g_fail_stop) transition(L"BLOCKED_FAILED",L"repeated_failures");
    else if (g_paused) transition(L"PAUSED",L"persistent");
    else if (g_pending) transition(L"BLOCKED_PENDING_REBOOT",L"pending_reboot");
    else if (g_remote) transition(L"REMOTE",L"remote");
    else if (g_hold_until>wall_s()) transition(L"HOLD",L"circuit_breaker");
    else transition(L"ACTIVE",cfg.observe_only?L"observe_only":L"supervising");
    set_capture();
}
static int defer(const wchar_t *reason) {
    if (wcscmp(g_deferred,reason)) { LOG(L"deferred: %ls\n",reason); wcscpy_s(g_deferred,128,reason); }
    return 0;
}
#include "fullscreen.h"
static int unlocked_session(const WTSINFOEXW *info, DWORD bytes, DWORD session) {
    if (!info || bytes<sizeof(*info) || info->Level!=1) return 0;
    const WTSINFOEX_LEVEL1_W *s=&info->Data.WTSInfoExLevel1;
    return s->SessionId==session && s->SessionState==WTSActive &&
           s->SessionFlags==WTS_SESSIONSTATE_UNLOCK;
}
static int console_unlocked(void) {
    WTSINFOEXW *info=NULL; DWORD bytes=0;
    if (!WTSQuerySessionInformationW(WTS_CURRENT_SERVER_HANDLE,g_session,WTSSessionInfoEx,
                                      (LPWSTR *)&info,&bytes)) return 0;
    int ok=unlocked_session(info,bytes,g_session);
    if (info) WTSFreeMemory(info);
    return ok;
}
static int default_input_desktop(void) {
    HDESK input=OpenInputDesktop(0,FALSE,DESKTOP_READOBJECTS);
    if (!input) return 0;
    wchar_t name[256]; DWORD bytes;
    int ok=GetUserObjectInformationW(input,UOI_NAME,name,sizeof(name),&bytes) &&
           !_wcsicmp(name,L"Default");
    CloseDesktop(input);
    return ok;
}
static int restart_user_state(HRESULT hr, QUERY_USER_NOTIFICATION_STATE state) {
    if (hr!=S_OK) return defer(L"user_state_query_failed");
    if (state==QUNS_ACCEPTS_NOTIFICATIONS) return 1;
    wchar_t reason[80]; swprintf(reason,80,L"user_state=%d",state);
    return defer(reason);
}
// Re-read Windows state even when a lock notification is still in our message queue.
static int desktop_ready(void) {
    if (session_remote()) return defer(L"remote_session");
    if (!console_unlocked()) return defer(L"session_locked_or_unknown");
    FullscreenScan scan;
    const wchar_t *blocker=fullscreen_blocker(&scan);
    if (blocker) return defer(blocker);
    QUERY_USER_NOTIFICATION_STATE state=0;
    HRESULT hr=SHQueryUserNotificationState(&state);
    if (!restart_user_state(hr,state)) return 0;
    if (!console_unlocked()) return defer(L"session_locked_or_unknown");
    if (!default_input_desktop()) return defer(L"input_desktop_unavailable");
    return 1;
}
static int kill_gate(void) {
    ULONGLONG now=GetTickCount64();
    if (cfg.observe_only) return defer(L"observe_only");
    if (g_config_bad) return defer(L"config_invalid");
    if (g_fail_stop) return defer(L"repeated_failures");
    if (!g_plan_ok) return defer(L"unsupported");
    if (!plan_file_unchanged()) return defer(L"dwmcore_changed_since_plan");
    if (g_pending) return defer(L"pending_reboot");
    if (g_budget_bad) return defer(L"budget_persistence");
    if (g_hold_until>wall_s()) return defer(L"hold");
    budget_prune();
    if (g_kill_n>=cfg.max_kills_per_window) {
        // The hard cap still holds for the user too; only the punitive HOLD and popup don't.
        if (g_user_request) return defer(L"kill_budget_user_wait");
        // Same for a window filled by earlier logons: wait for a slot, do not punish.
        if (kills_this_logon()<cfg.max_kills_per_window) return defer(L"kill_budget_prior_logon_wait");
        g_hold_until=wall_s()+(ULONGLONG)cfg.hold_min*60; budget_save();
        notify_once(2,L"Too many desktop restarts. Correction will resume after the cooldown. See hold_until in state.json and the broker log.");
        return defer(L"kill_budget");
    }
    if (now-g_start_tick<(ULONGLONG)cfg.startup_delay_s*1000 || !FindWindowW(L"Shell_TrayWnd",NULL))
        return defer(L"startup_or_shell");
    if (now-g_topology_tick<(ULONGLONG)cfg.debounce_topology_s*1000) return defer(L"topology_debounce");
    int hd=cfg.restore && g_hdr.state==0 ? cfg.debounce_sdr_s : cfg.debounce_hdr_s;
    if (now-g_hdr_tick<(ULONGLONG)hd*1000) return defer(L"hdr_debounce");
    if (g_remote || session_remote()) return defer(L"remote_session");
    HDRInfo h=hdr_query();
    if (!h.paths || h.available!=h.paths || h.state<0) return defer(L"display_unavailable");
    if (h.state!=g_hdr.state || h.mode!=g_hdr.mode) return defer(L"display_changed");
    if (!desktop_ready()) return 0;
    // Recheck live identity and live plan immediately before granting destructive action.
    AcquireSRWLockExclusive(&g_plan_lock); inspect(); ReleaseSRWLockExclusive(&g_plan_lock);
    if (g_pending || g_actual==ACT_UNREADABLE) return defer(L"identity_or_readability");
    if (session_remote()) return defer(L"remote_session"); // a connection may have arrived during the checks above
    g_deferred[0]=0; return 1;
}
// ------------------------------------------------------------------ Night Light
//
// Replacing DWM drops the Night Light tint and Windows does not put it back: Explorer
// (Windows.Shell.BlueLightReduction.dll) sends the colour temperature only when the Night
// Light state changes, so the setting still reads "on" while the screen is cold. Seen on
// 26300.9974 with HDR on, 2026-11-18; ending DWM alone is enough. What restores it is what
// the user does by hand: off, then on.
//
// The state is one CloudStore registry value. Explorer acts on a write only when it changes
// the state and carries a newer timestamp than the value it replaces: rewriting the same
// bytes does nothing, and neither does an off/on pair that keeps the old timestamps.
//
// The value is Bond compact binary. Exactly this layout is accepted (on or off, with or
// without the field Windows adds when the user toggles it); anything else is left untouched:
//   43 42 01 00 0a 02 01 00 2a 06 <varint: Unix seconds> 2a 2b 0e <length of the next line>
//   43 42 01 00 [10 00: on] [d0 0a 02: toggled by hand] c6 14 <varint: FILETIME> 00
//   00 00 00
#ifdef UNIT_TEST
#define NL_KEY L"Software\\hdr-gamma22.unit\\nightlight"
#else
#define NL_KEY L"Software\\Microsoft\\Windows\\CurrentVersion\\CloudStore\\Store\\DefaultAccount\\Current\\" \
    L"default$windows.data.bluelightreduction.bluelightreductionstate\\windows.data.bluelightreduction.bluelightreductionstate"
#endif
#define NL_MAX 64           // longest value nl_format can produce is 49 bytes
#define NL_SETTLE_MS 3000   // DWM replacement -> off; 3 s is the delay that was tried and worked
#define NL_GAP_MS 500       // off -> on; Windows' own toggle was 0.43 s apart, 0.5 s was tried and worked
typedef struct { int on,manual; ULONGLONG unix_s,filetime; } NightLight;
static ULONGLONG g_nl_due;  // tick at which Night Light is switched off and on again; 0 = nothing pending

static int nl_get(const BYTE **p,const BYTE *end,ULONGLONG *v) {
    *v=0;
    for (int shift=0;*p<end && shift<64;shift+=7) {
        BYTE c=*(*p)++; *v|=(ULONGLONG)(c&0x7f)<<shift;
        if (!(c&0x80)) return 1;
    }
    return 0;
}
static BYTE *nl_put(BYTE *p,ULONGLONG v) {
    do { BYTE c=v&0x7f; v>>=7; *p++=(BYTE)(c|(v?0x80:0)); } while (v);
    return p;
}
/**
 * Serialise a Night Light state value.
 * @param out - at least NL_MAX bytes.
 * @returns the number of bytes written.
 */
static DWORD nl_format(const NightLight *s,BYTE *out) {
    BYTE in[32],*q=in,*p=out;
    memcpy(q,"\x43\x42\x01\x00",4); q+=4;
    if (s->on) { memcpy(q,"\x10\x00",2); q+=2; }
    if (s->manual) { memcpy(q,"\xd0\x0a\x02",3); q+=3; }
    memcpy(q,"\xc6\x14",2); q=nl_put(q+2,s->filetime); *q++=0;
    memcpy(p,"\x43\x42\x01\x00\x0a\x02\x01\x00\x2a\x06",10); p=nl_put(p+10,s->unix_s);
    memcpy(p,"\x2a\x2b\x0e",3); p+=3; *p++=(BYTE)(q-in);
    memcpy(p,in,(size_t)(q-in)); p+=q-in;
    memset(p,0,3); return (DWORD)(p+3-out);
}
/**
 * Read a Night Light state value.
 * @returns 1 only when the bytes are exactly what nl_format writes for the fields found.
 */
static int nl_parse(const BYTE *b,DWORD n,NightLight *s) {
    const BYTE *p,*end=b+n; BYTE again[NL_MAX];
    memset(s,0,sizeof(*s));
    if (n<10 || n>NL_MAX) return 0;
    p=b+10;   // the fixed header, like everything skipped here, is checked by the comparison below
    if (!nl_get(&p,end,&s->unix_s) || end-p<8) return 0;
    p+=8;   // list header, length, inner signature
    if (end-p>=2 && !memcmp(p,"\x10\x00",2)) { s->on=1; p+=2; }
    if (end-p>=3 && !memcmp(p,"\xd0\x0a\x02",3)) { s->manual=1; p+=3; }
    if (end-p<2) return 0;
    p+=2;   // the FILETIME field's header
    if (!nl_get(&p,end,&s->filetime)) return 0;
    return nl_format(s,again)==n && !memcmp(again,b,n);
}
/** Turn `s` into the next value to write: toggled by hand, newer than the value it replaces. */
static void nl_next(NightLight *s,int on,ULONGLONG unix_s,ULONGLONG filetime) {
    s->on=on; s->manual=1; s->filetime=filetime;
    s->unix_s=unix_s>s->unix_s ? unix_s : s->unix_s+1;
}
static LSTATUS nl_write(HKEY key,NightLight *s,int on) {
    BYTE b[NL_MAX]; FILETIME ft; GetSystemTimeAsFileTime(&ft);
    nl_next(s,on,wall_s(),((ULONGLONG)ft.dwHighDateTime<<32)|ft.dwLowDateTime);
    return RegSetValueExW(key,L"Data",0,REG_BINARY,b,nl_format(s,b));
}
static void nl_finish_reapply(HKEY key,NightLight *off) {
    BYTE expected[NL_MAX],current[NL_MAX];
    DWORD expected_len=nl_format(off,expected),n=sizeof(current),type=0;
    LSTATUS e=RegQueryValueExW(key,L"Data",NULL,&type,current,&n);
    if (e) {
        LOGW(L"night light: cannot verify off state (error %ld); skipping switch-on\n",e);
        return;
    }
    if (type!=REG_BINARY || n!=expected_len || memcmp(current,expected,n)) {
        LOG(L"night light: state changed during recovery; keeping the newer state\n");
        return;
    }
    e=nl_write(key,off,1);
    if (e) LOGE(L"night light: switched off but not on again (error %ld). Turn it on by hand\n",e);
    else LOG(L"night light re-applied\n");
}
/**
 * Switch Night Light off and on again, as the user would, so that Explorer sends the colour
 * temperature to the new DWM. Does nothing when Night Light is off, was never set up, or its
 * stored state is not in the known layout. Blocks for NL_GAP_MS.
 */
static void nightlight_reapply(void) {
    HKEY key; BYTE cur[NL_MAX]; DWORD n=sizeof(cur),type=0; NightLight s;
    LSTATUS e=RegOpenKeyExW(HKEY_CURRENT_USER,NL_KEY,0,KEY_QUERY_VALUE|KEY_SET_VALUE,&key);
    if (e) {
        if (e==ERROR_FILE_NOT_FOUND || e==ERROR_PATH_NOT_FOUND) LOG(L"night light: state key is missing\n");
        else LOGW(L"night light: cannot open state key (error %ld)\n",e);
        return;
    }
    e=RegQueryValueExW(key,L"Data",NULL,&type,cur,&n);
    if (e==ERROR_FILE_NOT_FOUND) LOG(L"night light: state value is missing\n");
    else if (e) LOGW(L"night light: cannot read state value (error %ld)\n",e);
    else if (type!=REG_BINARY || !nl_parse(cur,n,&s)) LOGW(L"night light: stored state not recognised; left alone\n");
    else if (!s.on) LOG(L"night light: switch is off (source=%ls); left alone\n",s.manual?L"manual":L"schedule");
    else {
        // Logged before the first write: if this process dies between the two, Night Light
        // stays off, and the line without its "re-applied" partner says why.
        LOG(L"night light: switching off and on again after the DWM replacement (source=%ls)\n",s.manual?L"manual":L"schedule");
        if ((e=nl_write(key,&s,0))!=0) LOGW(L"night light: not switched off (error %ld); left alone\n",e);
        else {
            Sleep(NL_GAP_MS);
            nl_finish_reapply(key,&s);
        }
    }
    RegCloseKey(key);
}
/** This session's DWM has just been replaced: re-apply Night Light once the new one has settled. */
static void nightlight_schedule(void) {
    g_nl_due=GetTickCount64()+NL_SETTLE_MS;
    LOG(L"night light: recovery check scheduled in %u ms\n",(unsigned)NL_SETTLE_MS);
}

static void update_session_remote(int remote) {
    if (g_nl_due && g_remote && !remote) nightlight_schedule(); // let the returning console settle
    g_remote=remote;
}

static void nightlight_tick(ULONGLONG now) {
    if (!g_nl_due || now<g_nl_due) return;
    if (cfg.observe_only) { g_nl_due=0; return; }
    if (g_remote || session_remote()) return; // keep the request across RDP, even with the same DWM
    g_nl_due=0;
    nightlight_reapply(); // reads the current switch, which may have changed while away
}

static int restart_original(void) {
    DWORD old=find_dwm(0);
    HANDLE h=old?OpenProcess(PROCESS_TERMINATE|SYNCHRONIZE,FALSE,old):NULL;
    if (!h) return 0;
    LOG(L"restarting DWM for original shaders (screen will blink)...\n");
    if (!desktop_ready()) { CloseHandle(h); return RESTART_DEFERRED; }
    int ok=TerminateProcess(h,0) && WaitForSingleObject(h,5000)==WAIT_OBJECT_0;
    CloseHandle(h);
    if (!ok) return 0;
    ULONGLONG until=GetTickCount64()+15000;
    while (!find_dwm(old) && GetTickCount64()<until) Sleep(10);
    return find_dwm(old)!=0;
}
static void do_action(int patch) {
    InterlockedExchange(&g_early,0);
    AcquireSRWLockExclusive(&g_plan_lock);
    inspect();
    if (!plan_file_unchanged() || g_pending || g_actual==ACT_UNREADABLE ||
        (patch && g_actual==ACT_PATCHED) || (!patch && g_actual==ACT_ORIGINAL)) {
        if ((patch && g_actual==ACT_PATCHED) || (!patch && g_actual==ACT_ORIGINAL)) g_user_request=0;
        ReleaseSRWLockExclusive(&g_plan_lock); set_capture(); return;
    }
    // A kill attempt consumes its slot BEFORE touching DWM, survives process/task restart.
    if (!budget_record_kill()) { ReleaseSRWLockExclusive(&g_plan_lock); set_capture(); return; }
    DWORD np=0;
    int ok=patch?restart_and_patch(g_plan,&np):restart_original();
    if (ok==RESTART_DEFERRED) {
        // No termination, shell refresh, failure count or lost manual request.
        --g_kill_n; budget_save();
        ReleaseSRWLockExclusive(&g_plan_lock); set_capture(); return;
    }
    g_user_request=0;
    InterlockedExchange(&g_rebind,1);
    ReleaseSRWLockExclusive(&g_plan_lock);
    wcscpy_s(g_last_action,80,patch?L"restart_patch":L"restart_original"); stamp(g_action_time,40);
    log_line(ok?LOG_INFO:LOG_ERROR,L"action %ls result=%d kills_in_window=%d\n",g_last_action,ok,g_kill_n);
    if (find_dwm(g_pid)) nightlight_schedule(); // g_pid is the DWM inspected above; another one means it was replaced
    refresh_shell(cfg.refresh_wallpaper,cfg.restart_searchhost,cfg.restart_nvidia_overlay);
    g_next_status=GetTickCount64()+5000;
    if (ok) { g_failures=0; g_restore_request=0; g_error[0]=0; }
    else fail_action();
    if (g_plan_ok) { AcquireSRWLockExclusive(&g_plan_lock); inspect(); ReleaseSRWLockExclusive(&g_plan_lock); }
    SetEvent(g_tracker_ctl);
    set_capture();
}
static void reconcile(void) {
    budget_prune();
    if (g_hold_until && wall_s()>=g_hold_until) { g_hold_until=0; budget_save(); LOG(L"HOLD expired\n"); }
    refresh_state();
    if (!g_plan_ok || g_config_bad || g_fail_stop || GetTickCount64()<g_next_status) return;
    if (g_paused && !g_restore_request) return;
    int patch=g_paused?0:g_desired;
    int needs=patch?(g_actual==ACT_ORIGINAL || g_actual==ACT_OTHER):
                    (g_actual==ACT_PATCHED || (g_restore_request && g_actual==ACT_OTHER));
    if (!needs) { if (!patch && g_actual==ACT_ORIGINAL) g_restore_request=0; g_user_request=0; return; }
    if (kill_gate()) {
        // gate's fresh inspection can discover another writer already satisfied the goal.
        if ((patch && g_actual==ACT_PATCHED) || (!patch && g_actual==ACT_ORIGINAL)) { g_user_request=0; return; }
        if (g_paused) LOG(L"off transition: gated restore before remaining PAUSED\n");
        do_action(patch);
    }
    refresh_state();
}
static void topology_event(const wchar_t *event) {
    g_topology_tick=GetTickCount64(); LOG(L"E3/E4 topology/power/session %ls\n",event);
}
static const wchar_t *session_event_name(WPARAM event) {
    static const wchar_t *const names[]={L"?",L"CONSOLE_CONNECT",L"CONSOLE_DISCONNECT",L"REMOTE_CONNECT",
        L"REMOTE_DISCONNECT",L"SESSION_LOGON",L"SESSION_LOGOFF",L"SESSION_LOCK",L"SESSION_UNLOCK",L"SESSION_REMOTE_CONTROL"};
    return event<sizeof(names)/sizeof(names[0]) ? names[event] : L"?";
}
/**
 * React to a WTS session notification: open the topology debounce window and disarm early
 * capture immediately instead of at the next 2 s poll. Events that mean the session is, or
 * is about to be, away from the console set REMOTE outright; the others ask Windows.
 * @param event - WTS_* session change code.
 * @param session - session id the notification is about (logged only).
 */
static void session_event(WPARAM event,LPARAM session) {
    LOG(L"E3 session event=%llu (%ls) session=%lld\n",(ULONGLONG)event,session_event_name(event),(LONGLONG)session);
    topology_event(L"session");
    update_session_remote(event==WTS_CONSOLE_DISCONNECT || event==WTS_REMOTE_CONNECT ||
                          event==WTS_REMOTE_DISCONNECT || session_remote());
    set_capture();
}
static LRESULT CALLBACK event_proc(HWND w,UINT msg,WPARAM wp,LPARAM lp) {
    switch (msg) {
    case WM_DISPLAYCHANGE: topology_event(L"display"); return 0;
    case WM_SETTINGCHANGE: topology_event(L"setting"); return 0;
    case WM_WTSSESSION_CHANGE: session_event(wp,lp); return 0;
    case WM_POWERBROADCAST:
        LOG(L"E4 power event=%llu\n",(ULONGLONG)wp); topology_event(L"power"); return TRUE;
    case WM_TRACK: {
        TrackResult *v=(TrackResult *)lp;
        log_line(v->captured && !v->ok ? LOG_ERROR : LOG_INFO,
            L"E1 DWM exit old=%lu new=%lu capture=%d result=%d elapsed=%llu ms\n",
            v->old_pid,v->new_pid,v->captured,v->ok,v->elapsed);
        if (g_verified_pid==v->old_pid) g_verified_pid=0; // a later process can reuse this PID
        g_pid=v->new_pid;
        if (v->captured) {
            wcscpy_s(g_last_action,80,v->ok?L"early_patch":L"early_failed"); stamp(g_action_time,40);
            if (v->ok) {
                LOG(L"re-patched pid %lu (early, +%llu ms)\n",v->new_pid,v->elapsed);
                g_failures=0;
                // Capture also succeeds for bytes already in place. Only inspect() verifies
                // the current PID, its loaded image identity and the bytes against the current plan.
                if (g_plan_ok) {
                    AcquireSRWLockExclusive(&g_plan_lock); inspect(); ReleaseSRWLockExclusive(&g_plan_lock);
                } else g_actual=ACT_UNREADABLE;
            }
            else fail_action();
        }
        free(v); g_next_status=GetTickCount64()+5000;
        nightlight_schedule();
        return 0;
    }
    case WM_QUERYENDSESSION: return TRUE;
    case WM_ENDSESSION:
        if (!wp) return 0; // the session end was cancelled
        // Windows may end this process as soon as the handler returns, before the normal
        // exit path can log anything: record the end and publish the final state here.
        LOG(L"E8 session ending (%ls); no DWM operation\n",((ULONGLONG)lp&ENDSESSION_LOGOFF)?L"logoff":L"shutdown or restart");
        InterlockedExchange(&g_early,0); InterlockedExchange(&g_quitting,1);
        transition(L"STOPPED",L"session_end"); state_write(1);
        if (g_exit) SetEvent(g_exit);
        PostQuitMessage(0); return 0;
    case WM_CLOSE:
        InterlockedExchange(&g_early,0); InterlockedExchange(&g_quitting,1);
        if (g_exit) SetEvent(g_exit);
        PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(w,msg,wp,lp);
}
static int file_signature(WIN32_FILE_ATTRIBUTE_DATA *d) {
    wchar_t path[MAX_PATH]; disk_path(path);
    memset(d,0,sizeof(*d)); return GetFileAttributesExW(path,GetFileExInfoStandard,d);
}
// ------------------------------------------------------------------ broker channel
//
// The supervisor is the only process that touches DWM. The tray front end, which also runs
// elevated, is its console and reaches it through this named pipe.
//
// The pipe's security descriptor lets this user and LocalSystem connect and keeps the
// network out. The verbs are a whitelist and take no arguments, so nothing a client sends
// can name a file, a process or a setting.
//
// Wire format: one request, one response, each a 4-byte
// little-endian length followed by that many bytes of UTF-8 JSON.
//   request    {"op":"status"} | {"op":"on"} | {"op":"off"}
//   response   {"ok":true,"state":{ ...state.json... }} | {"ok":true} | {"ok":false,"error":"..."}
// "on"/"off" do exactly what `dwmgamma-auto.exe on|off` does: set or clear paused.flag and
// signal the controller, which then acts through every gate. They return once the request
// is recorded, not once DWM has changed; poll "status" for the outcome.
#include <sddl.h>
#ifdef UNIT_TEST
#define BROKER_PIPE L"\\\\.\\pipe\\HdrGamma22.Broker.unit"
#else
#define BROKER_PIPE L"\\\\.\\pipe\\HdrGamma22.Broker"
#endif
#define BROKER_MAX_REQUEST 256      // bytes; a legitimate request is under 20
#define BROKER_MAX_REPLY 20000
#define BROKER_IO_TIMEOUT_MS 5000   // a client gets this long for the whole exchange
enum { BROKER_OP_INVALID, BROKER_OP_STATUS, BROKER_OP_ON, BROKER_OP_OFF };

/** @returns the requested operation, or BROKER_OP_INVALID for anything but {"op":"<verb>"}. */
static int broker_parse(const char *text, size_t len) {
    JObject o;
    if (len == 0 || len > BROKER_MAX_REQUEST || json_parse(text, len, &o) != 1) return BROKER_OP_INVALID;
    if (o.n != 1 || strcmp(o.f[0].key, "op") || o.f[0].kind != 1) return BROKER_OP_INVALID;
    if (!strcmp(o.f[0].value, "status")) return BROKER_OP_STATUS;
    if (!strcmp(o.f[0].value, "on")) return BROKER_OP_ON;
    if (!strcmp(o.f[0].value, "off")) return BROKER_OP_OFF;
    return BROKER_OP_INVALID;
}
static int broker_set_enabled(int on) {
    wchar_t flag[MAX_PATH]; full_path(flag, L"paused.flag");
    if (on) { if (!DeleteFileW(flag) && GetLastError() != ERROR_FILE_NOT_FOUND) return 0; }
    else if (!atomic_write(L"paused.flag", "Paused by user. Use dwmgamma-auto on to resume.\n")) return 0;
    return SetEvent(g_ctl) != 0;
}
/**
 * Carry out one request and build its reply. Runs on the channel thread, so it stays away
 * from the controller's in-memory state: status is the published state.json, and on/off go
 * through the same flag file and control event an external client would use.
 * @returns the reply length in bytes.
 */
static size_t broker_respond(int op, char *out, size_t cap) {
    if (op == BROKER_OP_STATUS) {
        wchar_t path[MAX_PATH]; full_path(path, L"state.json");
        DWORD n = 0; BYTE *state = NULL;
        // The file is replaced atomically; a read can lose the race once in a while.
        for (int tries = 0; tries < 5 && !state; tries++) if (!(state = read_file(path, &n))) Sleep(20);
        if (!state || n == 0 || (size_t)n + 32 > cap) {
            free(state);
            return (size_t)snprintf(out, cap, "{\"ok\":false,\"error\":\"state unavailable\"}");
        }
        size_t k = (size_t)snprintf(out, cap, "{\"ok\":true,\"state\":");
        memcpy(out + k, state, n); k += n; out[k++] = '}';
        free(state);
        return k;
    }
    if (op == BROKER_OP_ON || op == BROKER_OP_OFF) {
        int ok = broker_set_enabled(op == BROKER_OP_ON);
        log_line(ok ? LOG_INFO : LOG_ERROR, L"E6 broker request %ls: %ls\n",
                 op == BROKER_OP_ON ? L"on" : L"off", ok ? L"recorded" : L"could not be recorded");
        return (size_t)snprintf(out, cap, ok ? "{\"ok\":true}" : "{\"ok\":false,\"error\":\"could not record the request\"}");
    }
    return (size_t)snprintf(out, cap, "{\"ok\":false,\"error\":\"unknown request\"}");
}
/**
 * Read or write exactly n bytes on the overlapped pipe, giving up at `deadline` (tick count)
 * or when the supervisor is exiting. A silent or stalled client therefore cannot hold the
 * channel for longer than BROKER_IO_TIMEOUT_MS.
 * @returns 1 when all n bytes were transferred.
 */
static int broker_io(HANDLE pipe, HANDLE evt, void *buf, DWORD n, int write, ULONGLONG deadline) {
    BYTE *p = buf; DWORD done = 0;
    while (done < n) {
        OVERLAPPED ov = {0}; ov.hEvent = evt; ResetEvent(evt);
        DWORD got = 0;
        BOOL ok = write ? WriteFile(pipe, p + done, n - done, NULL, &ov) : ReadFile(pipe, p + done, n - done, NULL, &ov);
        if (!ok) {
            if (GetLastError() != ERROR_IO_PENDING) return 0;
            ULONGLONG now = GetTickCount64();
            HANDLE waits[2] = { g_exit, evt };
            DWORD r = now >= deadline ? WAIT_TIMEOUT : WaitForMultipleObjects(2, waits, FALSE, (DWORD)(deadline - now));
            if (r != WAIT_OBJECT_0 + 1) {
                CancelIoEx(pipe, &ov); GetOverlappedResult(pipe, &ov, &got, TRUE);
                return 0;
            }
        }
        if (!GetOverlappedResult(pipe, &ov, &got, FALSE) || got == 0) return 0;
        done += got;
    }
    return 1;
}
static DWORD WINAPI broker_thread(void *arg) {
    HANDLE pipe = arg;
    HANDLE evt = CreateEventW(NULL, TRUE, FALSE, NULL);
    if (!evt) return 1;
    static char reply[BROKER_MAX_REPLY];
    while (WaitForSingleObject(g_exit, 0) != WAIT_OBJECT_0) {
        OVERLAPPED ov = {0}; ov.hEvent = evt; ResetEvent(evt);
        DWORD unused;
        if (!ConnectNamedPipe(pipe, &ov)) {
            DWORD e = GetLastError();
            if (e == ERROR_IO_PENDING) {
                HANDLE waits[2] = { g_exit, evt };
                if (WaitForMultipleObjects(2, waits, FALSE, INFINITE) != WAIT_OBJECT_0 + 1) {
                    CancelIoEx(pipe, &ov); GetOverlappedResult(pipe, &ov, &unused, TRUE);
                    break;
                }
                if (!GetOverlappedResult(pipe, &ov, &unused, FALSE)) { DisconnectNamedPipe(pipe); continue; }
            } else if (e != ERROR_PIPE_CONNECTED) { DisconnectNamedPipe(pipe); Sleep(200); continue; }
        }
        ULONGLONG deadline = GetTickCount64() + BROKER_IO_TIMEOUT_MS;
        DWORD len = 0; char request[BROKER_MAX_REQUEST + 1];
        if (broker_io(pipe, evt, &len, 4, 0, deadline) && len >= 1 && len <= BROKER_MAX_REQUEST &&
            broker_io(pipe, evt, request, len, 0, deadline)) {
            request[len] = 0;
            DWORD n = (DWORD)broker_respond(broker_parse(request, len), reply, sizeof(reply));
            if (broker_io(pipe, evt, &n, 4, 1, deadline) && broker_io(pipe, evt, reply, n, 1, deadline)) {
                // Disconnecting discards unread data: wait (briefly) for the client to close first.
                char sink; broker_io(pipe, evt, &sink, 1, 0, GetTickCount64() + 2000);
            }
        }
        DisconnectNamedPipe(pipe);
    }
    CloseHandle(evt);
    return 0;
}
/** @returns the listening pipe, or INVALID_HANDLE_VALUE (GetLastError says why). */
static HANDLE broker_listen(void) {
    HANDLE token, pipe = INVALID_HANDLE_VALUE;
    BYTE info[256]; DWORD n = 0, err = 0;
    wchar_t *sid = NULL, sddl[256];
    PSECURITY_DESCRIPTOR sd = NULL;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return INVALID_HANDLE_VALUE;
    if (GetTokenInformation(token, TokenUser, info, sizeof(info), &n) &&
        ConvertSidToStringSidW(((TOKEN_USER *)info)->User.Sid, &sid)) {
        // Deny the network first, then allow LocalSystem (everything) and this user (read/write).
        swprintf(sddl, 256, L"D:(D;;GA;;;NU)(A;;GA;;;SY)(A;;GRGW;;;%ls)", sid);
        if (ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, &sd, NULL)) {
            SECURITY_ATTRIBUTES sa = { sizeof(sa), sd, FALSE };
            // One instance, and it must be the first: a squatter on the name makes this fail
            // rather than letting two servers answer.
            pipe = CreateNamedPipeW(BROKER_PIPE,
                PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | FILE_FLAG_FIRST_PIPE_INSTANCE,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                1, BROKER_MAX_REPLY, 512, 0, &sa);
            err = GetLastError();
            LocalFree(sd);
        } else err = GetLastError();
        LocalFree(sid);
    } else err = GetLastError();
    CloseHandle(token);
    SetLastError(err);
    return pipe;
}

static int elevated(void) {
    HANDLE t; TOKEN_ELEVATION e={0}; DWORD n;
    if (!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&t)) return 0;
    int ok=GetTokenInformation(t,TokenElevation,&e,sizeof(e),&n) && e.TokenIsElevated;
    CloseHandle(t); return ok;
}
static int auto_run(int argc,wchar_t **argv) {
    // Check before creating the public singleton mutex: a non-admin run must not hold it
    // while showing a fatal error dialog.
    if (!elevated()) {
        wchar_t logdir[MAX_PATH]; full_path(logdir,L"logs"); CreateDirectoryW(logdir,NULL);
        g_file_log=1;
        LOGE(L"not_admin: elevated token required (session %lu)\n",g_session);
        fatal_notice(L"Administrator privileges required. Start the dwmgamma-auto task with highest privileges. See the broker logs for details.");
        return 1;
    }
    HANDLE mutex=CreateMutexW(NULL,FALSE,L"Global\\dwmgamma_auto");
    DWORD err=GetLastError();
    if (!mutex) return 1;
    if (err==ERROR_ALREADY_EXISTS) { CloseHandle(mutex); return 0; }
    wchar_t logdir[MAX_PATH]; full_path(logdir,L"logs"); CreateDirectoryW(logdir,NULL);
    g_file_log=1; stamp(g_started,40);
    LOG(L"starting dwmgamma-auto %ls session=%lu pid=%lu\n",APP_VERSION,g_session,GetCurrentProcessId());
    if (!enable_debug_privilege()) {
        LOGE(L"not_admin: SeDebugPrivilege not granted\n");
        // A fatal permission error must not hold the singleton mutex while the
        // (blocking) warning dialog waits to be dismissed.
        CloseHandle(mutex);
        fatal_notice(L"Administrator privileges required. Start the dwmgamma-auto task with highest privileges. See the broker logs for details.");
        return 1;
    }
    // An invalid config no longer ends the process (which left DWM unguarded with no
    // notice): stay resident in BLOCKED_CONFIG, touch nothing, reload when the file is fixed.
    config_defaults();
    config_signature(&g_cfg_loaded); g_cfg_seen=g_cfg_loaded;
    if (!load_config(argc,argv)) {
        g_config_bad=1; LOGE(L"config.json invalid: BLOCKED_CONFIG until fixed\n"); config_invalid(0);
    }
    LOG(L"config gamma=%.3f brightness=%.3f policy=%ls observe=%d dll_override=%ls\n",
        cfg.gamma,cfg.brightness,cfg.restore?L"restore":L"keep",cfg.observe_only,g_dll[0]?g_dll:L"(system)");
    g_start_tick=g_topology_tick=g_hdr_tick=GetTickCount64();
    budget_load();
    g_logon_s=session_logon_s();
    LOG(L"budget: %d restart(s) in the window, %d since this logon%ls\n",g_kill_n,kills_this_logon(),
        g_logon_s?L"":L" (logon time unknown: all counted as this logon)");
    g_plan=calloc(1,sizeof(*g_plan)); if (!g_plan) return 1;
    g_paused=flag_exists();
    g_restore_request=g_paused;
    rebuild_plan();
    g_ctl=CreateEventW(NULL,TRUE,FALSE,L"Global\\dwmgamma_auto_ctl");
    g_tracker_ctl=CreateEventW(NULL,FALSE,FALSE,NULL);
    g_exit=CreateEventW(NULL,TRUE,FALSE,L"Global\\dwmgamma_auto_exit");
    if (!g_ctl || !g_tracker_ctl || !g_exit) { LOGE(L"event creation failed\n"); return 1; }
    WNDCLASSW wc={0}; wc.lpfnWndProc=event_proc; wc.hInstance=GetModuleHandleW(NULL); wc.lpszClassName=L"dwmgamma-auto.EventWindow";
    if (!RegisterClassW(&wc)) return 1;
    g_window=CreateWindowExW(0,wc.lpszClassName,L"dwmgamma-auto",WS_OVERLAPPED,0,0,0,0,NULL,NULL,wc.hInstance,NULL);
    if (!g_window) return 1;
    if (!WTSRegisterSessionNotification(g_window,NOTIFY_FOR_THIS_SESSION)) LOGW(L"WTS notification registration failed\n");
    // GUID_CONSOLE_DISPLAY_STATE, explicitly defined for SDK compatibility.
    const GUID display_guid={0x6fe69556,0x704a,0x47a0,{0x8f,0x24,0xc2,0x8d,0x93,0x6f,0xda,0x47}};
    HPOWERNOTIFY power=RegisterPowerSettingNotification(g_window,&display_guid,DEVICE_NOTIFY_WINDOW_HANDLE);
    g_hdr=hdr_query(); if (cfg.restore && g_hdr.state>=0) g_desired=g_hdr.state==1;
    LOG(L"E2 hdr %ls (activeColorMode %d) paths=%d\n",g_hdr.state==1?L"ON":g_hdr.state==0?L"OFF":L"UNKNOWN",g_hdr.mode,g_hdr.paths);
    g_remote=session_remote();
    if (g_plan_ok) {
        inspect();
        if (g_actual==ACT_PATCHED) LOG(L"adopted pid %lu (no restart)\n",g_pid);
    } else { g_pid=find_dwm(0); g_actual=ACT_UNREADABLE; }
    refresh_state(); state_write(1);
    HANDLE tracker=CreateThread(NULL,0,track_thread,NULL,0,NULL);
    if (!tracker) { LOGE(L"tracker creation failed; refusing unattended operation\n"); return 1; }
    SetThreadPriority(tracker,THREAD_PRIORITY_HIGHEST);
    // The front end's way in. Without it the supervisor still works; only the tray is cut off.
    HANDLE broker_pipe=broker_listen(), broker=NULL;
    if (broker_pipe==INVALID_HANDLE_VALUE) LOGW(L"broker channel unavailable (error %lu): the tray cannot reach this supervisor\n",GetLastError());
    else if (!(broker=CreateThread(NULL,0,broker_thread,broker_pipe,0,NULL))) LOGW(L"broker channel thread could not start\n");
    else LOG(L"broker channel listening on %ls\n",BROKER_PIPE);
    WIN32_FILE_ATTRIBUTE_DATA sig; file_signature(&sig);
    ULONGLONG poll=0,heartbeat=0,diskcheck=GetTickCount64(),retry=GetTickCount64(),published=0,hb_logged=0;
    wchar_t last_hb[200]=L"";
    while (!g_quitting) {
        HANDLE main_waits[2]={g_exit,g_ctl};
        DWORD r=MsgWaitForMultipleObjectsEx(2,main_waits,1000,QS_ALLINPUT,MWMO_INPUTAVAILABLE);
        if (r==WAIT_OBJECT_0) {
            InterlockedExchange(&g_quitting,1); break;
        }
        if (r==WAIT_OBJECT_0+1) {
            ResetEvent(g_ctl);
            InterlockedExchange(&g_early,0);
            AcquireSRWLockExclusive(&g_plan_lock); ReleaseSRWLockExclusive(&g_plan_lock);
            reload_config(argc,argv,L"control");
            g_paused=flag_exists(); g_restore_request=g_paused;
            if (g_fail_stop || g_failures) LOG(L"failure stop/counter cleared by control\n");
            g_fail_stop=0; g_failures=0; g_user_request=1;
            if (g_hold_until) { g_hold_until=0; budget_save(); LOG(L"HOLD cleared by user control (sliding window still applies)\n"); }
            LOG(L"E6 control %ls\n",g_paused?L"off (persistent)":L"on");
            rebuild_plan();
            if (cfg.restore) { if (g_hdr.state>=0) g_desired=g_hdr.state==1; } else g_desired=1;
            g_next_status=0;
        }
        MSG m;
        while (PeekMessageW(&m,NULL,0,0,PM_REMOVE)) {
            if (m.message==WM_QUIT) { InterlockedExchange(&g_quitting,1); break; }
            TranslateMessage(&m); DispatchMessageW(&m);
        }
        if (g_quitting) break;
        ULONGLONG now=GetTickCount64();
        if (now-poll>=(ULONGLONG)cfg.poll_hdr_s*1000) {
            poll=now; HDRInfo h=hdr_query();
            if (h.state!=g_hdr.state || h.mode!=g_hdr.mode || h.paths!=g_hdr.paths || h.available!=g_hdr.available) {
                LOG(L"E2 hdr %ls (activeColorMode %d) paths=%d available=%d\n",
                    h.state==1?L"ON":h.state==0?L"OFF":L"UNKNOWN",h.mode,h.paths,h.available);
                g_hdr_tick=now;
                if (h.paths!=g_hdr.paths || h.available!=g_hdr.available) g_topology_tick=now;
                if (h.state==1) g_verify_hdr=1;
                g_hdr=h; g_next_status=0;
            }
            if (cfg.restore && h.state>=0) g_desired=h.state==1;
            update_session_remote(session_remote());
            // config.json edits apply by themselves. Require the file to be unchanged for one
            // whole poll first, so a half-saved file from an editor is not reported as broken.
            WIN32_FILE_ATTRIBUTE_DATA cs; config_signature(&cs);
            if (!same_signature(&cs,&g_cfg_seen)) g_cfg_seen=cs;
            else if (!same_signature(&cs,&g_cfg_loaded)) {
                LOG(L"E6 config.json changed\n");
                InterlockedExchange(&g_early,0);
                AcquireSRWLockExclusive(&g_plan_lock); ReleaseSRWLockExclusive(&g_plan_lock);
                if (reload_config(argc,argv,L"file")) {
                    rebuild_plan();
                    if (cfg.restore) { if (g_hdr.state>=0) g_desired=g_hdr.state==1; } else g_desired=1;
                    g_next_status=0;
                }
            }
        }
        if (now-diskcheck>=60000) {
            diskcheck=now; WIN32_FILE_ATTRIBUTE_DATA next; file_signature(&next);
            if (next.nFileSizeHigh!=sig.nFileSizeHigh || next.nFileSizeLow!=sig.nFileSizeLow ||
                CompareFileTime(&next.ftLastWriteTime,&sig.ftLastWriteTime)) {
                sig=next; LOG(L"E5 dwmcore file changed\n"); rebuild_plan(); g_next_status=0;
            }
        }
        if (!g_plan_ok && now-retry>=1800000) { retry=now; rebuild_plan(); }
        if (g_plan_ok && now>=g_next_status) {
            AcquireSRWLockExclusive(&g_plan_lock); inspect(); ReleaseSRWLockExclusive(&g_plan_lock);
            g_next_status=now+5000;
            if (g_verify_hdr && now-g_hdr_tick>=(ULONGLONG)cfg.debounce_hdr_s*1000) {
                // Reports what was found; only PATCHED means the correction is in effect.
                log_line(g_actual==ACT_PATCHED?LOG_INFO:LOG_WARN,L"HDR on: DWM is %ls\n",actual_name(g_actual));
                g_verify_hdr=0;
            }
            // Status cooldown is for inspections, not the immediately following decision.
            g_next_status=0; reconcile(); if (!g_next_status) g_next_status=now+5000;
        } else refresh_state();
        if (now-heartbeat>=(ULONGLONG)cfg.heartbeat_s*1000) {
            // Log on change, otherwise hourly: a quiet log keeps weeks of real events in 1 MiB.
            heartbeat=now; wchar_t hb[200];
            swprintf(hb,200,L"state=%ls actual=%ls desired=%ls pid=%lu kills=%d",
                g_state,actual_name(g_actual),g_desired?L"PATCHED":L"ORIGINAL",g_pid,g_kill_n);
            if (wcscmp(hb,last_hb) || !hb_logged || now-hb_logged>=3600000) {
                LOG(L"E7 heartbeat %ls\n",hb); wcscpy_s(last_hb,200,hb); hb_logged=now;
            }
        }
        if (now-published>=2000) { state_write(0); published=now; }
        nightlight_tick(GetTickCount64()); // last because re-applying blocks for NL_GAP_MS
    }
    InterlockedExchange(&g_early,0); InterlockedExchange(&g_quitting,1); SetEvent(g_exit);
    DWORD joined=WaitForSingleObject(tracker,30000);
    emergency_resume(L"shutdown", 0);
    if (joined!=WAIT_OBJECT_0) { LOGE(L"tracker shutdown timeout\n"); return 1; }
    // Leave a truthful file behind: a stale ACTIVE/PATCHED would outlive the supervisor.
    if (wcscmp(g_state,L"STOPPED")) transition(L"STOPPED",L"exit");
    state_write(1);
    CloseHandle(tracker);
    // The channel thread watches g_exit; it must be gone before that event is closed below.
    if (broker && WaitForSingleObject(broker,15000)!=WAIT_OBJECT_0) { LOGE(L"broker channel shutdown timeout\n"); return 1; }
    if (broker) CloseHandle(broker);
    if (broker_pipe!=INVALID_HANDLE_VALUE) CloseHandle(broker_pipe);
    if (power) UnregisterPowerSettingNotification(power);
    WTSUnRegisterSessionNotification(g_window); DestroyWindow(g_window);
    CloseHandle(g_ctl); CloseHandle(g_tracker_ctl); CloseHandle(g_exit);
    free(g_plan); CloseHandle(mutex);
    LOG(L"E8 normal exit (no DWM operation)\n"); return 0;
}

static void status_dialog(int config_ok) {
    DWORD len=0; wchar_t path[MAX_PATH]; full_path(path,L"state.json");
    BYTE *data=read_file(path,&len);
    wchar_t saved[6000]=L"(state.json not found)";
    if (data && len<16000) {
        char *b=malloc((size_t)len+1);
        if (b) { memcpy(b,data,len); b[len]=0; wide_utf8(saved,6000,b); free(b); }
    }
    free(data);
    HDRInfo hdr=hdr_query(); DWORD pid=find_dwm(0);
    Plan *pl=calloc(1,sizeof(*pl)); int actual=ACT_UNREADABLE;
    if (pl && build_plan(pl,(float)cfg.gamma,(float)cfg.brightness,0)) {
        HANDLE h=OpenProcess(PROCESS_VM_READ|PROCESS_QUERY_INFORMATION,FALSE,pid);
        actual=plan_status(h,module_base(pid),pl); if (h) CloseHandle(h);
    }
    free(pl);
    wchar_t msg[7600]; swprintf(msg,7600,L"%lsLive: pid=%lu actual=%ls HDR=%ls active_color_mode=%d\n"
        L"Last broker report (check updated_at for freshness):\n%ls",
        config_ok?L"":L"Warning: invalid config.json. Using gamma 2.2 and brightness 1.0 for this check.\n",
        pid,actual_name(actual),hdr.state==1?L"ON":hdr.state==0?L"OFF":L"UNKNOWN",hdr.mode,saved);
#ifdef AUTO_GUI
    MessageBoxW(NULL,msg,L"Desktop broker status",MB_OK|MB_ICONINFORMATION);
#else
    LOG(L"%ls\n",msg);
#endif
}
static void launch_box(const wchar_t *msg,int warn) {
#ifdef AUTO_GUI
    MessageBoxW(NULL,msg,L"HDR Gamma 2.2",MB_OK|MB_TOPMOST|MB_SETFOREGROUND|(warn?MB_ICONWARNING:MB_ICONINFORMATION));
#else
    (void)warn; LOG(L"%ls\n",msg);
#endif
}
static int run_task(void) {
    wchar_t exe[MAX_PATH]; GetSystemDirectoryW(exe,MAX_PATH); wcscat_s(exe,MAX_PATH,L"\\schtasks.exe");
    SHELLEXECUTEINFOW s={sizeof(s)}; s.fMask=SEE_MASK_NOCLOSEPROCESS; s.lpFile=exe;
    s.lpParameters=L"/run /tn dwmgamma-auto"; s.nShow=SW_HIDE;
    if (!ShellExecuteExW(&s)) return 0;
    DWORD code=1;
    if (WaitForSingleObject(s.hProcess,10000)==WAIT_OBJECT_0) GetExitCodeProcess(s.hProcess,&code);
    CloseHandle(s.hProcess); return code==0;
}
static const char *jfield(const JObject *o,const char *key) {
    for (int i=0;i<o->n;i++) if (!strcmp(o->f[i].key,key)) return o->f[i].value;
    return "?";
}
// Minutes until a slot frees up in the persisted sliding window (0 = a restart is allowed now).
static int budget_wait_minutes(void) {
    JObject o; if (json_read(L"budget.json",&o)!=1) return 0;
    ULONGLONG now=wall_s(),window=(ULONGLONG)cfg.kill_window_min*60,oldest=0; int n=0;
    for (int i=0;i<o.n;i++) {
        if (o.f[i].key[0]!='k') continue;
        ULONGLONG t=_strtoui64(o.f[i].value,NULL,10);
        if (!t || t>now || now-t>=window) continue;
        n++; if (!oldest || t<oldest) oldest=t;
    }
    return n<cfg.max_kills_per_window ? 0 : (int)((oldest+window-now+59)/60);
}
// The tray's "start the desktop back end". Not running -> start the gated task and stay
// silent on success (the tray shows the result). Already running -> say so, with the live
// state. Also means "I want it on": clears a persistent off and a failure stop.
static int launch_command(void) {
    wchar_t flag[MAX_PATH]; full_path(flag,L"paused.flag");
    int resumed=DeleteFileW(flag);
    if (!resumed && GetLastError()!=ERROR_FILE_NOT_FOUND) {
        launch_box(L"Could not remove paused.flag. Check write permissions in the broker folder.",1); return 1;
    }
    HANDLE ctl=OpenEventW(EVENT_MODIFY_STATE,FALSE,L"Global\\dwmgamma_auto_ctl");
    if (ctl) {
        JObject o; wchar_t st[64]=L"?",ac[64]=L"?",hdr[64]=L"?";
        if (json_read(L"state.json",&o)==1) {
            wide_utf8(st,64,jfield(&o,"state")); wide_utf8(ac,64,jfield(&o,"actual")); wide_utf8(hdr,64,jfield(&o,"hdr_state"));
        }
        int blocked=!wcscmp(st,L"BLOCKED_FAILED");
        int ok=SetEvent(ctl); CloseHandle(ctl);
        // A pending apply may have to wait for the 10-minute restart window; say how long.
        wchar_t wait[160]=L"";
        int mins=wcscmp(ac,L"PATCHED") ? budget_wait_minutes() : 0;
        if (mins>0) swprintf(wait,160,L"\nThe %d-minute limit of %d restarts has been reached. Retrying automatically in about %d minutes.",
                             cfg.kill_window_min,cfg.max_kills_per_window,mins);
        wchar_t msg[900];
        swprintf(msg,900,L"HDR Gamma 2.2 is already running.\n\nStatus: %ls · %ls · HDR %ls%ls%ls",
            st,ac,hdr,resumed?L"\nDesktop correction resumed.":blocked?L"\nFailure stop cleared. Retrying.":L"",wait);
        launch_box(msg,!ok); return ok?0:1;
    }
    if (!run_task()) {
        launch_box(L"The \\dwmgamma-auto task is missing or disabled.\nRun install.ps1 from an administrator PowerShell window.",1);
        return 1;
    }
    for (int i=0;i<150;i++) {        // up to 15 s for the controller to come up
        Sleep(100);
        HANDLE e=OpenEventW(SYNCHRONIZE,FALSE,L"Global\\dwmgamma_auto_ctl");
        if (e) { CloseHandle(e); return 0; }  // started: silent, no news is good news
    }
    launch_box(L"The task started but the broker did not respond. See logs\\dwmgamma-auto.log.",1);
    return 1;
}
static int auto_entry(int argc,wchar_t **argv) {
    const wchar_t *cmd=argc>1?argv[1]:L"run";
    if (wcscmp(cmd,L"run") && wcscmp(cmd,L"on") && wcscmp(cmd,L"off") && wcscmp(cmd,L"launch") &&
        wcscmp(cmd,L"status") && wcscmp(cmd,L"probe") && wcscmp(cmd,L"quit")) return 2;
    if (!elevated() && wcscmp(cmd,L"run") && wcscmp(cmd,L"probe")) {
        wchar_t exe[MAX_PATH]; GetModuleFileNameW(NULL,exe,MAX_PATH);
        SHELLEXECUTEINFOW s={sizeof(s)}; s.lpVerb=L"runas"; s.lpFile=exe; s.lpParameters=cmd; s.nShow=SW_HIDE;
        return ShellExecuteExW(&s)?0:1;
    }
    HMODULE nt=GetModuleHandleW(L"ntdll.dll");
    pNtSuspend=(NtProc_t)GetProcAddress(nt,"NtSuspendProcess");
    pNtResume=(NtProc_t)GetProcAddress(nt,"NtResumeProcess");
    if (!pNtSuspend || !pNtResume) return 1;
    if (!install_safety_net()) return 1;
    // All paths/config resolve against the executable, regardless of shortcut working dir.
    if (!SetCurrentDirectoryW(g_root)) return 1;
    if (!wcscmp(cmd,L"run")) return auto_run(argc,argv);
    if (!wcscmp(cmd,L"quit")) {
        HANDLE e=OpenEventW(EVENT_MODIFY_STATE,FALSE,L"Global\\dwmgamma_auto_exit");
        if (!e) return GetLastError()==ERROR_FILE_NOT_FOUND?0:1;
        int ok=SetEvent(e); CloseHandle(e); return ok?0:1;
    }
    // on/off only toggle paused.flag and signal the controller; they must keep working
    // even when config.json is broken. status reports the problem instead of failing.
    config_defaults();
    int config_ok=load_config(argc,argv);
    if (!wcscmp(cmd,L"probe")) {
        HDRInfo h=hdr_query(); QUERY_USER_NOTIFICATION_STATE q=0;
        HRESULT hr=SHQueryUserNotificationState(&q);
        FullscreenScan scan; const wchar_t *blocker=fullscreen_blocker(&scan);
        LOG(L"desktop unlocked=%d default_input=%d\n",console_unlocked(),default_input_desktop());
        // Preserve the conservative fullscreen=1 value for uncertain scans, too.
        LOG(L"probe session=%lu console=%lu remote=%d elevated=%d hdr_state=%ls active_color_mode=%d paths=%d available=%d user_state=%d fullscreen=%d hr=0x%08lx ignored_overlays=%u blocker=%ls\n",
            g_session,WTSGetActiveConsoleSessionId(),session_remote(),elevated(),
            h.state==1?L"ON":h.state==0?L"OFF":L"UNKNOWN",h.mode,h.paths,h.available,q,blocker!=NULL,(DWORD)hr,scan.ignored_overlays,blocker?blocker:L"clear");
        return 0;
    }
    if (!enable_debug_privilege()) return 1;
    if (!wcscmp(cmd,L"status")) { status_dialog(config_ok); return 0; }
    if (!wcscmp(cmd,L"launch")) return launch_command();
    wchar_t flag[MAX_PATH]; full_path(flag,L"paused.flag");
    if (!wcscmp(cmd,L"off")) {
        if (!atomic_write(L"paused.flag","Paused by user. Use dwmgamma-auto on to resume.\n")) return 1;
    } else if (!DeleteFileW(flag) && GetLastError()!=ERROR_FILE_NOT_FOUND) return 1;
    HANDLE ctl=OpenEventW(EVENT_MODIFY_STATE,FALSE,L"Global\\dwmgamma_auto_ctl");
    if (ctl) { int ok=SetEvent(ctl); CloseHandle(ctl); return ok?0:1; }
    // Even standalone off uses the SAME gated controller. Never bypass safety with raw restore.
    // Start the registered task; its initial paused state requests one gated restore.
    return run_task()?0:1;
}
