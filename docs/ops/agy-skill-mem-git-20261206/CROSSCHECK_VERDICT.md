# 긍정·한계 측정·반례 2회차 교차 검증 및 중립 판정 (`agy-skill-mem-git-20261206`)

- **대상 기준**: 로컬 `C:\AbandonWare\demo-1\demo-1\src` @ `5480d61e96ed379128110bacc288002d1b5d8017` (원격 참고 `d9e2de28b65c295adbdcf9e44b4074a104c33cfb`)
- **독립 관점 출처**:
  - 긍정 탐사(`SOL-A`/`sol-1`, `01a24acc-afb5-7741-b94b-fdfdf04a56b9`)
  - 한계 측정(`SOL-B`/`sol-2`, `01a24acc-afa6-7c72-9980-0cc6eaa0b7f4`) + 로컬 실측(`var/agy-skill-mem-git-20261206/baseline/baseline_measurements.json`)
  - 반례 검증(`SOL-C`/`sol-3`, `01a24acc-b4ba-79b3-b1b2-3620a95f611b`)

---

## 1회차: 광역 후보 탐색 (긍정 · 한계 · 반례)

| 후보 ID | 긍정 질의 (기대 이익·조합) | 부정 질의 — 한계 측정 (실제 비용·위험) | 반례 질의 (결론을 뒤집는 조건) | 1회차 다음 판별 |
|---|---|---|---|---|
| **C1. 상시 규칙(`grokbot-session-memory.md`) 사건 기억 분리** | `build_rule_content()`에서 과거 에피소드·취소 토픽(`Jev`, `Clean MAX-PUSH`)을 빼고 조회 진입점만 남겨 20,000 토큰 규칙 예산 압박 완화 | `trigger: always_on` 제거 또는 색인 삭제 시 기존 규칙 발견·회귀 테스트 깨짐 위험 | `test_skill_frontmatter_lint.py:76`이 `startswith("---\ntrigger: always_on\n---\n")`을 강제 검증 | `trigger: always_on` 유지 + 본문 축소 시 린트 통과 및 바이트 감소 실측 |
| **C2. `grokbot_memory_primer.py` 목표·범위 기반 기억 선택** | `task_id`·`scope`·`paths`·`query` 인자로 현재 과제와 일치하는 과거 지시서·세션을 최신 무관 로그보다 우선 회수 | 인자 필수화 시 기존 호출부(`Start-GrokBot-Memory.bat`, 단위 테스트) 파손; 전체 대화 전역 스캔 시 지연 증가 | 최신 3건을 먼저 자른 뒤 필터링하면 4번째 이후 유효 근거가 `0건`으로 누락(`SOL-3` 반례 d); 일치 `0건`일 때 빈 결과 오인 위험 | 전체 후보 점수 산정 후 상위 `N`개 선택 + 미지정 시 기존 최신순 100% 보존 + `scopeMatches=0` 명시 실험 |
| **C3. `build_primer()` 압축 뒤 필수 의미 보존** | JSON 구조 보존은 재사용하고 Markdown/text에서도 작은 `max_chars`에서 권한·담당·가드·원문 경로 유지 | 과도한 구조 변경 시 기존 `[GROKBOT-MEMORY-PRIMER]`, `T1`/`T2`/`T3` 마커 테스트 깨짐 | 로컬·`SOL-2`·`SOL-3` 실측: `450/650`자에서 `T3` 핵심 가드 절단, **`max_chars < 16`(예: `8`자)에서 `out[:max_chars-16]` 음수 슬라이스로 1,057자 반환 버그** | 음수 슬라이스 수정 + 단계별 축약(T2 축소 → 필수 권한/오너/가드 카드 + 생략 출처 표기 → 초소형 한도 생략 마커) 검증 |
| **C4. 커밋·Task-Id·경험 저널 → 프라이머 연결** | `agent_git_vibe_commit.py`가 남기는 `AUTO:committed`·`AUTO:experience`(`Pattern`/`Failed-Approach`/`Follow-Up`)를 다음 세션 프라이머에 연결 | 프라이머 내부에서 매번 `git log` 호출 시 콜드 Git 지연 및 Git 미설치 샌드박스 실패; 4,454개 저널 전수 파싱 시 `~850ms` 소요 | `measure_baseline.py` 실측: 현재 `collect_active_journals()`가 4,454개 디렉터리를 전수 읽어 `~820ms` 소비하며 완료된 `AUTO:experience`는 `0건` 노출 | Git 서브프로세스 추가 없이 최신 `mtime` 상위 `max_scan` 저널에서만 `AUTO:committed`/`AUTO:experience` + 파일 존재/지문 현재성(`current`/`drifted`) 회수 |
| **C5. `task_context.py` 지문 경로 재사용 확장** | 새 지문 도구를 만들지 않고 `capture_checkout()`/`require_current_checkout()`로 같은 `HEAD` 파일 변경 감지 재사용 | 허용 정규식을 과도하게 넓히면 비밀·비추적 경로 유입 위험 | `SOL-3` 반례 e: `CHECKOUT_PATH_RE`(`task_context.py:29`)가 `.agents/skills/<slug>/SKILL.md` 및 `.agents/rules/*.md`를 `checkout-path-scope`로 거부 | `.agents/(?:skills|rules)`의 추적 일반 `.md` 파일만 허용 목록에 추가하고 비밀·심볼릭 링크·`ls-files --stage` 검사는 그대로 유지 |
| **C6. 공통 Self-Ask 단일 소유 + 얇은 Desktop 연결 스킬** | `demo1-vibe-selfask-judge-auto` 단일 소유 유지 + `adapt-antigravity-development` 얇은 연결 스킬로 발견·적용·상수/변수·6단계 Git 경계 정리 | 여러 스킬에 Self-Ask 본문 복사 시 드리프트 발생; ChatGPT 메모리 자동 동기화 가정 시 오류 | `DEMO1-DEADLINE-SCOPE-JUDGMENT.md:19`와 `demo1-vibe-selfask-judge-auto/SKILL.md:13`이 이미 삭제된 `positive-negative-neutral-judge`를 참조 | 본문 복제 0건으로 깨진 참조만 정리하고 `.agents/skills/adapt-antigravity-development/SKILL.md` 1곳 등록·발견·린트 검증 |
| **C7. `scripts/agy_fleet_hook.py` 한국어 단일 총괄 정규식 보강** | 한국어 단일 총괄 지시문에서 초기 턴부터 `ultra_direct=True` 인식 | 병렬 작업자 리스 충돌 가능성 | `agent_scope_lease.py check` 실측: 외래 라이브 세션 `agy-carbon-a999c0d0`이 현재 `scripts/agy_fleet_hook.py` 리스를 보유 중(`expires 10:47 UTC`) | 외래 라이브 리스 보호 규칙에 따라 이번 사이클 수정에서 **보류(HOLD)** 하고 소유 매니페스트(`executionOwner="agy"`) 경로 + 인계 노트로 분리 |
| **C8. 신규 이벤트 버스·전역 대화 수집기·새 압축기 도입** | 자동화 범위 확대 가능성 | 상시 데몬·중복 큐·개인/외래 대화 오염 위험 높음 | 기존 `work_journal`·`task_context`·`sessions_index.json`만으로 모든 수락 기준 달성 가능 | **배제** (불필요한 복잡도 및 지시서 §5·§7 명시 금지 부합) |

