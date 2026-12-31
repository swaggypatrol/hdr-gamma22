# broker（dwmgamma-auto）

[hdr-gamma22](../README.md) 的后台：唯一接触 DWM 的进程。它让 Windows 11 开启 HDR 时的 SDR 内容按纯
gamma 2.2 解码，并且看住这个状态：DWM 因任何原因重启后自动补上，Windows 更新破坏了补丁点就停手报错。

- 由计划任务 `dwmgamma-auto` 在登录时以最高权限启动，常驻，无窗口。
- 托盘（`..\tray`）通过命名管道 `\\.\pipe\HdrGamma22.Broker` 查询状态和开关修正，管道只接受
  `status` / `on` / `off` 三个指令。
- 可执行文件、计划任务、互斥体沿用合并前的名字 `dwmgamma-auto`。
- 默认策略 `keep`：HDR 和 SDR 之间切换时不动 DWM。SDR 模式根本不走被修改的那条解码路径，
  补丁留在内存里没有影响。

整体结构见 [架构](../docs/架构.md)，哪些验证过见 [验证状态](../docs/验证状态.md)。
Windows 更新后不再匹配时，按 [恢复手册](docs/05-Windows更新后的恢复手册.md) 处理，
它引用的实测数据在 [06-本机实测数据](docs/06-本机实测数据.md)。

## 平时

安装后无需任何操作。**只有出问题时才弹窗**，正常运行完全静默。日常的状态和开关都在托盘里。

会弹窗的情况（每种原因每次登录最多一次；配置错误按“每个不同的坏文件”一次）：

| 弹窗 | 含义 | 你要做什么 |
|---|---|---|
| config.json 无效 | 编辑出错。运行中：继续用上次有效设置；登录时就无效：`BLOCKED_CONFIG`，不碰 DWM | 修好文件即可，自动重载 |
| dwmcore.dll 不再匹配 | Windows 更新改了着色器，`BLOCKED_UNSUPPORTED` | 按恢复手册重新适配 |
| Windows 更新待重启 | 仅当修正**当前确实未生效**时才弹；补丁仍在原 DWM 中生效时只记日志 | 重启电脑 |
| 连续 3 次失败 | `BLOCKED_FAILED`：停止一切 DWM 操作，不再循环闪屏 | 看日志，排除后 `on`；或下次登录自动重试 |
| 短时间重启过多 | 熔断 HOLD（仅程序**自动**重启触发） | 一般无需处理，冷却后自动恢复；`on` 可立即解除 |
| 无法读取 DWM / 未以管理员运行 | 权限或会话问题 | 看日志 |

## 命令

```powershell
.\dwmgamma-auto.exe on               # 取消持久暂停、清除失败停止，安全条件满足后应用
.\dwmgamma-auto.exe off              # 持久暂停，安全条件满足后还原一次（可能闪屏）
.\dwmgamma-auto.exe status           # 弹窗显示实时 DWM/HDR 状态和最近保存的状态
.\dwmgamma-auto.exe quit             # 优雅退出，不还原；计划任务稍后会把它拉起来
.\dwmgamma-auto.exe launch           # 没在运行就经计划任务启动；托盘菜单“启动桌面后台”用的就是它

.\dwmgamma.exe check -v              # 只分析 dwmcore.dll，不动 DWM
.\dwmgamma.exe check -v --any        # 诊断：不看白名单时会命中多少函数（本机 79 个）
.\dwmgamma.exe candidates            # 候选函数清单。候选不等于安全白名单
.\dwmgamma.exe status                # 实时读回 DWM 内存里的字节状态
.\dwmgamma.exe probe                 # HDR、会话、前台窗口状态（末尾的 foreground= 说明前台窗口会不会让重启推迟）
.\dwmgamma.exe auto status           # 控制台显示保存状态 + 实时状态
```

- `on` / `off` / `status` / `quit` 会自行提权，也不依赖 `config.json`，配置坏了照样能用。
- 全屏、远程桌面、显示状态不稳、熔断期间，`on` / `off` 会推迟到安全时机再执行。
- `--any` 只能和 `check` 一起用。它不看白名单，会命中几十个无关的着色器，只用于观察新的 dwmcore，
  不能用来打补丁。配置文件里曾经有同名的 `any_mode` 开关，2026-11-10 已删除。
