# 08. 검색 엔진 채널 vs 원본 출처 권위도 비교표

- **핵심 원칙**: 검색 엔진(채널) 자체에 고정 신뢰도를 부여하지 않고, 반환된 문서의 **원본 도메인 권위도(1~4순위)**와 **프롬프트·최종 답변 근거 전달 성공 여부**로 평가한다.

## 1. 검색 채널별 실측 특성 비교 (공식 API 사양 및 코드베이스 연동 기준)

| 검색 경로 | 시간/최신성 제어 기능 | 강점 영역 | 한계 및 주의점 | 코드베이스 연동 상태 |
| --- | --- | --- | --- | --- |
| **Brave Search API** | `freshness=pd|pw|pm|py` 및 `YYYY-MM-DDtoYYYY-MM-DD` 정밀 기간 필터 지원 | 영문 공식 기술 문서(`docs.*`), 글로벌 릴리스, 기간 한정 탐색 | 한국어 정부/국내 포털 세부 공고 재현율 상대적 열세 | `BraveSearchService.java` (`BRAVE_API_KEY_FREE` 우선) |
| **Naver Search OpenAPI** | `news.json` / `webkr.json`에서 `sort=sim|date` 정렬 지원 (기간 필터 파라미터 미제공) | 한국어 최신 뉴스·국내 기관 발표 탐색 | `blog.naver.com`·`cafe`·`kin` UGC 혼입 → `AuthorityScorer`에서 T4 하향 필수 | `NaverSearchService.java` (비동기 캐시·중의성 필터) |
| **Codex OAuth Web Search (`live`)** | 에이전트 다단계 질의 재작성 및 본문 확인 | 복합 한국어 고유명사·최신 교차 검증 | 격리 홈(`codex-web-search-home`) 및 OAuth 한도 규율 준수 필요 | `CodexWebSearchService.java` (`default-mode=live`) |
| **Gemini 3.8 Flash Grounding** | Google Search 실시간 그라운딩 | MRBD 스마트 글래스 단문 요약 및 Search Suggestions | 약관상 타 모델 프롬프트/학습 색인 전이 금지 (`DEMO1-CHAT-CORE-ORCHESTRATION.md` §5) | `GeminiGateway.java` (표면 격리 준수) |

## 2. 원본 출처 4단계 권위도 및 전제 검증(Presupposition Guard) 규칙
1. **1순위 (`TIER_1_OFFICIAL`, 가중치 1.00)**: 공식 문서, 제조사(`samsung.com`, `docs.spring.io` 등), 정부기관(`.go.kr`, `.gov`), 원본 논문(`arxiv.org`) → **핵심 사실·출시 여부 확정 유일 근거**
2. **2순위 (`TIER_2_TRUSTED_MEDIA`, 가중치 0.80)**: 신뢰 언론사·전문 기술 매체 → 최신 동향 및 교차 검증
3. **3순위 (`TIER_3_TECH_COMMUNITY`, 가중치 0.55)**: GitHub 이슈, StackOverflow, 전문 기술 블로그 → 실사용 예외 사례 탐색
4. **4순위 (`TIER_4_RUMOR_BLOG_SNS`, 가중치 0.20)**: 일반 블로그(`blog.naver.com`, `tistory`), 카페, SNS, 루머 유출 → **탐색 단서 전용, 단독 사실 단정 금지** (예: "갤럭시 Z 폴드 9 출시 가정" 질의 시 T1 미확인이면 루머 스펙 단정 차단)
