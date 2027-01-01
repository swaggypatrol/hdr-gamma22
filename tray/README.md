# Tray and app correction

The tray displays desktop status, controls the desktop broker over a local pipe, and corrects supported Chromium applications. The WPF menu runs as a separate process. You can turn app correction off while keeping desktop correction on.

## Components

| File | Role |
|---|---|
| `watch.pyw` | Sign-in entry point and tray crash recovery |
| `tray.py` | Notification icon, user commands, settings, worker and status text |
| `broker.py` | Pipe client, broker startup and status descriptions |
| `targets.py`, `targets.json` | Explicit rules, exclusions and packaged Electron discovery |
| `agent.py` | Coordinates app processes, retries and restoration |
| `resolve.py` | Offline compatibility analysis and versioned plans |
| `flyout_client.py`, `flyout_anchor.py` | Menu messages, placement and timeout handling |
| `flyout/` | Windows 11 Fluent menu and motion |
| `icons.py`, `assets/` | Icon generation and static light/dark assets |
| `task-functions.ps1` | Graceful maintenance and installation rollback |

## App selection

Edge and WebView2 use `msedge.dll`. Chrome and packaged Codex use `chrome.dll`. Claude desktop and DeepSeek Harness carry Chromium in the main executable. WebView2 is disabled by default because Windows Search and other system components share it.

An explicit rule must match both the executable name and the full installation path prefix. A desktop application can share a filename with an unrelated command-line tool. In particular, the Claude Code CLI is outside the Claude desktop prefixes.

When `auto_electron` is enabled, the tray checks unlisted names for a same-path process family in this session on a fixed local disk. It looks for packaged app resources, Chromium assets and a GPU or renderer child. A renderer helps identify the parent but is not a correction target. Discovery stays in memory. Explicit names are reserved even when the rule is disabled. See [App selection](../docs/maintenance.md#app-selection) to add an entry or opt out.

## Rendering

The browser process defines display color spaces. For supported HDR configurations the correction also selects the HDR output format for ordinary SDR content. It requests a display refresh so open windows can recompute their output. This can reduce mode changes when HDR content enters or leaves the viewport. The GPU side adjusts Skia’s sRGB transfer function and existing compatible color-space objects. A shared GPU process can serve windows on more than one monitor.

The resolver recognizes both a shared constant reference and an inlined construction. It also accounts for split browser functions. Ambiguous or unsupported input is reported instead of guessing. Cached plans depend on the module hash and resolver version.

## Reliability

- Check expected values before writing. Treat unreadable regions as incomplete work and retry transient failures. Exiting targets do not count as patch failures. A full manual rescan checks existing objects again.
- Save a temporary recovery record while an app is suspended. At startup, recover outstanding work before processing new targets. Normal exit waits for the worker. The watcher retries abnormal exits up to three times, five seconds apart.
- When turning correction off, finish restoring the initial batch before going idle. Keep retrying outstanding work without adding newly opened apps to an old batch. Manual checks and enabling correction wake the worker. Uninstall requires strict restoration.
- Keep the latest requested setting during rapid clicks. Report a failed settings save and retry it. Reject malformed settings rather than silently enabling a disabled feature.
- Limit OpenBLAS to one thread during NumPy import, then restore the previous environment. Load prebuilt icons without a runtime Pillow dependency.
- Preserve urgent errors in the 127-UTF-16-unit tooltip. Retry icon registration and recover from shell restarts. The menu has a separate acknowledgement timeout. See [Tray menu](../docs/tray-menu.md).
- The desktop pipe is polled about every two seconds. Short outages during upgrades are tolerated. The UI distinguishes corrected, pending, off, error and unreachable states. An accepted command may still be waiting for the broker.

## Developer commands

Run from this directory using the Python interpreter that has [the dependencies](requirements.txt). Stop the tray normally before using a standalone agent command.

```powershell
pythonw watch.pyw
pythonw tray.py
pythonw agent.py run
python agent.py once
python agent.py restore
python resolve.py "C:\path\to\msedge.dll"
python tools\check_gpu.py
python -m unittest discover -s tests
```

`resolve.py` is an offline analysis. `check_gpu.py` checks running applications. A normal readback needs access to the target processes. Diagnostics go to `edge-gamma22.log`. Look for the browser and GPU results, suspension duration and memory searched. Do not confuse a successful readback with visual verification.
