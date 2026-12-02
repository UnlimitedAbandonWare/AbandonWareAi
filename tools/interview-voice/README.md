# 한국어 음성 연습

Fold6 화면과 Buds3 Pro의 Android 미디어 출력으로 사용하는 12월 5일 면접 연습, 개발, 자전거용 앱입니다. Node 24 내장 HTTP, Fetch, WebSocket과 브라우저 Web Audio를 사용합니다. npm 설치가 필요 없습니다.

## 시작

저장소 루트에서 실행합니다. 이 세션이 뜬 콘솔에서 PowerShell 5.1이면 먼저 ‘PowerShell 7’ 명령을 실행합니다.

~~~powershell
pwsh -NoProfile
$env:VOICE_APP_TOKEN = Read-Host '이 앱 전용 무작위 접속 토큰' -MaskInput
node tools/interview-voice/server.mjs
~~~

토큰은 암호 관리자에서 생성한 32바이트 무작위 값을 Base64URL로 입력합니다. 서버는 24–256자의 영숫자, 밑줄, 하이픈을 허용합니다. 같은 앱 토큰으로 http://127.0.0.1:18184/에서 접속합니다. 실제 RAG나 전사가 없는 초기 실행에서는 비활성 기능이 표시되며, 제공자 요청이 발생하지 않습니다. 서비스 설정은 시작 전 서버 프로세스의 환경에만 넣습니다.

| 변수 | 동작 |
| --- | --- |
| VOICE_APP_TOKEN | 앱 접속에만 쓰는 개인 토큰. 브라우저는 이를 한 번 제출하고 메모리에만 있는 세션 토큰을 받습니다. |
| VOICE_RAG_ORIGIN | http://127.0.0.1:18180 또는 https://abandonwareai.kro.kr. 둘 중 현재 권한이 확인된 원점 하나를 명시합니다. |
| VOICE_RAG_TOKEN | 기존 sync owner bearer. 앱 접속 토큰과 분리하고, 가능하면 이 연습에서만 쓸 별도 owner 자격으로 구성합니다. |
| VOICE_RAG_MODEL | 기존 sync 요청의 모델 라벨. 기본 g2-agent. 표시되는 응답 모델은 응답 봉투에서 읽습니다. |
| VOICE_DEEPGRAM_KEY | 명시적으로 시작한 음성 전사에 사용하는 서버 키. 비어 있으면 전사를 끕니다. |
| VOICE_GEMINI_KEY | 낭독을 켜고 요청했을 때 사용하는 서버 키. 비어 있으면 낭독을 끕니다. |
| VOICE_TEXT_ONLY | 1이면 음성 제공자 설정이 있어도 전사와 낭독을 끕니다. |
| VOICE_PORT, VOICE_ORIGIN | 기본값 18184와 해당 127.0.0.1 원점. HTTPS 프록시를 쓰면 실제 접속 원점을 VOICE_ORIGIN에 지정합니다. |

RAG와 음성 키에는 같은 마스킹 입력을 사용합니다. 예를 들어 VOICE_RAG_ORIGIN을 지정한 후 PowerShell 7의 '$env:VOICE_RAG_TOKEN = Read-Host "기존 sync owner bearer" -MaskInput'으로 입력합니다. 값은 URL, 스크립트, 접속 로그에 넣지 않습니다.

### Fold6에서 여는 방법

서버는 127.0.0.1에 바인딩됩니다. Fold6에서는 본인이 관리하고 접근을 통제하는 HTTPS 역방향 프록시의 전용 DNS 이름과 신뢰된 인증서를 사용합니다. 프록시에서 해당 이름의 HTTPS만 받아 127.0.0.1:18184로 연결하고 요청의 Host를 보존합니다. 요청 본문은 20 KB까지 허용하고 SSE 버퍼링·본문/Authorization 로깅을 끕니다. 앱의 VOICE_ORIGIN은 그 HTTPS 원점과 일치시킵니다. 브라우저에서 사이트 마이크 권한을 허용한 뒤 Buds3 Pro를 페어링하고 Android의 미디어 출력에서 이어폰을 선택합니다. 실제 마이크 경로는 Android와 브라우저가 선택하며 이 앱은 Bluetooth 라우팅을 지정하지 않습니다.

## 사용과 데이터

