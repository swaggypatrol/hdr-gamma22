// Read-only restart guard. The foreground window need not be on the game's display.
#include <dwmapi.h>

typedef struct {
    RECT monitors[32];
    unsigned count, ignored_overlays;
    HWND foreground;
    wchar_t reason[128];
} FullscreenScan;

static BOOL CALLBACK collect_monitor(HMONITOR monitor,HDC dc,LPRECT bounds,LPARAM data) {
    (void)monitor; (void)dc;
    FullscreenScan *s=(FullscreenScan *)data;
    if (s->count>=ARRAYSIZE(s->monitors)) return FALSE;
    s->monitors[s->count++]=*bounds;
    return TRUE;
}

static int covered_monitor(const FullscreenScan *s,RECT client) {
    // Full monitor bounds, not the work area. Also handles negative origins and spanning.
    for (unsigned i=0;i<s->count;i++) {
        RECT m=s->monitors[i];
        if (client.left<=m.left && client.top<=m.top &&
            client.right>=m.right && client.bottom>=m.bottom) return (int)i;
    }
    return -1;
}

static int desktop_class(const wchar_t *cls) {
    return !wcscmp(cls,L"Progman") || !wcscmp(cls,L"WorkerW") ||
           !wcscmp(cls,L"Shell_TrayWnd") || !wcscmp(cls,L"Shell_SecondaryTrayWnd");
}

static int is_overlay(const wchar_t *exe,const wchar_t *cls,DWORD ex) {
    // The NVIDIA CEF widget is layered but does not always have WS_EX_TRANSPARENT.
    // Neither a CEF class nor a layered/topmost style alone identifies an overlay.
    if (!_wcsicmp(exe,L"NVIDIA Overlay.exe") && !wcscmp(cls,L"CEF-OSC-WIDGET")) return 1;
    const DWORD passive=WS_EX_NOACTIVATE|WS_EX_TOOLWINDOW|WS_EX_TRANSPARENT|WS_EX_LAYERED;
    return (ex&passive)==passive;
}

static void record_fullscreen(FullscreenScan *s,HWND w,int index,const wchar_t *exe,
                              const wchar_t *cls,DWORD ex,DWORD pid) {
    if (is_overlay(exe,cls,ex)) { s->ignored_overlays++; return; }
    if (s->reason[0] && w!=s->foreground) return;
    RECT m=s->monitors[index];
    swprintf(s->reason,ARRAYSIZE(s->reason),L"%ls_fullscreen exe=%.48ls pid=%lu origin=%ld,%ld",
             w==s->foreground?L"foreground":L"background",exe,pid,m.left,m.top);
}

static BOOL CALLBACK inspect_window(HWND w,LPARAM data) {
    FullscreenScan *s=(FullscreenScan *)data;
    if (!IsWindowVisible(w) || IsIconic(w)) return TRUE;
    wchar_t cls[128]={0};
    GetClassNameW(w,cls,ARRAYSIZE(cls));
    if (desktop_class(cls)) return TRUE;
    RECT r;
    POINT a={0,0},b={0,0};
    int known=GetClientRect(w,&r);
    if (known) {
        b.x=r.right; b.y=r.bottom;
        known=ClientToScreen(w,&a) && ClientToScreen(w,&b);
    }
    if (!known) {
        if (w==s->foreground) wcscpy_s(s->reason,128,L"foreground_unreadable");
        return TRUE;
    }
    RECT screen={min(a.x,b.x),min(a.y,b.y),max(a.x,b.x),max(a.y,b.y)};
    int index=covered_monitor(s,screen);
    if (index<0) return TRUE;
    DWORD cloaked=0;
    if (SUCCEEDED(DwmGetWindowAttribute(w,DWMWA_CLOAKED,&cloaked,sizeof(cloaked))) && cloaked)
        return TRUE;
    DWORD pid=0;
    GetWindowThreadProcessId(w,&pid);
    wchar_t path[1024]; DWORD len=ARRAYSIZE(path);
    const wchar_t *exe=L"unknown";
    HANDLE process=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,pid);
    if (process) {
        if (QueryFullProcessImageNameW(process,0,path,&len)) {
            const wchar_t *slash=wcsrchr(path,L'\\');
            if (slash) exe=slash+1;
        }
        CloseHandle(process);
    }
    record_fullscreen(s,w,index,exe,cls,(DWORD)GetWindowLongPtrW(w,GWL_EXSTYLE),pid);
    return TRUE;
}

static const wchar_t *fullscreen_blocker(FullscreenScan *s) {
    *s=(FullscreenScan){0};
    s->foreground=GetForegroundWindow();
    if (!s->foreground) return L"no_foreground_window";
    if (!EnumDisplayMonitors(NULL,NULL,collect_monitor,(LPARAM)s) || !s->count)
        return L"monitor_enumeration_failed";
    if (!EnumWindows(inspect_window,(LPARAM)s)) return L"window_enumeration_failed";
    if (s->reason[0]) return s->reason;
    if (GetForegroundWindow()!=s->foreground) return L"foreground_changed";
    return NULL;
}
