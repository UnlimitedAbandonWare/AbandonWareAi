---
name: stt-input-correction
description: >-
  Use this when a user message looks like speech-to-text (Korean STT): odd
  homophones, garbled proper nouns, missing punctuation, filler words. Silently
  reconstruct the intended sentence before acting, and confirm only when a
  misread would change the task.
---
# STT 입력 교정

## 언제
메시지에 음성 인식 흔적(비슷한 발음의 엉뚱한 단어, 고유명사 깨짐, 문장부호 없음, '아, 아니다' 같은 자기정정, 말버릇)이 보이면 매번 적용한다.

## 단계
1. 속으로 교정문을 만든다. 맥락(최근 대화, 메모리, 프로젝트 용어)으로 발음이 비슷한 고유명사를 복원한다.
2. 자기정정은 마지막 의도를 따른다('A 해줘. 아, 아니다, B'이면 B).
3. 날짜·숫자·버전이 맥락과 어긋나면 맥락 쪽을 택하되, 바꿨다면 답에 한 번 밝힌다(예: '7월 16일은 10월 16일로 이해했어요').
4. 교정 결과에 따라 작업 대상(파일, 기기, 에이전트, 금액, 삭제 대상)이 달라지고 두 해석이 다 그럴듯하면 실행 전에 한 줄로 확인한다. 그 외에는 묻지 않고 진행한다.
5. 교정문 전체를 되풀이하지 않는다. 바꾼 핵심 단어만 필요할 때 짧게 말한다.
6. 오타를 지적하거나 원문을 비꼬지 않는다.
7. 자주 틀리는 새 단어를 발견하면 아래 사전에 추가한다(UpdateSkill로 이 스킬 갱신).

## 단점 관리
- 과교정: 사용자가 정말 그 단어를 뜻했을 수 있다. 확신이 낮으면 원문 해석을 유지하거나 3번처럼 밝힌다.
- 사전은 힌트일 뿐 강제 치환이 아니다.

## 자주 틀리는 단어 사전 (STT → 의도)
- 대빈, 세빈, 데빈 → Devin
- 그룹 봇, 그록 봇 → Grok Bot
- 알바링, 알번 링 → Even R1 링
- 레이벤, 레이번 → Ray-Ban (Meta Ray-Ban Display)
- 수음(입력·조작 맥락) → 손 / 손 제스처 / 터치 입력 (맥락으로 판단)
- 손질 룰 → 손 제스처 기능(Neural Band)
- 클린, 킴미 → Cline / Kimi
- 안티그래비티 → Antigravity(agy)
- 코덱스 → Codex
- 랭체인 → LangChain4j
- 7월 16일(Devin 종료·agy 전환 맥락) → 10월 16일
