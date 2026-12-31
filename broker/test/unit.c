// A separate test executable, never installed as the controller.
#define UNIT_TEST   // enables g_test_remote, the stand-in for Windows' "is this session remote"
#define wmain original_wmain
#include "../src/dwmgamma.c"
#undef wmain
#include <assert.h>
static void test_config(void) {
    wchar_t *args[]={L"unit",L"run"};
    assert(load_config(2,args));
    assert(cfg.gamma==2.2 && cfg.max_kills_per_window==3 && cfg.restore==0);
    assert(cfg.refresh_wallpaper && cfg.restart_searchhost && cfg.restart_nvidia_overlay);
    assert(config_field("restart_nvidia_overlay","false",2));
    assert(cfg.refresh_wallpaper && cfg.restart_searchhost && !cfg.restart_nvidia_overlay);
    assert(config_field("restart_searchhost","false",2));
    assert(cfg.refresh_wallpaper && !cfg.restart_searchhost && !cfg.restart_nvidia_overlay);
    assert(config_field("refresh_wallpaper","false",2));
    assert(!cfg.refresh_wallpaper && !cfg.restart_searchhost && !cfg.restart_nvidia_overlay);
    assert(!config_field("refresh_wallpaper","true",1));
    assert(!config_field("restart_searchhost","1",3));
    assert(!config_field("restart_nvidia_overlay","off",2));
    assert(load_config(2,args));
    assert(!config_field("max_kills_per_window","4",3));
    assert(!config_field("kill_window_min","1",3));
    assert(!config_field("gamma","NaN",3));
    assert(!config_field("policy","unsafe",1));
    assert(!config_field("any_mode","true",2));   // the option no longer exists
    assert(atomic_write(L"parser-case.json","{\"a\":1,\"a\":2}"));
    JObject o; assert(json_read(L"parser-case.json",&o)==-1);
    assert(atomic_write(L"parser-case.json","{\"a\":1} garbage"));
    assert(json_read(L"parser-case.json",&o)==-1);
    assert(atomic_write(L"parser-case.json","{\"a\":\"x\\\\y\",\"b\":true}"));
    assert(json_read(L"parser-case.json",&o)==1 && o.n==2 && !strcmp(o.f[0].value,"x\\y"));
    puts("PASS config bounds, duplicate-key/trailing-data rejection, string escapes");
}
static void test_restart_desktop(void) {
    // Simulate a lock between the initial gate and the final check, including
    // upgraded installations that retained the old allow_when_locked=true.
    assert(config_field("allow_when_locked","true",2));
    assert(!config_field("allow_when_locked","true",1));
    WTSINFOEXW info={0}; info.Level=1;
    WTSINFOEX_LEVEL1_W *s=&info.Data.WTSInfoExLevel1;
    s->SessionId=7; s->SessionState=WTSActive; s->SessionFlags=WTS_SESSIONSTATE_UNLOCK;
    assert(unlocked_session(&info,sizeof(info),7));
    assert(!unlocked_session(&info,sizeof(info),8));
    assert(!unlocked_session(NULL,0,7));
    assert(!unlocked_session(&info,sizeof(info)-1,7));
    info.Level=2; assert(!unlocked_session(&info,sizeof(info),7)); info.Level=1;
    s->SessionState=WTSDisconnected; assert(!unlocked_session(&info,sizeof(info),7));
    s->SessionState=WTSActive; s->SessionFlags=WTS_SESSIONSTATE_LOCK;
    assert(!unlocked_session(&info,sizeof(info),7));
    s->SessionFlags=WTS_SESSIONSTATE_UNKNOWN;
    assert(!unlocked_session(&info,sizeof(info),7));
    assert(!restart_user_state(S_OK,QUNS_NOT_PRESENT));
    assert(!restart_user_state(S_OK,QUNS_BUSY));
    assert(!restart_user_state(S_OK,QUNS_RUNNING_D3D_FULL_SCREEN));
    assert(!restart_user_state(E_FAIL,QUNS_ACCEPTS_NOTIFICATIONS));
    assert(restart_user_state(S_OK,QUNS_ACCEPTS_NOTIFICATIONS));
    puts("PASS locked, absent, unknown, disconnected and legacy override restart guards");
}
static void test_fullscreen_scan(void) {
    HWND browser=(HWND)(UINT_PTR)1,game=(HWND)(UINT_PTR)2,overlay=(HWND)(UINT_PTR)3;
    FullscreenScan s={.monitors={{0,0,3840,2160},{-3440,0,0,1440}},.count=2,.foreground=browser};
    assert(covered_monitor(&s,(RECT){-2420,22,-489,1365})==-1);
    assert(covered_monitor(&s,(RECT){0,0,3840,2064})==-1); // maximized work area
    assert(covered_monitor(&s,(RECT){-3440,0,0,1440})==1);
    assert(covered_monitor(&s,(RECT){-3500,-20,800,1530})==1);
    int main_screen=covered_monitor(&s,(RECT){0,0,3840,2160});
    assert(main_screen==0);
    assert(desktop_class(L"WorkerW") && desktop_class(L"Shell_SecondaryTrayWnd"));
    assert(!is_overlay(L"game.exe",L"CEF-OSC-WIDGET",WS_EX_TOPMOST|WS_EX_LAYERED));
    assert(!is_overlay(L"NVIDIA Overlay.exe",L"Other",0));
    assert(is_overlay(L"hud.exe",L"HUD",WS_EX_TRANSPARENT|WS_EX_NOACTIVATE|WS_EX_LAYERED|WS_EX_TOOLWINDOW));
    record_fullscreen(&s,overlay,0,L"NVIDIA Overlay.exe",L"CEF-OSC-WIDGET",0x8080080,22);
    assert(!s.reason[0] && s.ignored_overlays==1);
    record_fullscreen(&s,game,main_screen,L"game.exe",L"Game",WS_EX_TOPMOST,42);
    assert(wcsstr(s.reason,L"background_fullscreen exe=game.exe pid=42"));
    record_fullscreen(&s,overlay,0,L"NVIDIA Overlay.exe",L"CEF-OSC-WIDGET",0x8080080,22);
    assert(wcsstr(s.reason,L"background_fullscreen") && s.ignored_overlays==2);
    record_fullscreen(&s,browser,1,L"video.exe",L"Video",0,55);
    assert(wcsstr(s.reason,L"foreground_fullscreen exe=video.exe") && wcsstr(s.reason,L"-3440,0"));
    puts("PASS fullscreen: unfocused game, NVIDIA overlay, dual-monitor bounds, foreground priority");
}
static void test_states(void) {
    g_plan_ok=1; g_desired=1; g_paused=0; g_pending=0; g_remote=0;
    file_signature(&g_plan_signature);
    cfg.observe_only=0; g_hold_until=0;
    refresh_state(); assert(!wcscmp(g_state,L"ACTIVE") && g_early);
    g_hold_until=wall_s()+600;
    refresh_state(); assert(!wcscmp(g_state,L"HOLD") && g_early);
    assert(!kill_gate() && !wcscmp(g_deferred,L"hold"));
    g_remote=1;
    refresh_state(); assert(!wcscmp(g_state,L"REMOTE") && !g_early);
    g_remote=0; g_pending=1;
    refresh_state(); assert(!wcscmp(g_state,L"BLOCKED_PENDING_REBOOT") && g_early);
    assert(!kill_gate() && !wcscmp(g_deferred,L"pending_reboot"));
    g_paused=1;
    refresh_state(); assert(!wcscmp(g_state,L"PAUSED") && !g_early);
    g_plan_ok=0;
    refresh_state(); assert(!wcscmp(g_state,L"BLOCKED_UNSUPPORTED") && !g_early);
    assert(!kill_gate() && !wcscmp(g_deferred,L"unsupported"));
    puts("PASS state/capture decision table; BLOCKED/HOLD gate refuses kills");
}
static void test_budget(void) {
    cfg.kill_window_min=10; cfg.max_kills_per_window=3;
    g_plan_ok=1; g_pending=0; g_remote=0; g_paused=0; g_hold_until=0; g_budget_bad=0;
    g_kill_n=3; g_kills[0]=wall_s()-601; g_kills[1]=wall_s()-300; g_kills[2]=wall_s();
    budget_prune(); assert(g_kill_n==2);
    assert(budget_save()); g_kill_n=0; budget_load(); assert(g_kill_n==2);
    g_kills[g_kill_n++]=wall_s();
    // Don't create an interactive warning box during tests.
    g_notified=~0u;
    assert(!kill_gate() && !wcscmp(g_deferred,L"kill_budget"));
    assert(g_hold_until>wall_s());
    ULONGLONG until=g_hold_until; g_hold_until=0; g_kill_n=0;
    budget_load(); assert(g_hold_until==until && g_kill_n==3);
    puts("PASS sliding budget, HOLD, crash/restart persistence (no DWM access)");
}
static void test_config_rollback(void) {
    wchar_t *args[]={L"unit",L"run"}; wchar_t path[MAX_PATH]; full_path(path,L"config.json");
    config_defaults(); assert(load_config(2,args) && cfg.gamma==2.2);
    assert(atomic_write(L"config.json","{\"gamma\":2.4,\"hold_min\":45,\"restart_nvidia_overlay\":false}"));
    assert(load_config(2,args) && cfg.gamma==2.4 && cfg.hold_min==45);
    assert(!cfg.restart_nvidia_overlay && cfg.refresh_wallpaper && cfg.restart_searchhost);
    assert(atomic_write(L"config.json","{\"restart_nvidia_overlay\":true,\"restart_searchhost\":\"false\"}"));
    assert(!load_config(2,args) && !cfg.restart_nvidia_overlay && cfg.restart_searchhost);
    // A broken edit must leave every previous value in force, not defaults and not a mix.
    assert(atomic_write(L"config.json","{\"gamma\":2.6,\"hold_min\":45,}"));
    assert(!load_config(2,args) && cfg.gamma==2.4 && cfg.hold_min==45);
    assert(atomic_write(L"config.json","{\"gamma\":2.6,\"max_kills_per_window\":9}"));
    assert(!load_config(2,args) && cfg.gamma==2.4 && cfg.max_kills_per_window==3);
    assert(DeleteFileW(path));
    assert(load_config(2,args) && cfg.gamma==2.2);
    puts("PASS invalid config is transactional: previous settings kept intact");
}
static void test_fail_stop(void) {
    g_notified=~0u; g_plan=calloc(1,sizeof(*g_plan)); assert(g_plan);
    g_failures=0; g_fail_stop=0; g_hold_until=0; g_budget_bad=0; g_kill_n=0; g_config_bad=0;
    g_paused=0; g_pending=0; g_remote=0; cfg.observe_only=0; g_desired=1;
    fail_action(); assert(!g_fail_stop && !g_hold_until);
    fail_action(); assert(!g_fail_stop && g_hold_until>wall_s());
    g_hold_until=0;
    fail_action(); assert(g_fail_stop);
    g_plan_ok=1; refresh_state();
    assert(!wcscmp(g_state,L"BLOCKED_FAILED") && !g_early);
    assert(!kill_gate() && !wcscmp(g_deferred,L"repeated_failures"));
    g_fail_stop=0; g_config_bad=1; refresh_state();
    assert(!wcscmp(g_state,L"BLOCKED_CONFIG") && !g_early);
    assert(!kill_gate() && !wcscmp(g_deferred,L"config_invalid"));
    g_config_bad=0; free(g_plan); g_plan=NULL;
    puts("PASS 3 consecutive failures hard-stop; BLOCKED_CONFIG/FAILED refuse capture and kills");
}
static void test_user_wait(void) {
    g_notified=~0u; cfg.kill_window_min=10; cfg.max_kills_per_window=3; cfg.observe_only=0;
    g_plan_ok=1; g_pending=0; g_remote=0; g_paused=0; g_hold_until=0; g_budget_bad=0; g_fail_stop=0; g_config_bad=0;
    file_signature(&g_plan_signature);
    ULONGLONG now=wall_s();
    g_kill_n=3; g_kills[0]=now-120; g_kills[1]=now-60; g_kills[2]=now;
    assert(budget_save() && budget_wait_minutes()==8);
    g_user_request=1;   // explicit on/off/launch: wait for the window, never HOLD
    assert(!kill_gate() && !wcscmp(g_deferred,L"kill_budget_user_wait") && g_hold_until==0);
    g_user_request=0;   // automatic: the breaker still trips
    assert(!kill_gate() && !wcscmp(g_deferred,L"kill_budget") && g_hold_until>now);
    g_hold_until=0; g_kill_n=0; assert(budget_save() && budget_wait_minutes()==0);
    puts("PASS user request waits for the sliding window (8 min) without HOLD; automatic still HOLDs");
}
static void test_remote_capture(void) {
    g_plan_ok=1; g_desired=1; g_paused=0; g_pending=0; g_fail_stop=0; g_config_bad=0; g_hold_until=0;
    cfg.observe_only=0; InterlockedExchange(&g_quitting,0);
    g_test_remote=0; g_remote=0; refresh_state();
    assert(!wcscmp(g_state,L"ACTIVE") && g_early && capture_permitted());
    // A remote connection disarms capture at once, without waiting for the 2 s poll.
    session_event(WTS_REMOTE_CONNECT,1);
    assert(g_remote && !g_early && !capture_permitted());
    // Leaving the console does too, even while Windows still answers "not remote".
    g_remote=0; set_capture(); assert(g_early);
    session_event(WTS_CONSOLE_DISCONNECT,1); assert(g_remote && !g_early);
    g_remote=0; set_capture(); assert(g_early);
    session_event(WTS_REMOTE_DISCONNECT,1); assert(g_remote && !g_early);
    // Back on the console, capture is re-armed only when Windows agrees.
    g_test_remote=1; session_event(WTS_CONSOLE_CONNECT,1); assert(g_remote && !g_early);
    g_test_remote=0; session_event(WTS_CONSOLE_CONNECT,1); assert(!g_remote && g_early && capture_permitted());
    // Locking the console session changes nothing.
    session_event(WTS_SESSION_LOCK,1); assert(!g_remote && g_early);
    // The tracker's last look is live: still armed, but Windows now says remote.
    g_test_remote=1; assert(g_early && !capture_permitted());
    g_test_remote=0; assert(capture_permitted());
    assert(!wcscmp(session_event_name(WTS_SESSION_LOGOFF),L"SESSION_LOGOFF") && !wcscmp(session_event_name(99),L"?"));
    g_test_remote=-1;
    puts("PASS session events disarm/re-arm early capture; tracker's final gate checks remote live");
}
static void test_prior_logon_budget(void) {
    g_notified=~0u; cfg.kill_window_min=10; cfg.max_kills_per_window=3; cfg.observe_only=0;
    g_plan_ok=1; g_pending=0; g_remote=0; g_paused=0; g_hold_until=0; g_budget_bad=0; g_fail_stop=0; g_config_bad=0;
    g_user_request=0; file_signature(&g_plan_signature);
    ULONGLONG now=wall_s();
    // Two restarts belong to an earlier logon and one to this one: the hard window is full,
    // so no restart is allowed, but nothing here is a storm: wait, no HOLD.
    g_kill_n=3; g_kills[0]=now-200; g_kills[1]=now-120; g_kills[2]=now-10; g_logon_s=now-60;
    assert(kills_this_logon()==1);
    assert(!kill_gate() && !wcscmp(g_deferred,L"kill_budget_prior_logon_wait") && g_hold_until==0);
    // All three in this logon: the breaker trips exactly as before.
    g_logon_s=now-300; assert(kills_this_logon()==3);
    assert(!kill_gate() && !wcscmp(g_deferred,L"kill_budget") && g_hold_until>now);
    // Unknown logon time counts every restart as ours.
    g_hold_until=0; g_logon_s=0; assert(kills_this_logon()==3);
    assert(!kill_gate() && !wcscmp(g_deferred,L"kill_budget") && g_hold_until>now);
    g_hold_until=0; g_kill_n=0; g_logon_s=0; assert(budget_save());
    puts("PASS restarts from an earlier logon fill the hard window without tripping HOLD; own storm still does");
}
static void test_capture_identity(void) {
    // Deliver a successful capture report whose process is no longer available. The
    // reserved session ID ensures the identity inspection cannot open a real DWM.
    DWORD session=g_session;
    g_session=0xffffffffu; g_plan_ok=1; g_verified_pid=41; g_actual=ACT_PATCHED;
    TrackResult *event=calloc(1,sizeof(*event)); assert(event);
    event->old_pid=41; event->new_pid=42; event->captured=1; event->ok=1;
    event_proc(NULL,WM_TRACK,0,(LPARAM)event);
    assert(!g_pid && !g_verified_pid && g_actual==ACT_UNREADABLE);
    assert(!g_failures && g_next_status>GetTickCount64());
    g_pid=42;
    record_image_status(ACT_PATCHED,0);
    assert(g_pending && g_actual==ACT_PATCHED && !g_verified_pid);
    record_image_status(ACT_PATCHED,-1);
    assert(!g_pending && g_actual==ACT_UNREADABLE && !g_verified_pid);
    record_image_status(ACT_ORIGINAL,1);
    assert(!g_pending && g_actual==ACT_ORIGINAL && !g_verified_pid);
    record_image_status(ACT_PATCHED,1);
    assert(!g_pending && g_actual==ACT_PATCHED && g_verified_pid==42);
    g_session=session; g_nl_due=0; g_pid=0; g_verified_pid=0;
    puts("PASS early capture rechecks the current PID; only patched bytes with a matching identity verify it");
}
static void test_state_publish(void) {
    g_plan_ok=0; wcscpy_s(g_state,48,L"ACTIVE"); wcscpy_s(g_reason,80,L"supervising");
    assert(state_write(1));      // forced
    assert(!state_write(0));     // unchanged: skipped
    wcscpy_s(g_state,48,L"REMOTE");
    assert(state_write(0));      // content changed
    assert(!state_write(0));
    JObject o; assert(json_read(L"state.json",&o)==1);
    assert(!strcmp(jfield(&o,"state"),"REMOTE") && !strcmp(jfield(&o,"version"),APP_VERSION_A));
    assert(strlen(jfield(&o,"updated_at"))==19);
    puts("PASS state.json is rewritten on change or when forced, skipped while unchanged");
}
static void test_broker_parse(void) {
#define OP(s) broker_parse(s, strlen(s))
    assert(OP("{\"op\":\"status\"}")==BROKER_OP_STATUS && OP("{\"op\":\"on\"}")==BROKER_OP_ON && OP("{\"op\":\"off\"}")==BROKER_OP_OFF);
    assert(OP(" { \"op\" : \"off\" } ")==BROKER_OP_OFF);
    // The whitelist is closed: no other verb, no extra field, no non-string, nothing after the object.
    assert(OP("{\"op\":\"quit\"}")==BROKER_OP_INVALID && OP("{\"op\":\"OFF\"}")==BROKER_OP_INVALID);
    assert(OP("{\"op\":\"off\",\"path\":\"x\"}")==BROKER_OP_INVALID);
    assert(OP("{\"op\":true}")==BROKER_OP_INVALID && OP("{\"op\":1}")==BROKER_OP_INVALID);
    assert(OP("{\"Op\":\"off\"}")==BROKER_OP_INVALID && OP("{}")==BROKER_OP_INVALID && OP("")==BROKER_OP_INVALID);
    assert(OP("{\"op\":\"off\"} x")==BROKER_OP_INVALID && OP("off")==BROKER_OP_INVALID);
    assert(broker_parse("{\"op\":\"on\"}\0{\"op\":\"off\"}", 24)==BROKER_OP_INVALID);   // embedded NUL
    char big[BROKER_MAX_REQUEST+40]; memset(big,' ',sizeof(big)); memcpy(big,"{\"op\":\"on\"}",11); big[sizeof(big)-1]=0;
    assert(broker_parse(big, sizeof(big)-1)==BROKER_OP_INVALID);                         // over the size limit
#undef OP
    puts("PASS broker requests: only {\"op\":\"status|on|off\"} is accepted");
}
/** One exchange over the real pipe. @returns reply length, 0 when the server hung up without replying. */
static DWORD broker_call(const void *request, DWORD len, DWORD announced, char *reply, DWORD cap) {
    HANDLE h=INVALID_HANDLE_VALUE;
    for (int i=0;i<50 && h==INVALID_HANDLE_VALUE;i++) {
        h=CreateFileW(BROKER_PIPE,GENERIC_READ|GENERIC_WRITE,0,NULL,OPEN_EXISTING,0,NULL);
        if (h==INVALID_HANDLE_VALUE) { assert(GetLastError()==ERROR_PIPE_BUSY); WaitNamedPipeW(BROKER_PIPE,200); }
    }
    assert(h!=INVALID_HANDLE_VALUE);
    DWORD n=0,wr=0,rd=0,got=0;
    assert(WriteFile(h,&announced,4,&wr,NULL) && wr==4);
    if (len) WriteFile(h,request,len,&wr,NULL);
    if (ReadFile(h,&n,4,&rd,NULL) && rd==4 && n<cap) {
        while (got<n && ReadFile(h,reply+got,n-got,&rd,NULL) && rd) got+=rd;
        assert(got==n);
    }
    reply[got]=0; CloseHandle(h);
    return got;
}
static void test_broker_channel(void) {
    wchar_t flag[MAX_PATH]; full_path(flag,L"paused.flag"); DeleteFileW(flag);
    g_exit=CreateEventW(NULL,TRUE,FALSE,NULL); g_ctl=CreateEventW(NULL,TRUE,FALSE,NULL); assert(g_exit && g_ctl);
    wcscpy_s(g_state,48,L"ACTIVE"); assert(state_write(1));
    HANDLE pipe=broker_listen(); assert(pipe!=INVALID_HANDLE_VALUE);
    assert(broker_listen()==INVALID_HANDLE_VALUE);          // a second server on the name is refused
    HANDLE thread=CreateThread(NULL,0,broker_thread,pipe,0,NULL); assert(thread);
    char reply[BROKER_MAX_REPLY]; const char *q;
    q="{\"op\":\"status\"}"; assert(broker_call(q,(DWORD)strlen(q),(DWORD)strlen(q),reply,sizeof(reply)));
    assert(!strncmp(reply,"{\"ok\":true,\"state\":{",20) && strstr(reply,"\"state\":\"ACTIVE\"") && strstr(reply,"\"version\":\"" APP_VERSION_A "\""));
    q="{\"op\":\"off\"}"; assert(broker_call(q,(DWORD)strlen(q),(DWORD)strlen(q),reply,sizeof(reply)));
    assert(!strcmp(reply,"{\"ok\":true}") && flag_exists() && WaitForSingleObject(g_ctl,0)==WAIT_OBJECT_0);
    ResetEvent(g_ctl);
    q="{\"op\":\"on\"}"; assert(broker_call(q,(DWORD)strlen(q),(DWORD)strlen(q),reply,sizeof(reply)));
    assert(!strcmp(reply,"{\"ok\":true}") && !flag_exists() && WaitForSingleObject(g_ctl,0)==WAIT_OBJECT_0);
    ResetEvent(g_ctl);
    q="{\"op\":\"format-c\"}"; assert(broker_call(q,(DWORD)strlen(q),(DWORD)strlen(q),reply,sizeof(reply)));
    assert(strstr(reply,"\"ok\":false") && !flag_exists() && WaitForSingleObject(g_ctl,0)==WAIT_TIMEOUT);
    // An absurd announced length is dropped without a reply, and the channel keeps serving.
    assert(broker_call(NULL,0,0x7fffffff,reply,sizeof(reply))==0);
    q="{\"op\":\"status\"}"; assert(broker_call(q,(DWORD)strlen(q),(DWORD)strlen(q),reply,sizeof(reply)));
    SetEvent(g_exit); assert(WaitForSingleObject(thread,5000)==WAIT_OBJECT_0);
    CloseHandle(thread); CloseHandle(pipe); CloseHandle(g_exit); CloseHandle(g_ctl); g_exit=g_ctl=NULL;
    puts("PASS broker channel over a real pipe: status, off, on, refusal, oversized request, clean stop");
}
static void test_disk_version(void) {
    // The label must be the fixed resource's version: the FileVersion string was the same
    // (10.0.26100.9278) for two different dwmcore builds.
    wchar_t path[MAX_PATH]; disk_path(path);
    DWORD z=GetFileVersionInfoSizeW(path,NULL); assert(z);
    BYTE *ver=malloc(z); assert(ver && GetFileVersionInfoW(path,0,z,ver));
    VS_FIXEDFILEINFO *v; UINT n; assert(VerQueryValueW(ver,L"\\",(LPVOID *)&v,&n) && n>=sizeof(*v));
    wchar_t want[80];
    swprintf(want,80,L"%u.%u.%u.%u",HIWORD(v->dwFileVersionMS),LOWORD(v->dwFileVersionMS),
        HIWORD(v->dwFileVersionLS),LOWORD(v->dwFileVersionLS));
    free(ver);
    disk_identity();
    assert(!wcscmp(g_version,want) && wcslen(g_sha)==64);
    puts("PASS dwmcore version label comes from the fixed version resource");
}
static void test_write_report(void) {
    // Runs against this process through its pseudo-handle: nothing is opened or suspended.
    HANDLE self=GetCurrentProcess();
    BYTE *mem=VirtualAlloc(NULL,8192,MEM_RESERVE,PAGE_NOACCESS); assert(mem);
    assert(VirtualAlloc(mem,4096,MEM_COMMIT,PAGE_READWRITE));          // second page stays unreadable
    static Plan pl; memset(&pl,0,sizeof(pl)); pl.n=2;
    pl.r[0].rva=16; pl.r[0].len=4; memcpy(pl.r[0].orig,"\1\2\3\4",4); memcpy(pl.r[0].repl,"\5\6\7\10",4);
    pl.r[1].rva=64; pl.r[1].len=2; memcpy(pl.r[1].orig,"\11\11",2); memcpy(pl.r[1].repl,"\7\7",2);
    memcpy(mem+16,pl.r[0].orig,4); memcpy(mem+64,pl.r[1].orig,2);
    WriteFailure why={L"readback",-1,0};
    // Not the process recorded as suspended (the watchdog resumed it): nothing is touched.
    g_susp_hp=NULL;
    assert(!write_ranges(self,mem,&pl,&why) && !wcscmp(why.step,L"watchdog") && why.range==0 && why.error==0);
    assert(!memcmp(mem+16,pl.r[0].orig,4));
    g_susp_hp=self;
    // The second range holds something unexpected: the report names the step and the range.
    mem[64]=0;
    assert(!write_ranges(self,mem,&pl,&why) && !wcscmp(why.step,L"compare") && why.range==1 && why.error==0);
    assert(!memcmp(mem+64,"\0\11",2));
    // The second range cannot be read at all: the Windows error code is reported with it.
    memcpy(mem+16,pl.r[0].orig,4); pl.r[1].rva=4096+64;
    assert(!write_ranges(self,mem,&pl,&why) && !wcscmp(why.step,L"read") && why.range==1 && why.error!=0);
    // Everything as expected: written, and the caller's default report is left alone.
    memcpy(mem+16,pl.r[0].orig,4); memcpy(mem+64,pl.r[1].orig,2); pl.r[1].rva=64;
    why=(WriteFailure){L"readback",-1,0};
    assert(write_ranges(self,mem,&pl,&why) && !wcscmp(why.step,L"readback") && why.range==-1);
    assert(!memcmp(mem+16,pl.r[0].repl,4) && !memcmp(mem+64,pl.r[1].repl,2));
    assert(ranges_match(self,mem,&pl,1)==1);
    g_susp_hp=NULL; VirtualFree(mem,0,MEM_RELEASE);
    // An unprotect failure (e.g., a read-only mapped view) records the step and MBI fields.
    HANDLE map=CreateFileMappingW(INVALID_HANDLE_VALUE,NULL,PAGE_READWRITE,0,4096,NULL); assert(map);
    BYTE *rw=MapViewOfFile(map,FILE_MAP_WRITE,0,0,4096); assert(rw);
    memcpy(rw+16,"\1\2\3\4",4); assert(UnmapViewOfFile(rw));
    BYTE *ro=MapViewOfFile(map,FILE_MAP_READ,0,0,4096); assert(ro);
    static Plan ro_pl; memset(&ro_pl,0,sizeof(ro_pl)); ro_pl.n=1;
    ro_pl.r[0].rva=16; ro_pl.r[0].len=4; memcpy(ro_pl.r[0].orig,"\1\2\3\4",4); memcpy(ro_pl.r[0].repl,"\5\6\7\10",4);
    g_susp_hp=self; why=(WriteFailure){L"readback",-1,0};
    assert(!write_ranges(self,ro,&ro_pl,&why) && !wcscmp(why.step,L"unprotect") && why.range==0);
    assert(why.error==ERROR_INVALID_PARAMETER && why.have_mbi==1);
    assert(why.mbi.Protect==PAGE_READONLY && why.mbi.AllocationProtect==PAGE_READONLY && why.mbi.Type==MEM_MAPPED);
    g_susp_hp=NULL; assert(UnmapViewOfFile(ro) && CloseHandle(map));
    puts("PASS a failed write reports its step, range and error code; a clean write reports nothing");
}
static HANDLE g_resumed;
static LONG NTAPI record_resume(HANDLE h) { g_resumed=h; return 0; }
static void test_watchdog(void) {
    // No process is involved: the handle is only a marker, and NtResumeProcess is replaced.
    HANDLE hp=(HANDLE)(ULONG_PTR)0x1234; pNtResume=record_resume;
    // The watchdog found a suspension over the limit; before it got the lock that one ended
    // and the next began. What it finds under the lock is fresh and must be left alone.
    g_susp_hp=hp; g_susp_since=GetTickCount64();
    emergency_resume(L"watchdog timeout",SUSPEND_LIMIT_MS+1);
    assert(g_susp_hp==hp && !g_resumed);
    g_susp_since=GetTickCount64()-SUSPEND_LIMIT_MS-1;
    emergency_resume(L"watchdog timeout",SUSPEND_LIMIT_MS+1);
    assert(!g_susp_hp && g_resumed==hp);
    // A crash or the shutdown path resumes whatever is suspended, however recently.
    g_resumed=NULL; g_susp_hp=hp; g_susp_since=GetTickCount64();
    emergency_resume(L"shutdown",0);
    assert(!g_susp_hp && g_resumed==hp);
    pNtResume=NULL;
    puts("PASS watchdog resumes only a suspension that is itself over the limit; crash and shutdown resume any");
}
static void test_whitelist_bom(void) {
    wchar_t path[MAX_PATH]; full_path(path,L"whitelist-case.txt");
    assert(atomic_write(L"whitelist-case.txt","\xef\xbb\xbf" "0123456789abcdef0123456789abcdef\n# a comment\n"));
    assert(load_whitelist(path) && g_external_count==1);
    assert(g_external_list[0][0]==0x01 && g_external_list[0][15]==0xef);
    g_external_count=-1; DeleteFileW(path);
    puts("PASS a whitelist file that starts with a UTF-8 BOM is read");
}
static void test_budget_write_failure(void) {
    // A directory in the place of the temporary file makes the write fail.
    wchar_t tmp[MAX_PATH]; full_path(tmp,L"budget.json.tmp");
    DeleteFileW(tmp); assert(CreateDirectoryW(tmp,NULL));
    g_budget_bad=0; g_hold_until=0; g_kill_n=0;
    assert(!budget_save());
    assert(!g_budget_bad);   // it used to be remembered, and no restart was allowed until the supervisor restarted
    assert(!budget_record_kill() && g_kill_n==0);
    assert(RemoveDirectoryW(tmp) && budget_record_kill() && g_kill_n==1);
    g_kill_n=0; assert(budget_save());
    puts("PASS a failed budget write is not remembered; the next write is tried again");
}
static void test_hold_not_shortened(void) {
    g_notified=~0u; g_plan=calloc(1,sizeof(*g_plan)); assert(g_plan);
    g_fail_stop=0; g_failures=1;                              // the next failure is the second in a row
    ULONGLONG longer=wall_s()+30*60; g_hold_until=longer;     // the 30-minute budget HOLD is already running
    fail_action(); assert(g_failures==2 && g_hold_until==longer);
    g_hold_until=0; g_failures=0; assert(budget_save());
    free(g_plan); g_plan=NULL;
    puts("PASS a second failure in a row does not cut a longer HOLD short");
}
static int log_count(const char *needle) {
    wchar_t path[MAX_PATH]; full_path(path,L"logs\\dwmgamma-auto.log");
    DWORD len=0; BYTE *data=read_file(path,&len); int n=0; size_t m=strlen(needle);
    for (DWORD i=0;data && i+m<=len;i++) if (!memcmp(data+i,needle,m)) n++;
    free(data); return n;
}
static void start_test_log(void) {
    wchar_t path[MAX_PATH]; full_path(path,L"logs"); CreateDirectoryW(path,NULL);
    full_path(path,L"logs\\dwmgamma-auto.log"); DeleteFileW(path);
    g_file_log=1;
}
static void test_candidates_listed_once(void) {
    // An unsupported file: the real dwmcore against a whitelist that matches nothing.
    g_notified=~0u; g_plan=calloc(1,sizeof(*g_plan)); assert(g_plan);
    start_test_log();
    memset(g_external_list,0,sizeof(g_external_list)); g_external_count=1;
    rebuild_plan();
    assert(!g_plan_ok && g_candidate_count>0 && log_count("[INFO] candidate ")==g_candidate_count);
    int listed=g_candidate_count;
    rebuild_plan(); rebuild_plan();   // what the 30-minute retry does for as long as the file is unsupported
    assert(!g_plan_ok && g_candidate_count==listed && log_count("[INFO] candidate ")==listed);
    g_file_log=0; g_external_count=-1;
    rebuild_plan(); assert(g_plan_ok);
    free(g_plan); g_plan=NULL;
    puts("PASS candidates of an unsupported dwmcore are listed in the log once, not at every retry");
}
static void test_night_light(void) {
    // The values Windows 26300.9974 wrote on 2026-11-18: switched on by the schedule, then
    // off and on again from Quick Settings.
    static const BYTE sched_on[]={0x43,0x42,0x01,0x00,0x0a,0x02,0x01,0x00,0x2a,0x06,0x94,0xc1,0xf8,0xd7,0x06,0x2a,0x2b,0x0e,0x12,
        0x43,0x42,0x01,0x00,0x10,0x00,0xc6,0x14,0xf4,0x8b,0xbc,0x9a,0x89,0xf5,0xdd,0xee,0x01,0x00,0x00,0x00,0x00};
    static const BYTE hand_off[]={0x43,0x42,0x01,0x00,0x0a,0x02,0x01,0x00,0x2a,0x06,0xad,0xf6,0xf9,0xd7,0x06,0x2a,0x2b,0x0e,0x13,
        0x43,0x42,0x01,0x00,0xd0,0x0a,0x02,0xc6,0x14,0x82,0x92,0xdf,0x9b,0xe9,0xfb,0xdd,0xee,0x01,0x00,0x00,0x00,0x00};
    static const BYTE hand_on[]={0x43,0x42,0x01,0x00,0x0a,0x02,0x01,0x00,0x2a,0x06,0xaf,0xf6,0xf9,0xd7,0x06,0x2a,0x2b,0x0e,0x15,
        0x43,0x42,0x01,0x00,0x10,0x00,0xd0,0x0a,0x02,0xc6,0x14,0x93,0xde,0xf3,0x9d,0xe9,0xfb,0xdd,0xee,0x01,0x00,0x00,0x00,0x00};
    NightLight a,b,c,x; BYTE out[NL_MAX],bad[NL_MAX+1];
    assert(nl_parse(sched_on,sizeof(sched_on),&a) && a.on && !a.manual && a.unix_s==1795039380ULL);
    assert(nl_parse(hand_off,sizeof(hand_off),&b) && !b.on && b.manual && b.unix_s==1795062573ULL);
    assert(nl_parse(hand_on,sizeof(hand_on),&c) && c.on && c.manual && c.unix_s==1795062575ULL);
    // Starting from the schedule's value, what gets written to switch off and then on is,
    // given the same two timestamps, byte for byte what Windows wrote for the manual toggle.
    nl_next(&a,0,b.unix_s,b.filetime);
    assert(nl_format(&a,out)==sizeof(hand_off) && !memcmp(out,hand_off,sizeof(hand_off)));
    nl_next(&a,1,c.unix_s,c.filetime);
    assert(nl_format(&a,out)==sizeof(hand_on) && !memcmp(out,hand_on,sizeof(hand_on)));
    // A clock that is not ahead of the stored value still yields a newer timestamp.
    nl_next(&a,0,c.unix_s,0); assert(a.unix_s==c.unix_s+1);
    nl_next(&a,1,1,0); assert(a.unix_s==c.unix_s+2);
    // Anything that is not exactly the known layout is refused.
    assert(!nl_parse(hand_on,sizeof(hand_on)-1,&x));                                             // truncated
    memcpy(bad,hand_on,sizeof(hand_on)); bad[sizeof(hand_on)]=0;
    assert(!nl_parse(bad,sizeof(hand_on)+1,&x));                                                 // one byte too many
    memcpy(bad,hand_on,sizeof(hand_on)); bad[18]++; assert(!nl_parse(bad,sizeof(hand_on),&x));   // wrong inner length
    memcpy(bad,hand_on,sizeof(hand_on)); bad[4]=0x0b; assert(!nl_parse(bad,sizeof(hand_on),&x)); // different header
    memset(bad,0x80,sizeof(bad));
    assert(!nl_parse(bad,0,&x) && !nl_parse(bad,NL_MAX,&x) && !nl_parse(bad,sizeof(bad),&x));
    memcpy(bad,hand_on,sizeof(hand_on)); bad[24]=2; assert(!nl_parse(bad,sizeof(hand_on),&x));   // the "on" field with another value

    // The registry path against a scratch key: "on" is switched off and on, the rest is left alone.
    HKEY k; DWORD n,type; ULONGLONG before=wall_s();
    start_test_log();
    assert(!RegCreateKeyExW(HKEY_CURRENT_USER,NL_KEY,0,NULL,0,KEY_ALL_ACCESS,NULL,&k,NULL));
    assert(!RegSetValueExW(k,L"Data",0,REG_BINARY,sched_on,sizeof(sched_on)));
    cfg.observe_only=0; g_remote=0; g_test_remote=1;
    g_nl_due=1; // the deadline expired while connected to RDP
    ULONGLONG due=g_nl_due;
    nightlight_tick(due); // Windows already reports RDP; the notification has not arrived.
    assert(g_nl_due==due);
    session_event(WTS_REMOTE_CONNECT,1);
    g_test_remote=0;
    nightlight_tick(due); // still gated by the session notification
    assert(g_nl_due==due);
    n=sizeof(out); assert(!RegQueryValueExW(k,L"Data",NULL,&type,out,&n));
    assert(n==sizeof(sched_on) && !memcmp(out,sched_on,n));

    ULONGLONG reconnect=GetTickCount64();
    session_event(WTS_CONSOLE_CONNECT,1);
    due=g_nl_due; assert(due>=reconnect+NL_SETTLE_MS);
    nightlight_tick(due-1); assert(g_nl_due==due);
    nightlight_tick(due); assert(!g_nl_due);
    assert(log_count("night light re-applied")==1);
    n=sizeof(out); assert(!RegQueryValueExW(k,L"Data",NULL,&type,out,&n) && type==REG_BINARY);
    assert(nl_parse(out,n,&x) && x.on && x.manual && x.unix_s>before);   // two writes, each newer than the last
    // An ordinary round trip with the same DWM cannot create another recovery.
    update_session_remote(1); update_session_remote(0);
    nightlight_tick(due+10000); assert(!g_nl_due);
    BYTE applied[NL_MAX]; DWORD applied_len=n;
    memcpy(applied,out,n);
    n=sizeof(out); assert(!RegQueryValueExW(k,L"Data",NULL,&type,out,&n));
    assert(n==applied_len && !memcmp(out,applied,n));

    // The user turns Night Light off while away. Polling sees the return even without WTS.
    g_test_remote=1; update_session_remote(1); nightlight_schedule();
    nightlight_tick(g_nl_due); assert(g_nl_due);
    assert(!RegSetValueExW(k,L"Data",0,REG_BINARY,hand_off,sizeof(hand_off)));
    g_test_remote=0; update_session_remote(0); assert(g_nl_due);
    nightlight_tick(g_nl_due); assert(!g_nl_due);
    assert(log_count("switch is off (source=manual)")==1);
    n=sizeof(out); assert(!RegQueryValueExW(k,L"Data",NULL,&type,out,&n) && n==sizeof(hand_off) && !memcmp(out,hand_off,n));

    // The schedule can also replace our off value during the 500 ms gap.
    NightLight our_off=b;
    assert(!nl_write(k,&our_off,0));
    NightLight scheduled_off=our_off;
    scheduled_off.manual=0; scheduled_off.unix_s+=2;
    BYTE newer[NL_MAX]; DWORD newer_len=nl_format(&scheduled_off,newer);
    assert(!RegSetValueExW(k,L"Data",0,REG_BINARY,newer,newer_len));
    nl_finish_reapply(k,&our_off);
    n=sizeof(out); assert(!RegQueryValueExW(k,L"Data",NULL,&type,out,&n));
    assert(n==newer_len && !memcmp(out,newer,n));
    g_test_remote=-1;
    nightlight_reapply();
    assert(log_count("switch is off (source=schedule)")==1);
    n=sizeof(out); assert(!RegQueryValueExW(k,L"Data",NULL,&type,out,&n));
    assert(n==newer_len && !memcmp(out,newer,n));
    assert(!RegSetValueExW(k,L"Data",0,REG_BINARY,bad,sizeof(hand_on)));
    nightlight_reapply();
    assert(log_count("stored state not recognised")==1);
    n=sizeof(out); assert(!RegQueryValueExW(k,L"Data",NULL,&type,out,&n) && n==sizeof(hand_on) && !memcmp(out,bad,n));
    assert(!RegDeleteValueW(k,L"Data"));
    nightlight_reapply();
    assert(log_count("state value is missing")==1);
    assert(RegQueryValueExW(k,L"Data",NULL,NULL,NULL,&n)==ERROR_FILE_NOT_FOUND);
    RegCloseKey(k);
    assert(!RegDeleteTreeW(HKEY_CURRENT_USER,L"Software\\hdr-gamma22.unit"));
    nightlight_reapply();   // never set up: nothing happens and nothing is created
    assert(log_count("state key is missing")==1);
    assert(RegOpenKeyExW(HKEY_CURRENT_USER,NL_KEY,0,KEY_QUERY_VALUE,&k)==ERROR_FILE_NOT_FOUND);
    assert(log_count("switching off and on again")==1);
    g_file_log=0;
    puts("PASS night light: recovery across RDP, newer state preserved, off/missing/unknown state diagnosed");
}
int main(void) {
    init_paths(); assert(SetCurrentDirectoryW(g_root));
    assert(sizeof(ACI2)==36);
    test_config(); test_restart_desktop(); test_fullscreen_scan();
    test_states(); test_budget(); test_config_rollback(); test_fail_stop(); test_user_wait();
    test_remote_capture(); test_prior_logon_budget(); test_capture_identity(); test_state_publish();
    test_broker_parse(); test_broker_channel();
    test_disk_version(); test_write_report(); test_watchdog(); test_night_light();
    test_whitelist_bom(); test_budget_write_failure(); test_hold_not_shortened(); test_candidates_listed_once();
    puts("ALL UNIT TESTS PASSED; no process was opened/suspended/terminated.");
    return 0;
}
