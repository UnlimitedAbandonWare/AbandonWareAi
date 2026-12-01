# API 문서 조사 기록

조사일 2026-11-28 KST. 활성 Gradle main, 별도 MCP 소스셋, 앱의 Spring scan·등록, 기존 APIKit 및 개발 조사 도구를 검사했다. UAW.txt는 후보를 찾는 데 사용했다. 소스에 호출 구현이 있는지, 설정·shim인지, 공급자가 기능을 지원하는지, 지금 실제로 성공하는지는 독립 관측이다.

## 조사 경계

- Java의 HTTP client·WebSocket·Bolt, 외부 provider manifest·selector, 검색 결과 parser, Node 음성 sidecar의 Java 래퍼, MCP/CLI 등록과 진단 진입점을 포함했다.
- 프로젝트 자체 컨트롤러는 외부 서비스 또는 에이전트 작업과 맞닿은 경계만 선별했다. 참고·백업·비밀 저장소의 값과 사용자별 vendor 계정 정보는 조사 범위에 포함하지 않았다.
- Perplexity Search/Sonar는 공식 상품을 확인했으나 조사한 프로젝트의 활성 호출 경로를 찾지 못해 제품 인벤토리에서 제외했다. Bing의 호환 shim은 퇴역 상태로 기록했다. [Perplexity Search](https://docs.perplexity.ai/api-reference/search-post)

## 검증 범위

| 검사 | 확인 조건 | 관측 |
|---|---|---|
| 1. 소스와 색인 | 각 profile의 source line, 제공자 문서 앵커, fallback ID 검사 | [profiles.json](profiles.json)과 provider 카드 |
| 2. 공식 원본 | OpenAPI·AsyncAPI·JSON Schema 구조 및 로컬 파일 해시 일치 | [원본 8개 명세 영수증](schemas/official-snapshots.json) |
| 3. 내부 예제 | 모든 예제의 JSON 구조 및 필요한 필드. 예제는 합성 데이터 | [예제](schemas/wire-examples.json), [프로젝트 스키마](schemas/project-wire.schema.json) |
| 4. Java/도구 계약 fixture | JEV Java fixture, AWX MCP와 APIKit 분류 테스트 | 선별 17건 통과. 38건 APIKit fixture 별도 통과. 음성·검색·임베딩의 실제 계정 호출 근거는 미관측. |
| 5. 갱신 | 기존 watcher fixture, 실제 공개 문서 확인과 TTL | fixture 16건 통과. TTL 10개, 만료 0. 기존 도구로 OpenAI/Gemini 공개 문서를 가져와 이번 작업의 로컬 SQLite에 구조·버전 알림을 기록. |
| 6. 로컬 서비스 | 18180의 이미 실행 중인 서비스에 GET. 상태 코드만 저장 | `/chat` 200, cloud-model/embedding 진단 403. 인증이 필요한 두 경로는 한 번씩만 확인. 생성·검색 요청은 실행하지 않았다. |
| 7. 실제 제공자 | 해당 작업의 성공과 호출 주체를 확인 | 공개 MediaWiki 직접 검색 200, 결과 1개. 로컬 Ollama 11434·11435 `/api/tags` 각각 200 및 모델 8개. 제품 경유 MediaWiki 추출, 모델 생성·임베딩 및 인증 필요 외부 호출은 미관측. 유료 product API 호출 0건. |
| 8. Sol 교차검증 | 설계와 실제 문서 독립 확인 | 두 Sol 세션의 설계 및 독립 검수 완료. 독립 검수로 Deepgram, Neo4j, JEV/MCP 계약을 수정했다. 공통 와이어 예제는 18개를 독립 검토한 뒤 25개로 확장하고 전체 스키마를 재검사했다. |
| 9. Devin fleet | 정확한 20 run ID와 native 시작, 결과, acceptance 입증 | 20개 Free-only 읽기 전용 역할을 등록했다. 큐 상태 및 완료 건수는 [fleet manifest](../../../var/api-knowledge-20261128/fleet-manifest.json)와 마지막 검증 영수증을 확인한다. |

## 실행 영수증

[작업 계획](../../../var/api-knowledge-20261128/fleet-plan.json) · [fleet manifest](../../../var/api-knowledge-20261128/fleet-manifest.json) · [정확한 ID 상태 관측](../../../var/api-knowledge-20261128/fleet-observation.json) · [인수 체크포인트](../../../var/api-knowledge-20261128/state.md) · [API 문서 검증기](../../../var/api-knowledge-20261128/validate-docs.py)

모델 역할은 합의한 분담대로 4/4/3/3/3/2/1이다. 등록과 실제 실행을 구별하며 결과로 도착한 근거만 수용한다. 공개 사이트에서 문서와 스키마를 조회한 동작은 인증이 필요한 운영 호출과 독립이다.

이전 검증에서 발견한 문서 유지보수 위키의 소스 해시 불일치는 이번 레거시 정리에서 원본 및 함수 위치와 함께 재검증했다. 현재 API 인벤토리는 65개이며 내부 와이어 예제는 23개다. 이전 인수 체크포인트는 해당 회차의 관측으로 보존한다.
