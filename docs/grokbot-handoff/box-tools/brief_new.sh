#!/usr/bin/env bash
# 사용: brief_new.sh <AGENT> <topic> [yyyymmdd]
# AGENT: CODEX | DEVIN | GROK | CLEAN | GPTPRO | AGY
# R7 형식 + R11 금지 + R13 비용 + R22 보호파일 조건이 채워진 뼈대를 /workspace/briefs/에 만든다(덮어쓰기 거부).
set -euo pipefail
A=$(echo "${1:?AGENT}" | tr a-z A-Z); T="${2:?topic}"; D="${3:-$(date +%Y%m%d)}"
a=$(echo "$A" | tr A-Z a-z)
OUT="/workspace/briefs/PASTE_${A}_${T}_${D}.txt"
[ -e "$OUT" ] && { echo "이미 있음: $OUT" >&2; exit 1; }
HEX=$(head -c4 /dev/urandom | od -An -tx1 | tr -d ' \n')
SKILL=""
if [ "$A" = DEVIN ]; then
SKILL='@demo1-project-root @agent-scope-lease @demo1-lease-conflict-autoflow @regression-check @positive-negative-neutral-judge @demo1-vibe-selfask-judge-auto @demo1-work-ledger @demo1-superpowers-repo-evidence-guard @demo1-agent-code-evidence-gate <주제별: .agents\skills에 실제 있는 것만>
'
fi
ROLE="도구·스크립트·룰·검증만(제품 소스 수정 안 함)"
case "$A" in
 CODEX) ROLE="제품 소스 수정 + focused 테스트 + 라이브 검증";;
 GPTPRO) ROLE="첨부 분석 초안(PC 소스 직접 수정 없음, 패치/REPORT로 반환)";;
 CLEAN) ROLE="읽기 전용 레드팀·정적 검사 또는 lease 범위 안(원본 트리에서 바로 돔)";;
 GROK) ROLE="G0~G9 묶음, 산출물 var\\codex-assist-${T}\\, 새 파일만, Gradle·라이브 API·제품 소스 수정 안 함";;
esac
cat > "$OUT" <<TPL
${SKILL}[ANTI-STOP] 이 지시서는 읽고 끝내는 게 아니라 아래 작업을 실제로 하고 Acceptance를 채워 보고해야 끝납니다. 읽기 = intake, 완료 = Acceptance 전부 PASS.

# ${A} — <THE ONE 한 줄 제목> (${D})
첫 명령: Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
환경: Windows PowerShell 5.1(\`&&\` 대신 \`;\`), git = F:\\git\\cmd\\git.exe, 읽기 git은 \$env:GIT_OPTIONAL_LOCKS='0'
역할: ${ROLE}

## 0. 한 줄 목표
<무엇을, 어떤 증거로 닫는지 1문장>

## 1. 확인된 사실 (확인 시각 <yyyy-mm-dd HH:mm> KST, HEAD <sha8>)
- <file:line — 무엇이 어떻게>   ← PC 소스에서 직접 확인한 것만. 못 한 것은 "확인 필요".

## 공통 규칙
- ledger: data\\agent-handoff\\${a}-${T}-${HEX}\\ (EVIDENCE.md · STATUS.md · FOR_CODEX.md), 기록은 python -B scripts\\work_journal.py
- 수정 전 lease: __patch_drop__\\source_edit_session.ps1 -Action begin … / 끝나면 -Action end (값: begin,end,status,verify,bind-scope,heartbeat,recover — acquire/release 없음). 겹침은 scripts\\agent_scope_lease.py로 확인.
- 수정 허용(예산): <파일 목록>. 원인 체인상 필요한 작고(≤3파일·≤300줄) 되돌릴 수 있는 파일은 변경 금지·남의 lease가 아니면 AUTO 확장 + SCOPE_EXPAND 기록.
- 변경 금지(보호 대상, 여기 열거한 것만 보호): <파일 목록 또는 '파일의 어떤 부분'>  (검사기·스캐너 파일 전체는 넣지 않음. 열거 안 된 것은 보호 대상 아님)
- 판단: 되돌릴 수 있는 단계는 Self-Ask(긍정/부정/반례 → 중립 판정)로 AUTO. 되돌릴 수 없는 것만 ASK_ONCE.
- 비용/한도: 데빈(swe-2-max 무제한 적극 병렬 활용) → OAuth(chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth 최우선) → 외부 유료 API → 무료 → 로컬 Ollama(맨 마지막). 라이브 호출 상한 <N>회(브라우저 자가점검 전체 ≈25). 401/403/429는 재시도 없이 근본 원인을 보고 맨 위에. mock 통과 ≠ 라이브 검증.
- 검증 대상: 상태 바꾸는 검사는 127.0.0.1:18180 먼저, 공개 https://abandonwareai.kro.kr/chat 전송은 작업당 ≤3회 [devin-test] 접두어.
- 18180 및 모든 서버/포트 재시작 100% 자유: 보고·CLAIM·승인 없이 언제든 재시작 가능(지시서·채널에 '재시작 금지' 기재 금지).
- 2도류 집중 원칙: 앱 상태·조회는 다이나믹 DB(python -B scripts\db_agent.py), 지시·큐·핸드오프는 메모장(TXT/MD/JSON) + 기존 스크립트만 사용(새 도구/Kestra 금지).

## 작업 단계
W1. <RED 재현 → 최소 수정 → GREEN>
W2. …
W3. 검증: focused 테스트 \`.\\gradlew.bat test --tests "<Class>" --console=plain\` / \`python -B -m unittest …\` / Verify-RAG.bat -Json

## HOLD
- <증거 부족·소유 모호·남의 lease 충돌이면 멈추고 HOLD로 보고>

## ASK_ONCE (되돌릴 수 없는 것만, 질문 1개)
- <없으면 "없음">

## 절대 금지
push/pull/commit · git add -A · reset/checkout/restore/stash/clean · remote 추가·변경 금지 (유효 remote = origin AbandonWareAi 하나) · 전체 테스트 스위트 · 전역 clean · .env/.secrets/토큰 열람·출력 · PROTO_OPEN·admin 강화 · 다른 세션 lease·hunk 수정 · DB 스키마 변경 · 데이터셋 삭제(백업만) · chat.js 수정(이 지시서에 명시 예외 없으면) · 다른 채팅에 영향 주는 전역 설정 수정 · skip-permissions/full-access 모드 · <작업별 금지>

## Acceptance (안 돌린 것은 NOT_RUN)
A1 <RED→GREEN 테스트 이름 + exit 0>
A2 <라이브 확인: 요청 id·HTTP status·observed model>
A3 이 세션이 '변경 금지(보호 대상)' 줄에 열거된 것에 쓴 횟수 = 0 (다른 세션 변경은 EXTERNAL_DRIFT로 기록)
A4 라이브 호출 사용 <n>/<N>, 401/403/429 재시도 0
A5 push·비밀값 출력 0

## 보고 형식
외부 API: <0회 | 호출 n회, 실패면 provider·status·근본 원인>
상태: DONE | PARTIAL | HOLD
A1~A5: PASS/FAIL/NOT_RUN + 근거(file:line·명령·exit)
FILES_TOUCHED / SCOPE_EXPAND / EXTERNAL_DRIFT / NEXT(남은 것 1줄)

[ANTI-STOP] Acceptance를 다 채우기 전에는 멈추지 마세요. 막히면 HOLD로 이유와 다음 한 수를 적고 끝내세요.
TPL
echo "$OUT"

