---
title: Devin 디스패치 사실 정리 — devin_dispatch.ps1 계약, 큐·스코프·판정 규칙, Devin CLI/Desktop 최신 문서
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [devin-dispatch, devin_dispatch, devin_dispatch.ps1, PASTE_DEVIN, 디스패치, dispatcher, QUEUED, allowed files, Devin CLI, devin.exe, GROK_DOT_CHANNEL, swe-2-max, dispatch.config.json, DevinDispatchWatch, 브리프, brief lint, devin_brief_lint]
sources:
  - url: https://docs.devin.ai/cli
    note: Devin CLI Quickstart — 설치(curl/brew/Windows setup.ps1/Devin Desktop 번들), devin -p one-shot (게시일 미표기, 접근 2026-11-03, T1)
  - url: https://docs.devin.ai/cli/reference/commands
    note: Commands & Flags 레퍼런스 — --model/--permission-mode/-p/--prompt-file/--export/--respect-workspace-trust 등 (게시일 미표기, 접근 2026-11-03, T1)
  - url: https://docs.devin.ai/cli/essential-commands
    note: permission 모드 5종(normal/accept-edits/smart/bypass/autonomous) + agent-mode 3종(normal/plan/ask) (게시일 미표기, 접근 2026-11-03, T1)
  - url: https://docs.devin.ai/cli/changelog/stable
    note: Stable 채널 changelog — 최신 v3000.11.228 (2026-10-26), v3000.11.205 (2026-10-22), v3000.11.92 (2026-10-14) (본문+로컬 번들본 확인 2026-11-03, T1)
  - url: https://github.com/CognitionAI/devin-cli/releases
    note: GitHub 릴리스 — 최신 3000.11.234 (2026-10-30), 3000.11.228 (2026-10-27) 등 주 단위 (접근 2026-11-03, T1)
  - url: https://devin.ai/cli
    note: 제품 페이지 — 모델 패밀리(Claude/GPT/Gemini/SWE-2/Fusion/Adaptive/오픈웨이트), /plan·/ask·/handoff 등 (게시일 미표기, 접근 2026-11-03, T1)
  - url: file:///C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1
    note: 로컬 디스패처 본문 실측 (1154줄, LastWrite 2026-11-03) — 파라미터/큐/스코프 파서/레이트리밋/판정 로직 (T0)
  - url: file:///C:/Users/nninn/grokbot-tools/devin-dispatch/dispatch.config.json
    note: 로컬 실측 (2026-11-03) — maxConcurrent 20, 레이트리밋·per-owner·stagger 키 (T0)
  - url: file:///C:/Users/nninn/grokbot-tools/devin-dispatch/README.md
    note: 디스패처 README (LastWrite 2026-10-2x) — admission/빌드 분리 계약; Watch 주기 "10분" 표기는 실측 5분과 불일치(아래) (T0)
  - url: file:///C:/AbandonWare/demo-1/demo-1/src/docs/grokbot-handoff/skills/demo1-devin-dispatch-executor/SKILL.md
    note: 실행자 스킬 SSOT (2026-10-18) — 파서 계약·판정 규칙·hung 프로세스 처리 (T1)
  - url: file:///C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-brief-scope-pinning/SKILL.md
    note: 스코프 핀 스킬 — 폴더 스코프는 read-only로 무음 강등되는 반복 실패 기록 (T1)
  - url: file:///C:/Users/nninn/AppData/Local/Programs/Devin/resources/app/extensions/windsurf/devin/share/devin/docs/
    note: devin.exe 3000.10.48 번들 문서 — models.mdx/commands/changelog(v3000.11.228까지) (본문 확인 2026-11-03, T0)
---

# Devin 디스패치 사실 정리 (로컬 실측 + 웹, 2026-11-03)

## 1. 실행 진입점 (로컬, T0 실측)

