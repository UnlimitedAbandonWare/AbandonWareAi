# AbandonWareAi 8대 기억 신호 시너지 피드 (`surface=all`)

- 정본 카탈로그: `docs/kb/historical-dev-knowledge-catalog.json` (`54건`, 시크릿 0건)
- 주의: GitHub 반영만으로 GPT Pro/DOT 내부 메모리가 자동 갱신되지 않으므로 이 문서와 `GITHUB_MEMORY_HUB.ko.md`를 진입점으로 사용한다.

## 1. 기술적 기억 (구현 구조·메커니즘) (37건)
- **HK-INVARIANT-LANGCHAIN4J-101-PROMPTBUILDER** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `AGENTS.md`): build.gradle.kts의 모든 dev.langchain4j 의존성은 1.0.1로 핀닝하며(임베딩 전용 1.0.1-* 예외 외 OpenAI 어댑터 포함 상향... *(재검증: 사전 승인된 dependency-compat 검증 브리프와 집중 빌드·실행 테스트...)*
- **HK-202612-LOOPBACK-OAUTH-SOL62-STANDING-AUTH** (`IMMEDIATE_REUSE/current`, commits `70b442fb`, ref `AGENTS.md`): 소유 루프백 환경에서 임시 운영자·일반 로그인·기존 승인 ChatGPT OAuth 연결 및 SOL 6.2/Devin 종단 수락 검증은 추... *(재검증: AGENTS.md 루프백 OAuth 상시 승인 정책이나 OAuth 등록 경로 변경 시.)*
- **HK-202612-GITHUB-3TIER-EXTERNAL-MEMORY** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `docs/kb/GITHUB_MEMORY_HUB.ko.md`): 1단계 핵심 기억(GITHUB_MEMORY_HUB.ko.md, .ai-context/INDEX.md) -> 2단계 상세 기억(historical-dev-knowledge-catalog.json, CDR-01..09, DO... *(재검증: 작업 브랜치 전환 또는 신규 AI 클라이언트/커넥터 도입 시.)*

## 2. 판단 기억 (채택·보류·철회 이유 및 조건) (46건)
- **HK-INVARIANT-LANGCHAIN4J-101-PROMPTBUILDER** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `AGENTS.md`): build.gradle.kts의 모든 dev.langchain4j 의존성은 1.0.1로 핀닝하며(임베딩 전용 1.0.1-* 예외 외 OpenAI 어댑터 포함 상향... *(재검증: 사전 승인된 dependency-compat 검증 브리프와 집중 빌드·실행 테스트...)*
- **HK-202612-TRACE-REUSE-618-DEDUPE** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `docs/ops/agy5-parallel-20261206/REPORT.md`): AGY5 조사에서 89개 플랜 1,417개 태스크 중 618건의 중복 목표가 확인됐다. scripts/orch/trace_reuse_index.py는 goal·context·... *(재검증: 입력 목표·소스 바이트·수락 조건·소유권 상태 중 하나라도 변...)*
- **HK-202612-LOOPBACK-OAUTH-SOL62-STANDING-AUTH** (`IMMEDIATE_REUSE/current`, commits `70b442fb`, ref `AGENTS.md`): 소유 루프백 환경에서 임시 운영자·일반 로그인·기존 승인 ChatGPT OAuth 연결 및 SOL 6.2/Devin 종단 수락 검증은 추... *(재검증: AGENTS.md 루프백 OAuth 상시 승인 정책이나 OAuth 등록 경로 변경 시.)*

