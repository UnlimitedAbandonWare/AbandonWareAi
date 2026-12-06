# AGY5 Parallel Command Campaign (2026-12-06)

Objective: make 5 concurrent Antigravity Desktop High sessions (each commanding up to SOL 6.2 x5 + Devin x20) work as one
ecosystem: stable cycle, cross-session synergy, measured throughput, efficient resource use, sustainable scale.

- Commander session: Antigravity `77e5a203-e6fb-406c-8eb1-dd5a1d658ae6`
- Base: `codex/owned-runtime-browser-restart` @ `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- Fleet manifest: `data/agent-handoff/devin-fleet/agy-ff4a9d80307275ef760a2380.fleet-progress.json`
- Shared baseline (REUSE, do not re-scan): `var/agy5-parallel-poc/baseline/baseline_7d.json`
  (sha256 FEA11012E6A9E4BC8042CEC6F58FBBC464644A3214002013DCF7D865326A9A9D, produced by `fleet_measure.py` in same dir)

## Baseline facts already established (commander, 07:30 KST)

| Fact | Value | Source |
| --- | --- | --- |
| Fleets / jobs in last 7 days | 87 / 1393 | baseline_7d.json |
| PASS / READY-never-started / FAIL / NO_RESULT | 462 / 340 / 67 / 72 | baseline_7d.json |
| Queue wait registration->start p50 / p90 / max | 335 s / 10279 s / 31161 s | baseline_7d.json |
| Devin run duration p50 / p90 | 1064 s / 2005 s | baseline_7d.json |
| PASS per hour by concurrently active fleets 1/2/3/4/5+ | 2.52 / 2.56 / 8.79 / 6.0 / 13.2 (hours 40/27/14/3/5) | baseline_7d.json |
| Top non-pass reasons | fallback_exited 57, rate_limit_no_replay 45, reallocated_to_sol62 15, work_scope_preimage_changed 11 | baseline_7d.json |
| Global Devin cap | hardCapAbsolute 20, provider ramp cap 16, perOwnerMax 20, perOwnerGuaranteed 1 | LIVE_STATE.md s1 |
| Live at 07:29 | 15 headless Devin observed, provider headroom 1 (agent-eye) | agy_turn_cockpit eye:admission |

## Confirmed defect candidate B1 (commander, code-anchored)

`scripts/devin_fleet_progress.py:1767-1781` passes `peer_occupied=0` for every fleet whose `workspaceRoot` is not under
`D:\auto\공사`; `read_live_dispatcher_capacity` (`scripts/devin_fleet_supervisor_helper.py:576-614`) returns the global
ramp CAP, not headroom. So each fleet supervisor computes headroom = 16 regardless of peers, while agent-eye
(`scripts/orch/eye/snapshot_bus.py:244-255`) counts observed headless Devin as peers (headroom 1). 37/38 recent fleets
recorded `peerOccupied=0`. With N sessions each fleet may submit up to 16 into the single dispatcher queue -> queue
inflation (p90 wait 2.9 h), stale preimages, SOL takeover pressure.

## Layout

- `sol/sol-0N-*.md` SOL 6.2 outputs (read-only sessions)
- `workers/dNN-*.md` Devin worker reports; JSON in `var/agy5-parallel-poc/dNN-*/`
- `REPORT.md` final commander synthesis
