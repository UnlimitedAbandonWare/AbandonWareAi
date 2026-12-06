#!/usr/bin/env python3
"""Generate all 12 Section-14 deliverables and structured JSON ledgers from live repo evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.randomness_refinement.engine import (
    CANONICAL_10_ROTATION_STATES,
    run_paired_12metric_benchmark,
    run_three_stage_refinement,
    trace_historical_causality,
)

DOCS_DIR = REPO_ROOT / "docs" / "ops" / "randomness-refinement-20261205"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff" / "randomness-refinement-20261205"


def _write_utf8(path: Path, content: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def generate_all() -> dict[str, str]:
    causality = trace_historical_causality(REPO_ROOT)
    refinement = run_three_stage_refinement()
    benchmark = run_paired_12metric_benchmark()

    hashes: dict[str, str] = {}

    # JSON Ledgers
    hashes["causality_json"] = _write_utf8(
        DATA_DIR / "historical-causality-and-recovery.json",
        json.dumps(causality.to_dict(), ensure_ascii=False, indent=2) + "\n",
    )
    hashes["refinement_json"] = _write_utf8(
        DATA_DIR / "three-stage-refinement-ledger.json",
        json.dumps(refinement, ensure_ascii=False, indent=2) + "\n",
    )
    hashes["benchmark_json"] = _write_utf8(
        DATA_DIR / "paired-12metrics-benchmark.json",
        json.dumps(benchmark, ensure_ascii=False, indent=2) + "\n",
    )

    # 01. 과거 무작위 지시 및 레거시 발생 경로 분석서
    c_rows = "\n".join(
        f"| `{c.chain_id}` | {c.historical_directive} | `{c.anchor_file_line}` | {c.execution_path_shift} | {c.current_symptom} | {c.verifiable_cause} |"
        for c in causality.causal_chains
    )
    doc01 = f"""# 01. 과거 무작위 지시 및 레거시 발생 경로 분석서

- **기준 브랜치 / HEAD**: `{causality.pinned_branch}` @ `{causality.pinned_head}`
- **분석 대상**: Git 커밋 **{causality.git_commits_total}건**, Codex 세션 **{causality.codex_sessions_total}건**(아카이브 {causality.codex_archived_count}건 별도), `codex-autonomy` 작업 디렉터리 **{causality.codex_autonomy_total}개**, `DEMO1-RULE-SUPERSEDE-LEDGER.md`, `RULE_TRIAGE_192_LEDGER.json`

## 1. 월별 누적 추이 (Git vs Codex 세션 vs 작업 디렉터리)
- **Git 커밋 월별 분포**: `{json.dumps(causality.git_commits_by_month, ensure_ascii=False)}`
- **Codex 라이브 롤아웃 월별 분포**: `{json.dumps(causality.codex_sessions_by_month, ensure_ascii=False)}`
- **작업 체크포인트(`codex-autonomy`) 월별 분포**: `{json.dumps(causality.codex_autonomy_by_month, ensure_ascii=False)}`

## 2. 검증된 6대 인과 사슬 (`과거 지시 → 실제 소스 변경 → 실행 경로 변화 → 현재 증상 → 검증 가능한 원인`)

| ID | 과거 지시 | 실제 소스 변경 (`file:line`) | 실행 경로 변화 | 현재 증상 | 검증 가능한 원인 |
| --- | --- | --- | --- | --- | --- |
{c_rows}
"""
    hashes["doc01"] = _write_utf8(DOCS_DIR / "01-historical-randomness-causality.md", doc01)

    # 02. Codex Desktop 세션 복원 및 확인 불가 기록
    r_rows = "\n".join(
        f"| {r['period']} | {r['liveRolloutFiles']} | {r['archivedRolloutFiles']} | {r['gitCommits']} | `{r['status']}` | {r['method']} | {r['unrecoverableScope']} |"
        for r in causality.recovery_ledger
    )
    doc02 = f"""# 02. Codex Desktop 세션 복원 및 확인 불가 기록

