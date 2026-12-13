---
id: e2e84815b2
task_type: test-writing
tool: exec-+-get_output
tool_detail: exec(background) + get_output(shell_id, timeout 280s)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [background, exec, gradle, long-running]
source_session: [20261110-1438/devin-14]
---

# Gradle/JVM 실행이 수 분 걸려 foreground exec이 10초에 끊길 때

- 도구 후보: **exec-+-get_output** (exec(background) + get_output(shell_id, timeout 280s))
- 이유: 자동 백그라운드 전환 후 get_output으로 완료까지 한 번 대기; 재실행 없이 runId 회수
- 피할 것: 짧은 timeout 재발사 — Gradle JVM 중복 기동 비용
- 근거를 보고한 분석: 20261110-1438/devin-14 (devin/EXITED_UNVERIFIED)
- 증거: conversation.export:2255 (background b1660e); conversation.export:2292 (get_output 완료 회수)
