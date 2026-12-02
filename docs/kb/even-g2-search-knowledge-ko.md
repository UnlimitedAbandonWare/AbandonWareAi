# Even G2 검색 및 Knowledge Base

> DOC-TIER: T3 · device=even-g2 · 2026-11-24 KST 공식 지원 문서 확인

## Even AI에서 검색 엔진 고르기

휴대폰의 Even Realities 앱에서 **Settings → Features → Even AI → General → Search engine**으로 이동하여 **Even Search** 또는 **Perplexity**를 고릅니다. Even AI 화면 오른쪽 위의 설정 버튼으로도 같은 화면을 열 수 있습니다. 앱에서 두 엔진 중 하나를 선택하는 기능이 문서화돼 있습니다. 질문마다 두 엔진 사이를 전환하는 동작은 공식 안내에서 확인되지 않습니다. [Even AI 공식 사용법](https://support.evenrealities.com/hc/en-us/articles/14274515708559-Even-AI)

## AbandonWare AI에서 질문에 따라 검색하기

승인된 EvenHub 개발자에게 제공되는 **Agent Configuration**은 휴대폰이 지정한 HTTP 엔드포인트에 질문을 전달하는 기능입니다. 공식 튜토리얼과 Device APIs의 공개 범위에서는 커스텀 에이전트가 Even AI의 검색 엔진 설정을 읽거나 수정하는 방법, 해당 엔진에 검색을 위임하는 메서드, 앱 Knowledge Base가 전달되는 요청 필드를 확인할 수 없습니다. Perplexity Search API는 별도 API 키와 사용량 과금을 적용합니다. [Bring Your Own Agent](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent) · [Even Hub Device APIs](https://hub.evenrealities.com/docs/build/device-apis) · [Perplexity Search API](https://docs.perplexity.ai/docs/search/quickstart)

AbandonWare G2 서버의 로컬 후보에서 `awx.g2.agent.search.mode=AUTO`를 사용합니다. 최신 정보나 공식 출처, 명시적 웹 검색을 요청하면 기존 Brave 및 GraphRAG 근거 수집 경로를 사용합니다. 검색 신호가 없는 계산이나 일반 설명은 Luna에 바로 전달합니다. 근거를 요청한 질문은 검색 결과가 비어도 근거 확인 흐름을 유지합니다. 설정 `OFF`는 검색을 끄고, `FORCE_LIGHT`는 검색을 명시적으로 꺼둔 요청과 연결 테스트를 제외하여 가벼운 검색을 요청합니다. 이 설정은 검증된 G2 소유자 요청의 API 답변 경로에 적용됩니다. [서버 설정](../../main/resources/config/g2-agent.properties) · [G2 파이프라인](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java)

| 원하는 답변 | 이렇게 물어보기 |
| --- | --- |
| 빠른 설명과 계산 | “17 더하기 26은 얼마야?” |
| 최신 정보나 공식 문서가 필요한 답변 | “Even AI의 최신 업데이트에서 검색 설정이 바뀌었는지 공식 문서로 확인해줘.” |
| 웹 검색 없이 받는 설명 | “외부 검색 없이 벡터 검색이 뭔지 두 문장으로 설명해줘.” |

## 휴대폰 Knowledge Base에 자료 추가하기

Knowledge Base 베타는 Even Realities 앱 2.4.0 이상에서 사용할 수 있습니다. 앱의 **Settings → Privacy → Use AI Memory**를 켠 뒤 홈의 **Knowledge Base**에서 별도로 설정합니다. 자료는 **Sources → Files → Add**에서 휴대폰의 파일을 선택한 다음 **Sync now**로 반영합니다. 파일당 한도는 5 MB입니다. 필요한 내용을 Knowledge Base의 **Ask Anything**에 입력하는 방법도 지원합니다. 자동 동기화 설정의 대상은 새 Conversate 기록이며, 클라우드에 백업한 기록은 별도로 선택합니다. [Knowledge Base 공식 안내](https://support.evenrealities.com/hc/en-us/articles/18223261357583-Knowledge-Base-Beta) · [개인화 설정 안내](https://support.evenrealities.com/hc/en-us/articles/16944220979471-Privacy-Notice-for-AI-Personalization-Features)

이 문서에 정리한 공개 설정 정보를 자료로 사용할 수 있습니다. 저장소의 문서와 앱의 Knowledge Base는 각각 저장과 동기화를 확인해야 합니다.
