# D09 채팅 헤더와 기기 · 안경 허브 구조

## 결론

- 현재 `/chat` 소스에는 헤더 버튼과 더보기 항목이 같은 `deviceHubDialog`를 여는 통합 구조가 있다.
- 허브는 공통 `chat-drawer`를 사용하며 데스크톱에서는 중앙 모달, 768px 이하에서는 하단 시트로 배치된다.
- 기기 링크를 확장할 때는 두 진입점과 단일 대화상자를 유지하고 기존 허브의 기기 그룹 안에 추가한다.

## 확인한 사실

| 영역 | 라이브 소스 확인 |
| --- | --- |
| 헤더 · 더보기 | `top-utility-bar`의 채팅 메뉴에 44px 높이의 허브 버튼이 있으며 네이티브 `details/summary`의 허브 항목도 같은 ID를 가리킨다. 운영 진단은 별도 대화상자를 가리킨다. [헤더](/C:/AbandonWare/demo-1/demo-1/src/main/resources/templates/chat-ui.html:45) · [더보기](/C:/AbandonWare/demo-1/demo-1/src/main/resources/templates/chat-ui.html:56) · [버튼 스타일](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/css/chat-workspace.css:122) |
| 드로어 · 반응형 | 대화 기록은 좌측, 운영 진단은 우측에 배치된다. 허브는 최대 760px 중앙 모달과 내부 스크롤을 쓰며 모바일에서는 단일 열로 표시된다. 520px 이하에서는 허브가 아이콘 버튼으로 줄고, 뒤에서 로드되는 `chat-signature-layer.css`가 헤더 열 정의를 덮어쓴다. [공통 드로어](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/css/chat-workspace.css:606) · [허브 패널](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/css/chat-workspace.css:134) · [모바일](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/css/chat-workspace.css:943) · [CSS 로드 순서](/C:/AbandonWare/demo-1/demo-1/src/main/resources/templates/chat-ui.html:13) · [좁은 화면 헤더](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/css/chat-signature-layer.css:32) |
| 동작 · 상태 | 전용 JS가 헤더·더보기·Alt+G를 연결한다. 다른 대화상자가 열려 있으면 허브 진입을 막고, 허브를 닫으면 헤더 버튼에 포커스를 복원한다. 기기 링크 11개는 `noopener noreferrer`를 붙여 새 탭을 열도록 선언되어 있다. 카탈로그 요청은 처음 열 때 한 번 시도하며 응답 여부로 상태 문구를 갱신한다. [허브 링크](/C:/AbandonWare/demo-1/demo-1/src/main/resources/templates/chat-ui.html:93) · [카탈로그](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-device-hub.js:33) · [열기와 포커스](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-device-hub.js:60) |

`node --test src/test/js/chat-device-hub.test.cjs`는 **3 PASS, 0 FAIL**. 템플릿과 서버 링크 선언의 일치, 모의 DOM에서의 열기·닫기·단축키·포커스, G2 초안 페이지의 CSP를 확인했다. [테스트](/C:/AbandonWare/demo-1/demo-1/src/src/test/js/chat-device-hub.test.cjs:13)

## NOT_RUN

로컬 18180과 공개 `/chat`의 PC·모바일 렌더링, 네이티브 Esc·포커스, 새 탭을 열었을 때 기존 채팅 스트리밍 유지, 카탈로그 실응답 및 안경·휴대폰 연결은 이번 실행에서 확인하지 않았다.
