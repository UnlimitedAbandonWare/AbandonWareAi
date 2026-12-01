# Coding Rules Index
> SSOT: `docs/agents-rules/coding-rules/`

## 스택별 코딩 룰
- [공통 룰 (COMMON.md)](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/coding-rules/COMMON.md): 모든 언어 및 스택에 공통 적용되는 길이 상한, 주석, 에러 처리, 멀티에이전트 파일 소유권.
- **Java / Spring Boot**: `main/java` 루트 적용. 캡슐화 준수, ad-hoc 문자열 결합 금지, dev.langchain4j 1.0.1 버전 고정.
- **Even G1/G2 Smart Glasses**: `main/java/com/example/lms/g2/` 및 `main/resources/config/g2-agent.properties` 적용. 8초 컷 하드 캡(P95 < 8s), 120~250자 두괄식, 0 URLs, 고속 모델(Luna/Terra) 필수 준수. 상세: `docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md`.
- **Python**: `scripts/` 적용. standalone `-B` 실행 보장, 타입 힌트 권장, subprocess 호출 시 utf-8 인코딩 명시.
- **Frontend / Display**: `main/resources/static/assets/display/` 적용. MRBD 600x600 고정, 렌즈 뷰포트 초과 방지.
