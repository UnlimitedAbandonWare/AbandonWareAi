# R7 표시 흐름 지시서 및 실행 계약

Contract ID: DEMO1-DISPLAY-FIVE-HOUR-20261015-R7

ProjectRoot: `C:\AbandonWare\demo-1\demo-1\src`

Goal: 승인된 2026-10-15 11:07~16:07 KST Display 작업에서 R7 표시 흐름만 담당한다. 실제 제품 모듈의 합성 RED를 확인하고 최소 GREEN으로 첫 유용 표시 이벤트의 정확성을 고친다. 사용자 속도 개선의 참고 근거로 제공하며 실제 기기 속도 개선으로 표현하지 않는다.

file:line:

- `main/resources/static/assets/display/display-focus-flow.js:70` — 첫 글자 표시 이벤트.
- `main/resources/static/assets/display/display-focus-flow.js:71` — overflow 줄 이동이 끝난 뒤 첫 유용 표시 이벤트를 발행하는 최소 수정.
- `main/resources/static/assets/display/display-focus-flow.js:77` — 줄 이동 완료 후 presentation_done 경계.
- `src/test/js/display-focus-flow.test.cjs:294` — stable nonterminal/final 두 경우의 가려진 마지막 문장부호 RED 회귀테스트.
- `tools/nova-render-flow-audit-20261015/flow-witness.cjs:1` — 보존 preimage와 현재 전체 제품 모듈 비교. 가짜 RAF·폭·높이이며 실렌즈 측정이 아니다.

WP:

1. INITIAL_LANE_MAP의 R7 두 제품/테스트 파일만 intent·native target lease로 소유 확인한다.
2. 기존 focused baseline을 실행하고 RED 두 경우를 기록한다.
3. 유용 표시 이벤트 조건 한 곳만 변경한다. 실제 글자 간격·기본 설정·완료·첫 글자 경로는 유지한다.
4. 동일 focused 검사 GREEN, hash-bound checkpoint 및 diff를 남긴다.
5. 독립 근거와 Downloads 지시서를 남기고 공용 wiki/STATUS 갱신은 조정 writer에게 인계한다.

Acceptance:

- baseline 35/35; RED 37개 중 두 새 검사 실패; GREEN 37/37, 실제 runId/exit 및 Node 로그를 확인한다.
- 4줄 창 아래 5번째 줄에 문장부호가 있는 동안 first_useful_visible을 발행하지 않는다. 줄 이동 완료 후 정확히 한 번 발행한다.
- first_visible 시점과 presentation_done 시점은 같은 합성 입력에서 유지된다.
- 기존 hidden 복귀·grapheme·취소·replay·stable prefix·완료 검사를 모두 유지한다.
- source / served / device / provider 증거를 구분하고 미측정 시간은 null 또는 NOT_RUN으로 적는다.

금지: R7 외 제품·기존 다른 보고서 쓰기, receiver/app/controls/arbiter 수정, timeline 도구 수정, 세션 추가, 서버 기동·배포·main18180 재시작·generation, 유료/모델 API, secret/.env/auth.json 열람, guest ON, 인증/PROTO_OPEN/Caddy/DB schema 변경, git commit/push/reset/stash/clean 및 전체 suite. 실제기기는 NOT_RUN이다.

HOLD: 실기기·served 반영·provider 성능은 NOT_RUN/NOT_PROVEN. wiki는 조정 세션 소유로 R7이 수정하지 않는다. R7 source/test의 필수 focused 검사는 완료 근거를 별도 REPORT에 남긴다.

말로: 실제 표시 모듈에서 가려진 마지막 글자를 유용한 표시로 너무 일찍 기록하던 경계만 고쳤습니다. 안경에서 빨라졌다는 주장은 하지 않습니다. runId·diff·해시를 검토하고 공용 wiki를 조정 writer가 갱신해 주세요.

한 줄: R7의 자기 소유 RED→GREEN과 독립 검증 근거만 전달합니다.
