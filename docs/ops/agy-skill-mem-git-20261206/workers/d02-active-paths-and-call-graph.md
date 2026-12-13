# D02 활성 import/CLI 경로와 호출 그래프

`grok_to_agy_memory_bridge`·`grokbot_memory_primer`는 `Start-GrokBot-Memory.bat`의 수동 warm-start 경로가 살아 있고, bridge는 `agent_signal_digest`의 생산 import로도 도달한다.
`git_experience_recall`은 직접 CLI보다 `codex_turn_start_cli`·`build_codex_context_pack`의 조건부 in-process 회상이 실경로이며, `task_context`는 CLI preamble과 `session_close_gate`/`work_journal` import가 실경로다.
`grok_memory_recall`은 생산 import·생산 CLI 실행이 0건인 수동 fallback으로, 현재 그래프상 dead-in-production이지만 삭제 근거로는 부족하다.

## 검증한 근거

### 스캔 범위와 수치

- 범위: `scripts/**`의 `.py/.bat/.cmd/.ps1/.sh/.md`와 루트 `*.bat` — 2,389개 파일, raw match 142행 (`AST/text inventory -> exit 0`).
- 실행 프로세스: 5개 대상 정확 이름 직접 프로세스 0개, `agy_fleet_mcp.py` 호스트 15개 (`Get-CimInstance ... counts only -> exit 0`).
- 스케줄러: `schtasks /Query /TN Demo1-ContextPack-Refresh /FO LIST -> exit 1`이며 `refresh.log` 부재. 즉 context-pack 자동 스케줄 경로는 현재 미입증이다.

| 대상 | raw match | 생산 import | 생산 직접 CLI | 테스트 import | 판정 |
|---|---:|---:|---:|---:|---|
| `grokbot_memory_primer.py` | 22행/7파일 | 0 | 1 | 2 | 수동 CLI active |
| `grok_to_agy_memory_bridge.py` | 19행/7파일 | 1 | 1 | 3 | 수동 CLI + 생산 import active |
| `grok_memory_recall.py` | 27행/6파일 | 0 | 0 | 2 | 수동 fallback / 생산 그래프 dormant |
| `git_experience_recall.py` | 26행/10파일 | 2 | 0 | 1(+bench 1) | 조건부 in-process active |
| `task_context.py` | 48행/11파일 | 2 | 간접 1 | 2 | 간접 CLI + 생산 import active |

### 모듈별 active path

