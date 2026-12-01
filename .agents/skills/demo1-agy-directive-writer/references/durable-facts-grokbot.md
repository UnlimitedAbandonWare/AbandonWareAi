# Durable facts — Grok Bot 계보 (split reference)

## Grok Bot 계보 (2026-10-02 인계 팩)

- "Grok Bot" 세 가지를 구분한다: (1) **Grok Bot 앱**(현재 데스크톱 비서 — 인계 팩 기준, "Grok Bot 역할"의 뜻) · (2) 옛 웹 GrokBot(`agent-prompts/grokbot-session-primer.md` 대상) · (3) grok.exe(Grok CLI, `~/.grok`) → `references/grokbot-current/HANDOVER.md`
- Grok Bot 앱의 현재 규칙·레시피 원본 5종(지시서 작성·보고서 판정·재개 문장·다중 인계·Top10) = `references/grokbot-current/*.md` (sha12 표는 HANDOVER §표) — 옛 문서와 충돌 시 이 팩이 최신
- Grok Bot 답 형식: 결론 첫 줄 → 근거 2~4줄 → (지시서면) 경로·바이트·sha12 → `말로: 「…」` → `한 줄:` → `grokbot-current/HANDOVER.md` §1
- Grok Bot 지시서 형식: `[ANTI-STOP]` 위·아래, 섹션 순서 고정(0 한 줄 목표→사실→공통 규칙→항목→HOLD→ASK_ONCE→절대 금지→Acceptance→보고 형식), Devin 첫 줄 `@skill` 줄 / Codex 첫 줄 `$skill` 줄 → `grokbot-current/HANDOVER.md` §4
- 보고서 판정·답장 초안·재개 문장(CONTINUE) 레시피 = `grokbot-current/demo1-agent-report-review.md`; 요청→레시피 라우팅은 `.agents/skills/demo1-agy-grokbot-mode/SKILL.md`
- GrokBot recall (read-only, $0): `python -B scripts/grok_to_agy_memory_bridge.py list|show|search|prompts|sync` → `docs/GROKBOT_MEMORY_INDEX.md`, `data/agent-handoff/grokbot/sessions_index.json` (`recentPrompts` = prompt_history 발췌); 워크플로우 형태 SSOT = `references/grokbot-playbook.md` → `.agents/rules/agy-korean-grokbot-role.md`
- 지시서 작성 상시 지침 7원칙 SSOT(입력 게이트·최신본만·기존 결정 보존·증거 등급 분리·기본값 불변·WP≤5·보고 순서) = `docs/GROKBOT_DIRECTIVE_PLAYBOOK.md` (bot.txt:13806-13820 정제); 웹 GrokBot 세션 프라이머 = `agent-prompts/grokbot-session-primer.md` → `docs/GROKBOT_DIRECTIVE_PLAYBOOK.md`
- Grok Bot(데스크톱 앱) 규칙·스킬·에피소드 SSOT = `docs/GROKBOT_BOT_RULES.md` + `.agents/skills/`(export 6종 신규) + `data/agent-handoff/grokbot/bot_episodes.jsonl`; 포인터 규칙 = `.agents/rules/grokbot-bot-memory.md`; import = `python -B scripts/grokbot_bot_import.py --src var/grokbot-export-20261003 --apply` → `docs/GROKBOT_BOT_RULES.md`
