// Launch the actual controller with a restricted, medium-integrity primary token.
// No DWM operations. Close only the expected error dialog owned by our child.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <sddl.h>
#include <stdio.h>
#include <wchar.h>
static DWORD child;
static BOOL CALLBACK close_warning(HWND w,LPARAM unused) {
    (void)unused; DWORD pid=0; GetWindowThreadProcessId(w,&pid);
    wchar_t title[100]={0},cls[40]={0};
    GetWindowTextW(w,title,100); GetClassNameW(w,cls,40);
    if (pid==child && !wcscmp(title,L"dwmgamma-auto") && !wcscmp(cls,L"#32770"))
        PostMessageW(w,WM_COMMAND,IDOK,0);
    return TRUE;
}
int wmain(int argc,wchar_t **argv) {
    if (argc!=2) return 2;
    HANDLE token=NULL,restricted=NULL;
    if (!OpenProcessToken(GetCurrentProcess(),TOKEN_ALL_ACCESS,&token)) return 3;
    if (!CreateRestrictedToken(token,DISABLE_MAX_PRIVILEGE|LUA_TOKEN,0,NULL,0,NULL,0,NULL,&restricted)) return 4;
    PSID medium=NULL;
    if (!ConvertStringSidToSidW(L"S-1-16-8192",&medium)) return 5;
    TOKEN_MANDATORY_LABEL label={{medium,SE_GROUP_INTEGRITY}};
    if (!SetTokenInformation(restricted,TokenIntegrityLevel,&label,sizeof(label)+GetLengthSid(medium))) return 6;
    wchar_t command[1024]; swprintf(command,1024,L"\"%ls\" run",argv[1]);
    STARTUPINFOW si={sizeof(si)}; si.lpDesktop=L"winsta0\\default";
    PROCESS_INFORMATION pi={0};
    if (!CreateProcessAsUserW(restricted,NULL,command,NULL,NULL,FALSE,0,NULL,NULL,&si,&pi)) {
        wprintf(L"CreateProcessAsUser failed %lu\n",GetLastError()); return 7;
    }
    child=pi.dwProcessId;
    ULONGLONG until=GetTickCount64()+15000;
    while (WaitForSingleObject(pi.hProcess,100)==WAIT_TIMEOUT && GetTickCount64()<until) EnumWindows(close_warning,0);
    DWORD code=STILL_ACTIVE; GetExitCodeProcess(pi.hProcess,&code);
    wprintf(L"restricted medium child=%lu exit=%lu (expected 1)\n",child,code);
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess); CloseHandle(token); CloseHandle(restricted); LocalFree(medium);
    return code==1?0:8;
}
