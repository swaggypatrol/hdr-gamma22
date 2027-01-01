# Architecture

HDR Gamma 2.2 separates desktop correction from app correction. The broker owns all DWM operations. The tray owns app selection, app correction and user interaction. Each has its own sign-in task and persistent switch.

```text
Windows sign-in
  ├─ dwmgamma-auto → desktop broker → DWM in the local session
  │                       ↑
  │                 local named pipe
  │                       ↓
  └─ hdr-gamma22-tray → watch.pyw → tray.py → browser and GPU processes
                                      ↕
                                WPF tray menu
```

The tray can start first and display a waiting message. The broker can operate without the tray. After startup checks, a broker with an already corrected desktop adopts the existing DWM. Otherwise, it schedules a restart when the desktop is safe. The two processes do not require network access for normal operation.

## Desktop

The broker computes an offline plan from the system copy of `dwmcore.dll`. Only recognized SDR decode shaders qualify. The plan describes changed ranges, original values and replacement values. The broker checks that the loaded image still matches before acting. The system DLL on disk remains unchanged.

An intentional change may require a DWM restart. The broker checks the console session, lock state, active input desktop, visible full-screen windows on every monitor, notification state, shell readiness, display topology, current HDR status, image identity and persistent restart budget. See [Broker](../broker/README.md) for thresholds. A separate tracker watches for DWM replacement by Windows. It does not consume an intentional restart slot. After a replacement the broker inspects the new process and schedules a Night light check.

The status file separates supervision from the observed result. `ACTIVE` means the broker is supervising. Only `actual=PATCHED` means it has verified the requested bytes. An `on` request can be accepted while `actual` is still `ORIGINAL`.

| State | Meaning |
|---|---|
| `ACTIVE` | Supervising, possibly waiting for a safe transition |
| `REMOTE` | Remote session. No active restart or early capture |
| `HOLD` | Cooldown after repeated failures or restart pressure |
| `PAUSED` | Desktop correction disabled. A requested restore can still be pending |
| `BLOCKED_CONFIG` | No usable configuration |
| `BLOCKED_PENDING_REBOOT` | Running and on-disk image identities disagree |
| `BLOCKED_UNSUPPORTED` | No supported plan |
| `BLOCKED_FAILED` | Repeated failures stopped further changes |
| `STOPPED` | Normal exit |

`actual` can be `PATCHED`, `ORIGINAL`, `OTHER` or `UNREADABLE`. A process ID of zero with `UNREADABLE` calls for investigation. See [Recovery](../broker/docs/recovery.md).

## Applications

Chromium can composite its own output in HDR mode. The [tray agent](../tray/README.md) therefore treats the browser and GPU as separate roles. It resolves compatible code on disk, checks running targets, applies or restores the in-memory changes and reports each result. The GPU side adjusts Skia’s transfer function. The browser side keeps SDR content on the HDR output path when Chromium defines that path for a display.

Displays can have different output configurations. A shared GPU process still means the app correction is not isolated per monitor. Moving one window and comparing two independent windows test different cases.

The tray’s worker handles app discovery and broker polling outside the UI thread. An event wakes it for user commands. After an off request completes, app enumeration sleeps while desktop polling and recovery checks continue. A separate WPF process draws the [menu](tray-menu.md).

## Local control protocol

The broker owns the first instance of `\\.\pipe\HdrGamma22.Broker`. Access is local to the current user and LocalSystem. Network clients are denied. Each connection carries one request and one response, each framed by a four-byte little-endian byte count followed by UTF-8 JSON. Requests are limited to 256 bytes. The exchange has a five-second deadline.

| Request | Result |
|---|---|
| `{"op":"status"}` | Returns `ok` and a copy of the published state |
| `{"op":"on"}` | Clears the persistent pause and requests correction |
| `{"op":"off"}` | Persists the pause and requests restoration |
| Other verbs, extra fields or invalid input | Rejected |

No request can supply an executable, path, process ID or configuration value. The pipe thread reads a snapshot for status and uses the same pause file and control event as the command-line client. An acknowledgement confirms the request only. Read the next status for the result. If the pipe is unavailable, the desktop broker can continue and the tray will report the missing connection.

## State and recovery

| Location | Purpose |
|---|---|
| `broker/config.json` | Reloadable settings |
| `broker/state.json` | Snapshot on change, with a periodic time refresh |
| `broker/budget.json` | Persistent restart history and cooldown |
| `broker/paused.flag` | Desktop off, including across sign-ins |
| `broker/logs/dwmgamma-auto.log` | Rotating desktop log |
| `tray/targets.json` | Explicit app rules and discovery policy |
| `tray/settings.json` | Persistent app switch |
| `tray/cache/plans/` | Rebuildable version-specific plans |
| `tray/suspended.json` | Temporary recovery record |
| `tray/edge-gamma22.log` | Rotating app and tray log |

A normal tray exit stops its watcher. A crash can trigger up to three retries five seconds apart. A clean broker exit leaves the current DWM alone. Its scheduled task has a ten-minute recovery trigger. A process-local watchdog cannot recover a broker that was forcibly terminated. Use the [maintenance procedures](maintenance.md) for controlled shutdown.
