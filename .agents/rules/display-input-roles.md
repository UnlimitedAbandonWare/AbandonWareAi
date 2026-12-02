# 룰: Ray-Ban Display · R1 · G2 · 리모컨 역할 (Grok Bot 2026-10-13)
1. Ray-Ban Meta Display = 화면 띄우기 + 촬영 전용. 앱 조작 입력원으로 설계하지 않는다.
2. 조작은 웹(폴드 Chrome)에서 이벤트로 받는다: 리모컨 keydown, R1(Web Bluetooth), G2 터치. 모두 하나의 중재기를 거친다.
3. 손 제스처(Neural Band)는 기본 OFF. 실험으로 "손 제스처 동작을 R1 터치로 대신"하는 다리를 둘 수 있으나 기본 꺼짐.
4. 값(키, 시간, 우선순위, 손 방향, 기기 on/off)은 configs/input-devices.yaml 변수에서 읽는다. 코드 상수 금지. 고정은 pinned(LangChain4j 1.0.1)만.
5. "최신 버전이 좋다"로 의존성·SDK를 올리지 않는다. 바꾸려면 호환 근거 + 되돌리기 경로.
6. 촬영은 화면 표시와 함께만. 펌웨어/DFU/건강 데이터 명령 금지.
근거 문서: docs/wiki/even-r1-input-protocol.md
