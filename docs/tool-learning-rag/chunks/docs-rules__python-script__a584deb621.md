---
id: a584deb621
task_type: docs-rules
tool: python-script
tool_detail: python:pathlib
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [bounded-read, cli-contract, evidence-needed]
source_session: [20261110-1438/sol-07]
---

# 운영 안내에 기존 스크립트 명령을 넣기 전에 필수 인수와 기본값을 확인할 때 사용한다.

- 도구 후보: **python-script** (python:pathlib)
- 이유: 스크립트에서 LogPath·param·Last 관련 줄만 추출해 Mandatory=true인 -LogPath와 Last=3을 확인했고 문서에 실행 조건을 명시했다.
- 피할 것: 실제 로그 경로 없이 명령을 실행해 필수 입력 대기에 빠지거나 reader·기기 성공을 추정하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-07 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:33; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:36; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:41; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:71
