**下载 `hdr-gamma22-v{VERSION}.zip` → 解压 → 双击 `Setup.cmd`。** 不需要装 Python、.NET 或别的东西。

- 默认自动识别 Antigravity 等 Electron 桌面客户端，无需逐个添加。已有规则优先，不兼容的版本会跳过并在托盘提示。
- 可在 `tray/targets.json` 中将 `auto_electron` 设为 `false` 关闭自动识别。[配置说明](https://github.com/swaggypatrol/hdr-gamma22/blob/v{VERSION}/docs/维护手册.md#增加或停用一个应用)
- 只适用于 Windows 11 x64，并且只在**开启 HDR** 时有用。
- 安装时屏幕会黑一下（重启一次 DWM），先退出全屏游戏。
- 程序没有数字签名，Windows 可能提示“已保护你的电脑”：点“更多信息”→“仍要运行”。
- 卸载：设置 → 应用 → 已安装的应用 → HDR Gamma 2.2。

**Download `hdr-gamma22-v{VERSION}.zip`, extract it, double-click `Setup.cmd`.** No Python, .NET or anything else to install.

- The tray automatically detects packaged Electron apps such as Antigravity. Explicit rules take priority. The tray reports and skips unsupported builds.
- Set `auto_electron` to `false` in `tray/targets.json` to disable discovery. Turn off app correction before editing, then restart the tray and re-enable correction.
- Windows 11 x64 only, and only useful with **HDR turned on**.
- The screen blinks once during setup (DWM restarts); leave full-screen games first.
- The program is not code-signed; if SmartScreen warns, click "More info" → "Run anyway".
- Uninstall: Settings → Apps → Installed apps → HDR Gamma 2.2.

说明 / Details: [中文](https://github.com/swaggypatrol/hdr-gamma22#readme) · [English](https://github.com/swaggypatrol/hdr-gamma22/blob/main/README.en.md)

SHA-256: `{SHA256}`
