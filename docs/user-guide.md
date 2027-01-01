# Using HDR Gamma 2.2

## Setup

Use a local Windows 11 x64 desktop with HDR enabled on at least one display. Sign in as an administrator. Close full-screen games and videos, save work and keep the desktop unlocked. If you use a gamma conversion profile or a display-wide LUT, record your current configuration and avoid stacking the same correction twice.

1. Download `hdr-gamma22-v*.zip` from [Releases](https://github.com/swaggypatrol/hdr-gamma22/releases/latest). Use the built package, not GitHub’s source archive.
2. Compare `Get-FileHash .\hdr-gamma22-v0.5.1.zip -Algorithm SHA256` with the checksum published for that version. Extract the entire folder.
3. Run `Setup.cmd` and review the administrator prompt. Press Enter to continue or type `n` to cancel. The installer checks the Windows build and desktop library first.
4. Wait for **γ** in the notification area, including the overflow menu. Screens may briefly go black during the desktop restart. Setup can finish before desktop correction is active.

The default directory is `C:\Program Files\hdr-gamma22`. The app starts at sign-in. There is no need to install Python or .NET separately. The package is unsigned. If a file is missing after extraction, check the ZIP and your security software’s history before retrying.

## Read the tray

![Tray icon variants on dark and light backgrounds](../tray/assets/preview.png)

| Icon | Meaning | Next step |
|---|---|---|
| Plain γ | On | Read the desktop and app lines separately. |
| Broken ring | Desktop pending or restoring apps | Wait for the operation. Check the logs if the state persists. |
| Gray circle | One or both corrections are off | Enable only the part you want. |
| Triangle | A component needs attention | Open the menu for the full error. |

Left-click or right-click the icon. Neither action toggles anything by itself. The tooltip is abbreviated. The menu shows the complete status and the number of corrected browser and GPU processes per app. A single app may use several processes.

| Menu command | Effect |
|---|---|
| Enable / Disable app correction | Applies or restores corrections in supported running apps. This does not restart the desktop. |
| Enable / Disable desktop correction | Requests a change through the broker. It may restart DWM and briefly blank the displays. |
| Start desktop broker / Retry desktop correction | Starts the registered task or requests another attempt after an error. |
| Reapply to all target apps / Check and restore apps | Runs a fresh check using the current app setting. |
| Open app log / Open desktop log | Opens the corresponding local log. |
| Exit tray | Stops the tray and its watcher until next sign-in. The broker keeps running. Existing app changes remain until the apps exit or are restored. |

To bring the tray back, open **Start → HDR Gamma 2.2 → HDR Gamma 2.2 Tray**. See the [menu guide](tray-menu.md) for navigation and animation behavior.

## Check the desktop

Open `broker\test\assets\near_black_steps.bmp` under the installation folder in Paint at 100% on the HDR display. Compare the near-black steps with desktop correction on and off. Wait for each operation to finish before comparing. Switching the desktop setting can blink every display. A screenshot viewed on another display cannot establish what your panel emitted.

| Desktop status | What to do |
|---|---|
| Corrected · HDR on | The requested desktop changes are present. Check the image. |
| Corrected · HDR off | The default policy keeps the change ready for HDR. |
| Pending | Check for a full-screen window on either monitor, Remote Desktop, a locked session, a busy Windows notification state or a display reconnect. |
| Off (Waiting to restore) | The broker accepted the request and is waiting for a safe time to restore. |
| Off (Restored) | The original desktop is in use. |
| Broker not running / Broker status is stale | Try Start desktop broker. Check the desktop log if the status does not update. |
| Windows restart pending | Finish the Windows update before diagnosing compatibility. |
| Unsupported Windows build | See [Recovery](../broker/docs/recovery.md). The broker will not guess at an unknown build. |
| Invalid config.json | Fix the file. The last valid settings remain active if available. |
| Stopped after repeated failures | Check the last error before retrying. A restart budget still applies. |

## Mixed HDR and SDR displays

The broker queries all active outputs. One active HDR output is enough for the overall HDR indicator. The program does not offer separate gamma values per monitor. A window on one display can block a desktop restart while you work on another. Minimize or leave full screen, then let the broker check again.

For a mixed setup, compare the chart on both displays, then move a browser window between them. Compare two independent windows as well. Browser rendering can change when the window changes displays. App correction applies to processes, so an untouched SDR image on every display is not guaranteed. If needed, disable app correction while leaving the desktop enabled.

## Everyday use

- **HDR shortcut.** `Win+Alt+B` changes Windows HDR. The default `keep` policy avoids restarting the desktop on every toggle. App correction has its own persistent setting.
- **Apps.** Edge, Chrome, Codex, Claude and DeepSeek Harness have explicit rules. Packaged Electron apps such as Antigravity can be detected automatically. Compatibility depends on the build. WebView2 is disabled by default. See [app selection](maintenance.md#app-selection).
- **Games and videos.** A visible full-screen client area can delay a restart even without focus. The broker also respects Windows busy and presentation states. This check concerns desktop restarts. It does not pause the app agent.
- **Night light.** If a desktop restart removes the tint, the broker attempts to restore it. Check the desktop log before changing settings.
- **After a crash.** Avoid forcibly closing the broker or the tray. If a window is unresponsive, let the watcher recover and check the app log. See [troubleshooting](maintenance.md#troubleshooting).

## Upgrade or uninstall

Run the new package’s `Setup.cmd` for an in-place upgrade. Review `tray\targets.json.old` if you customized app rules. If you installed from source, follow [source maintenance](maintenance.md) instead.

To remove the packaged app, leave full-screen sessions, then use **Settings → Apps → Installed apps → HDR Gamma 2.2 → Uninstall** or **Uninstall HDR Gamma 2.2** in Start. The uninstaller first restores apps, then the desktop. If restoration is deferred, resolve the reported condition and rerun uninstall. Do not delete the installation folder while the tasks are registered.
