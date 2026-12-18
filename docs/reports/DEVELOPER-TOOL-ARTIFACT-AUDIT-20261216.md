# GitHub 아티팩트 편중 및 개발 도구 감사

2026-12-16 KST · `codex/owned-runtime-browser-restart` · 기준 HEAD `d928d7c8b7e1504107a17eae169e597d9b8ae9e8`

## 결과

커밋 전체에서 한 파일이 지배하는 현상은 관측되지 않았다. 재현된 병목은 도구 추천 단계였다. 기존 UAW는 세션에서 자주 언급된 도구의 점수로 요청과 더 직접적으로 맞는 도구를 밀어낼 수 있었다. 한영 Git 이력 조회에서는 커밋이라는 단어가 조회 의도보다 먼저 잡혔다. 선택기를 수정해 요청 적합도를 먼저 비교하도록 했고, 과거 기록 조회와 명시적인 쓰기 금지를 구분했다. 기존 인덱스와 실행 영수증을 재사용하는 절차를 스킬에 반영했다.

같은 요청 9개를 재생하자 적합한 추천이 3건에서 9건으로 늘었다. 같은 읽기 전용 Git 조회를 양쪽에서 각각 3회 실제 완료했고 결과 해시는 여섯 건 모두 일치했다. 변경 후 장기적으로 파일 편중이나 재작업이 줄었는지는 같은 범위로 수집한 후속 실사용 표본이 필요하다.

## Git과 실사용 기록

11월 16일 00:00부터 12월 16일 15:27 KST까지의 비병합 커밋을 집계했다. 한 커밋에서 같은 경로는 한 번만 센다. 개명은 현재 집계에서 별도로 연결하지 않았다. GitHub 브랜치 팁 `1dc7f554accc275affe8a57f676e832f5fb0a7eb`은 GitHub에서 확인했다. 공통 조상 `43848544624907800827477d9ec9875b8b2fc217`으로부터 전체 분기는 GitHub main 349커밋, 이 브랜치 466커밋이다.

| 표본 | 커밋 | 고유 경로 | 커밋별 경로 변경 합 | 상위 5개 경로 비중 | `scripts/` | 선택기 / UAW |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GitHub main | 336 | 7,751 | 9,781 | 0.573% | 2,602 | 8 / 1 |
| 이 브랜치에만 있는 커밋 | 362 | 6,953 | 8,805 | 0.716% | 2,509 | 11 / 2 |

같은 구간의 줄 변경은 GitHub main에서 1,021,025줄 추가·411,304줄 삭제, 브랜치에서 928,964줄 추가·408,747줄 삭제였다. 두 집계에 각각 줄 단위를 제공하지 않는 바이너리 변경 14건이 있었다. [줄 변경 집계](../../var/tool-selection-audit/20261216-152730/git-numstat.json)

브랜치에서 가장 자주 변경한 세 경로는 `chat.js`, `chat-ui.html`, `SearchDecisionService.java`로 각각 13건이었다. 전체 분기 구간에서는 선택기 소스를 바꾼 43커밋 중 41커밋이 선택기 테스트도 바꿨다. 비교한 main 측은 소스 8건 중 동반 변경 6건이었다. 소스와 테스트 동반 변경은 가드레일이 같이 유지됐다는 단서다. 재작업을 판정하려면 앞선 검증 실패나 같은 요청의 재실행과 연결해야 한다. [집계 JSON](../../var/tool-selection-audit/20261216-152730/git-before.json)

| 기록 | 수집 범위 | 실제로 관측한 결과 |
| --- | --- | --- |
| Codex Desktop | 롤아웃 날짜 12월 14일~17일 필터에서 조회 당시 적격 145개 중 최근 24개, 파일당 최대 1 MiB | 명령 273건, 251건 성공과 22건 실패, MCP 완료 1건. `rg` 85건, Python 16건, Git 8건. 선택기와 Git 교훈 조회 스크립트는 각각 1회 언급. 이 표본의 반복 추가 실행 집계는 0건. |
| Antigravity Desktop | 최근 7일, 적격 등록 전사 42개 중 24개, 파일당 최대 1 MiB, 10개 잘림 | 도구 선언 5,603건, 성공 5,245건, 실패 43건, 판정 대기 315건. 읽기 2,057건, 명령 1,355건, MCP 선언 513건. 동일 호출 반복은 `read_file` 28건과 `run_command` 10건. 비교 가능한 세션 초반 5/1,471건에서 후반 15/936건으로 증가. |
| 기존 Devin 관련 작업 | 12월 13일 아티팩트 캠페인의 관련 ID 5개 | 4개가 Devin 네이티브 반환·수락으로 집계됐고, 1개는 Junie 대체 반환 후 미수락. 별도의 명시적인 네이티브 시작 근거는 3개에서 확보했다. 수락된 4개의 등록부터 종료까지 중앙값은 1,603.5초. |

