# d04 — hook / orchestrator routing inspection

## 결론 (3줄)
1. 순수 한국어 `단일 총괄 지휘/지휘관/오케스트레이터` 선언은 현재 `ULTRA_TEXT_HINT` 어디에도 맞지 않아 매니페스트 생성 전 `ultra_direct=False`였다.
2. 매니페스트가 없으면 agy 소유권 우회가 없으므로 메타데이터나 텍스트 힌트만 남고, 둘 다 없으면 일반 Codex handoff/12KiB 경로로 떨어진다.
3. 신규 매니페스트의 MCP 기본값은 `handoff_only` 쪽이라 `executionOwner=codex`로 고정되면 이후에는 텍스트가 맞아도 ultra가 복구되지 않는다.

## 검증된 근거

### 정적 코드 경로
- `ULTRA_TEXT_HINT`는 `Antigravity`, `Antigravity Desktop`, `SOL 6.x`+`Devin/데빈`, `[agy-*]` 중 하나를 요구한다. `총괄\s*지휘` 한국어 분기는 있지만 `Antigravity.{0,160}` 뒤에 중첩되어 있어 제품명 없는 한국어 단독 선언에는 적용되지 않는다. `scripts/agy_fleet_hook.py:62-70`
- `_manifest_owned_by_agy`는 파일이 없거나 JSON이 깨지면 False이고, `executionOwner == 'agy'`일 때만 True다. `scripts/agy_fleet_hook.py:139-146`
- `_ultra_all_rounder_active`는 agy 소유 매니페스트를 먼저 인정하고, 없을 때는 tier/role/mode/불리언 메타데이터 또는 텍스트 힌트가 필요하며 마지막으로 `not manifest.exists()`를 요구한다. `scripts/agy_fleet_hook.py:149-160`
- `managed_pre`는 `ultra_direct`에 따라 128KiB/12KiB 예산을 나누고, False면 일반 yield 또는 `handoff_only=true` 안내를 출력한다. `scripts/agy_fleet_hook.py:349-398`
- MCP는 신규 progress 매니페스트에서 `execution_owner='agy'`가 없으면 `handoff_only`를 자동 True로 정하고 `--handoff-only`를 추가한다. `scripts/agy_fleet_mcp.py:404-415`
- hook이 만드는 canonical stem은 `data/agent-handoff/devin-fleet` 아래이고, 같은 폴더가 managed handoff 범위다. 따라서 실제 초기 매니페스트는 이 MCP 자동 handoff 분기에 들어간다. `scripts/agy_fleet_hook.py:335-349`, `scripts/devin_fleet_progress.py:1990-1993`
- handoff-only 저장은 owner를 `codex`로 만든다. 반대로 명시 owner 또는 agy intake는 `agy`가 될 수 있다. `scripts/devin_fleet_progress.py:1776-1794`
- 캠페인 브리프는 이 누락을 최소 보완 대상으로 지정했고, SOL-D는 프롬프트 선두 한국어 선언만 인식하는 최소 정규식을 제안했다. `docs/ops/agy-skill-mem-git-20261206/CAMPAIGN.md:21-24`, `docs/ops/agy-skill-mem-git-20261206/sol/sol-04-report.md:55-61`
- 외래 라이브 리스 때문에 실제 hook 수정은 캠페인에서 보류됐다. `docs/ops/agy-skill-mem-git-20261206/CROSSCHECK_VERDICT.md:21`

### 실측 매트릭스
- `python -B -X utf8 - <inline 11-case matrix>` -> exit 0:
  - 순수 한국어 4/4: 힌트 False, pre-manifest ultra False, 일반 `handoff_only=true` 안내.
  - 기존 양성 4/4: 힌트 True, pre-manifest ultra True, 메인 오케스트레이터 메시지.
  - `tier='ultra'` 메타데이터 1/1: 텍스트 힌트 없이도 pre-manifest ultra True.
  - 21,552B 한국어 long case: `yield-message`; 21,542B 기존 양성 long case: `ultra-message`.
