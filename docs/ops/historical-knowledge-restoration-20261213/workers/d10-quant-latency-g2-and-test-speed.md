# d10 — 정량 지연·G2/MRBD 예산·Orchestra p95·wave 테스트 가속 복원

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

- 기준 HEAD: `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (`python -B scripts\codex_git_inspect.py head-rev` → exit 0).
- 범위: 과거 정량지표와 예산 계약의 **문서 복원**만 수행했다. 제품/스크립트 수정, live `/chat` 측정, 외부 API, Git 쓰기는 없다.
- 판정 원칙: 원본 artifact의 표본·조건이 보이는 값만 정량 근거로 쓴다. 라이브 품질/지연을 대신 주장하지 않으며, 과거 값과 현재 비교 가능 값을 분리한다.

## 0. 복원 결론

1. **콜드 Git 회상은 품질을 올렸지만 지연 반례가 decisive하다.** 같은 실제 저장소 HEAD `4ef209ec98dc9a780fca28ac7b7d40a0a8af9785`에서 request-to-verified 평균이 **201.2322ms → 7,672.1585ms**(4개 실측 샘플의 mean, 약 38.1배 악화)로 늘었다. 수락은 **10/12 → 12/12**였지만 런타임 기본 경로에서는 배제됐다.
2. **현재 대체 경로는 정적 카탈로그 선택 조회다.** 신규 작업 6개 시나리오, `max_bytes=1400` 조건의 E2E 영수증은 cold **8.25ms**, warm **1.14–4.01ms**이며 Git subprocess **0회**를 계약으로 한다.
3. **Orchestra 보드 최적화의 정량값은 32개 활성 리스 조건에서만 유효하다.** 신호 256개(진행 중 192개), 신호당 경로 12개, 리스당 대상 24개, 75쌍 비교에서 p95 **24.580ms → 4.578ms**, 정규화 횟수 **73,728 → 2,304**였다. 0/1개 리스에서는 개선이 관측되지 않았다.
4. **G2/MRBD 예산은 서로 다르다.** Even G2는 8초 컷·120–250자 권장·0 URL·단일 동기 JSON이고, MRBD는 600×600 실렌더 게이트·280자/8줄 프로필·0 URL이다. 두 표면의 수치를 혼합하면 안 된다.
5. **wave 테스트 가속의 canonical 3종은 테스트 전용 한 파일 변경이다.** `77s→20s`(wave29), `69s→34s`(wave34), `51s→30s`(wave35)이며 각각 전체 커밋 SHA와 표본 조건을 아래에 고정했다.

---

## 1. 정량 지연: 콜드 Git 회상 반례와 현재 대체 경로

### 1.1 `CEX-COLD-RECALL-001` — 201ms → 7,672ms, 약 38배 악화

**정확한 커밋 SHA**

| 역할 | 전체 커밋 SHA | 커밋 제목/의미 |
|---|---|---|
| 구조화 Git 경험 trailer·source-first recall 도입 | `a42736ba52cd3ed2ceb2019fe50340578201a97f` | `Add structured Git commit experience trailers and source-first recall` |
| 경험 회상·6블록 압축을 에이전트 오케스트레이션에 연결 | `2fc0a09c3ceba1859d552c558337f4028f08beba` | `Wire experience recall and 6-block compaction into Antigravity, Devin, and SOL orchestration` |
| 6-KPI 전후 벤치마크 재현 추가 | `f8d8956863a283cdbc912a203f36e44b8d355674` | `Add reproducible 6-KPI Before-vs-After Git experience benchmark` |
| 벤치마크가 bracket한 실제 저장소 HEAD | `4ef209ec98dc9a780fca28ac7b7d40a0a8af9785` | `headBefore`와 `headAfter`가 동일함 (`data/agent-handoff/git-orch-20261130/benchmark-before-after.json:5-6`) |

**표본·조건**

- 지연 표본은 realRepo 반복 **4개**다. before samples `[199.5817, 215.31, 200.9161, 189.121]`ms, mean **201.2322ms**; after samples `[5,964.966, 6,080.6851, 8,036.916, 10,606.0668]`ms, mean **7,672.1585ms** (`data/agent-handoff/git-orch-20261130/benchmark-before-after.json:794-814`).
- 동일 영수증에서 Git calls **12 → 4**, tool calls **0 → 25**, search calls **8 → 8** (`data/agent-handoff/git-orch-20261130/benchmark-before-after.json:816-826`), context bytes **5,082 → 4,242** (`data/agent-handoff/git-orch-20261130/benchmark-before-after.json:828-840`), 재작업은 양쪽 모두 **0/4** (`data/agent-handoff/git-orch-20261130/benchmark-before-after.json:860-884`)였다.
- 수락률은 **10/12 → 12/12**로 개선됐다 (`data/agent-handoff/git-orch-20261130/benchmark-before-after.json:886-896`). 따라서 “경험 회상이 무용하다”가 아니라, **비캐시 콜드 subprocess 회상을 요청 경로의 기본값으로 둘 수 없다**는 결론이다.
- 최종 보고서도 같은 반례를 `201ms -> 7,672ms`(38배)로 기록하고 런타임 서브프로세스 기반 동적 경험 검색을 배제했다 (`docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:15`, `docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:42-45`).

### 1.2 현재 대체 경로 — 정적 카탈로그 선택 조회

**표본·조건:** 2026-12-13 복원 작업의 신규 작업 E2E 6개 시나리오. `max_bytes=1400`, Git subprocess **0회**가 명시된 조건이다 (`docs/ops/historical-knowledge-restoration-20261213/FINAL_REPORT.ko.md:64-66`). 단위 테스트는 `subprocess.run`/`Popen`을 monkeypatch로 실패 처리해 쿼리 경로의 subprocess 0회를 강제한다 (`scripts/test_dev_knowledge_catalog.py:36-58`).

| 시나리오 | mode | 지연 | bytes | 적중/경고 | artifact 근거 |
|---|---|---:|---:|---|---|
| TC1 `/chat` 인용 복구 버그 | cold | **8.25ms** | 1,127 | `HK-202607-CITATION-CONTINUITY-RESCUE`, `current`, 기존 미로드 | `var/hist-know-restore-20261213/e2e_recall_bench.json:3-19` |
| TC2 Neo4j 그래프 검색·압축 | warm | **3.93ms** | 1,020 | `HK-DORMANT-NEO4J-KG-ANCHOR` | `var/hist-know-restore-20261213/e2e_recall_bench.json:21-39` |
| TC3 퇴역 검색/API 복원 시도 | warm | **1.14ms** | 609 | Groq/DuckDuckGo 경고 2건, 추천 0건 | `var/hist-know-restore-20261213/e2e_recall_bench.json:40-52` |
| TC4 KB 대량 적재 반례 | warm | **2.48ms** | 987 | `HK-202612-KB-60-BULK-UPSERT-RETRACTION` | `var/hist-know-restore-20261213/e2e_recall_bench.json:53-73` |
| TC5 Git 회상·세션 팩 지연 방지 | warm | **4.01ms** | 968 | `HK-202612-COLD-GIT-RECALL-38X-FAIL` 경고 | `var/hist-know-restore-20261213/e2e_recall_bench.json:74-94` |
| TC6 Even G2/MRBD 포맷 | warm | **2.74ms** | 1,068 | `HK-SURFACE-EVEN-G2-8SEC-ADAPTER` | `var/hist-know-restore-20261213/e2e_recall_bench.json:95-113` |

**정정 메모:** `QUANT_METRICS_LEDGER.ko.md`의 `17.85ms`, `87.01ms`, `2.23ms`, `1.45ms`는 이번 복원 조회에서 대응하는 원본 artifact를 `var/hist-know-restore-20261213` 아래에서 찾지 못했다. 따라서 이 문서의 canonical 현재값은 위 E2E 영수증의 **8.25ms cold / 1.14–4.01ms warm**로 제한한다. 미확인 값을 커밋 SHA나 표본 조건 없이 인용하지 않는다.

---

## 2. Orchestra 저장소·보드 p95

### 2.1 저장소 full-scan 대조(배경 지표)

`ORCHESTRA_STORAGE_DECISION.md`의 단일 호스트 합성 조건은 Windows, Python 3.11.15, SQLite 3.50.4, 512바이트 텍스트 레코드, 조건마다 20건 예열, 쓰기/조회 각 100회 또는 2,000회, 전체 순회 21회다 (`docs/kb/ORCHESTRA_STORAGE_DECISION.md:13-22`). 2,020건 전체 순회 p95는 파일 JSON **350.130ms**, SQLite WAL **10.317ms**였다 (`docs/kb/ORCHESTRA_STORAGE_DECISION.md:28-32`). 그럼에도 JSON을 유지한 이유는 수동 인수인계의 가독성·복구·이식성이며, 원격 인증/다중 프로세스 경합/전원 차단/RAG 응답 시간은 측정 범위 밖이다 (`docs/kb/ORCHESTRA_STORAGE_DECISION.md:32`).

### 2.2 보드 중첩 계산 p95 — 24.580ms → 4.578ms

**표본·조건**

- 입력: 신호 **256개**(진행 중 **192개**), 신호당 경로 **12개**, 리스당 대상 **24개**.
- 방법: 이미 읽어 들인 입력의 보드 계산을 **75쌍씩** 비교하고 생성 시각을 제외한 동일성을 검증.
- 측정 단위는 ms이며 디렉터리 순회와 하위 프로세스 실행은 제외됐다.

위 조건은 원문에 명시돼 있다 (`docs/kb/ORCHESTRA_STORAGE_DECISION.md:38-39`, `docs/kb/ORCHESTRA_STORAGE_DECISION.md:46`).

| 활성 리스 | 변경 전 p50 / p95 | 변경 후 p50 / p95 | 완료한 신호 경로 정규화 횟수 |
|---:|---:|---:|---:|
| 0 | 0.352 / 0.425 | 0.353 / 0.486 | 0 → 0 |
| 1 | 0.892 / 1.084 | 0.883 / 1.144 | 2,304 → 2,304 |
| 32 | 18.260 / **24.580** | 3.136 / **4.578** | **73,728 → 2,304** |

표와 “32개 리스에서 p95 약 81% 감소, 0/1개에서는 개선 없음” 해석은 `docs/kb/ORCHESTRA_STORAGE_DECISION.md:40-46`에 있다. 포트폴리오 인덱스도 같은 수치를 E18로 고정한다 (`docs/portfolio/EVIDENCE_INDEX.ko.md:26`).

**정확한 커밋 SHA와 역할**

| 역할 | 전체 커밋 SHA | 비고 |
|---|---|---|
| 방법 정책 파일의 wave-5 게시 커밋 | `1385d20fe4050da703e455cd8b6dc5cbbe7444cb` | E18의 policy 참조. “최적화를 처음 작성한 커밋”이라고 단정하지 않는다. |
| ADR/측정 문서의 wave-5 게시 커밋 | `550d71f00d5fd136b83418dd791b32b183a119bf` | `docs/kb/ORCHESTRA_STORAGE_DECISION.md` 경로 커밋. |
| 현행 보드 구현·보드 테스트 경로의 wave-5 게시 커밋 | `3befedc3b00b0b0915ade978fe55dab2c902111e` | `scripts/orchestra_board.py`, `scripts/test_orchestra_board.py`의 최신 경로 커밋으로 read-only `git log`에서 확인. |
| 공개 소스 고정 스냅샷 | `1dc7f554accc275affe8a57f676e832f5fb0a7eb` | 포트폴리오 공개 링크 고정 커밋 (`docs/portfolio/EVIDENCE_INDEX.ko.md:3`). |

---

## 3. G2/MRBD 응답·시각 예산

### 3.1 Even Realities G2 — 8초 컷, 120–250자 권장, 0 URL

**계약 값**

- Even 앱이 10초 내 완결 응답을 받지 못하면 “서버 응답없음”/슬립으로 꺼지므로, 서버는 **P95 < 8s**, 권장 **5–6s Fast Path**, **7초 경과 시 핵심 요약 폴백**을 요구한다 (`docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md:8-15`).
- SSE 스트리밍이 아니라 완결된 단일 JSON(`choices[0].message.content`)이 필요하다 (`docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md:16-18`).
- 링크 클릭이 불가하므로 **0 URL**, 표/복잡한 HTML/이모지 금지, 순수 텍스트 줄바꿈만 사용한다 (`docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md:27-30`).
- 권장 길이는 **120–250자, 3–5줄, 두괄식**이다. 서버 계약 상한 **600자/10줄**과 혼동하지 않는다 (`docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md:31-33`).
- 2026-12-09 정정: Even G2 물리 MicroLED는 **640×350**, Even Hub SDK 표준 캔버스는 **576×288**이다. 본문의 `640×200`는 G1 레거시 해상도다 (`docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md:46-49`).

**현행 코드 앵커**

- `FastPathRouter`는 `totalBudget`이 없거나 0/음수이면 **8초**를 기본 총예산으로 사용한다 (`main/java/com/example/lms/g2/fast/FastPathRouter.java:63-65`).
- `LocalModelClient`는 budget이 없거나 0/음수이면 **1,500ms**를 기본 생성 예산으로 사용한다 (`main/java/com/example/lms/g2/fast/LocalModelClient.java:148-153`).
- `EvenG2SurfaceAdapter`의 현재 프로필은 `/api/chat/sync`, `supportsStreaming=false`, `allowUrls=false`, **250자/10줄**, capability `zero-url`이다 (`main/java/com/example/lms/device/EvenG2SurfaceAdapter.java:13-28`; 필드 순서는 `DeviceSurfaceProfile.java:13-28`).
- `DeviceSurfaceSupport`는 G2에 대해 citation formatter를 적용하고 URL 제거·줄/문자 클램프를 수행한다 (`main/java/com/example/lms/device/DeviceSurfaceSupport.java:61-79`).

**검증 표본·조건**

- 공개 Git blob만 임시 경로에 배치해 `test_fast_router_dispatch_budget.py` **7/7**, `test_agent_method_costs.py` **4/4**, exit 0. 환경은 JDK 17.0.13/Python 3.11.15였다 (`docs/portfolio/EVIDENCE_INDEX.ko.md:38`).
- 7개 fixture는 `expired-probe`, `healthy`, `unavailable`, `disabled`, `blank`, `zero-stage`, `negative-stage`다 (`scripts/test_fast_router_dispatch_budget.py:148-167`). fixture assertion에서 healthy local slice는 양수이고 **100ms 이하**, fallback allowance는 양수이고 **200ms 이하**로 제한한다 (`scripts/test_fast_router_dispatch_budget.py:90-103`). 이 수치는 production 기본값이 아니라 격리 fixture의 상한 검사다.

### 3.2 Meta Ray-Ban Display(MRBD) — 600×600 게이트, 280자/8줄, 0 URL

**계약 값**

- MRBD 대상 화면은 **Ray-Ban Meta Display 600×600**이며, visual gate는 49개 경우와 내용 판정을 사용한다 (`docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md:4-5`).
- `main/resources/static/assets/display/meta/**`, display 입력/포커스/원격 스크립트, 렌즈 줄/폰트 예산 상수를 바꾸면 전후 게이트와 스크린샷 확인이 필요하다 (`docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md:11-15`).
- 완료 증거는 artifact 경로, before→after verdict counts, 대표 PNG다. HIGH가 남으면 DONE이 아니다 (`docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md:14`, `docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md:26-28`).
- `lens_visual_check`는 최악 조합 11개를 600×600에서 확인하고 PASS 사다리를 정의한다 (`docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md:11-18`, `docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md:21-28`).

**현행 코드 앵커**

- `MetaRaybanDisplaySurfaceAdapter`의 프로필은 `Meta Ray-Ban Display (600x600 HUD)`, `/api/display/conversate`, `supportsStreaming=false`, `allowUrls=false`, **280자/8줄**, capability `hud-600x600`·`zero-url`이다 (`main/java/com/example/lms/device/MetaRaybanDisplaySurfaceAdapter.java:9-28`; 필드 순서는 `DeviceSurfaceProfile.java:13-28`).

**초기 측정 표본·조건**

2026-10-18 15:00 KST, PC Chrome headless, Malgun Gothic 조건의 첫 측정은 before **24/49 FAIL**, 현재 트리 **18/49 FAIL**, `FITCAPTION_PAD.patch` 적용 트리 **3/49 FAIL**였다 (`docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md:34-40`). 이 값은 현재 성능 보증이 아니라 게이트가 생긴 이유를 보여주는 과거 표본이다.

**정확한 커밋 SHA와 역할**

| 역할 | 전체 커밋 SHA |
|---|---|
| 공개 포트폴리오 고정 스냅샷(대부분의 공개 소스 링크) | `1dc7f554accc275affe8a57f676e832f5fb0a7eb` |
| 기준 HEAD·MRBD adapter/support 현행 mixed-core 커밋 | `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` |
| G2 timeout guard 문서 wave-5 게시 커밋 | `59356e0868de975c4affc4977e87542f9e8f0049` |
| MRBD/LENS visual-gate 문서 자동 올리기 커밋 | `0830b431f5812ded920d65e7a5ccaa8e2940f965` |
| G2 fast router/local client wave-4 게시 커밋 | `6ed7dea425968694186c5652ae06ca626d539e40` |
| G2/MRBD surface adapter wave-4 게시 커밋 | `159c7bf15c55eb08f89da656726f69cb71c4a409` |
| G2 fast-router fixture wave-5 게시 커밋 | `76a1d63da94e09020aa765d9baa8815f0d568505` |

---

## 4. wave14–36 테스트 가속 복원

아래 3건은 모두 **테스트 파일 한 개만** 바꾼 커밋이다. 수치는 과거 동일 머신/동일 스위트의 역사적 영수증이며, 현재 머신에서 재측정한 값이 아니다.

| wave | 전체 커밋 SHA | canonical 수치 | 표본·조건 | 범위·메커니즘 |
|---|---|---|---|---|
| wave29 | `d8c566d998facf6e618a3c3948dbe58427d045ec` | `test_agent_change_plane` **77s → 20s** | 커밋 본문 검증: `python -B scripts/test_agent_change_plane.py` → **Ran 13 OK in 20.1s**; digest는 staged **13/13 pass, 77.28s → 20.37s wall**를 기록 (`data/agent-digest/20261025/devin_wave29-change-plane-pwsh-host-speed-261026.md:6-8`) | `scripts/test_agent_change_plane.py` 한 파일, test-only, assert 불변. wave19 persistent pwsh host 재사용. `git show --stat`은 1 file changed, 146 insertions를 확인. |
| wave34 | `199be63881005559e1cb7b0968d22528d19b472d` | `test_git_ship_easy` **69s → 34s** | **56 passed + 7 subtests** 유지. digest는 before 로그 `69.00s`와 기대값 `~34s`(machine noise ±2s, 당시 실행 **33.85s**)을 기록 (`data/agent-digest/20261025/devin_wave34-git-ship-easy-speed-diag-261026.md:6-8`) | `scripts/test_git_ship_easy.py` 한 파일, test-only. direct `git.exe`, persistent `cat-file --batch`, read-verb memoization은 write verb에서 flush, shared seed template. `git show --stat`은 1 file changed를 확인. |
| wave35 | `c0e11b6b6afa04ce832498d2948362ea9a9a8214` | `test_git_ship_release_main` **51s → 30s** | **23 passed** 유지. 커밋 본문은 Grok 재실행 `23 passed in 29.93s`, Devin 측정 **50.94s → 29.94s**를 기록; digest도 `23 passed in 29.94s`를 보존 (`data/agent-digest/20261025/devin_wave35-git-ship-release-main-speed-261026.md:6-8`) | `scripts/test_git_ship_release_main.py` 한 파일, test-only, assert/테스트 수 불변. wave34 helper 재사용, in-proc lease probe, cat-file pipe. fault injection은 1 assert를 FAILED로 만들어 GREEN이 vacuous가 아님을 확인. |

**인접 wave33 주의:** `46c6ed8ed5f298730899079465462e344eec16db`는 `test_script_standards` **77s→62s**를 주장하는 test-only 커밋이다. 그러나 wave33 digest lane은 verdict **PARTIAL**, 측정 `12 passed in 82.56s`, `<=50s` 목표 미달을 보존한다 (`data/agent-digest/20261026/devin_wave33-script-standards-diag-memoizer-261026.md:2-8`). 따라서 canonical 3종과 같은 강도의 완료 사례로 섞지 않고, 커밋 본문의 후속 검증과 digest의 PARTIAL 경계를 함께 인용해야 한다.

---

## 5. 재사용/금지 판정

- **즉시 재사용:** 정적 JSON 카탈로그 선택 조회(콜드 Git subprocess 0회), G2/MRBD 표면별 예산 분리, Orchestra 보드 정규화 캐시 사고방식, 테스트의 persistent host/memoization/template reuse 패턴.
- **조건부 재사용:** wave 타이밍 수치는 동일 머신·동일 스위트라는 과거 조건에서만 비교한다. 현재 성능 주장 시 같은 조건에서 재측정한다.
- **금지/배제:** 실시간 요청마다 uncached cold Git subprocess scan을 실행하는 경로. 품질 개선(10/12→12/12)이 있어도 평균 지연 38배 반례가 더 크다.
- **측정 공백:** 현재 live `/chat`의 첫 토큰/완료 지연, 실제 Even G2 하드웨어 end-to-end 지연, 실제 MRBD 안경 하드웨어 렌더링 지연은 이 문서에서 측정하지 않았다(`NOT_RUN`). 이 문서는 과거 정량 근거와 코드/규칙 예산의 복원이다.

## 6. 이 run에서 사용한 read-only 확인

- `python -B scripts\codex_git_inspect.py head-rev` → exit 0, 출력 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`.
- `git show -s --format='%H %ci %s' <short-sha>` → exit 0. 위 표의 short SHA를 전체 SHA로 확인했다(읽기 전용).
- `git show --stat --no-renames <wave-sha>` → exit 0. wave29/34/35가 각각 테스트 파일 한 개만 변경했음을 확인했다(읽기 전용).
- `python -B scripts\dev_knowledge_catalog.py validate --json` → exit 0. `entryCount=38`, `secretHits=0`을 확인했다.
- 테스트/Gradle/브라우저/외부 API 재실행: **NOT_RUN** — 역사적 문서 복원 범위이며 현재 성능 측정 지시가 없다.