- 디스패처: `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1` (1154줄, ~88.5KB, LastWrite 2026-11-03)
- 호출: `devin_dispatch.ps1 -Brief <경로>` | `-Watch` | `-Status` (`-DryRun` 지원)
- 주요 param (line 30-52): `-Mode dangerous`(기본, ValidateSet auto|accept-edits|smart|dangerous), `-Model swe-2-max`(기본), `-TimeboxMin 25`, `-MaxConcurrent`, `-MaxRuns`, `-Force`, `-NoAutoEnqueue`, `-AutoSince`, `-AutoSettleMin 2`, `-TargetManifest`/`-ParentManifest`/`-ParentLease` (admission), `-SplitBuildOutputs $true`, `-BuildHostId`, `-BuildRootDir`, `-MinFreeRamGB`(기본 4)
- 자식 프로세스: `devin.exe -p --prompt-file <runDir\PROMPT.txt> --permission-mode dangerous --respect-workspace-trust=false --export=<conversation.export> --model swe-2-max` — `scripts\run_verified_command.py --timeout 1500` 경유, runDir에 stdout/stderr 분리 기록 (line 737-738, 884)
- devin.exe 경로: `C:\Users\nninn\AppData\Local\Programs\Devin\resources\app\extensions\windsurf\devin\bin\devin.exe`, 설치 버전 `devin 3000.10.48 (fcf7ba39)` — 최신 stable 3000.11.234(10-30) 대비 뒤처짐 (NOT_RUN: 업데이트 필요 여부는 사용자 결정)
- 실행 cwd = `C:\AbandonWare\demo-1\demo-1\src` (Project Root 고정)

## 2. 브리프 명명·큐 (로컬, T0 실측)

- 감시 대상: `C:\Users\nninn\Downloads\PASTE_DEVIN_*.txt`. 파일명 계약 `PASTE_DEVIN_<name>_YYYYMMDD-hhmm.txt`는 생산자(dot/Grok) 컨벤션 — 디스패처 코드가 강제하는 것은 `PASTE_DEVIN_*.txt` glob뿐. dedupe는 sha256(state.json) + basename(runDirs) 기준이라 형식이 맞아도 같은 해시/이름은 재실행 안 됨.
- `-Watch` 드레인 순서 (line 1008-1060):
  1. `상태: QUEUED #n` (첫 12줄) — n 오름차순 → 같은 n이면 mtime
  2. `data\agent-queue\devin.md`의 `- [ ] ... PASTE_DEVIN_*.txt` 줄 (파일 순서)
  3. 무표시 신규 브리프 자동 enqueue (AutoSince 이후 mtime, AutoSettleMin 2분 정착) — 스킵 조건: 첫 12줄 `상태|Status: RETIRED|HOLD|SKIP|OVERVIEW|SUPERSEDED|DONE`, 첫 3줄 라인 선두 같은 단어, `DISPATCH GATE` 포함
  4. `data\agent-queue\devin-evergreen.md`의 `- [ ]` 줄 (env `DEVIN_NO_EVERGREEN=1`로 끔)
  - 이름이 이미 실행된 브리프는 헤더에 `RERUN-OK` 없으면 재실행 안 됨 (rerun-leak 가드)
- 스케줄러: 작업 `DevinDispatchWatch` = Ready, **5분 간격(PT5M)**, `powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ... -Watch` (실측 2026-11-03; README의 "10분마다"는 stale)

## 3. 스코프(admission) 계약 — "allowed files는 한 줄"

- 파일 pin은 다음 마커 줄에서만 파싱 (line 322-323): `수정 허용|수정 대상|수정 범위|허용 파일|pinned|allowed files|source files|test files|comment files|write scope` + `:` 또는 `(`. 문장 선두(`^` 또는 `. ` 뒤)여야 함 — 브리프 관례상 `allowed files:` 한 줄에 콤마 구분 repo-relative 경로를 쓴다.
- 파싱된 파일이 없고 `Access: read-only`/`읽기 전용`/`Do not change files.` 선언도 없으면 `scope_unproven`으로 defer (재시도됨, state에 미등록) — read-only 연구는 명시 선언 필요.
- 폴더 경로만 쓰면 파일 0개로 파싱돼 사실상 read-only 강등 → 브리프는 실행되지만 아무것도 못 바꿈 (demo1-brief-scope-pinning). 파일 단위로 pin할 것.
- 라이브 런과 pin 파일이 겹치면 `conflict` 스킵. 겹침 비교는 마지막 2 path segment 소문자 기준 — `src/a/b/C.java`와 `x/y/b/C.java`도 충돌.
- `-TargetManifest`(현재 write preimage `{targets:[{path,sha256}],reservePaths:[]}`) + `-ParentManifest`/`-ParentLease`로 부모 lease 바인딩; 부모 lease는 repo `__patch_drop__/source-edit-locks/` 아래여야 하고 해시·타깃이 일치해야 함. 외국 lease는 절대 해제 안 함.