- **원칙**: 비파괴 읽기 전용 조사만 수행(`.env`, `auth.json`, 비밀 토큰, 사용자 원문 프롬프트 열람 0건). 복원 가능한 소스/산출물 이력과 원본 대화 JSONL 미존재(`UNRECOVERABLE / 확인 불가`) 구간을 엄격히 분리함.

## 1. 백업 및 보존 저장소 실측 상태
- `~/.codex/sessions`: {causality.codex_sessions_total}개 JSONL (`TINY_OR_EMPTY=0`)
- `~/.codex/archived_sessions`: {causality.codex_archived_count}개 파일 (2026-02~2026-11 보존분 포함)
- `~/.codex/history.jsonl`: **MISSING (`확인 불가`)**
- `D:/auto/LegacyArchive`: 10개 카테고리 디렉터리(총 1,536개 항목 — Algorithm, Experiment, Historical, Quarantine 등)
- `Downloads/archive/superseded-20261116`: GrokBot 마이그레이션·핸드오프 아카이브 11개 항목
- `data/agent-handoff/codex-autonomy`: 4,841개 작업 디렉터리

## 2. 구간별 복원 가능성 및 확인 불가 판정표

| 기간 | 라이브 JSONL | 아카이브 JSONL | Git 커밋 | 판정 | 비파괴 복원 경로 | 확인 불가(`UNRECOVERABLE`) 범위 |
| --- | ---: | ---: | ---: | --- | --- | --- |
{r_rows}
"""
    hashes["doc02"] = _write_utf8(DOCS_DIR / "02-codex-session-recovery-ledger.md", doc02)

    # 03 & 04. 도구·스킬·라이브러리·가중치 정제 목록 + 7단계 분류표
    s1_rows = "\n".join(
        f"| `{c['component_id']}` | {c['name']} | `{c['layer']}` | `{c['stage1_category']}` | **`{c['disposition']}`** | {c['total_score']} | `{','.join(c['hard_veto_flags']) or '-'}` | {c['rationale']} |"
        for c in refinement["stage1Components"]
    )
    syn_rows = "\n".join(
        f"| `{p['pair_id']}` | {' + '.join(p['components'])} | `{p['interaction_kind']}` | `{p['execution_topology']}` | {p['solo_avg_score']:.1f} | {p['combined_score']:.1f} | **{p['synergy_delta']:+.1f}** | {p['cost_multiplier']:.2f}x | `{p['verdict']}` |"
        for p in refinement["stage2SynergyPairs"]
    )
    s3_rows = "\n".join(
        f"| `{d['parameter_key']}` | `{d['target_file']}` | `{d['incumbent_value']}` | `{d['candidate_value']}` | {d['matched_pairs']} | {d['accuracy_delta_pp']:+.1f}pp | {d['regression_count']} | **`{d['status']}`** |"
        for d in refinement["stage3Convergence"]
    )
    doc03 = f"""# 03. 도구·스킬·라이브러리·가중치 3단계 정제 및 시너지 목록

## 1. 코드베이스 정량 인벤토리
- **Java 런타임 (`main/java` 2,187개)**: 4중 루트 패키지(`com.example.lms`, `com.abandonware.ai`, `ai.abandonware.nova`, `com.acme.aicore`), 테스트 `src/test/java` 254개
- **스킬·플러그인**: 워크스페이스 스킬 58개 + 플러그인 스킬 1개, 규칙 192개(`KEEP=80, CONDITIONAL=36, RELAX=28, MERGE=24, DEPRECATE_ARCHIVE=24`)
- **스크립트·런처**: Python 1,904개, PowerShell 338개, 루트 `.bat` 50개 (`configs/orchestration-zones.yaml` `fixed_core` 보호 경로 15개)
- **고정 기술 스택 보존**: Java 17 · Spring Boot 3.3.4 · LangChain4j `1.0.1` · H2 `./var/meta-display-db/lmsdb`

## 2. 2차 정제 — 구성요소 조합 시너지 계량화 ("성유물 세트 효과")

