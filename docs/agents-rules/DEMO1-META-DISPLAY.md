<!-- moved-from: AGENTS.md L181-L185 sha256=a94d23b0f8cf2194c6bdff4d1c5c9bbec6fb6909e37382327716d0f3d771dd7b movedAt=2026-10-04T02:47:32.936911+00:00 -->
<!-- BEGIN DEMO1-META-DISPLAY -->
## Meta Ray-Ban Display Tasks
- Meta Display webapp / Display-to-RAG implementation -> `$demo1-meta-display-webapp` (`.agents/skills/demo1-meta-display-webapp/SKILL.md`); continuation via `.agents/skills/demo1-meta-display-webapp/scripts/next_step.py --root .`. Display roles: `$demo1-meta-display-resume` (intake/status), `$demo1-meta-display-sync-client` (E1/E2 + tests), `$demo1-meta-display-verification` (E3/E4 live proof) — keep local client, real sync, Simulator, public HTTPS, hardware proof separate.
- Lens content -> `$demo1-meta-display-simple-caption` (proven display-test-01 surface); mic/controls/settings on Fold6/web; ACK/CONNECTED is not lens proof; never mix DAT, official Web App, and custom relay fixes in one change. Java/Spring edits reaching live -> `$demo1-dev-reload` + DEMO1-SPRING-VIBE-RELOAD.
<!-- END DEMO1-META-DISPLAY -->

## 제품별 답변 공개 정책 (2026-10-25, append-only)
- 최신 사용자 계약: 안경과 휴대폰 동반 화면은 생성 중 핵심 답변을 점진 표시하고 URL·검색 스니펫·내부 진단을 숨긴다. 메인 `/chat`은 별도 정책으로 출처 URL·안전한 진단을 유지한다. 발화 종료·대화 연속성·카메라 모드를 보존하며, 비밀값·원시 추론은 모든 화면에서 숨긴다. 정책 행렬·실제 생성 스트리밍 판정·검증/배포 체크는 [DEMO1-PRODUCT-SURFACE-POLICY.md](DEMO1-PRODUCT-SURFACE-POLICY.md)를 따른다. 현재 코드 앵커와 구현 공백은 해당 문서 §5에 구분한다.
