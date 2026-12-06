# SOL 1 — Codex Desktop 세션·플러그인·스킬 자동 발동 메커니즘 심층 설계

- **slot**: `sol-01-codex-autotrigger` (`sol-architect`)
- **ok**: `True` | **requestedModel**: `gpt-6.2-sol` | **observedModel**: `gpt-6.2-sol`
- **threadId**: `01a246d0-bbbe-7170-8573-b205e5cd5dfa` | **elapsedSec**: `405.84`
- **sessionDir**: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-002653-sol-01-codex-autotrigger-zzwpo_p9`

---

## 1. MCP와 triage CLI가 덜 호출되는 이유

**훅이 켜져 있어도 요청에 맞는 도구가 첫 호출로 이어지는 경로가 약합니다.** 기준 커밋 `8d3e5bb3464c`와 현재 HEAD `34c9f5ee38e1`의 `.codex/hooks.json`은 동일합니다. 두 커밋에는 **7개 이벤트, 16개 설정 그룹, 17개 command 핸들러**가 있고, 현재 작업 트리에는 Bash 복구 핸들러가 하나 더 있어 **18개**입니다. 요청서의 14개는 이 파일 집계와 다릅니다. 현재 Desktop에서 신뢰·활성화된 핸들러 수는 별도 런타임 확인이 필요합니다. [hooks.json:4](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks.json:4) · [hooks.json:153](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks.json:153) · [OpenAI 훅 설정 및 신뢰](https://learn.chatgpt.com/docs/hooks)

- **표본에서 확인된 범위.** 최신 수정 시각 기준 롤아웃 24개의 제한된 꼬리 구간에서 셸 545건 중 462건 성공, 83건 실패입니다. 실패는 기타 47, `rg` 22, PowerShell 6, Python 5, Git 3입니다. `mcpToolRecords=0`은 파서가 인식한 **완료 투영 레코드** 기준이며, 전체 Desktop 세션의 MCP 호출 횟수나 연결 실패를 확정할 수 없습니다. 두 triage CLI 역시 `knownScriptMentions`에 없습니다. 이 집계는 알려진 스크립트의 명령문 언급을 집계하므로 간접 실행은 별도입니다. 예를 들어 `agy_batch_slice`는 내부에서 `codex_batch_exec.py`를 실행합니다. [baseline JSON:1](C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/codex_friction_baseline_20261206.json:1) · [codex_session_friction.py@base:1607](C:/AbandonWare/demo-1/demo-1/src/scripts/codex_session_friction.py:1607) · [codex_session_friction.py:1823](C:/AbandonWare/demo-1/demo-1/src/scripts/codex_session_friction.py:1823) · [agy_fleet_mcp.py:295](C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:295)
- **진입점이 나뉘어 있습니다.** 프로젝트 `config.toml`은 호스트 MCP 등록을 개인 설정으로 넘깁니다. `project_capabilities_hook.ps1`은 `demo1_vibe_skill_router.py`를 `local-env-intake`에만 호출하고, 일반 작업은 `auto_route classify` 결과를 `additionalContext`로 전달합니다. 명시적으로 조건을 충족한 Devin 탐색은 별도 백그라운드 실행 분기가 있습니다. `source_edit_root_hook.ps1`이 호출하는 `source_edit_triage.py`는 소스 편집 사전검사 안내를 만드는 분류기입니다. `codex_triage_cli.py` 추천은 `dot_tool_pick.py`에 있고, `codex_batch_exec.py`는 세션 시작 힌트에 있습니다. 따라서 평범한 빌드 로그·파일 조사 요청에서는 구체적인 도구와 다음 검사가 한 번에 제시되지 않습니다. [config.toml:5](C:/AbandonWare/demo-1/demo-1/src/.codex/config.toml:5) · [project_capabilities_hook.ps1:44](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/project_capabilities_hook.ps1:44) · [project_capabilities_hook.ps1:109](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/project_capabilities_hook.ps1:109) · [project_capabilities_hook.ps1:277](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/project_capabilities_hook.ps1:277) · [source_edit_root_hook.ps1:24](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/source_edit_root_hook.ps1:24) · [source_edit_triage.py:10](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/source_edit_triage.py:10) · [dot_tool_pick.py:1201](C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:1201) · [codex_turn_start_cli.py:494](C:/AbandonWare/demo-1/demo-1/src/scripts/codex_turn_start_cli.py:494)

## 2. 두 훅으로 연결하는 최소 설계

`UserPromptSubmit`은 기존 `project_capabilities_hook.ps1` 안에서 한 건의 도구 추천을 만들고, `PostToolUse`는 기존 `agent_work_guard.py` 안에서 결과를 검증하고 한 번만 후속 경로를 제시합니다. 기존 Bash 복구 분류를 재사용하면 새 핸들러나 실행기를 추가할 필요가 없습니다. `UserPromptSubmit`의 `matcher`는 공식 계약상 적용되지 않으므로 의도 필터는 핸들러 안에 둡니다. [project_capabilities_hook.ps1:254](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/project_capabilities_hook.ps1:254) · [agent_work_guard.py:744](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_work_guard.py:744) · [agent_work_guard.py:1122](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_work_guard.py:1122) · [OpenAI 훅 이벤트 계약](https://learn.chatgpt.com/docs/hooks#userpromptsubmit)

| 단계 | 동작 |
|---|---|
| 1. Request / Event | 제출 시 `prompt`, `cwd`, `session_id`, `turn_id`를 읽습니다. 완료 시 `tool_name`, `tool_use_id`, `tool_response`를 읽습니다. Bash와 선택한 MCP 도구 이름만 매칭합니다. |
| 2. Intent / State | 인용문·예시를 제외하고 명시적 요청을 판별합니다. 읽기 전용, 도구 제외 요청, 자식 세션 깊이를 우선 반영합니다. 모호하거나 키가 누락되면 빈 출력으로 끝냅니다. |
| 3. Tool Pick | 빌드 로그 분석은 세션에 노출된 AWX 오류 분류 도구, 저장소 검색·실패 진단은 `codex_triage_cli.py search`, 여러 파일의 지정 구간은 `codex_batch_exec.py --slice`를 고릅니다. 한 요청에 우선 경로 하나와 대체 경로 하나를 둡니다. |
| 4. Precondition Check | 로컬 CLI는 허용된 저장소 경로와 읽기 전용 서브커맨드만 사용합니다. MCP의 현재 세션 노출과 연결은 호출 측에서 확인합니다. 훅은 승인 요청, 연결 확인용 네트워크 호출, 인증 갱신을 시작하지 않습니다. |
| 5. Auto-Run / Hint | 훅은 한 줄의 `hookSpecificOutput.additionalContext`를 반환합니다. Codex가 평소 도구 호출 경로에서 조건을 확인하고 실행합니다. 현재 공식 문서의 `mcp_tool` 핸들러는 이미 연결된 서버의 고정 도구를 호출할 수 있으며, 이 동적 분기 설계에는 필요하지 않습니다. [OpenAI MCP 훅](https://learn.chatgpt.com/docs/hooks#mcp-tool-hooks) |
| 6. Verify | 셸은 호스트 종료 코드와 결과 구조, MCP는 완료 영수증과 `isError`를 확인합니다. 순수 `rg`의 확인된 무일치는 정상 결과로 처리합니다. 문자열 진단만 오면 실패를 추정 실행에 사용하지 않고, `401/403/429`는 해당 경로를 종료합니다. |
| 7. Next Link | `(session_id, turn_id, tool_use_id)`로 중복 완료를 제거하고, 기존 상태 기록에서 턴당 대체 경로를 원자적으로 한 번만 허용합니다. 성공하면 원래 검사로 복귀합니다. 대체 경로 완료나 재전달은 상태만 닫습니다. |

**예산은 라우팅 출력 합계에 적용합니다.** UTF-8 직렬화 후 JSON과 개행을 포함해 제출 훅 **225B**, 완료 훅 **224B**, 합계 **최대 449B**입니다. 대표 문구 두 개를 직렬화한 결과는 **224B + 190B = 414B**였습니다. 추천이 있는 경우 기존 카탈로그 문구를 대체하고, 중복 복구 문구를 합칩니다. 기존 독립 훅의 출력까지 포함한 전체 주입량에 449B를 적용하려면 해당 출력도 같은 발행 지점에서 제한해야 합니다. 현재 `Merge-HookContext`는 512/900 **문자** 기준이고, `tool_recovery.py` 역시 480 **문자**를 자른 뒤 JSON으로 직렬화합니다. [project_capabilities_hook.ps1:236](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/project_capabilities_hook.ps1:236) · [tool_recovery.py:180](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/tool_recovery.py:180)

**추가 지연의 설계 상한은 150ms입니다.** 제출 40ms, 첫 후속 판정 60ms, 호스트 오버헤드와 나머지 이벤트 여유 50ms로 잡습니다. 기존 프로세스 안에서 짧은 분류와 영수증 확인만 수행하고, 기한을 넘기거나 상태 저장이 바쁘면 빈 출력으로 진행합니다. 새 프로세스, 네트워크 조회, 롤아웃 스캔은 이 경로에서 제외합니다. `tool_learning_rag.py query`는 청크 전체를 읽고 점수를 계산하므로 오프라인에서 검증된 추천을 만드는 데만 사용합니다. 150ms는 실측 전 설계값입니다. 수락 검사는 같은 Desktop 빌드의 변경 전후 턴에서 훅 신뢰 상태, 첫 도구 호출·완료 영수증, 중복 이벤트 시 대체 경로 1회, 추가 지연을 확인해야 합니다. [tool_learning_rag.py:857](C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:857) · [source_edit_root_hook.ps1:44](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/source_edit_root_hook.ps1:44)

## 3. 구조적 중복과 Codex Sub-Dealer의 역할

- **Bash 복구는 발행 지점 하나면 충분합니다.** 기준 커밋의 `agent_work_guard.py`가 이미 복구 힌트를 만들고, 작업 트리에서는 같은 `^Bash$`에 `tool_recovery.py`가 추가되어 진단·문구·프로세스 시작이 겹칩니다. 후자의 고유 진단은 기존 가드로 합치고, `SessionStart`의 압축 복구 경로는 별도로 유지하는 구성이 최소 변경입니다. 또한 Windows의 고정 절대경로와 `$PSScriptRoot` 기준 검증만으로는 이벤트 `cwd`가 같은 워크트리인지 확인할 수 없으므로, 추천을 내기 전에 두 루트의 일치를 확인해야 합니다. [hooks.json:6](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks.json:6) · [hooks.json:153](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks.json:153) · [agent_work_guard.py:1122](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_work_guard.py:1122) · [source_edit_root_hook.ps1:24](C:/AbandonWare/demo-1/demo-1/src/.codex/hooks/source_edit_root_hook.ps1:24)
- **Antigravity는 웨이브와 통합을, Codex는 파일 범위가 명확한 한 건의 진단·수정·검증을 맡습니다.** 사용자가 공식 클라이언트에서 기존 Orchestra 신호를 열고, 동일 작업·부모 신호·기존 실행 ID로 이어갑니다. Sub-Dealer 패킷은 전체 직렬화 기준 **1,599 UTF-8 바이트 이하**로, 작업 ID, 고정 HEAD, 소유 경로, 원본·결과 SHA-256, 검증 영수증 참조, 열린 이슈, 다음 수락 검사 ID를 담습니다. Main은 쓰기 범위가 해제된 뒤 실제 파일 해시와 영수증을 대조하고, 영향받는 작업만 다시 계획합니다. 현재 `absorb-codex`는 검증 전 관측 기준선도 갱신할 수 있고 문자열 postimage를 요구하므로, 관측된 변경·파일 생성·삭제의 수락에는 해당 범위의 별도 영수증 확인이 필요합니다. [Campaign Charter:11](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/agy-main-reorg-20261205/CAMPAIGN_CHARTER.md:11) · [Sub-Dealer 계약:5](C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-main-reorg-20261205/workers/d08-subdealer-contract.md:5) · [Sub-Dealer 계약:24](C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-main-reorg-20261205/workers/d08-subdealer-contract.md:24) · [agy_continuous_engine.py:1021](C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1021) · [agy_continuous_engine.py:1063](C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1063)

파일 변경 없이 세 가지 분석 항목을 완료했습니다. 새 Desktop 턴의 훅 발동, MCP 연결 상태, 150ms 성능 수락은 이번 읽기 전용 분석에서 미관측입니다.

LOOP_CHECKS: 3/3