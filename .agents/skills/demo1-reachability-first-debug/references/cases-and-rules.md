# demo1-reachability-first-debug — cases-and-rules

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01.

## 사례: Nova Focus 무응답 (2026-10-09)
- 18:41~18:46 실패 5건, 25~111ms, 모델 시도 0, provider_not_configured/ModelSelectionException → ChatWorkflow 이전(admission).
- writer: `display-focus-controls.js` 당시 `:146` 루나 프리셋 순서 `[/openai-economy/i,/luna/i]` + `:137` presetModel 두 번째 find가
  `selectable` 무시 → 루나 탭이 꺼진 `llmrouter.openai-economy`를 저장 프로필(FIXED, API_ONLY, fallback OFF)에 저장.
  (줄 번호는 수정 전 기준. 이후 codex-focus-luna-admission 세션이 고침.)
- 헛수정: `ChatWorkflow.java:3183`(테스트 114/115 green, 경로 미도달: R1·R4) → `application-meta-display.yml:155` AUTO 기본값
  (저장 프로필 FIXED라 무시: R2) → route allowlist 토글 후 19:09 되돌림(서버는 19:03:58 이후 재기동 없음: R5)
  → 프로필만 수정 제안(다음 루나 탭에 재발: R3). 2회째에 멈추고 CHALLENGE 냈어야 함(R6).


## Effective model resolver (add-only, Grok Bot 2026-10-09)

When the symptom is model / settings / "no answer" / "답을 만들지 못했어요" / provider_not_configured / ModelSelectionException, run this BEFORE picking any file to edit:

```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src ; $env:PYTHONIOENCODING='utf-8'
python -B scripts\model_default_probe.py --focus --json-out var\effective-model.json
# same logic outside the repo: python -B C:\Users\nninn\grokbot-tools\served_asset_check.py --resolve
```

It joins saved profile (scripts\db_agent.py SELECT on nova_focus_profile) + /api/chat/models selectable + recent focus_terminal events + dev-reload last Spring restart vs source mtimes + luna preset order. Read-only, owner shown only as 12-hex hash.

Act on `verdicts[0]`:
- MODEL_NOT_SELECTABLE: saved FIXED model cannot run. Fix the WRITER (preset picks selectable only, settings save rejects non-selectable). Do not edit AUTO defaults, do not add paid routes to the allowlist to hide it.
- STALE_RUNTIME: a watched file changed after the last Spring restart, or the served asset differs. Reload (demo1-dev-reload) and re-run before any live test or conclusion.
- PRESET_WRITER_RISK: display-focus-controls.js preset list hits a non-selectable id before luna. The button will re-write the bad value.
- PROFILE_UNREAD: read the profile first; never assume defaults reach the user.
- DEFAULT_SHADOWED_BY_PROFILE: owner is FIXED; default/yml changes cannot reach this owner.
- OK: selection is reachable; look downstream (ChatWorkflow, provider).

Re-run after every fix and paste `verdicts` into EVIDENCE.md. Unit tests GREEN is not proof until --focus no longer shows the verdict you were fixing.


## Nova ready gate · 재시작 알림 · 완료 판정 (add-only, Grok Bot 2026-10-09 grokbot3)

오늘 반복된 실패: health UP·일반 채팅 성공만 보고 "테스트해도 됩니다"라고 말했는데 노바 경로는
provider_not_configured로 막혀 있었다(저장 FIXED 프로필이 비활성 모델, AUTO 기본 `llmrouter.gemini-pro` 거부).
17:21:35 패치는 사용자의 "재시작 전에 알려줘"보다 먼저 DevWatch 재시작을 일으켰다. 107 통과 / 7 미실행을 거의 완료로 봤다.
18:38·18:40 사용자의 이중 실행(`launcher-already-running`)은 Codex의 18:36:57 dev 재기동이 아직 기동 중(18:41:06 ready)이라
생긴 것인데, 아무도 "지금 서버가 어떤 상태인지"를 몰랐다(창 문구 "wear runtime stays up"은 실제로 dev였다).

