# D01 Codex Desktop 세션 마찰·효율 감사

## 결론

3일치 고정 baseline에서 rg는 176회 중 47회(26.7%) 실패해 전체 실패 81건의 58.0%를 차지했고, PowerShell은 80회 중 10회(12.5%) 실패했다.
encoding 신호 23건(명령 대비 4.35%) 중 encoding 실패 분류는 1건뿐이며, 문서 재읽기는 14회·55,111B(약 13.8k 토큰)였다.
최근 post-base 커밋 3개는 stale-journal strict 완화와 1회성 friction-audit 라우팅을 추가했지만, 변경 후 효과 측정은 아직 없다.

## 확인된 사실

### 창과 분모

- friction baseline은 rollout 파일명 날짜 `2026-12-04`~`2026-12-07`, 781개 eligible 중 newest-mtime 24개, 파일당 1MiB tail, 총 17,375,812B를 읽었다. tail-cut 파일은 7개다. `var/home-hub-synergy-20261206/baseline/codex_friction.json:1#window`
- efficiency baseline은 같은 3일 창에서 union scan 26개를 열었고 7개가 clipped다. token snapshot이 있는 세션은 24개다. union은 audit·read_stats·uaw 선택을 합치기 때문에 friction의 24개와 다르다. `var/home-hub-synergy-20261206/baseline/codex_efficiency.json:1#coverage`, `scripts/codex_efficiency_audit.py:698`, `:710`, `:715`, `:719`
- 두 baseline JSON은 한 줄 JSON이라 본 report의 baseline anchor는 모두 `:1`에 exact keyPath를 붙인 형태다. 두 파일 파싱은 exit 0으로 확인했다.

### 전체 실패와 rg/PowerShell/encoding 분해

- 전체 529개 명령 중 81개 실패, 실패율 15.34%(성공률 84.66%)였다. `var/home-hub-synergy-20261206/baseline/codex_friction.json:1#toolOutcomes`, `docs/ops/home-hub-synergy-20261206/CAMPAIGN.md:10`
- rg: 176회 중 47회 실패(26.7%), 전체 실패의 58.0%, wall 67.5초다. 클래스는 `other=32`(rg 실패의 68.1%), `permission-denied=10`(21.3%), `shell-parse=5`(10.6%)다. `emptyExit1=1`, `unverifiedExit1=1`뿐이라 대부분을 무해한 no-match로 치환할 근거는 없다. `var/home-hub-synergy-20261206/baseline/codex_friction.json:1#toolFamilies.rg`, `:1#rgNoMatch`
- PowerShell: 80회 중 10회 실패(12.5%), 전체 실패의 12.3%, wall 36.3초다. 클래스는 `other=6`, `permission-denied=3`, `encoding=1`이다. `var/home-hub-synergy-20261206/baseline/codex_friction.json:1#toolFamilies.powershell`
- 분류기는 encoding 정규식을 먼저 보고 실패 클래스 `encoding`을 반환하고, 그 다음 `shell-parse`/`permission-denied` 등을 본다. 반대로 `encodingErrors` 카운터는 명령 실패 여부와 무관하게 stderr/stdout의 encoding 신호를 센다. `scripts/codex_session_friction.py:828`, `:832`, `:834`, `:836`, `:1012`, `:1025`
- 따라서 encoding 신호 23건은 명령의 4.35%지만, failureClusters 전체에서 encoding 실패는 PowerShell 1건뿐이다. 나머지 22건은 encoding 실패 명령으로 계수되지 않았다. `var/home-hub-synergy-20261206/baseline/codex_efficiency.json:1#totals.encodingErrors`, `:1#failureClusters`

### 문서 재읽기와 출력 낭비

