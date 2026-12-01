#!/usr/bin/env python3
"""Generate 10 SWE-2 FIT-compliant Devin briefs and 3 Codex SOL briefs for Jev & ExtremeZ orchestration."""
import os
from pathlib import Path

DOWNLOADS = Path(r"C:\Users\nninn\Downloads")
DATE_STR = "20261111"

SKILLS_HEADER = "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @awx-uaw-web-research @demo1-agy-devin-vibe-harmony @SKILL.md"

DEVIN_BRIEFS = [
    {
        "id": "DEV-01",
        "slug": "extremez-toolkit-core",
        "files": ["scripts/extremez_toolkit.py"],
        "one_line": "ExtremeZ 통합 CLI 툴킷(scripts/extremez_toolkit.py) 핵심 구현 (status, simulate, expand, fuse, guard, trace)",
        "d1": "scripts/extremez_toolkit.py 기본 아키텍처 및 CLI 파서 구축 (status, simulate, expand, fuse, guard, trace 서브커맨드)",
        "d2": "각 서브커맨드별 safe exit code(0=정상, 3=버스트/확장, 1=위반) 및 JSON 포맷 출력 로직 구현",
        "d3": "scripts/extremez_toolkit.py status 및 simulate 실행 검증 (exit 0)",
        "a1": "python -B scripts/extremez_toolkit.py status --json 실행 시 healthy 또는 degraded JSON 출력 (exit 0)"
    },
    {
        "id": "DEV-02",
        "slug": "extremez-trigger-fixtures",
        "files": ["scripts/fixtures/extremez/trigger_scenarios.json", "scripts/test_extremez_trigger_sim.py"],
        "one_line": "ExtremeZTrigger 32개 조건 매트릭스 시뮬레이션 피스처 및 자동 검증 러너 작성",
        "d1": "scripts/fixtures/extremez/trigger_scenarios.json 생성 (lowRecall, lowAuthority, contradiction, urgency, highRiskTail 32개 조합)",
        "d2": "scripts/test_extremez_trigger_sim.py 작성하여 32개 케이스별 기대 모드(BURST vs NORMAL) 검증",
        "d3": "python -B scripts/test_extremez_trigger_sim.py 실행으로 32개 전 시나리오 통과 확인 (exit 0)",
        "a1": "모든 시나리오 테스트가 100% 통과하고 fail-soft 동작이 증명될 것"
    },
    {
        "id": "DEV-03",
        "slug": "jev-extremez-bridge",
        "files": ["scripts/jev_extremez_bridge.py", "scripts/test_jev_extremez_bridge.py"],
        "one_line": "Jev 판단(Focus/Expand)과 ExtremeZ 트리거를 파이프라인으로 연결하는 통합 브릿지 도구 개발",
        "d1": "scripts/jev_extremez_bridge.py 구축 (jev_toolkit.py focus 결과와 extremez_toolkit.py simulate 연동)",
        "d2": "scripts/test_jev_extremez_bridge.py 단위 테스트 작성 (Focus 억제 케이스, Expand 부스트 케이스)",
        "d3": "브릿지 CLI 실행 및 테스트 러너 통과 확인 (exit 0)",
        "a1": "python -B scripts/test_jev_extremez_bridge.py 실행 시 0 에러로 완료"
    },
    {
        "id": "DEV-04",
        "slug": "extremez-rrf-evaluator",
        "files": ["scripts/extremez_rrf_evaluator.py", "scripts/fixtures/extremez/rrf_cases.json"],
        "one_line": "ExtremeZ Weighted RRF 퓨전 정량 분석기 개발 및 NDCG/MRR 산출 도구 작성",
        "d1": "scripts/fixtures/extremez/rrf_cases.json 다중 하위 질의 결과 피스처 작성",
        "d2": "scripts/extremez_rrf_evaluator.py 작성 (k-factor 60 기본, RRF 가중 합산 및 랭킹 산출)",
        "d3": "NDCG@5 및 MRR 지표 출력 검증 (exit 0)",
        "a1": "python -B scripts/extremez_rrf_evaluator.py --input scripts/fixtures/extremez/rrf_cases.json 정상 완료"
    },
    {
        "id": "DEV-05",
        "slug": "extremez-prompt-guard",
        "files": ["scripts/check_extremez_prompt_boundary.py"],
        "one_line": "ExtremeZ 경로의 PromptContext 불변 경계 수호 정적 AST 감시 가드 스크립트 작성",
        "d1": "scripts/check_extremez_prompt_boundary.py 작성 (AST 정적 분석으로 setFinalPromptText 직접 호출 탐지)",
        "d2": "main/java/**/burst/** 및 nova/extremez/** 전수 검사 로직 구현",
        "d3": "가드 실행으로 위반 0건 확인 (exit 0)",
        "a1": "python -B scripts/check_extremez_prompt_boundary.py 실행 시 RESULT: PASS (exit 0) 출력"
    },
    {
        "id": "DEV-06",
        "slug": "jev-mock-gateway-expansion",
        "files": ["scripts/jev_mock_gateway.py", "scripts/fixtures/jev/extremez_combo_fixtures.json"],
        "one_line": "Jev Gateway Mock 서버에 ExtremeZ 결합 시나리오(Expand+Contradiction) 모의 피스처 확장",
        "d1": "scripts/fixtures/jev/extremez_combo_fixtures.json 생성 (모의 evaluate 응답 페이로드)",
        "d2": "scripts/jev_mock_gateway.py에 ExtremeZ 콤보 엔드포인트 핸들러 확장",
        "d3": "Mock 서버 로컬 기동 및 요청/응답 검증 (exit 0)",
        "a1": "Mock 서버가 ExtremeZ 결합 피스처를 규격에 맞게 반환"
    },
    {
        "id": "DEV-07",
        "slug": "extremez-tracestore-verifier",
        "files": ["scripts/verify_extremez_tracestore.py"],
        "one_line": "ExtremeZ 필수 TraceStore 6대 키셋 정합성 감사 스크립트 개발",
        "d1": "scripts/verify_extremez_tracestore.py 작성 (extremez.activated, extremeZ.subQueryCount 등 검증)",
        "d2": "트레이스 JSON 로그 및 Mock 트레이스 입력 파서 구현",
        "d3": "키 누락 탐지 및 양호 상태 검증 (exit 0)",
        "a1": "python -B scripts/verify_extremez_tracestore.py 실행 시 검증 리포트 정상 출력"
    },
    {
        "id": "DEV-08",
        "slug": "extremez-cancel-shield-stress",
        "files": ["scripts/test_extremez_cancel_shield.py"],
        "one_line": "ExtremeZ 하위 질의 fan-out 캔슬 쉴드 및 스레드 누수 방지 비동기 부하 하네스 작성",
        "d1": "scripts/test_extremez_cancel_shield.py 작성 (24개 하위 질의 비동기 호출 모의)",
        "d2": "인터럽트 주입 및 타임아웃 발생 시 CancelShieldExecutorService 동작 모의 검증",
        "d3": "스레드 풀 반환 및 fail-soft 격리 확인 (exit 0)",
        "a1": "python -B scripts/test_extremez_cancel_shield.py 실행 시 스레드 누수 0으로 PASS"
    },
    {
        "id": "DEV-09",
        "slug": "extremez-gradle-test-runner",
        "files": ["scripts/run_extremez_gradle_tests.ps1"],
        "one_line": "ExtremeZ 및 QueryBurst 관련 Gradle 단위 테스트 안전 격리 실행 파워쉘 러너 작성",
        "d1": "scripts/run_extremez_gradle_tests.ps1 작성 (gradlew.bat test --tests '*ExtremeZ*' 실행)",
        "d2": "build/test-results XML 파싱하여 간결한 요약 JSONL 리포트 생성 로직 구현",
        "d3": "러너 문법 및 드라이런 검증 (exit 0)",
        "a1": "스크립트 구문 오류 없이 격리 테스트 실행 인터페이스 제공"
    },
    {
        "id": "DEV-10",
        "slug": "jev-extremez-operations-guide",
        "files": ["docs/architecture/JEV_EXTREMEZ_OPERATIONS.md", "scripts/jev_extremez_smoke.py"],
        "one_line": "Jev-ExtremeZ 통합 운영 매뉴얼 문서화 및 13개 레인 원클릭 스모크 검증 스크립트 작성",
        "d1": "docs/architecture/JEV_EXTREMEZ_OPERATIONS.md 작성 (아키텍처, CLI 도구 사용법, Seam 명세)",
        "d2": "scripts/jev_extremez_smoke.py 작성 (전체 툴킷, 피스처, 가드 상태 일괄 검사)",
        "d3": "python -B scripts/jev_extremez_smoke.py 실행 확인 (exit 0)",
        "a1": "docs 문서 등록 및 스모크 스크립트 1회 실행으로 전 레인 상태 확인 가능"
    }
]