```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src ; $env:PYTHONIOENCODING='utf-8'
python -B scripts\model_default_probe.py --ready              # 한 줄 판정 + 사용자용 한국어 한 줄
python -B scripts\model_default_probe.py --ready --json --json-out var\nova-ready.json
python -B scripts\model_default_probe.py --restarts-since 17:00   # 또는 30m / "2026-10-09 17:00"
```
읽기 전용(모델 호출·쓰기·재시작 없음). 판정 우선순위:
`RUNTIME_DOWN > LAUNCHER_BUSY > RUNTIME_RECORD_STALE > STALE_RUNTIME > FOCUS_MODEL_BLOCKED > FOCUS_LAST_FAILED > FOCUS_MODEL_UNVERIFIED > NOT_PROVEN_FOCUS > READY`.
- 노바 증거의 owner = 저장 프로필 중 settingsVersion이 가장 큰 owner(사용자 기기). Codex/프로브 owner의 성공은
  `otherOwnersSuccessSinceRestart`로만 따로 센다(사용자 증거 아님). 다른 owner를 보려면 `--owner-hash <12hex>`.
- 런처 락은 이름 있는 커널 뮤텍스 `Local\AWX-RAG-<sha256(소문자 루트)[:20]>` (`scripts\start_rag_stack.ps1:899,912-917,1077`).
  뮤텍스는 프로세스가 끝나면 풀리지만 **살아 있는 좀비 래퍼**는 예외다: 2026-10-12에 `Invoke-RagHttpsStart`의
  파이프를 상속받은 `caddy.exe`(PID 63632) 때문에 listener-ready 후 래퍼(PID 16560)가 5.5시간 멈춘 채 뮤텍스를 점유했다.
  이후 런처는 result.json 기록 직후 조기 해제하고(`:1027`), 진입 시 `Clear-StaleRagLauncher`(`:912-917`)가
  좀비를 자동 수거한다. 오래될 수 있는 것은 기록(`var\rag-launcher\LATEST.json`, `spring-owned.json`) →
  `RUNTIME_RECORD_STALE`. 뮤텍스가 잡혀 있으면 = 다른 실행기가 지금 (재)기동 중이거나 좀비 → `LAUNCHER_BUSY`;
  `--ready`의 `runtime.staleLauncherWrapper`=true(mutexHeld + health UP + 최신 listener 결과 `listener-ready` +
  launcher.log 60초 무갱신)가 좀비 판정이다.
- 마지막 재시작 = DevWatch `] Spring restart` 줄(정적 파일의 `no Spring restart` 줄은 제외)과 런처 run(`result.json` ready, springReused=false) 중 최신.
  (런처 재기동은 dev-reload.log에 안 남는다. 이전 `--focus`가 이 때문에 STALE_RUNTIME을 잘못 낼 수 있었고 함께 고쳤다.)
- static(`main/resources/static/**`) 변경은 재시작 시각이 아니라 서빙본 sha = 디스크 sha로 판정.

R7. "테스트해도 됩니다 / 서버 준비됐어요"는 `--ready` = `READY`일 때만
- `NOT_PROVEN_FOCUS`면 "서버·모델 경로는 OK, 노바 실제 답변은 아직 미확인 — 첫 질문 결과로 확인"이라고 말한다.
- 그 외 판정이면 출력된 `한 줄:` 문구를 그대로 쓰고 테스트를 권하지 않는다.
- 일반 채팅 성공 ≠ 노바 성공(R11). health UP, `Status-RAG.bat`, 포트 열림, BAT exit 0도 증거가 아니다
  (`docs\agents-rules\DEMO1-SERVER-LIFECYCLE-VERIFY.md`).

R8. 사용자가 "재시작 전에 알려줘"라고 했으면
- `main/java`, `main/resources`, `app/src/main/**` 아래 저장은 곧 DevWatch 재시작이다(static은 재시작 없음).
  저장 **전에** "지금 적용합니다, 서버가 약 1~5분 재시작됩니다"를 먼저 알린다. 별도 작업 공간(worktree/patch 파일)에서 준비하고,
  알림 후에 watched 경로로 옮긴다.
