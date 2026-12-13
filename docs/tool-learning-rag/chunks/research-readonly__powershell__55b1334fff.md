---
id: 55b1334fff
task_type: research-readonly
tool: powershell
tool_detail: exec(powershell)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [ascii-safe, patch-hygiene, unicode-escape]
source_session: [20261110-1438/devin-02]
---

# 한국어 등 비ASCII 텍스트가 patch/JS 산출물 안에 들어가야 할 때

- 도구 후보: **powershell** (exec(powershell))
- 이유: JS 런타임용 문자열은 \uXXXX 이스케이프로 ASCII-safe하게 두면 exec 전송·diff·검토 전 구간의 인코딩 파손 경로를 제거한다
- 피할 것: 비ASCII 주석/문자열을 패치 원문에 그대로 삽입
- 근거를 보고한 분석: 20261110-1438/devin-02 (devin/DONE)
- 증거: conversation.export:1858 (ASCII-safe 결정); conversation.export:1938 (\uXXXX 블록 삽입)