## 3. 정량 기억 (성능 측정·비교 조건) (23건)
- **HK-202612-TRACE-REUSE-618-DEDUPE** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `docs/ops/agy5-parallel-20261206/REPORT.md`): AGY5 조사에서 89개 플랜 1,417개 태스크 중 618건의 중복 목표가 확인됐다. scripts/orch/trace_reuse_index.py는 goal·context·... *(재검증: 입력 목표·소스 바이트·수락 조건·소유권 상태 중 하나라도 변...)*
- **HK-202612-BM25-SPARSE-RRF-DEFER** (`IMMEDIATE_REUSE/current`, commits `bd8763d9, e12c61e7`, ref `docs/RAG_SPARSE_STATUS.md`): 84개 저장 순위 재현에서 Dense Recall@10 95.24%·MRR@10 0.8161인 반면 동일 비중 RRF(k=60)는 94.05%·0.6964(6승 29패 49무), Lucen... *(재검증: 버전·접근 범위가 정렬된 색인과 >=30개 독립 트리거 질의에서 정...)*
- **CDR-09** (`IMMEDIATE_REUSE/current`, commits `-`, ref `-`): Progressive SKILL.md disclosure, retired jev-tool-router excluded, 2MiB UAW tail scan, and <=1600B/<=379B selective rationale. *(재검증: Canonical skill sync budget, UAW session scale, or coordinator liveness contract changes.)*

