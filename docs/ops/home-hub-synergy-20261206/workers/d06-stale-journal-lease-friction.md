# D06 작업 저널과 리스 충돌 조사

## 결론

충돌 검사기가 읽는 첫 512개 저널 중 `in_progress`는 31건이며, 20분 넘게 갱신되지 않은 30건의 가장 이른 시작은 2026-10-26 KST였다.
실제 경로 두 곳에서 오래된 저널 경고만 3건씩 발생했다. 리스 판정은 허용이었고, 기본 검사는 종료 코드 0, `--strict`는 7이었다.
시각으로 오래된 저널을 분류하되, 실제 리스·미해제 claim·소유권 증거가 불완전한 범위는 기존 차단을 유지해야 한다.

## 확인된 사실

- 2026-12-06 15:47 KST 기준, 전체 유효 저널 4,444건 가운데 `in_progress`는 329건, 20분 초과는 328건이었다. 충돌 검사기는 디렉터리 이름순으로 저널 파일 512개를 고른 뒤 `status`만 검사하므로, 캠페인의 30건은 이 검사 창의 집계와 일치한다. `scripts/agent_scope_lease.py:1189`, `:1367`
- `open`은 `in_progress`를 기록하고 `save`는 `updatedAtUtc`를 갱신한다. `done`/`abort`는 리스 해제 후 `--close-result`를 받았을 때 저널 닫기를 시도한다. 옵션 누락이나 닫기 실패가 있으면 저널이 남을 수 있다. 30건 각각의 미종료 사유는 확인하지 않았다. `scripts/work_journal.py:182`, `:255`, `:373`, `scripts/agent_scope_lease.py:1770`, `:1813`
- `plannedScope`가 동일하거나 슬래시 단위 상·하위 경로와 겹치면 `journal-scope-overlap`이 생성된다. `--strict`는 경고가 하나라도 있으면 차단한다. 저널의 종료 근거 검사도 자기 작업 ID를 제외한 같은 strict 검사를 호출한다. `scripts/agent_scope_lease.py:120`, `:1383`, `:1561`, `scripts/work_journal.py:501`
- `scripts/post_boot_rule_breaker.ps1`과 `scripts/test_rule_breaker_post_boot.ps1`에서 각각 위 결과를 재현했다. 재실행은 `python -B scripts/agent_scope_lease.py check --path <경로> --no-cache --no-trace`에 `--strict`를 붙여 비교하면 된다. 당시 네이티브 리스는 활성 1건, 만료 0건이었다.

## 안전한 분류와 검증 범위

- 시간대가 명시된 `updatedAtUtc`를 기준으로 20분 이하는 최근으로 분류한다. 누락·파싱 실패·시간대 없음·미래 시각은 확인 필요로 둔다. 20분은 기존 중복 작업 감지의 기본값을 빌린 진단 기준이다. 리스 heartbeat만 갱신되면 저널 시각은 그대로일 수 있다. `scripts/codex_parallel_lib.py:67`, `:453`, `scripts/agent_scope_lease.py:1757`
- 20분을 넘긴 겹침은 현재의 리스·claim 근거가 충분할 때만 오래된 저널 경고 후보로 분류한다. 겹치는 활성·만료 리스, 범위가 불명확한 리스와 관련 미해제 claim은 유지한다. 형식이 다른 claim 3건 중 1건은 범위도 확인할 수 없어, 실제 30건의 차단 해제 판정은 보류했다. `scripts/agent_scope_lease.py:867`, `:1383`
- **PASS** 실제 CLI 재현 2경로, 임시 루트 검증 27개, 기존 저널 인벤토리 테스트 7개. 임시 검증에는 오래된 저널과 함께 활성·만료·손상 리스가 있을 때의 차단도 포함했다.
- **NOT_RUN** 분류 정책의 실제 CLI 적용, 운영 저널 닫기, 운영 리스 해제·회수.
- **범위 위반** 시작 시 상태 갱신 명령이 호스트 스냅샷과 저장소의 `data/agent-handoff/LIVE_STATE.md`를 갱신했다. 조사 산출물은 지정된 두 경로에 작성했다.
