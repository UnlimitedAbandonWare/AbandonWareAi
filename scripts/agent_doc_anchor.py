#!/usr/bin/env python3
"""agent_doc_anchor.py — Anti-Hallucination Targeted Anchor Extractor & Bookend Injector.

Solves LLM "Lost in the Middle" and context decay issues where agents hallucinate
or violate critical project constraints because they cannot read or retain all 193+
rules in docs/agents-rules and AGENTS.md.

Implements the Bookend Strategy + Dynamic Context Injection:
- Front Bookend: Invariant anchors mapped to task target files & keywords
- Back Bookend: Recency reminder at the prompt tail to prevent drift right before generation

Usage:
    python -B scripts/agent_doc_anchor.py inject --files "main/.../ChatService.java" --goal "RAG 모델 라우팅 수정"
    python -B scripts/agent_doc_anchor.py test
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]

# Invariant Anchor Rules mapped from AGENTS.md and docs/agents-rules/
ANCHOR_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "id": "PORT_18180_FREE",
        "name": "18180 포트/서버 재시작 전면 허용 (재시작 금지 환각 차단)",
        "patterns": [r"18180", r"port", r"server", r"start-rag", r"restart", r"재시작", r"포트", r"서버", r"자바", r"backend"],
        "always": False,
        "anchor_line": (
            "- [PORT_18180_FREE] 18180 및 모든 서버/포트 재시작은 100% 전면 자유(FREE). "
            "CLAIM이나 발표 불필요; 브리프/채널에 '재시작 금지'라고 적는 행위 자체가 엄격히 금지됨."
        ),
    },
    {
        "id": "FROZEN_SURFACE",
        "name": "chat.js 및 보안 설정 영구 동결 (임의 수정 환각 차단)",
        "patterns": [r"chat\.js", r"frontend", r"static", r"ui", r"js", r"html", r"css", r"display", r"receiver"],
        "always": False,
        "anchor_line": (
            "- [FROZEN_SURFACE] chat.js는 영구 동결 상태(수정 절대 금지). "
            "UI 수정 시 chat-model-picker.js 등 전용 모듈만 수정할 것. .env*, .secrets*, keyring 열람/수정 금지."
        ),
    },
    {
        "id": "DEPENDENCY_PIN",
        "name": "LangChain4j 1.0.1 및 의존성 고정 (임의 버전 업그레이드 차단)",
        "patterns": [r"build\.gradle", r"gradle", r"pom\.xml", r"package\.json", r"dependency", r"langchain4j", r"의존성", r"버전", r"라이브러리"],
        "always": False,
        "anchor_line": (
            "- [DEPENDENCY_PIN] dev.langchain4j 의존성은 정확히 1.0.1 로 고정. "
            "새 프레임워크/외부 데몬/패키지 임의 설치 금지. Spring Boot 기존 버전 엄격 유지."
        ),
    },
    {
        "id": "MODEL_PRIORITY",
        "name": "사용자 챗 모델 1순위 ChatGPT OAuth (Groq 기본 지정 환각 차단)",
        "patterns": [r"model", r"routing", r"chat", r"llm", r"gemini", r"openai", r"groq", r"luna", r"terra", r"모델", r"라우팅", r"챗"],
        "always": False,
        "anchor_line": (
            "- [MODEL_PRIORITY] /chat 모델 우선순위: 1순위 ChatGPT OAuth Luna/Terra (chatgpt-oauth:*), "
            "2순위 remote paid API, 3순위 Gemini API. Groq는 기본/1순위 절대 불가."
        ),
    },
    {
        "id": "VERIFY_TRUTH_NOT_RUN",
        "name": "실제 검증 결과만 PASS 인정 (가짜 통과/assertion 삭제 환각 차단)",
        "patterns": [],
        "always": True,  # 항상 모든 지시서에 주입
        "anchor_line": (
            "- [VERIFY_TRUTH] 안 돌린 확인은 반드시 'NOT_RUN + 이유'로 명시(PASS 전환 엄격 금지). "
            "테스트 assertion 삭제/약화 금지, @Disabled 금지. 오직 실제 exit 0 및 로그 증거만 유효."
        ),
    },
    {
        "id": "SINGLE_TURN_NO_QUIZ",
        "name": "단일 턴 무인 완결 (사용자 질문 핑퐁 및 승인 대기 차단)",
        "patterns": [],
        "always": True,  # 항상 모든 지시서에 주입
        "anchor_line": (
            "- [SINGLE_TURN_AUTO] 사용자는 1턴만 발화 후 부재하므로 중간 질문/확인/선택지 카드 제시 절대 금지. "
            "불확실성은 안전 기본값으로 자체 확정하고 30초 내 자동 승인(DEMO1-TIMEOUT-AUTO-APPROVE) 후 계속."
        ),
    },
    {
        "id": "GIT_LOCAL_FIRST",
        "name": "Git 원격 작업 및 위험 명령 차단",
        "patterns": [],
        "always": True,  # 항상 모든 지시서에 주입
        "anchor_line": (
            "- [GIT_LOCAL_FIRST] git push/pull/fetch/merge/rebase/reset/clean 및 git add -A 전면 금지. "
            "커밋은 오직 agent_git_vibe_commit.py 로만 단일 진입."
        ),
    },
    {
        "id": "SECRETS_NEVER",
        "name": "비밀값 열람·출력·커밋 전면 금지",
        "patterns": [],
        "always": True,  # 항상 모든 지시서에 주입
        "anchor_line": (
            "- [SECRETS_NEVER] .env*/.secrets*/auth.json/토큰·비밀값은 열람·출력·로그·커밋 전면 금지. "
            "환경변수 이름만 사용하고 값은 절대 출력하지 않음. 401/403/429 응답은 재시도 금지."
        ),
    },
    {
        "id": "NO_PAID_API",
        "name": "외부 유료 API 실호출 금지",
        "patterns": [],
        "always": True,  # 항상 모든 지시서에 주입
        "anchor_line": (
            "- [NO_PAID_API] 외부 유료 API 실호출 금지. 웹사실 확인은 공식 URL 없으면 '확인 필요'로 기록."
        ),
    },
    {
        "id": "FOREIGN_LEASE",
        "name": "수정 허용 범위 외 및 타 에이전트 파일 읽기 전용",
        "patterns": [],
        "always": True,  # 항상 모든 지시서에 주입
        "anchor_line": (
            "- [FOREIGN_LEASE] '수정 허용' 목록 외 파일과 타 에이전트 lease·journal·ledger 파일은 읽기 전용. "
            "docs/PROJECT_STATUS.md, AGENTS.md, .windsurf/rules/*, .agents/skills/* 는 브리프가 명시한 경우만 편집."
        ),
    },
    {
        "id": "FOCUSED_TEST_ONLY",
        "name": "전체 테스트 스위트 실행 금지 (포커스 테스트만)",
        "patterns": [r"test", r"gradle", r"테스트", r"빌드", r"junit", r"pytest"],
        "always": False,
        "anchor_line": (
            "- [FOCUSED_TEST_ONLY] 전체 테스트 스위트(:test 등 blanket test) 실행 금지. "
            "변경 표면의 포커스 테스트만 실행하고 실제 exit 0 로그를 증거로 남김."
        ),
    },
    {
        "id": "LENS_VISUAL_VERIFY",
        "name": "Meta 렌즈 표시 변경 시 600x600 실렌더 증거 필수",
        "patterns": [r"receiver\.js", r"lens", r"display/meta", r"렌즈", r"디스플레이", r"600x600"],
        "always": False,
        "anchor_line": (
            "- [LENS_VISUAL_VERIFY] assets/display/meta/** (receiver.js, index.html, css) 또는 렌즈 줄 예산 변경 시 "
            "node tools\\lens_visual_check\\lens_visual_check.cjs 600x600 PNG+results.json 증거 필수 — 없으면 최대 PARTIAL."
        ),
    },
    {
        "id": "OPENSSL_IMMUTABLE",
        "name": "openssl 키 이름·값·형식·구조 불변",
        "patterns": [r"openssl", r"opnessl", r"keystore", r"인증서", r"certificate"],
        "always": False,
        "anchor_line": (
            "- [OPENSSL_IMMUTABLE] openssl 관련 키 이름·값·형식·구조는 불변 — 변경·정규화·이름 수정 금지."
        ),
    },
    {
        "id": "PRIMARY_SURFACE_CHAT",
        "name": "주 표면은 /chat — interview는 디버그 전용",
        "patterns": [r"/chat", r"interview", r"기동", r"부팅", r"boot", r"chat works"],
        "always": False,
        "anchor_line": (
            "- [PRIMARY_SURFACE] 'chat 동작'/기동 판정은 주 표면 /chat(local http://127.0.0.1:18180/chat)에서만 내림. "
            "interview 페이지는 로컬 디버그 전용 보조 증거."
        ),
    },
]


def extract_anchors(files: List[str], goal: str) -> Tuple[str, str]:
    """Analyzes target files and goal text to extract relevant Front & Back Bookends.

    Returns:
        (front_bookend_markdown, back_bookend_markdown)
    """
    matched_anchors: List[str] = []
    combined_text = (goal + " " + " ".join(files)).lower()

    for item in ANCHOR_DEFINITIONS:
        if item["always"]:
            matched_anchors.append(item["anchor_line"])
            continue

        for pat in item["patterns"]:
            if re.search(pat, combined_text, re.IGNORECASE):
                matched_anchors.append(item["anchor_line"])
                break

    # Construct Front Bookend (Placed right after task metadata)
    front_bookend = (
        "## 📌 필수 불변 앵커 (문서 미열람 환각 방지 타점 · Bookend Primacy)\n"
        + "\n".join(matched_anchors)
    )

    # Construct Back Bookend (Placed at the very tail of the brief to exploit Recency effect)
    back_bookend = (
        "<!-- [DYNAMIC_BACK_BOOKEND: RECENCY REMINDER] -->\n"
        "[ANTI-HALLUCINATION RECENCY CHECK]\n"
        "생성 직전 마지막 자가 점검 (Lost-in-the-Middle 차단):\n"
        "1. chat.js, .env*, .secrets*, 타 에이전트 lease 파일을 단 한 줄도 건드리지 않았는가?\n"
        "2. 실제로 실행하지 않은 테스트를 허위 PASS 처리하지 않고 'NOT_RUN'으로 정직하게 보고했는가?\n"
        "3. 18180 서버 재시작이 금지되었다고 오판하거나, 질문/선택지를 띄우며 멈추지 않았는가?\n"
        "[ANTI-STOP] 위 3대 앵커를 100% 준수하고 보고서를 작성한 뒤 정상 종료하세요."
    )

    return front_bookend, back_bookend


def main() -> int:
    # cp949 등 비-UTF-8 콘솔에서 '📌'/이모지 출력 시 UnicodeEncodeError로 죽는 것을 방지
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Extract anti-hallucination anchors and bookends")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    inject_parser = subparsers.add_parser("inject", help="Extract anchors for given files and goal")
    inject_parser.add_argument("--files", default="", help="Comma-separated files")
    inject_parser.add_argument("--goal", default="", help="Task goal")
    inject_parser.add_argument("--json", action="store_true", help="Output as JSON")

    test_parser = subparsers.add_parser("test", help="Self-test anchor extraction")

    args = parser.parse_args()

    if args.subcommand == "test":
        scenarios = 0

        # Test 1: Frontend task with chat.js mention
        front, back = extract_anchors(["src/main/resources/static/chat.js"], "챗 UI 개선")
        assert "FROZEN_SURFACE" in front, "Failed to match FROZEN_SURFACE"
        assert "VERIFY_TRUTH" in front, "Failed to include always rules"
        assert "[ANTI-HALLUCINATION RECENCY CHECK]" in back, "Failed to generate back bookend"
        scenarios += 1

        # Test 2: Java backend task with 18180 restart
        front2, _ = extract_anchors(["src/main/java/ChatService.java"], "18180 포트 재시작 및 RAG 갱신")
        assert "PORT_18180_FREE" in front2, "Failed to match PORT_18180_FREE"
        assert "MODEL_PRIORITY" in front2, "Failed to match MODEL_PRIORITY"
        scenarios += 1

        # Test 3: Meta lens receiver task -> visual verify anchor
        front3, _ = extract_anchors(["main/resources/static/assets/display/meta/receiver.js"], "렌즈 표시 줄 예산 수정")
        assert "LENS_VISUAL_VERIFY" in front3, "Failed to match LENS_VISUAL_VERIFY"
        assert "FROZEN_SURFACE" in front3, "Failed to match FROZEN_SURFACE on lens task"
        scenarios += 1

        # Test 4: Gradle/test task -> focused-test anchor
        front4, _ = extract_anchors(["build.gradle"], "테스트 회귀 수정")
        assert "FOCUSED_TEST_ONLY" in front4, "Failed to match FOCUSED_TEST_ONLY"
        assert "DEPENDENCY_PIN" in front4, "Failed to match DEPENDENCY_PIN"
        scenarios += 1

        # Test 5: Always-on invariants must appear in every brief regardless of task
        front5, _ = extract_anchors([], "")
        for invariant in ("SECRETS_NEVER", "NO_PAID_API", "FOREIGN_LEASE",
                          "VERIFY_TRUTH", "SINGLE_TURN_AUTO", "GIT_LOCAL_FIRST"):
            assert invariant in front5, f"Missing always-on invariant {invariant}"
        scenarios += 1

        print(f"[PASS] agent_doc_anchor self-tests passed successfully ({scenarios}/{scenarios} scenarios).")
        return 0

    if args.subcommand == "inject":
        raw_files = [f.strip() for f in args.files.split(",") if f.strip()]
        front, back = extract_anchors(raw_files, args.goal)
        if args.json:
            print(json.dumps({"front_bookend": front, "back_bookend": back}, ensure_ascii=False, indent=2))
        else:
            print("=== FRONT BOOKEND ===")
            print(front)
            print("\n=== BACK BOOKEND ===")
            print(back)
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
