# HDR Gamma 2.2

If you own an OLED or Mini-LED monitor on Windows 11, you know the three-way curse of leaving HDR on:

1. **Leave HDR on as-is:** Windows decodes SDR content on the HDR desktop with the piecewise sRGB curve instead of gamma 2.2. Near-black can be **3×–8× too bright** at low signal levels, so dark scenes look washed out and foggy.
2. **Use the popular ICC profile (`srgb_to_gamma2p2.icm`) hack:** The desktop looks great — until you play an actual HDR game or HDR YouTube video. If the correction LUT hits the whole output, it can **crush real HDR shadows** too.
3. **Scroll past an HDR video or image in Edge or Chrome:** Your browser can flip swapchain modes between SDR and HDR on the fly, making the whole viewport **flicker or flash** like a broken monitor.

So most of us end up mashing `Win+Alt+B` twenty times a day like cavemen.

[**HDR Gamma 2.2**](https://github.com/swaggypatrol/hdr-gamma22) tackles all three at once so you can leave Windows 11 HDR on and forget about it:

- **True gamma 2.2 for the desktop and SDR apps, without a global HDR shadow adjustment.** A small C broker patches `dwmcore.dll` **in memory** so Desktop Window Manager (DWM) decodes SDR surfaces with gamma 2.2. Native HDR paths such as PQ, HDR10 and linear scRGB bypass those SDR shaders. No monitor-wide LUT.
- **Less Chromium and Electron flicker.** These apps can bypass DWM’s SDR path in HDR mode. The tray agent corrects the GPU process (Skia’s sRGB transfer curve → gamma 2.2) **and** the browser main process so SDR web content can stay on the HDR output path instead of flipping swapchains back and forth. It also detects packaged Electron apps such as Claude, Codex and Antigravity.
- **In-memory changes with compatibility checks.** Windows and application binaries stay untouched on disk. Unrecognized builds are skipped and reported in the tray. The broker defers desktop restarts when it detects a full-screen window on either display, a locked desktop or a Remote Desktop session.
- **Dead simple install.** Download the ZIP from [Releases](https://github.com/swaggypatrol/hdr-gamma22/releases/latest), extract it and double-click `Setup.cmd`. You get a Windows 11 Fluent tray menu and a self-contained package. No separate Python or .NET installation. [MIT licensed](LICENSE).

*Windows 11 x64 only. The program is unsigned and changes process memory, so SmartScreen or antivirus software may flag it. Review the [source](https://github.com/swaggypatrol/hdr-gamma22) and [CI build workflow](.github/workflows/release.yml) or [build it yourself](docs/maintenance.md#build-from-source).*

## Before you install

Save your work and leave full-screen games and videos. Sign in locally with an administrator account. The first desktop correction restarts DWM, which can briefly black out all displays. If Windows is busy, the tray shows **Desktop pending** until it is safe to proceed. A previous version could leave a locked session black until unlock. See [known limitations](docs/verification.md).

Setup installs to `C:\Program Files\hdr-gamma22` and registers two elevated sign-in tasks. The program stores settings, logs and compatibility caches locally. After a desktop restart it can refresh the wallpaper, restart Windows Search and NVIDIA Overlay, and restore Night light. [Review the switches](broker/README.md#configuration).

## Check the difference

These are theoretical relative light levels for the same neutral SDR input. They explain why the biggest change is right above black.

| SDR signal | Piecewise sRGB | Gamma 2.2 | Ratio |
|---:|---:|---:|---:|
| 2% | 0.155% | 0.018% | 8.5× |
| 5% | 0.394% | 0.137% | 2.9× |
| 10% | 1.00% | 0.63% | 1.6× |
| 20% | 3.31% | 2.90% | 1.1× |
| 50% | 21.4% | 21.8% | 0.98× |

Open the [near-black step chart](broker/test/assets/near_black_steps.bmp) in Paint at 100% on the HDR monitor. With correction, the darkest steps should sit closer to black. Test browser content separately. The tray reports patch status, not a measurement of your panel.

## Controls and removal

Click **γ** in the notification area. Desktop and app correction have separate switches. To undo both, disable both and wait for restoration. **Exit tray** alone leaves existing changes in place. A restarted process loses its in-memory changes, and the running supervisor can apply them again.

Run the newer `Setup.cmd` to upgrade. To remove the program, choose **Settings → Apps → Installed apps → HDR Gamma 2.2 → Uninstall**.

[User guide](docs/user-guide.md) · [Tray menu](docs/tray-menu.md) · [Architecture](docs/architecture.md) · [Maintenance](docs/maintenance.md) · [Verification](docs/verification.md) · [Changelog](docs/changelog.md)

## Credits

The desktop correction builds on [ledoge/dwm_eotf](https://github.com/ledoge/dwm_eotf) and Sergey Dzhumageldiev’s [dwm_eotf_rs](https://github.com/SERGEYDJUM/dwm_eotf_rs). See the [upstream MIT notice](broker/src/LICENSE.dwm_eotf_rs) and the notices in [AMD’s DXBC checksum code](broker/src/DXBCChecksum.c). Third-party components retain their own licenses.
