# DEMO1-SESSION-DIGEST (2026-10-18, 도구최적화)

목적: Codex/Devin 세션이 끝나면 전체 로그(1~4 MB jsonl, handoff 폴더)를 다시 읽지 말고 ≤25줄 digest로 핵심을 파악한다. 순수 로컬 파싱, LLM/API 호출 0.

## 실행
```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\agent_session_digest.ps1            # 최근 24h, 신규만
... -Latest -Agent codex     # 가장 최근 Codex rollout 1개
... -Since 6 -Agent devin    # 최근 6h Devin handoff 폴더
... -Force                   # 재생성(INDEX에 행이 중복 추가됨, append-only)
```
- 입력: Codex = `%USERPROFILE%\.codex\sessions\YYYY\MM\DD\rollout-*.jsonl` (공유읽기로 열어 실행 중 세션도 안전), Devin = `data\agent-handoff\devin-*\` (green/red.log, targets.json, *.md)
- 출력: `data\agent-digest\YYYYMMDD\<agent>_<id>.md`, 인덱스 `data\agent-digest\INDEX.md` (append-only)
- 필드: verdict 힌트, 시작/종료/분, task 첫 줄, exec/wait 호출 수, patch ok/fail, idle gap(>3분), SKILL/AGENTS.md 언급 수, 반복 읽기, 토큰(cached 포함), 변경 파일, 테스트 결과, 에러, 최종 메시지 앞부분.
- verdict 규칙: 최종 메시지에서 처음 나온 DONE/PARTIAL/FAIL/BLOCKED. task_complete 없으면 `NO_TASK_COMPLETE(..)`, 10분 내 갱신이면 `RUNNING?`. DONE인데 patch·test 증거 0이면 `DONE?(no patch/test evidence)`. Devin은 보고서의 verdict/status/result 키 → 없으면 green.log 통과 시 `DONE?(green log)`.

## 훅 (제안만, 미적용 — 기존 스크립트 수정 금지 규칙)
codex_dispatch.ps1 / devin_dispatch.ps1 맨 끝(종료 코드 반환 직전)에 한 줄:
```
try { & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot '..\agent_session_digest.ps1') -Latest -Agent codex -Since 2 | Out-Null } catch {}
```
(devin 쪽은 `-Agent devin`, 경로는 스크립트 위치에 맞게 조정. friction_kit\codex_dispatch.ps1 기준 `..\agent_session_digest.ps1`.)

## 읽는 법 (에이전트/Grok Bot)
1. 먼저 `INDEX.md` 끝 20줄 → verdict가 DONE이 아닌 것만 해당 digest 열기.
2. digest의 `source:` 경로는 digest와 실제가 어긋날 때만 연다(전체 로그 재독 금지).
3. `DONE?`, `UNKNOWN`, `NO_TASK_COMPLETE`는 수용 전에 증거(테스트 로그/diff) 1회 확인.
4. verdict는 힌트일 뿐 판정이 아니다(정규식 기반).
## 2026-10-18 15:3x 업데이트
- 디스패처 실제 위치(저장소 밖): `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1`, `C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1` (src\scripts\friction_kit\codex_dispatch.ps1는 별도 사본).
- Devin 실제 실행 출력: `C:\Users\nninn\grokbot-tools\devin-dispatch\runs\<ts>_PASTE_DEVIN_<brief>\` (meta.json, stdout.txt=최종 보고, exit_code.txt, verdict.txt, conversation.export, stderr.txt). digest가 `devinrun_<hhmmss>_<brief>.md`로 파싱(STATUS:/A1~An/FILES_TOUCHED/SCOPE_EXPAND/EXTERNAL_DRIFT/NEXT).
- Devin CLI 원본: `%APPDATA%\Devin\cli\sessions.db`(SQLite 4.6GB, 실행 중 잠금 위험 → 파싱 안 함), `%APPDATA%\Devin\cli\logs\`(24h 169개/286MB), `summaries\history_*.md`.
- INDEX.md는 이제 idempotent: 같은 agent+id 행은 교체(-Force 재실행 시 중복 없음).
- 반복 읽기: Get-Content/cat/type/rg/Select-String/sed -n/head/tail/findstr가 들어간 exec 호출에서 파일 경로를 세어 세션별 상위 5개 표시.

### 정확한 훅 한 줄 (미적용)
devin_dispatch.ps1에서 child가 `exit_code.txt`를 쓴 직후(현재 line 215 `"`$code" | Out-File ... '$exitF'` 다음 줄, child.ps1 생성 템플릿 내부이므로 백틱 이스케이프 유지):
```
try { & powershell -NoProfile -ExecutionPolicy Bypass -File 'C:\AbandonWare\demo-1\demo-1\src\scripts\agent_session_digest.ps1' -Agent devin -Since 2 | Out-Null } catch {}
```
codex_dispatch.ps1 끝(codex exec 반환 직후):
```
try { & powershell -NoProfile -ExecutionPolicy Bypass -File 'C:\AbandonWare\demo-1\demo-1\src\scripts\agent_session_digest.ps1' -Agent codex -Latest | Out-Null } catch {}
```