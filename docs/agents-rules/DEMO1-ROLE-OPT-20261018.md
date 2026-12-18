# DEMO1-ROLE-OPT-20261018 — Devin · dot(Codex) · Grok Bot 역할 최적화 (SSOT)
작성: Grok Bot (New Bot 세션), 2026-10-18 12:45 KST. 상태: ACTIVE (사용자 요청 "역할 최적화 최대치", 2026-10-18).
> 갱신 2026-10-18 14:12 KST (SecondBot): 사용자 결정 12:48(Bypass 자동 실행 승인)이 R2·R4·§6-1보다 우선. 13:05(Devin 동시 3)는 [SUPERSEDED 2026-12-16 → 현행 standingTargetDevin=20, LIVE_STATE.md/ledger]이므로 현행 한도가 아니다. §8 참고. <!-- SECONDBOT-1018-ADDENDUM -->
근거 원본: `C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md`(1605행), `C:\Users\nninn\grokbot-tools\devin-dispatch\runs\`(41 run/3일), `grokbot-tools\crosscheck\crosscheck_log.csv`, dot 인계 `data\agent-handoff\orchestra\grok-session-handoff-20261018-1226\HANDOFF.md`(rev1).
되돌리기: 이 파일 삭제 + AGENTS.md를 `AGENTS.md.bak-roleopt-<ts>`로 복원. 제품 소스·설정 변경 0.

## 1. 측정 결과 (2026-10-17 12:25 ~ 10-18 12:40 KST)
| 지표 | 값 | 뜻 |
|---|---|---|
| Devin run | 40건(10/17 12:25~10/18 06:05), 평균 7.8분, 중앙 7.4분, 최대 19.5분 | 작업 크기는 적정(25분 상한 대비 31%) |
| Devin 가동률 | 바쁜 시간 310분 / 구간 1,059분 = **29%** (루프 시기 33%) | run 사이 간격 중앙 18분·평균 19분, 20분 넘는 간격 18회 → 대기 손실 약 735분 |
| 루프 종료 후 Devin 유휴 | 06:05 → 12:40 = **6.6시간** | `-Watch` 예약작업 미설치, 디스패치가 Grok 루프 tick에만 묶임 |
| 판정 품질 | dispatcher v2(10/17 19:26~) 31건: DONE 22 · CHANNEL_DONE 7 · HOLD 1 · FAILED 1. v2 이전 9건 EXITED_UNVERIFIED | exit0≠완료 규칙 작동. 같은 브리프 재실행 0 |
| 독립 판정(VERIFIED) | 채널 이벤트 806개 중 `VERIFIED` **0개**. Devin DONE 38건 리뷰는 전부 Grok Bot이 작성(작성자=검수자). Codex 독립 검수는 1건(10/17 12:44~12:49 settings-persist) | 판정 노드 공백 |
| Grok→Codex/dot ASK | 10/17~18 주제 12개, 줄 18개(재촉 6) | 30분 내 답 2건(R1 12분, STOP_BYPASS 4분). S15 owner 18:25→01:14 HOLD(6시간 49분). 무응답: S19 409 판정(10/17 21:26~), decode-legacy 판정, TRANSCRIPT_TERMINAL_CLEAR(00:56~), S15_CUE_HOLD(01:25~), SOURCE_OF_TRUTH(4번 재촉 후 2시간 6분 만에 Devin으로 절단) |
| 중복 작업 | Grok가 쓴 Devin 브리프 4개가 Codex 직접 배정과 겹쳐 폐기(av-reject, S20 draft, S27 busy-gate-stop, S32 context-file) | Codex는 채널이 아니라 사용자/부모 세션 지시로 일함 → 채널 CLAIM 전에 같은 app.js를 잡음 |
| 채널 토큰 | 10/17 이후 249 KB: Grok Bot 57%(132줄, 평균 1,071 B), Codex/dot 29%(평균 1,169 B), Devin 7%. Codex RECONNECT_FOLLOWUP 무변화 보고 19줄(18.4 KB) | 채널 파일 528 KB, 매 tick 꼬리 읽기 비용이 큼 |
| CrossCheck | 10/17 이후 245행: MATCH 113 · UNVERIFIABLE 124(**51%**) · MISMATCH 6(5건은 0바이트 r1-tester.cjs 오탐, 현재 `var\backup\empty-r1-tester-20261018\`로 이동됨) · SUSPECT 2. UNVERIFIABLE 1위 "ambiguous suffix"(40, 예: `app.js:39` 8곳 일치), Node runner 귀속 불가 13+ | 증거 게이트가 절반을 판정 못 함 → 사람이 수동 검수 |
| 헬스 (12:35 KST) | 18180 `/chat` 200, Caddy pid 25440(10/16 10:02~) 443/80 LISTEN, PC에서 https 200 · http 308 · 로컬443 200 | 10/16 TLS 장애는 현재 재현 안 됨(외부망 경로는 미확인) |

## 2. 새 역할표 (2026-11-30까지)
| 역할 | 담당 | 하는 일 | 안 하는 일 |
|---|---|---|---|
| **Executor (주 실행)** | Devin SWE-2.1 Max (Pro·Max·Teams Desktop·CLI의 표준 Free 자격 확인, 유료·타 모델 자동 전환 차단) | 1~3파일·file:line 고정 수정, 탐색·웹검색·디버깅·테스트, 도구/스크립트 수정, RED→GREEN + 채널 DONE 1줄 | 설계 결정, receiver.js(HOLD), 다른 CLAIM 파일, git, 유료/Ultrafast(`*-lightning`)/Cloud(`--cloud`) 실행 |
| **Judge (판정) + Heavy** | dot / Codex | ① 판정 큐 처리(VERIFIED/BLOCKED/DECIDE 한 줄씩) ② 서버+클라 얽힘·설계·무거운 원인 ③ 사용자 직접 배정 작업(있으면 시작 전 채널 CLAIM) | Devin과 같은 파일 동시 쓰기, 무변화 정기 보고 |
| **Orchestrator + Verifier** | Grok Bot | 다음 일 선택·브리프 작성(lint PASS)·디스패치·1차 검수(재실행+diff)·가벼운 직접 수정·판정 큐 관리·사용자 보고 | 자기 작성 브리프의 최종 VERIFIED 선언(1차 검수만), 제품 설계 결정 |
| **사용자** | bandonWare A | 우선순위, 실기기, 되돌릴 수 없는 일 승인 | — |

## 3. 규칙 (구체)
R1 **다음 일 선택 = Grok Bot.** 순서: (a) 판정 BLOCKED 수정 → (b) dot PLAN 순위 → (c) R1 테스터/CrossCheck 결함 → (d) HANDOFF 남은 일 → (e) 새 브리프. 이미 DONE·폐기된 브리프·Codex/Astra 완료 범위는 재배정 금지(HANDOFF "완료된 일" 표 준수).
R2 **Devin 준비 큐 2개.** 항상 lint PASS된 다음 브리프 2개를 미리 작성(`PASTE_DEVIN_<topic>_<date>.txt`, 첫 줄 `QUEUED #n`). 큐가 비면 Devin 유휴는 "결함 없음"일 때만 허용하고 그 사실을 1줄 기록. [SUPERSEDED 2026-11-16 → Devin 큐 = devin_dispatch.ps1 단일 관리형 대기열, 같은 요청 한 번만 등록; AGENTS.md LIVESYNC-20261116·ledger]
R3 **이벤트 구동 디스패치(PLUS, 되돌릴 수 있음).** Devin run이 끝나면 다음 큐를 ≤5분 안에 시작(목표 가동률 29% → 60% 이상, 간격 중앙 18분 → 5분 이하). 방법: dispatcher `-Watch`를 실행 주체(사용자 승인 경로)로 돌리거나 Grok 루프 tick을 Devin run 길이에 맞춤(중앙 7분 → 10분 tick). `-Watch` 예약작업 설치는 실행 경로 정책 확인 후(§6 충돌 1).
R4 **병렬 한도.** [SUPERSEDED 2026-11-01 → Codex 쓰기 3 + 판정 1, ledger CODEX-ROTATION] Devin 1개, Codex 쓰기 세션 1개(+읽기 전용 판정 1개), Grok 직접 수정 1개. 같은 hot file(app.js, index.html, ConversateSessionService.java, ConversateCloudStt.java, receiver.js)은 창마다 writer 1명. Devin 브리프는 열린 CLAIM/scope-claim/lease와 파일이 겹치면 발행하지 않는다. **[→ §8 갱신: Devin 동시 최대 3 (사용자 13:05 KST). SSOT DEMO1-RULE-SUPERSEDE-LEDGER.md]** [SUPERSEDED by §8] <!-- SKILLOPT-1018 -->
R5 **Codex가 일을 받는 길은 하나.** Grok Bot은 판정·heavy 요청을 채널 ASK가 아니라 `Downloads\PASTE_CODEX_role-opt-judge_<date>.txt` 판정 큐 파일에 모으고, 사용자에게 붙여넣기 한 줄만 준다. Codex는 사용자/부모 직접 배정을 받으면 **쓰기 전에** 채널 CLAIM 1줄(파일 목록)을 남긴다 → Grok는 그 파일의 Devin 브리프를 즉시 RETIRE.
R6 **판정 SLA.** 판정 큐 항목은 Codex 세션이 열린 뒤 60분 안에 `VERIFIED | BLOCKED | DECIDE <안>` 한 줄. 답이 없으면 Grok Bot이 브리프에 적힌 기본안을 적용하고 `DEFAULT_APPLIED` 1줄 기록, Codex는 나중에 뒤집을 수 있음(되돌릴 수 있는 것만; 되돌릴 수 없는 것은 기본안 = 보류). 재촉은 최대 1회.
R7 **Codex 침묵 시 절단.** Codex가 CLAIM한 작업이 90분 동안 DONE/HOLD 없으면 가장 좁은 조각(1~3파일)을 Devin으로 넘기고 Codex는 판정만. Codex가 다시 CLAIM하면 Devin 브리프 취소.
R8 **증거 게이트.** 완료 = diff + 최종 해시에서 RED→GREEN + 채널 DONE. Grok 1차 검수(재실행) = `REVIEWED`, Codex/dot 독립 판정 = `VERIFIED`. 제품 코드 변경은 하루 1회 묶음 VERIFIED(상위 위험 5건 표본 + 최종 해시 회귀 1회) 이상. CrossCheck UNVERIFIABLE 비율 목표 51% → 25% 이하(Devin 브리프 role-opt-next).
R8a **검증 등급(VEROPT 10/18).** 문서·읽기 전용=T-L(REVIEWED로 충분), 도구=T-M, 제품 코드=T-H(묶음 VERIFIED 필수, 하향 금지). 같은 sha12 GREEN 재실행 금지, T-L 5건 중 1건 스팟 재현. UNVERIFIABLE 목표는 고칠 수 있는 버킷 기준(정직한 UNV를 MATCH로 바꾸는 완화 금지) → `docs/agents-rules/DEMO1-VERIFY-TIER-20261018.md`.
R9 **채널 다이어트.** 채널 한 줄 ≤300자: `<from> -> <to> | <KIND> | <item> | <files> | <evidence 경로>`. 자세한 리뷰는 ledger 파일로. 변화 없는 정기 보고는 쓰지 않음(3시간 상태 1줄만). KIND 추가: `REVIEWED`(Grok 1차), `DEFAULT_APPLIED`, `RETIRED`.
R10 **비용.** 유료 API는 상한이지 목표가 아님(하루 약 1,000원). Devin/OAuth 무료 경로 우선. 401/403/429 재시도 0.
R11 **세션 인계(LATER_DISCUSSION 1·2 채택분).** 세션이 바뀌면 채널에 `ACK | <handoff id> | <수신 세션> | <경로>` 1줄과 마지막 완료 task·다음 한 작업을 남긴다. 새 감시 서비스·자동 전송은 만들지 않는다.

