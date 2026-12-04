---
name: demo1-session-preflight-cockpit
description: "Use at Codex/Desktop session or task start — ONE fast read-only call merging vibe_preflight + agent_scope_lease who + dot_tool_pick + vibe_cockpit + memsync status · 세션 시작 통합 프리플라이트"
---

# 세션 시작 통합 프리플라이트 (turn-start cockpit)

세션/태스크 시작의 5종 점검(vibe_preflight, vibe_cockpit, `agent_scope_lease.py who`, dot_tool_pick, memsync/checkpoint 확인)을 **한 번의 읽기 전용 호출**로 합친다. 통상 1초 내외. 기본 출력은 `--for-codemode` ≤900B 다이제스트 — Codex/Sol/Code-Mode 표준 시작 경로.

## 사용법 (토큰 다이어트 표준 호출)

```powershell
python -B scripts\codex_turn_start_cli.py --ask "<작업 한 줄>" --for-codemode
```

- `--ask ASK` — in-process `dot_tool_pick.pick` 다이제스트(intent·skill·primaryCommand). `--for grok|devin|codex|agy`로 에이전트 변형(기본 codex).
- `--for-codemode` — `cm-start`/`pick`/`sync`/`dvm`/`diet`/`warns` 4~5행 ≤900B. 사람이 읽을 때만 `--compact`(≤25행) 또는 `--json`(전체 리포트 `checks.*`+`warnChecks`+`elapsedMs`).
- `--target PATH[,PATH..]` — 편집 예정 경로의 `fast_conflict_decision` 겹침 판정(관찰 전용; claim은 `agent_scope_lease.py claim`으로 별도).
- 기타: `--skip-memsync`, `--checkpoint`(옵트인 4초 예산), `--check-live`(GET 프로브), `--timeout/--live-timeout/--root/--codex-home`.

## 판독

- 각 체크는 `ok|warn|skip` + `reason`으로만 보고. 종료 코드 0=리포트 생성, 2=인자 오류뿐.
- `dvm=`/`devin-model` 행 = **multi-model fleet status**: `devin-dispatch/ratelimit-cooldown.json`의 `swe-2-1-max`/`swe-2-max`/`swe-2-flash-max` 쿨다운 및 Free 창 만료(`2026-12-09 17:00 KST`, 24시간 전 `EXP24H` 경고). `CD`=쿨다운 중 → devin-sub 배정 시 검증된 Free 레거시(`swe-2-max`/`swe-2-flash-max`) 우선(유료/Ultrafast 금지). `picked`=현재 선택 모델, `globalCD`=전역 쿨다운.
- `ctxPack.check`: `FRESH`(재사용) · `STALE`/`MISSING`(`--refresh-if-stale` 또는 `--write`) · `UNKNOWN`(`python -B scripts/build_codex_context_pack.py --digest`로 상태 먼저 판정).
- `diet=` 토큰 다이어트 힌트가 다음 행동(쿨다운 라우팅, `devin_sub_wait`, `--write`, `--digest`, batch read)을 이미 제시 — 그대로 따른다.
- `spring=` 행이 출력되면 Spring/Gradle/포트 사이클 작업으로 감지된 것이므로 `--help` 재탐색 없이 `python -B scripts\codex_triage_cli.py spring <plan|freshness|port-owner|diagnose|cycle-dry-run>` 통합 명령을 바로 사용한다.
- `targetDecision.allowed=false`면 `agent_scope_lease.py check --path <t>`로 autoflow 계획 확인 후 claim 명시 실행.
- 기본 실행(`--check-live` 미지정)은 `cockpit.chat.status=not-run`으로 HTTP GET 프로브를 건너뛰며, `--check-live` 지정 시에만 `preflight`가 단일 HTTP GET을 수행한다.

## 토큰 다이어트 후속 (필요 시에만, 표준 경로)

- 다중 파일 읽기/슬라이스는 N회 개별 read 대신 1회: `python -B scripts\codex_batch_exec.py --slice PATH:START[:END] [--slice ...] --max-bytes 20000` (`--exists`, `--hashes`, `--slices-json`, `--compact` 지원).
- stale CONTEXT_PACK 자동 갱신: `python -B scripts\build_codex_context_pack.py --write` — 팩 재생성. 읽기 전용 판정은 `--check`/`--digest`(fresh=exit 0, stale=exit 3).

## 불변 조건

- 순수 관찰 도구: 리스·저널·memsync 상태를 변경하지 않으며, 단 리스 요약 조회 시 캐시 미스 상태면 `var/agent-leases/status-snapshot.json`을 갱신할 수 있다(캐시 읽기·쓰기를 모두 건너뛰려면 `$env:AWX_SCOPE_SNAPSHOT = '0'` 설정, 단독 `agent_scope_lease.py` 조회는 `--no-cache` 사용). `memsync.py tick --agent dot --print` 의식과 scope claim은 필요 시 별도 명시 실행.
- `.env*`·`.secrets`·`auth.json` 등 비밀 파일을 열지 않고, 포트 18180/18181/18182/18190/18191/18192를 기동·정지하지 않는다(`--check-live`는 GET 프로브일 뿐).
- `--checkpoint`는 기본 꺼짐 — 최근 주기 checkpoint.json의 읽기 전용 점검이 필요할 때만 사용.
