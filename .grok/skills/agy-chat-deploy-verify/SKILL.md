---
name: agy-chat-deploy-verify
description: >-
  Use when Grok Bot runs or judges the end-to-end /chat deploy-verify cycle
  on demo-1 — focused build, safe port-owner restart on 18180, loopback
  actuator health, live https://abandonwareai.kro.kr/chat browser check.
  Port of .agents/skills/demo1-chat-deploy-verify · 배포 검증
---

# /chat 배포-검증 사이클 (Grok 포트)

`main/java`·`main/resources` 변경을 소유권이 확인된 관리형 런타임(main `18180`, mgmt `18181`, netty `18182`; dev `18190`; candidate `19950`)에 반영하고 공개 `/chat`까지 증명하는 표준 순서다. Primary surface 판정은 `docs/PRIMARY_SURFACE.md`의 `/chat` 하나다 — 로컬 `http://127.0.0.1:18180/chat`, 공개 `https://abandonwareai.kro.kr/chat`. Interview 페이지(`static/assets/interview/*`)는 로컬 디버그 전용 보조 증거이며 메인 서피스 판정이 아니다.

## 4단계 요약

1. **빌드·후보 검증** — `python -B scripts/chat_patch_verify_cycle.py`: 포커스 테스트 + `:bootJar` + 격리 후보(`19950`) 해시·헬스. 전체 `:test` 단독 실행 금지.
2. **포트 소유주 재기동** — `python -B scripts/safe_service_port_ctl.py`: `run/g2-runtime/manage.py`(actions `status|capture|snapshot|candidate|promote|dev|ensure|refresh-dev`)의 identity-verified owner(PID+생성시각+명령 해시)만 교체한다. `caddy.exe`는 `NEVER_RESTART` — 건드리지 않는다.
3. **액추에이터 헬스** — `http://127.0.0.1:18181/actuator/health`와 `/actuator/info` `buildId`(loopback 전용)를 `manage.py status` 수령인(`main.json`, `current.json`)과 대조한다. `503`은 degraded로 기록하고 `UP`으로 재기재하지 않는다.
4. **라이브 브라우저 검증** — `node scripts/chat_public_browser_verify.mjs`: `https://abandonwareai.kro.kr/chat`을 실브라우저(Playwright)로 확인한다. 모델 선택은 `demo1-test-model-policy`를 따른다.

## 불변 조건

- `.env*`·`.secrets`·`auth.json`·credentials 열람·출력·복사 금지. PID 재사용은 종료 권한이 아니다.
- 이 루트 소유가 명령줄·수령인으로 확인된 PID만 종료한다. `Start-RAG.bat`/`Close-RAG.bat`는 이 분리 관리 구성의 명령이 아니다.
- `401/403/429`는 재시도 없이 `access-boundary`로 기록하고 그 호출을 중단한다.
- 스크립트가 없거나 한 단계를 못 돌렸으면 그 단계 `NOT_RUN`+사유이며 전체 PASS가 아니다.
- 장기 실행 프로세스를 (재)시작하면 완전 분리(`Start-Process -RedirectStandardOutput/-RedirectStandardError -WindowStyle Hidden` 또는 schtasks)하고 spawn한 세션을 끝낸 뒤 STATUS를 출력한다.

세부 플래그·증거 위치·장애 분류는 원본 스킬의 `.agents/skills/demo1-chat-deploy-verify/references/cycle.md`를 따른다.
