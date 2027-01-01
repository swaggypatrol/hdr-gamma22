# Recovery after a Windows update

Use an administrator PowerShell on the local desktop. Run the following commands from the broker directory. These checks do not restart DWM.

```powershell
.\dwmgamma.exe probe
.\dwmgamma.exe status
.\dwmgamma.exe check -v
(Get-Item "$env:SystemRoot\System32\dwmcore.dll").VersionInfo.FileVersionRaw
Get-FileHash "$env:SystemRoot\System32\dwmcore.dll" -Algorithm SHA256
```

## Choose the next step

| Result | Interpretation | Action |
|---|---|---|
| `PATCHED` | Requested values are present | Confirm with the near-black chart |
| `ORIGINAL` | Original values are present | Check the switch, current session and latest deferred reason |
| `BLOCKED_PENDING_REBOOT` | The loaded and on-disk images differ | Save work and finish the Windows update before retrying |
| `BLOCKED_UNSUPPORTED` | The library no longer matches the reviewed set | Leave desktop correction paused and collect diagnostics |
| `unexpected PE layout` | The file no longer has the expected structure | Treat it as unsupported until reviewed |
| `UNREADABLE` | The current process cannot be verified | Check the active session, privileges and DWM presence first |

A version string alone is insufficient. Two different system files have reported the same display version. Record the raw version and the file hash. Keep private machine paths out of shared logs.

## Compatibility review

The historical reference has four confirmed functions across two shader libraries, including alpha-handling and independent-alpha variants. A diagnostic scan can return many other functions with similar constants. On one build there were 79 candidates and only four confirmed matches. The candidate count alone is insufficient.

For offline comparison, `.\dwmgamma.exe candidates` lists candidate functions and `.\dwmgamma.exe check -v --any` reports a diagnostic plan. Neither enables an unrestricted operating mode. Compare with [the reference measurements](reference.md) and the archived shader samples under `test\assets\reference-dxbc` in a source checkout. The source tool `tools\disasm.ps1` accepts one or more reported RVAs and an optional `-Dll` or `-OutDir`.

If the layout, transfer function, candidate set or rendering semantics changed, keep the protection in place. Verify whether Windows still needs correction. Do not enable unknown variants based on similar sizes or new offsets. Record the reviewed build, date, raw version, hash, candidate count, addresses, and visual results.

## Return to Windows rendering

1. Choose **Disable desktop correction**. Wait for **Off (Restored)** and verify `actual=ORIGINAL`. Leave full-screen applications and Remote Desktop if needed.
2. Disable the desktop task if you want it to stay stopped. Disabling a task alone does not change a running DWM.
3. If the broker cannot restore the desktop, preserve logs and save work before any session change. A fresh sign-in starts a new desktop. With the broker task disabled and the broker stopped gracefully, it will stay uncorrected.
4. App correction is independent. Disable it separately or use the packaged uninstaller for full removal.

If a display stays black after an attempted restart, avoid repeating restart requests. Record whether `dwm.exe` exists in the console session, whether its PID changed and whether the log reports a timeout. A previously observed locked-session failure recovered at unlock. That observation does not guarantee recovery in other cases.