- 문서 읽기 명령 100회, session-target row 133개, 같은 세션 내 재읽기 14회, 재읽기 바이트 55,111B(53.8KiB)다. 4B/token 근사로 약 13,777 token이다. `var/home-hub-synergy-20261206/baseline/codex_efficiency.json:1#solAmplification.detail.docReread`, `scripts/codex_session_friction.py:1878`, `:1882`, `:1926`
- `AGENTS.md` 읽기 30회와 `SKILL.md` 읽기 40회, 합계 70회였다. 둘의 output proxy 합은 984,892B(961.8KiB)지만, 이 값은 여러 path가 mention된 paired tool-output UTF-8 바이트를 공유 배분하는 proxy이지 unique 문서 바이트가 아니다. `var/home-hub-synergy-20261206/baseline/codex_efficiency.json:1#tokenWaste`, `scripts/codex_session_read_stats.py:232`, `:248`
- 재읽기 추정 13,777 token은 `estWastedTokens=587,428`의 2.35%다. 절단 출력 29회·573,651 token이 같은 추정치의 97.65%, 총 세션 token 38,143,856의 1.50%를 차지해 더 큰 낭비 축이다. `scripts/codex_efficiency_audit.py:339`, `:342`, `var/home-hub-synergy-20261206/baseline/codex_efficiency.json:1#solAmplification.detail.truncation`

### 최근 git 커밋과 baseline 시점

- `python -B scripts/codex_git_inspect.py head-rev` exit 0: HEAD는 `877b779f93aa5cf890aa97a87127e5dc834c1c67`다. base는 캠페인 명세의 `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`다. `docs/ops/home-hub-synergy-20261206/CAMPAIGN.md:4`
- `git rev-list --count d325a1e2d00e7c45226ed7c455a543ad4feda6a7..HEAD` exit 0은 3이다. 순서대로 `e60a74dc` 17:05, `5480d61e` 18:50, `877b779f` 19:46 KST다(`git log --reverse ...` exit 0). baseline 생성은 15:32 KST라서 측정은 이 mitigation들보다 앞선 pre-mitigation 값이다. `var/home-hub-synergy-20261206/baseline/codex_friction.json:1#generatedAtUtc`
- post-base 3개 커밋에서 `codex_efficiency_audit.py`, `codex_session_friction.py`, `codex_session_read_stats.py` 변경은 없었다(`git log ... -- <3 scripts>` exit 0, `NO_POST_BASE_TELEMETRY_SCRIPT_COMMITS`). 따라서 측정 정의 자체는 최근 커밋에서 바뀌지 않았다.
- `e60a74dc`는 555개 파일을 바꾸고 `agent_scope_lease.py`와 `dot_tool_pick.py`를, `5480d61e`는 55개 파일 중 `dot_tool_pick.py`를, `877b779f`는 21개 docs/skills 파일만 바꿨다. 파일 수 집계 명령은 exit 0이었다.

### 이미 들어간 mitigation 신호

- 현재 `agent_scope_lease.py`는 claim이 없고 24시간보다 오래된 journal overlap을 `stale-journal-scope-overlap`으로 분류하고 `blockingStrict=False`를 준다. strict 차단은 `blockingStrict`가 남은 advisory만 본다. 효과 측정은 없으므로 `CODE_PRESENT_EFFECT_NOT_MEASURED`다. `scripts/agent_scope_lease.py:1383`, `:1438`, `:1440`, `:1445`, `:1598`, `:1602`
- 현재 `dot_tool_pick.py`는 session-friction 요청의 primary를 `codex_efficiency_audit.py --days <N> --json`로 두고 fallback에 `--tool-summary --incremental`을 둔다. 반복 루프 금지 문구도 같은 entry에 있다. 효과 측정은 없으므로 `CODE_PRESENT_EFFECT_NOT_MEASURED`다. `scripts/dot_tool_pick.py:1255`, `:1263`, `:1266`, `:1272`, `:2978`, `:2985`

## NOT_RUN / 한계

- **NOT_RUN** fresh telemetry rescan: brief가 고정 baseline 두 파일을 지명했고, 지금 재스캔하면 이 감사 세션까지 섞여 같은 baseline이 아니다.
- **NOT_RUN** post-commit 효과 측정: mitigation 커밋 이후의 새로운 telemetry window가 없다.
- **NOT_RUN** raw prompt/response 검사, Gradle, 서버 재시작, live `/chat` 검증, 제품 소스 변경: brief 범위 밖 또는 금지다.
- **한계** tail-cut 7개 파일과 top-level이 아니라 `event_msg.item_completed` 중심 projection 때문에 창 밖 초반 명령은 과소계수될 수 있다. 그래도 선택 창 안의 rg/PowerShell/encoding 비교와 재읽기 규모 비교는 확인됐다.

산출물: `var/home-hub-synergy-20261206/workers/d01-codex-session-friction/summary.json` (유효 JSON 파싱 exit 0).
