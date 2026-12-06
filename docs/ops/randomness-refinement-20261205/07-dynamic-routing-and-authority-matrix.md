# 07. 동적 모델·검색·도구 선택 기준표 (5축 분류 체계)

- **5대 판단 축**: 복잡도(`complexity`), 최신성(`recency`), 불확실성(`uncertainty`), 실패 비용(`failure_cost`), 근거 요구 수준(`evidence_need`)
- **핵심 교정**: `RouterPolicy.java:127`의 `maxTokens >= 280` 단독 승격(`R-TOKEN-CAP-PROMO`)을 폐기하고, 사용자 명시 모델(`explicit_user_model`)은 임의 대체하지 않음(401/403/429 차단 시 무재시도 및 사유 기록).

| 요청 유형 | 권장 실행 경로 | 기본 모델 티어 | 웹 검색 | GraphRAG | T1 공식 필수 |
| --- | --- | --- | :---: | :---: | :---: |
| 인사 (`안녕하세요` 등) | `DIRECT_FAST_REPLY` | `LIGHT` | OFF | OFF | OFF |
| 간단한 문장 교정 | `LIGHT_REASONING_DIRECT` | `LIGHT` | OFF | OFF | OFF |
| 일반적인 개념 설명 | `PRIOR_KNOWLEDGE_FIRST_OPTIONAL_CHECK` | `LIGHT` | 조건부 | OFF | OFF |
| 최신 제품·뉴스·정책 (미출시 가정 포함) | `FRESHNESS_CHECK -> TIER1_OFFICIAL_SEARCH -> CROSS_VERIFY` | `MEDIUM` | **ON** | OFF | **ON** |
| 복잡한 기술적 질문 | `DEEP_REASONING -> OFFICIAL_DOCS_VERIFICATION` | `HIGH_SOL` | **ON** | **ON** | **ON** |
| 단순 소스 수정 | `SCOPED_CODING_AGENT_WITH_FOCUSED_TEST` | `MEDIUM_DEVIN` (`swe-2-1-max`) | OFF | OFF | OFF |
| 아키텍처 변경 | `SOL_DESIGN -> DEVIN_DISJOINT_IMPL -> SOL5_VERIFY` | `HIGH_SOL` (`gpt-6.2-sol`) | 조건부 | **ON** | **ON** |
| 원인 불명의 장애 | `HYPOTHESIS -> COUNTEREXAMPLE_PROBE -> STAGED_VERIFY` | `HIGH_SOL` (`gpt-6.2-sol`) | OFF | **ON** | OFF |
| 고위험 변경 | `PLAN -> ISOLATED_WORKTREE -> REGRESSION -> INTEGRATE` | `HIGH_SOL` (`gpt-6.2-sol`) | 조건부 | **ON** | 조건부 |
