---
title: restart BAT → 적용 시점 체인 (compile → bootRun JVM → 첫 HTTP 200)
verified_at: 2026-11-05
review_by: 2027-02-03
importance: medium
triggers: [restart timing, Start-RAG.bat, ForceRestart-RAG.bat, DevWatch, dev_reload_watch, bootRun, 적용 시점, 반영 안 됨, stale classes, 18180 restart]
sources:
  - url: Start-RAG.bat
    note: line 40/42 → start_rag_stack.ps1 -MetaDisplay -ForceRestart -DevWatch [-OpenBrowser] -Preload -NoGpu (본문 확인 2026-11-05)
  - url: ForceRestart-RAG.bat
    note: stop_rag_stack.ps1 → 18180 release poll(≤5s) → start_rag_stack -MetaDisplay -ForceRestart -DevWatch; 브라우저·Preload 없음 (본문 확인 2026-11-05)
  - url: scripts/start_rag_stack.ps1
    note: stage 시퀀스 + phaseTimings 를 run별 result.json에 기록 (본문 확인 2026-11-05)
  - url: scripts/chat_ui_vibe_listener.ps1
    note: lane Gradle verify → gradlew bootRun → HTTP probe → listener result.json (본문 확인 2026-11-05)
  - url: scripts/dev_reload_watch.ps1
    note: FileSystemWatcher debounce 2.5s / restart cooldown 45s / tiered reload (본문 확인 2026-11-05)
  - url: var/rag-launcher/20261104-171809-1da08620/result.json
    note: 실측 phaseTimings (caller=devin, 2026-11-04 17:18:09→17:21:30 KST) — T1 실측
  - url: var/dev-reload/dev-reload.log
    note: 실측 DevWatch 사이클 2026-10-21 (edit→socket ready ≈ 2m09–2m12s, 2건) — T1 실측
---

# restart BAT → apply timing (2026-11-05)

## 한 줄 결론

Java/yml 변경은 **저장 순간이 아니라 "새 Gradle compile → 새 bootRun JVM → 첫 HTTP 200"까지** 가야 라이브다.
DevWatch 경로는 실측 **≈2분10초**, 수동 Start-RAG/ForceRestart 경로는 실측 **≈3분20초**(준비→READY).
실행 중 JVM은 옛 classpath를 유지한다 — "port up/HTTP 200"만으로 새 코드라고 주장 금지.

## 경로 A — 수동 BAT (Start-RAG.bat / ForceRestart-RAG.bat)

| # | 단계 | 근거 (file:line) | 실측(2026-11-04 run) |
|---|------|------------------|----------------------|
| 1 | BAT → `start_rag_stack.ps1 -MetaDisplay -ForceRestart -DevWatch` | Start-RAG.bat:40,42 / ForceRestart-RAG.bat:45 | t=0 (runId 20261104-171809) |
| 1a | (ForceRestart만) stop_rag_stack.ps1 + 18180 release poll ≤5s | ForceRestart-RAG.bat:34,43 | Start-RAG 경로에선 launcher가 stop을 내부 처리 |
| 2 | PREFLIGHT: mutex·소유권·stale-owner reap | start_rag_stack.ps1:599, 228-281 | 몇 초 |
| 3 | SPRING PREPARE: 격리 Gradle 검증 `checkLangchain4jVersionPurity checkSourceSetHygiene compileJava processResources` (전용 outdir+project-cache, fingerprint 불변 검사) | start_rag_stack.ps1:601-615, 561-565 | **65.2s** |
| 4 | SPRING RESTART: 기존 소유 runtime stop + 포트 해제 대기 | start_rag_stack.ps1:615-633 (`Stop-RagSpringForRestart`) | **24.5s** |
| 5 | OLLAMA CHECK/START (NoGpu면 SKIP), PRELOAD(Start-RAG만, 백그라운드) | start_rag_stack.ps1:638-664 | reuse 시 ~1s |
| 6 | SPRING START: listener `chat_ui_vibe_listener.ps1` — lane 검증 빌드 28.4s → `gradlew bootRun`+HTTP probe 35.5s → provenance 1.5s | start_rag_stack.ps1:670,418-463; listener:161-184,207-232 | **≈65s** (3 phase 합) |
| 7 | RAG CHECK = 첫 확정 200: `GET /chat-ui` 200+`chat.js`, `GET /assets/display/index.html`, `POST /api/assist/display/bootstrap`→400, `GET /chat` 200 | start_rag_stack.ps1:672-679, `Test-RagWeb` 97-116 | 0.2s |
| 8 | HTTPS helper(선택·fail-soft) → DEV-RELOAD STARTED → READY + `result.json`/`LATEST.json` + mutex 해제 + 브라우저 | start_rag_stack.ps1:722-780, 846-865, 1258-1316 | 수 초 |

