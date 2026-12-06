# d11 orchestration skill overlap scoring (2026-12-06)

## 결론 (3줄)

상위 정본인 `demo1-agy-fleet-commander`와 고사용 lease/verification 레일은 유지하고, source→offload→swe21 및 lease→conflict 흐름은 결합 시너지로 둔다.
`demo1-symmetric-vision`↔`demo1-shared-vision-orchestrator`의 commander protocol은 120/80 수치 충돌이 있는 실질 중복이라 symmetric 쪽으로 병합한다.
`demo1-orchestra-synergy`는 사용량은 있으나 역할표가 낡아 patch, `demo1-devin-source-orchestrator`는 측정상 low-use지만 narrow trigger라 바로 retire하지 않는다.

## 범위·방법

- `실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0`. 분석/보고만 수행했다.
- 캠페인 고정 사실 재사용: 7일 fleet 87개/job 1,393개, PASS 462, queue p90 10,278.8초(`docs/ops/agy5-parallel-20261206/CAMPAIGN.md:12-23`, `var/agy5-parallel-poc/baseline/baseline_7d.json:2-23`).
- 사용량 윈도우는 baseline에 맞춘 2026-11-29 07:30~2026-12-06 07:30 KST다. 기계판독 전체는 `var/agy5-parallel-poc/d11-skill-overlap-orchestration/summary.json`이다.
- 사용량 표기: `Dskill`=Devin sessions.db의 structured skill invocation 횟수/세션, `Dexec`/`Cexec`=Devin/Codex transcript에서 보수적 python/direct-wrapper 실행 regex로 잡은 entrypoint 호출/세션, `Aread`=Antigravity 대화 DB의 direct SKILL.md read 이벤트/대화 수.
- 스캔 근거: Devin 1,505세션·103,113 tool row·2,586 skill invocation(`summary.json:44-51`), Codex 1,796 JSONL/3.56GB(`summary.json:52-60`), Antigravity 105 DB/1.42GB(`summary.json:61-69`), 카운트 해석 주의(`summary.json:70-74`).
- repo `logs/*.ndjson` bounded scan은 대상 skill/script exact hit 0이라 사용량 증거에 넣지 않았다(명령 exit 0).

## 6-bucket 분류표

