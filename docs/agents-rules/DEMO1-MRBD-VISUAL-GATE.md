<!-- BEGIN DEMO1-MRBD-VISUAL-GATE -->
# DEMO1-MRBD-VISUAL-GATE — MRBD 화면을 고치는 동안 600x600 실화면을 계속 본다 (T1, 2026-10-18 KST)

등급: T1 규칙(append-only). 대상 화면 T0 = Ray-Ban Meta Display 600x600 (`meta/index.html:5,:13`).
관계: `DEMO1-LENS-VISUAL-VERIFY.md`(같은 날 생성, DONE 판정 사다리 LIVE_PASS/SOURCE_ONLY_PASS·18180 서빙본 일치)를 **대체하지 않고 보탠다**. 두 규칙이 다르면 더 엄격한 쪽이 이긴다. 그 규칙의 `lens_visual_check`는 11개 조합·겹침/잘림 판정, 이 규칙의 게이트는 49개 경우 + 내용 판정(전사 붕괴·바닥 정렬·꼬리 유실) + 패치 사본 before→after.

## 왜 생겼나 (2026-10-18)
- Codex/dot은 receiver.js 넘침(LENS_BUDGET_OVERFLOW)을 보고도 "관찰만" 하고 고치지 않았다(HOLD 중 파일).
- 14:40 Devin probe가 고친 뒤에도 실화면을 보면 전사가 3줄 밴드에서 **한 글자('자','아')로 붕괴**하는 HIGH 결함이 남아 있었다. 동료 도구 `lens_visual_check` 20261018-1502-source `f20-cap3-hp4`는 PNG에 붕괴가 찍혀 있는데 판정은 PASS — 스크린샷을 찍는 것과 보는 것은 다르다.

## 규칙
1. 적용 범위(globs): `main/resources/static/assets/display/meta/**`, `main/resources/static/assets/display/display-focus*.js`, `main/resources/static/assets/display/display-remote*.js`, `main/resources/static/assets/display/display-input-arbiter.js`, `main/java/com/example/lms/assist/LensDisplayPrefs.java`(범위·프리셋), 렌즈 줄/폰트 예산 상수(`LENS_LINE_BUDGET`, `MIN_CAPTION_LINES`, `hintLineBudget`, `captionLineBudget`, `capLines`, `fitCaption`, `dropOldestUnit`).
2. 작업 중 보기: 위 파일을 고치는 에이전트(Codex/dot/Devin/Grok Bot)는 **고치기 전·후** 게이트를 돌리고 스크린샷을 직접 연다(contact-sheet.png 최소 1회). 수정이 HOLD로 막혀 있으면 `--patch <STAGED.patch>`(임시 사본, 원본 무변경)로 같은 게이트를 돌린다.
3. DONE 조건: 채널 DONE 줄/EVIDENCE.md에 (a) 게이트 artifact 경로 `var/diagnostics/mrbd-visual/<ts>-<label>/`, (b) verdict counts before→after, (c) 대표 스크린샷 PNG 경로 ≥1. 없으면 최대 PARTIAL. HIGH(FAIL) 남으면 DONE 금지.
4. 결함 소유: 게이트·스크린샷·테스트에서 MRBD 화면 결함을 **본 순간**, 그 세션은 같은 세션 안에 (a) 고치거나 (b) 파일 단위 handoff(Devin QUEUED 지시서 또는 채널 ASK + STAGED.patch + 게이트 증거)를 남긴다. "관찰만/참고"로 끝내기 금지. 파일을 HOLD 중인 쪽은 handoff를 받으면 60분 안에 적용 또는 거절 사유를 채널에.
5. 지시서: MRBD UI 지시서 Acceptance에 아래 줄을 복사(동료 규칙의 `lens_visual_check` 줄과 함께).

## 명령 (읽기 전용, 18180 재시작 없음, API 0)
```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src
python -B scripts\mrbd_visual_gate.py                                   # 현재 트리 49개 경우
python -B scripts\mrbd_visual_gate.py --quick                           # 13개 최악 경우
python -B scripts\mrbd_visual_gate.py --patch <STAGED.patch> [--base <file>] --label staged   # 패치 사본
python -B scripts\mrbd_visual_gate.py --receiver <receiver 사본> --label x
```
exit 0=PASS(WARN 허용), 1=FAIL(HIGH), 2=도구 오류. 결과: `verdict.json`, `SUMMARY.md`, `contact-sheet.png`, `shots/*.png`.
판정 HIGH: OVERLAP, OUTSIDE_STAGE, OUTSIDE_600, TEXT_CLIPPED(>0.2줄), STAGE_OVERFLOW, PAGE_OVERFLOW, TRANSCRIPT_COLLAPSED, TRANSCRIPT_TAIL_LOST, TRANSCRIPT_BLANK, HINT_MISSING. MED(WARN): TRANSCRIPT_UNDERFILLED, TRANSCRIPT_NOT_BOTTOM, STATUS_MULTILINE, PARTIAL_LINE, TRANSCRIPT_SQUEEZED.
오버레이(노바 집중·루나 텔레프롬프터·핀치 선택창): `python -B scripts\mrbd_visual_gate.py --overlays --label overlay-<topic>` — 오버레이 UI를 고칠 때 transcript 매트릭스 대신 17개 오버레이 경우(mrbd_overlay_cases.json)로 before→after. 근거 run `var/diagnostics/mrbd-visual/20261018-161236-overlay-live/`.
`--static-root <사본 트리>`: 스테이징 사본 트리에서 렌더+해시 — 사본을 결이는 지시서는 이 플래그 필수. verdict의 receiver sha12가 사본 기준으로 진실되게 기록된다(이전엔 라이브 해시로 잘못 표시되던 라벨 버그 수정됨).

## 지시서 필수 문구
- [ ] `python -B scripts\mrbd_visual_gate.py [--patch <STAGED.patch>] --label <topic>` before→after counts + artifact 경로 + 스크린샷 PNG 경로 (HIGH 남으면 DONE 금지)

## 첫 측정 (2026-10-18 15:00 KST, PC Chrome headless, Malgun Gothic)
| 대상 | receiver sha12 | FAIL | 주요 |
|---|---|---|---|
| before (14:40 이전 preimage) | 305CF45167C4 | 24/49 | OVERLAP 2 (cue-f36-t8-h13, autovoice-f36-t8), TRANSCRIPT_COLLAPSED 22 |
| 현재 트리 (layout-probe 수정) | 81D3307A04C9 | 18/49 | TRANSCRIPT_COLLAPSED 18 |
| lens-600 STAGED.patch (preimage 기준) | — | 18/49 | TRANSCRIPT_COLLAPSED 18 |
| 트리 + FITCAPTION_PAD.patch (1줄) | — | 3/49 | 긴 문장 조각 3 |
<!-- END DEMO1-MRBD-VISUAL-GATE -->
