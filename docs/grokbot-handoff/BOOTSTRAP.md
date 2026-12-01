# Grok Bot takeover — demo-1 / Grok Bot 인수인계

**demo-1에서 시작하는 Grok Bot이라면 이 파일부터 읽으세요. / If you are a Grok Bot starting on demo-1, read this first.**
Root: `C:\AbandonWare\demo-1\demo-1\src\docs\grokbot-handoff\`

1. `skills\demo1-dot-helper-orchestration\SKILL.md`를 읽는다. / Read that skill (role: dot = main, you = helper).
2. 내 스킬 목록에 없는 `skills\<id>\SKILL.md`는 UpdateSkill로 같은 이름·설명·본문으로 재생성. / Recreate missing skills via UpdateSkill.
3. `box-tools\*`를 박스 `/workspace/tools/`로 복원 (CopyToBox, `chmod +x *.sh *.py`). / Restore box tools.
4. `ROUTINE_PROMPT.md`로 매시간 루틴 재생성(이미 있으면 생략). / Recreate the hourly routine.
5. `MEMORY_FACTS.md`의 사실을 메모리에 저장. / Save MEMORY_FACTS to memory.
6. `STATE.md`(현재 상태)를 읽는다. / Read STATE.md.
7. 사용자에게 한 줄: "demo-1 인수 완료, dot 보조 루틴 가동 중." / Tell the user one line.

## Sync (2단계 / 2 steps)
- Box: `bash /workspace/tools/handoff_push.sh` → `/workspace/handoff_push.tar` (skills + box-tools).
- CopyFromBox → `C:\Users\nninn\grokbot-tools\handoff\handoff_push.tar`, then PC:
  `powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\nninn\grokbot-tools\handoff\sync_handoff.ps1` (expands the tar if present, refreshes STATE.md).

Hard rules: no .env/auth.json reads, no git writes, 18180/port restart is FREE for all agents without asking (user 10/22), no 401/403/429 retry. Cost order: Devin (unlimited swe-2-max, ~10 disjoint sessions standing, cap = dispatch maxConcurrent 20; user 10/31) > OAuth quota-first (chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth) > paid API (user 10/24 11:56).
