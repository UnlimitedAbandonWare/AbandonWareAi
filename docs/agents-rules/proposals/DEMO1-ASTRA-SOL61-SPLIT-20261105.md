# DEMO1-ASTRA-SOL61-SPLIT-20261105 — Codex 병렬 세션(Astra·SOL 6.1) 작업 분배 표 (제안)

- 상태: **PROPOSED (제안 전용)** — 적용·규칙 승격은 dot/사용자 결정. 이 문서는 읽기 전용 분배 기준이며 단독으로 실행 권한을 만들지 않는다.
- 작성: Devin (devin-dispatch run `20261105-072317_PASTE_DEVIN_dothelp-astra-sol61-split_20261105-0720_c16a92ae`, DOT 보조/버퍼 레인), 2026-11-05 KST.
- 범위: Codex 병렬 세션 간 작업 종류 → 모델 배정 + 파일 소유(충돌 방지) 기준. Devin/Grok 배정은 기존 ROLE-OPT 표를 따르고 여기선 다루지 않는다.

## 1. 근거 (확인된 파일:줄)

| 근거 | 내용 |
|---|---|
| `docs/agents-rules/DEMO1-ROUTING-TABLE.md:51` | Codex 일반 구현·검증 = `gpt-6.1-sol`, 복잡한 원인 분석·독립 검토 = `gpt-6-astra`; 기본 추론 `xhigh` (사용자 지시 2026-10-24, A/C 기본값에 우선) |
| `docs/agents-rules/DEMO1-ROUTING-TABLE.md:48` | effort high 기본, ultra는 judge·깊은 원인·같은 실패 반복만 |
| `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md:4` | CODEX-ROTATION: Codex 쓰기 세션 최대 3(파일 비겹침 lease) + 읽기 전용 판정 1, 상시 병행·rotation |
| `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md:9` | dispatcher 기본 영구 `gpt-6.1-sol`; Astra = `-Model gpt-6-astra` 명시 시에만 |
| `docs/agents-rules/DEMO1-ROLE-OPT-20261018.md:33` | 같은 hot file(app.js, index.html, ConversateSessionService.java, ConversateCloudStt.java, receiver.js)은 창마다 writer 1명; 열린 CLAIM/lease 겹침 브리프 발행 금지 |
| `docs/agents-rules/DEMO1-ROLE-OPT-20261018.md:25` | dot/Codex = 판정 큐 + 서버·클라 얽힘 heavy + 사용자 직접 배정(시작 전 채널 CLAIM) |
| `docs/agents-rules/DEMO1-CODEX-PARALLEL-LANES.md:4` | 병렬 시 `codex_lane_plan.py` → lane-`<id>`.txt → `codex_parallel_preflight.py --goal-key --lane --scope`(OWNER/VERIFIER/TAKEOVER/WAIT) → claim + `codex_lane_quota.py` → `codex_lane_integrate.py check` |

## 2. 작업 종류 → 모델 분배 표

| # | 작업 종류 | 배정 | 이유 | 예상 토큰(추정) |
|---|---|---|---|---|
| 1 | 교차계층 원인 추적(서버→브리지→렌더 등, 증상은 있으나 실패 지점 불명) | **Astra** | §D "복잡한 원인 분석" 영역; 숨은 조건 탐색 | 60–120K |
| 2 | 판정 큐 독립 검수(타 에이전트 DONE 주장 vs diff/로그 대조 → VERIFIED/BLOCKED) | **Astra** | §D "독립 검토" 명시; 판정 SLA 60분(ROLE-OPT R6) | 20–50K |
| 3 | 같은 실패 2회+ 반복·아키텍처/설계 판단(triad) | **Astra (ultra)** | §C.4 ultra = judge·깊은 원인·반복 실패 | 50–100K |
| 4 | diff 리뷰·보고서 정합성 감사(완료 주장 ↔ 실제 변경 대조) | **Astra** | 독립 검토 성격의 읽기 작업 | 20–40K |
| 5 | 1~3파일 file:line 고정 수정 + focused 테스트 RED→GREEN | **SOL 6.1** | 일반 구현·검증 = sol 기본(§D) | 15–40K |
| 6 | 명확한 컴파일/테스트 에러 수정(에러 메시지가 원인을 지목) | **SOL 6.1** | 원인 확정 상태, 패턴 수정 | 10–30K |
| 7 | 읽기 전용 상태 분류(`g2_stage_status.ps1`·`var/rag-launcher/LATEST.json`·로그 표화) | **SOL 6.1** | 정형 읽기·추출 | 5–15K |
| 8 | 단위 테스트·fixture 추가(기존 패턴 복제, 새 설계 없음) | **SOL 6.1** | 반복 패턴 구현 | 10–30K |
| 9 | 문서·wiki·규칙 초안 작성/갱신 | **SOL 6.1** | T-L 등급(ROLE-OPT R8a), 가벼운 쓰기 | 10–25K |
| 10 | 절차 실행(lease/preflight/claim, journal·checkpoint, 채널 한 줄) | **SOL 6.1** | 고정 절차, 판단 불필요 | 5–10K |
| 11 | 재기동 후 Verify/smoke 결과 판독 + 보고 | **SOL 6.1** | 정형 판독(200/exit/카운트) | 5–15K |
| 12 | 대량 로그 → 이벤트 시퀀스 표(증거 수집만, 원인 판단 제외) | **SOL 6.1** | 추출 작업; 원인 판단 필요 시 Astra로 에스컬레이션 | 10–30K |