CODEX_BRIEFS = [
    {
        "id": "SOL-01",
        "slug": "sol-extremez-jev-seam",
        "files": ["main/java/com/example/lms/service/rag/burst/ExtremeZTrigger.java", "main/java/com/example/lms/assist/JevDecisionAdvisor.java"],
        "goal": "ExtremeZTrigger와 JevDecisionAdvisor 간의 비침습적 Seam 설계 (Jev 판정 신호 수용, fail-soft 기본 보장)",
        "details": "JevDecisionScope 또는 EXPAND 신호 수신 로직 연결. Jev 미가동/장애 시 기존 로컬 규칙으로 100% fail-soft."
    },
    {
        "id": "SOL-02",
        "slug": "sol-burst-rrf-engine",
        "files": ["main/java/com/example/lms/nova/burst/QueryBurstExpander.java", "main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java"],
        "goal": "QueryBurstExpander 토큰/동시성 예산 제어 및 WeightedReciprocalRankFuser 수치 안정성 강화",
        "details": "props.getMaxSubQueries 상한 철저 준수, CancelShieldExecutorService 컨텍스트 보호, RRF 가중치 정밀도 유지."
    },
    {
        "id": "SOL-03",
        "slug": "sol-aspect-tracestore-audit",
        "files": ["main/java/ai/abandonware/nova/orch/aop/ExtremeZBurstAspect.java", "main/java/com/example/lms/service/rag/RagChainConfig.java"],
        "goal": "ExtremeZBurstAspect RRF 정제 일관성 확보 및 TraceStore 듀얼 키셋(extremez.* / extremeZ.*) 완전 기록",
        "details": "Aspect와 SystemHandler 간의 정제 일관성 유지. RagChainConfig 빈 라이프사이클 및 의존성 주입 검증."
    }
]

