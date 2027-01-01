# Changelog

Release numbers identify the Windows package. The desktop broker has its own version number. See [verification](verification.md) for test environments, incidents and remaining gaps.

## v0.5.1 — English release

- English is now the default for the project, release package, Start menu, setup, uninstaller, desktop messages, tray, menu accessibility labels and diagnostics. The English manuals use stable ASCII filenames.
- Added the project MIT license and retained third-party notices. The package includes the license.
- Included the desktop, tray and safety changes below.

### 2026-12-31 — Broker 0.3.10 and 0.3.11

The broker now requires an explicitly unlocked active session and the normal input desktop before initiating a restart. It checks again immediately before acting. A legacy lock override cannot bypass the new guard. A late cancellation releases the reserved budget slot and leaves a manual request pending.

The scanner checks all visible top-level windows against the full bounds of each monitor. An unfocused game remains protected. The scanner filters the desktop, taskbars, hidden windows, the known NVIDIA Overlay widget and passive overlays. Diagnostics include the blocking executable, PID and monitor origin. Windows busy state remains an independent gate.

### 2026-12-11 — Broker 0.3.9 and tray improvements

- Wallpaper refresh, SearchHost restart and NVIDIA Overlay restart are individually configurable. Missing options retain the previous behavior.
- Limit OpenBLAS threads during NumPy initialization and restore the environment afterward. Stop scanning after a completed restore while retaining retry, recovery and wake behavior.
- Use a broken ring to distinguish pending work from a disabled switch. Require boolean app settings and provide an explicit restore check.
- Open the menu over 280 ms with a small rebound. Accelerate closing over 180 ms and shorten interrupted closes.

## v0.5.0 — Packaged Electron discovery

Added automatic discovery for compatible packaged Electron clients, explicit rule precedence and exclusions. Release builds publish directly to GitHub Releases without duplicating the same archive in Actions artifact storage.

## Earlier releases and development history

### 2026-12-06 — Installation checks and dependencies

The maintenance scripts use the same named event as the watcher, handle 64-bit window handles and wait for a graceful exit. Static icon assets removed the runtime Pillow dependency. Setup checks DWM compatibility before copying files or registering shortcuts. Removed unused task XML backup generation.

### 2026-11-28 — Windows 11 Fluent menu

Introduced a preloaded .NET 10 WPF menu, request IDs, opening acknowledgements, repeat-click dismissal and recovery for an unresponsive menu process. The release includes a self-contained executable. The first animation used 480 ms opening and 400 ms closing before later tuning.

Rapid clicks converge on the latest requested state. Settings errors are reported separately, corrupt settings fail visibly, and icon registration is retried. Added staged menu installation, task rollback and the broker’s build-only mode.

### 2026-11-25 — v0.4.0

First public release. Added a double-click installer, private Python runtime, uninstall entry, Start menu shortcuts, Windows CI and ZIP checksums. Removed machine-specific paths and account data from templates. Earlier releases included Pillow at runtime.

### 2026-11-24 — Broker 0.3.8

Added Night light diagnostics for sign-in and replacement of DWM. Logs distinguish disabled or scheduled settings, missing values, unrecognized data and changes during recovery.

### 2026-11-21 — Broker 0.3.5–0.3.7 and resolver revisions 3–4

- Hardened state validation, recovery, startup and shutdown. Check both current image identity and actual bytes before accepting a tracked replacement. Refresh the reported PID immediately and clear stale verification on process exit.
- Added detailed write-stage errors and memory attributes for protection failures. A failed restart-budget write rolls back the reservation. Store holds across process restarts.
- Fixed edge cases in instruction boundaries, relative offsets and the final four-byte search position. Reduce resolver memory use. Rebuild outdated cached plans. Support the split output setter observed in Edge 158.
- Keep an unreadable command line in the unknown role instead of assuming a browser. Report unresolved roles after 60 checks. A manual rescan resets this wait.
- Added startup failure logs, a bounded crash watcher and recovery when uninstall is interrupted. Normal tray exit now ends the watcher for the session. Removed the earlier periodic tray restart behavior.

### 2026-11-20 — Broker 0.3.4 and application restoration

Improved restart and shutdown checks, configuration rollback, logging and app process recovery. GPU scans avoid unsuitable mapped memory and skip redundant full sweeps after completed work. An interrupted update remains detectable, including when an application restore is requested next. Tray shutdown waits for work in progress.

### 2026-11-18 to 11-19 — Broker 0.3.2 and 0.3.3

Added Night light recovery after DWM replacement. A pending request survives a remote session and rechecks the current preference on return to the local desktop. An ordinary remote connection alone does not trigger a toggle.

### 2026-11-13 — Broker 0.3.1

Separated missing foreground, unreadable geometry and full-screen deferrals. Improved desktop library identity reporting and Windows update diagnostics. Removed direct commands that could restart DWM without the broker’s checks. Moved offline comparison tooling into the project.

### 2026-11-10 — Broker 0.2.0 and 0.3.0

Merged desktop supervision and app correction under HDR Gamma 2.2. Added local pipe control, separate desktop and app switches, multiple app targets and an elevated sign-in task for the tray. Removed the unrestricted runtime matching option, obsolete tools and duplicate installation paths.

### 2026-11-08 — Remote session handling

Stopped early capture during remote sessions after a reported login stall. Subsequent successful connections did not establish the root cause.

### 2026-11-01 and 10-24 — Initial components

The first resident broker automated desktop correction and tracked DWM replacement. The original Edge utility focused on Chromium color correction. Historical shader measurements are in [Reference data](../broker/docs/reference.md).