## 4. 동시성·레이트리밋 (로컬, T0 실측)

- MaxConcurrent 우선순위: `-MaxConcurrent` 인자 > env `DEVIN_MAX_CONCURRENT` > `dispatch.config.json` `maxConcurrent`(현재 20) > 기본 20. 클램프 1..20 (line 77; 헤더 주석 "1..16"은 stale).
- `minFreeRamGB=4`: 활성 런 있을 때 여유 RAM <4GB면 신규 시작 `lowmem` 거부.
- 레이트리밋 (devinopt-1101, line 80-107): 런 stdout에서 `Reached free model rate limit ... (at HH:MM UTC)` 검출 → `ratelimit-cooldown.json`에 reset+`rateLimitPadSec`(90s)까지 cooldown 기록, 그 동안 신규 시작 `ratelimit_cooldown`. 히트 후 60분(`rateLimitLookbackMin`) cap을 `capAfterRateLimit`(12)로 하강. `maxStartsPerTick` 4, `startStaggerSec` 20(최소 25s gap 적용).
- RATE_LIMITED 자동 재큐: 브리프당 최대 `rateLimitRequeueMax`=1회, `requeueOnlyAfterCooldown`=true라 cooldown 끝난 뒤만. `rl-requeue.json`에 level/pending 영속, 실패 반복 시 `MaxConcurrent/2^level`(하한 2)까지 절감.
- per-owner 공정(devinopt-fair): owner = 첫 15줄 `요청자|소유|owner|agent|requester:` 헤더, 없으면 파일명 `PASTE_DEVIN_<tag>` 태그, 그 외 `unknown`/`misc`. `perOwnerGuaranteed` 1, `perOwnerMax` 2 — 단 `perOwnerMaxUntil`(2026-11-01T16:00+09:00) 경과로 현재 per-owner 상한 사실상 해제(코드상 999).
- `dispatch.config.json` `_note_dec1`: **swe-2-max는 2026-12-01부터 과금** — 그날 maxConcurrent를 예산값(예 3)으로 내릴 것. 현재 무제한~2026-11-30 (AGENTS.md DOT_MEMORY_PACK T0).

## 5. 판정·로그 (로컬, T0 실측)

