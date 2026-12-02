# DEMO1-RULEBREAK-SENSITIVE-UNAUTHORIZED-AUTO

RuleBreak 자동 활성화(Auto-Activation) — 민감 정보·비인가 키 처리 경로. SSOT 파일:
`main/java/com/example/lms/guard/rulebreak/RuleBreakEvaluator.java`.

## 1. 자동 가동 원칙 (UAW §922–§965 Anti-Fragile Circuit Breaker)

외부 유료 API에 미인가·미설정 키로 재호출해 장애를 숨기는 은폐 계층(Fault Masking
Layer)을 허용하지 않는다. 다음 신호가 감지되면 RuleBreaker가 토큰 없이도
자동 활성화되어 요청을 로컬 검증·선별 경로로 위임한다.

| 신호 | 감지 지점 | reason |
|---|---|---|
| 요청 속성 `rulebreak.sensitive` / `rulebreak.unauthorized` / `security.sensitive_context` | 서버가 심은 attribute | `auto_sensitive_key_operation` |
| 헤더 `X-RuleBreak-Sensitive` / `X-Sensitive-Context` / `X-RuleBreak-Unauthorized` | 명시 신호 헤더 | `auto_sensitive_key_operation` |
| `jakarta.servlet.error.status_code` / `javax.servlet.error.status_code` = 401·403 | 에러 디스패치 상태 | `auto_unauthorized_access` |

- 정책은 항상 `RuleBreakPolicy.SAFE_EXPLORE` (topK boost·hedge disable 허용,
  whitelist bypass 불가) — 자동 경로는 가장 약한 완화만 허용한다.
- 판정은 `traceDecision("auto_activated", reason, policy, ...)`로 TraceStore에
  기록한다. 결정값·reason·policy·requestId·sessionIdHash12만 남긴다.
- 키·토큰·헤더값 등 원문 비밀은 절대 기록하지 않는다. 식별이 필요한 값은
  `SafeRedactor.hash12` / SHA-256 해시로만 남긴다(기존 토큰 경로와 동일 규약).

## 2. 앙상블·심판 노드 연계 (UAW §803–§805, §864)

- 앙상블: Sol 6.1(Codex/OpenAI OAuth 1순위 초고품질 추론) + Exaone(한국어·
  agentic 클라우드). 클라우드 후보 생성 후 로컬 심판이 근거 기반 사실성 검증과
  후보 선별을 전담한다.
- 심판 노드(Judge): 로컬 RTX 3090 (24GB VRAM, Ollama `http://127.0.0.1:11434`,
  smtek/Qwen3.8-27B급). 401/403·민감 신호로 자동 활성화된 요청은 외부 재시도
  대신 이 심판 노드와 로컬 하네스로 안전 위임한다.
- TTL: 자동 활성화 컨텍스트는 `X-RuleBreak-TTL` 헤더를 존중하고 미지정 시
  `defaultTtl`을 쓴다. 심판 연산(수백 초)이 필요한 작업은 호출부에서 TTL을
  충분히(300s+) 올려 요청해야 하며, `expiresAt`은 발급 시점에 고정된다.

## 3. 보호·은폐 방지 지침

- 자동 활성화는 "비밀 없이도 안전 위임"을 위한 것이다. 활성화 결정이 곧 자격
  상승을 의미하지 않으며, 컨텍스트 소비자가 정책 범위 안에서만 동작한다.
- 신호 attribute는 서버 코드가 심는 값이고, 헤더는 클라이언트도 보낼 수 있다.
  헤더 신호는 SAFE_EXPLORE 한정 완화이므로 허용하되, 더 강한 정책
  (OVERRIDE_DOMAINS 등) 자동 부여는 금지한다.
- 비밀값을 reason·로그·TraceStore에 연결하는 코드 추가 금지. 신호 존재
  유무만 읽고 값은 읽지 않는다.
- 자동 활성화 경로의 실패는 fail-soft: 컨테이너 attribute/header 조회 예외는
  삼키고 비활성으로 처리한다(요청을 깨지 않음).

## 4. 검증

- `src/test/java/com/example/lms/guard/rulebreak/RuleBreakEvaluatorTest.java`:
  `sensitiveAndUnauthorizedKeySignalsAutoActivate`,
  `unauthorized401And403AutoActivate`,
  `autoActivationNeverRecordsRawSignalOrSecretValues`.
- `python -B scripts/tests/test_rulebreak_sensitive_auto.py` — 정적 계약
  하네스(exit 0).