1. **`grokbot_memory_primer.py`**
   - `Start-GrokBot-Memory.bat`이 2/2 단계에서 `--format markdown --copy`로 실행한다. [Start-GrokBot-Memory.bat:16-17](../../../../Start-GrokBot-Memory.bat#L16)
   - BAT 자체는 새 GrokBot 세션에 붙여넣는 one-click warm-start다. [Start-GrokBot-Memory.bat:2-5](../../../../Start-GrokBot-Memory.bat#L2)
   - CLI 인자와 main guard는 `scripts/grokbot_memory_primer.py:861-870`, `:892-893`에 있다.
   - 생산 import는 0건이며 직접 import는 테스트 2건(`scripts/test_agy_skill_memory_git_cycle.py:23`, `scripts/test_grokbot_memory_kit.py:26`)뿐이다.
   - `agent_tool_find`의 명령 목록은 실행 edge가 아니라 발견 카탈로그다. [scripts/agent_tool_find.py:179-197](../../../../scripts/agent_tool_find.py#L179)

2. **`grok_to_agy_memory_bridge.py`**
   - `Start-GrokBot-Memory.bat`이 1/2 단계에서 `sync --incremental`을 실행한다. [Start-GrokBot-Memory.bat:11-14](../../../../Start-GrokBot-Memory.bat#L11)
   - `agent_signal_digest`가 in-process import 후 `collect_recent_prompts(limit=3)`을 호출한다. [scripts/agent_signal_digest.py:207-223](../../../../scripts/agent_signal_digest.py#L207)
   - 상위 경로는 `Signal-Digest.bat:41` → digest, `Orchestra-Board.bat:6`/`Agent-Signal.bat:67-69` → `orchestra_board.py` → digest다. [`orchestra_board.py:37-48`](../../../../scripts/orchestra_board.py#L37)
   - 6개 CLI subcommand는 `sync/list/show/topics/search/prompts`다. [scripts/grok_to_agy_memory_bridge.py:646-663](../../../../scripts/grok_to_agy_memory_bridge.py#L646)
   - 생성 산출물은 2026-12-06 10:17 UTC sync, 164 sessions/19 topics/25 prompts를 보인다. [.agents/rules/grokbot-session-memory.md:6-9](../../../../.agents/rules/grokbot-session-memory.md#L6)

3. **`grok_memory_recall.py`**
   - 모듈 자체는 sessions_index + briefs를 읽는 실행 가능한 CLI다. [scripts/grok_memory_recall.py:156-181](../../../../scripts/grok_memory_recall.py#L156), [`:184-214`](../../../../scripts/grok_memory_recall.py#L184)
   - 그러나 생산 import와 생산 직접 CLI 호출은 0건이고 직접 import는 테스트 2건(`scripts/test_grok_memory_recall.py:15`, `scripts/test_grokbot_memory_kit.py:25`)뿐이다.
   - `dot_tool_pick`의 primary는 `dot_memory_thinking_boost.py recall`이며 이 파일은 fallback 3곳에만 남아 있다. [scripts/dot_tool_pick.py:697-720](../../../../scripts/dot_tool_pick.py#L697), [`:2919`](../../../../scripts/dot_tool_pick.py#L2919)
   - primer 안내 문자열은 subprocess edge가 아니라 사용자 조회 힌트다. [scripts/grokbot_memory_primer.py:663-674](../../../../scripts/grokbot_memory_primer.py#L663)

4. **`git_experience_recall.py`**
   - `codex_turn_start_cli`는 900바이트 상한으로 동적 import·recall한다. [scripts/codex_turn_start_cli.py:102-116](../../../../scripts/codex_turn_start_cli.py#L102)
   - 이 recall은 `--ask` 또는 `--target`이 있을 때만 실행된다. [scripts/codex_turn_start_cli.py:628-644](../../../../scripts/codex_turn_start_cli.py#L628); no-scope skip은 테스트로 고정됐다. [scripts/test_codex_turn_start_experience.py:38-43](../../../../scripts/test_codex_turn_start_experience.py#L38)
   - 세션 시작 스킬의 표준 명령은 `codex_turn_start_cli --ask ... --for-codemode`다. [.agents/skills/demo1-session-preflight-cockpit/SKILL.md:10-18](../../../../.agents/skills/demo1-session-preflight-cockpit/SKILL.md#L10)
   - `agy_fleet_mcp.agy_turn_cockpit`은 `--ask/--target`을 turn-start CLI에 넘기고 `gitExperience`를 회수한다. [scripts/agy_fleet_mcp.py:271-300](../../../../scripts/agy_fleet_mcp.py#L271)
   - `build_codex_context_pack`는 prior-cycle hints를 위해 동적 import·recall한다. [scripts/build_codex_context_pack.py:213-245](../../../../scripts/build_codex_context_pack.py#L213); render 호출은 `:352`, `:397`다.
   - 실제 `CONTEXT_PACK.md`는 2026-12-06 15:41:24 +0900 생성이며 prior-cycle hint 섹션을 포함한다. [data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md:5-21](../../../../data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md#L5)

5. **`task_context.py`**
   - `Start-Codex-CLI.bat:81`과 `Start-Grok-CLI.bat:58`이 `agent_context_preamble.ps1`을 호출한다.
   - preamble은 `scripts/task_context.py`를 선택해 `show --task`를 bounded child process로 실행한다. [scripts/agent_context_preamble.ps1:48-67](../../../../scripts/agent_context_preamble.ps1#L48), [`:116-119`](../../../../scripts/agent_context_preamble.ps1#L116)
   - `session_close_gate`는 모듈을 직접 import해 상한·safe_path·evidence helper를 사용한다. [scripts/session_close_gate.py:39](../../../../scripts/session_close_gate.py#L39), [`:341-396`](../../../../scripts/session_close_gate.py#L341)
   - `work_journal open`은 `task_context.locations`를 import해 기존 context pointer를 알린다. [scripts/work_journal.py:1151-1157](../../../../scripts/work_journal.py#L1151)
   - `work_journal`은 `agent_git_vibe_commit.py:136-148`, `agent_machine_context.py:277-292`, `agent_quick_subtool.py:340-366` 등 생산 스크립트에서 반복 실행된다.
   - target CLI subcommands는 `build/show/verify/list/relay`다. [scripts/task_context.py:882-932](../../../../scripts/task_context.py#L882)

## dead wrapper / 비실행 참조 판정

- `grok_memory_recall.py`: 생산 그래프에서는 dormant. 다만 CLI 자체와 router fallback 3곳이 남아 있어 “즉시 삭제 가능” 판정은 아니다.
- `Start-Agy-GrokBot.bat`: memory caller가 아니라 외부 실행 비활성 stub(`exit /b 3`)이다. [Start-Agy-GrokBot.bat:1-4](../../../../Start-Agy-GrokBot.bat#L1)
- `agent_context_preamble.ps1:147-162`는 self-test fixture이고 생산 호출이 아니다.
- `task_context_blackbox_probe.py`·`session_context_lane_board.py`는 검증/프로브 레인이다. [scripts/session_context_lane_board.py:598-604](../../../../scripts/session_context_lane_board.py#L598)
- `dot_tool_pick`, `agent_tool_find`, primer 출력 힌트, bridge 생성 문서의 명령 문자열은 실행 edge가 아니라 routing/catalog/hint다.

## positive / limit / counterexample

- **positive**: bridge·git recall·task_context에는 실제 생산 import edge가 있다. primer·bridge sync는 수동이지만 root BAT에서 실제 실행된다. bridge sync와 context-pack render 산출물이 당일 갱신됐다.
- **limit**: `.agents/hooks.json`은 브리프상 접근 금지라 실제 hook 등록은 확인하지 않았다. 대상 CLI는 쓰기 부작용 가능성이 있어 실행하지 않았다. 따라서 이 보고는 정적 reachability + 프로세스/스케줄러 관측이다.
- **counterexample**: raw text match는 실행 횟수가 아니다. 특히 `git_experience_recall`은 직접 CLI 0건이지만 in-process active이고, `grok_memory_recall`은 참조가 많아도 실행 edge가 없다.

## actionable findings

1. 실행 그래프 작성 시 catalog 문자열과 subprocess/import edge를 분리한다 (`D02-F1`).
2. `grok_memory_recall` 은퇴는 fallback 3곳과 primer 힌트 이행 계획 후에만 판단한다 (`D02-F2`).
3. `git_experience_recall` 성능·신선도 작업은 hook startup이 아니라 `collect_report`와 context-pack render를 대상으로 한다 (`D02-F3`).
4. `Demo1-ContextPack-Refresh` 스케줄 작업은 현재 부재이므로 scheduler-backed automation을 주장하지 않는다 (`D02-F4`).

## NOT_RUN

- 5개 대상 CLI 직접 실행, hook 설정 파일 열람, Gradle/서버 재시작, 유료 API, git write, 비밀 파일 열람: 미실행.
- 상세 JSON 증거: [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d02-active-paths-and-call-graph/summary.json)
