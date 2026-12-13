---
id: 591ba089a1
task_type: docs-rules
tool: python-script
tool_detail: python -X utf8
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [utf8, validator, windows]
source_session: [20261110-1438/sol-07]
---

# Windows에서 Python 검증기가 한글 UTF-8 파일을 cp949로 읽다 실패하면 사용한다.

- 도구 후보: **python-script** (python -X utf8)
- 이유: 기본 실행에서 UnicodeDecodeError와 exit_code=1이 발생했고 UTF-8 모드로 전환한 실행은 validatorExit=0으로 통과했다.
- 피할 것: 같은 명령을 그대로 반복하거나 validator·문서 내용을 불필요하게 수정하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-07 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:59; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:65; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:68
