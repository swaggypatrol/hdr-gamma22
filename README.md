# HDR Gamma 2.2

[English](README.en.md)

Windows 11 开了 HDR 之后，桌面、网页和大部分普通软件的暗部会发灰，黑色像蒙了一层雾。
这个小工具把它改回 gamma 2.2，暗的地方该黑就黑。默认切换 HDR 不重启桌面，应用修正有独立开关。

**[下载最新版](https://github.com/swaggypatrol/hdr-gamma22/releases/latest)** → 解压 → 双击 `Setup.cmd`。

## 为什么会发灰

开 HDR 后，Windows 要把普通的 SDR 画面换算成 HDR 下的亮度。它用的是 sRGB 标准里那条“分段曲线”，
而 SDR 内容几乎都是在 gamma 2.2 的显示器上调出来、看惯了的。两条曲线在中间调和亮部
几乎重合，差别全在近黑：

```
信号值    sRGB 分段曲线    gamma 2.2    Windows 比应有的亮
  2%        0.155%          0.018%         约 8 倍
  5%        0.394%          0.137%         约 3 倍
 10%        1.00%           0.63%          约 1.6 倍
 20%        3.31%           2.90%          约 1.1 倍
 50%        21.4%           21.8%          基本一样
```

所以亮的地方看着没问题，暗场一片灰。SDR 模式下不经过这一步，就没有这个问题。

## 它做了什么

- **桌面**：在内存里把桌面窗口管理器（DWM）用来解码 SDR 画面的那几个着色器改成 gamma 2.2。
  桌面、资源管理器、游戏启动器、普通窗口化软件都跟着变好。
- **Chromium 系应用**：Edge、Chrome 和一些 Electron 应用开 HDR 后会自己走 HDR 输出，绕开了上面那条路，
  所以单独在它们的进程内存里做同样的修正。默认处理 Edge、Chrome、Codex 桌面版、Claude 桌面版、
  DeepSeek Harness。托盘还会自动识别 Antigravity 等采用常见打包方式的 Electron 客户端，兼容性检查通过后才修正。
  WebView2 默认关闭（Windows 搜索等很多系统组件都在用它）。
- **托盘图标 γ**：看状态、开关两部分修正，都在点开的菜单里。

几点保证：

- **不改硬盘上的任何系统或应用文件**，改动只在内存里。卸载、注销或重启 DWM 就回到原样。
  DWM 被重启后，如果夜间模式已开启，会关开一次让它重新生效（改的是注册表里的状态值）。
- 主动重启桌面后，默认刷新壁纸，并结束本会话的 Windows 搜索界面和 NVIDIA 浮层进程，让它们自行重启，避免黑屏。
  这三项可在 [broker 配置](broker/README.md#配置)中分别关闭。
- **认不出来就不动**。Windows 或浏览器更新后，如果对不上已知的代码，它会停手并在托盘里提示，不会乱改。
- **不联网**，不收集、不上传任何东西。
- 全屏游戏、远程桌面期间不会去动 DWM，等你退出再说。

## 安装

1. 到 [Releases](https://github.com/swaggypatrol/hdr-gamma22/releases/latest) 下载 `hdr-gamma22-v*.zip`，**整个解压**。
2. 双击 `Setup.cmd`，弹出管理员权限确认时点“是”，按提示回车。
3. 安装过程中屏幕会黑一下（重启一次 DWM），这是正常的。完成后右下角托盘里出现 γ 图标。

程序没有数字签名，Windows 可能弹出“已保护你的电脑”：点“更多信息”→“仍要运行”。
不用另外装 Python 或 .NET，安装包里自带了私有 Python 和自包含的托盘菜单程序，不影响你电脑上已有的环境。

装在 `C:\Program Files\hdr-gamma22`，登录 Windows 时自动启动。

**卸载**：设置 → 应用 → 已安装的应用 → HDR Gamma 2.2 → 卸载（或者开始菜单里的“卸载 HDR Gamma 2.2”）。
卸载时会先把桌面和应用还原，屏幕同样会黑一下。

**升级**：直接运行新版本的 `Setup.cmd`，会自动停掉旧版、覆盖、再启动，不需要先卸载。

## 要求和已知情况

- Windows 11 x64，用管理员账户登录。ARM 电脑不支持。
- 实测过的 `dwmcore.dll` 都是 10.0.26100.x 这一系（24H2 / 25H2 和 Insider 26300 用的都是它）。
  23H2 没测过；认不出时托盘会显示三角提示，桌面保持原样。
- Edge 157、158，Codex 桌面版，DeepSeek Harness 实测过。Claude 桌面版已有主进程和 GPU 进程修正成功的日志，颜色尚未单独目视确认。Chrome 未实测。
- 它会读写其他进程的内存（这就是它的工作方式），个别杀毒软件可能会报。源码全在这里，可以自己看、自己编译。
- 这是作者自用为主的小工具，尽量做得保守，但不提供任何保证。

## 怎么确认生效

用 Windows 自带的“画图”以 100% 打开 `C:\Program Files\hdr-gamma22\broker\test\assets\near_black_steps.bmp`
（一张近黑阶梯图）。生效时最暗的几级几乎融进黑色；没生效时它们明显发灰。
托盘图标上停一下鼠标也能看到每一部分的状态。

## 托盘图标

| 图标 | 意思 |
|---|---|
| **γ** | 桌面和应用都已修正 |
| 缺口圆环里的 γ | 桌面正在等待，或应用正在还原 |
| 灰色圆盘里的 γ | 有一部分被你在菜单里关掉了 |
| 灰色三角里的 γ | 有一部分需要处理（比如更新后认不出来），点开看原因 |

左键右键都一样：点一下弹出状态和菜单，点击本身不会开关任何东西。
图标不见了（比如在菜单里点了“退出托盘”）：开始菜单 → HDR Gamma 2.2 → “HDR Gamma 2.2 托盘”。

更多情况见[使用手册](docs/使用手册.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [使用手册](docs/使用手册.md) | 托盘、菜单、弹窗、各种常见情况 |
| [托盘菜单](docs/托盘菜单.md) | Windows 11 Fluent 托盘菜单的设计与协议 |
| [架构](docs/架构.md) | 两个后台进程怎么分工、怎么通信 |
| [维护手册](docs/维护手册.md) | 从源码安装、编译、测试、排查、增加应用 |
| [验证状态](docs/验证状态.md) | 哪些实测过、哪些没有 |
| [变更记录](docs/变更记录.md) | 每次改了什么 |
| [恢复手册](broker/docs/05-Windows更新后的恢复手册.md) | Windows 更新后桌面修正“不再匹配”怎么办 |

## 从源码安装

需要 LLVM clang（`C:\Program Files\LLVM\bin\clang.exe`）、Python 3.12（装好 `tray\requirements.txt` 里的包）
和 .NET 10 Windows SDK（用于编译 `tray\flyout` 的 Fluent 菜单）。在管理员 PowerShell 里：

```powershell
.\install.ps1 -AllowInitialRestart   # 需要时编译 broker，注册并启动两个计划任务
.\uninstall.ps1                      # 还原应用和桌面，移除两个任务
```

发布包由 GitHub Actions 打出来（`.github/workflows/release.yml`）：改 `VERSION` 文件推到 main（或推一个 `v*` 标签），
就会编译、跑测试、打包并发布。细节见[维护手册](docs/维护手册.md)。

## 结构

```
broker\      桌面那一半（C）：唯一接触 DWM 的后台进程，看住补丁，DWM 重启后自动补上
tray\        应用那一半 + 托盘图标（Python）+ Fluent 圆角菜单（tray\flyout，C#/WPF）：处理 Edge 等应用，也是 broker 的控制台
installer\   双击安装 / 卸载用的脚本，以及打包脚本
docs\        文档
```

两者都随登录以管理员权限启动，托盘通过一条只接受“查状态 / 开 / 关”的命名管道指挥 broker。

## 致谢

桌面那一半的思路和着色器定位来自 [ledoge/dwm_eotf](https://github.com/ledoge/dwm_eotf) 和
Sergey Dzhumageldiev 的 [dwm_eotf_rs](https://github.com/SERGEYDJUM/dwm_eotf_rs)（MIT，许可证见 `broker/src/LICENSE.dwm_eotf_rs`）。
DXBC 校验和的实现来自 AMD（`broker/src/DXBCChecksum.c`）。
