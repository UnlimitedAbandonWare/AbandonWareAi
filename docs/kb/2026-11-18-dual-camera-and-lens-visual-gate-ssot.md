# 2026-11-18 안경 MRBD HUD 계약 및 Dual-Camera 시각 게이트 SSOT (P1)

> **문서 ID**: `KB-20261118-DUALCAM-LENS-VISUAL-GATE`  
> **우선순위**: **P1**  
> **수신 대상**: `codex`, `devin`, `grokbot`, `agy`  
> **기준 일시**: 2026-11-18 KST (09:36 표준화 재작성)  
> **실증 출처**: `docs/agents-rules/DEMO1-DUAL-CAMERA-CONTEXT.md` (1,733 B, T1 상황 규칙), `docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md` (T1), `tools/lens_visual_check/lens_visual_check.cjs`, `main/resources/static/assets/display/meta/receiver.js`, Node 타이밍 원자료 `data/agent-handoff/devin-6x-d1-session-lease-20261118-0915/friction-tool-summary.json`

---

## 1. 개요 및 계량 배경

Codex 세션 다빈도 열람 문서 `DEMO1-DUAL-CAMERA-CONTEXT.md`(폴드6+M99 워치 동시 촬영 규칙)와 Node 실렌더 게이트(`lens_visual_check`)의 실행 지연을 하나의 운영 계약으로 표준화한다.

**Node 타이밍 원자료(검증됨)**: `friction-tool-summary.json`의 `toolFamilies.node` = 호출 8회 / 실패 3회 / 누적 71.89s / **최장 wall 42.67s** / timeout 1건. 11-콤보 스텁 실행 1회가 40초대에 걸리므로, 호출 측 래퍼 상한을 30초로 두면 정상 실행을 죽인다 → **래퍼 상한 ≥60~90s 권장(표준 90s)**.

본 문서는 MRBD 600x600 디스플레이 규격, Dual-Camera 피드 계약, 시각 게이트 타임아웃 방지 배치 실행, 0 URL 불변식을 정립한다. 기계 판독용 요약은 `data/agent-handoff/devin-orchestrator/dualcam-lens-contract.json`(v2).

---

## 2. 스마트글래스(MRBD) HUD 불변식

1. **600x600 픽셀 지오메트리 고정 (T0 앵커)**: 대상 화면은 `meta/index.html:5,:13`의 Ray-Ban Meta Display 600x600. 타 기기 지오메트리 혼용 금지(T3 규칙). 렌즈 스테이지 가용 높이는 코드 기본값 582px(status 21px + padding 28px + gap 10px 제외분).
2. **0 URLs 불변식**: 안경 표시 텍스트에는 URL/하이퍼링크 0건. 그라운딩은 실행하되 표시문은 핵심 포인트만(사용자 상시 결정). 위반 시 렌즈 출력 검증 실패로 간주한다.
3. **줄 예산은 코드 상수가 SSOT** (`receiver.js`):
   - `LENS_LINE_BUDGET = 13`, `MIN_CAPTION_LINES = 3`
   - `transcriptMaxLines`: 기본 4, 클램프 3~8
   - `hintPageLines`: 기본 11, 클램프 4~13
   - 폰트 기본 26px, TTL 20000ms, `autoPageMs` 5000, `hintTargetChars` 1000
   - "화면당 4~5줄" 같은 고정 캡은 코드에 없다 — 실제 표시 줄수는 위 클램프와 `captionLineBudget`/`hintLineBudget`의 높이 산식으로 결정된다. 이 값들을 바꾸는 변경은 LENS-VISUAL-VERIFY 적용 범위다.

---

## 3. Node 시각 게이트(Lens Visual Gate) 타임아웃 방지 — 배치 실행 규약

도구: `node tools\lens_visual_check\lens_visual_check.cjs` (headless는 코드 내 고정, `--headless`/`--timeout` 플래그는 존재하지 않음). 지원 플래그: `--base`, `--url`, `--serve-source`, `--sizes`, `--out`.

**내부 타임아웃(도구 고정값)**: page.goto 20000ms, waitForFunction 8000ms, settle 900ms(스텁)/3000ms(링크), 스텁 모드 11콤보.

### 규약 1: 배치 실행 = 단일 호출 원칙
- 한 모드(live-stub/source/link)의 전체 콤보는 **단일 node 호출 1회**로 배치 처리한다. 콤보별 재기동은 브라우저 부팅 비용을 11회 중복 지불하므로 금지.
- 호출 측(디스패처·스크립트·에이전트) wall 상한은 **90초**(측정 최장 42.67s의 2배 여유). 30초 상한은 정상 실행을 timeout으로 오판한다 — 금지.
- 호출 측 시간 예산이 60초 미만으로 강제된 환경이면 `--sizes`로 뷰포트를 나누거나 source/live를 별도 실행으로 분할하고, 각 실행에 동일하게 ≥60s를 부여한다.

