<!-- BEGIN DEMO1-LENS-VISUAL-VERIFY -->
# DEMO1-LENS-VISUAL-VERIFY — 렌즈 레이아웃 변경은 실제 화면으로 확인해야 완료 (T1, 2026-10-18 KST)

등급: T1 규칙(append-only). 대상 화면 T0 = Ray-Ban Meta Display 600x600 (`meta/index.html:5,:13`).

## 왜 생겼나 (2026-10-18 capLines 사건)
- `receiver.js:331-339` capLines 결함을 Devin이 `tools/mrbd-layout-probe-20261018/fixture.html`(index.html 복제본, file://, fetch 스텁)로만 검증하고 DONE 보고.
- 지시서 W1이 "서버 없이 file:// 허용"이라 실제 서빙되는 Meta Display 링크(18180)를 아무도 열지 않았고, 서빙본 receiver.js(sha12 AF06D2FA8802)는 소스(81D3307A04C9)와 달라 수정이 라이브에 없다는 것도 놓쳤다.
- 디스패처는 `STATUS: DONE`+Acceptance 문자열만 보고 DONE을 줬다. 실렌더 증거 게이트가 없었다.

## 규칙
1. 적용 범위: `main/resources/static/assets/display/meta/**`(receiver.js, index.html, css), 렌즈 줄 예산/폰트/프리셋(`capLines`, `LENS_LINE_BUDGET`, `hintLineBudget`, `captionLineBudget`, `LensDisplayPrefs` 범위)을 바꾸는 모든 변경.
2. 완료(DONE) 조건 = **실렌더 확인**: dot 브라우저(Playwright/Edge, `tools/lens_visual_check`)로 **Meta Display 화면 링크**를 직접 열어 600x600에서 실제 출력을 본다. Fold/웹채팅 화면만 본 것, 복제 fixture, jsdom 단위 테스트, 정적 계산(doc_tier_check)은 보조 증거일 뿐이다.
3. 증거(필수 3종): `tools/lens_visual_check` 결과 폴더의 (a) 600x600 스크린샷 PNG, (b) `results.json`(DOM 겹침·잘림·stage overflow·capLines 초과 지표), (c) `SUMMARY.md`. 경로를 채널 줄/EVIDENCE.md에 적는다.
4. 판정 사다리:
   - `LIVE_PASS`(18180 서빙본 = 소스 sha 일치 + PASS, 또는 실제 렌즈 링크 `--url` PASS) → DONE 가능.
   - `SOURCE_ONLY_PASS`(`--serve-source`만 PASS) 또는 `LIVE_STALE`(서빙본≠소스) → **최대 PARTIAL**. 배포(`meta/index.html ?v=` 범프 + 빌드/서빙 반영, dot/Grok Bot 담당) 후 18180 재실행.
   - 실행 안 함 → **PARTIAL**(NOT_RUN). DONE 금지.
5. 디스패처 가드: `scripts/lens_evidence_guard.py`가 렌즈 변경 run의 DONE을 증거 없으면 `PARTIAL_LENSVV`로 내린다(올리지는 않음). 지시서 린트 `scripts/devin_brief_lint.py`는 렌즈 파일을 수정 허용에 둔 지시서에 `lens_visual_check` 단계가 없으면 `lens_visual_evidence` 누락(FIT SPLIT).

## 명령 (읽기 전용, 18180 재시작 없음, API 호출 0)
```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src
node tools\lens_visual_check\lens_visual_check.cjs                 # 18180 서빙본, /api/** 브라우저 안에서 스텁(최악 조합 11개)
node tools\lens_visual_check\lens_visual_check.cjs --serve-source  # 소스 정적 서빙(18190-18199), 배포 전 점검
node tools\lens_visual_check\lens_visual_check.cjs --url "<Fold 화면에서 받은 Meta Display 링크>"  # 실제 링크, preview=1 강제
```
exit 0=PASS, 1=FAIL, 2=도구 오류. 결과: `data/agent-handoff/lens-visual-check/<KST>-{live|source|link}/`.

## 지시서 필수 문구 (렌즈 변경 지시서 Acceptance에 복사)
- [ ] `node tools\lens_visual_check\lens_visual_check.cjs --serve-source` PASS + 600x600 PNG·results.json 경로 (없으면 PARTIAL)
- [ ] 라이브 반영분이면 18180 재실행 `LIVE_PASS` (서빙본≠소스면 PARTIAL, 배포는 dot/Grok Bot)
<!-- END DEMO1-LENS-VISUAL-VERIFY -->
