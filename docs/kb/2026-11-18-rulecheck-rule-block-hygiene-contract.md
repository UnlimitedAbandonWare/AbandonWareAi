# 2026-11-18 RULECHECK-RULE-BLOCK 및 소스/문서 분리 판정 계약 (P1)

> **문서 ID**: `KB-20261118-RULECHECK-RULE-BLOCK-HYGIENE`
> **우선순위**: **P1**
> **수신 대상**: `agy`, `devin`, `codex`, `grokbot`
> **기준 일시**: 2026-11-18 KST
> **실증 출처**: `docs/agents-rules/RULECHECK-RULE-BLOCK.md`(2,307 B, 27행), `docs/agents-rules/DEMO1-LOCAL-QUICK-TASKS.md`(2,528 B, 20행), `scripts/rulecheck/rules_catalog.yaml`(v1) 직접 대조
> **기계 판독 스키마**: `data/agent-handoff/devin-orchestrator/rulecheck-hygiene-schema.json` (`awx.rulecheck-hygiene.v2`)

---

## 1. 개요 및 문제의식

에이전트가 작업 종료 전 수행하는 검사에서, 순수 문서(`docs/**`, `*.md`)·핸드오프 아티팩트(`data/agent-handoff/**`, `*.json`) 작업에 자바 제품 소스용 게이트 — Three-Way Preflight, `source_edit_session` lease 기계, Gradle 빌드/테스트, 작업대장 등록 — 이 오적용되어 False-Positive BLOCK과 불필요한 지연이 발생했습니다.

본 계약은 **작업 대상의 검증 클래스 분류를 SSOT로 고정**하고, 클래스별로 어느 게이트가 적용/면제되는지를 명문화합니다. 여기서 "바이패스(bypass)"는 규칙 삭제가 아니라 **범위 면제(scope exemption)** 를 뜻합니다.

## 2. 규칙 대조 결과 (D1)

| 항목 | `RULECHECK-RULE-BLOCK.md` (T1) | `DEMO1-LOCAL-QUICK-TASKS.md` |
|---|---|---|
| 적용 대상 | 소스 코드를 **생성·수정하는** 모든 에이전트 | 내용·대상이 명확한 **비제품 텍스트 파일 하나** |
| 요구 사항 | Pre-Finish Gate 4단계(범위 최소화·빌드/하네스 1회 통과·비밀값 점검·증거 기록) | 현재 에이전트가 직접 작성 + 내용 1회 확인으로 완결 |
| 금지 사항 | 증거 없는 PASS 승격, 미실행 단계의 허위 기록 | 자동 위임·감독 루프·모델 변경·별도 리뷰·프로젝트 빌드·작업대장 부착 |
| 충돌 시 | — | **QUICK-TASKS가 일반 위임·검증 문구보다 우선** (AGENTS.md '단순 로컬 작업' 절 명문) |

핵심 결론: 두 규칙은 **대상이 다르므로 충돌이 아니라 역할 분담**이다. RULECHECK-RULE-BLOCK은 "소스 코드를 수정하는" 작업에만 적용되도록 원래 한정되어 있으며(§1), 비제품 텍스트 작업은 QUICK-TASKS 경로를 탄다. 마찰은 doc 작업을 소스 경로에 잘못 태울 때만 발생한다.

## 3. 작업 대상 분류 (SSOT)

| 클래스 | 대표 경로 | 필수 게이트 | 면제 |
|---|---|---|---|
| **productSource** | `main/java/**`, `main/resources/**` | 3-way preflight · lease · Pre-Finish Gate 전부 · focused Gradle · rulecheck | 없음 |
| **testSource** | `src/test/java/**` | Pre-Finish Gate · focused test만(전체 스위트 금지) · rulecheck | — |
| **buildConfig** | `build.gradle*`, `gradle.properties`, `**/pom.xml`, `configs/**/*.yml`, `main/resources/**/*.{yml,yaml,properties}` | Pre-Finish Gate(빌드 검증은 영향 범위 한정) · rulecheck (CONF-*/SECRET-OPENSSL 탐지기 발화) | — |
| **operationalScripts** | `scripts/**`, `tools/**`, `*.{bat,cmd}` | Pre-Finish Gate(빌드 검증은 문법/dry-run으로 대체) · rulecheck (det_scripts 발화) | Gradle · 3-way preflight |
| **docsAndArtifacts** | `docs/**`, `data/agent-handoff/**`, `data/agent-queue/**`, `agent-prompts/**`, `**/*.{md,txt}` | rulecheck · 작성 후 1회 읽기 확인 | 3-way preflight · lease 기계 · Gradle · 작업대장 · 위임/리뷰 루프 |
| **jsonArtifacts** | `data/**/*.json`, `agent-prompts/**/*.json` | rulecheck · JSON 파싱 1회 | 3-way preflight · Gradle · 작업대장 |