- `dwmgamma.exe` 自己的命令只分析和报告，不会重启 DWM，也不写注册表。任何一次 DWM 重启都只能经由
  broker 的门控（`dwmgamma-auto.exe on` / `off`）。`-g` / `-b` 用来让 `check` / `status` 按别的参数比对。
- 退出 broker 本身不会还原已经加载的补丁。

## 状态和日志

| 文件 | 内容 |
|---|---|
| `logs\dwmgamma-auto.log` | 日志，超过 1 MiB 轮转到 `.old`。每行带级别，排查时先搜 `[ERROR]` 和 `[WARN]` |
| `state.json` | 当前状态。内容变了立即写，不变时每 60 秒刷新 `updated_at`；正常退出或会话结束时写 `STOPPED` |
| `budget.json` | 重启预算和冷却，跨进程重启保留。**不要通过删除它绕过熔断** |
| `paused.flag` | 存在即表示桌面修正被持久关闭，下次登录也不自动开启 |

日志前缀的含义见 [维护手册](../docs/维护手册.md#日志)。

## 配置

编辑并保存 `config.json` 即可：文件稳定约 2 到 4 秒后自动重载（`on` 也会重载）。
无效的修改整体拒绝、保留上一次有效设置并弹窗一次，不会退出，也不会混用新旧值。

- 改了 `gamma` / `brightness` 后，只在实际值不匹配且门控通过时重启一次 DWM。
- 未知字段、重复的键、类型不对、数值越界都会被拒绝。
- `max_kills_per_window` 只允许 1 到 3，`kill_window_min` 不能小于 10：硬上限不能通过配置放宽。
- `policy` 可以是 `keep`（默认）或 `restore`（HDR 关闭时主动还原，每次切换各闪一次）。后者从没用过。
- 从 broker 0.3.9 起，主动重启 DWM 后的三个兼容措施可分别关闭。只接受 JSON 布尔值，旧配置缺少这些字段时均为 `true`。修改开关本身不会重启 DWM，下一次主动重启时生效：
  - `refresh_wallpaper`：重新设置当前壁纸并重绘桌面，避免背景变黑。
  - `restart_searchhost`：结束本会话的 SearchHost，由 Windows 自行重启，避免搜索面板空白。
  - `restart_nvidia_overlay`：结束本会话的 NVIDIA Overlay，由 NVIDIA App 自行重启，避免黑色浮层遮挡点击。
  - 三项都关时跳过整个外壳刷新步骤；夜间模式恢复不受影响。若关闭后遇到上述现象，把对应项改回 `true`。
- `whitelist_file` 非空时替换内置白名单：每行一个 32 位十六进制 digest，支持 `#` 注释。
- `dll_override`（命令行 `--dll`）只用于离线测试，不要在正式配置里指向别的 DLL。
- 路径支持直接写 UTF-8 和 `\\` 转义；不支持 `\uXXXX`，不接受嵌套 JSON。

只用于独立测试的参数：

```powershell
.\dwmgamma-auto.exe run --observe-only              # 只观察，禁止早期写入和主动重启
.\dwmgamma-auto.exe run --simulate-pending-reboot    # 模拟“更新待重启”；禁止主动重启
.\dwmgamma.exe check --dll .\test\dwmcore-corrupt.dll
```

已有实例在运行时，新的 `run` 静默退出 0。

## 安装、构建、卸载

都在管理员 PowerShell 里运行。通常用上一级目录的 `install.ps1` / `uninstall.ps1`，它们会调用这里的脚本。

```powershell
.\build.ps1                          # 先编译两个目标，再请 broker 优雅退出、替换并重新启动
.\build.ps1 -BuildOnly               # 仅编译 .new.exe，不停止后台或替换在用文件
.\install.ps1                        # 注册并启动计划任务。默认只接管已经 PATCHED 的 DWM
.\install.ps1 -AllowInitialRestart    # 当前未打补丁时，明确接受一次受门控的重启（屏幕会闪）
.\uninstall.ps1                      # 请求一次受门控的还原（可能闪屏），成功后注销任务
```

- 构建不强杀 broker，避免它正挂起着 DWM 时被打断；编译失败保留旧的可执行文件和运行状态。
- 维护时一律用 `quit`。任务设置了 `AllowHardTerminate=false`。
- 非管理员直接运行 `run` 会报错退出，必须经计划任务启动。
- 卸载时如果因全屏、远程、熔断等无法还原，脚本会报错并留下一个已暂停的 broker 和被禁用的任务；
  排除原因后重跑，不会冒险强制还原。

想恢复 Windows 的原始渲染：先 `dwmgamma-auto.exe off`，等状态变成 `PAUSED` / `ORIGINAL`；
不再需要常驻的话，再禁用计划任务并 `quit`。

## Windows 更新之后

- `ACTIVE` / `PATCHED`：不用管。函数地址变了不代表不兼容。
- `BLOCKED_PENDING_REBOOT`：磁盘上的 dwmcore 和内存里的不是同一个，重启电脑即可。broker 不会主动重启 DWM。
- `BLOCKED_UNSUPPORTED`：停止所有 DWM 操作，每 30 分钟、DLL 变化时、收到 `on` 时重试。
  按恢复手册收集 `check` 和 `candidates` 的输出，人工确认后再更新白名单。禁止猜测性地自动适配。
  反汇编候选函数用 `tools\disasm.ps1 -Rva <check -v 打印的 RVA>`（只读磁盘上的 DLL）。

## 实现与安全边界

- `src\dwmgamma.c`：补丁核心。边界检查、写前核对原值、校验和、会话内的 DWM 操作。
- `src\auto_impl.h`：同一翻译单元里的配置、状态机、早期捕获线程、事件窗口、HDR 查询、门控、日志和管道。
- 两个 exe 来自同一份源码。常驻版定义 `AUTO_GUI`，没有控制台。
- 方案（plan）用读写锁保护：替换前先禁止捕获并等在途的捕获结束。
- 自己发起重启时暂停早期捕获，避免两边同时操作。
- 找 DWM 和修复外壳都限定在本进程所在的会话。判断不了是否远程时，拒绝主动重启。
- 0.3.10 起，开启修正和还原前均要求本机活动会话明确解锁、输入桌面为 Default，且 Windows 允许通知。
  锁屏、用户离开、状态未知或安全桌面期间推迟操作。结束 DWM 前再次检查，避免等待期间状态变化。
  旧配置的 `allow_when_locked` 仅为兼容保留，即使为 `true` 也不能解除保护。
- 0.3.11 起，任一可见顶层窗口的客户区覆盖任一整屏，都会推迟主动重启。副屏获得焦点后，主屏全屏游戏仍受保护。
  跳过已最小化、隐藏、被 DWM 隐藏的窗口、桌面与任务栏。NVIDIA 通过进程名和窗口类联合识别。
  其他覆盖层须同时具备不激活、工具窗口、透明、分层四项扩展样式才按被动浮层处理。
  只输出进程文件名、PID 和显示器原点，不记录窗口标题或程序路径。
  `probe` 的 `blocker` 区分前台与后台全屏，`ignored_overlays` 统计被跳过的全屏浮层。
  前台缺失、几何信息不可读或枚举失败时也会等待。Windows 的忙碌状态仍独立生效。
- 读不到 dwmcore 的身份时拒绝主动重启；早期写入同样要求磁盘和内存里是同一个文件、所有原始字节都对得上。
- 0.3.7 起，早期捕获报告成功后会重新检查当前 DWM。只有 DLL 身份匹配且补丁字节在位，才把当前 PID 记为已验证；收到旧 DWM 的退出通知时清除它的验证记录。
- 只写变化的字节。每段写之前再核对一次原值，写后回读，恢复内存保护，恢复 DWM。
  写入失败时，等 DWM 恢复运行后记一行 `writing to dwm … failed: step=… range=i/n error=…`（0.3.6 起，
  若停在 `unprotect` 或 `reprotect`，还会附带 `VirtualQueryEx` 读回的 `state` / `prot` / `alloc` / `type`）：
  `step` 是停下的那一步（`watchdog` / `read` / `compare` / `unprotect` / `write` / `reprotect` / `readback`），
  `range` 是第几段（从 0 起，`-1` 表示不针对某一段），`error` 是那一步的 Windows 错误码。
- 每次主动重启 DWM（`do_action`）或早期捕获成功后，立即同步更新发布状态中的实时 DWM PID 与 `actual` 判定，
  不在短暂冷却期内沿用已退出旧 DWM 的状态。
- 看门狗在 1.2 秒时强制恢复被挂起的 DWM（每 10 ms 检查），给硬性的 1.5 秒留余量；看门狗建不起来就拒绝继续。
  是否超时的判断和恢复在同一把锁里完成，不会恢复到一次刚开始的挂起。
- 主动重启在动手之前先把预算写盘，broker 自己重启也清不掉预算。早期捕获不占重启名额。
- 硬上限：10 分钟内最多主动重启 3 次，对手动和自动都不放宽。
  - 自动重启撞到上限：熔断，HOLD 30 分钟。
  - 手动的 `on` / `off` 撞到上限：只等最早一次重启滑出窗口（最多 10 分钟）再执行，不进 HOLD、不弹警告，
    并且会解除已有的 HOLD。
  - 之前登录留下的重启不触发熔断：每次登录都要重启一次 DWM，短时间内多次注销会把窗口占满。
    这时只等名额滑出（日志 `deferred: kill_budget_prior_logon_wait`）。登录时间取不到时全部计入。
- 连续 2 次失败 HOLD 10 分钟；第 3 次进入 `BLOCKED_FAILED`，停止早期捕获和主动重启，
  直到 `on` / `off` 或下次登录。
- HOLD 记在 `budget.json` 里，到点才结束：broker 重启、重新登录、重启电脑都不会解除它，`on` / `off` 会。
- `PAUSED` 状态下不捕获、不修正。唯一的例外是显式 `off` 请求的那一次受门控的还原（日志 `off transition`）。
- 被杀后的复活只靠计划任务的 10 分钟周期触发器。任务的 `RestartOnFailure` 只在任务启动失败时生效，
  进程非零退出不会触发它。
- 未提权导致的致命退出用同步弹窗，并先释放单实例互斥体。
- DWM 被替换（主动重启或外部重启）3 秒后，把夜间模式关开一次，否则暖色不会回来。这是 broker 唯一写注册表的
  地方，只写夜间模式的状态值；它本来关着、或状态值不是已知格式时不动。恢复遇到 RDP 时，等返回本机约 3 秒再按当时的开关处理。普通 RDP 往返和 `--observe-only` 均不会触发关开。
- 心跳日志只在状态变化时或每小时写一行。
- 会话结束（注销、关机、重启）时在 `WM_ENDSESSION` 里直接写 `E8 session ending` 并落盘状态，
  因为系统可能在处理函数返回后立刻结束进程。

实现时踩过、以后改代码要记得的几点：

- 不看白名单时本机有 79 个候选函数，其中只有 4 个是确认过的白名单函数。
- 展示用的版本号取版本资源里的固定字段（`FileVersionRaw`）。不要用 FileVersion 字符串：
  本机 9949 和 9974 两个不同的 dwmcore，字符串都是 `10.0.26100.9278`。
  “更新待重启”的判断只用 PE 的时间戳和映像大小。
- `WTSIsRemoteSession` 在本机返回一个字节的 BOOLEAN，不能按四字节 BOOL 检查长度。
- 任务 XML 交给任务计划程序时必须声明 UTF-16。

**限制**：用户态程序不能对整机调度的停顿做绝对的实时保证。如果 broker 恰好在挂起 DWM 的瞬间被
强行结束，进程内的看门狗没有机会执行恢复。所以维护脚本只用优雅退出，复活测试只在空闲时做。
这里不宣称在所有强杀时序下都能保证 1.5 秒内恢复。
另外，`PATCHED` 是内存字节的校验结果，不能代替用眼睛对近黑效果的确认
（测试图：`test\assets\near_black_steps.bmp`）。

## 测试脚本

- `test\unit.ps1`：单元测试，含真实管道往返及早期捕获的 PID 身份回归。不打开 DWM。
- `test\offline.ps1`：与删除旧版手工工具前记录的基线对照（只在 dwmcore 的 SHA-256 相同时比较），
  并生成损坏的测试副本检查拒绝路径。
- `test\nonadmin.ps1`：以真实的受限令牌运行，检查报错路径。
- `test\safe-integration.ps1`：与正式的 broker 互斥。只测 blocked / pending / observe，DWM 不变。
- `test\live-restart.ps1 -UserNotified`：**先告知用户**。检查本地、非全屏后，结束当前会话的 DWM 一次。
- `test\revival.ps1`：只在空闲时结束 broker，等计划任务把它拉起来。

脚本的输出写到 `test\*-results.txt`，不入库。会让屏幕闪的测试先告知用户；
任何测试失败都应保留证据，不要反复重启去“刷通过”。

2026-11-01 的逐项验收记录（T0 至 T16）、当时的证据文件和最初的设计文档（原 `docs\01` 至 `04`、`07`）
已在 2026-11-10 的清理中移出，需要时从 git 历史里取（清理前的最后一个提交带有它们）。