- 공통 기준: 원인이 이미 확정됐거나 절차·추출·정형 검증이면 **SOL 6.1**; 실패 지점·인과·설계 판단이 남아 있거나 타 에이전트 산출물의 독립 검수면 **Astra**. SOL 세션에서 원인 추적이 2회 실패하면 Astra로 넘긴다(§C.4 반복 실패 → ultra/Astra).
- 어떤 모델도 지정 모델 불가 시 조용한 하향 대체 금지(ROUTING-TABLE.md:52).

## 3. G2 답변 전달 디버깅 예시 분배 1세트

상황: Codex가 Astra(무거움)+SOL 6.1(가벼움) 병렬로 "G2 답변 전달" 디버깅 중. 도구: `scripts/g2_stage_status.ps1`(읽기 전용 stage 뷰어).

| 세션 | 역할 | 담당 | 파일 소유(충돌 방지) |
|---|---|---|---|
| Astra-1 (쓰기) | 전달 체인 end-to-end 원인 추적(stage 이벤트 ↔ 서버 응답 ↔ 렌더 불일치) + 최소 패치 | 표 #1·#3 | preflight로 확정된 실패 seam 파일만. seam이 hot file이면 해당 창의 writer 1명 원칙으로 순차 배정 |
| SOL-1 (쓰기) | stage status·로그 표화 + 회귀 fixture/focused 테스트 추가 | 표 #7·#8·#12 | `var/`·test fixture·문서 등 Astra-1 소유와 **비겹침** 경로만 |
| SOL-2 (읽기 판정) | Astra-1 패치 diff 독립 검수 → `VERIFIED|BLOCKED|DECIDE` 한 줄 | 표 #2·#4 | 쓰기 없음(읽기 전용 판정 슬롯, ECONOMY:4) |

- 시작 전 공통: `codex_parallel_preflight.py --goal-key g2-answer-delivery --lane <plan/id> --scope <paths>` 실행 → OWNER 확인 뒤 claim(PARALLEL-LANES:4). 세션당 lane-`<id>`.txt 머리말.
- 18180 GET/Verify 판독·재기동 반영 확인은 SOL-1이 담당(표 #11); 재기동 자체는 창 소유자 1명만.

## 4. 충돌 방지 규칙 요약 (기존 규칙 인용, 신규 아님)

1. 쓰기 세션 최대 3 + 읽기 판정 1(ECONOMY:4); 같은 파일·디렉터리 lease 비겹침 필수.
2. hot file(app.js, index.html, ConversateSessionService.java, ConversateCloudStt.java, receiver.js) writer = 창마다 1명(ROLE-OPT:33).
3. 사용자/부모 직접 배정 작업도 쓰기 전 채널 CLAIM 1줄(파일 목록) → Grok은 겹치는 Devin 브리프를 RETIRE(ROLE-OPT:34).
4. 겹침 발견 시: `demo1-lease-conflict-autoflow`로 live/stale/foreign 분류, 대기 세션은 WAIT 판정 존중(PARALLEL-LANES:4).

## 5. 적용 조건·되돌리기

- 이 표는 **제안**이다. 채택 시 dot가 판정 큐/채널 DECISION으로 확정하고, 기존 라우팅 표(DEMO1-ROUTING-TABLE §D)와 충돌하는 항목이 있으면 RULE-SUPERSEDE-LEDGER 절차를 따른다.
- 되돌리기: 이 파일 삭제(신규 파일, 기존 규칙 변경 0). 토큰 수치는 관측이 아닌 추정 — 채택 전 `var/codex-opt-*/measure` 실측으로 보정 권장.
