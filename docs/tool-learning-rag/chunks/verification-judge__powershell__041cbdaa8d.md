---
id: 041cbdaa8d
task_type: verification-judge
tool: powershell
tool_detail: powershell:Get-Content
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [bounded-read, brief, powershell, utf8]
source_session: [20261110-1438/sol-01]
---

# Windows PowerShell에서 UTF-8 한글 브리프의 허용 경로나 테스트 계약을 읽어야 할 때 사용한다.

- 도구 후보: **powershell** (powershell:Get-Content)
- 이유: 인코딩을 생략한 첫 읽기에는 깨진 한글이 나타났고 -Encoding UTF8로 선택 행을 다시 읽자 허용 범위와 Node 명령이 정상 표시됐다.
- 피할 것: 기본 인코딩에 의존해 깨진 텍스트를 계약으로 해석하거나 파일 전체를 반복 출력하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-01 (codex/DONE?(no patch/test evidence))
- 증거: %USERPROFILE%\.codex\sessions\2026\11\10\rollout-2026-11-10T10-36-47-01a1c319-bf5c-7b80-9746-3aecf95bab6c.jsonl:16; %USERPROFILE%\.codex\sessions\2026\11\10\rollout-2026-11-10T10-36-47-01a1c319-bf5c-7b80-9746-3aecf95bab6c.jsonl:18; %USERPROFILE%\.codex\sessions\2026\11\10\rollout-2026-11-10T10-36-47-01a1c319-bf5c-7b80-9746-3aecf95bab6c.jsonl:30; %USERPROFILE%\.codex\sessions\2026\11\10\rollout-2026-11-10T10-36-47-01a1c319-bf5c-7b80-9746-3aecf95bab6c.jsonl:32
