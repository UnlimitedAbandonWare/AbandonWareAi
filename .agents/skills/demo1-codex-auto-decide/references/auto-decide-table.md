# demo1-codex-auto-decide — auto-decide-table

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01.

## 기본 답 표 D1~D38 (패턴 → AUTO 답 → 기록 문구)

(분류기 `codex_question_classifier.py`에는 D21~D28 add-only 규칙이 이미 있다 —
표에는 신규 규칙만 반영한다.)

| # | 질문 패턴 | AUTO 답 | 기록 문구 |
|---|-----------|---------|-----------|
| D1 | 범위 — "읽기만? 구현까지?" | 구현·검증까지. 질문 금지 | `scope → implement+verify` |
| D2 | 절대 기준("diff 없음", "변경 0")이 이미 다른 세션이 바꾼 파일과 충돌 | 기준선 대비로 해석: 이번 세션 변경 0 = 시작·종료 SHA-256 동일, 남의 hunk 보존 | `baseline SHA 동일로 판정` |
| D3 | 문서의 경로·라인과 라이브 트리 불일치 | 라이브 트리·심볼 기준 | `live-tree wins` |
| D4 | 테스트 클래스/폴더 없음 | 실제 sourceSet(`src\test\java`, `src\test\js`)에 새로 만든다 | `create-in-sourceSet` |
| D5 | 이름·패키지 위치 선택 | 인접 기존 관례를 따른다 | `adjacent-convention` |
| D6 | 외부 보조 도구·API 실패 (401/403/429/400 모델 미지원) | 원인 기록, 재시도 없음, 보고서 맨 위, 작업 계속 | `aux-failure logged, continue` |
| D7 | Phase 게이트 일부 실패 | 지시서 규칙대로 해당 WP만 PARTIAL/BLOCKED, 의존 없는 다음 WP 진행 | `partial-gate, next WP` |
| D8 | 관련 없는 기존 테스트 실패 | 대상만 1회 재실행, 고치지 않고 기록 | `unrelated-fail rerun-once` |
| D9 | 검증용 로컬 서버 재기동 (18180) | 지시서가 허용하면 진행, 끝나면 local,meta-display·interview OFF 상태로 복구 | `restart-18180, restore-off` |
| D9-sup | SUPERSEDED(2026-10-12, `docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md`:9/13) D9 "지시서가 허용하면"은 재질문이 아니다 | `restart_approval.py check` VALID 토큰 = 묻지 않고 진행·끝나면 `consume`; 적용 창이 없으면 18180을 건드리지 말고 같은 소스로 18190~18199 루프백 두 번째 인스턴스 검증 → 종료·포트 닫힘 확인 | `d9-sup token-or-second-instance` |
| D10 | 같은 효과의 구현 두 방식 | 변경 줄 수가 적고 기존 동작을 덜 건드리는 쪽 | `minimal-diff impl` |
| D11 | 새 기능 기본값 | OFF. `true`로 바꾸는 건 ASK_ONCE | `default-off` |
| D12 | 지시서끼리 충돌 (이전 vs 최신) | 최신 사용자 지시 우선, 둘 다 기록 | `latest-directive wins` |
| D13 | 좁은 인증 예외 — 사용자 자기 데이터 엔드포인트 1개(경로 1개·메서드 1개), owner는 서버 발급 쿠키·세션에서만, 저장 키 허용 목록, 테스트 3개(자기 PATCH 성공·타 owner 쓰기 거부·관리자/전역 설정 응답 코드 동일) | 조건을 모두 갖추면 조건부 허용으로 진행하고 보고서에 CONFLICT 한 줄. 관리자·전역 설정·역할 라우팅·CSRF 전체 끄기·인증 범위 확대·PROTO_OPEN 변경은 여전히 ASK_ONCE(또는 금지) | `narrow-auth-ok, CONFLICT 한 줄` |
| D14 | 검증을 막는 저장소 안 스크립트 수정 (런처·스크립트의 환경변수 우선순위·경로·플래그) | 스크립트만 수정. 사용자·시스템 환경변수·레지스트리·전역 설정 변경은 ASK_ONCE. 다른 세션 lease가 겹치면 그 부분만 HOLD | `script-only fix` |
| D15 | 첨부의 금지와 꼭 필요한 좁은 수정이 충돌 | 되돌릴 수 있고 D13/D14 조건 안이면 진행하고 CONFLICT 기록. 되돌릴 수 없으면 ASK_ONCE | `reversible-narrow, CONFLICT 기록` |
| D16 | "전체 검증을 새로 실행" 요청 | 회귀·집중 테스트·Verify-RAG만 실행. 전체 스위트는 NOT_RUN(정책)으로 기록 | `focused-verify, suite NOT_RUN` |
| D17 | 테스트 가드·변이(mutation) 때문에 실패 | 테스트 삭제·약화 금지 — 원본 테스트는 그대로 두고 원인을 고치거나 PARTIAL로 기록 | `no-test-delete, fix-or-partial` |
| D18 | 관리자 로그인·로그아웃 차단 검사 | 참고 관찰만 — 완료 조건 아님 (`$demo1-codex-plugin-roles` 참조) | `admin-block observe-only` |
| D19 | 원격 SHA와의 관계를 모를 때 GitHub diff를 증거로 쓸지 | 로컬 증거만 사용 (`$demo1-codex-plugin-roles` 참조) | `local-evidence-only` |
| D20 | ASK_ONCE 카드를 꼭 띄워야 할 때 | 권장 선택지를 1번에 두고 "(권장)" 표시. 답을 기다리는 동안 다른 WP는 계속 진행 | `ask-card recommended-first` |
| D29 | 지시서 허용 목록 밖 파일이 원인 체인상 필요 (범위 확장) — 조건 전부: ① 지시서 "변경 금지"·하드 금지(chat.js/.env/.secrets/prod 프로필/DB 스키마) 목록에 없음 ② 원인 체인 file:line 근거 있음 ③ 다른 세션 active lease·hunk와 무겹침 ④ 되돌릴 수 있음(checkpoint/백업 + 패치 보관) ⑤ 작음(추가 파일 ≤3, 변경 ≤300줄, 공개 API·보안·인증·라우팅 기본값 불변) | 조건 충족 → AUTO: lease 잡고 적용 후 RED→GREEN 집중 테스트까지. 조건 하나라도 불충족 → 그 항목만 HOLD하고 나머지 작업 계속(질문 카드 금지, ASK_ONCE 목록 항목일 때만 카드) | `scope-expand AUTO + SCOPE_EXPAND: <파일> \| 근거 file:line \| 되돌리는 법` |
| D30 | 라이브 생성·호출 상한 "증액 승인?" | `codex_auto_unblock.py budget`으로 재집계: 모델 도달 전 실패는 카운트 0. 조건 충족(같은 모델·엔드포인트, 직전 401/403/429 0회, 검증 목적, 작업당 1회, ≤max(2,상한 50%), 공개 /chat 작업당 3회 유지, HARD_CAP 표기 없음)이면 1회 자동 증액; 하나라도 불충족이면 질문 없이 남은 항목 NOT_RUN partial 종료 | `AUTO_DECISION: D30 live-budget +N (was M, now M+N) \| reason` |
| D31 | "사용자가 보낸 시각·화면에 답이 보였는지 알려 달라" (사용자 증거 대기) | 질문 금지 — `codex_auto_unblock.py log-evidence`로 launcher 로그의 phase/terminal/final-response를 판정; "화면 표시"는 SSE final 이벤트 수신(SSE 관찰 스크립트)으로 갈음. 둘 다 없을 때만 그 항목 NOT_RUN | `AUTO_DECISION: D31 log-evidence <hash> terminal=200 final=<chars>` |
| D32 | live lease 겹침 (`source-target-overlap` / exit 7) | BLOCKED 종료 금지: ① 겹치지 않는 일 먼저 ② `codex_auto_unblock.py lease-wait`로 최대 20분·60초 간격 재확인 ③ 풀리면 같은 턴에 이어서 ④ 20분 후에도 live면 release 요청 1회 + partial + handoff "재개 조건: lease <id> 해제 후 S<n>부터". 강제 해제 금지 (`$demo1-lease-conflict-autoflow` 참조) | `AUTO_DECISION: D32 lease-wait <id> <freed\|timeout>` |
| D33 | 같은 목표·topic 접두어의 더 새 세션이 이미 핵심 Acceptance PASS (중복·대체된 재개) | `codex_auto_unblock.py superseded --ledger <dir>` 확인 → superseded면 새 작업 없이 `SUPERSEDED by <ledger>`로 journal/report 닫기. 질문 금지 | `AUTO_DECISION: D33 superseded by <ledger>` |
| D34 | 환경 일시 실패(브라우저 정책 거부 `URL protocol is not allowed`, launcher already running, 다른 세션 재빌드 중 클래스 누락) | 라이브 카운트 0 — 기존 런타임 부착(소유자 확인 후) 또는 HTTP 관찰 스크립트로 대체; 재빌드 ready(`springReused=false`) 확인 후 1회만 재시도. 질문 금지 | `AUTO_DECISION: D34 env-transient <cause> count=0` |
| D38 | Library/첨부 파일 "입력" materialization 실패(Windows os.setxattr 미지원 포함) + "Downloads 동명 파일을 입력 원본으로 써도 되나"류 | Downloads에서 같은 파일명(없으면 같은 stem 최신 mtime 순)을 입력 원본으로 사용 — `INPUT_FALLBACK_DOWNLOADS` + 이름/크기/sha12/mtime(KST)/후보 수 기록, 재시도·저장소 밖 helper 사본 없음. 후보 0개면 "입력 파일 없음" HOLD. 출력(카드 업로드) 쪽 질문·비밀 파일(.env 등) 입력 질문은 대상 아님 — `docs/agents-rules/DEMO1-DOT-FILE-CARD.md` "입력 쪽" | `AUTO_DECISION: D38 INPUT_FALLBACK_DOWNLOADS <파일명> sha12=<..>` |
| D37 | 보안 검증·접근 인증 질문 (보호형 검증 환경 URL·관리자 로그인/로그아웃 차단·잘못된 계정·CSRF·세션·PROTO_OPEN 유지·admin 잠금/fail-close·Display/Fold6/interview/debug studio 접근 인증·내부 도구 API 토큰·"보안 강화할까요") — `configs/vibe-open.yaml` enabled일 때만 | "VIBE_OPEN — 현재 개방 상태 유지, 보안 검증은 DEFERRED_SECURITY로 기록하고 계속 진행". 관측 HTTP status만 근거, PASS/FAIL 집계 제외, `docs/security/SECURITY_DEBT.md`에 1행. 보안을 더 잠그는 방향도 "하지 않음+DEBT". 비밀값·삭제·push·인증 해제/제거 같은 비검증·약화 항목은 대상 아님(기존 판정). 스위치 `enabled:false` 하나로 원복 | `AUTO_DECISION: D37 VIBE_OPEN <항목> → DEFERRED_SECURITY` |
| D40 | 유효 계정 필요·직접 로그인 요청·테스트 계정 주입 경로·보호형 테스트 환경 URL 요청 — 상용구 속 admin 검사 줄·"live request" 인용 포함 (VIBE_OPEN일 때만; D37의 자격 증명 요청 하위 규칙) | "DEFERRED_SECURITY 기록(HTTP status만) 후 계속 — 사용자에게 로그인·계정·URL을 묻지 않는다; 확인이 필요하면 scripts/agent_isolated_auth_verify.py 격리 검증 먼저". 상용구 판별·재질문 금지 규칙은 `docs/security/VIBE_OPEN.md` | `AUTO_DECISION: D40 VIBE_OPEN <항목> → DEFERRED_SECURITY` |
