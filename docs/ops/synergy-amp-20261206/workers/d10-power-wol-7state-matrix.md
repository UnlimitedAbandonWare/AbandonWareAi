# D10 — 7-state power, Wake-on-LAN, pre-logon vs post-logon recovery matrix

Date: 2026-12-06 KST. Scope: read-only diagnostic prototype and analysis only. No reboot, sleep, hibernate, Magic Packet end-to-end test, AC-power cycle, NIC/BIOS/UEFI mutation, scheduled-task mutation, process kill, secret read, or git write was performed; the generated evidence explicitly records those prohibited actions as not performed (`var/synergy-amp-poc/d10-power-wol-7state-matrix/power_wol_7state_evidence.json:4-13`).

## Verdict

The prototype is in `var/synergy-amp-poc/d10-power-wol-7state-matrix/power_wol_7state_diagnostic.py` and produced `power_wol_7state_evidence.json` with exit 0. The host is **not ready for proven S5 power-on recovery**: S5 depends on firmware/external power hardware, and the live OS facts add two blockers or invalidating conditions (`EnablePME=Disabled`, Fast Startup enabled) before the unverifiable UEFI/smart-plug layer is even reached. The host is **conditionally ready for an S3/explicit-S4 wake test** because S3 and S4 are supported, the Intel I211 is wake-armed, Magic Packet wake is enabled, and the PCI device wake-enable row is true; this still requires a controlled real packet test. Windows recovery is split at the logon boundary: there is **no AWX/core boot-time recovery trigger**, while the existing post-logon path is present and the current runtime core is healthy.

## Evidence base

- Diagnostic implementation: read-only command wrapper and process-local PowerShell probes (`power_wol_7state_diagnostic.py:31-70`), powercfg parsing (`:91-135`), registry reads that do not print credential values (`:138-190`), NIC/WMI reads (`:228-272`), live/snapshot task audit (`:275-335`), loopback port/HTTP probes (`:356-402`), seven-state classifier (`:452-626`), and JSON writer (`:696-715`).
- Commands recorded in the evidence all exited 0: CIM system facts, NIC advanced-property/WMI wake query, scheduled-task audit, TCP/process audit, `powercfg /a`, `powercfg /devicequery wake_armed`, and `powercfg /lastwake` (`power_wol_7state_evidence.json:844-872`). The generation command itself was `python -B var/synergy-amp-poc/d10-power-wol-7state-matrix/power_wol_7state_diagnostic.py --root C:\AbandonWare\demo-1\demo-1\src --out var\synergy-amp-poc\d10-power-wol-7state-matrix\power_wol_7state_evidence.json` -> exit 0.
- Existing architectural source evidence remains read-only input: `scripts/post_boot_recover.py:5` delegates mutation to canonical launchers, `scripts/post_boot_recover.py:34` defines the boot-aware DAG, and `scripts/post_boot_recover.py:51` preserves fatal 401/403/429 holds.
- Prior SOL design input remains read-only context: `docs/ops/synergy-amp-20261206/sol/sol-03-power-boot-recovery.md:16-35` defines the seven states and the hardware/UEFI/external-plug preconditions; this worker verifies the live OS-side facts rather than rerunning power experiments.

## Hardware / UEFI / external-plug boundary vs OS post-boot boundary

| Boundary | States | What must be true | What Windows recovery can do |
|---|---|---|---|
| Hardware, UEFI/BIOS, PSU standby power, external smart plug/relay | 1; physical wake portion of 2 | X570 UEFI Wake-on-LAN enabled, ErP disabled where required, onboard LAN enabled, standby power/link present; for smart-plug recovery, `AC BACK=Always On` plus a plug/router/control path that itself survives the outage; for Intel wake from shutdown, NIC `EnablePME` enabled. UEFI and plug values are not visible to this read-only OS probe. | Nothing until power returns and Windows boots. After power-on, evaluate state 3. |
| Windows/NIC wake policy | OS-controlled portion of 2 | S3 or explicit S4 supported, NIC allowed to wake, correct wake pattern policy, and a real Magic Packet test per state. | Record wake separately from boot; re-probe session, PID, NIC, ports, and service owners. |
| Windows post-boot recovery | 3-7 | Owned boot/logon entry points, least-privilege account separation, port/PID/lease ownership checks, DAG-ordered canonical launchers, no retry on 401/403/429. | Everything after Windows is executing: pre-logon service bootstrap if explicitly owned, post-logon bootstrap, service-only recovery, desktop-client lane recovery, and scoped partial-component repair. |