| skill | bucket | overlap 0-5 | usage evidence (`Dskill`; `Dexec`; `Cexec`; `Aread`) | recommendation | 핵심 근거 |
| --- | --- | ---: | --- | --- | --- |
| `demo1-agy-fleet-commander` | keep | 4 | 0/0; 0/0; 0/0; 93/72 (`summary.json:77-92`) | keep | Antigravity main dealer 역할·단일 큐(`.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md:12-18`), multi-session 운영 절차(`.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md:56-65`), canonical engine/MCP(`configs/orchestration-legacy-registry.json:50-59`), 캠페인 재사용 지시(`docs/ops/agy5-parallel-20261206/REPORT.md:201-203`) |
| `demo1-swe21-sol-orchestrator` | combine-for-synergy | 4 | 9/9; 5/3; 128/67; 62/53 (`summary.json:93-113`) | combine | fleet 회수·exact ID·독립 수락(`.agents/skills/demo1-swe21-sol-orchestrator/SKILL.md:8-14`), manual handoff(`.agents/skills/demo1-swe21-sol-orchestrator/SKILL.md:20-28`, `docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md:72-90`), source→offload→swe21 결합 권고(`docs/ops/agy5-parallel-20261206/REPORT.md:182-184`) |
| `demo1-symmetric-vision` | merge-duplicate | 5 | 2/2; 0/0; 0/0; 11/7 (`summary.json:114-132`) | merge | 6×20=120 candidate/SSOT(`.agents/skills/demo1-symmetric-vision/SKILL.md:10-19`)와 11-field/anti-pollution(같은 파일:21-45); shared 측은 4×20=80(`.agents/skills/demo1-shared-vision-orchestrator/SKILL.md:53-60`), 중복 통합 지목(`docs/ops/agy5-parallel-20261206/REPORT.md:185`) |
| `demo1-shared-vision-orchestrator` | merge-duplicate | 5 | 1/1; 19/4; 23/9; 14/4 (`summary.json:133-151`) | merge | hub/arbiter/T1-T7/server 조정은 고유(`.agents/skills/demo1-shared-vision-orchestrator/SKILL.md:6-10`, `:22-35`, `:45-51`)지만 §5 commander pool이 symmetric과 중복·80/120 충돌(같은 파일:53-60, `docs/agents-rules/DEMO1-SHARED-VISION-ORCHESTRATION.md:48-56`) |
| `demo1-orchestra-synergy` | small-fix | 3 | 0/0; 0/0; 86/24; 3/2 (`summary.json:152-170`) | patch | signal/routing/paste 층은 고유(`.agents/skills/demo1-orchestra-synergy/SKILL.md:9-18`, `:69-81`)나 2026-10-03 역할표(같은 파일:21-38)가 12월 Antigravity main/Codex sub-dealer 구조(`configs/orchestration-legacy-registry.json:10-29`, `.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md:12-18`)와 어긋남 |
| `demo1-devin-offload-orchestrator` | combine-for-synergy | 4 | 6/6; 6/6; 177/46; 20/15 (`summary.json:171-189`) | combine | scoped spec/entrypoint/claim 책임(`.agents/skills/demo1-devin-offload-orchestrator/SKILL.md:8-18`, `:20-35`), canonical <=20 fleet validator/launcher(`configs/orchestration-legacy-registry.json:68-78`), baseline의 대량 fleet 사용(`var/agy5-parallel-poc/baseline/baseline_7d.json:2-9`) |
| `demo1-devin-source-orchestrator` | low-use-or-bottleneck | 3 | 0/0; 2/2; 11/9; 4/4 (`summary.json:190-208`) | combine | multi-seam만 one-skill-per-phase로 나누는 narrow trigger(`.agents/skills/demo1-devin-source-orchestrator/SKILL.md:8-20`, `.agents/skills/INDEX.md:1150-1164`); 실행 분해는 offload와 접점(`.agents/skills/demo1-devin-source-orchestrator/SKILL.md:22-29`, `.agents/skills/demo1-devin-offload-orchestrator/SKILL.md:20-26`) |
| `agent-scope-lease` | keep | 3 | 13/13; 280/78; 3,044/313; 38/16 (`summary.json:209-227`) | keep | 병렬 agent ownership primitive이며 VCS/편집 권한이 아님(`.agents/skills/agent-scope-lease/SKILL.md:8-20`), check→claim→verify→heartbeat→release 계약(같은 파일:28-44), cooperative 한계 명시(같은 파일:57-73) |
| `demo1-lease-conflict-autoflow` | combine-for-synergy | 3 | 5/5; 21/6; 39/19; 6/5 (`summary.json:228-246`) | combine | live/stale/orphan 분류와 release request 전문(`.agents/skills/demo1-lease-conflict-autoflow/SKILL.md:9-29`), scope-lease가 이를 자동 재시도 경로로 지시(`.agents/skills/agent-scope-lease/SKILL.md:46-56`), INDEX의 lease SSOT(`.agents/skills/INDEX.md:1-6`) |
| `awx-cooperative-verification` | keep | 3 | 45/44; 163/21; 349/29; 8/8 (`summary.json:247-265`) | keep | lease를 대체하지 않는 deferred-verification layer(`.agents/skills/awx-cooperative-verification/SKILL.md:7-16`), DEFERRED는 PASS 아님(같은 파일:18-25), writer→ticket→run-once 흐름(같은 파일:52-69), ownership 경계(같은 파일:71-84) |

## 주요 overlap 점수 근거

