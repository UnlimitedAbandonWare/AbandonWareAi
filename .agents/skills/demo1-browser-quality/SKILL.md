---
name: demo1-browser-quality
description: Run the four-surface demo-1 virtual browser benchmark for LLM/RAG chat, web search, Meta Ray-Ban Display, Even Realities G2, and Dabark. Use to establish a reproducible browser-quality baseline or compare a candidate against that baseline.
---

# demo-1 가상 브라우저 품질 측정

## 기기 없는 개발 프리뷰

프로젝트 루트에서 아래 첫 명령을 실행하면 Edge에서 G2와 다바크를 각각 연다.
Node.js, Microsoft Edge, 기존 `var/input-verify/node_modules/playwright-core`를 사용한다.

```powershell
node .agents/skills/demo1-browser-quality/scripts/preview.cjs
node .agents/skills/demo1-browser-quality/scripts/preview.cjs g2
node .agents/skills/demo1-browser-quality/scripts/preview.cjs dabark
node .agents/skills/demo1-browser-quality/scripts/preview.cjs --check
```

- G2에서는 질문을 입력하고 Enter로 보낸다. 위·아래 방향키로 페이지를 넘기고 Esc로 초기화한다.
- 다바크에서는 글로 질문하거나 **말하기 → 듣기 끝내기**로 합성 음성을 입력한다. **답변 다시 듣기**는 낭독 이벤트를 시뮬레이션한다. 카메라 대기를 켜면 카메라를 사용할 수 없는 상황에서 대화로 돌아오는 동작을 재현한다.
- 소스를 수정한 뒤 F5를 누르면 저장소의 최신 파일을 읽는다. `--check`에 `g2` 또는 `dabark`를 붙이면 해당 화면만 재검증한다. 종료 코드와 `var/browser-quality/preview-*/report.json`의 `checks`, `required`, `firstFailedCheck`를 확인한다. 화면별 PNG에는 합성 입력을 사용한 결과가 저장된다.
- 기본 프리뷰는 오프라인 브라우저 컨텍스트의 `.invalid` 주소에서 합성 응답을 사용한다. 계정, 키, 장치 연결 없이 실행할 수 있다.

### G2에서 실제 Luna 답변 보기

로컬 채팅 서버가 `127.0.0.1:18180`에서 실행 중이고 서버의 ChatGPT OAuth 경로에 Luna가 등록돼 있을 때 사용한다.

```powershell
node .agents/skills/demo1-browser-quality/scripts/preview.cjs g2 --live
node .agents/skills/demo1-browser-quality/scripts/preview.cjs g2 --live --check
```

- 연결 테스트 문구 없이 원하는 질문을 입력한다. 웹 검색은 **끄기**, **자동**, **켜기** 중에서 고른다. **켜기**는 가벼운 검색(`FORCE_LIGHT`)을 요청한다.
- 화면 아래 **서버 응답**에서 렌즈 페이지를 넘기지 않고 전체 응답을 확인한다. 양쪽 렌즈는 기기 프리뷰의 페이지 표시를 사용한다.
- 토큰 입력이나 관리자 로그인 없이 실행한다. 대화는 프리뷰가 만든 익명 채팅 세션에서 이어진다. Esc나 F5를 누르면 새 대화가 시작되며, 채팅 서버의 기존 익명 대화 보존 정책은 그대로 적용된다.
- 최종 응답에서 `gpt-6-luna`와 `chatgpt_oauth`를 관측했을 때 양쪽 렌즈에 답을 표시한다. `--check`는 고정 검증용 입력으로 일반 답변, 후속 답변, 검색을 켠 답변의 표시와 시간을 기록한다. 보고서의 `evidenceCount`는 응답이 제공한 근거 수다.
- 이 프리뷰는 로컬 일반 채팅의 완료 응답을 G2 화면에 표시한다. Native Add Agent 연결, 실제 안경과 마이크·스피커는 해당 표면에서 확인한다.

## 오프라인 채팅 오류·취소 검사

두 사례만 확인할 때는 새 작업 폴더에 아래 JSON을 UTF-8로 저장하고 `$cfg`에 그 경로를 지정한다. 기본 설정이 없어도 전체 설정을 복원하거나 운영 서버에 접속할 필요가 없다.

```json
{"suites":[{"id":"fault","title":"오류와 취소 뒤에 도착한 응답 확인","tool":"scripts/chat_ui_browser_fault_fixture.js","purpose":"none","estGenerations":0,"scenarios":["error-late","cancel-late"]}]}
```

```powershell
$round = 'awx-' + [guid]::NewGuid().ToString('N').Substring(0,12)
node scripts/codex_browser_agent.js --offline-synthetic --only fault --suites $cfg --run $round --ledger "var/$round/browser" --evidence-stage source
```

제출 전에 감시를 시작한다. 오류는 스트림 1회와 오류 표시를, 취소는 스트림 1회, 첫 응답과 중지 가능 상태, 확인 응답, 취소 요청과 입력창 복구를 대조한다. 늦은 표식의 순간 노출도 실패다. 두 화면에서 연결이 먼저 닫혔다면 늦은 프레임 전송은 미관측으로 남긴다. 최초 표시와 오류·취소 확인 시간은 캡처 포함 검사 시간과 구분한다.

등록에 실패해도 필수 분모는 2다. 같은 실행과 결과 경로, 각 시나리오 1회, 종료 코드, PNG 두 장의 검증을 확인한다. 오류 2건을 100점으로 인정했던 반례와 명시적 조작 실패는 재검사에서 모두 `FAIL`이고 점수는 `null`이다. 설정 누락·미실행과 손상된 근거의 사유를 구별한다. 유효한 두 사례가 거부되거나 중복이 통과하면 판정 변경을 철회한다.

