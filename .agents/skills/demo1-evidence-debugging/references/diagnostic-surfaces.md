# Evidence Debugging — Diagnostic Surfaces & Chat Pair Format

Detail split from `SKILL.md` (`demo1-evidence-debugging`) to keep the entry skill below 8,192 UTF-8 bytes.

## 첫 두 턴 컨텍스트·근거 조립 인계 양식

챗 컨텍스트·근거 조립 사건의 인계·인수 계획에는 [첫 두 턴 슬롯](case-contract.md#첫-두-턴-컨텍스트근거-조립)을 넣는다. P0는 같은 owner/session의 첫 질문 A에 대한 유용한 답변·실제 근거 전달과 즉시 후속 질문 B의 맥락 해석·질문에 맞는 본문 근거다. A만의 PASS나 서로 다른 새 세션의 두 질문은 이 조건을 충족하지 않는다. 일반 디버깅에 추가 전역 게이트나 3턴 이후 압축 검사를 만들지 않는다.

필수 출력 양식 (관측이 없으면 미관측으로 남기고 판단 문장만으로 슬롯을 대신하지 않음):

`turnPair` → `intentAndSupport` → `evidenceStages` → `acceptance` → `nextProbe`

- `evidenceStages`: `candidate → sourceBody → afterFilter → packing → actualProviderDispatch → citation → stored/reload`의 관측/미관측을 A/B별로 표시.
- `acceptance`: A의 유용한 의미·근거 전달과 B의 대상 해석·새 질문 본문 전달을 함께 검사할 같은 owner/session A→B 재현 계획(A의 snippet 존재만으로 PASS 처리 금지).
- `nextProbe`: 가장 이른 결정 관련 미확인 경계의 기존 검사 하나.

## 예외·복구 및 런타임 도구

- 재시도·중복 부작용·취소·timeout·빈 결과가 관련되면 [사건 계약의 예외·복구 표](case-contract.md#예외복구)를 적용한다.
- 런타임 관찰 슬롯: `Debug-RAG.bat` / `Debug-Meta-Display.bat -Action status`(읽기전용), 지연·누락은 `-Action tail -Pattern` 또는 `restart -Loggers`.
- Fold/안경 재현 뒤에는 `python -B scripts/devin_task_orchestrate.py capture --role wear --invoke`로 적색 스냅샷을 `data/agent-handoff/display-debug/`에 남긴 뒤 패치한다 (`var\debug` 단독 패치 금지).
- Browser·Computer는 해당 UI/환경 증명에, AWX 도구는 검증된 진단에, 외부 연구는 불확실한 외부 사실에만 선택한다. 원문 private payload·credential은 출력하지 않고 allowlist count/hash/timing/reason만 사용한다.