| pair | score | 판단 |
| --- | ---: | --- |
| commander ↔ swe21 | 4 | 둘 다 SOL/Devin 배정·exact run·독립 수락을 다룬다(`.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md:12-18`, `.agents/skills/demo1-swe21-sol-orchestrator/SKILL.md:8-14`). |
| commander ↔ offload | 4 | 둘 다 disjoint worker와 ≤20/global queue 실행을 다룬다(`.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md:31-41`, `.agents/skills/demo1-devin-offload-orchestrator/SKILL.md:12-26`). |
| swe21 ↔ orchestra | 3 | manual development handoff는 같은 Orchestra signal/paste를 쓰지만, orchestra-synergy는 더 넓은 아이디어 fanout이다(`docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md:72-97`, `.agents/skills/demo1-orchestra-synergy/SKILL.md:69-81`). |
| symmetric ↔ shared-vision | 5 | 같은 commander protocol인데 candidate pool이 120 vs 80으로 충돌한다(`.agents/skills/demo1-symmetric-vision/SKILL.md:15-19`, `.agents/skills/demo1-shared-vision-orchestrator/SKILL.md:53-60`). |
| lease ↔ lease-conflict | 3 | 일반 lease lifecycle과 conflict recovery가 맞물리지만 권한은 하나의 lease store에 남는다(`.agents/skills/agent-scope-lease/SKILL.md:46-56`, `.agents/skills/demo1-lease-conflict-autoflow/SKILL.md:18-29`). |
| source ↔ offload | 3 | source가 seam/phase 계획, offload가 delegated execution이라 upstream/downstream 결합이 필요하다(`.agents/skills/demo1-devin-source-orchestrator/SKILL.md:22-29`, `.agents/skills/demo1-devin-offload-orchestrator/SKILL.md:20-26`). |
| shared-vision ↔ coop-verify | 3 | shared-vision T1/T2는 coop writer/ticket projection을 소비한다(`docs/agents-rules/DEMO1-SHARED-VISION-ORCHESTRATION.md:20-28`, `.agents/skills/awx-cooperative-verification/SKILL.md:52-69`). |

## 해석과 권고

1. **keep**: `demo1-agy-fleet-commander`, `agent-scope-lease`, `awx-cooperative-verification`. 셋은 각각 top-level commander, ownership primitive, deferred-verification rail로 대체 불가한 고유 축이 있다.
2. **combine**: `demo1-devin-source-orchestrator`(있을 때만) → `demo1-devin-offload-orchestrator` → `demo1-swe21-sol-orchestrator`; `agent-scope-lease` conflict 시 `demo1-lease-conflict-autoflow`. 새 큐나 병행 권한을 만들지 않는다. 이 방향은 commander synthesis의 결합 시너지 권고와 같다(`docs/ops/agy5-parallel-20261206/REPORT.md:182-184`).
3. **patch**: `demo1-orchestra-synergy`의 역할표를 12월 역할 정본(Antigravity main, Codex sub-dealer, SOL x5, Devin x20)으로 갱신하고, swe21 manual handoff와의 경계를 “signal 생성/라우팅 vs exact-ID 개발 인계”로 명시한다.
4. **merge**: `demo1-shared-vision-orchestrator` §5 commander protocol 본문을 `demo1-symmetric-vision` SSOT로 흡수하고, shared-vision에는 hub/arbiter/T1-T7/restart만 남긴다. 이미 shared 문서도 symmetric을 unified SSOT로 가리킨다(`docs/agents-rules/DEMO1-SHARED-VISION-ORCHESTRATION.md:48-56`).
5. **low-use**: `demo1-devin-source-orchestrator`는 측정상 저사용이지만 active narrow trigger(`.agents/skills/INDEX.md:1150-1164`)가 있으므로 retire가 아니라 다음 multi-seam brief 발생 시 offload 연결 사용량을 다시 측정한다.

## NOT_RUN / 측정 한계

- Codex structured skill invocation count: NOT_RUN(이 corpus에서는 exec custom_tool_call만 관측돼 structured skill invocation row가 없음; `summary.json:837-847`). 대신 strict entrypoint 실행을 사용했다.
- Grok Bot transcript scan: NOT_RUN(검증한 transcript root 범위 밖). orchestra 판정은 retire가 아니라 patch로 제한했다.
- Antigravity `Aread`는 formal skill API 호출이 아니라 direct SKILL.md read receipt다. 그래도 사용 여부의 하한 증거로만 썼다(`summary.json:61-69`).
- `orchestra_paste.py`는 orchestra-synergy와 swe21 수동 인계가 공유하므로 두 row의 `Cexec`가 의도적으로 겹친다(`summary.json:70-72`).