- runDir: `devin-dispatch\runs\<yyyymmdd-hhmmss>_<briefname>_<hash8>\` — `PROMPT.txt`(디스패치 헤더+브리프 본문), `stdout.txt`, `stderr.txt`, `conversation.export`(ATIF), `exit_code.txt`, `verdict.txt`, `admission.json`, `build-receipt.json`. 잠금 `locks\<hash12>.json`.
- 판정 규칙: exit 0 ≠ DONE. stdout에 `STATUS: DONE` + Acceptance 근거가 있어야 DONE. `STATUS: PARTIAL|HOLD|FAILED`는 출력에서 읽음. 아무 STATUS 없이 종료 → `EXITED_UNVERIFIED`. 채널의 `devin -> grok | X |` 줄이 있으면 `CHANNEL_X` 폴백.
- 특수 verdict: `TIMEOUT[_x]` (25분 hard kill), `TIMEOUT_DONE_STOP_UNCONFIRMED` (STATUS 후 자식 파이프가 안 끝나 hang), `RATE_LIMITED`, `PARTIAL_LENSVV` (lens 파일 변경인데 lens_visual_check 증거 없이 DONE 주장 시 다운그레이드), `already_done_elsewhere`/`already_ran`/`already_running`/`cap`/`conflict`/`lowmem`/`build_outputs_conflict`/`scope_unproven`/`ratelimit_cooldown`.
- 채널: `C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md` — 시작 시 CLAIM, 종료 시 `devin -> grok | DONE|BLOCKED|PARTIAL|FAILED | <task>: files ...; RED -> GREEN | evidence: data/agent-handoff/<folder>/` 한 줄(≤300자).
- dedupe 보강(dedupe-261101d): `devin_dispatch.ps1` 자체는 **UTF-8 BOM 필수** — BOM 없으면 PS5.1이 CP949로 읽어 한국어 regex 크래시. Enter-DispatchSingleton이 -Watch/-Brief 직렬화, run reservation은 runDir 산출물보다 먼저 게시.
- Hung 프로세스: 완료 증거(channel DONE/conversation.export 종료시각) 있는데 devin.exe가 살아 있으면 그 PID와 그 런의 lock만 정리 — 소유 증거 없는 프로세스 kill 금지 (executor 스킬 §3).

## 6. 디스패치 헤더(모든 런 공통 계약)

`Build-Args` 프롬프트는 `$Header`(line 714-734) + 브리프 본문. 헤더 고정값: `.windsurf\rules\devin-run-to-completion.md` 준수, 무인 one-shot(질문 금지), TIMEBOX 25분(분 ~20에 채널 줄), `.env`/시크릿 읽기·git 쓰기 금지, `docs/PROJECT_STATUS.md`·`AGENTS.md`·rules·skills 편집 금지(브리프가 명시한 파일만), `work_journal.py --no-status-doc`, evidence는 `data/agent-handoff/<task-folder>/` 아래만, REPORT ≤150줄·FOR_GROK ≤12줄, 장수 프로세스 완전 분리 실행, LENS VISUAL VERIFY/MRBD VISUAL GATE 규칙, 채널 한 줄 + `STATUS: <verdict>` 출력.

## 7. Devin CLI 공식 문서 요약 (웹, 2026-11-03 확인)

- 설치: `curl -fsSL https://cli.devin.ai/install.sh | bash` (macOS/Linux/WSL), `brew install --cask devin-cli`, Windows `irm https://static.devin.ai/cli/setup.ps1 | iex` (PowerShell에서만; Git Bash/CMD 실패), Devin Desktop 번들 = Cmd/Ctrl+Shift+P → "Install Devin CLI" (Enterprise 플랜, admin이 team settings에서 토글 필요).
- 플래그 (reference/commands): `-p/--print` 비대화 one-shot, `--prompt-file`, `--model`(env `DEVIN_MODEL`), `--permission-mode`(normal=auto 기본/accept-edits/smart/dangerous=yolo·bypass/autonomous — `--sandbox` 필요), `--respect-workspace-trust`(기본 true; 비대화면 untrusted dir에서 trust prompt 못 띄워 실패 → 스크립트는 `false` 명시 — 디스패처가 이미 `=false`로 호출), `--export`(ATIF 대화 내보내기), `--cloud`, `-c/--continue`, `-r/--resume`, `--config`, `--sandbox`(리서치 프리뷰).
- 모드: permission 5종 + agent-mode 3종(`/plan`, `/ask`). `/model` 셀렉터, 짧은 이름(`opus`,`sonnet`,`swe`,`codex`,`gemini`)은 각 패밀리 최신으로 resolve. 기본 설정 파일 `~/.config/devin/config.json` (Windows `%APPDATA%\devin\config.json`), `agent.model`.
- 제품 페이지 모델 패밀리(2026-11-03): Anthropic Claude Fable 5.1/Opus 5/Sonnet 5, OpenAI GPT-6 Astra·GPT-5.6 Sol/Luna, Google Gemini 3.7, Cognition SWE-2·Fusion·Adaptive, 오픈웨이트 Kimi/GLM/DeepSeek.
- 최신 stable: docs changelog v3000.11.228(2026-10-26), GitHub releases 3000.11.234(2026-10-30) — 약 주 1회 배포. 로컬 설치본은 3000.10.48.
- `swe-2-max` 모델 ID: 공식 models.mdx에 ID 열거 없음(패밀리명만) — 정확한 ID 유효성은 NOT_RUN. 다만 디스패처 기본값이고 이 런 포함 일상 운용에서 동작 중(실측).
- 관련 보조 스크립트: `scripts\devin_brief_lint.py <file>`(브리프 사전 검증, FIT GOOD/SPLIT 판정), `scripts\devin_report_gate.py --root .`(보고 후 게이트) — devin-swe2-operating 룰.

## 8. 알려진 drift/주의점

- README "Watch 10분" vs 실측 작업 5분 — 실측이 진실.
- 스크립트 헤더 주석 "cap default 3->6", "Clamp 1..16" vs 코드 기본 20·클램프 20 — 주석 stale.
- 브리프 명명의 `_YYYYMMDD-hhmm` 접미는 코드 강제가 아닌 컨벤션(실행 dedupe는 해시+이름 기준). 그래도 생산자는 형식을 지켜야 이름 충돌·추적 혼선이 없다.
- 실행 중 브리프 파일 편집 금지 — 해시가 바뀌어 재실행 유발 가능.
