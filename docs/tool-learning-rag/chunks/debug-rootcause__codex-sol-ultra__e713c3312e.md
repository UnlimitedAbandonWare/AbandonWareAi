---
id: e713c3312e
task_type: debug-rootcause
tool: codex-sol-ultra
tool_detail: codex-sol-ultra
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [agent-routing, fallback, receipt, verification]
source_session: [20261110-1438/sol-03]
---

# 다른 에이전트의 검토를 채택할 때는 주판정자가 실제 provider·fallback·delivery 영수증을 함께 확인한다.

- 도구 후보: **codex-sol-ultra** (codex-sol-ultra)
- 이유: GLM 반환의 provider는 vercel-glm이지만 fallbackUsed=true였고 부모 판정은 accepted=false로 남겨 성공 오인을 피했다.
- 피할 것: status=SUCCESS나 delivery marker 하나만으로 지정 모델의 검토 완료를 인정하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-03 (codex/PARTIAL)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:163; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:268; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:613
