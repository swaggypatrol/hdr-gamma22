# Desktop broker

The broker handles SDR decoding in Windows 11 HDR mode. Both executables are built from [dwmgamma.c](src/dwmgamma.c) and [auto_impl.h](src/auto_impl.h). The resident program runs in the signed-in desktop session. The console tool reports compatibility and status.

## Everyday commands

Run these from the broker directory. Use an administrator PowerShell on the local desktop for maintenance.

| Command | Effect |
|---|---|
| `.\dwmgamma-auto.exe on` | Clear the persistent pause and failure stop, then request correction |
| `.\dwmgamma-auto.exe off` | Persist the pause and request one guarded restore |
| `.\dwmgamma-auto.exe status` | Show live desktop/HDR state and the latest published snapshot |
| `.\dwmgamma-auto.exe quit` | Exit gracefully without restoring. The registered task can start it again |
| `.\dwmgamma-auto.exe launch` | Request task startup or report current status |
| `.\dwmgamma.exe check -v` | Analyze the system library on disk |
| `.\dwmgamma.exe candidates` | List candidates for review. A candidate is not a supported match |
| `.\dwmgamma.exe status` | Compare the current DWM with the requested settings |
| `.\dwmgamma.exe probe` | Report desktop, HDR paths, session, notification state and full-screen blockers |

`check` and `status` accept `-g` and `-b` for alternate gamma and brightness comparisons. `--any` is diagnostic and restricted to `check`. There is no corresponding runtime override. The command-line operations do not initiate a desktop restart.

## Configuration

Save [config.json](config.json) to reload settings after about 2–4 seconds. An invalid update is rejected as a whole. The broker keeps its last valid settings if available and reports the problem. An `on` request also reloads configuration.

| Setting | Default | Meaning |
|---|---|---|
| `gamma`, `brightness` | 2.2, 1.0 | SDR power curve and linear brightness multiplier. A mismatch can require a guarded restart |
| `policy` | `keep` | Keep the correction ready across HDR toggles. `restore` requests restoration when HDR turns off and can cause additional screen blinks |
| `startup_delay_s` | 10 | Initial delay before a broker-initiated restart |
| `debounce_hdr_s`, `debounce_sdr_s` | 5, 20 | Allow the color mode to settle |
| `debounce_topology_s` | 10 | Wait after display, power or session changes |
| `poll_hdr_s`, `heartbeat_s` | 2, 60 | HDR polling and status maintenance intervals |
| `max_kills_per_window`, `kill_window_min` | 3, 10 | Rolling restart budget. Maximum three restarts, minimum ten minutes |
| `hold_min` | 30 | Cooldown after automatic restart pressure |
| `allow_when_locked` | false | Legacy boolean accepted for compatibility. Even true cannot override the lock guard |
| `refresh_wallpaper` | true | Reapply the wallpaper and redraw the desktop after a restart attempt |
| `restart_searchhost` | true | Let Windows relaunch SearchHost to recover the search panel |
| `restart_nvidia_overlay` | true | Let NVIDIA App relaunch its overlay to clear a stale black layer |
| `whitelist_file` | empty | Optional replacement digest list for reviewed builds. One 32-digit hexadecimal digest per line, with `#` comments |
| `dll_override` | empty | Offline tests only. Leave empty for normal use |

The three shell workarounds are independent. Changing these switches alone does not request a restart. Disabling all three skips the shell refresh. Night light restoration is separate. Use real JSON booleans. The parser rejects duplicate or unknown keys, invalid types, nested structures and out-of-range values. Use direct UTF-8 and escaped backslashes in paths.

## Restart protection

A request goes through the supervisor even if it came from the tray. The desktop can remain pending after an accepted request.

- The broker waits for a local, active and explicitly unlocked session, the default input desktop, a working taskbar, stable HDR and display topology, available outputs and a compatible image. Lock or session query failures defer the change. The final check runs again immediately before termination.
- [Full-screen detection](src/fullscreen.h) compares visible top-level client areas with every monitor’s full bounds, including negative coordinates. A game on one screen still counts when the other has focus. Hidden, minimized, cloaked, desktop and taskbar windows are excluded. The known NVIDIA Overlay CEF widget is identified by executable and window class. Other passive overlays must combine non-activating, tool-window, transparent and layered styles.
- `probe` reports `blocker` and `ignored_overlays`. A foreground or background blocker includes the process name, PID and display origin. No foreground window, unreadable foreground geometry, changing focus or failed enumeration can also delay the restart. Windows notification state is a separate check.
- A persistent budget limits intentional restarts. Automatic pressure can trigger a 30-minute hold. Manual requests wait for a slot even after a hold is cleared. Restarts from earlier sign-ins count against the limit without independently triggering a new hold. A budget write failure stops that attempt.
- Two consecutive failures trigger a ten-minute hold. Three stop active changes and early capture until a new on/off request or sign-in. A pause allows only the requested guarded restore.
- When Windows replaces DWM independently, the tracker rechecks eligibility, identity and the resulting bytes. Only verified results are credited to the new PID. Remote sessions disable early capture. Automatic tracking and intentional restarts are distinct.

## Diagnostics

Start with `state.json`, then `logs\dwmgamma-auto.log`. Look for `[WARN]`, `[ERROR]` and `deferred:`. A snapshot updates on change and refreshes its timestamp about once a minute. The rotating log has a 1 MiB threshold. `budget.json` survives restarts. `paused.flag` means the user requested a persistent pause.

The broker compares the loaded image and disk identity before changes. A failed write reports the step, zero-based range and Windows error code. Protection errors may include memory attributes. The watchdog checks at roughly 10 ms intervals and aims to resume a suspended desktop after 1.2 seconds. This is not a real-time guarantee. Never force-close the broker during an operation.

After desktop replacement, Night light recovery waits about three seconds and rechecks current settings. It only toggles an enabled, recognized state. A remote connection defers a pending recovery until the console returns. The broker leaves unknown formats and newer user changes alone.

See [Windows recovery](docs/recovery.md), [reference observations](docs/reference.md) and [verification limits](../docs/verification.md).

## Tests

- `test\unit.ps1` exercises state transitions, local pipe round trips, broker budgets and guards without restarting DWM.
- `test\offline.ps1` compares matching baseline libraries and checks a corrupt test copy.
- `test\nonadmin.ps1` exercises restricted-account errors.
- `test\safe-integration.ps1` requires the regular broker to be stopped. It covers blocked, pending and observation modes.
- `test\live-restart.ps1 -UserNotified` intentionally restarts DWM. Save work and notify the desktop user before running it.
- `test\revival.ps1` exercises scheduled recovery. Use an idle test system.

Build, installation and uninstall steps are in [Maintenance](../docs/maintenance.md).
