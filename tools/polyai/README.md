# PolyAI Dialog‑RSN‑1 로컬 개발 도구

**현재 상태 · 미사용, 기본 비활성.** PowerShell의 `-Enable` 또는 Node·Python의 `--enable`을 지정한 호출 한 건만 활성화됩니다. 키가 저장되어 있어도 이 옵션 없는 공급자 명령은 키를 읽기 전에 `polyai_disabled`로 종료합니다. 제품 `/chat`, G2, Dabark의 자동 호출·라우팅·폴백과 예약 실행에서 제외된 독립 로컬 도구입니다.

| 파일 | 역할 |
|---|---|
| [polyai.ps1](polyai.ps1) | Windows 환경 준비, 마스킹 키 등록, 프로세스 한정 환경변수 주입, 활성화 옵션 전달 |
| [polyai.mjs](polyai.mjs) | Node CLI와 `launchPolyAI()`에서 같은 PowerShell 런처 실행 |
| [realtime.py](realtime.py) | Studio WebSocket 인증, 이벤트 처리, 텍스트·PCM·함수 호출 |
| [voice.py](voice.py) | 로컬 마이크·스피커와 양방향 PCM 스트리밍 |
| [requirements.txt](requirements.txt) · [test_realtime.py](test_realtime.py) | 전용 Python 환경 의존성과 오프라인 회귀 검사 |

## 최초 설정과 키 교체

이 절차는 향후 사용을 결정했을 때 진행합니다. 기존 전용 Python 환경이 준비돼 있으면 `setup`은 생략할 수 있습니다.

