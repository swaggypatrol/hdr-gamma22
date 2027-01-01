# Desktop reference measurements

These are historical observations, not a compatibility list. The November 1, 2026 system used Windows 11 Pro build 26300.9818, an RTX 5090 and an HDMI receiver feeding a TV at 1920×1080, 119.88 Hz, 10 bits per channel. HDR peak luminance was 730 nits. SDR white was 80 nits. Fast Startup was disabled. The console session was active, SearchHost and NVIDIA Overlay were running and no OverlayTestMode override was present.

The 10.0.26100.9949 desktop library was 4,706,304 bytes. Its SHA-256 was `025D6C62A5D6434F0747675DAC52D67F110848CA25453C0543A9ED242D794132`.

## Display configuration

```text
GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS=2) -> 0, paths=1, modes=2
path 0: adapter=0:55444 targetId=4352 friendly='<AVR>'
  type 9  GET_ADVANCED_COLOR_INFO   (size 32): ret=0 value=0x00000003 supported=1 enabled=1 wideColorEnforced=0 encoding=0 bpc=10
  type 14 (SET_RESERVED1)                      : ret=87   <- reserved, not the second query
  type 15 GET_ADVANCED_COLOR_INFO_2 (size 36): ret=0 value=0x00000073 acSupported=1 acActive=1 hdrSupported=1 hdrUserEnabled=1 wcgSupported=1 wcgUserEnabled=0 encoding=0 bpc=10 activeColorMode=2 (HDR)
  type 11 GET_SDR_WHITE_LEVEL       (size 24): ret=0 SDRWhiteLevel=1000
SHQueryUserNotificationState -> 5 (ACCEPTS_NOTIFICATIONS)
```

Windows SDK 10.0.26100.0 defines advanced color info as 9, SDR white level as 11, advanced color info 2 as 15 and set HDR state as 16. Active color mode 0 is SDR, 1 is WCG and 2 is HDR. The extended structure reports support, active state, policy limits and the separate HDR and WCG user settings.

Observed sizes in bytes were 20 for the header, 36 for advanced color info 2, 32 for the earlier format, 24 for SDR white, 72 for path information, 64 for mode information and 420 for the target device name. DXGI reported color space 12 (RGB full range, PQ, BT.2020).

Shell notification states are 1 absent, 2 busy, 3 exclusive D3D full screen, 4 presentation, 5 accepting notifications, 6 quiet time and 7 app. Console connect/disconnect events are 1/2, remote connect/disconnect 3/4 and lock/unlock 7/8.

## Offline check on 26100.9949

```text
  function @ rva 0x38df18 (1412 bytes) patched
  function @ rva 0x38e4a4 (1220 bytes) patched
  function @ rva 0x3e635c (1424 bytes) patched
  function @ rva 0x3e68f4 (1220 bytes) patched
  .rdata: 31 shader containers, 446 nested functions
plan: 4 functions, 38 write ranges, 264 bytes  (gamma 2.200, brightness x1.000)
```

The outer digest locations were 388544 and 3e08a4. The four inner digests began at 38df1c, 38e4a8, 3e6360 and 3e68f8. The earlier sample had 30 containers and 428 functions. All four corrected function digests matched between those two samples even though the outer digests and offsets changed.

| Date | Desktop library | Function RVAs in hex | Confirmed |
|---|---|---|---:|
| 2026-10-05 | Historical label 26100.9278 | 35cff0, 35d57c, 3b3ad4, 3b406c | 4 |
| 2026-11-01 | 26100.9949 | 38df18, 38e4a4, 3e635c, 3e68f4 | 4 |
| 2026-11-13 | 26100.9974 | 38f008, 38f594, 3e736c, 3e7904 | 4 |

The first archived file actually reported 26100.9549. The reason for its old filename is unknown. The last two samples shared the same 26100.9278 display string. Use `FileVersionRaw` or a full hash for comparisons. The 9974 sample had image size 0x484000, SHA-256 prefix a3c7441a and 79 unfiltered candidates.

The four historical allowlist entries are `96e6d1589255eccd1dd7d4dbec54d285`, `2c8926ffe229f05d967c72668dc3addb`, `2126b037c1a2fbdde355b6e6dd9caf3c` and `f693bfbbaf24b3d9366354be8898a7f5`.

## Reference disassembly

The following historical lib_4_0 excerpt comes from the recorded A_P709_To_scRGB reference. The alpha-aware version unpremultiplies, clamps and decodes before restoring alpha. The independent-alpha version is shorter. The Level 9 section uses the same constants.

```text
lib_4_0
dcl_input v0.xyzw / dcl_output o0.xyzw / dcl_temps 3
mov_sat r0.w, v0.w
lt r1.x, l(0.000000), r0.w
div r0.xyz, v0.xyzx, r0.wwww
and r0.xyzw, r0.xyzw, r1.xxxx
mov_sat r0.xyz, r0.xyzx
add r1.xyz, r0.xyzx, l(0.055000 x3, 0)
mul r1.xyz, r1.xyzx, l(0.947867 x3, 0)
log r1.xyz, r1.xyzx
mul r1.xyz, r1.xyzx, l(2.400000 x3, 0)
exp r1.xyz, r1.xyzx
mad r1.xyz, -r0.xyzx, l(0.077399 x3, 0), r1.xyzx
ge r2.xyz, r0.xyzx, l(0.040450 x3, 0)
mul r0.xyz, r0.xyzx, l(0.077399 x3, 0)
and r2.xyz, r2.xyzx, l(0x3f800000 x3, 0)
mad r0.xyz, r2.xyzx, r1.xyzx, r0.xyzx
mul o0.xyz, r0.wwww, r0.xyzx
mov o0.w, r0.w
ret
```

## Build and event observations

The original check used LLVM clang 23.1.4, Visual Studio Build Tools, Windows SDK 10.0.26100.0, PowerShell 7.6.9 and Windows PowerShell 5.1. The console build was 194,560 bytes, and the GUI executable reported PE subsystem 2. These sizes do not describe the current release.

The Application log did not reliably capture DWM replacement over the 14-day sample. The broker therefore tracks process lifetime directly. A three-day sample contained login, power, display and NVIDIA driver events. Their presence alone does not identify a cause. Compare timestamps and current process identity before drawing conclusions.
