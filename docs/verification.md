# Verification and limitations

The results below distinguish live observations from unit tests and code review. A matching process readback establishes that the intended change was present at the time of the check. It does not prove how every application renders on every panel.

## Desktop

| Test | Observed result | Scope |
|---|---|---|
| Sign-in and startup | Broker reached `ACTIVE / PATCHED` and adopted an already corrected desktop during upgrades | Tested Windows 11 x64 systems |
| HDR off and on | Under `keep`, an off interval of 39 seconds followed by HDR on retained the same DWM PID and verified the patch after five seconds | Single recorded run |
| Windows updates | Several 10.0.26100.x libraries matched. Raw versions and layout differed | See [reference data](../broker/docs/reference.md). Other branches are not guaranteed |
| Night light | Reapplying an enabled setting restored the tint after desktop replacement. Additional logging distinguishes disabled, scheduled and unknown states | Remote deferral and newer-setting preservation also have unit coverage |
| Broker 0.3.9 | Live handoff, configuration reload, tray restart and status pipe checked | The three shell workaround switches were tested as settings without deliberately restarting DWM for every combination |
| Broker 0.3.11 | A mixed HDR and SDR setup identified a full-screen game, ignored a separate overlay, and later reported the same game with and without focus | Restart was deferred. This was not a test of terminating DWM during a game |
| Upgrade from 0.3.9 | Desktop PID stayed unchanged, readback matched before and after, both tasks ran | One active desktop |
| Paused rollout from 0.3.10 | A persistent pause survived broker replacement. Desktop, tray and game PIDs stayed unchanged | Desktop was originally unmodified |

The lock checks cover explicit unlock, lock, unknown state, truncated data, a disconnected or different session, notification errors and legacy configuration. The full-screen tests cover negative monitor origins, work areas, spanning windows, background games, overlay filtering and foreground priority. There has been no deliberate restart during a real lock transition to test the failure path.

The broker suite also exercises invalid and duplicate configuration fields, rollback, hold thresholds, failed budget persistence, stale PID identity, watcher timing, pipe exchanges and unsupported libraries. Synthetic cases do not establish real-world scheduling guarantees.

## Apps and tray

- **Edge.** Earlier live readbacks confirmed browser and GPU changes in Edge 157 and 158, including 110 GPU sites and four browser call sites in an Edge 158 test. Later Edge 159 logs reported four browser calls and 108 GPU sites. Build-specific counts can change.
- **Codex.** A user reported consistent color and no flashing after hardware acceleration was re-enabled. A later check included all eight browser call sites. This is an observation on the tested system, not a universal flicker guarantee.
- **DeepSeek Harness.** Tested with Electron 44.7. The older installation was unavailable for later repeat testing.
- **Claude desktop and Chrome.** Claude desktop recorded browser and GPU successes. Chrome 159 recorded GPU correction and restoration. These are process results, not independent visual comparisons.
- **Automatic discovery.** Logs recorded correction activity for additional packaged clients. An app’s packaging alone cannot establish compatibility.
- **Menu.** Prior live checks covered the preloaded menu, six action replies, keyboard navigation, outside-click cancellation, icon anchoring and watcher exit. Tests cover interrupted motion and all four taskbar edges. A fresh language build still needs visual checks at unusual fonts and scaling factors.
- **Installation.** Simulated rollback tests use temporary files and task stubs. They do not prove every possible upgrade, antivirus intervention or full uninstall on a real system.

A full GPU rescan can briefly pause an app. Older long-running samples took about 0.5–2 seconds. In one roughly 500 MB Edge test, changes reduced correction time from about 780 ms to 305 ms and restoration from about 760 ms to 400 ms. The newest full-session performance has not been characterized.

In a December tray comparison, private commit was about 765 MiB for the older process and 26 MiB just after launching the newer one. This is neither a physical RAM saving measurement nor a long-duration comparison. Four uncached Edge analyses took 3.381, 3.365, 3.373 and 3.395 seconds and produced identical serialized plans.

## Incidents and open questions

| Date | Evidence | What remains uncertain |
|---|---|---|
| 2026-12-29 to 12-30 | An older broker ended DWM and timed out after 15 seconds. DWM was absent until a replacement appeared alongside an unlock event. | The exact Windows failure mechanism was not established. Current builds defer restarts while locked or uncertain. |
| 2026-11-24 | Night light did not always return after sign-in. More diagnostics were added. | Hardware, schedule and Windows behavior can differ. |
| 2026-11-10 | A delayed desktop restart after topology changes coincided with misaligned icons and broken selection. Signing in again restored normal behavior. | The logs do not isolate desktop refresh from display instability. |
| 2026-11-08 and 11-21 | Two write attempts returned Windows error 87. Later diagnostics located one failure at the initial protection change. Retries succeeded after 24 and 23 seconds. | The original memory state at failure was not captured. |
| 2026-11-08 | An RDP reconnect stalled. No desktop operation was logged during the stall. Remote capture was subsequently disabled and three reconnects succeeded. | The project’s involvement was never established. |
| Earlier sign-ins | Six delays of roughly 20–50 seconds were reported as full-screen activity. | Older builds used the same reason for missing foreground windows. |

## Still to verify

Mixed-monitor color fidelity during cross-display moves, wide-gamut and ICC-managed content on SDR, all video overlay paths, sleep/wake and receiver switching, unusual display topologies, every Windows update, and prolonged real-world use of the optional `restore` policy remain open. A black screen or unsupported build should be investigated using the [recovery guide](../broker/docs/recovery.md).
