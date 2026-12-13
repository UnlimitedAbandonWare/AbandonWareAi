---
id: bc189d1861
task_type: docs-rules
tool: python-script
tool_detail: script:python-helper
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [powershell-quoting, utf8-append, windows]
source_session: [20261110-1438/devin-08]
---

# Windows에서 $/따옴표가 섞인 문자열(채널 라인 등)을 파일에 써야 할 때

- 도구 후보: **python-script** (script:python-helper)
- 이유: powershell -Command 인라인 인용 2회 실패 후, 작은 python 파일을 써서 실행·삭제하는 방식으로 1회에 성공
- 피할 것: powershell -Command 중첩 인용과 bash &&/드라이브 경로 혼용 재시도
- 근거를 보고한 분석: 20261110-1438/devin-08 (devin/PARTIAL)
- 증거: run/stdout.txt 중반 ('$ vars were eaten by shell interpolation ... script file instead'); conversation.export exec commands (_chanline.py 생성/실행/삭제)