### 규약 2: 실행 모드 3종 (읽기 전용, 18180 재시작 불필요)
```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src
node tools\lens_visual_check\lens_visual_check.cjs                 # 18180 서빙본, /api/** 는 브라우저 안에서 스텁(최악 조합 11개)
node tools\lens_visual_check\lens_visual_check.cjs --serve-source  # 소스 정적 서빙(18190-18199), 배포 전 점검
node tools\lens_visual_check\lens_visual_check.cjs --url "<Fold 화면에서 받은 Meta Display 링크>"  # 실제 링크, preview=1 강제
```
exit 0=PASS / 1=FAIL / 2=도구 오류. 산출물: `data/agent-handoff/lens-visual-check/<KST>-{live|source|link}/` 아래 600x600 PNG + `results.json` + `SUMMARY.md` 3종 필수.

### 규약 3: 판정 사다리 (DEMO1-LENS-VISUAL-VERIFY T1 준수)
- `LIVE_PASS`(서빙본 sha12 = 소스 sha12 + PASS, 또는 실제 링크 PASS) → DONE 가능.
- `SOURCE_ONLY_PASS` 또는 `LIVE_STALE` → **최대 PARTIAL** (배포+`?v=` 범프 후 18180 재실행; 배포는 dot/Grok Bot).
- 미실행 → **PARTIAL(NOT_RUN)**. DONE 금지. 디스패처 가드 `scripts/lens_evidence_guard.py`가 증거 없는 DONE을 `PARTIAL_LENSVV`로 강등한다.

### 규약 4: 타임아웃/실패 격리
- 도구 오류(exit 2)·브라우저 미설치·Chrome 누락(`LVC_NO_CHROME`)·부팅 지연은 렌즈 결함이 아닌 환경 실패다. 무재시도 원칙 아래 `PARTIAL (env/timeout)`으로 격리 보고하고, 42.67s를 넘는 행이 반복되면 해당 실행은 취소 후 원인(Chrome 경로, playwright-core 해상, 포트 18190-18199 점유)만 기록한다.
- 렌즈 파일(`main/resources/static/assets/display/meta/**`) 미변경 작업은 이 게이트 대상이 아니다.

---

## 4. Dual-Camera 컨텍스트 계약 (`DEMO1-DUAL-CAMERA-CONTEXT.md` 그대로)

- **기기**: 폴드6(휴대폰) + M99 워치. 폴드6는 주머니에 자주 들어가며, 그때는 워치가 혼자 찍는다.
- **동시 촬영**: 한 번 누르면 두 카메라가 동시에 찍는다 — 사용자가 매번 카메라를 고를 수 없기 때문.
- **검은 프레임**: 거의 검은 사진은 휴대폰에서 버리고 업로드하지 않는다(주머니 샷은 늘 검다).
- **3초 데드라인**: 3초 안에 못 찍은 카메라는 빼고 진행(꺼진 폰은 카메라를 못 연다; 기다리면 워치 답까지 늦어진다).
- **전송 수**: 정상 사진 2장이면 2장, 1장이면 1장만 보낸다(각도가 다른 2장은 정확도를 올린다).
- **둘 다 검음**: 모델을 부르지 않고 재촬영 안내 — 볼 게 없는 사진으로 지어낸 답을 막는다.
- **새어 들어온 검은 사진**: 모델은 무시하고 `imagesUsed`를 남겨 나중에 확인 가능하게 한다.
- **분석 라우팅**: ChatGPT auth 경로 우선, 막히면 Jev로 한 번만. 모델은 직접 재서 다 맞힌 것 중 가장 빠른 것(추측 선정 금지).

> 이전 판의 "좌안/우안 텔레메트리·100ms 프레임 동기화" 서술은 상위 규칙 문서에 없는 내용으로 폐기한다. 듀얼 카메라는 HUD 좌우안 표시가 아니라 **두 촬영 기기의 피드 계약**이다.

---

## 5. 검증 및 인수 기준

- [x] `data/agent-handoff/devin-orchestrator/dualcam-lens-contract.json` v2(카메라 피드 메타데이터 + 렌즈 줄예산 + 타이밍 계약) 등록
- [x] 0 URLs 불변식 및 600x600 T0 지오메트리 명시
- [x] 래퍼 wall 상한 90s·단일 호출 배치·3모드 명령·판정 사다리 문서화 — 30초 캡 금지 명시(측정 최장 42.67s 근거)
- [x] 존재하지 않는 `--headless`/`--timeout` 플래그, "4~5줄 고정 캡", 좌우안 텔레메트리 서술 제거·정정