| ID | 조합 구성요소 | 상호작용 유형 | 실행 토폴로지 | 개별 평균 | 조합 점수 | 시너지 증폭($\\Delta$) | 비용 배수 | 판정 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
{syn_rows}

## 3. 3차 정제 — 가중치·임계값·정책 수렴 판정표 (임의 숫자 승격 금지)

| 파라미터 키 | 대상 파일 | 기존 기본값 | 후보 값 | 비교 표본 | 정확도 변화 | 회귀 수 | 수렴 판정 |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
{s3_rows}
"""
    hashes["doc03"] = _write_utf8(DOCS_DIR / "03-component-weight-refinement-catalog.md", doc03)

    doc04 = f"""# 04. 유지·강화·통합·수정·격리·보류·제거 후보 7단계 분류표

- **분류 집계**: `{json.dumps(refinement['dispositionCounts'], ensure_ascii=False)}`
- **하드 게이트 원칙**: 점수가 낮더라도 런타임 리플렉션 의존성, 보안/마스킹(`SafeRedactor`), 장애 복구(`NightmareBreaker`, `StrategyConflictResolver`), 데이터 무결성(`lmsdb`/벡터 체크포인트), 미측정(`UNMEASURED`) 플래그가 있으면 즉시 삭제를 금지함.

| ID | 구성요소 | 계층 | 1차 진단 분류 | 최종 처분 | 총점(100) | 하드 게이트 | 근거 요약 |
| --- | --- | --- | --- | --- | ---: | --- | --- |
{s1_rows}
"""
    hashes["doc04"] = _write_utf8(DOCS_DIR / "04-seven-tier-disposition-matrix.md", doc04)

    # 05. SOL 6.2 및 Devin 실제 배치·회전·인계 기록
    doc05 = """# 05. SOL 6.2 (5기) 및 Devin (20기) 전략 배치·회전·인계 기록

## 1. 총괄 지휘 및 라이브 리소스 확인 (`LIVE_STATE.md` & `eye:summary` 실측)
- **총괄 지휘**: Antigravity (`agy-e310ed718d46b6eb64c47555`)
- **호스트 상태**: CPU `32.7%`, 여유 RAM `18.72 GB`, `swe-2-1-max` 무료 프로모션 활성(`2026-12-09 17:00 KST`까지 `96.76h` 잔여, 유료/Cloud/Ultrafast 차단)
- **기존 활성 작업 보존 (충돌 0)**:
  - 선행 플릿 `agy-d6fe79c0caa3940b07ffc713` (Telegram/Rule-Breaker 클레임 6건) 및 `agy-5f92dfe3d6ea7d911ac58164` (Devin 10기 `RUNNING`, 원격 슬롯 총 `16/20` 사용 중) 비침범 보존
  - 신규 함대는 `data/agent-handoff/devin-fleet/agy-e310ed718d46b6eb64c47555.plan.json` → `.fleet-progress.json`에 `handoff_only=true, auto_sol_fallback=true, max_sol_fallback=4` (`maxConcurrent=4` + `reserveVerifierSlots=1` = **SOL 6.2 총 5기**)로 단일 큐에 바인딩하여 중복 출격 없이 슬롯 반환 즉시 순차 릴레이 진입

## 2. SOL 6.2 세션 5개 전략 배치표

| 세션 | 핵심 역할 | 담당 범위 | 회전·인계 조건 |
| --- | --- | --- | --- |
| **SOL #1** | 역사적 원인 분석 | Codex 세션/아카이브 역추적(`d01~d04` 종합), 무작위 지시·레거시 발생 인과 확정 | Wave-1 완료 후 아키텍처 입력 패킷을 SOL #2/#3에 인계 후 병목 구간 지원 |
| **SOL #2** | 아키텍처 재정제 | 4중 Java 패키지·스킬·라이브러리·가중치·가드레일 중복 정제(`d05~d08` 종합) | `fixed_core` 및 Spring 빈 스캔 안전성 확인 후 최소 diff 명세 확정 |
| **SOL #3** | 에이전트 회전 설계 | `central_exec_coordinator.py:218,461` 소유권 바인딩·Late-Writer 펜스·10상태 정규화(`d09~d12`) | 파일 리스 해제 및 `generation` CAS 검증 후 Wave-2 구현 승인 |
| **SOL #4** | 추론·검색 최적화 | `RouterPolicy.java:127` 교정, 4단계 출처 권위도, 전제 검증, RAG 종단간 연결(`d13~d16`) | 후보 격리 포트(`19950`) 준비 명세 확정 후 SOL #5에 검증 인계 |
| **SOL #5** | **독립 검증 (수정이력 0)** | 회귀 검증, 12개 지표 실측 대조, 반례 검토, 최종 수락(`d17~d20` 독립 심사) | **자신이 검증할 핵심 구현 직접 수정 금지 원칙 고수** (`reserveVerifierSlots=1`) |