## 4. 경험 기억 (반복 오류·검증된 해결책) (18건)
- **HK-202612-RULE-SLIMMING-CONTEXT-PACK** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md`): 항상-온 규칙을 3,077B->1,176B로 슬림화하고 build_codex_context_pack(<=200줄, <=12KB)을 도입했다. 90일 원격측정(표본 60/685...
- **HK-202612-KB-60-BULK-UPSERT-RETRACTION** (`FAILURE_LESSON_PRESERVE/current`, commits `7491f893`, ref `docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md`): 승인 문서 10건(60섹션)을 공유 Pinecone 인덱스에 일괄 적재하자 전용 38문항 Recall@10은 0.7895가 됐으나 회귀 60문항...
- **HK-202612-JOURNAL-COMMIT-LINK-GAP** (`FAILURE_LESSON_PRESERVE/current`, commits `7491f893`, ref `docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md`): 4,608건의 codex-autonomy 저널 중 verified는 2,046건이나 커밋 SHA가 기록된 건은 14건(0.68%, 전체 21건 중 partial 2건 포함)...

## 5. 관계 기억 (클래스·파이프라인 연결) (23건)
- **HK-202612-PORTFOLIO-INTERVIEW-DEFENSE-PACK** (`IMMEDIATE_REUSE/current`, commits `1dc7f554, 7491f893`, ref `docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`): 답변별 [W1] 출처 계보, GraphRAG 권한·리비전 2-hop witness 압축, SSE 취소·재접속, G2 기한 차단·전환 비용 불변성에... *(재검증: 공개 main 후보 패치 통합 또는 신규 E2E 실모델 수락 결과가 추가될...)*
- **HK-202612-GITHUB-3TIER-EXTERNAL-MEMORY** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `docs/kb/GITHUB_MEMORY_HUB.ko.md`): 1단계 핵심 기억(GITHUB_MEMORY_HUB.ko.md, .ai-context/INDEX.md) -> 2단계 상세 기억(historical-dev-knowledge-catalog.json, CDR-01..09, DO... *(재검증: 작업 브랜치 전환 또는 신규 AI 클라이언트/커넥터 도입 시.)*
- **HK-202612-CODEX-CONDITIONAL-RECALL-HANDOFF** (`IMMEDIATE_REUSE/current`, commits `70b442fb`, ref `docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md`): Codex Desktop은 CONTEXT_PACK(<=12KB)과 dev_knowledge_catalog.py conditional-recall(~7ms 1차)을 기본 사용하고, 커밋 이력·해시 질... *(재검증: orchestra_paste --continuation 스키마나 Carbon/Codex 역할 전환 임계치(<30%)...)*

## 6. 인계 기억 (완료·미완료·다음 실행 조건) (36건)
- **HK-202612-TRACE-REUSE-618-DEDUPE** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `docs/ops/agy5-parallel-20261206/REPORT.md`): AGY5 조사에서 89개 플랜 1,417개 태스크 중 618건의 중복 목표가 확인됐다. scripts/orch/trace_reuse_index.py는 goal·context·... *(재검증: 입력 목표·소스 바이트·수락 조건·소유권 상태 중 하나라도 변...)*
- **HK-202612-PORTFOLIO-INTERVIEW-DEFENSE-PACK** (`IMMEDIATE_REUSE/current`, commits `1dc7f554, 7491f893`, ref `docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`): 답변별 [W1] 출처 계보, GraphRAG 권한·리비전 2-hop witness 압축, SSE 취소·재접속, G2 기한 차단·전환 비용 불변성에... *(재검증: 공개 main 후보 패치 통합 또는 신규 E2E 실모델 수락 결과가 추가될...)*
- **HK-202612-LEASE-CONFLICT-AUTOFLOW-BOUNDARY** (`IMMEDIATE_REUSE/current`, commits `70b442fb`, ref `.agents/skills/demo1-lease-conflict-autoflow/SKILL.md`): lease_conflict_autoflow.py scan에서 타 세션 live lease가 탐지된 경로는 편집·스테이징을 보류하고(force-release·삭제 금... *(재검증: lease_conflict_autoflow.py 또는 agent_scope_lease.py 잠금 프로토콜 변경 시.)*

## 7. 회귀 방지 기억 (오복원 위험·차단 기준) (20건)
- **HK-INVARIANT-LANGCHAIN4J-101-PROMPTBUILDER** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `AGENTS.md`): build.gradle.kts의 모든 dev.langchain4j 의존성은 1.0.1로 핀닝하며(임베딩 전용 1.0.1-* 예외 외 OpenAI 어댑터 포함 상향... *(재검증: 사전 승인된 dependency-compat 검증 브리프와 집중 빌드·실행 테스트...)*
- **HK-202612-TRACE-REUSE-618-DEDUPE** (`IMMEDIATE_REUSE/current`, commits `7491f893`, ref `docs/ops/agy5-parallel-20261206/REPORT.md`): AGY5 조사에서 89개 플랜 1,417개 태스크 중 618건의 중복 목표가 확인됐다. scripts/orch/trace_reuse_index.py는 goal·context·... *(재검증: 입력 목표·소스 바이트·수락 조건·소유권 상태 중 하나라도 변...)*
- **HK-202612-LOOPBACK-OAUTH-SOL62-STANDING-AUTH** (`IMMEDIATE_REUSE/current`, commits `70b442fb`, ref `AGENTS.md`): 소유 루프백 환경에서 임시 운영자·일반 로그인·기존 승인 ChatGPT OAuth 연결 및 SOL 6.2/Devin 종단 수락 검증은 추... *(재검증: AGENTS.md 루프백 OAuth 상시 승인 정책이나 OAuth 등록 경로 변경 시.)*

## 8. 학습 기억 (면접·포트폴리오 검증 자산) (9건)
- **HK-202612-PORTFOLIO-INTERVIEW-DEFENSE-PACK** (`IMMEDIATE_REUSE/current`, commits `1dc7f554, 7491f893`, ref `docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`): 답변별 [W1] 출처 계보, GraphRAG 권한·리비전 2-hop witness 압축, SSE 취소·재접속, G2 기한 차단·전환 비용 불변성에... *(재검증: 공개 main 후보 패치 통합 또는 신규 E2E 실모델 수락 결과가 추가될...)*
- **HK-202612-KB-60-BULK-UPSERT-RETRACTION** (`FAILURE_LESSON_PRESERVE/current`, commits `7491f893`, ref `docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md`): 승인 문서 10건(60섹션)을 공유 Pinecone 인덱스에 일괄 적재하자 전용 38문항 Recall@10은 0.7895가 됐으나 회귀 60문항...
- **HK-202610-P6-VECTOR-CHECKPOINT** (`IMMEDIATE_REUSE/current`, commits...