**에이전트 설정**에서 면접, 개발 또는 자전거를 선택하고 주제별로 짧은 답변, 낭독 음성, 답변 낭독을 설정합니다. 마지막 주제와 세 주제의 설정은 같은 사이트의 브라우저 저장소에서 복원됩니다. 낭독은 주제별로 직접 켜야 하며, 새 설정은 다음 질문에 적용됩니다. 주제를 바꾸면 전사, 응답 요청과 재생을 중지합니다. 낭독이 비활성 상태거나 브라우저가 재생을 시작할 수 없으면 질문은 텍스트로 처리됩니다. 설정 저장소에는 토큰, 질문, 전사 또는 발췌를 넣지 않습니다. 검토하여 명시적으로 저장한 발췌는 별도 저장소에 남습니다.

1. 주제를 선택하고 질문을 입력하거나 **마이크 시작**을 누릅니다. 임시 전사는 확정 전사와 함께 화면에 표시됩니다. **녹음 마치기**로 마이크를 닫고 확정 전사만 편집 가능한 초안으로 받습니다. **중지**는 입력 또는 답변 진행과 재생을 중단합니다.
2. **Fold6에 저장된 녹음 선택**에서 기기의 파일 또는 브라우저가 지원하는 폴더를 골라 목록을 만든 후, 한 항목을 골라 **선택한 녹음 전사**를 누릅니다. 폴더 선택은 파일 목록만 만듭니다. 브라우저가 디코딩 가능한 녹음만 지원합니다. 후보 확장자는 WAV, MP3, M4A, AAC, OGG, Opus, WebM, FLAC입니다. 파일당 최대 12 MiB 및 45초이며, 첫 채널을 PCM으로 디코딩해 작은 조각으로 Listen v1에 보냅니다. 파일명과 경로는 서버에 보내지 않습니다.
3. **RAG에 보내기**는 편집란에 있는 현재 입력만 전송합니다. 기존 RAG가 이 입력을 검색 질의에 사용할 수 있으므로 공유 가능한 내용만 제출합니다. 화면 상단에 핵심 답변을 표시하며, 면접의 관련성, 근거와 STAR, 다음 질문, 짧은 예시는 그 아래 **면접 피드백**에서 펼쳐 볼 수 있습니다. 경험이 주어지지 않으면 예시의 슬롯을 빈칸으로 유지하도록 요청합니다.
4. 전사가 끝난 뒤 저장할 부분을 고치고 **검토한 발췌 저장**을 누르면 브라우저의 현재 사이트 저장소에 주제별 최대 24개, 개당 600자로 저장합니다. 발췌 수정, 개별 삭제, 주제 전체 삭제를 지원합니다. **저장한 발췌 찾기**는 현재 질문과 같은 주제에서 최대 세 개를 보여 줍니다. 원하는 항목의 **질문에 발췌 넣기**로 입력란에 복사한 뒤 내용을 확인하고 보낼 수 있습니다. 발췌 검색과 복사만으로는 제공자 요청이 발생하지 않습니다. 같은 브라우저 프로필과 사이트 원점은 발췌를 공유하므로 개인 브라우저 프로필을 사용합니다.

원본 음성은 앱의 서버 디스크에 쓰지 않습니다. 제공자에는 전사를 위해 PCM이 전송됩니다. Deepgram에 mip_opt_out을 요청하며, 공급자의 계약과 보존 설정을 별도로 확인해야 합니다. 낭독은 기본적으로 꺼져 있고, 켜면 답변의 일부가 Gemini에 전달됩니다. 합성은 공급자 비용이 발생할 수 있는 요청으로 최대 두 문장, 총 200자, PCM 15초, 22초 합성 기한으로 제한합니다. ASR은 최대 45초 PCM과 60초 세션 기한을 사용합니다. 앱 세션은 45분·작업 최대 60개이며 세션당 진행 작업 하나, 서버 전체 진행 작업 세 개입니다. 음성 계층에서 다른 유료 경로를 자동 시도하지 않습니다.

## 연결 계약