## 4. HANDOFF rev1 대조 (2026-10-18 12:40 KST, 읽기 전용)
| HANDOFF 주장 | 실제 확인 | 판정 |
|---|---|---|
| 최신 Devin run 20261018-060028 lens-cache-shape, 06:00:28 시작, exit 0, verdict DONE, lock 없음 | run 폴더 exit_code 0, verdict DONE, `dispatch.lock.json` 없음 | 확인 |
| 현재 PC Devin 프로세스 UNKNOWN | Devin 데스크톱 앱 프로세스(10/17 10:01 시작)는 떠 있으나 dispatcher run pid(38696 등)는 없음 → 멈춘 dispatch Devin 없음 | 확인(보강) |
| Astra 작업 eefe403d journal closed 02:39Z | journal.json status=closed, updatedAtUtc 02:39:05Z | 확인 |
| history-touch: app.js/index.html/새 test, lease 해제, WAITING | app.js 12:26:37·index.html 12:26:40·`display-conversate-history.test.cjs` 12:25 수정 확인; lease scan에 활성 lease 없음; 단 journal.json status=`in_progress`, scope-claim 파일 존재 | 부분 확인(journal 표기 차이) → app.js/index.html 소유 = codex-history로 간주 |
| empty-outcome: 서비스 패치 0, journal partial | journal status=`closed`, PAUSED_HANDOFF.md 있음 | 부분 확인(표기 차이) |
| Java 96건 중 95 PASS 등 과거 영수증 | 재실행 안 함 | 미확인(역사 영수증) |
| 과거 dangerous/Bypass 실행 경로는 현재 허용 안 됨 | 채널 1284(10/17 14:09)에 "사용자 승인" 기록이 있음 | **충돌** → §6 | → **§8로 해소(12:48 승인)** [SUPERSEDED by §8] <!-- SKILLOPT-1018 -->

