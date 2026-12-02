# DEMO1-GROKBOT-THUMBNAIL-TRACE-HANDOFF — GrokBot 세션/지시서 썸네일 스캔 + 5대 흔적 폴백 + Devin 3-Pack 인계

> 2026-10-13 신규 (PASTE_DEVIN_grokbot-thumbnail-trace-handoff_20261013).
> "Grok Bot 대화 기록은 로컬에 안 남는다"는 오래된 가정을 바로잡는다 —
> 데스크톱 앱의 로컬 클라이언트 캐시가 Base32 긴 파일명(MAX_PATH 초과)으로
> 숨겨져 있었을 뿐이다. 이 규칙은 그 캐시의 **읽기 전용** 스캔 계약과,
> 캐시가 비었을 때 4대 로컬 흔적으로 자동 폴백하는 계약, 그리고 그 결과를
> Devin에게 넘기는 3-Pack(≤20줄) 형식을 고정한다.

## 1. Tier 1 — 앱 로컬 캐시 (보일 때)

- 경로: `%APPDATA%\Grok Bot\sand-client-persistence\*.blob`.
- 파일명 = 원본 키를 **RFC 4648 Base32(소문자·무패딩)**로 인코딩한 것
  (디코딩: `base64.b32decode(stem.upper() + "=" 패딩)`).
- 파일명 최대 ~213자 → 전체 경로 260자(MAX_PATH) 초과가 잦다.
  탐색기·일반 셸에서는 `WinError 3`으로 **보이지 않는다**. 반드시
  `\\?\<절대경로>` 확장 경로 접두어로만 연다 (Python `os.listdir`/`open`).
- 실측 키 형태: `sand.client.slice.account.grok%7Cuser_<ID>.<접미>` 와
  계정 무관 키(`sand.client.slice.ui-layout` 등).

### 허용 키 (엄격 화이트리스트 — open() 전 정규식 판정)

디코딩된 키 끝이 아래 정규식에 **정확히** 일치할 때만 파일을 연다:

```text
(\.roster\.last-roster|\.transcript\.replicas\.[0-9a-f-]+|\.composer-drafts\.[0-9a-f-]+)$
```

| 접미 | 내용 (실측) | 추출 썸네일 |
|---|---|---|
| `.roster.last-roster` | `value.rows[]`: 대화방 로스터 (계정당 최대 ~256행) | `id`, `name`/`title`, `updatedAt`(epoch ms), `lastEntry.text` 1줄, `awaitingUserResponse`, `hasReplica` |
| `.transcript.replicas.<uuid>` | `value.entries[]`: 세션 본문 레플리카 | 최근 user/assistant 메시지 1줄, entries 수, `timestampMs` |
| `.composer-drafts.<uuid>` | `value.draft.prompt` + `attachments` | 미전송 초안 첫 줄 |

- 그 외 **모든** blob 키와 비-blob 파일(`sand-secrets.json`,
  `box-secrets-push-state.v1.json`, `auth.json`, `.env*` 등)은
  `SKIPPED_NON_ALLOWLIST` — **절대 open() 하지 않고** 건너뛴다. 개수만
  통계에 기록한다.
- 앱이 파일을 잠그고 있으면 `open(..., 'rb')` 읽기 전용만 시도하고,
  IO 오류는 건너뛰고 `ioErrors`에 카운트한다(앱 종료·재시작 금지).
- 계정 ID는 `user_<앞4>***<뒤4>` 마스킹, 모든 출력은
  `scripts/log_redact.py` `redact_text()`를 거친다.
- 원본 쓰기·수정·삭제 금지 — `%APPDATA%\Grok Bot\**`는 100% 읽기 전용.

## 2. Tier 2 — 캐시가 안 보이거나 본문이 빠졌을 때 (4대 흔적 폴백)

`--no-app-cache`이거나 앱 캐시 디렉터리가 없을 때 아래 4소스를 스캔한다:

| 소스 | 경로 | 내용 |
|---|---|---|
| `briefs` | `data/agent-handoff/brief-registry/briefs.jsonl` + `~/Downloads/PASTE_*` + `var/grokbot-export-*/part1/briefs-recent` & `part2/briefs-all` | 지시서 원장(agent/topic/sha12/atKst) + PASTE 파일명 + 이식 번들 지시서 |
| `episodes` | `data/agent-handoff/grokbot/bot_episodes.jsonl` + `var/grokbot-export-*/v2-import/memory/MEMORY_LOG.md` | 에피소드(date/kst/file/sha12/summary) + 메모리 로그 |
| `cli` | `data/agent-handoff/grokbot/sessions_index.json` | `~/.grok/sessions` 요약(`bridge.py sync` 산출물 — stale하면 sync 먼저) |
| `workspace` | `var/grokbot-export-*/part3/workspace/*` + `~/grokbot-tools/*` | Grok Bot 박스 작업 폴더 목록 + PC 도구 최근 수정 파일 |

## 3. 명령 계약 (`scripts/grokbot_trace_thumb.py`)

```powershell
python -B scripts/grokbot_trace_thumb.py thumbs [--query <kw>] [--limit 20] [--source all|app|briefs|episodes|cli|workspace] [--no-app-cache] [--json]
python -B scripts/grokbot_trace_thumb.py inspect --id <id_or_sha12> [--json]
python -B scripts/grokbot_trace_thumb.py devin-pack --query <kw>|--id <id> [--no-app-cache] [--out <path>]
```

- `thumbs`: `[시각] [출처/종류] [ID] 제목 | 1줄 썸네일` 표 (최신순,
  `--query`면 매칭 점수순). 표준 라이브러리 전용, 네트워크 0.
- `inspect`: 특정 세션/지시서의 턴 요약·연관 경로 출력.
- `devin-pack`: 아래 3-Pack을 출력(`--out`으로 파일 저장 가능).

## 4. Devin 인계 3-Pack (합계 ≤20줄, COMMON_RULES §에이전트 인계와 동일)

1. **결론** ≤3줄 — 무엇을 찾았고 매칭 수·최신 항목이 무엇인지.
2. **근거** — 라이브에서 실제 확인한 `file:line`/`path`/`sha12` 목록만
   (추정 제외).
3. **실행 방향** ≤10줄 — Devin이 다음에 실행할 명령·초점.

배경 설명·시행착오·50줄 이상 원시 로그 통붙여넣기 하드 차단 — 수신자는
정제되지 않은 블록을 보이면 요약을 요구하고 정지한다.

## 5. 금지

- 화이트리스트 외 blob 키·비밀 파일 열람·출력·덤프.
- `%APPDATA%\Grok Bot\**`, `~/.grok/**` 원본 수정·삭제 (읽기 전용).
- 앱 강제 종료/재시작, 캐시 잠금 파일 강제 해제.
- 3-Pack 외부에 계정 ID 원문(`user_<전체>`)·토큰 출력 — 항상 마스킹.
- `sessions_index.json` 수동 편집 — 갱신은 `bridge.py sync`뿐.

## 6. Ratchet 불변식

- `INV-K1` (`configs/agy-skill-pack-ratchet.json`): 스킬 팩(SSOT 문서 +
  스킬 + 스크립트 + unittest + intent) 묶음이 조용히 얇아지는 회귀 금지.
- 이 스캐너의 화이트리스트 게이트(§1 정규식, open 전 판정)와
  계정 마스킹(`user_<앞4>***<뒤4>`)은 동작 불변 — 회귀 시
  `scripts/test_grokbot_trace_thumb.py` (b)(c)(f)가 RED가 된다.
