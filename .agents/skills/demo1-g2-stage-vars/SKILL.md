---
name: demo1-g2-stage-vars
description: G2 안경에서 안 보임, 답 왔나, 어떤 빌드가 돌고 있나를 단계 이벤트와 빌드 footer로 진단한다. 현재 실행의 bridge, 요청별 서버 답변, 렌더, ehpk/qr 출처와 버전 확인에 사용한다.
---

# G2 현재 단계 진단

외부 API 호출 없이 기존 로그와 footer를 읽는다. 현재 세션의 `bridge_ready`, 같은 `reqId`의 `request_sent`·`server_answer_received(reqId)`·`render_called`·`render_ok`, 빌드 `source(ehpk|qr)`와 `version`만 확인한다. 다른 요청이나 빌드의 이벤트를 합쳐 성공으로 판정하지 않는다.

프로젝트 루트에서 사용하는 명령:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\g2_stage_status.ps1 -Last 3
```

현재 reader는 `-LogPath`가 필수다. 실행 전 확인된 실제 stage JSONL 파일 또는 디렉터리 경로를 해당 인수로 추가한다. 경로가 확인되지 않으면 실행을 보류하고 `evidence_needed: stage 로그 경로`와 `NOT_RUN`을 보고한다. 경로를 추측하거나 필수 입력 프롬프트에서 대기하지 않는다.

| 현재 관측 | 판정 | 다음 확인 |
|---|---|---|
| `bridge_ready` 없음 | 브리지 미준비 또는 앱 미실행 의심 | 현재 세션 로그 수집 여부와 앱 실행 확인. 이벤트 누락만으로 원인 확정 금지. |
| 같은 `reqId`에 `request_sent`만 있음 | 네트워크·서버 응답 경계 의심 | 해당 요청의 도달·응답 여부 확인. 서버 답변 수신을 추정하지 않음. |
| `server_answer_received` 있음, `render_ok` 없음 | 렌더 경계 문제 의심 | 같은 `reqId`의 `render_called` 유무 및 `render_fail` 확인. 호출됨과 성공을 구분. |
| footer의 `source`와 `version` 관측 | `ehpk` 또는 `qr` 실행 빌드 식별 | footer와 해당 세션 이벤트의 출처·버전 비교. 누락·불일치는 `UNKNOWN`. |

`render_ok`는 앱 렌더 성공 신호이며 실제 안경에 보였다는 증거는 별도다. 로그가 비었거나 텔레메트리 미배포라면 상태는 `UNKNOWN`이다. 결과에는 단계별 관측 여부, 요청별 일치 여부, 출처·버전, 판정과 다음 확인 하나만 남긴다. 비밀값이나 원문 답변을 출력하지 않는다. 읽기 진단에 서버 재시작·SDK 교체·배포를 추가하지 않는다.

상세 지식은 KB 포인터만 사용한다:

- QR 실행·브리지: [G2 local testing](../../../docs/kb/g2-evenhub-local-testing-2026-11-04.md)
- ehpk 패키지·업로드: [G2 Even Hub upload](../../../docs/kb/2026-11-04-g2-evenhub-upload.md)

스킬 설치 검증과 실기 진단 결과를 분리해 보고하며 실행하지 않은 검증은 `NOT_RUN`으로 남긴다.