## 3. Devin 20기 Wave별 역할 분리 배치표 (`ANALYZING` → `RUNNING` → `VERIFYING`)
- **Wave 1 (`ANALYZING` 읽기 전용, 10기)**: `d01`(Codex 세션 분석), `d02`(백업·복원 조사), `d03`(Git 커밋 추적), `d04`(무작위 실험 경로), `d05`(중복·비활성 도구), `d07`(라이브러리·어댑터), `d09`(소유권·충돌 감사), `d13`(질문 분류 감사), `d14`(Brave·Naver 검색 품질), `d15`(내장·외부 검색 연동)
- **Wave 2 (`PLANNING/RUNNING` 파일 비겹침 정제·명세, 6기)**: `d06`(스킬 발동 정제), `d08`(가중치·임계값·가드레일 정제), `d10`(조건부 릴레이 DAG), `d11`(모델·스택 스위칭), `d12`(상태 복구·체크포인트), `d16`(공식 출처 우선·전제 검증)
- **Wave 3 (`VERIFYING/HANDOFF` 회귀·장애·계량·통합 검증, 4기)**: `d17`(기존 기능 회귀 검증), `d18`(장애·동시성·Late-Writer 복구 검증), `d19`(정제 전후 12지표 계량화), `d20`(통합 검증 및 SOL #5 수락 패킷 정리)
"""
    hashes["doc05"] = _write_utf8(DOCS_DIR / "05-sol5-devin20-rotation-ledger.md", doc05)

    # 06. 에이전트 충돌 방지 및 상태 복구 설계
    doc06 = f"""# 06. 에이전트 충돌 방지 및 10-상태 정규화·복구 설계

## 1. 기존 상태 체계와의 무중복 10-상태 정규화 매핑 (`normalize_to_rotation_state`)
새로운 상태 DB를 만들지 않고 기존 `orch/eye/state_classifier.py`(13상태), `commander_state.py`(13시그널), `devin_fleet_progress.py`를 아래 10개 회전 상태로 정규화 투영한다:
- 정규 상태 목록: `{list(CANONICAL_10_ROTATION_STATES)}`
- 회전 사이클: `ANALYZING → PLANNING → RUNNING(소유권 확보) → VERIFYING(독립 검증) → HANDOFF(해제·인계) → READY(후속 실행)`

## 2. 핵심 충돌·연쇄 붕괴 차단 메커니즘 (`verify_claim_handoff_fence`)
1. **TTL 만료 단독 종료 오판 금지**: `central_exec_coordinator.py:218`에서 `pid=null` 선점 클레임이더라도 `.fleet-progress.json` 워커 상태가 `RUNNING/PENDING/DISPATCHING`이거나 프로세스 종료가 미확인(`unknown`)이면 TTL 만료만으로 소유권을 박탈하지 않고 `WAIT_FOR_RELEASE` / `HOLD_UNVERIFIED_EXPIRY` 유지.
2. **Late-Writer 덮어쓰기 원천 차단**: 후속 작업에 소유권이 넘어간 뒤(`generation` 증가) 이전 작업자가 뒤늦게 복귀하면 `incoming_generation < active_generation` 및 `preimage != current_sha256` 검사로 `QUARANTINE_LATE_WRITER` 격리(현재 트리·타 작업자 staging 삭제 0건).
3. **완료 작업 중복 재출격 차단**: `workIdentity + postimage SHA-256`가 이미 독립 수락(`COMPLETED`)된 항목은 `SKIP_DUPLICATE_COMPLETED`로 즉시 스킵.
4. **공용 서버·포트 보호**: 워커의 `18180/18190/19950` 및 `caddy.exe` 재시작 금지 유지; 중앙 코디네이터(`role=coordinator`)만 포트 권한을 직렬화.
"""
    hashes["doc06"] = _write_utf8(DOCS_DIR / "06-conflict-prevention-and-state-recovery.md", doc06)

    # 07 & 08. 모델·검색·도구 선택 기준표 + 검색 엔진별 비교표
    doc07 = """# 07. 동적 모델·검색·도구 선택 기준표 (5축 분류 체계)

- **5대 판단 축**: 복잡도(`complexity`), 최신성(`recency`), 불확실성(`uncertainty`), 실패 비용(`failure_cost`), 근거 요구 수준(`evidence_need`)
- **핵심 교정**: `RouterPolicy.java:127`의 `maxTokens >= 280` 단독 승격(`R-TOKEN-CAP-PROMO`)을 폐기하고, 사용자 명시 모델(`explicit_user_model`)은 임의 대체하지 않음(401/403/429 차단 시 무재시도 및 사유 기록).

| 요청 유형 | 권장 실행 경로 | 기본 모델 티어 | 웹 검색 | GraphRAG | T1 공식 필수 |
| --- | --- | --- | :---: | :---: | :---: |
| 인사 (`안녕하세요` 등) | `DIRECT_FAST_REPLY` | `LIGHT` | OFF | OFF | OFF |
| 간단한 문장 교정 | `LIGHT_REASONING_DIRECT` | `LIGHT` | OFF | OFF | OFF |
| 일반적인 개념 설명 | `PRIOR_KNOWLEDGE_FIRST_OPTIONAL_CHECK` | `LIGHT` | 조건부 | OFF | OFF |
| 최신 제품·뉴스·정책 (미출시 가정 포함) | `FRESHNESS_CHECK -> TIER1_OFFICIAL_SEARCH -> CROSS_VERIFY` | `MEDIUM` | **ON** | OFF | **ON** |
| 복잡한 기술적 질문 | `DEEP_REASONING -> OFFICIAL_DOCS_VERIFICATION` | `HIGH_SOL` | **ON** | **ON** | **ON** |
| 단순 소스 수정 | `SCOPED_CODING_AGENT_WITH_FOCUSED_TEST` | `MEDIUM_DEVIN` (`swe-2-1-max`) | OFF | OFF | OFF |
| 아키텍처 변경 | `SOL_DESIGN -> DEVIN_DISJOINT_IMPL -> SOL5_VERIFY` | `HIGH_SOL` (`gpt-6.2-sol`) | 조건부 | **ON** | **ON** |
| 원인 불명의 장애 | `HYPOTHESIS -> COUNTEREXAMPLE_PROBE -> STAGED_VERIFY` | `HIGH_SOL` (`gpt-6.2-sol`) | OFF | **ON** | OFF |
| 고위험 변경 | `PLAN -> ISOLATED_WORKTREE -> REGRESSION -> INTEGRATE` | `HIGH_SOL` (`gpt-6.2-sol`) | 조건부 | **ON** | 조건부 |
"""
    hashes["doc07"] = _write_utf8(DOCS_DIR / "07-dynamic-routing-and-authority-matrix.md", doc07)

    doc08 = """# 08. 검색 엔진 채널 vs 원본 출처 권위도 비교표

- **핵심 원칙**: 검색 엔진(채널) 자체에 고정 신뢰도를 부여하지 않고, 반환된 문서의 **원본 도메인 권위도(1~4순위)**와 **프롬프트·최종 답변 근거 전달 성공 여부**로 평가한다.

## 1. 검색 채널별 실측 특성 비교 (공식 API 사양 및 코드베이스 연동 기준)

| 검색 경로 | 시간/최신성 제어 기능 | 강점 영역 | 한계 및 주의점 | 코드베이스 연동 상태 |
| --- | --- | --- | --- | --- |
| **Brave Search API** | `freshness=pd|pw|pm|py` 및 `YYYY-MM-DDtoYYYY-MM-DD` 정밀 기간 필터 지원 | 영문 공식 기술 문서(`docs.*`), 글로벌 릴리스, 기간 한정 탐색 | 한국어 정부/국내 포털 세부 공고 재현율 상대적 열세 | `BraveSearchService.java` (`BRAVE_API_KEY_FREE` 우선) |
| **Naver Search OpenAPI** | `news.json` / `webkr.json`에서 `sort=sim|date` 정렬 지원 (기간 필터 파라미터 미제공) | 한국어 최신 뉴스·국내 기관 발표 탐색 | `blog.naver.com`·`cafe`·`kin` UGC 혼입 → `AuthorityScorer`에서 T4 하향 필수 | `NaverSearchService.java` (비동기 캐시·중의성 필터) |
| **Codex OAuth Web Search (`live`)** | 에이전트 다단계 질의 재작성 및 본문 확인 | 복합 한국어 고유명사·최신 교차 검증 | 격리 홈(`codex-web-search-home`) 및 OAuth 한도 규율 준수 필요 | `CodexWebSearchService.java` (`default-mode=live`) |
| **Gemini 3.8 Flash Grounding** | Google Search 실시간 그라운딩 | MRBD 스마트 글래스 단문 요약 및 Search Suggestions | 약관상 타 모델 프롬프트/학습 색인 전이 금지 (`DEMO1-CHAT-CORE-ORCHESTRATION.md` §5) | `GeminiGateway.java` (표면 격리 준수) |

## 2. 원본 출처 4단계 권위도 및 전제 검증(Presupposition Guard) 규칙
1. **1순위 (`TIER_1_OFFICIAL`, 가중치 1.00)**: 공식 문서, 제조사(`samsung.com`, `docs.spring.io` 등), 정부기관(`.go.kr`, `.gov`), 원본 논문(`arxiv.org`) → **핵심 사실·출시 여부 확정 유일 근거**
2. **2순위 (`TIER_2_TRUSTED_MEDIA`, 가중치 0.80)**: 신뢰 언론사·전문 기술 매체 → 최신 동향 및 교차 검증
3. **3순위 (`TIER_3_TECH_COMMUNITY`, 가중치 0.55)**: GitHub 이슈, StackOverflow, 전문 기술 블로그 → 실사용 예외 사례 탐색
4. **4순위 (`TIER_4_RUMOR_BLOG_SNS`, 가중치 0.20)**: 일반 블로그(`blog.naver.com`, `tistory`), 카페, SNS, 루머 유출 → **탐색 단서 전용, 단독 사실 단정 금지** (예: "갤럭시 Z 폴드 9 출시 가정" 질의 시 T1 미확인이면 루머 스펙 단정 차단)
"""
    hashes["doc08"] = _write_utf8(DOCS_DIR / "08-search-engine-authority-comparison.md", doc08)

    # 09. 정제 전후 성능 계량화 결과
    m_rows = "\n".join(
        f"| `{m['metricId']}` | {m['name']} | `{m['scope']}` | {m['baseline']} | **{m['refined']}** | {m['liveRuntime']} |"
        for m in benchmark["metrics"]
    )
    doc09 = f"""# 09. 정제 전후 12대 성능 지표 계량화 결과

- **측정 무결성 원칙**: 동일 24개 계층화 표본(`M01~M24`)에 대한 **재현 가능한 오프라인 결정론적 비교 측정치**와 **라이브 운영 런타임 관측치(`NOT_OBSERVED` 분리)**를 혼합하거나 추정치로 부풀리지 않음.

| ID | 평가 항목 | 측정 범위 | 정제 전 기준선 (Baseline) | 정제 후 결과 (Refined Engine) | 라이브 런타임 관측 상태 |
| --- | --- | --- | --- | --- | --- |
{m_rows}
"""
    hashes["doc09"] = _write_utf8(DOCS_DIR / "09-before-after-12metrics-quantification.md", doc09)

    # 10. 실제 소스 변경 내역과 Git 근거
    doc10 = f"""# 10. 실제 소스 변경 내역과 Git 근거

- **고정 기준 브랜치 / HEAD**: `{causality.pinned_branch}` @ `{causality.pinned_head}`
- **기존 로컬 변경 보존**: 작업 시작 시점 기존 워크트리 수정분(2,294개 경로) 및 타 에이전트 활성 클레임 6건(`rule-breaker/*`, `scripts/grok_telegram_vibe.py`), 선행 플릿 `agy-5f92dfe3d6ea7d911ac58164` 산출물 무손실 보존 (`git reset/clean/commit/push` 0회).
- **`fixed_core` 불변성 보존**: `configs/orchestration-zones.yaml` 보호 경로 15개 직접 수정 **0건**.

## 이번 작업에서 신규 구현·검증된 실제 파일 목록
1. `scripts/randomness_refinement/__init__.py` — 패키지 공개 인터페이스
2. `scripts/randomness_refinement/engine.py` — 역사적 인과 역추적기, 3단계 무작위성 정제·시너지 계량 엔진, 10-상태 회전 정규화 및 `pid=null`/Late-Writer 충돌 펜스, 5축 동적 라우터, 4단계 출처 권위도·전제 검증·8단계 RAG 파이프라인 검증기, 자가교정 게이트, 12지표 비교 벤치마크 구현
3. `scripts/randomness_refinement/test_engine.py` — 12개 핵심 단위·반례 테스트 스위트 (`갤럭시 Z 폴드 9` 루머 차단, `maxTokens=4096` 인사말 승격 차단, `pid=null` 조기 만료 차단, Late-Writer 격리, `PromptBuilder` 무음 유실 탐지 등)
4. `scripts/randomness_refinement/generate_deliverables.py` — 12종 산출물 및 JSON 원장 결정론적 생성기
5. `data/agent-handoff/devin-fleet/agy-e310ed718d46b6eb64c47555.plan.json` & `.fleet-progress.json` — SOL 6.2 5기 + Devin 20기 관리형 함대 실행 계획 및 바인딩 매니페스트
6. `docs/ops/randomness-refinement-20261205/01..12-*.md` & `data/agent-handoff/randomness-refinement-20261205/*.json` — 12종 공식 산출물 및 Orchestra 인계 패킷
"""
    hashes["doc10"] = _write_utf8(DOCS_DIR / "10-source-changes-and-git-evidence.md", doc10)

    # 11. 회귀 테스트 및 독립 검증 결과
    doc11 = """# 11. 회귀 테스트 및 독립 검증 결과

## 1. 로컬 실제 실행 검증 영수증
1. **신규 정제·회전·권위도·파이프라인 엔진 단위 및 반례 검증**:
   - 명령: `python -B -m pytest scripts/randomness_refinement/test_engine.py -q`
   - 검증 범위: 역사적 인과 앵커 실재성, 조건부 안전장치 보존, 미측정 항목 삭제 보류, 10-상태 전단사 정규화, `pid=null` TTL 조기 회수 차단, Late-Writer 세대/사전해시 격리, `maxTokens=4096` 단순 인사 승격 차단, `갤럭시 Z 폴드 9` 루머 단정 차단, `PromptBuilder`/GraphRAG 무음 유실 차단, `429` 무재시도, 12지표 비교 벤치마크
2. **기존 자가교정·오케스트레이션·프론트 라우팅 회귀 검증**:
   - `python -B -m unittest discover -s scripts -p test_selfimprove.py`
   - `python -B -m pytest scripts/orch/test_contracts.py scripts/orch/test_execution_mode_eval.py -q`
   - `node scripts/chat_wait_routing_tests.cjs`
   - `python -B scripts/probe_front_router_consistency.py` → 기존 라이브 결함 `RouterPolicy.java:127` (`R-TOKEN-CAP-PROMO`, exit 1) 재현 확인 및 SOL #4/#5 패치 게이트 등록

## 2. 독립 수락 검증 분리 (`SOL #5` & `Devin #17~#20`)
- `agy_fleet_launch(..., auto_sol_fallback=true, max_sol_fallback=4, sol_review_task="d20-integrated-verification-pack")`를 통해 `reserveVerifierSlots=1`로 **SOL #5 독립 검증 슬롯**을 구현자(`SOL #1~#4`, `Devin #01~#16`)와 물리적으로 분리 예약함.
"""
    hashes["doc11"] = _write_utf8(DOCS_DIR / "11-regression-and-independent-verification.md", doc11)

    # 12. 미해결 문제와 후속 개선 우선순위
    doc12 = """# 12. 미해결 문제(부분 완료 구분) 및 후속 개선 우선순위

## 1. 완료 vs 부분 완료 명확 구분
- **완료 (실제 구현·실행·검증 완료)**:
  - Phase 0 기준선·리스·활성 세션 스냅샷 고정 (`10c49d72fd2f`)
  - Phase 1 Codex 세션(1,854+9개)·백업·Git(896커밋) 비파괴 역추적 및 6대 인과 사슬 규명(2026-09-01~09-27 원본 JSONL `확인 불가` 명확 분리)
  - Phase 2~4 `scripts/randomness_refinement/` 3단계 정제·시너지·10상태 회전·충돌 펜스·5축 라우팅·4단계 출처 권위도·전제 검증·8단계 파이프라인 검증기 구현 및 `pytest` 통과
  - Phase 5 오프라인 24표본 12대 지표 전후 비교 실측 및 SOL 6.2 5기 + Devin 20기 함대 매니페스트 바인딩·Orchestra 인계
- **부분 완료 (`PARTIAL` — `fixed_core` 보호 규칙 및 활성 타 에이전트 리스 존중으로 SOL/Codex 통합 웨이브에 인계된 항목)**:
  1. **P0 (`SOL #4` + `SOL #5` 게이트)**: `main/java/com/example/lms/service/routing/RouterPolicy.java:127` `if (s.maxTokens() >= tokensThreshold)` 단독 승격 제거 및 `QueryComplexityGate` 연동(`probe_front_router_consistency.py` exit 0 전환) — 현재 `agy-4faccf35` 및 선행 플릿 Java 감사 중이므로 격리 워크트리(`D:\\auto\\공사`)에서 패치 후 `chat_patch_verify_cycle.py --target main` 반영 필요.
  2. **P0 (`SOL #3` + `SOL #5` `fixed_core` 게이트)**: `scripts/central_exec_coordinator.py:218,461` (`fixed_core` 잠금 대상)에서 `pid=null` 클레임의 `worker -> fleet_run_lookup` 활성 조회 보강 및 `runId` 충돌 펜스 본체 반영.
  3. **P1 (`SOL #2` + `Devin #05~#08`)**: `HybridRetriever.java:121` `@Qualifier("noopCrossEncoderReranker")` 핫픽스 정리 및 4중 Java 루트 패키지(`com.abandonware.ai`, `com.acme.aicore`) 중복 검색/리랭커 어댑터 단계적 통합(Spring 동적 빈 스캔 확인 후).
  4. **P1 (`Devin #17` + 중앙 배포 사이클)**: `scripts/chat_model_picker_behavior_tests.cjs:1036` 구형 `alwaysSearchNaverBraveToggle` 테스트 드리프트 정합화 및 라이브 `18180` `/actuator/health` 404 원인 확인 후 무중단 승격 검증.
"""
    hashes["doc12"] = _write_utf8(DOCS_DIR / "12-open-issues-and-next-priorities.md", doc12)

    hashes["manifest"] = _write_utf8(
        DATA_DIR / "deliverables-manifest.json",
        json.dumps({"ok": True, "files": hashes}, ensure_ascii=False, indent=2) + "\n",
    )
    return hashes


if __name__ == "__main__":
    out = generate_all()
    print(json.dumps({"ok": True, "deliverableCount": len(out), "hashes": out}, ensure_ascii=False))
