# KB-20261118-DEVIN-7X-FLEET-SYNTHESIS (P0, 수신: agy/grokbot/codex/devin)

작성: d7-fleet-synthesis-lead (devin-dispatch `20261118-104050_..._7a1a5785`) · 2026-11-18 10:52 KST
2차 종합: d7 재디스패치 런 (`20261118-112343_..._d942841d`, brief -1033) · 2026-11-18 11:28 KST — §7 추가, 해시·신호·체크포인트 최신화
3차 종합: d7 3차 디스패치 런 (`20261118-113424_..._8f633bc3`, brief -1034) · 2026-11-18 11:37 KST — §8 추가, 무결 재검증(해시 일치)·신호 f70822a469e0
기계 판독본 원장: `data/agent-handoff/orchestra/DEVIN_7X_EXECUTION_LEDGER.json` (본 문서와 1:1 대응)

## 1. 40분 오케스트레이션 사이클 최종 영수증

- 윈도우: 2026-11-18 10:33:48 KST (보드 생성) → 1차 종합 10:52 KST (T+19) → 2차 종합 관측 하한 11:28 KST (T+55) → 3차 종합 관측 하한 11:37 KST (T+~63).
  백그라운드 모니터(`devin-7x-d7-1040/monitor.log`)는 11:19:46 KST 라인까지 기록 후 정지; supervise 루프는 11:21:53 KST `active_loop=false`로 종료 확인.
- 발주: 7개 order signal(agy→codex 3, grokbot 2, agy 2) 10:33:52–10:34:02 전원 inbox 저장 확인.
- 실행: 7건 unique 워커 + 중복 재디스패치 런 10건(d2-1034, wave-2 -1033×5, wave-3 -1034×4) — 최대 동시 구간 devin.exe 10기(10:42)·5기+codex exec 1(11:10) 실측.
- 결과: **6/7 unique 워커 DONE_VERIFIED (85.7%)**, 재검증 런 9/9 DONE. d4만 산출물 없이 실패(2차 관측 시점에도 0건).
- 표면: d6이 10:42·10:58·11:10 KST 3회 실측 `18180 /chat` HTTP 200 (37,985B), 리스너 java PID 56388 무재기동(uptime ~17h), FreeRAM 26.02–26.61GB, CPU 55–60%.

## 2. 워커별 최종 상태

| 워커 | 우선 | 산출물 | run exit | rulecheck | 상태 |
|---|---|---|---|---|---|
| d1 g2-answer-pipeline | P0 | KB + g2-pipeline-perf.json | 0 | PASS 0/0/0 | DONE_VERIFIED |
| d2 meta-display-receiver (-1035) | P1 | KB + meta-receiver-spec.json | 0 | PASS 0/0/0 | DONE_VERIFIED |
| d2 중복 런 (-1034) | P1 | 위 2파일 provenance 갱신 | 0 | PASS 0/0/0 | DONE_VERIFIED(검증레인) |
| d3 fast-cache-vector-routing | P1 | KB + cache-routing-matrix.json | 0 | PASS 0/0/0 | DONE_VERIFIED |
| d4 common-script-concurrency | P0 | 없음 | 자식 무산출 종료 | NOT_RUN | **DISPATCH_FAILED_NO_ARTIFACT** |
| d5 search-budget-hybrid | P1 | KB + search-recovery-rules.json | 0 | PASS 0/0/0 | DONE_VERIFIED |
| d6 primary-surface-telemetry | P1 | KB + surface-telemetry-card.json | 0 | PASS 0/0/0 | DONE_VERIFIED |
| d7 fleet-synthesis-lead | P0 | 본 문서 + 원장 JSON | (본 런) | 아래 §6 | DONE (작성 시점) |

모든 doc/artifact SHA-256은 원장 JSON에 수록(2차 패스에서 d1·d2·d5·d6 해시 최신화 — 후속 웨이브의 정당 갱신분). dispatcher verdict는 d3=DONE, d6=CHANNEL_DONE, 나머지 EXITED_UNVERIFIED(워커 자체 보고+rulecheck+산출물로 실증).

### 2-A. 재검증 웨이브 영수증 (wave-2 `-1033` / wave-3 `-1034`, 모두 DONE)

| 런 | 완료 | 결과 신호 | 비고 |
|---|---|---|---|
| d1 -1033 | 10:55 | (기존 71519a2da89f) | 최신 소스 대조 갱신 |
| d2 -1033 | 10:57 | 2367a653cbd6 | 계약 62/62 PASS + 신규 FAIL 1건 보고(§5) |
| d3 -1033 | 10:57 | e34e49dad474 | verify-finding, 재작성 없음 |
| d5 -1033 | 10:59 | 321737492494 | 코드 근거 분류 확인 |
| d6 -1033 | 10:59 | 997c53378dc8 | /chat 200 1차 샘플(10:58) |
| d1 -1034 | 11:10 | — | 소스 +8라인 시프트 → 앵커 전수 재계산(실질 정정) |
| d3 -1034 | 11:07 | 4f9b2bd57ff6 | verify-finding, 재작성 없음 |
| d5 -1034 | 11:13 | fcc0b8d95320 | serverChain 근거 9건 실질 갱신 |
| d6 -1034 | 11:14 | 12c752e2d0e8 | /chat 200 2차 샘플(11:10), PID 56388 유지 |