- ASR은 [Deepgram Listen v1](https://developers.deepgram.com/reference/speech-to-text/listen-streaming)의 nova-3, ko, linear16 mono, interim_results와 CloseStream을 사용합니다. [언어 표](https://developers.deepgram.com/docs/models-languages-overview)와 [CloseStream 종료 계약](https://developers.deepgram.com/docs/close-stream)을 2026-11-17 KST에 확인했습니다. 브라우저는 약 100 ms PCM을 인증된 순번 POST로 전송하고 SSE에서 임시·확정 텍스트를 받습니다. 키는 WebSocket 헤더에 서버에서만 붙습니다.
- RAG는 기존 '/api/chat/sync'의 native bearer 계약으로 한 개의 user 메시지와 stream=false를 전송합니다. [동기 진입점](../../main/java/com/example/lms/api/ChatApiController.java#L1475), [native 변환](../../main/java/com/example/lms/api/NativeSyncChatRepresentation.java#L94), [owner bearer 경로 문서](../../docs/grokbot-handoff/g2_fast_agent/G2FIX_D6_SYNC_PATH_20261116.md#L10)를 대조했습니다. '/api/chat/stream'의 같은 자격 접근은 확인되지 않았습니다. RAG 답변 전체와 완료 봉투의 검증을 기다린 뒤 합성을 시작합니다. 이 봉투에서 확인할 수 있는 인용 근거가 없으므로 인용을 표시하지 않습니다.
- RAG의 HTTP redirect, 인증·요율 오류, 미완결 또는 fallback 봉투, 요구 형식과 다른 답변은 상태로 표시됩니다. 실제 sync 서비스가 짧은 JSON 형식을 보존하는지와 bearer 유효성은 확인이 필요합니다. 응답 모델과 답변은 소스에서 추정한 값으로 대체하지 않습니다.
- 합성은 Gemini 3.8 Flash-Lite TTS로 처리하며 주제에서 선택한 음성을 사용합니다. 면접과 자전거의 짧은 답변 설정에서는 확인된 답변의 첫 완결 문장만 낭독합니다. PCM은 24 kHz mono signed 16-bit little endian으로 받아 도착하는 즉시 SSE로 전달하며 Web Audio가 순서대로 재생을 예약합니다. 낭독에 실패해도 화면에서 답변과 평가를 읽을 수 있습니다.

- 이용 등급은 Gemini API 키가 속한 Google 프로젝트의 설정에 따릅니다. 접속할 때 합성 모델과 유료 100만 토큰당 단가를 표시합니다. 앱은 2027년 1월 1일 한국 표준시부터 새 유료 단가를 표시합니다. 실제 과금과 적용 시각은 Google이 정합니다. [Gemini API 공식 가격표](https://aistudio.google.com/docs/pricing#gemini-3.8-flash-lite-tts)

브라우저는 접속 응답의 `status.ttsPolicy`를 사용합니다. 가격 옆 날짜는 조회일입니다. 서버가 가격을 제공하지 않으면 단가를 표시하지 않습니다.

## 검증

~~~powershell
node --test tools/interview-voice/profile-settings.test.mjs tools/interview-voice/voice-policy.test.mjs tools/interview-voice/voice.test.mjs tools/interview-voice/gemini-tts.test.mjs
~~~

설정 테스트는 주제별 설정 복원, 잘못되거나 차단된 저장소, 선택적 단가 표시를 확인합니다. 위 명령은 제공자에 연결하거나 과금하지 않습니다. 기존 자동 테스트는 합성 음성 조각과 가짜 Listen 결과, 가짜 sync 응답 및 로컬 연결을 사용합니다. HTTP·WebSocket 헤더, 중간·확정 전사, 명시적 커밋, 순번·취소, 주제별 기억, 면접 프롬프트, 인가, 불완전 응답 차단, G2 줄바꿈 호환성, 첫 PCM 표시를 확인합니다. 2026-11-17에는 별도로 비개인화 문장 한 건이 Gemini Flash-Lite에서 PCM으로 합성되고 Deepgram에서 중간·확정 한국어 전사로 돌아오는 것을 확인했습니다. 실제 RAG bearer 응답, Fold6 마이크, Buds3 Pro 출력은 미검증입니다.

Google은 Gemini API 무료 등급에 개인·민감 정보를 제출하지 않도록 안내합니다. 합성 문장으로 무료 등급을 검증하고, 개인 내용이 포함되는 사용에서는 이용 중인 등급의 데이터 조건을 확인합니다. 앱의 합성 요청은 Interactions 서버 저장을 끄는 `store: false`를 사용합니다. [Gemini API 약관](https://ai.google.dev/gemini-api/terms) · [Interactions 저장 옵션](https://aistudio.google.com/docs/interactions-overview#data-storage-retention)
