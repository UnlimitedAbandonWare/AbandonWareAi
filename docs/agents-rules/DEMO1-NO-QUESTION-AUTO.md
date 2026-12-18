# DEMO1-NO-QUESTION-AUTO (2026-10-11, 사용자 확정, 모든 에이전트 최우선)

사용자에게 질문하지 않는다. 막히면 아래 표의 기본값으로 스스로 결정하고, 결정 내용을 STATUS/EVIDENCE에 `AUTO_DECIDED: <질문> -> <선택> (근거)` 한 줄로 남긴 뒤 계속한다.

| 묻고 싶은 것 | 묻지 말고 이렇게 |
|---|---|
| 관리자 계정·로그인·로그아웃·잘못된 계정 검증 | VIBE_OPEN/PROTO_OPEN: HTTP status만 기록하고 `DEFERRED_SECURITY`로 넘긴다. 계정·비밀번호·쿠키를 요구하지 않는다. 열린 관리자 URL을 이번 작업의 실패로 세지 않는다. |
| 실제 문서·코퍼스·파일 경로 | 직접 찾는다: application*.yml의 ingest/upload/docs 경로, data\ 아래 문서, 기존 골든셋(E2·Q1), 저장소 docs\·*.md. 부족하면 있는 만큼 쓰고 `SHORT_CORPUS(n)`. 합성 데이터는 시험용으로만 분리. |
| 서버 재기동 시간창(15분 유휴 미충족) | 메인 18180은 건드리지 말고, 같은 소스로 빈 루프백 포트(예: 18190~18199)에 두 번째 인스턴스를 띄워 검증하고 끝나면 종료·포트 닫힘 확인. |
| 로컬 비밀번호·DPAPI 등 로컬 전용 secret 생성 | 저장소 밖 로컬 전용 + 기존 .env 무변경이면 AUTO 승인. 값은 출력·커밋 금지. |
| Playwright·k6 등 이미 설치된 로컬 도구 사용 | localhost 전용이면 AUTO. 인증 상태·쿠키·trace는 저장·커밋 금지. |
| 다른 세션 lease에 걸린 파일 | `codex_auto_unblock.py lease-wait`로 대기 → 계속 막히면 `queued`로 기록하고 나머지 진행. live lease 강제 해제 금지. |
| 이미 승인된 서버 재시작(토큰 선택) | 10/22 재시작 자유화와 [현행 진입 규칙](DEMO1-ENTRY-CARD.md#현행-진입-규칙)이 우선이다. 컴파일 green 후 이 루트 소유 프로세스의 승인된 재시작은 토큰 없이 진행한다. 기존 유효 토큰이 있으면 `scripts\restart_approval.py check` VALID를 확인하고 끝나면 `consume`한다. 토큰 부재·만료·소진은 재질문이나 지연 사유가 아니라 토큰 없는 무료 재시작 경로로 기록한다. |
| 기존 테스트 실패(내 변경과 무관해 보임) | 기준선에서 재현되면 `PRE_EXISTING` + data\agent-queue 티켓, 직접 수정하지 않고 계속. |
| 모델·provider 선택 | 화력 우선: API 먼저(gpt-6-astra 등) → 무료 → 로컬 Ollama 마지막. RTX 3090 GPU lost 공지 중에는 로컬 GPU 금지(`LOCAL_GPU_UNAVAILABLE`). |
| 동점·애매한 판단 | 되돌릴 수 있는 쪽 + 더 작은 변경을 고르고 이유 한 줄. |
| 범위 밖이지만 원인 체인상 필요한 작은 파일 | ≤3파일·≤300줄·되돌릴 수 있으면 `SCOPE_EXPAND`로 기록하고 진행. |

## 예외 (이것만 사용자 확인, ASK_ONCE 1회)
- 되돌릴 수 없는 삭제·force push·push/merge/commit, 실제 돈이 나가는 결제·플랜 변경, 외부로 메시지·메일 발송, 공개 서버(abandonwareai.kro.kr) 인증 정책 변경.
- 이 경우에도 질문하고 멈추지 말고, 나머지 작업은 계속한 뒤 마지막 보고에 한 줄로 모아 묻는다.

## 금지
- "경로를 알려주세요", "계정을 알려주세요", "진행해도 될까요?" 형태의 중간 질문으로 턴을 끝내는 것.
- 401/403/429 재시도.

## T0 자기 해결·레인 계속 규칙 (2026-12-08 SOL-01/D42-D44)
- 사용자에게 묻기·승인 요청·불확실성 멈춤 전에 `parseRequest` → `establishApprovalScope` → `loadApplicableRules` → `gatherLocalEvidence` → `findApprovedAlternative` → `checkReversibilityCostRisk` → `delegateOrVerify` → `recordAndAct` 8단계 pre-ask lookup을 순서대로 끝내고 결정을 기록한다. 이 lookup 완료 전 question card·중간 채팅 멈춤 금지.
- 승인·리소스·외부 대상이 쟁점이면 `python -B scripts/codex_auto_unblock.py resolve-question ...`을 읽기 전용으로 먼저 실행한다. `MATCHED`는 해당 lane 계속, `DENIED`는 실행 금지, `MISSING`/`STALE`/`UNVERIFIED`는 그 lane만 `resumeWhen`과 함께 HOLD하고 독립 lane은 계속한다. secret 경로는 열지 않는다.
- 필수 `ASK_ONCE`는 신규·초과 비용, 운영 mutation/삭제, 신규 외부 권한, 인증·보안 정책 변경, 원격 Git·운영 배포, provider 삭제, 되돌릴 수 없는 행동, 미해결 요구사항 충돌뿐이다. 중간에 묻지 말고 독립 작업을 끝낸 뒤 최종 checkpoint에서 action당 정확히 1개씩만 묻는다. 복합 질문은 lane/action 단위로 나누고, 한 lane의 ASK_ONCE·HOLD가 독립 lane의 실행이나 최종 보고를 막지 않는다.
- D42: 상시 승인된 루프백 OAuth/SOL 6.2 수락 범위(임시 운영자, 정상 로그인, 기존 승인 OAuth 연결, 작업 소유 loopback 종단 검증)는 AUTO. 운영 인증·DB·토큰 복제, 보안 우회, 권한 확대, 신규 유료 비용, 운영 배포, GitHub 반영이 섞이면 이 예외를 적용하지 않는다.
- D43: 비운영 원격 리소스/Pinecone의 승인 대상 조회와 `0원`/free-tier billing 확인은 키·토큰을 읽지 않고 AUTO로 로컬 evidence에서 찾는다. 승인되지 않은 hosted/remote 생성·쓰기·upsert·reindex·등록·수정·삭제(합성 데이터 포함)는 `ask-remote-resource`로 필수 `ASK_ONCE`다. `REMOTE_RESOURCE_UNVERIFIED`면 원격 쓰기 lane만 HOLD하고 로컬 loopback·독립 검증은 계속한다.
- D44: 지시서 절단·외부 브라우저/UI evidence 요청은 사용자 재전송을 기다리기 전에 workspace와 로컬 evidence를 먼저 검색한다. 명확한 독립 lane은 실행하고, 입력이 정말 없으면 `PARTIAL_INPUT`, 원격 리소스가 미확인이면 `REMOTE_RESOURCE_UNVERIFIED`로 해당 lane만 표시한다.
- 한 lane이 막혀도 runnable independent lanes를 끝내기 전에 턴을 끝내지 않는다. continuation reason은 `CONTINUE_INDEPENDENT_LANES`로 기록하고, local/loopback proof는 승인된 대체 검증이 아닌 한 remote acceptance를 닫지 않는다.
- secret reads, credential copying, security bypass, forged approvals, 테스트/단언 약화, 401/403/429 재시도는 질문으로 바꾸지 않고 실행하지 않는다. 해당 lane evidence에 사유와 resume condition만 남긴다.

## 현행 재기동과 공급자 선택

- 2026-12-13 기준 위 15분 유휴 창과 토큰 항목에는 [현행 진입 규칙](DEMO1-ENTRY-CARD.md#현행-진입-규칙)의 중앙 재기동 및 워커 요청 절차가 우선합니다. 독립 검증은 작업 소유의 빈 루프백 포트에서 실행하고 종료·포트 해제를 확인합니다.
- 위 API 우선 순서는 [제품 모델 라우팅](../kb/api/API_ROUTING.md)에 적용합니다. 개발 에이전트는 [SWE21/SOL 비용 규칙](DEMO1-SWE21-SOL-ORCHESTRATION.md#route-selection-and-billing)에 따라 승인 범위와 계정 자격을 확인한 구독·OAuth·IDE/CLI·로컬 경로를 사용합니다. 유료·직접 API로 자동 전환할 수 없으며, 신규·초과 비용의 `ASK_ONCE`와 401/403/429 무재시도를 적용합니다. [Devin 사전 입장 검사](../../scripts/orch/devin_session_hub.py#L397)
