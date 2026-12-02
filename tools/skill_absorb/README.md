# skill_absorb — 플러그인 장점 흡수 키트 (stdlib only)

T2SU(텐시야)의 Claude 플러그인 `msw-ai-coding-plugins-official` 의 **결정적 하드 게이트** 메커니즘을 demo-1/Codex 스웜 위에 얹는 도구.
목표: 게으른 부분 읽기와 깨진 설정 편집을 0 으로, 에이전트 자율성은 그대로.
분석 맵: `ANALYSIS.md`. 폐기(포팅 금지): skill-router-reminder, inject-agents-md (원작자 커밋 410d524 에서 이미 제거).

## 구성
- `absorb.py` — 단일 진입점 (analyze / fanout / launch / collect / status / install / check-hooks)
- `hooks/skill_read_guard.py` — PreToolUse(Bash): SKILL.md·references·브리프(PASTE_*.txt)·AGENTS.md·룰 문서 부분 읽기 → **exit 2**, 통째 읽기 안내 (200KB 초과 파일 면제)
- `hooks/structured_file_guard.py` + `hooks/policies.json` — 비밀 파일 읽기, 설정(JSON/TOML) raw 편집, GROK_DOT_CHANNEL 직접 편집 → exit 2 + 빌더 CLI 안내
- `safe_edit.py` — 빌더 CLI: `set-json|del-json|set-toml|get-json|validate` (자동 .bak 백업, 전·후 파싱 검증, 실패 롤백, CRLF/BOM 유지)
- `hooks/post_edit_lint.py` — PostToolUse: 편집 직후 json/toml/py/ps1/js/yaml 검증(실패 시 block 피드백), java 는 javac 구문 진단(경고)
- `hooks/hook_log.py` — PostToolUse async: `var/skill_absorb/logs/{skill,mcp,lint}.log` (값 미기록, 5MB 회전)
- `rect_lint.py` — ui_lint 류 수학 검사(캔버스 이탈/겹침/예약영역). MRBD 레이아웃 포맷 연결은 미검증
- `eval_gate.py` — evals.json + results.json 게이트(증거 없는 통과 금지), 레인 결과 검증
- `tests/` — `python -B -m unittest discover -s tests -t .` (20개)

## 사용
```powershell
cd C:\AbandonWare\demo-1\demo-1\src\tools\skill_absorb
python -B absorb.py analyze "<플러그인폴더>" --out inv.json
python -B absorb.py fanout --plugin "<플러그인폴더>" --run sa-20261110 --codex 8 --devin 20   # 스펙 생성(디스크만)
python -B absorb.py launch --run sa-20261110                  # dry-run (캡/RAM/CPU 확인)
python -B absorb.py launch --run sa-20261110 --execute --loop # 실제 투입. 캡 초과분은 큐에 두고 60초마다 재시도
python -B absorb.py status --run sa-20261110
python -B absorb.py collect --run sa-20261110                 # → data\agent-handoff\skill-absorb-<run>\STRENGTHS.md / DROPPED.md / RUN_REPORT.md
python -B absorb.py check-hooks                               # 훅 6종 실제 실행 체크 + eval 게이트
python -B absorb.py install                                   # dry-run
python -B absorb.py install --apply                           # ~/.codex/hooks.json add-only (백업 먼저)
```
`launch` 는 `codex_dispatch.ps1 -Effort ultra -Model gpt-6.2-sol`(PC Codex 캡 `pc_codex_gate.ps1`) 과 `devin_dispatch.ps1 -Brief … -Model swe-2-max`(전역 캡 `dispatch.config.json`) 만 사용한다.
디스패처 자체의 중복(해시)·파일 서로소·RAM 검사를 그대로 따르고, 키트는 `launch_state.json` 으로 레인 단위 중복 투입을 막는다. 외부 유료 API 호출 0.

## Codex 훅 신뢰(중요)
Codex 는 새/변경된 훅을 `/hooks` 에서 검토·신뢰하기 전까지 실행하지 않는다. `install --apply` 는 파일만 쓰고 trusted_hash 는 건드리지 않는다.
설치 후 Codex CLI 에서 `/hooks` → 4개 항목 신뢰. 그 전엔 비활성(안전). 스크립트 단독 동작은 `check-hooks` 로 확인.

## 모드/우회 (스웜이 멈추지 않도록)
- 전역: `SA_GUARD_MODE=off|warn|deny` — warn 이면 차단 대신 additionalContext 만. 개별: `SA_READ_GUARD_MODE`, `SA_STRUCTURED_GUARD_MODE`, `SA_POST_LINT_MODE`.
- 끄기: `SA_READ_GUARD_DISABLE=1`, `SA_STRUCTURED_GUARD_DISABLE=1`, `SA_POST_LINT_DISABLE=1`, `SA_LOG_DISABLE=1`
- 모든 훅은 fail-open(예외·깨진 입력이면 통과). 정책은 `hooks/policies.json` 에서 mode/패턴 수정(수정은 `safe_edit.py` 로).
- 롤백: `~/.codex/hooks.json.bak-skill-absorb-<ts>` 복원 (새로 만든 경우 파일 삭제).
