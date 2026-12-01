# DEMO1 PC AUDIT + JANITOR 운용 카드

PC 상태를 30분마다·하루 1회 자동 감사하고, 일회성·불필요 데이터를 **삭제가 아니라 압축 보관**하는
타이머 기반 도구 묶음. 상주 프로세스 없음 — 각 실행은 짧게 끝나고 종료한다(60s 예산).

- 설치/상태/제거: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\pc_audit\install_pc_audit.ps1 -Action install|status|uninstall`
- 감사 1회 수동: `python -B scripts\pc_audit\audit.py --root .`
- 다이제스트만: `python -B scripts\pc_audit\audit.py --root . --digest-only`
- 정리 dry-run 수동: `python -B scripts\pc_audit\janitor.py --root . --dry-run`
- 테스트: `python -B scripts\pc_audit\test_pc_audit.py`
- 규칙: `configs\pc_audit\rules.json` · 정리 정책: `configs\pc_audit\janitor_policy.json` · 리뷰어: `configs\pc_audit\reviewers.json`
- 출력: `var\pc-audit\latest.json`, `var\pc-audit\digest-YYYYMMDD.md`, `var\pc-audit\runs-YYYYMMDD.jsonl`, `var\pc-audit\janitor-*.md`

## 예약 작업 (사용자 권한, 관리자 불필요)

| 작업 | 트리거 | 동작 |
|---|---|---|
| DEMO1PcAudit | 시작+30분 반복(3650일) | collect.ps1 수집 → rules.json 모순 평가 → latest.json/digest/AUTO_WATCH 한 줄 |
| DEMO1PcJanitor | 매일 04:17 (StartWhenAvailable) | janitor.py — 클래스별 보존기간 경과분 압축 보관 |
| DEMO1PcDigest | 매일 23:47 | audit.py --digest-only — 일일 다이제스트 갱신 |

- MultipleInstances=IgnoreNew + 프로세스 mutex(`Global\DEMO1PcAudit`, `Global\DEMO1PcJanitor`) 이중 가드.
- `status` 출력: 작업 존재·마지막/다음 실행·lastResult·latest.json 시각·runs 로그 최근 2행.
- 등록 거부 시 `var\pc-audit\ADMIN_INSTALL.txt`에 관리자용 명령 블록이 생성된다(우회하지 않는다 — 사용자가 직접 실행).

## 상태 보는 법

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\pc_audit\install_pc_audit.ps1 -Action status
python -B -c "import json; j=json.load(open('var/pc-audit/latest.json',encoding='utf-8')); print(j['counts'],[i['id'] for i in j['issues']])"
```

## 규칙 추가하는 법

`configs\pc_audit\rules.json`에 `{id, check, severity: info|warn|urgent, desc, params}` 1건 추가.
`check`는 `scripts\pc_audit\audit.py`의 `CHECKS` 이름과 같아야 한다 — 새 판정이 필요하면
audit.py에 `chk_<name>` 함수를 20~30줄로 추가하고 `CHECKS`에 등록 + `test_pc_audit.py`에 단위 테스트 1개.

## 모순 규칙(현재 16개)

`main_down`(urgent, 계속 down은 warn) · `main_pid_changed` · `guest_demo_on` · `live_test_stale` ·
`port_listen_no_lease` · `status_ledger_mismatch` · `dual_write` · `hold_3x` · `ollama_down` ·
`disk_low` · `disk_critical`(urgent) · `nudge_dead` · `grok_absent` · `audit_overrun` ·
`lease_expired_locks` · `debug_growth`

- urgent만 `data\agent-queue\BROADCAST.md`에 1줄(동일 id 24h 중복 억제, `var\pc-audit\broadcast-dedup.json`).

## GrokBotAutoWatch 흡수 관계

pc_audit는 `auto_watch_check.ps1`의 검사 항목 전부를 포함한다(18180+PID, guest-demo 4프로브,
live-test, 1819x LISTEN, lease, STATUS/FOR_CODEX, handoff, watchcam bak, Downloads 브리프,
STATUS 키워드 HIT, pythonw/명령줄, Grok Bot/mouse_nudge, AUTO_WATCH 한 줄 append).
기존 작업은 건드리지 않는다. 흡수 검증(A3)이 끝난 뒤 **사용자가** 아래 한 줄을 실행해 비활성화한다:

```powershell
schtasks /change /tn GrokBotAutoWatch /disable
```

(재활성화: `schtasks /change /tn GrokBotAutoWatch /enable`. 작업 삭제는 하지 않는다.)

## janitor — dry-run 보고 읽기

`var\pc-audit\janitor-dryrun-<ts>.md`: 클래스별 후보 수·예상 회수 MB·gate 상태·UNSURE 목록.
**설치 후 3일은 무조건 DRY-RUN**(`install-meta.json` 기준). 실제 모드 조건(둘 다):
`var\pc-audit\JANITOR_REAL_MODE_APPROVED` 빈 파일 생성 + 설치 3일 경과.

### 실제 모드 승인(사용자)

```powershell
New-Item var\pc-audit\JANITOR_REAL_MODE_APPROVED -ItemType File
```

### 동작

- 후보 파일/디렉터리 → `C:\AbandonWare\archive\YYYYMM\<class>-<ts>.zip` 이동
  + `<class>-<ts>.manifest.json`(path, orig, sha256, size, mtime) + `<class>-<ts>.restore.ps1`.
- 절대 금지(코드 하드코딩, config로 해제 불가): 데이터셋, H2 DB(`*.mv.db`,`*.trace.db`,`var\meta-display-db`),
  `.env*`·secrets·키 파일, 리포 소스(main, src, scripts, configs, docs, .agents), 7일 이내 ledger,
  `var\live-test\active.json`, 열린 lease 대상, `Downloads\PASTE_*`, `data\agent-handoff\codex-autonomy`(journal/preimage).
- 복원: `powershell -File <class>-<ts>.restore.ps1 -DestRoot <루트>` — manifest sha256 검증까지.
- 아카이브 자체 삭제: 30일 경과 + `delete_archives_for_classes`에 있는 클래스만(기본 `[]` = 삭제 안 함).

## 리뷰어(agy / grok-cli) 켜기 — 기본 OFF

1. `configs\pc_audit\reviewers.json`: `enabled:true` + 해당 agent `command` 배열 채우기(`{prompt}` 자리).
2. 호출: `python -B scripts\pc_audit\reviewers.py --root . --invoke-reviewers`
3. 프롬프트는 항상 생성 가능: `... reviewers.py --root .` → `var\pc-audit\review-prompt-<agent>-<ts>.md`
4. 리뷰어 출력 규약: `var\pc-audit\verdict-<agent>-<ts>.md` — 자동 승인 없음, 사람/다음 에이전트가 읽기만.
   1일·에이전트 상한은 `dailyCap`(기본 2), 카운터 `var\pc-audit\reviewer-budget.json`.

## 트러블슈팅

- `INSTALL_DENIED`: 관리자 권한 필요 환경 — `var\pc-audit\ADMIN_INSTALL.txt`를 관리자 PowerShell에서 실행.
- `MUTEX_SKIP`: 이전 실행이 아직 진행 중 — 다음 트리거 때 자연 해소.
- 60s 초과: `audit_overrun` 이슈로 기록 — collectTimeoutSec·프로브 타임아웃 조정.
- 긴급 중지: `-Action uninstall` (작업만 제거, 파일 유지).