Codex 명령 완료와 Antigravity 도구 선언의 분모가 다르다. 교차 클라이언트에서 스크립트 이름을 공통으로 보았다는 이유만으로 한 작업의 중복 실행에 합산할 수 없다. 광범위 검색과 세션 후반 재조회는 반복을 줄일 후보로 확인했다. 이전 당일 감사에서는 `work_journal.py`, `dot_tool_pick.py`, `wiki_lint.py` 등 성공 경로도 이미 관측됐으므로 빈도만으로 교체할 근거가 없다. [Codex 집계](../../var/tool-selection-audit/20261216-152730/codex-before.json) · [Antigravity 집계](../../var/tool-selection-audit/20261216-152730/agy-before.json) · [별도 세션 감사](CODEX-SESSION-AND-FLEET-ANALYSIS-20261216.md)

### GitHub Actions

최근 20회에서 `Shared project context`는 push 7회와 schedule 12회가 성공했다. 동일 워크플로와 SHA를 묶으면 전체 9개 조합이다. 예약 동기화는 같은 SHA에서도 외부 입력 상태를 다시 맞출 수 있다. `Shared project context`는 실행 요약을 쓴다. `Build Error Miner` 1회는 업로드 단계가 끝났지만 마이너가 `input-not-found`, exit 2로 실패했다. 실제 두 대표 run ID 모두 다운로드 가능한 아티팩트가 0개였다. 마이너 워크플로는 `build-logs/`를 읽어 `build-error-report`를 업로드하도록 선언했으며, 해당 작업에는 로그 생성 또는 다운로드 단계가 없다. 생산자를 확인할 때까지 해당 자동화 수정을 보류한다. 대표 실행의 로그, 실행 요약, 다운로드 가능한 아티팩트, Git에 저장된 파일은 별개의 근거다. [Shared project context](https://github.com/UnlimitedAbandonWare/AbandonWareAi/actions/runs/49712573593) · [Build Error Miner](https://github.com/UnlimitedAbandonWare/AbandonWareAi/actions/runs/49084436083) · [마이너 워크플로](../../.github/workflows/build-error-miner.yml)

## 유지·통합·분산·보류

| 판단 | 대상과 역할 | 입력 → 경로 → 출력 |
| --- | --- | --- |
| 유지 | 작업 시작 CLI와 독립 선택 CLI | 요청은 `codex_turn_start_cli.py --ask`에서 프로세스 내 선택기로 전달된다. 독립 조회는 `dot_tool_pick.py --task`에서 직접 요청을 받는다. 양쪽은 실행 여부 `NOT_RUN`과 추천을 반환한다. 같은 요청으로 두 진입점을 연이어 부를 필요가 없다. |
| 통합 | 조회 의도 및 UAW 캐시 읽기 | `dot_tool_pick.py`가 명시적 쓰기 금지와 Git 읽기 의도를 검사하고, 같은 키워드 점수에서만 UAW를 비교한다. `uaw_dynamic_skill_bridge.py`가 읽은 단일 캐시 스냅샷을 같은 선택 호출에서 재사용한다. 진단에 데이터 출처와 적용 범위를 남긴다. |
| 분산 | 도구 추천, 실제 실행, 검증, 인계 | CLI와 스킬은 추천·규칙을 담당한다. `run_verified_command.py`는 명령과 소스에 연결된 실행 영수증을 남긴다. `work_journal.py`는 작업·소유권·참조를 기록한다. `orchestra_resume.py check`는 인계 입력의 해시를 확인한다. 수락은 실제 결과와 정확한 ID로 따로 확인한다. |
| 유지 | 기존 재사용 카탈로그와 명시적 Git 교훈 조회 | 기존 카탈로그로 재사용 대상을 찾고, 과거 교훈이 필요할 때 `git_experience_recall.py --ask <query> --target <path> --limit 3 --dedupe-provenance --compact`를 선택한다. 평상시 시작 경로에 조회를 붙이는 안은 앞선 실측에서 201ms가 7,672ms로 늘어 보류했다. |
| 보류 | 선택기 레시피 물리적 분리 | 카탈로그 블록을 별도 모듈로 분리할 여지는 있다. 별도 편집권이 필요한 병행 수정 충돌과 유지비 감소는 확인하지 못했다. CLI와 Python import, alias, 선언 순서 및 동일 JSON 결과를 입증할 변경에만 적용한다. |
| 보류 | 실사용 성공·수락률과 소요 시간 기반 자동 재정렬 | 양쪽 클라이언트의 스킬 언급·추천에는 실제 실행과 수락을 연결할 공통 식별자가 없다. 검증된 실행과 재작업 횟수를 묶어 낼 수 있는 도구에서만 후보로 평가한다. `circuitOpen`과 가중치는 현재 `session-mention-proxy`로 표시하며 동일 적합도 안에서 참고한다. |
| 보류 | Actions 로그 생산자 연결 | 정확한 로그 생성·공급 경로와 소비 권한이 확인되면 누락 입력, 정상 입력, 업로드를 이어서 재검증할 수 있다. |

어려운 작업에서 먼저 중복 실행을 줄일 방법은 정확한 작업 ID, 소스 해시와 검증 영수증을 찾아 이어가는 것이다. 명령이 실패했을 때는 기존 레시피의 조회 대안이나 동일 검증을 수행하는 등록된 경로를 사용한다. 인증과 한도 중단의 경우 해당 공급자 시도를 끝내고 독립된 검증 항목을 진행한다. [시작 CLI](../../scripts/codex_turn_start_cli.py) · [검증 영수증 CLI](../../scripts/run_verified_command.py) · [기존 재사용 인덱스](../kb/PRACTICAL_ARTIFACT_REUSE_INDEX.ko.md) · [이전 조회 비용 조사](../ops/exp-absorb-uaw-20261206/FINAL_REPORT.md)

작업용 임시 파일과 재생 JSON은 `var/`의 작업 ID 디렉터리에, 실행·검증 기록은 해당 실행 ID의 영수증 디렉터리에 둔다. 반복 사용 도구는 `scripts/`와 연결 스킬, 장기 판정과 근거 링크는 `docs/reports/`나 기존 참조 문서에 둔다. 보관 정책의 운영 분류는 표준 인벤토리를 참조한다. 과거 별도 제품 아티팩트 캠페인의 중복 32→0, 23바이트 빈 산출물 33→0은 당시 제품 보관 정리 결과다. 이번 개발 도구 지표로 합산하지 않았다. [보관 인벤토리](ARTIFACT-CLASSIFICATION-20261216.md)

재사용 인덱스의 로컬 검사에서 참조 경로가 확인됐다. 검사 입력인 `data/agent-handoff/artifact-reuse-catalog-20261213.json`은 Git 추적 대상에서 제외돼 있다. 깨끗한 체크아웃에서도 쓰려면 장기 보존할 재사용 도구 목록과 로컬 실행 산출물 참조의 경계를 먼저 확정해야 한다. 이번 검사 결과는 현재 작업 공간에 귀속된다. [기존 카탈로그 검사](../../scripts/test_practical_artifact_reuse_index.py)

## 개선 전후 검증

| 검사 | 수정 전 | 수정 후 |
| --- | ---: | ---: |
| 같은 요청의 적합한 추천 | 3/9 | 9/9 |
| `conditional-commit` / `git-experience-recall` / 기타 추천 | 7 / 1 / 1 | 2 / 6 / 1 |
| 위 추천에 따른 자동 실행 | 0 | 0 |
| 캐시가 바뀌는 경계 fixture의 읽기 / 세션 재스캔 / 쓰기 | 2 / 1 / 1 | 1 / 0 / 0 |
| 9개 선택 묶음 30회 중앙값 | 6.851ms | 7.034ms |
| 동일 Git 이력 읽기 실제 완료와 중앙값 | 3/3 · 3,463.39ms | 3/3 · 3,526.88ms |

실제 실행 6건은 모두 3개 기록을 반환했고 결과 SHA-256이 일치했다. 이 표본은 조회 정상 동작과 결과 동등성을 입증한다. 장기 작업 완료 시간이 줄었다고 판정할 수는 없다. 후보 분포 변화도 이 9개 요청에 한정된다. 수정분은 로컬에 있어 GitHub의 사후 커밋 집중도와 장기 실사용 재작업 변화는 아직 측정할 표본이 없다. [추천 재생](../../var/tool-selection-audit/20261216-152730/routing-replay.json) · [실제 완료 영수증](../../var/tool-selection-audit/20261216-152730/matched-read-only-completion.json)

| 변경 파일 | 수정 이유·검증 |
| --- | --- |
| [dot_tool_pick.py](../../scripts/dot_tool_pick.py) | 요청 적합도를 먼저 비교하고, 동점에서 캐시의 UAW 상태와 점수를 사용한다. 읽기 전용 Git 요청과 한영 쓰기 금지 문구를 분리하고, 나중에 명시적으로 커밋하라는 요청을 보존한다. |
| [uaw_dynamic_skill_bridge.py](../../scripts/uaw_dynamic_skill_bridge.py) | 선택기가 판단한 같은 캐시 스냅샷을 사용하고 진단에 출처를 기재한다. 캐시 부재 시 읽기 전용 시작 경로는 세션을 스캔하지 않는다. |
| [test_dot_tool_pick_experience.py](../../scripts/test_dot_tool_pick_experience.py) | 한영 Git 교훈·로그 조회, 쓰기 금지, 명시적 혼합 요청, fallback을 검증한다. |
| [test_uaw_dynamic_skill_bridge.py](../../scripts/test_uaw_dynamic_skill_bridge.py) | 적합도 우선, 동점 건강도 선호, 캐시 교체 경계, 실패 시 정적 후보 유지와 진단 호환을 검증한다. |
| [session-evidence-analysis/SKILL.md](../../.agents/skills/session-evidence-analysis/SKILL.md) | 이중 시작 조회를 피하고 추천·실행·수락을 분리해 비교하도록 운영 절차를 연결했다. |
| 이 보고서 | 작업 유형별 역할, 현재 근거와 후속 판정 조건을 지속 참조할 수 있게 정리했다. |

핵심 회귀 334개와 하위 검사 294개가 통과했다. 독립 SOL 검증에서는 CLI 13/13이 종료 코드 0과 `NOT_RUN`을 반환했고 파일 쓰기·하위 프로세스·네트워크 시도는 0건이었다. 주변 스위트에서는 233건과 하위 검사 90건이 통과했고, 기존 프라이머 문구, 스킬 인덱스 페이지 제한, 다른 스킬의 본문 해시 검사 3건이 실패했다. 선택기와 UAW를 수정 전 소스로 바꿔 다시 실행했을 때도 같은 3건이 실패했다. 별도 영수증 검증 스위트는 91건 통과, 시작 CLI의 선택 모듈 호출 수를 고정한 테스트 3건 실패로 끝났으며, 이 3건 역시 수정 전 소스에서 재현했다. 최초 영수증 실행은 하위 프로세스가 다른 Python을 골라 pytest를 찾지 못했다. 기존 테스트 환경의 실행 파일을 명시해 다시 검증했다. [실행 영수증](../../var/tool-selection-audit/20261216-152730/verified-automation-explicit-python/run.json)

## 역할 배치와 수락

SOL 6.2 다섯 역할은 우선순위, Git 편중, 아티팩트 구조, UAW 재현, 독립 수락을 맡았다. Devin 20개 역할은 D01–04 Git/CI, D05–08 아티팩트, D09–12 도구 사용 구분, D13–16 개선 계약, D17–20 회귀·전후 비교를 맡았다. 두 차례로 접수했고 기존 관리 큐에서 Standard `swe-2-1-max` Free와 `max`를 확인했다. Devin에는 읽기 전용 범위를 주고 본문 소스 수정은 단일 작업자가 소유했다.

20개 역할이 요청한 모델로 네이티브 실행을 시작했고, 20개 모두 종료·반환·큐 수락 `PASS`를 확인했다. 대체 실행은 0건이었다. 관측 시각과 개별 결과 상태는 아래 완료 상태 영수증에 기록했다.

처음 네이티브 실행 여부, 결과 반환, 큐 수락, 이 보고서에서 근거로 채택한 결과를 따로 기록했다. 조치에 채택한 핵심 근거는 정확한 브랜치 분기(D03), CI 입력 누락(D06), 검증 영수증과 카탈로그의 역할(D05·D07), 시작 CLI가 호출하는 동일 선택기(D09), 물리적 분리 보류 근거(D13), UAW 사용치의 관측 범위(D15), 카탈로그 이식성(D18)이다. 각 근거를 현재 소스와 대조했다. D17이 제기한 만료 캐시 테스트 공백은 기존 `test_uaw_missing_or_stale_cache_falls_back_deterministically`에서 이미 검사한다. [Devin 모델 정책](https://docs.devin.ai/desktop/models#pricing) · [1차 배정](../../var/tool-selection-audit/20261216-152730/devin-wave1.json) · [2차 배정](../../var/tool-selection-audit/20261216-152730/devin-wave2.json) · [완료 상태](../../var/tool-selection-audit/20261216-152730/devin-final.json)