## 5. 남은 일 (HANDOFF + 채널, 담당 배정)
| # | 항목 | 담당 | 파일 | 상태 |
|---|---|---|---|---|
| W1 | CrossCheck 증거 게이트 오판정(ambiguous suffix·0바이트·Node runner) | Devin | `grokbot-tools\crosscheck\crosscheck.py`, `test_crosscheck.py`, `README.md` | 브리프 `PASTE_DEVIN_role-opt-next_20261018.txt` (dispatch 안 함) |
| W2 | 판정 큐 J1~J8 처리 | dot/Codex | 읽기 위주 | 브리프 `PASTE_CODEX_role-opt-judge_20261018.txt` |
| W3 | history-touch UI wiki/report 후속 | Codex(codex-history) | 문서만 | WAITING |
| W4 | empty-outcome Temp 컴파일 의존성 문제 → 행동 RED | Codex | ConversateSessionService + Temp test | PAUSED |
| W5 | Deepgram 실패 이유 보존 작은 RED 후보 | Devin 후보(판정 후) | STT 어댑터(확인 필요) | 후보 |
| W6 | S15 cue 조각 / TRANSCRIPT_TERMINAL_CLEAR | Codex 결정 → Devin | receiver.js(HOLD) | 판정 대기 |
| W7 | 폐기 대상 Devin 브리프 확인: autovoice-save-rejected-consistency, context-file-error-feedback, busyDone-null-guard, receiver-cue-idle-autohide, capture-cancel-late-response | Codex 확인 → Grok RETIRED 표시 | Downloads | 판정 대기 |
| W8 | 새 Grok 세션 식별/ACK | Grok Bot | 채널 | 이 세션이 ACK 1줄 기록 |

