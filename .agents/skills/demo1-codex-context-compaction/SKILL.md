---
name: demo1-codex-context-compaction
description: "Use when a long Codex session nears compaction, after a compaction, or before a big log/test dump: keep state in files, compact at WP boundaries, and resume from a 1-page card instead of re-reading history — 컨텍스트 압축"
---

# Codex context compaction (demo-1)

압축 요약은 기억이 아니라 포인터여야 한다. 상태는 파일에, 대화에는 경로만.

## 왜 (2026-10-12 실측, 세션 01a12ded)
- 압축 3회, 압축 후에도 남는 양 ~155 KB: 앱 컨텍스트 52 KB + AGENTS.md 24 KB(매번 재주입) + 요약 68 KB.
- 요약이 68 KB인 이유: 로그·표·해시·명령 출력이 요약 안에 그대로 들어감. 이건 파일에 있어야 할 내용.

## 규칙
1. **상태 카드 1장**: 작업 폴더에 `RESUME.md`(≤40줄, ≤3 KB)를 유지한다. 항목 고정: 목표 1줄 / 현재 WP / 끝난 것(경로만) / RED·HOLD(원인1+재개조건1) / lease / 다음 한 수 / 금지 3줄. WP가 끝날 때마다 갱신. 자동 생성: python -B tools/codex-context/resume_card.py --task <ID> --root . -o var/<ID>/RESUME.md.
2. **큰 출력은 파일로**: 테스트·gradle·netstat·diff 출력이 40줄을 넘으면 `var/codex-out/<ts>-<name>.log`로 리다이렉트하고, 대화에는 exit code + 마지막 5줄 + 경로만.
3. **WP 경계에서 수동 압축**: 자동 압축을 기다리지 말고 WP 하나 끝나 RESUME.md를 갱신한 직후 `/compact`. 작업 중간(파일 반쯤 수정)에는 압축하지 않는다.
4. **압축 후 첫 행동**: 히스토리를 되짚지 말고 `RESUME.md` → `python -B scripts/task_context.py show --task <ID>` → 필요한 파일만 다시 읽기. 이전 PASS는 source hash가 같을 때만 유효(아니면 STALE_PASS).
5. **같은 내용 반복 금지**: 지시서·AGENTS.md·스킬 본문을 대화에 다시 붙이지 말고 경로+섹션명으로 인용.
6. **세션 교체 기준**: 압축이 3회를 넘었거나, 압축 직후 입력이 창의 50%를 넘으면 새 세션으로 넘긴다. 새 세션 첫 메시지 = RESUME.md 경로 + 지시서 경로 + "히스토리 재생 금지".
7. **요약에 넣을 것/뺄 것**: 넣을 것 = 결정, 열린 RED, 파일:줄, 다음 한 수. 뺄 것 = 명령 출력 원문, 성공한 중간 단계 서술, 해시 목록(파일에 있음), 이미 닫힌 HOLD.

## 점검
- `RESUME.md` 3 KB 이하, 40줄 이하.
- 압축 후 첫 응답이 RESUME.md를 인용하는지.
