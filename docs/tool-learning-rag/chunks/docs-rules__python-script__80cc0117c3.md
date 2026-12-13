---
id: 80cc0117c3
task_type: docs-rules
tool: python-script
tool_detail: script:skill_frontmatter_lint.py
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [focused-validation, markdown, skill]
source_session: [20261110-1438/sol-07]
---

# 작은 스킬 Markdown 파일의 frontmatter 형식을 검증할 때 사용한다.

- 도구 후보: **python-script** (script:skill_frontmatter_lint.py)
- 이유: 대상 파일 하나에 --path를 지정한 저장소 lint가 위반 0건을 반환했다. 별도 Python 구조 검사는 크기·표 행 수·명령 수·링크를 확인했다.
- 피할 것: 문서 형식 검증을 위해 Gradle 전체 테스트나 실기기 배포를 추가하지 않는다. 이 세션의 성공 범위는 스킬 설치와 정적 검사다.
- 근거를 보고한 분석: 20261110-1438/sol-07 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:54; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:59
