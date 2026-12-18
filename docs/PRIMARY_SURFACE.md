# Primary Surface Single Source of Truth (SSOT)

> 본 문서는 demo-1 프로젝트의 모든 에이전트(Codex, Devin, Grok Bot, Antigravity)가 서비스 동작 검증 및 부팅 판정 시 기준으로 삼는 주 표면(Primary Surface) 단일 진실 소스입니다.

---

## 1. 정본 주 표면 (Primary Surface)
- **명칭**: 메인 `/chat` 채팅 UI
- **로컬 엔드포인트**: `http://127.0.0.1:18180/chat`
- **공개 배포 엔드포인트**: `https://abandonwareai.kro.kr/chat`
- **수정 기본값 (2026-11-21 사용자 결정)**: LLM, RAG, 모델 라우팅과 면접관·개발자에게 보여줄 채팅 기능은 공개 `/chat`과 그 운영 서버 `18180`을 기준으로 수정하고 검증합니다. 작업 전에 대상 URL, 포트, 현재 릴리스 해시를 확인합니다.
- **런타임 관리 노트 (2026-12-16)**: `Start-RAG.bat`은 기본 `-ManagedMain -MetaDisplay` 모드의 Windows operator entry이고, main/dev/candidate 포트 `18180`/`18190`/`19950`은 `run/g2-runtime/manage.py`가 관리합니다. `manage.py ensure`는 manual-stop·pending-transaction 복구(`manage.py:1646-1666`), 이미 기동 중인 committed 릴리스 확인(`:1667-1673`), 미기동 시 committed 릴리스 재기동(`:1683-1687`)을 수행하며 Start-RAG 전체 계약(새 릴리스 빌드/배포 포함)과 동의어가 아닙니다.
- **역할 및 판정 기준**:
  - 모든 "채팅 작동", "RAG 응답 정상", "모델 스트리밍 검증", "서버 부팅 완료" 판정은 반드시 본 `/chat` 엔드포인트의 응답 결과(HTTP 200, SSE 스트리밍, RAG 프롬프트 빌드 정상)를 기준으로 판정합니다.

### 개발자·면접 시연에서 확인할 모델 선택

1. 메인 `/chat`에서 설정을 저장하지 않은 새 대화와 기존 모델 선택이 있는 대화를 각각 엽니다. 새 대화의 선택 후보는 서버 카탈로그를 확인한 뒤 적용되며, 기존 대화에서는 사용자가 선택한 값을 우선합니다.
2. 자동, 선호, 고정 모드에서 같은 합성 질문을 보내고 요청 모델, 실제 응답 모델, 최종 응답 도착을 각각 기록합니다. 자동은 라우터가 후보를 선택하고, 선호 모드는 선택한 모델과 폴백을 허용하며, 고정 모드는 모델 선택을 강제하는 요청을 보냅니다.
3. 소스 회귀는 프로젝트 루트에서 `node scripts/chat_model_picker_behavior_tests.cjs`와 `node scripts/chat_wait_routing_tests.cjs`로 재현합니다. 두 명령은 카탈로그·사용자 선택 우선순위, 요청 페이로드, 완료 표시를 합성 데이터로 확인합니다. 배포 증거에는 메인 화면의 릴리스 해시와 같은 요청의 실제 모델·SSE 완료를 별도로 기록합니다.

---

## 2. 보조/디버그 전용 표면 (Auxiliary / Debug Surface)
- **인터뷰 페이지**: `static/assets/interview/*` (`http://127.0.0.1:18180/interview` 등)
- **디버깅 서버**: `18190`의 로컬 시연 인스턴스입니다. `/debug/studio`와 인터뷰 도구는 재현과 시연에 사용합니다. 디버깅 서버 작업이 요청된 경우에 이 인스턴스를 수정 대상으로 선택합니다.
- **규정**:
  - 로컬 디버그 및 내부 데이터 확인용 보조 도구입니다.
  - 인터뷰 페이지의 성공 여부나 레이아웃만으로 메인 표면(/chat)의 정상 동작을 갈음하거나 최종 배포 판정의 근거로 사용할 수 없습니다.

---

## 3. 스마트 안경 HUD 렌더링 표면 (Wearable Secondary Surface)
- **타겟 규격**: Meta Ray-Ban Display (MRBD) 우안 단안 600×600 LCOS HUD
- **엔드포인트**: `http://127.0.0.1:18180/assets/display/meta/index.html?preview=1` (또는 Netty 18182 포트의 해당 MRBD surface)
- **규칙**:
  - T0 불변 앵커: 600×600 고정 뷰포트, 글자 수 280자 제한, URL 0개(제목/사이트명 텍스트만 표시).
  - 웹 링크 삽입 금지 및 다크 배경(`#000`) 고정.
