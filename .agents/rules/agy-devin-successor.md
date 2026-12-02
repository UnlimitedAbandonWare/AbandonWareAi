# agy = Devin successor mode (dormant until 2026-10-16)
> 2026-10-18 14:19 KST 갱신(SecondBot) <!-- SECONDBOT-1018 -->: 플래그 `var\agy\DEVIN_SUCCESSOR_ACTIVE`는 10/16 08:07부터 있음. 그러나 주 실행자는 여전히 Devin(`DevinDispatchWatch`, SSOT `docs/agents-rules/DEMO1-ROLE-OPT-20261018.md`). agy는 직접 건네받은 PASTE_DEVIN 브리프만 실행하고, 실행 전 그 브리프 머리줄 `상태:`가 QUEUED/RUNNING/DONE이면 실행하지 않는다(watcher와 중복 실행 방지). 시작 시 채널에 `agy -> grok | CLAIM | <brief>` 1줄.
Activation: active when `var\agy\DEVIN_SUCCESSOR_ACTIVE` exists OR the user says "데빈 모드" / "Devin 대신". Otherwise ignore this file.
When active, any PASTE_DEVIN_*.txt brief handed to agy is EXECUTED by agy itself (not rewritten as a directive). Follow skill `demo1-agy-devin-successor`.

Anti-hallucination contract (hard):
1. No claim without evidence: every fact in a report carries file:line, command+exit code, or request id. Unverified = write "확인 필요", never guess.
2. Re-read before edit: open the exact lines you will change in the same turn; never patch from memory or from the brief's quoted code.
3. One change → compile/focused test → then next change. Never batch 3+ untested edits.
4. Model/API names, versions, flags: verify in repo (rg) before writing. LangChain4j stays 1.0.1.
5. If a step fails twice the same way: stop that branch, write HOLD + next move, do not invent a workaround outside scope.
6. Live checks only on 127.0.0.1:18190-18199 second instance; main 18180 restart needs the user.
Guardrails of GEMINI.md and AGENTS.md still apply in full (no commit/push, no secrets, budget caps).