- 적용 후 `--restarts-since <알림 시각>`으로 "재시작 감지 HH:MM"을 보고하고, `--ready`가 READY(또는 NOT_PROVEN_FOCUS 문구)일 때 다시 알린다.
- 예상 못 한 재시작 감지: 사용자 테스트 중에는 매 보고 전에 `--restarts-since <테스트 시작 시각>`를 돌려 새 줄이 있으면 즉시 알린다.

R9. 테스트 실행 목록에서 빠진 테스트 = NOT_DONE
- "107 passed"여도 대상 목록 대비 미실행·skip·필터 누락이 1개라도 있으면 상태는 `NOT_DONE (n missing: <이름>)`.
  누락 이유를 찾아 실행하거나, 실행 불가 사유를 적기 전에는 완료·준비 문구 금지.

R10. `[PREFLIGHT] FAILED reason=launcher-already-running`을 보면
- 실행 거부일 뿐 서버를 건드리지 않았다(JVM 그대로). 다시 실행하거나 ForceRestart 하지 않는다.
- 바로 `--ready`를 돌려 사용자에게: "새로 뜬 창은 닫으세요. 서버는 <판정 한 줄>"로 답한다.
  `LAUNCHER_BUSY`면 기다리라고, `RUNTIME_UP` 계열이면 이미 켜져 있다고, role이 dev인지 wear인지도 말한다
  (Start-Meta-Display 창의 "wear runtime stays up"은 실패 때도 고정 출력되는 문구다).
- `LAUNCHER_BUSY` + `runtime.staleLauncherWrapper`=true는 대기가 아니라 좀비다: 끝난 기동의 래퍼가 뮤텍스를
  잡은 채 멈춰 있다(실행 중 런처는 launcher.log를 ~10초마다 갱신 → `listener-ready` 후 60초 무갱신 또는
  무기록 180초 무갱신 = 좀비). 2026-10-12부터 새 런처가 `Clear-StaleRagLauncher`로 자동 수거하므로 남은 실행기
  창을 닫고 Start-RAG를 한 번만 다시 실행한다(반복 실행 금지). HOLD하지 않는다.
- `--ready`의 `leftoverLauncherWindows`(pause에 멈춘 Start-*.bat 창)는 서버와 무관하니 닫아도 된다고 안내만 한다(직접 종료하지 않음).
- `reason=live-test-window-active`도 같은 거부 계열이다 — 사용자 라이브 테스트 마커(`var/live-test/active.json`)가 active인 동안 런처·DevWatch가 보류한다. 재기동 우회 금지, `--ready`로 판정만. SSOT `$demo1-live-test-window`.

R11. 일반 채팅 OK ≠ 노바 OK
- 노바(Focus)는 저장 프로필 → admission → 모델 선택 경로가 따로 있다. `/chat` 성공, `/api/chat/models` 200,
  특정 모델 지정 검사 성공은 노바 증거가 아니다. 증거는 재시작 이후 `logs\debug-events.ndjson`의
  `focus_terminal outcome=success`(가능하면 같은 activation의 `focus_first_visible`/`focus_presentation_done`).

R12. 노바 기본 모델: 빠른 것 먼저(AUTO), 저장 FIXED가 가린다
- 사용자 선호: AUTO 기본 = Gemini Flash-Lite 먼저, 그다음 Codex 5.6 Luna(`chatgpt-oauth:gpt-5.6-luna`). 비싼/비활성 API 경로를 기본으로 두지 않는다.
- 저장 프로필이 FIXED면 AUTO·yml 기본값 변경은 그 사용자에게 닿지 않는다(R2, `DEFAULT_SHADOWED_BY_PROFILE`).
  기본값을 바꿨다면 보고에 "FIXED 사용자는 영향 없음"을 쓰고, `--focus`로 실제 유효 모델을 확인한다.

남은 미검증(2026-10-09 20:3x 기준): 실제 안경 화면 표시·새 Focus 이벤트(하드웨어 렌더 관측 없음),
디스크 로그 상한(아래 "로그 저장량") — 해결로 보고하지 말 것.


