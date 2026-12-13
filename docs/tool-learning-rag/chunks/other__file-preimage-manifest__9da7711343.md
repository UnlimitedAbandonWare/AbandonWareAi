---
id: 9da7711343
task_type: other
tool: file-preimage-manifest
tool_detail: file-preimage-manifest
confidence: 0.76
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [manifest, scope, untracked]
source_session: [20261110-2246/sol-01]
---

# 허용 파일이 Git 미추적 디렉터리에 있어 변경 범위를 증명해야 할 때

- 도구 후보: **file-preimage-manifest** (file-preimage-manifest)
- 이유: git diff가 비어 있어 범위 확인에 실패했다. 따라서 사전 파일 목록과 해시의 사후 대조를 권장하되 이 세션에서 완전한 대조 성공은 확인되지 않았다.
- 피할 것: 빈 git diff를 무변경 또는 범위 준수 증거로 사용하지 않는다.
- 근거를 보고한 분석: 20261110-2246/sol-01 (devin/DONE)
- 증거: %USERPROFILE%\grokbot-tools\devin-dispatch\runs\20261110-094822_PASTE_DEVIN_oa-08_connector-registry_20261110_2f68135a\conversation.export:2036; %USERPROFILE%\grokbot-tools\devin-dispatch\runs\20261110-094822_PASTE_DEVIN_oa-08_connector-registry_20261110_2f68135a\conversation.export:2328
