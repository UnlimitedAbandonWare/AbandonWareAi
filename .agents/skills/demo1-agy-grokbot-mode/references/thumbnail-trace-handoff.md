# thumbnail-trace-handoff — GrokBot 썸네일 스캔 → Devin 3-Pack 인계 레시피

SSOT 계약: `docs/agents-rules/DEMO1-GROKBOT-THUMBNAIL-TRACE-HANDOFF.md`.
스캐너: `scripts/grokbot_trace_thumb.py` (테스트 `scripts/test_grokbot_trace_thumb.py`).

## 5대 GrokBot 흔적 지도

| # | 소스 | 위치 | 언제 보이나 |
|---|---|---|---|
| 1 | 앱 캐시 `app` | `%APPDATA%\Grok Bot\sand-client-persistence\*.blob` (Base32+`\\?\`) | Grok Bot 데스크톱 앱을 쓴 PC면 거의 항상. 로스터·본문 레플리카·초안 |
| 2 | 지시서 `briefs` | `data/agent-handoff/brief-registry/briefs.jsonl`, `~/Downloads/PASTE_*`, `var/grokbot-export-*/part1,2` | 항상. 지시서 단위 최신성 우수 |
| 3 | 에피소드 `episodes` | `data/agent-handoff/grokbot/bot_episodes.jsonl`, `v2-import/memory/MEMORY_LOG.md` | 에피소드 임포트가 돈 시점까지 |
| 4 | CLI `cli` | `data/agent-handoff/grokbot/sessions_index.json` | `bridge.py sync` 마지막 실행 시점. stale하면 sync 먼저 |
| 5 | 작업 `workspace` | `var/grokbot-export-*/part3/workspace/*`, `~/grokbot-tools/*` | 이식 번들·PC 도구 폴더 |

## 명령 치트시트

```powershell
# 1) 고속 통합 스캔 (앱 캐시 + 4대 흔적, 최신순)
python -B scripts/grokbot_trace_thumb.py thumbs --limit 15
# 키워드 매칭
python -B scripts/grokbot_trace_thumb.py thumbs --query "devin" --limit 10
# 세션이 안 보일 때 — 앱 캐시 제외하고 4대 흔적만
python -B scripts/grokbot_trace_thumb.py thumbs --no-app-cache --limit 10
# 한 소스만
python -B scripts/grokbot_trace_thumb.py thumbs --source cli --limit 10

# 2) 특정 세션/지시서 상세 (턴 요약·연관 경로)
python -B scripts/grokbot_trace_thumb.py inspect --id <id_or_sha12>

# 3) Devin 인계 3-Pack (≤20줄)
python -B scripts/grokbot_trace_thumb.py devin-pack --query "devin" --out data/agent-handoff/<task>/PACK.md
```

## 앱 캐시가 안 보일 때 폴백 체크리스트

1. `thumbs --no-app-cache` → 4대 흔적만으로 최신 흐름을 본다.
2. `briefs`가 비거나 오래됐으면 `~/Downloads/PASTE_*` mtime과
   `var/grokbot-export-*/part2/briefs-all`을 직접 연다.
3. `cli`가 stale하면(인덱스 날짜 vs 오늘)
   `python -B scripts/grok_to_agy_memory_bridge.py sync` 후 재스캔.
4. 그래도 없으면 `episodes`/`workspace`에서 관련 에피소드·작업 폴더를
   열고, 3-Pack 결론에 "매칭 0건 — 재시도한 소스"를 명시한다.

## Devin 3-Pack 예시 (출력 형식)

```markdown
## 결론
- GrokBot 흔적 'devin' 매칭 8/2054건 (app=3, briefs=5).
- 최신 매칭: PASTE_DEVIN_grokbot-thumbnail-trace-handoff_20261013 (2026-10-13 10:52, briefs/brief-file).
## 근거
- briefs/brief `07FF04A8A797` 2026-10-13 10:52 — data/agent-handoff/brief-registry/briefs.jsonl
- app/roster `13a23261-99c` 2026-10-13 11:02 — sand.client...grok%7Cuser_01M3***0VV8.roster.last-roster
## 실행 방향
- `python -B scripts/grokbot_trace_thumb.py thumbs --query "devin" --limit 10` 재확인
- `python -B scripts/grokbot_trace_thumb.py inspect --id 13a23261-99c` 턴/본문 확인
- 지시서 저장: `python -B scripts/brief_save.py save --draft <파일> --agent <X> --topic <kebab>`
```

## 가드레일

- 화이트리스트 외 blob·비밀 파일 열람 금지 (SSOT §1·§5).
- 계정 ID·토큰 원문 출력 금지 — 스캐너가 자동 마스킹하지만, 수동으로
  파일을 열 때도 같은 규칙.
- 50줄 이상 원시 로그 통붙여넣기 금지 — 3-Pack(≤20줄)만 인계.