The generated boundary summary makes the same split: state 1 is hardware/UEFI/external-plug, state 2 is hybrid hardware/NIC plus OS wake, and states 3-7 are OS post-boot recovery (`power_wol_7state_evidence.json:829-843`).

## Live host facts

- Hardware/OS: Gigabyte `X570 AORUS ELITE`, BIOS `F39`, Windows 10 Home 19045 (`power_wol_7state_evidence.json:14-33`).
- Powercfg: S3 supported, S4 hibernate supported, hybrid sleep available, Fast Startup available; S0 low-power idle is explicitly unsupported by firmware (`power_wol_7state_evidence.json:35-47`). Registry `HiberbootEnabled=1`, so Fast Startup is enabled (`power_wol_7state_evidence.json:65-72`).
- Wake path: `powercfg /devicequery wake_armed` includes `Intel(R) I211 Gigabit Network Connection` (`power_wol_7state_evidence.json:48-62`). I211 is up at 1 Gbps; `WakeOnMagicPacket=Enabled`, `WakeOnPattern=Enabled`, `WakeOnLink=Disabled`, `EnablePME=Disabled`, and the PCI wake-enable row is true (`power_wol_7state_evidence.json:88-185`).
- Logon recovery: `AutoAdminLogon` is absent, no default autologon username/password presence was reported, and `DisableAutomaticRestartSignOn` is absent (`power_wol_7state_evidence.json:73-85`). Absence of the ARSO disable value means “not explicitly configured,” not proof of a controlled pre-logon service bootstrap; Microsoft documents unconfigured ARSO as default-enabled on supported client SKUs, but ARSO is a sign-in-and-lock mechanism, not a service startup owner.
- Scheduler: the Codex-reviewed snapshot has 61 rows, 45 active tasks, zero boot-trigger tasks, and 44 active tasks with `RestartCount=0` (`power_wol_7state_evidence.json:241-248`). The live audit agrees for the AWX recovery lane: `awxBootTriggerCount=0` (`power_wol_7state_evidence.json:187-196`). It also adds an important scope distinction: root tasks `MemHub` and `MemHubWaveRunner` do have BootTriggers under S4U (`power_wol_7state_evidence.json:198-210`), so a literal host-wide statement “zero BootTrigger tasks” is not true; the correct statement is **zero AWX/core Caddy-Spring-Ollama BootTrigger tasks**.
- `AWX-PostBootRecovery` is Ready, Interactive/Limited as user `nninn`, with LogonTrigger+TimeTrigger, `IgnoreNew`, `StartWhenAvailable`, and `RestartCount=0` (`power_wol_7state_evidence.json:213-227`). At the probe instant `LastTaskResult=267009` (`0x41301`, task running) with a next run scheduled; this is a point-in-time scheduler state, not treated as a failure (`power_wol_7state_evidence.json:228-239`).
- Runtime at probe time: Caddy 443, Java 18180/18181, Ollama 11435/11434/11438, Rule Breaker 18290, and OpenClaw/node 18789 were listening; AWX MCP 8765 was inactive. `/chat`, actuator health, Ollama tags, and Rule Breaker health returned HTTP 200 (`power_wol_7state_evidence.json:277-397`). Codex and Antigravity processes were present (`power_wol_7state_evidence.json:351-359`).

## Seven-state matrix

