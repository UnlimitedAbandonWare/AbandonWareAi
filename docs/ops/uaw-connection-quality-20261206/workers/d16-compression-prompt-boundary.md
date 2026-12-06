# D16 압축-프롬프트 경계 감사

## 결론(3줄 이내)
1. `safe_autorun.v1` 자동 기본 플랜은 `safe` 문자열 때문에 GENERAL/GAME도 `VisionMode.STRICT`로 강제하지만, `strictRequestedVision`은 planId가 아니라 headerMode로 다시 계산해 배경지식 허용 판단과 어긋난다.
2. `generalBackgroundAllowed=true`이면 `buildInstructions`가 STRICT/FREE를 HYBRID로 바꿔 일반지식 지시를 내리는 반면, 후단 guard는 원래 STRICT/FREE vision을 그대로 사용해 프롬프트-가드 계약이 갈라진다.
3. 압축기는 citation locator metadata와 SUPPORT/REFUTE 공존을 보존하려는 장치가 있으나 보장은 아니며, marker는 압축 전 값이 보존되는 것이 아니라 압축 후 순번으로 재부여된다.

## 범위와 방법
- 정적 소스 감사만 수행했다. 제품 소스 수정, Gradle, 서버 재시작, 브라우저/라이브 `/chat`, 유료 공급자 호출은 하지 않았다.
- 대상: `DynamicContextCompressor.composeForPrompt`/`compressMemoryForPrompt`, `StandardPromptBuilder.buildInstructions`, `ChatWorkflow.decideVision` 및 citation promotion/render 경계.
- 행 번호는 현재 worktree 기준이며, 각 주장은 아래 file:line 앵커에 연결했다.

## VisionMode/프롬프트 지시 선택 매트릭스
| 사례 | decideVision | buildInstructions의 유효 vision/첫 지시 | 후단 guard | 판정 |
|---|---|---|---|---|
| 자동 `safe_autorun.v1` + GENERAL/GAME + `generalBackgroundAllowed=true` | STRICT (`safe` 포함) | HYBRID + 일반배경 지시 | STRICT | **불일치** |
| 자동 `safe_autorun.v1` + `generalBackgroundAllowed=false` | STRICT | STRICT + source-constrained/기본 synthesis | STRICT | strict끼리는 정렬되나 도메인 FREE/HYBRID 소거 |
| `/free` 또는 `zero_break`/`hypernova` + `generalBackgroundAllowed=true` | FREE | HYBRID + 일반배경 지시 | FREE | **FREE 지시 소거** |
| `/free` 또는 free 계열 plan + `generalBackgroundAllowed=false` | FREE | FREE vision block | FREE | 정렬 |
| HIGH risk/strict interaction/첨부 범위 | STRICT 또는 source-constrained | strict/source-constrained | STRICT | 대체로 정렬 |
| planId null legacy | domain fallback: GAME/SUBCULTURE=FREE, STUDY/SENSITIVE=STRICT, 기본 HYBRID | 배경허용 여부에 종속 | 같은 vision | 일반 경로에서는 fallback 플랜 때문에 거의 도달 불가 |

근거:
- 플랜 fallback: `main/java/com/example/lms/service/ChatWorkflow.java:1850-1851`; decideVision plan 규칙: `main/java/com/example/lms/service/ChatWorkflow.java:948-956`; domain fallback: `main/java/com/example/lms/service/ChatWorkflow.java:959-964`.
- vision 결정 및 `generalBackgroundAllowed` 계산: `main/java/com/example/lms/service/ChatWorkflow.java:1992-2008`; AUTO/low-risk 전제: `main/java/com/example/lms/service/ChatWorkflow.java:1695-1701`, `main/java/com/example/lms/rag/model/QueryDomain.java:25-27`.
- builder는 `ctx.generalBackgroundAllowed()`이면 strict/free를 보지 않고 HYBRID로 둔다: `main/java/com/example/lms/prompt/StandardPromptBuilder.java:810-817`; 일반배경 첫 지시: `main/java/com/example/lms/prompt/StandardPromptBuilder.java:901-907`; strict/free block: `main/java/com/example/lms/prompt/StandardPromptBuilder.java:848-876`.
- PromptContext 진입 시 추가 조건: `main/java/com/example/lms/service/ChatWorkflow.java:3705-3708`.
- guard는 원래 vision을 받는다: `main/java/com/example/lms/service/ChatWorkflow.java:4948-4950`; STRICT은 strict profile 강제, FREE는 완화 허용: `main/java/com/example/lms/service/guard/EvidenceAwareGuard.java:2079-2097`.