1. [PolyAI Studio](https://studio.poly.ai)의 **API Keys**에서 `AbandonWareAi-Dialog-RSN-1`을 발급합니다. 요청 설정은 **All agents**, **All APIs**, **Never**입니다. 현재 공식 가이드에 따르면 Realtime 접속 자체는 Resource Access 권한 하나로 가능합니다. 실제 적용된 범위와 만료는 Studio에서 확인합니다. 채팅에 들어간 키는 폐기합니다. [PolyAI 공식 발급 안내](https://docs.poly.ai/dialog-rsn-1/quickstart#getting-an-api-key)
2. 로컬 PowerShell에서 아래 명령을 실행하고, 키는 마스킹 입력 프롬프트에만 넣습니다. 키를 교체할 때는 `-Action register` 명령에 `-Replace`를 붙입니다.

~~~powershell
powershell -NoProfile -File tools/polyai/polyai.ps1 -Action setup
powershell -NoProfile -File tools/polyai/polyai.ps1 -Action register
powershell -NoProfile -File tools/polyai/polyai.ps1 -Action status
~~~

`setup`은 Python 3.11 이상으로 사용자 프로필 아래 전용 가상 환경을 준비합니다. 키는 Windows 현재 사용자 DPAPI로 보호해 `%LOCALAPPDATA%\AbandonWareAi\PolyAI`에 저장합니다. 같은 Windows 사용자로 로그인하면 IDE 재시작 후에도 런처가 저장본을 사용합니다. 런처는 저장한 키를 호출용 Python 프로세스에만 `POLYAI_API_KEY`와 `POLY_API_KEY`로 주입합니다. 사용자 전역 환경변수, `.env`, IDE 설정, 에이전트 입력에는 쓰지 않습니다. Windows의 같은 사용자 권한으로 실행되는 임의 코드를 격리하는 기능은 DPAPI에 없습니다. 신뢰하는 로컬 체크아웃에서 런처를 실행합니다.

`status`는 파일 등록 여부, 가상 환경 실행 파일 존재 여부와 부모 환경에 두 이름이 각각 상속됐는지를 값 없이 표시합니다. 키 새 등록의 성공 표시는 `registered`, 교체 성공 표시는 `replaced`입니다.

## 향후 명시적 활성화와 호출

마스킹 등록을 마친 뒤 `status`에서 `stored:true`, `pythonReady:true`를 확인합니다. `activationRequired:true`는 키 등록 후에도 각 공급자 호출에 활성화 옵션이 필요함을 나타냅니다. `status`와 `audio-status`는 활성화 없이 조회할 수 있습니다.

| 동작 | PowerShell의 `-Action` | 결과 |
|---|---|---|
| 음성 장치 검사 | `audio-status` | 기본 마이크와 스피커의 형식 검사. 키, 네트워크 또는 녹음 없이 실행 |
| 인증 확인 | `auth` | 연결 직후 `session.created`를 확인하고 종료 |
| 텍스트 호출 | `smoke` | 고정 영어 입력 한 번. 성공 상태와 텍스트 길이 |
| 음성 출력 호출 | `smoke-audio` | 고정 영어 입력 한 번. 수신 PCM 바이트 수 |
| 사용자 텍스트 | `text` | 표준 입력 한 줄. 응답 본문은 `-Show` 지정 시 출력 |
| 음성 파일 | `wav -Wav <파일>` | 24 kHz 모노 PCM16 WAV 최대 10초. 수신 PCM 바이트 수 |
| 양방향 음성 | `voice -Seconds 30` | 기본 마이크로 스트리밍하고 기본 스피커로 재생. 이어폰 사용 권장 |
| 음성 작업 초안 | `draft -Wav <파일>` | 도구 호출 한 번으로 제목과 목표를 JSON으로 반환. 사람이 검토해 사용할 수 있는 초안 |

~~~powershell
node tools/polyai/polyai.mjs status
powershell -NoProfile -File tools/polyai/polyai.ps1 -Action smoke -Enable
node tools/polyai/polyai.mjs smoke-audio --enable
node tools/polyai/polyai.mjs voice --seconds 30 --enable
~~~

Codex Desktop과 Antigravity에서 같은 작업 폴더의 PowerShell·Node 명령을 사용할 수 있습니다. Node 24에서 `launchPolyAI(mode, { wav, knowledge, seconds, show, enable: true })`로 같은 런처를 호출할 수 있습니다. Python을 직접 실행할 때는 `python -B tools/polyai/realtime.py smoke --enable`을 사용하고, 승인된 호출 프로세스의 `POLYAI_API_KEY` 또는 `POLY_API_KEY`로 키를 전달합니다. 두 이름의 값이 서로 다르면 `key_alias_conflict`로 연결 전에 종료합니다. Python 모듈을 가져다 쓸 때는 `connect_session(key, enabled=True)`가 명시적 활성화 경로입니다. DPAPI 저장본이 있는 PowerShell·Node 런처는 저장본을 우선 사용합니다.

한글을 표준 입력으로 파이프에 보낼 때는 UTF-8을 사용합니다. PowerShell 7의 기본 파이프 인코딩은 UTF-8입니다. Windows PowerShell 5.1의 파이프에서 한글을 보낼 때는 해당 터미널에서 `$OutputEncoding = [Text.UTF8Encoding]::new($false)`를 먼저 설정합니다.

로컬 스모크 실행 시간은 최대 30초입니다. 양방향 음성은 마이크 구간 5~60초와 준비 시간 최대 10초로 제한합니다. 각 실행은 `wss://api.studio.poly.ai/v1/realtime` 한 세션에 `X-API-KEY` 헤더를 보내며, 자동 재시도와 리디렉션 없이 종료합니다. 활성화 옵션은 프로세스 종료와 함께 효력을 잃습니다.

## 오류 대응과 과금

| 결과 | 확인 및 대응 |
|---|---|
| `http_401` · `ws_4401` | 키 누락·미인식·비활성 또는 발급 Studio와 접속 호스트 불일치. `status`로 로컬 저장 여부를 확인하고, Studio의 API Key 상태와 발급 리전을 대조합니다. 같은 조건에서 재호출하지 않습니다. |
| `http_402` · `ws_4402` | 계정 결제 등록 또는 잔액 문제. Studio나 고객지원에서 크레딧 지급·잔액과 사용 자격을 확인할 때까지 보류합니다. 같은 요청의 반복 호출, 카드 등록과 충전은 이 도구에서 수행하지 않습니다. |
| `polyai_disabled` · `key_not_registered` | 로컬 종료 코드입니다. 전자는 명시적 활성화 옵션이 없을 때, 후자는 활성화 후 사용할 키가 없을 때 반환됩니다. |

HTTP 업그레이드 거절과 WebSocket 종료 코드는 둘 다 수신 형태에 따라 같은 원인을 나타낼 수 있습니다. [PolyAI 인증 및 오류 코드](https://docs.poly.ai/api-reference/dialog-rsn-1/reference#authenticate)

2026-11-27 확인 기준, 실제 세션은 열린 시점부터 닫힐 때까지 초 단위로 계량되며 연결료는 분당 **USD 0.02**입니다. 인증 후 곧바로 닫는 호출도 열린 시간만큼 사용량을 발생시킬 수 있습니다. 텍스트 토큰 단가는 100만 개당 입력 **USD 2**, 캐시 입력 **USD 0.20**, 출력 **USD 5**입니다. 음성 출력 조건과 크레딧 프로모션은 사용 시점의 공식 요금표와 계정 상태를 확인합니다. 이 계정에 크레딧이 지급됐는지는 미확인입니다. 로컬 등록·상태 확인·오프라인 검사에는 공급자 세션이 열리지 않습니다. [Dialog‑RSN‑1 과금 기준](https://docs.poly.ai/api-reference/dialog-rsn-1/limits#pricing) · [PolyAI 요금표](https://poly.ai/pricing)

## 기존 RAG와 음성 작업의 연결

- `text`, `voice` 또는 `wav`에서 `-Knowledge <파일>`로 전송을 승인한 발췌를 넘길 수 있습니다. 입력은 최대 8개의 `[{"name":"topic_id","content":"승인된 근거"}]` 항목이며 PolyAI의 `session.poly_knowledge`로 전송됩니다. 단발 호출에서 제공자가 회신한 인용 topic ID는 입력 ID 집합과 대조합니다. 제품 RAG의 검색·권한·답변 생성은 기존 `ChatWorkflow`와 `PromptBuilder`의 소관입니다. 기존 sync 경로의 생성 답변을 원문 근거로 취급하지 않습니다. [PolyAI 지식과 인용 계약](https://docs.poly.ai/dialog-rsn-1/tools-and-knowledge)
- `draft`는 텍스트 한 줄 또는 WAV를 받아 스키마가 고정된 `draft_task`만 처리합니다. 초안을 터미널에 표시하며 셸, 에이전트 대기열, Git 또는 파일에 대한 작업은 연결하지 않습니다. 민감한 발화·프롬프트·근거는 외부 서비스에 보내는 입력으로 사용하지 않습니다.
- 기본 제공 기능은 Realtime 음성·텍스트 입출력, 턴 감지, 인터럽트, 함수 호출, 전달한 지식의 인용입니다. 전화/SIP, Studio REST 관리, ADK는 각각 별도 경로입니다. 브라우저 UI가 필요하면 키를 신뢰된 서버에 보관하는 별도 릴레이를 사용합니다. [PolyAI 기능 개요](https://docs.poly.ai/dialog-rsn-1/overview) · [브라우저 연동 가이드](https://docs.poly.ai/dialog-rsn-1/guides/javascript-browser)

## 검증

~~~powershell
python -B -m unittest discover -s tools/polyai -v
node --test tools/interview-voice/*.test.mjs
~~~

### 검증 기록 · 2026-11-27

| 검증 범위 | 결과 |
|---|---|
| PolyAI 오프라인 | **14개 통과.** 키가 있어도 기본 비활성, 두 환경변수의 단독·동시 입력 및 충돌 차단, HTTP 401/402와 WebSocket 4401/4402 구분, 리디렉션 차단, 루프백 PCM 전송·RAG 인용·초안 함수 계약. |
| 기존 음성 회귀 | **31개 통과.** 기존 인터뷰 음성 도구의 오프라인 테스트. |
| Windows 로컬 환경 | 전용 Python 3.11.15, `websockets 15.0.1`, `sounddevice 0.5.3` 환경 설치와 PowerShell·Node 상태 조회 확인. 이전 합성 검사에서 프로세스 간 DPAPI 복호화·키 주입·교체를 확인했으며, 활성 계정의 새 키 저장은 미확인. |
| 실제 PolyAI 인증과 모델 응답 | **보류.** 사용자 요청에 따라 실접속을 중단했습니다. 이전 실행은 `key_not_registered`로 로컬 종료됐으며, 보고된 402는 사용자 관측입니다. |
| 실제 음성·RAG·IDE·재부팅 | **보류.** 실서비스 미사용 결정으로 실제 마이크·스피커 왕복, 제품 RAG 직접 연계, Antigravity 통합 터미널 실행 및 재부팅 후 복구는 미실행. 이전 장치 검사에서 `default_microphone_unavailable`을 확인했습니다. |

향후 실제 사용을 결정하면 키 등록 후 `smoke -Enable` 한 번으로 시작합니다. `authenticated:true` 및 `textChars > 0`일 때 실제 인증과 모델 응답을 확인한 것으로 기록합니다.
