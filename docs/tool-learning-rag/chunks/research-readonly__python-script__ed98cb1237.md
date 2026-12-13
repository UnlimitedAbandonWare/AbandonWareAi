---
id: ed98cb1237
task_type: research-readonly
tool: python-script
tool_detail: script:chan.py
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [chan.py, channel-line, dry-run-first, utf8-nobom]
source_session: [20261110-1438/devin-01]
---

# GROK_DOT_CHANNEL.md에 DONE/PARTIAL 한 줄을 붙여야 할 때

- 도구 후보: **python-script** (script:chan.py)
- 이유: chan.py는 기본 타겟이 ~/Downloads/GROK_DOT_CHANNEL.md로 헤더 요구와 일치하고 형식·인코딩을 스크립트가 책임진다. --help→dry-run→실append 순서가 검증 비용을 최소화한다.
- 피할 것: Add-Content 직접 append — UTF-8 BOM·형식·경로 불일치 리스크(devin-io-pitfalls).
- 근거를 보고한 분석: 20261110-1438/devin-01 (devin/DONE)
- 증거: conversation.export exec: 'chan.py append --help', dry-run, 실append + Tail 확인; stdout.txt:17