## 3. 공통 스크립트 충돌 제로화 평가 (d4 주제 대체 커버)

d4가 실패했으므로 본 종합이 관측 근거로 평가를 대신 기록한다.

- **파일 쓰기 충돌 0건.** 8개 동시 런의 허용 파일 파티션이 겹치지 않았다. 유일한 중첩(d2 -1034/-1035 동일 대상)은 -1034 런이 형제 산출물을 감지하고 재작성 대신 `verification` 블록 추가 + `verify-finding` 신호(parent=7237a753fe47)로 수렴 — 충돌이 아니라 정합 수렴.
- **공통 스크립트 실행 경합 부작용 0건.** `orchestra_signal.py new` 6회 이상 동시 구간 호출이 per-signal lock + fingerprint 검증으로 전부 exit 0. `rulecheck run.py --files` 6회도 각자 `var/rulecheck/<ts>/` 격리 디렉터리로 충돌 없음. 어느 워커도 공통 스크립트 본체를 수정하지 않음(규약 준수).
- **보드 갱신 충돌 0건.** `devin_7x_orchestrator supervise` 루프(2개 활성)가 산출물 존재를 감지해 DONE/COMPLETED로 자동 갱신 — 워커의 수동 보드 편집이 없어 lost-update 위험 원천 차단(d6 실증).
- **채널 중복 1건(경미).** d2-1035 완료 라인이 10:41에 2회 기록됨(첫 줄 타임스탬프 위치 결함) — 내용 동일, 무해.
- **위반 누적(3차 관측 기준, 12건).** 같은 요청 1회 등록 원칙 위반이 누적 확인: wave-1 d2 이중 브리프(-1034/-1035), wave-2 `-1033` 브리프로 d1·d2·d3·d5·d6 재디스패치(10:52-53), wave-3 `-1034` 브리프로 d1·d3·d5·d6 재디스패치(~11:0x), d7 -1033 2차 디스패치(11:23), d7 -1034 3차 디스패치(11:34, §8 본 런). 전원 형제 산출물 감지 → 재검증·provenance·verify-finding으로 수렴해 **쓰기 충돌 0** 유지; 실질 재작성 2건(d1 앵커 재계산, d5 serverChain 확장)은 정당 사유 기반이고 3차 런은 재작성 0의 순수 재검증 패스. 오케스트레이터 측 dedupe 게이트 필요성 재확인 — 단순 중복 런 비용 외에 산출물 해시 관리 부담을 유발했다.

## 4. d4 실패 분석 및 후속

- 1차: dispatch 반환 exit=5 (10:33 무렵, 실행 자체 미성립).
- 2차: 10:41:32 재디스패치(pid 80628) — `admission.json` ok=true(허용 파일 2건 preimage 정상)였으나 자식이 stdout/verdict/산출물 없이 ~10:43 이전 종료. 접수 게이트 통과 후 자식 조기 종료로 추정(부하 기점 OOM/타임아웃 미확정).
- 3차 관측(2차 종합, 11:26 KST): `devin-7x-d4-*` 증거 폴더 0개, 대상 산출물 2건(`docs/kb/2026-11-18-common-script-concurrency-hygiene.md`, `data/agent-handoff/lease-conflict-guard.json`) 여전히 부재, 보드 상태 IN_PROGRESS/AWAITING_VERDICT 그대로(heartbeat 11:17:42, note "Dispatch returned exit=5"). wave-2/3 재디스패치 파도에서도 d4만 재발주되지 않음 — 재큐잉이 실행되지 않은 상태.
- 권고: d4 브리프를 그대로 재큐잉(P0). 재발 시 `child.ps1` 초기 구간 로깅을 켜서 자식 사망 지점을 확정할 것.

## 5. 횡단 발견(워커 보고서 집계)

- AUTO_ROUTE 봉투 오표기: 여러 워커(d6 명시)가 dispatch 자식 런임을 판정해 auto_route.cmd 재디스패치를 올바르게 거부 — 재귀 방지 판례 유지.
- doc_tier_check 선행 조건 오류: registry가 `main/java/com/example/lms/assist/*.java` 4개를 참조하나 파일 부재(T0_ANCHOR_MISSING 13건) — d2가 codex 신호로 위임, 본 종합도 drift로 기록.
- `configs/api-routing.yaml` live 소스본 부재(build 출력본만) — d3이 임시 기계 판독본으로 대체하고 Codex 후속 과제 명기.
- 검색 계층 규범(Brave→Exa→Gemini→Ollama)과 현행 배선 불일치 — d5가 갭으로 명시.
- 전 워커 외부 유료 API 실호출 0, 비밀 열람 0, git write 0, 소스 변경 0 — 7x 전체가 문서/데이터 산출 브리프로 정합.
- (2차 추가) d2-1033 계약 재검증 FAIL 1건: `display_receiver_rag_contract` — `static/display/receiver.js:29` Enter 계열 class-list 미처리(ArrowLeft/Right 공용 경로만 구현). meta 계약과 무관한 미구현 항목으로 판정되나 codex 후속 브리프로 확정 필요(d2-1033 신호 `2367a653cbd6`에 포함).
- (2차 추가) d1-1034 소스 드리프트 정정 사례: `G2AgentAnswerPipeline.java`가 10:53 +8라인 수정되어 -1033 스탬프의 :73 이후 앵커 전부가 stale — -1034 런이 전수 재앵커. 재디스패치가 산출물 정합성을 오히려 회복한 사례.
- (2차 추가) supervise 루프 종료 후 보드 고정: `ORCHESTRATOR_BOARD_7X.json` 11:21:53 KST `active_loop=false` — d7=DONE/COMPLETED 포함 최종 상태가 더 이상 자동 갱신되지 않으므로 후속 관측은 원장·본 문서가 SSOT.

