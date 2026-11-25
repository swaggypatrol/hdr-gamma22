# 05 Windows 更新后的恢复手册

> 当前部署说明：2026-11-01按用户要求退役旧Tools版本。下面的恢复操作使用新版项目目录，
> 不再依赖旧exe。历史着色器样本位于 `broker\test\assets\reference-dxbc\`。
>
> 2026-11-10 补注：项目已并入 `hdr-gamma22`，本文中的路径已改为新位置。`any_mode` 临时方案已从程序里
> 删除：不看白名单会命中 79 个函数，只有 4 个是确认过的。`check -v --any` 仍可用来观察，但只分析、不打补丁。
> 所以下文“候选数应为 4”指的是**结构确认为 P709 解码的那 4 个**，`candidates` 列出的总数在本机是 79。
> 文中提到的“04 的 T15”即用眼睛确认近黑效果，测试图在 `test\assets\near_black_steps.bmp`。
>
> 2026-11-13 补注：`dwmgamma.exe` 的 `patch` / `restore` 等手工命令已删除，重启 DWM 只能经由 broker。
> 反汇编工具已收进项目（`tools\disasm.ps1`）。版本号一律看 `FileVersionRaw`，不要看 `FileVersion` 字符串。

## 0. 先判断是哪种情况

| 症状 | 情况 | 去哪 |
|---|---|---|
| 没有弹窗，`dwmgamma status` 是 PATCHED | U1：dwmcore 更新但着色器 digest 没变 | 无需处理（本机至今三个版本都是如此，见 06 §4） |
| 弹窗“Windows 更新待重启…” / `state=BLOCKED_PENDING_REBOOT` | U3 | 重启电脑即可 |
| 弹窗“dwmcore.dll 不再匹配…” / `state=BLOCKED_UNSUPPORTED`，`dwmgamma check` 退出码 1 | U2 | 按 §1–§3 |
| `check` 报 `unexpected PE layout` | U4 | §4 |

## 1. 收集信息

```
dwmgamma check -v
dwmgamma check -v --any
dwmgamma candidates
(Get-Item C:\Windows\System32\dwmcore.dll).VersionInfo.FileVersionRaw
```
版本号要取 `FileVersionRaw`。`FileVersion` 字符串靠不住：本机 9949 和 9974 两个版本的字符串都是 `10.0.26100.9278`。

把 `candidates` 的输出与 06 §4 的记录比较。

## 2. 情况 U2-a：常量没变、digest 变了（最可能）

候选数应为 4（两个着色器库 × {普通, `_IA`}），大小约 1412–1424 B（普通）与 1220 B（`_IA`，少了 alpha 处理）。逐个用反汇编核对它确实是 P709 sRGB→scRGB 解码（结构见 06 §5 参考反汇编，特征：`mov_sat r0.w` / `div r0.xyz, v0, r0.w` / 常量 0.055、0.947867、2.4、0.077399、0.04045 / 输出 `mul o0.xyz, r0.w, r0`）。

反汇编方法：在 `broker\` 目录下运行

```powershell
.\tools\disasm.ps1 -Rva 0x38f008,0x38f594                  # 直接打印
.\tools\disasm.ps1 -Rva 0x38f008 -OutDir $env:TEMP\dxbc    # 每个函数写成一个 .asm
```

RVA 照 `check -v` / `candidates` 打印的原样填（带 `0x`）。脚本只读磁盘上的 DLL：按节表把 RVA 换成文件偏移，
核对那里是一个 DXBC 容器（偏移 +24 处的 DWORD 是 size），再调 `d3dcompiler_47!D3DDisassemble`。
要看别的文件（比如旧版本的副本）加 `-Dll <路径>`。

核对无误后：把 4 个新 digest 写入 `whitelist.txt`（或源码 `WHITELIST` 表并重编译）→ `dwmgamma check` 成功 → 「开启」（或重启任务）→ 04 的 T15 视觉确认 → 把新版本的 digest / RVA 追加到 06 §4。

## 3. 情况 U2-b：候选数不是 4

- **多于 4**：可能新增了 STUDIO（有限范围）等变体或其它用到同一组常量的函数。只把结构确认为 `RGB_FULL_G22_NONE_P709_To_scRGB(_IA)` 的加入白名单；其余先不加。若确认别的变体也是“SDR 表面解码”（例如有限范围的 `RGB_STUDIO_G22`），加入与否按视觉效果决定。
- **少于 4 / 为 0**：微软改了着色器结构（常量不再各出现一次，或改成查表 / 不同公式）。这需要重新逆向：对比历史版本（旧版 `dwmcore_26100.9278.dll` 副本，若手上还有）或项目 `test\assets\reference-dxbc\*.dxbc` 与新版相应函数，重写 `patch_function` 的匹配规则。期间保持 PAUSED。也先检查微软是否已自行改为 gamma 2.2 解码——若是，整个工具可以退役。

## 4. 情况 U4：PE 布局变化

`build_plan` 只认节名 `.rdata`（前 6 字节比较）。若节名 / 分节变化，调整扫描范围（例如扫所有只读已初始化数据节），其余逻辑不变。

## 5. 回滚

- 没有临时方案。适配完成之前 broker 保持停手，桌面按 Windows 的原始方式显示，这是安全的。
- 恢复Windows原始渲染：优先「关闭」（门控通过后DWM还原、持久暂停），核对ORIGINAL后再按需禁用计划任务。
  单独禁用任务不会立即移除已加载的补丁。
- 没有绕过门控的手工还原命令。如果 broker 本身出了问题、「关闭」做不成：禁用计划任务
  `dwmgamma-auto`，运行 `dwmgamma-auto.exe quit`，然后注销重新登录。新会话的 DWM 本来就是未打补丁的，
  没有 broker 在运行就不会再被改动。

## 6. 记录

每次重适配都在 06 §4 追加一行：日期、dwmcore 版本、4 个 digest、RVA、候选总数，方便下次对比。