---

## 2회차: 로컬 실측·반례 반영 중립 판정 (결정요인 최대 3개)

**중립 판정 3대 결정요인**:
1. **목표 적합성**: 필수 권한·가드·파일 현재성을 보존하면서 재작업과 불필요한 상시 문맥 주입을 실제로 줄이는가?
2. **근거의 직접성**: 추정이 아닌 로컬 실측(`3,077B` 규칙, `450/650`자 절단, `8`자 음수 슬라이스 버그, `checkout-path-scope`, 외래 리스 충돌)으로 입증됐는가?
3. **실패 불확실성 및 가역성**: 기존 회귀 테스트·타 작업자 리스(`.agents/hooks.json`, `scripts/agy_fleet_hook.py`)를 침범하지 않고 즉시 되돌릴 수 있는 최소 diff인가?

| 후보 | 최종 판정 | 핵심 이유 (지지·반대·적용 조건 종합) |
|---|---|---|
| **C1 (`grok_to_agy_memory_bridge.py` + `.agents/rules/grokbot-session-memory.md`)** | **채택 (`adopt-minimal`)** | `---\ntrigger: always_on\n---`, 회상 전용 경고, 원자적 쓰기, 조회 명령은 유지하고 사건·세션 요약 및 취소 토픽(`Jev`, `Clean MAX-PUSH`)만 상시 규칙에서 분리(`3,077B -> ~1,100B`). `run_sync()` 생성 함수와 실제 산출물을 함께 갱신해 재동기화 시 역행 방지. |
| **C2 (`grokbot_memory_primer.py` 목표·범위 우선 선택)** | **채택 (`adopt-minimal`)** | `task_id`·`scope`·`paths`·`query` 선택 인자 추가(기본 `None` 하위호환). 전체 후보 점수 계산 후 상위 `limit` 선택으로 오래된 유효 근거가 최신 무관 항목을 이기도록 보장하고, 일치 `0건` 시 `scopeMatches=0` 명시. |
| **C3 (`grokbot_memory_primer.py` 의미 보존 압축 + 음수 슬라이스 수정)** | **채택 (`adopt-minimal`)** | JSON 구조 보존 재사용 + Markdown/text에서 `max_chars < 16` 음수 슬라이스 결함 수정 + `350~850`자 구간에서 목표/오너/핵심 가드(`secrets`, `agent_git_vibe_commit.py`, `foreign lease`)/미해결 반례/생략 원문 위치를 보존. |
| **C4 (`work_journal` 커밋·경험 → 프라이머 연결 + 스캔 상한)** | **조건부 채택 (`adopt-minimal`, 로컬 저널 한정)** | 콜드 `git log` 추가 호출은 지연·Git 부재 반례 때문에 배제하고, `mtime` 상위 저널(`max_scan=96`)에서 `AUTO:committed`·`AUTO:experience` 및 대상 파일 현재성(`current`/`drifted`/`missing`)만 무비용 회수. `skip_git` 옵션도 함께 제공. |
| **C5 (`task_context.py` `.agents/skills|rules` 지문 허용)** | **채택 (`adopt-minimal`)** | `CHECKOUT_PATH_RE`에 `.agents/(?:skills|rules)/.../*.md`만 최소 허용해 새 지문 도구 없이 Desktop 스킬·규칙의 같은 `HEAD` 바이트 변경 감지(`STALE`)를 재사용. 기존 비밀·심볼릭 링크·추적 일반 파일 검증 100% 유지. |
| **C6 (`demo1-vibe-selfask-judge-auto` 참조 정리 + `adapt-antigravity-development` 신설)** | **채택 (`adopt-minimal`)** | 공통 Self-Ask 절차는 `demo1-vibe-selfask-judge-auto` 한 곳에만 유지(삭제된 스킬 깨진 링크 복구)하고, Antigravity Desktop 발견 우선순위·규칙 예산·상수/변수·6단계 Git 경계만 얇은 연결 스킬로 분리. |
| **C7 (`scripts/agy_fleet_hook.py` `ULTRA_TEXT_HINT`)** | **보류 (`defer` — 외래 라이브 리스 보호)** | `agy-carbon-a999c0d0` 라이브 리스 보호를 위해 파일 수정은 보류. 현재 캠페인은 소유 매니페스트(`executionOwner="agy"`) 바인딩으로 정상 총괄 동작을 확인했으며, 정규식 최소 diff 제안을 인계 문서에 기록. |
| **C8 (신규 이벤트 버스·전역 수집기·별도 압축기)** | **배제 (`reject-current-design`)** | 기존 자산 재사용 원칙 위반 및 유지·오염 비용 과다. |