## 6. 열린 충돌 (사용자 결정 필요, 기본값은 보수적)
1. **Devin 실행 경로.** 10/17 14:09 채널 1284에 Grok Bot이 "사용자 승인(dangerous/trust skip/Bypass)"이라 기록 → 그 뒤 31 run 실행. dot HANDOFF rev1(10/18 12:26)은 "과거 dangerous 경로는 현재 허용 안 됨". 기본값: 사용자 확인 전 **자동 dispatch 중지**(이번 세션도 dispatch 0). **[→ §8 해소: 사용자 12:48 KST Bypass 자동 실행 승인, 자동 dispatch 중지 기본값 폐기]** <!-- SKILLOPT-1018 -->
2. HANDOFF는 "새 Grok/Devin/Codex 작업을 만들지 않는다"고 적었으나 사용자 10/18 요청은 역할 최적화 진행. 기본값: 브리프는 작성·배치만, 실행은 사용자 붙여넣기.

## 7. 나중 후보 (LATER_DISCUSSION + Grok PLUS, 미실행)
- L1 세션 전환 표준 인수 절차(고유 recipient ID·handoff revision·마지막 완료 task·다음 한 작업 1줄). 일부를 R11로 채택.
- L2 한도 근접 시 비밀 없는 1쪽 현재 상태 + 수신 ACK 뒤 담당 이관.
- L3 완료 브리프와 미완료 가설 분리(과거 큐가 최신 소스를 되돌리거나 같은 검사를 반복하지 않게) → Downloads 브리프 상태 머리줄(`QUEUED/RUNNING/DONE/RETIRED`) 표준화.
- L4 채널 로테이션: 500 KB 넘으면 `GROK_DOT_CHANNEL.archive-<date>.md`로 이전하고 열린 항목만 새 파일로(append-only 원칙 유지, 원본 보존).
- L5 dispatcher가 run 종료 시 큐 다음 항목을 바로 집는 `-Watch` 상시 실행(§6-1 결정 후).