- 실측 총계: **17:18:09 → 17:21:30 KST ≈ 3분21초** (`var\rag-launcher\20261104-171809-1da08620\result.json`).
- `timingScope="launcher-phases-only; listener-phases-separate; do-not-sum-overlapping-spans"` — phase 시각은 겹침 주의.
- TimeoutSeconds 기본 600 (최대 1800): start_rag_stack.ps1:6. listener HTTP probe는 200–499 어떤 응답이든 "alive"로 간주(listener:216) — 정식 준비 판정은 단계 7.

## 경로 B — DevWatch 자동 (Start-RAG -DevWatch로 armed 시)

| # | 단계 | 근거 (file:line) | 실측(2026-10-21 로그) |
|---|------|------------------|----------------------|
| 1 | FileSystemWatcher on `main/java`, `main/resources`, `app/src/main/java_clean`, `app/src/main/resources` | dev_reload_watch.ps1:280-285 | — |
| 2 | 마지막 이벤트 후 **debounce 2.5s** idle → 배치 | dev_reload_watch.ps1:6, 328-335 | 2.5s |
| 3 | tier 분류: java/yml/properties/기타→SPRING, `main\resources\static` 아래 정적파일만→STATIC | dev_reload_watch.ps1:55-71 | — |
| 4a | STATIC: served lane `build\desktop-meta-display\resources\main\static`으로 복사만 — **Spring 재시작 없음**, 클라이언트 다음 poll/refresh 시 반영 | dev_reload_watch.ps1:96-117, 210-214 | 복사 ~1-2s (15:11:05→06) |
| 4b | SPRING: cooldown 45s 체크 → live-test-window/wear 보호 체크 → `gradlew :compileJava :processResources` → `start_rag_stack -ForceRestart` → socket-ready poll(2s×90=최대180s) | dev_reload_watch.ps1:216-244, 119-133, 175-193 | compile ≈14s, restart ≈114-117s |
| 5 | `[DEV-RELOAD] socket ready → client reconnected` = 반영 완료 시점 | dev_reload_watch.ps1:247 | 편집→ready **2m09s/2m12s** |

## 변경 종류별 "언제 반영되나" 요약

| 변경 종류 | 경로 | 반영 시점 |
|-----------|------|-----------|
| static assets(js/css/html) | DevWatch STATIC | ~3-5s (debounce+복사) + 클라이언트 poll/refresh |
| Java / yml / properties | DevWatch SPRING | ≈2분10초 (실측) — compile+재시작+socket ready |
| Java / yml / properties | 수동 BAT | BAT 시작 → READY ≈3분20초 (실측, 준비65s+stop24s+listen65s+check) |
| 무엇이든 | DevWatch 미기동 | **자동 반영 없음** — 수동 BAT 필요 |

## "소스 수정 후 반영 안 됨" 흔한 원인 5가지

1. **옛 JVM 그대로** — Spring은 구동 중 classpath를 유지한다. 재기동 없이 저장만 하면 구바이트코드가 계속 서빙. `-CheckOnly`/포트 up은 새 코드 증거가 아니다 (dev-reload SKILL Don'ts).
2. **DevWatch 미기동** — `-DevWatch` 없이 띄웠거나 watcher stop(`var\dev-reload\watch.state.json` status). 현재 checkout은 2026-10-21 이후 `status:"stopped"` — 이 상태면 Java 편집은 수동 재시작 전까지 미반영.
3. **재시작 지연/스킵** — `launcher-already-running`(dev-reload.log 18:00:58 등 4건), `live-test-window-active`, `wear-protected-skip`, `cooldown skip (45s)`, fail streak≥3 → 5분 pause. 로그에 `deferred`/`FAILED`가 보이면 아직 옛 코드.
4. **컴파일 실패** — `compile-failed`/`verification-failed`면 새 클래스가 없어 재기동해도 옛 것. `var\dev-reload\last-compile.err.log`, run dir의 `chat-ui-vibe-verification.err.log` 확인.
5. **소유권/권한 거부** — 승격된 18180 java는 Medium-IL 호출자가 못 멈춤 → REFUSED exit 13 (`docs\kb\restartlim-20261104.md`); `ownership-unproven`/`identity-unproven` SKIP도 옛 JVM 유지.
   (부가) **served lane 불일치 / 감시 밖 경로** — static만 옛 복사본이면 `served_asset_check.py`로 served sha≠disk sha; `build\`,`var\`,`.git`,`*.bak-*`,`*.class/jar` 경로는 watcher ignore(dev_reload_watch.ps1:46-53).

## 증명(verification) 게이트

- 반영 주장 전: `var\dev-reload\watch.state.json`/`last-restart.out.log`가 편집보다 새 것 + `Verify-RAG.bat` exit 0 `freshness=current` + static은 `served_asset_check.py`로 served sha=disk sha.
- HTTP 200만으로 "새 코드 라이브" 판정 금지 — 옛 JVM도 200을 준다 (runtime-gates-and-decision-table.md §Runtime-reloaded check).