## citation marker/REFUTE 보존 감사
### 확인된 보존 계약
- marker 생명주기: 압축은 `composeForPrompt`에서 먼저 수행되고(`main/java/com/example/lms/service/ChatWorkflow.java:3574-3583`), citation promotion은 그 뒤에 실행된다(`main/java/com/example/lms/service/ChatWorkflow.java:3762-3819`). 따라서 W/V marker는 압축 전 원본에서 보존되는 값이 아니라 압축 후 list 순번으로 재부여된다.
- promotion은 non-null Content 순서대로 `W/V + rank`를 만들고(`main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:737-781`), renderer도 같은 list 위치를 `webIdx`로 소비한 뒤 정확히 같은 `W<index>`와 URL을 요구한다(`main/java/com/example/lms/prompt/StandardPromptBuilder.java:259-276`, `main/java/com/example/lms/prompt/StandardPromptBuilder.java:1511-1529`). 같은 압축 list가 그대로 이어지면 positional 정합성은 유지된다.
- 압축기는 metadata를 복사하고 locator/source 계열 key를 유지하며(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:935-975`, `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:2038-2057`), 본문 축소 시 source header를 우선 보존한다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:2152-2158`).
- dedup key에는 `relation_direction`이 포함되고(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:2278-2289`), 선택 단계는 최선 REFUTE를 우선 추가한 뒤 anchor probe 후에도 마지막 선택을 교체해 REFUTE 생존을 시도한다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:818-824`, `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:852-870`).
- 정적 테스트 근거(실행은 NOT_RUN): 같은 locator의 SUPPORT/REFUTE 비붕괴 테스트 `src/test/java/ai/abandonware/nova/orch/compress/DynamicContextCompressorFollowUpTest.java:63-79`; provenance 보존 테스트 `src/test/java/ai/abandonware/nova/orch/compress/DynamicContextSinglePassGuardTest.java:192-235`.

### 남은 간극
1. REFUTE 보존은 best-effort다. `promptEligible=false`/`SUPPRESS` 후보는 scoring 전에 제외되고(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:620-625`), dynamic gate도 noise risk로 후보를 제거할 수 있다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:687-705`). `ensureRefuteCandidateSurvived`는 선택 수가 2 미만이면 아무 일도 하지 않는다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:852-870`).
2. ChatWorkflow fallback은 “모든 citable web 소실”, “2개 locator corroboration 붕괴”, “graph evidence 전멸”만 원본으로 되돌린다(`main/java/com/example/lms/service/ChatWorkflow.java:3588-3604`). SUPPORT는 남고 REFUTE만 사라진 경우를 직접 감지하지 않는다.
3. `relation_direction`은 selection에는 쓰이지만 `RagEvidenceMetadata` 필드에 없고(`main/java/com/example/lms/dto/RagEvidenceMetadata.java:13-25`), promotion 생성 인자에도 없으며(`main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:764-781`), `CITABLE EVIDENCE METADATA` 렌더링에도 출력되지 않는다(`main/java/com/example/lms/prompt/StandardPromptBuilder.java:581-632`). 즉 REFUTE passage가 살아도 모델은 공개 citation metadata에서 그 방향성을 보지 못한다.

## compressMemoryForPrompt 경계
- 메모리 압축은 topic-scoped memory가 아닐 때만 호출된다(`main/java/com/example/lms/service/ChatWorkflow.java:3611-3619`).
- 구현은 줄바꿈 정규화와 단일 anchor token을 사용하고(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:392-397`), 사용자 정정/기억 지시와 최근 오염 없는 교환에 높은 점수를 준다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:399-451`, `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:469-496`). 예외는 원본 memory로 fail-soft한다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:500-506`).
- 잔여 위험: 모든 줄이 contamination으로 drop되면 원본이 아니라 빈 문자열을 반환한다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:436-467`). 이것이 의도된 격리인지 품질 손실인지는 이번 정적 감사에서 확정하지 않았다.
- 정적 테스트 근거(실행은 NOT_RUN): assignment/correction 및 failure sentinel 테스트 `src/test/java/ai/abandonware/nova/orch/compress/DynamicContextCompressorFollowUpTest.java:12-44`.

## 최소 수정 후보(구현 아님)
1. **D16-F1 — vision 권한 단일화**: 자동 fallback `safe_autorun.v1`과 사용자/운영자가 명시한 strict plan을 구분하거나, `strictRequestedVision`과 PromptContext에 같은 vision 권한을 전달한다. 앵커: `main/java/com/example/lms/service/ChatWorkflow.java:1850-1851`, `main/java/com/example/lms/service/ChatWorkflow.java:1992-2008`, `main/java/com/example/lms/service/ChatWorkflow.java:948-956`.
2. **D16-F2 — prompt/guard 유효 vision 일치**: `buildInstructions`이 계산한 유효 vision과 `EvidenceAwareGuard`에 전달하는 vision을 같은 계약으로 묶는다. 최소한 `/free` 또는 free 계열 plan이면 `generalBackgroundAllowed=true`라도 FREE를 HYBRID로 지우지 않는다. 앵커: `main/java/com/example/lms/prompt/StandardPromptBuilder.java:814-817`, `main/java/com/example/lms/prompt/StandardPromptBuilder.java:862-876`, `main/java/com/example/lms/service/ChatWorkflow.java:4948-4950`.
3. **D16-F3 — REFUTE 의미 전달**: relation passage의 `relation_direction`을 redacted 형태로 citation metadata 또는 prompt-local label에 전달하고, SUPPORT만 남고 마지막 REFUTE가 압축에서 사라진 경우를 fallback 조건에 추가한다. 앵커: `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:852-879`, `main/java/com/example/lms/service/ChatWorkflow.java:3588-3604`, `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:764-781`, `main/java/com/example/lms/prompt/StandardPromptBuilder.java:581-632`.

## NOT_RUN
- Gradle compile/test: brief에서 금지, NOT_RUN.
- 서버 재시작/라이브 `/chat`/브라우저 검증: brief에서 금지, NOT_RUN.
- 유료 공급자 API 호출: brief에서 금지, NOT_RUN.
- `compressMemoryForPrompt`의 empty-memory 동적 재현: NOT_RUN.
- machine-readable 상세 매트릭스: `var/uaw-connection-quality-20261206/workers/d16-compression-prompt-boundary/summary.json`.