## 전체 벤치마크

프로젝트 루트에서 실행한다. Chromium은 영역마다 새 브라우저 컨텍스트를 열고 합성 입력을 사용한다.

```powershell
python -B .agents/skills/demo1-browser-quality/scripts/campaign.py --run baseline-01 --live-entrypoints
python -B .agents/skills/demo1-browser-quality/scripts/campaign.py --run campaign-01 --minutes 120 --live-entrypoints
```

실행 ID는 새 이름으로 지정한다. `var/browser-quality/<run>/heartbeat.json`에서 경과 시간과 완료 샘플을 확인한다. 반복 실행은 기본 30분 간격이며, 마지막 측정이 끝날 시간을 확보한다. 종료 후 `report.json`의 `durationMet`, `elapsedSec`, `samples`를 대조한다. `--live-entrypoints`는 로컬 18180의 네 진입점을 익명 GET으로 한 번씩 확인한다.

| 영역 | 브라우저에서 확인하는 행동 | 기준 |
| --- | --- | --- |
| LLM·RAG | `/chat` UI의 스트림 오류·취소, 검색 폼 입력과 원문 탐색 | 오류·취소 2개 및 검색 5개. 정답이 현재 문서 본문과 일치하고, 과거 공지와 무근거 주장이 검출되어야 한다. |
| Meta Ray-Ban Display | 600×600 HUD의 답변 표시·교체·취소·연결 회복 | 18개 프레임. 핵심 답변 가시성, 이전 버전의 덮어쓰기 방지, 링크·비공개 문자열 0개. |
| Even Realities G2 | 폰 입력, Enter 제출, 양안 표시, 방향키 페이지 이동, 뒤로 가기 | 6개 검사. 요일·시각 보존, 양안 텍스트 일치, 다음 페이지 이동, 초기화, 합성 요청 1회. |
| 다바크 | 모바일 음성 질문·텍스트 전환·재생·카메라 실패 복구 | 14개 검사. 새 질문당 완료 요청 1회, 다시 읽기는 로컬 재생, 불완전한 답변과 인증 실패 시 합성 음성 0회. |

Meta의 키보드 조작을 확인하려면 `node .agents/skills/demo1-browser-quality/scripts/meta-action.cjs`를 실행한다. 600×600 렌즈 프리뷰에서 오른쪽 키로 다음 카드가 보이고, 왼쪽 키로 원래 카드가 복원되는지 측정한다.

## 결과 판정과 비교

첫 방문 경로는 `scripts/virtual_chat_cli.py run --driver browser --visitor-default`에 대상 주소를 지정한다. 공개 점검은 기존 격리 표식과 `--public`을 사용하고 실행 전체에서 최대 세 번만 보낸다. 기본 설정과 지정 모델, 합성 서버와 실제 서비스 결과를 분리한다. 독립 질문은 새 저장소에서 시작하고 후속 질문만 연결한다. 같은 턴의 POST 수, 최종 이벤트, 표시 본문, 근거 영역과 실행 기록을 대조한다. 불일치가 생기면 같은 화면을 확인하고 재전송하지 않는다. 빌드·JS·모델·평가기 버전이 바뀌면 비교 가능 여부를 다시 확인한다.

각 샘플에서 `observed / required`로 커버리지를 확인한다. 분모가 온전히 측정되어야 점수를 사용한다. 실패는 가장 먼저 실패한 케이스로 추적한다. 선언된 평가 코드 또는 설정이 실행 도중 바뀌면 판정을 보류한다. 같은 케이스, 브라우저 버전, 관찰 표면과 공급자 조건에서만 기준·후보 결과를 비교한다. 후보에서 필수 실패가 늘면 개선으로 승인하지 않는다. 동일 조건에서 실패 수를 줄이거나, 정확성과 분모를 유지하며 사용자 상호작용 지연 중앙값을 줄였을 때 개선으로 기록한다. 검색은 직접 열어 확인한 원문, 날짜, 사실 지원 여부를 함께 기록한다.

합성 검색 검사는 고정 자료를 대상으로 한다. 실제 웹 검색은 최신 공식 출처를 열어 원문을 대조하고, 실제 `/chat` 품질은 지원되는 Golden 브라우저에서 요청에 연결된 모델·근거·완료 증거와 함께 기록한다. `/assets/g2-display/`는 G2 웹 프리뷰다. Native Add Agent 연결, 공식 시뮬레이터, 안경 표시, 다바크의 실제 전화 마이크와 Buds3 소리는 해당 표면에서 관찰된 영수증이 있어야 검증 상태를 갱신한다. 소프트웨어 렌더링과 실제 출력 지연은 각각 기록한다.

회귀 검사 `python -B .agents/skills/demo1-browser-quality/scripts/test_campaign.py`.

## 영속 인증 재사용·비관리자 로컬 검증 연계

일반 개발 홈페이지·대시보드나 로그인 유지가 필요한 브라우저 검증에는 공통 스킬 [demo1-vibe-browser-auth](../demo1-vibe-browser-auth/SKILL.md)를 함께 적용한다.

- 로그인 유지가 필요한 경우 익명 컨텍스트 대신 `scripts/vibe_browser_session.py` 영속 프로필(`var/vibe-browser-profiles/<surface>`) 또는 `node scripts/codex_browser_agent.js --url-smoke <loopback-url> --user-data-dir var/vibe-browser-profiles/<surface> --browser-channel chrome`을 일반 사용자 권한(non-admin)으로 실행한다.
- 실행 후 `scripts/browser_verify_receipt.py record/validate`로 검증 영수증을 남기며, `REAUTH_REQUIRED`·신규 권한·필수 보안 확인에만 사용자에게 요청한다.