- `python -B -X utf8 - <inline 4-case ownership matrix>` -> exit 0:
  - missing 매니페스트+순수 한국어 False, agy 소유 True, codex 소유 False, invalid JSON False. ultra True는 agy 소유 1건뿐.
- `python -B -X utf8 - <inline 3-case patched agy_fleet_launch matrix>` -> exit 0:
  - 신규 매니페스트 기본 호출은 `--handoff-only` 추가.
  - `execution_owner='agy'` 또는 `handoff_only=False` 명시 시 `--handoff-only` 없음.
- `python -B -X utf8 - <inline 2-case compaction matrix>` -> exit 0:
  - `<CONTEXT_SUMMARY>` 안의 오래된 양성 문구가 현재 입력에서 제거됐는데도 raw text 기준 ultra True가 되는 false positive 1건 확인.

## 원인 체인
1. 첫 한국어 단일 총괄 지시가 제품명/영문 태그 없이 들어오면 `ULTRA_TEXT_HINT.search(text)`가 False다.
2. 매니페스트가 아직 없으므로 `_manifest_owned_by_agy`도 False이고, 메타데이터가 없으면 `_ultra_all_rounder_active`가 False다.
3. 따라서 `managed_pre`는 ultra 예산·메시지가 아니라 일반 초기 handoff 또는 12KiB 초과 yield를 선택한다.
4. 그 안내를 따라 신규 매니페스트를 만들면 MCP 기본값이 `--handoff-only`를 붙일 수 있고, owner가 `codex`로 저장된다.
5. 이후에는 매니페스트가 존재하므로 텍스트 힌트만으로 ultra가 열리지 않고, agy 소유도 아니라서 오인식이 고정된다.

## 한계·반례
- 기존 양성과 `tier='ultra'` 메타데이터 경로는 정상이다. 소유권 보호도 codex/invalid 매니페스트를 ultra로 열지 않았다.
- 현재 정규식은 영문/ASCII 식별자와 거리 제한에 의존한다. 즉 한국어 단독 선언뿐 아니라 토큰 순서·거리 변형에도 약하다.
- `managed_pre`는 `user_text`를 계산하지만 ultra 판정에는 원본 `text`를 넘긴다. 이는 본 누락의 주원인은 아니지만 압축 요약 false positive를 만든다. `scripts/agy_fleet_hook.py:245-249`, `scripts/agy_fleet_hook.py:349-355`

## 실행 가능한 수정 방향
1. SOL-D 제안대로 프롬프트 선두만 인식하는 최소 분기를 추가한다: `\A[ \t]*단일[ \t]+총괄[ \t]+(?:지휘(?:관)?|오케스트레이터)(?=[ \t]*[:：]|\r?\n|\Z)|`
2. 같은 입력으로 12KiB 이하/초과 모두 ultra 메시지와 128KiB 가드가 선택되는지 회귀 테스트를 추가한다.
3. ultra 안내 문구에 `execution_owner='agy'` 또는 `handoff_only=False`를 명시하거나, 명시적 ultra 의도가 있는 신규 매니페스트 생성에만 agy owner를 유지하는 최소 라우팅 보정을 검토한다. codex handoff 기본 동작은 보존한다.
4. ultra 판정 입력을 `user_text or text`로 통일하는 변경은 별도 반례 테스트와 함께 검토한다.

## NOT_RUN
- 실제 Antigravity Desktop 라이브 훅 호출: NOT_RUN — 분석 전용 브리프, 라이브 세션 조작 없음.
- Gradle/서버 재시작: NOT_RUN — 브리프에서 명시 금지.
- `scripts/agy_fleet_hook.py` / `scripts/agy_fleet_mcp.py` 수정: NOT_RUN — 허용 쓰기 경로 아님, 기존 리스 보호.
- 외부 유료 API 호출: NOT_RUN — 명시 금지.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d04-hook-and-orchestrator-routing/summary.json`
