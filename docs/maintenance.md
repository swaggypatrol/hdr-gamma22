# Maintenance

## Build from source

Use Windows 11 x64, LLVM clang at `C:\Program Files\LLVM\bin\clang.exe`, the Windows SDK and build tools including `mt.exe`, Python 3.12 and the .NET 10 SDK with Windows Desktop support. Install the Python dependencies into the interpreter used by the tray task.

```powershell
python -m pip install -r .\tray\requirements.txt
.\broker\build.ps1 -BuildOnly
dotnet build .\tray\flyout\HdrFlyout.csproj -c Release
```

`-BuildOnly` creates two `.new.exe` files without stopping the running broker, changing tasks or replacing installed executables. A regular build compiles first, asks the running broker to exit, replaces the executables, and resumes the task if it was running. Run builds from an isolated checkout when testing changes to a live source installation.

## Install and update

Use [the release ZIP](https://github.com/swaggypatrol/hdr-gamma22/releases/latest) for a normal installation. Setup checks compatibility before copying files to Program Files. It installs shortcuts, an uninstall entry, a private Python runtime and a self-contained WPF menu. It registers scheduled tasks under the installing desktop account. Do not use another account’s elevated session.

For a source installation, use an administrator PowerShell on the local desktop. Save work first.

```powershell
.\install.ps1 -AllowInitialRestart
```

Without `-AllowInitialRestart` the installer refuses an initial restart if DWM is not already corrected. If an existing DWM matches, reinstallation can adopt it. Do not mix a release installation and a source installation pointing the same tasks at different directories.

| Changed | Apply the change |
|---|---|
| Broker C sources | Run `.\broker\build.ps1` in administrator PowerShell |
| `broker/config.json` | Save and wait about 2–4 seconds. An invalid update is rejected as a unit |
| Tray Python, app rules or WPF menu | Run `.\tray\install.ps1` from an administrator PowerShell on the desktop |
| Sign-in behavior | Manage `dwmgamma-auto` and `hdr-gamma22-tray` in Task Scheduler |

The tray installer prepares and validates the menu before stopping the old tray. If task registration, startup or readiness fails, it attempts to restore the old menu and task state. This does not roll back edits to a source checkout. Keep both ends of the menu protocol compatible.

**Do not force-close the broker or tray.** Either can briefly suspend a process. Use `broker\dwmgamma-auto.exe quit` and **Exit tray** respectively. A registered broker task may start the broker again. To reopen the tray, use `Start-ScheduledTask hdr-gamma22-tray`.

For source removal, run `.\uninstall.ps1`. The tray stops, restores running apps and removes its task. The broker then requests a guarded desktop restore. If a full-screen window or remote session prevents it, leave that state and rerun uninstall. The package uninstaller removes its Start menu and Settings entries only after restoration succeeds. Do not delete the restart budget or pause file to force a transition.

## App selection

Disable app correction, wait for restoration, then edit `tray\targets.json` and restart the tray. Enable app correction again when ready.

The shipped `auto_electron` value is `true`. Older configurations without that field use explicit entries only. To disable discovery set it to `false`. Explicit executable names take priority even outside their configured directories. To exclude an app, add or edit its entry in the `targets` array.

```json
{
  "name": "Example Desktop",
  "exe": "example.exe",
  "dirs": ["%LOCALAPPDATA%\\Programs\\Example\\"],
  "module": "",
  "enabled": true
}
```

- Match both the executable and a full directory prefix. A directory ends in `\`. A versioned Store package prefix ends in `_`, for example `%ProgramFiles%\WindowsApps\OpenAI.Codex_`.
- Use `msedge.dll` or `chrome.dll` for a separate Chromium module. Leave `module` empty for an Electron executable containing Chromium.
- `enabled` defaults to true. Use JSON booleans, never strings or numbers. Unknown fields, relative paths and malformed prefixes cause a startup error.
- Verify the binary with the offline resolver before enabling a new target. Compare both app log entries, run a readback check and confirm the appearance on screen. Record observed results separately from predictions.

## Tests

Run from the repository root. These checks do not require a live DWM restart.

```powershell
.\broker\test\unit.ps1
python -m unittest discover -s tray\tests
.\tray\tests\test_install.ps1
dotnet run --project tray\tests\motion -c Release
```

The installation tests use temporary fixtures and simulated tasks. The motion test checks all four taskbar edges without showing a window. See [broker tests](../broker/README.md#tests) before using any live scripts.

For a read-only check, run `python tray\tools\check_gpu.py` in an administrator terminal. Exit code zero means the checked sites match. Access denied means the process was not verified. Use `python tray\resolve.py "C:\path\to\chrome.dll"` for an offline analysis. The standalone agent and tray are mutually exclusive.

## Troubleshooting

Start with the newest timestamp in `broker\state.json` and compare `desired` with `actual`. Run `broker\dwmgamma.exe probe` from the interactive desktop for display and window state. Search `broker\logs\dwmgamma-auto.log` for warnings, errors and the most recent `deferred:` reason.

| Symptom | Check |
|---|---|
| Desktop pending | `blocker` identifies the foreground or background full-screen process, PID and monitor origin. Even a clear scan can coincide with a busy Windows `user_state`. |
| Desktop shows no correction after an update | Compare the loaded and on-disk image. See [Windows recovery](../broker/docs/recovery.md). |
| Missing icon | Check the overflow menu, then the tray task and `tray\edge-gamma22.log`. |
| App unsupported | Record its version and the resolver error. Keep compatibility checks intact. |
| App appears frozen | Check the recovery record and watcher log. Do not kill a worker mid-operation. |
| Menu does not appear | Check menu startup and acknowledgement messages. A later click can recreate the child. |
| Different colors on two displays | Compare Paint and a browser independently. Check ICC profiles, HDR state and whether both correction switches are enabled. |

Both logs rotate around 1 MiB. Remove personal paths and machine details before sharing diagnostics. A readback confirms data in memory, not perceived color or game behavior.

## Packaging

`installer\build-package.ps1 -Version 0.5.1` assembles the release from a checkout with built broker executables. It publishes the menu and bundles Python plus the packages from `tray/requirements.txt`. Inspect the ZIP and verify its SHA-256. The [workflow](../.github/workflows/release.yml) builds and tests on Windows. A new `VERSION` on main or a version tag can publish a release. Keep local artifacts, logs, cache, task exports, user SIDs and machine paths out of commits. The task XML is a template.