| # | State | Readiness verdict | Analysis |
|---:|---|---|---|
| 1 | S5 full power off | **BLOCKED_NIC_FASTSTART_AND_UNVERIFIED_EXTERNAL_PREREQS** | Windows cannot power on a truly off host. Live blockers/caveats are `EnablePME=false`, `fastStartupEnabled=true`, and unverified UEFI Wake-on-LAN/ErP/AC BACK/smart-plug state (`power_wol_7state_evidence.json:423-442`). Intel documents Enable PME for wake from shutdown; Fast Startup also means an ordinary shutdown is not a clean S5 proof. |
| 2 | S3 sleep / explicit S4 hibernate | **CONDITIONALLY_READY_NEEDS_REAL_PACKET_TEST** | S3 and S4 are supported, I211 is wake-armed, Magic Packet is enabled, PCI wake enable is true, and WakeOnLink is disabled (`power_wol_7state_evidence.json:444-467`). Intel separates standby wake from shutdown wake; `EnablePME=Disabled` is not by itself a standby-wake failure, but no sleep/hibernate or packet test was run. |
| 3 | Windows boot pre-logon | **GAP_NO_AWX_CORE_BOOT_TRIGGER** | `AWX-PostBootRecovery` is Logon/Time-triggered, not Boot-triggered; AutoAdminLogon is unset; ARSO is unset and is not a general service bootstrap owner (`power_wol_7state_evidence.json:469-513`). MemHub/MemHubWaveRunner BootTriggers do not cover the AWX core Caddy/Spring/Ollama lane. |
| 4 | Post-logon bootstrap | **READY_WITH_RESTARTCOUNT_GAP** | The interactive user post-logon lane exists and uses LogonTrigger+TimeTrigger with `IgnoreNew`; startup items include `OpenAI Codex.lnk` (`power_wol_7state_evidence.json:515-578`). The gap is `RestartCount=0`; the recurring time trigger is a compensating retry opportunity, not task-level restart-on-failure. |
| 5 | OS normal / dev services down | **READY_CURRENTLY_HEALTHY** | The canonical recovery mechanism is the boot-aware DAG and delegated launchers, not power manipulation (`power_wol_7state_evidence.json:580-653`). At probe time 443, 18180, and 11435 were listening and HTTP checks were 200, so the host was not in this failure state. |
| 6 | Codex/Antigravity only down | **READY_COMPLIANT_NOT_CURRENTLY_IN_STATE** | Backend core was independently healthy, while Codex and Antigravity processes were present; no drill was run (`power_wol_7state_evidence.json:655-680`). Recovery must not restart healthy backends and must not spawn/inject into Antigravity externally. |
| 7 | Partial server/MCP down | **READY_SCOPED_RECOVERY_CURRENTLY_NO_CORE_PARTIAL_FAILURE** | Port and HTTP probes show core health, 11434/11438/18290/18789 up, and AWX MCP 8765 inactive as on-demand evidence rather than a failure (`power_wol_7state_evidence.json:682-826`). Correct recovery is component-scoped with owner PID/port/lease verification and HOLD on foreign or ambiguous owners. |

## Pre-logon vs post-logon conclusion

Pre-logon recovery is currently limited by entry-point ownership, not by powercfg. A boot-time lane for non-user-secret core services would need a deliberately owned service/boot trigger under an account proven to read only the required configuration and certificates. User profile, OAuth, Codex, Antigravity, and other interactive-user material must remain `WAIT_LOGON`. Post-logon recovery already has an operational entry point through `AWX-PostBootRecovery`; its correct role is to attach to anything legitimate started pre-logon, validate the user environment and approved bridges, and then run the boot-aware DAG rather than duplicate service ownership.

## Remaining external validations — NOT_RUN by design

1. Inspect UEFI physically or through a vendor-supported interface: Wake on LAN, ErP, onboard LAN, and AC BACK. Do not infer these from Windows.
2. Validate PSU standby power and wired link LED behavior in S5/S3/S4, then run separate controlled Magic Packet tests for S3 and explicit S4.
3. Only after UEFI/NIC prerequisites are proven, test a clean S5 path and separately test smart-plug AC removal/restoration. Never cut power while the OS is in S3 or running as part of normal recovery.
4. Run an approved reboot/pre-logon acceptance test only after a boot-time service owner and account boundary are designed; this run did not mutate or install such a task.
