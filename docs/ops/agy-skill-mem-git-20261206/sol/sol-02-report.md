# SOL-2 Report (`agy-skill-mem-git-20261206`)

- Thread ID: `01a24acc-afa6-7c72-9980-0cc6eaa0b7f4`
- Session Dir: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-190057-exec-tedgx0yg`
- Requested / Observed Model: `gpt-6.2-sol` / `gpt-6.2-sol`
- Effort: `high`
- OK / Elapsed: `True` / `239.79s`

---

**1. 판정**  
프라이머는 호출마다 작업 트리를 스캔하고, 별도 경험 검색은 `git log`와 파일 최신성 검사를 수행합니다. 브리지는 읽기 범위보다 출력 범위를 제한합니다.  
프라이머의 필수 정보 절단과 미바인딩 훅의 한국어 지휘 문구 오분기를 합성 입력으로 재현했습니다.  
`AGENTS.md` 인라인 제외는 캠페인에 기록돼 있습니다. 이번 세션에서는 브리지 규칙이 제외를 유발했는지와 현재 실행 지연을 확인하지 못했습니다.

**2. 근거와 실측**

| 경로 | 관측 결과 |
|---|---|
| 규칙 예산 | 상시 메모리 규칙 **3,077 B / 39줄**, 최근 세션 6줄 **967 B**, 루트 `AGENTS.md` **22,520 B / 195줄**. Google 문서는 파일당 **24,000 B** 절단과 활성 규칙 합산 **20,000토큰** 초과 시 큰 파일의 포인터 전환을 별도로 명시합니다. [규칙 파일](/C:/AbandonWare/demo-1/demo-1/src/.agents/rules/grokbot-session-memory.md:24) · [캠페인 기록](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-skill-mem-git-20261206/CAMPAIGN.md:13) · [Google 규칙 한도](https://antigravity.google/docs/rules/#size-limits-and-token-budgets) |
| 브리지 | **148,296 B / 501줄** 합성 로그를 모두 읽었습니다. `max_lines=500`은 루프에 적용되지 않았고, 대화 발췌는 250자에서 잘렸습니다. 프롬프트 발췌는 첫 줄 200자만 남겼습니다. 증분 동기화의 `elapsedSeconds`는 토픽·프롬프트 수집과 산출물 기록 전에 확정됩니다. [대화 읽기](/C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:48) · [프롬프트 읽기](/C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:244) · [타이머](/C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:528) |
| 프라이머 | 기본 2,500자. 합성 400자 제한에서 Markdown **399 B / 12줄**, text **399 B / 14줄**이며 둘 다 T3 핵심 가드와 검색 진입점이 빠졌습니다. JSON은 **255 B / 1줄**로 유효했지만 개별 리스·Task ID와 T3 규칙을 생략했습니다. 8자 제한에서는 Markdown/text가 **1,057자 / 1,048자**로 제한을 초과했습니다. [조립 및 절단](/C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:265) |
| Git | 프라이머는 매번 `git status --porcelain`을 호출하며 제한은 **15초**입니다. 경험 검색은 경로와 검색어가 함께 있으면 `git log`를 최대 두 번 호출하고 최신성 검사도 수행합니다. 실측 시 읽기 전용 도우미가 `rev-parse`에서 `git-not-found` 127을 반환해 `log`까지 도달하지 못했습니다. 공유 digest의 `dirty=3933`과 과거 **38배** 반례는 이번 지연 측정값과 별개입니다. [프라이머 Git 호출](/C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:142) · [경험 검색](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:69) · [과거 반례](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:21) |
| 훅 | 한국어 단독 지휘 문구 **55 B**는 미바인딩 합성 이벤트에서 Codex 초기 안내 **390 B**, 3회차 인계 안내 **238 B**를 냈습니다. 같은 문구에 캠페인 매니페스트를 연결하면 총괄 안내 **249 B**, 3회차 **0 B**였습니다. 입력 경계 **12,288 B / 131,072 B**도 재현했습니다. 관측 범위는 안내 분기까지입니다. 생성기 frontmatter 테스트 **2/2 통과**는 접두부를 확인합니다. [훅 판정](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:148) · [훅 분기](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:353) · [테스트](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_skill_frontmatter_lint.py:74) |

**3. 적용 조건과 결정적 검증**

- **규칙 예산**은 같은 Desktop 빌드·워크스페이스·전역 규칙에서 메모리 규칙 본문만 바꿔 A/B 비교합니다. include 확장 후 활성 규칙 토큰 합계와 `AGENTS.md`의 **인라인 ↔ 포인터** 전환을 함께 관측해야 인과를 판정할 수 있습니다.
- **지연**은 같은 작업 트리에서 콜드·웜을 나눠 `status`, 각 `log`, 최신성 검사, 브리지 읽기·기록 시간을 따로 잽니다. 단계별 벽시계 시간·출력 바이트·종료 코드를 남기면 실제 병목을 판정할 수 있습니다.
- **절단과 훅**은 필수 필드의 보존 여부를 포맷·한도별로 검사하고, 훅은 같은 한국어 문구로 미바인딩·`mainOrchestrator` 플래그·소유 매니페스트를 비교합니다. 실제 Desktop 이벤트의 분기와 후속 위임 영수증은 미관측입니다.

LOOP_CHECKS: 6/8
