# HDR Gamma 2.2

[中文](README.md)

With HDR turned on, Windows 11 shows the shadows of the desktop, web pages and most ordinary apps
washed out: blacks look grey, as if behind a thin fog. This small tool makes Windows decode SDR content
with a plain gamma 2.2 instead. By default, toggling HDR does not restart the desktop. App correction has its own switch.

**[Download the latest release](https://github.com/swaggypatrol/hdr-gamma22/releases/latest)**, extract it, double-click `Setup.cmd`.

## Why blacks turn grey

In HDR mode Windows converts every SDR image to HDR brightness using the piecewise sRGB curve from the
sRGB standard. SDR content, however, is made and watched on displays that follow gamma 2.2. The two
curves agree in the midtones and highlights; they differ near black:

```
signal    piecewise sRGB    gamma 2.2    Windows is brighter by
  2%         0.155%          0.018%          ~8x
  5%         0.394%          0.137%          ~3x
 10%         1.00%           0.63%           ~1.6x
 20%         3.31%           2.90%           ~1.1x
 50%         21.4%           21.8%           about the same
```

Bright scenes look fine; dark scenes go grey. In SDR mode this conversion does not happen.

## What it does

- **Desktop**: rewrites, in memory, the shaders the Desktop Window Manager (DWM) uses to decode SDR
  surfaces, so they use gamma 2.2. The desktop, Explorer and ordinary windowed apps are all fixed.
- **Chromium-based apps**: Edge, Chrome and some Electron apps produce their own HDR output when HDR is
  on, bypassing the path above. The same correction is applied in their process memory. Enabled by
  default: Edge, Chrome, the Codex desktop app, the Claude desktop app and DeepSeek Harness. The tray also
  detects packaged Electron apps such as Antigravity and corrects compatible builds automatically.
  WebView2 is off by default because Windows Search and many system components use it.
- **A γ tray icon** shows the status and holds the switches for both halves.

What it promises:

- **No file on disk is modified**, system or application. All changes live in memory; uninstalling,
  signing out or a DWM restart undoes them. If Night light was on, the broker toggles its registry
  state off and on after DWM restarts to restore the tint.
- After requesting a desktop restart, the broker refreshes the wallpaper and ends Windows Search UI and
  NVIDIA Overlay processes in this session so they can relaunch. Each workaround can be disabled
  separately in [broker/config.json](broker/config.json).
- **If it does not recognise something, it does not touch it.** After a Windows or browser update that
  no longer matches known code, it stops and says so in the tray.
- **No network access**; nothing is collected or uploaded.
- It never restarts DWM while a full-screen game is running or during a Remote Desktop session; it waits.

## Install

1. Download `hdr-gamma22-v*.zip` from [Releases](https://github.com/swaggypatrol/hdr-gamma22/releases/latest) and **extract all of it**.
2. Double-click `Setup.cmd`, click "Yes" on the administrator prompt, press Enter when asked.
3. The screen blinks once during setup (DWM restarts). That is expected. Afterwards a γ icon sits in the
   notification area.

The program is not code-signed, so SmartScreen may say "Windows protected your PC": click "More info",
then "Run anyway". No Python or .NET runtime to install: the package carries a private Python and a
self-contained Fluent tray menu that do not affect anything already on your PC.

It installs to `C:\Program Files\hdr-gamma22` and starts at every sign-in.

**Uninstall**: Settings → Apps → Installed apps → HDR Gamma 2.2 → Uninstall (or "Uninstall HDR Gamma 2.2"
in the Start menu). The desktop and the apps are restored first; the screen blinks again.

**Upgrade**: run the new version's `Setup.cmd`. It stops the old version, replaces it and starts again;
no need to uninstall first.

## Requirements and known limits

- Windows 11 x64, signed in with an administrator account. ARM PCs are not supported.
- Every `dwmcore.dll` tested so far is a 10.0.26100.x build (used by 24H2, 25H2 and Insider 26300).
  23H2 is untested; when a build is not recognised, the tray shows a warning and the desktop is left alone.
- Tested: Edge 157 and 158, the Codex desktop app, DeepSeek Harness. The logs show successful correction
  of both browser and GPU processes in Claude desktop; its colours have not been checked visually. Chrome is untested.
- It reads and writes other processes' memory (that is how it works), so some antivirus products may
  flag it. All source code is here; read it or build it yourself.
- It is a small tool made mainly for the author's own PC. It is written to be cautious, but comes with no
  warranty.

## How to check it works

Open `C:\Program Files\hdr-gamma22\broker\test\assets\near_black_steps.bmp` (a near-black step chart) in
Paint at 100%. With the correction the darkest steps nearly merge into black; without it they are
clearly grey. Hovering over the tray icon also shows the status of each half.

## Tray icon

| Icon | Meaning |
|---|---|
| **γ** | desktop and apps are corrected |
| γ in a broken ring | waiting for the desktop or restoring apps |
| γ in a grey disc | you turned one half off in the menu |
| γ in a grey triangle | one half needs attention (for example, not recognised after an update); click for details |

Left and right click do the same: show the status and the menu. A click never switches anything by itself.
If the icon is gone (for example after "Exit tray"): Start menu → HDR Gamma 2.2 → "HDR Gamma 2.2 托盘 (Tray)".

## Documentation

The detailed documentation is in Chinese:
[user guide](docs/使用手册.md) · [architecture](docs/架构.md) · [maintenance](docs/维护手册.md) ·
[verification status](docs/验证状态.md) · [changelog](docs/变更记录.md) ·
[recovery after a Windows update](broker/docs/05-Windows更新后的恢复手册.md).

## Install from source

Requires LLVM clang (`C:\Program Files\LLVM\bin\clang.exe`), Python 3.12 with the packages in
`tray\requirements.txt`, and the .NET 10 Windows SDK (to build the WPF tray menu in `tray\flyout`).
In an administrator PowerShell:

```powershell
.\install.ps1 -AllowInitialRestart   # builds the broker if needed, registers and starts both tasks
.\uninstall.ps1                      # restores the apps and the desktop, removes both tasks
```

Release packages are built by GitHub Actions (`.github/workflows/release.yml`): bumping `VERSION` on main
(or pushing a `v*` tag) builds, tests, packages and publishes.

## Layout

```
broker\      desktop half (C): the only process that touches DWM; re-applies after DWM restarts
tray\        app half and tray icon (Python) plus the Fluent tray menu (tray\flyout, C#/WPF): patches Edge and friends, and controls the broker
installer\   double-click install / uninstall scripts and the packaging script
docs\        documentation
```

Both start elevated at sign-in. The tray controls the broker through a named pipe that accepts only
"status", "on" and "off".

## Credits

The desktop half builds on [ledoge/dwm_eotf](https://github.com/ledoge/dwm_eotf) and Sergey
Dzhumageldiev's [dwm_eotf_rs](https://github.com/SERGEYDJUM/dwm_eotf_rs) (MIT, see
`broker/src/LICENSE.dwm_eotf_rs`). The DXBC checksum code is AMD's (`broker/src/DXBCChecksum.c`).