판별 규칙:
1. **경로 우선**: 경로 기반 분류가 확장자를 이긴다. `main/resources/application.yml`은 문서가 아니라 buildConfig/productSource다.
2. **혼합 diff는 파일별 스코핑**: 변경 집합에 productSource/testSource가 하나라도 있으면 그 파일엔 소스 경로 전체를 적용한다. 같은 diff 안의 doc 파일은 여전히 Gradle을 요구하지 않는다.
3. **쓰기 권한 ≠ 검증 클래스**: `AGENTS.md`, `docs/agents-rules/**`, `.windsurf/rules/**`, `.agents/skills/**`, `docs/PROJECT_STATUS.md`는 doc-class로 검증하지만 brief가 명시적으로 명명한 경우에만 편집 가능하다.
4. **특수 표면**: `main/resources/static/assets/display/meta/**`는 productSource + Lens Visual Check + MRBD Visual Gate 추가(LIVE_PASS 없으면 최대 PARTIAL). `**/chat.js`는 영구 동결 — 어떤 분류로도 편집 불가.

## 4. rulecheck `run.py`의 위치

- `run.py`는 **모든 클래스의 변경 파일에 실행한다** — 면제 대상이 아니다.
- 탐지기는 `rules_catalog.yaml`의 `applies_to`로 자체 스코핑된다. doc-class 파일에는 `**/*`/`*.{md,log}` 대상 탐지기(SECRET-*, AGENT-HOLD-LIST, AGENT-REVIEW-SCOPE, AGENT-BACKUP-BEFORE-EDIT, AGENT-NOT-RUN-HONESTY, AGENT-EVIDENCE-CITATION, AGENT-BRIEF-3PACK, AGENT-KESTRA-REJECTED 등)만 발화한다. 즉 doc에서 NOVA-*/GUARD-*/Gradle 계열이 발화하지 않으므로 **run.py는 이미 위생적이다 — 문제는 외부 게이트의 오적용뿐이다**.
- 종료 코드: `0`=통과, `1`=enforced BLOCK(자기 변경 안이면 수정, 아니면 보고), `2`=검사 내부 오류('rulecheck NOT_RUN' 기록 후 계속).

## 5. 문서 fast-track 불변식

1. **소스 전용 게이트 생략**: doc/JSON 아티팩트 변경은 Three-Way Preflight, lease 기계, Gradle을 트리거하지 않는다.
2. **단일 턴 완결**: 내용·대상이 명확한 문서는 현재 에이전트가 직접 작성하고 1회 읽기 확인으로 끝낸다(위임·감독 루프 금지).
3. **Pre-Finish Gate 매핑**: §2의 4단계 중 "빌드 및 하네스 검증"은 doc-class에 해당 없음 → `NOT_RUN (사유: non-product-text)`로 명시. 생략이 아니라 명시적 NOT_RUN이다.
4. **PASS 근거**: 파일 작성 + 읽기 확인(또는 JSON 파싱 성공) + rulecheck exit 0/비BLOCK. 돌리지 않은 검증을 PASS 근거로 인용 금지.
5. **상시 규칙 유지**: SECRET-*(비밀 파일·값 금지), AGENT-HOLD-LIST, GIT-NO-*(쓰기 금지), LEASE-PRESERVE-FOREIGN, AGENT-NO-401-RETRY, AGENT-DATASET-READONLY, AGENT-NOT-RUN-HONESTY는 클래스 무관하게 항상 적용.

## 6. 차단 패턴 (안티패턴)

- doc 파일 하나 때문에 `gradlew` 빌드/테스트를 실행·요구하는 것
- doc 변경에 3-way preflight·lease·작업대장을 강제하는 것
- "doc이라서" `run.py` 자체를 생략하는 것
- fast-track을 근거로 SECRET/HOLD/git 규칙을 면제하는 것
- brief 미명명 governanceDocs를 "doc-class"라고 편집하는 것

## 7. 검증 및 인수 기준

- [x] `data/agent-handoff/devin-orchestrator/rulecheck-hygiene-schema.json` — `awx.rulecheck-hygiene.v2`, 분류·게이트·우선순위·상시규칙 명문화
- [x] 문서/소스 검증 분류 체계 + 혼합 diff per-file 스코핑 명문화
- [x] False-positive BLOCK 방지 가이드 수립 (§5~§6)
- [x] 출처 수치 실측 정정 (RULECHECK-RULE-BLOCK.md 2,307 B/27행, QUICK-TASKS 2,528 B/20행)