## 8. 사용자 결정 반영 (2026-10-18, SecondBot 14:12 KST, add-only) <!-- SECONDBOT-1018-ADDENDUM -->
- §6-1 해소: 사용자 12:48 KST에 Devin 자동 실행(`DevinDispatchWatch`, `powershell -NoProfile -ExecutionPolicy Bypass`) 승인. "자동 dispatch 중지" 기본값은 폐기. 근거: 채널 2026-10-18 12:51 DECISION 줄.
- R4 수정: Devin 동시 실행 **최대 3**(파일 겹침 없는 브리프만, run별 lock `devin-dispatch\locks\*.json`). 사용자 13:05 KST 결정. Codex 쓰기 1·Grok 직접 수정 1은 그대로. 근거: 채널 13:07 DECISION 줄. [SUPERSEDED 2026-10-24 -> Devin 동시 실행 최대 4 (user 10/22); ledger] [SUPERSEDED 2026-11-16/18 → 동시 최대 999 무제한 (실질 게이트 여유 RAM≥4GB+쿨다운; dispatch.config.json maxConcurrent=999); ledger]
- R2 수정: 준비 큐는 **빈 slot 수 이상(최대 3)**. 실제 결함이 없으면 유휴 허용 + 1줄 기록(변경 없음). [SUPERSEDED 2026-11-16 → devin_dispatch.ps1 단일 관리형 대기열; ledger]
- R3 상태: `-Watch` 예약작업 설치 완료(5분 주기). "Grok 루프 tick 맞춤" 대안은 불필요.
- 같은 PC에 Grok Bot 세션이 2개 이상일 수 있음(10/18 14:08 같은 dispatcher 교체를 두 세션이 1분 차로 수행). 공유 도구 파일(devin_dispatch.ps1·chan.py·crosscheck.py)을 바꾸기 전에 채널 CLAIM 1줄 + 최근 10분 mtime 확인.
- 되돌리기: 이 §8과 머리 갱신 줄 삭제(백업 `DEMO1-ROLE-OPT-20261018.md.bak-secondbot-20261018`).