def main():
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    created = []
    
    for i, b in enumerate(DEVIN_BRIEFS, start=1):
        fname = f"PASTE_DEVIN_jev_extremez_{b['id'].lower()}_{DATE_STR}.txt"
        path = DOWNLOADS / fname
        files_str = ", ".join(b["files"])
        content = f"""{SKILLS_HEADER}
[ANTI-STOP] 사용자 질문 없이 끝까지 완성하고 완료 보고를 남기세요.

# PASTE_DEVIN_jev_extremez_{b['id'].lower()}_{DATE_STR}
- 순번: QUEUED #{i}
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)
ledger: data\\agent-handoff\\devin-jev-extremez-{b['id'].lower()}-{DATE_STR}\\

## 0. 한 줄 목표
{b['one_line']}

수정 허용: {files_str}
절대 금지: main/java/**, src/test/**, chat.js, .env*, .secrets/*, push, commit, 전체 테스트, 비밀

## 작업 단계
D1: {b['d1']}
D2: {b['d2']}
D3: {b['d3']}

## 금지 규칙 (COMMON_RULES)
- git push 금지, git commit 금지, git add -A 금지.
- .secrets, .env*, API 키, 비밀값 출력·열람 절대 금지.
- 제품 Java 코드(main/java/**) 및 chat.js 수정 금지.
- 전체 테스트 스위트(:test) 실행 금지, 타겟 단위 테스트만 실행.
- 외부 API 실호출 0 (mock 및 로컬 피스처만 사용).

## 수락 조건 (Acceptance)
- A1: {b['a1']}
- A2: 수정 허용 목록 외 파일 변경 0
- A3: 미실행 항목은 반드시 NOT_RUN 으로 표기하며 NOT_RUN 이 있으면 완료가 아님
- A4: 종료 보고 맨 위에 다음 한 줄 필수:
  실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

[ANTI-STOP] 묻지 말고 즉시 작업을 완료한 후 최종 결과를 보고하세요.
"""
        path.write_text(content, encoding="utf-8")
        created.append(fname)
        
    for i, b in enumerate(CODEX_BRIEFS, start=1):
        fname = f"PASTE_CODEX_jev_extremez_{b['id'].lower()}_{DATE_STR}.txt"
        path = DOWNLOADS / fname
        files_str = ", ".join(b["files"])
        content = f"""# Codex SOL 6.2 Ultra Brief ({b['id']})
COMMON_RULES: .agents/rules/demo1-common-brief-rules.md 적용

[BRIEF METADATA]
Lane: {b['id']} (Codex SOL 6.2 Ultra)
Topic: {b['slug']}
Date: {DATE_STR}
Agent: CODEX (gpt-6.2-sol ultra)

[TARGET FILES]
수정 허용: {files_str}
절대 금지: chat.js, .env*, .secrets/*, push, commit, 전체 테스트, 비밀

[GOAL]
{b['goal']}

[DETAILS & ACCEPTANCE]
{b['details']}
- PromptContext 단일 조립 경계 준수 (PromptBuilder.build).
- Jev 장애 시 완전 fail-soft 격리.
- 단위 테스트 집중 검증 PASS (전체 build 금지).
- git commit/push 금지, 비밀 노출 0.
"""
        path.write_text(content, encoding="utf-8")
        created.append(fname)

    print(f"Successfully generated {len(created)} SWE-2 FIT-compliant briefs in {DOWNLOADS}")

if __name__ == "__main__":
    main()
