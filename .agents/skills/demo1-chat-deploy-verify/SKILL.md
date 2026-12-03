---
name: demo1-chat-deploy-verify
description: "Use when running or judging the end-to-end /chat deploy-verify cycle on demo-1 — focused build, safe port-owner restart on 18180, loopback actuator health, live https://abandonwareai.kro.kr/chat browser check · 배포 검증"
---

# /chat 배포-검증 사이클

`main/java`·`main/resources` 변경을 소유권이 확인된 관리형 런타임(main `18180`, mgmt `18181`, netty `18182`; dev `18190`; candidate `19950`)에 반영하고 공개 `/chat`까지 증명하는 표준 순서다. Primary surface 판정은 `docs/PRIMARY_SURFACE.md`의 `/chat` 하나다.

## 4단계 요약

1. **변경 분석·신선도·후보 검증** — 로컬 개발 사이클은 단일 진입점 `python -B scripts/codex_triage_cli.py spring cycle-dry-run --paths <changed> --port <N> --json`으로 `ChangeClassifier` 등급(`NONE/STATIC/SPRING`), 입력 지문 재사용(`artifactReuse.reuseAllowed`), `jarVerdict` vs `classesVerdict`를 먼저 확인한다. `build_freshness_probe.py --warn-only`의 exit `0`은 진단용일 뿐이며 실제 신선도 판정은 `freshnessPassed == true`(`--artifact-kind jar`)로만 인정한다. 격리 검증은 `agent_port_lease.py acquire` + `python -B scripts/smoke_isolated_jar.py`(임시 포트)로 수행하고, 중앙 `/chat` 릴리스만 `python -B scripts/chat_patch_verify_cycle.py`를 사용한다(전체 `:test` 단독 실행 금지).
2. **포트 소유주 확인·재기동** — `python -B scripts/codex_triage_cli.py spring port-owner --port <N> --json`으로 타 에이전트 리스 여부를 먼저 확인한 뒤, `python -B scripts/safe_service_port_ctl.py`(임시 리스 포트 종료는 `--owner <id> --allow-leased-port`, 운영 `18180` 교체가 필요한 경우에만 `run/g2-runtime/manage.py` identity-verified owner 교체)로 처리한다. `caddy.exe`는 `NEVER_RESTART` — 건드리지 않는다.
3. **액추에이터 헬스** — `http://127.0.0.1:18181/actuator/health`와 `/actuator/info` `buildId`(loopback 전용)를 `manage.py status` 수령인(`main.json`, `current.json`)과 대조한다. `503`은 degraded로 기록하고 `UP`으로 재기재하지 않는다.
4. **라이브 브라우저 검증** — `node scripts/chat_public_browser_verify.mjs`: `https://abandonwareai.kro.kr/chat`을 실브라우저(Playwright)로 확인한다. 모델 선택은 `demo1-test-model-policy`를 따른다.

## 불변 조건

- `.env*`·`.secrets`·`auth.json`·credentials 열람·출력·복사 금지. PID 재사용은 종료 권한이 아니다.
- 이 루트 소유가 명령줄·영수증으로 확인된 PID만 종료한다. 기본 `Start-RAG.bat`는 관리자의 `ensure`로 검증된 운영 릴리스를 유지하거나 복구한다. 소스 배포와 관리형 JVM 교체는 중앙 검증 사이클에서 수행하며 `Close-RAG.bat`는 레거시 실행용이다.
- `401/403/429`는 재시도 없이 `access-boundary`로 기록하고 그 호출을 중단한다.
- 스크립트가 없거나 한 단계를 못 돌렸으면 그 단계 `NOT_RUN`+사유이며 전체 PASS가 아니다.

세부 플래그·증거 위치·장애 분류는 [references/cycle.md](references/cycle.md)를 따른다.

## 영속 브라우저 프로필 재사용 및 검증 영수증 연계

- 기본 익명 공개 `/chat` 검증 외에 기존 로그인 세션 유지 확인이 필요한 경우 `node scripts/chat_public_browser_verify.mjs`에 `--user-data-dir var/vibe-browser-profiles/<surface>`(또는 `--storage-state`, 루프백 `--cdp-url`, `--browser-channel chrome`)를 비관리자 권한으로 전달해 `report.operatorAuth`(`SESSION_REUSED` / `REAUTH_REQUIRED`)를 관측한다.
- 웹/UI 변경 검증 완료 시 `scripts/browser_verify_receipt.py record/validate` 영수증을 함께 남기고, 클라이언트 브라우저 장애 시 `handoff-plan`으로 Codex Desktop ↔ Antigravity Desktop 준법 인계를 수행한다. 공통 절차: [demo1-vibe-browser-auth](../demo1-vibe-browser-auth/SKILL.md).