### 로그 저장량 (읽기 전용 확인 결과, 설정 변경 안 함)
- `logs\debug-events.ndjson`: `main\resources\logback-spring.xml:20-29` RollingFileAppender, 일별, `maxHistory=7`, `totalSizeCap` 없음.
  `logs\trace.ndjson`도 같음(`:32-41`). `logging.file.total-size-cap=100MB`(`application.properties:244`)는 Spring 기본 파일 로그용이라 이 둘에 적용 안 됨.
- `var\abnadon\debug\<yyyy-MM-dd>.ndjson`: `DebugEventStore.mirrorNdjson`(`DebugEventStore.java:541-560`), 키 `abandonware.debug.ndjson-dir`
  (`application.yml:475`, env `ABNADON_DEBUG_DIR`). 보존/상한 설정 없음(09-21부터 누적).
- 가장 큰 것: `var\rag-launcher\` 실행마다 폴더(listener out.log 최대 50MB), 상한 없음. 정리는 기존
  `scripts\agent_archive.py scan → prune`(계획만) → `copy_residue_cleanup` apply 경로를 쓰고, 새 정리 도구를 만들지 않는다.


## 2026-10-11 Codex 헤맨 것 규칙 (S4~S8)

증거 한 곳: `data/agent-handoff/devin-codex-stumble-skills-20261011/EVIDENCE.md`. 컴파일 실패/적용 창 규칙(S2/S3)은 `$demo1-dev-reload`, 준비 패치 외부 변경 검사(S1)는 `scripts/patch_rebase_check.py` + `$demo1-lease-conflict-autoflow` Do#9.

R13. 공유 상태를 건드리는 테스트는 리셋하고 순서 바꿔 2회 돌린다
- Nova/ASR/세션 싱글턴·저장 프로필을 건드리는 테스트는 `@AfterEach`(또는 finally 복원)로 상태를 되돌린다.
  같은 소스 바인딩인데 실행마다 결과가 다르면(2026-10-10 `exitWordSurvivesSaveReopen…` expected:`finish` but was:`클린`,
  `java-green-5-http-history-red-summary.json`) 코드 결함이 아니라 상태 오염 의심이 먼저다.

R14. 오류를 세기 전에 세션으로 거른다 — 못 거른 수치는 `global=` 표시
- 전역 로그 건수만으로는 사용자 세션 오류인지 알 수 없다(`ownerHash:null, scopeStatus:UNBOUND_GLOBAL_LOG`,
  `test-window-symptoms.jsonl`). 건수 보고 전에 session/activation/owner로 거르고, 전역 수치는 따로 표시한다.

R15. ASR·수음 경로에 잠금을 추가하면 잠금 순서를 적는다
- 관측된 교착 순서: Session 모니터 → Transport 모니터 → Capture 모니터
  (`fold-mic-deadlock-161932-stack.txt`: `captureFailed:206→DeepgramAsrTransport.close:143` vs `transcript:86→Capture.transcript:195`).
- 새 잠금·콜백 추가 시: 콜백과 정리(close/terminate)는 모니터 밖에서 실행하고, capture-ready는 타임아웃으로 점검한다.

R16. 설정은 null(문서화된 기본값)과 명시적 false를 구분한다
- `NovaFocusSettings.lunaEnabledOrDefault` = `Boolean.TRUE.equals(lunaEnabled)` → 미지정 null은 OFF로 읽힌다.
  "설정한 적 없는데 꺼져 있다"면 저장 형식·마이그레이션을 의심하고, 옛 JSON(필드 없음) 왕복 테스트를 먼저 본다
  (`NovaFocusLunaTeleprompterTest.defaultsOffAndLegacyJsonStaysOff`).

R17. 늦게 오는 비동기 결과는 capture/turn 토큰 없이 버린다
- 같은 assistId 안에서 이전 수음의 늦은 finish/전사가 새 자막을 덮으면 안 된다. 의심 증상이면
  epoch/binding 재검증 존재를 본다(`ConversateSessionService.java:484-497`, late-finish RED 픽스처).
  오래된 결과의 403/404 거절은 결함이 아니라 정상 fence다.