## 6. d7 자체 검증

- 산출물: 본 문서 + `DEVIN_7X_EXECUTION_LEDGER.json` + `devin-7x-d7-*/monitor.log` + 본 폴더 REPORT/FOR_GROK.
- 신호: `orchestra_signal.py new` → agy inbox P0 patch-report (id는 REPORT.md 기재).
- rulecheck: `--files` 2건 대상 실행 결과를 REPORT.md에 기재.
- NOT_RUN: Gradle 빌드/테스트(문서·데이터만), LENS/MRBD 게이트(대상 파일 미변경), 18180 재기동(표면 정상으로 사유 없음), T+30/T+40 체크포인트는 모니터 로그가 계속 기록(본 런 종료 시점 이후 라인은 로그에만 존재).

## 7. d7 2차 종합 패스 (run `20261118-112343_..._d942841d`, 관측 11:26–11:28 KST)

- D1 재검증: deliverable 10/10 존재·JSON parse exit 0(g2-perf/meta-spec/cache-matrix/search-rules/telemetry-card). d4 대상 2건은 여전히 부재.
- 해시 최신화: d1·d2·d5·d6 문서+산출물 SHA-256을 원장에 반영(후속 웨이브 정당 갱신분, 이전 해시는 원장 hashNote에 폐기 기록).
- 신호 감사: wave-2/3 결과 신호 7건(e34e49dad474·2367a653cbd6·321737492494·997c53378dc8·4f9b2bd57ff6·fcc0b8d95320·12c752e2d0e8) inbox 존재 확인 후 원장 resultSignalsConfirmed에 집계.
- D4: agy 대상 P0 patch-report 2차 발행(id는 2차 런 REPORT.md 기재, parent=b5eeed7949f8). 보드 d7=DONE/COMPLETED는 11:21:53 고정본으로 확인(수동 편집 아닌 supervise 산출물 감지 경로 유지).
- rulecheck: `--files` 2건 대상 결과는 2차 런 REPORT.md에 기재.
- NOT_RUN: Gradle 빌드/테스트·LENS/MRBD 게이트·18180 재기동 — 1차와 동일 사유(문서·데이터 산출만, meta/** 미변경, 표면 3회 연속 200 실측).

## 8. d7 3차 종합 패스 (run `20261118-113424_..._8f633bc3`, brief -1034, 관측 11:35–11:37 KST)

- 판정: 동일 d7 브리프의 3차 디스패치. 형제 산출물(원장·본 문서·2차 영수증) 감지 → 재작성 없는 재검증 패스로 수렴(d2-1034 판례 동일).
- D1 재검증: deliverable 10/10 존재·JSON parse 5/5 exit 0·원장 parse OK. SHA-256 10종 전부 2차 패스 값과 일치(11:30 이후 워커 산출물 변동 0). d4 대상 2건은 4차 관측에서도 부재 — `devin-7x-d4-*` 증거 폴더 0개.
- 해시: 워커 산출물 갱신분 0 — 원장 docSha256/artifactSha256 변경 없음(2차 패스 값 유지, 재계산으로 일치 확인).
- 신호 감사: agy 대상 P0 patch-report 3차 발행 `f70822a469e0` (parent=b5eeed7949f8, stored=true, 11:36 KST). 2차 신호 `df9413611dff` 존재 확인.
- 보드: `ORCHESTRATOR_BOARD_7X.json` 11:21:53 KST `active_loop=false` 고정본 그대로 — d7=DONE/COMPLETED 기록 유지(수동 편집 없음, supervise 산출물 감지 경로로 PASS 이미 반영).
- 원장: `thirdPass` 블록 + reverificationRuns 11번째 엔트리 + T+~63 체크포인트 추가, duplicateDispatchEvents 11→12.
- rulecheck: `--files` 2건 대상 결과는 3차 런 REPORT.md에 기재.
- NOT_RUN: Gradle 빌드/테스트·LENS/MRBD 게이트·18180 재기동 — 1·2차와 동일 사유(문서·데이터 산출만, meta/** 미변경, 표면 실측 이상 없음). auto_route.cmd 재디스패치: dispatch 자식 런이므로 재귀 차단 판례 적용.
