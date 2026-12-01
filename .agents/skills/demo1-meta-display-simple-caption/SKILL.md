---
name: demo1-meta-display-simple-caption
description: "Use when Meta Display work decides what appears on the lens or caption · 렌즈 캡션"
---
# Meta Display · 대화·힌트만 단순 표시

안경(Meta Ray-Ban Display)에 그릴 내용은 **대화 전사/요약**과 **짧은 힌트**만이다. Fold6·웹은 수음·제어·설정을 맡고, 렌즈는 읽기 전용 캡션 표면으로 둔다.
## 기준 구현 (SSOT 행동)

1. **정상 표시가 확인된 단순 페이지를 기준**으로 삼는다. 예: `display-test-01` 계열(어두운 배경, 밝은 테두리, 큰 글씨 1~2덩어리, 스크롤·장식·진단 오버레이 없음).
2. 기존 복잡한 Display 페이지를 여러 방식(DAT / 공식 Web App / 커스텀 릴레이)으로 섞어 추적하지 않는다. 경로가 커스텀 companion·정적 HTML이면 그 경로만 최소 수정한다.
3. 렌즈 본문 허용 필드만 사용한다:
   - `conversation` — 최신 전사 또는 짧은 대화 덩어리
   - `hint` — 짧은 힌트 카드(생성 목표 `hint-target-chars`·hard cap `HINT_TEXT_MAX`·페이지 줄 수의 현재 기본값은 `docs/volatile-knobs.md` + `application-meta-display.yml` 참조; 렌즈에는 측정된 페이지로 표시하며 모두 개발자 설정으로 조절 가능)
   - `hintId` — `Card.requestId`; 힌트 세대 식별자. 같은 본문의 재생성(새 id)과 같은 힌트의 재수신(같은 id)을 구분한다
4. 렌즈에 넣지 않는다: 디버그 배너, ACK/CONNECTED/owner 원문, QR, 설정 패널, 버튼 다수, 긴 RAG 덤프, 다중 카드, 자동 스크롤 피드.
5. 한 화면에 **한 덩어리**만 보여 준다. 길면 다음 페이지/다음 힌트로 넘긴다(생성 hard cap은 `HINT_TEXT_MAX` — `docs/volatile-knobs.md` 참조; 표시 페이징이지 임의 truncate가 아니다). 600×600·무스크롤·고대비를 유지한다. 각 힌트는 **최초 표시 기준으로만** 만료된다(기본 수명·입력 범위는 `docs/volatile-knobs.md` 참조; Fold 안경 표시 설정에서 전사 유지·힌트 유지·페이지 간격을 서로 독립적인 정수초로 입력 — 서버·클라이언트가 같은 값을 쓰게 한다) — 동일 힌트 반복 수신·전사 갱신·페이지 전환은 수명을 연장하지 않고, 만료/교체된 힌트는 다시 수신돼도 재등장하지 않는다. 한 페이지 줄 수 설정(`hintPageLines`)을 넘는 힌트는 측정된 줄 높이로 페이지 분할해 전체를 보여 준다(자동 넘김 `autoPageMs` 기본 켜짐 — 안경에는 키 입력 경로가 없어 유일한 페이지 전환 수단이다 — + 수동 이동 병행, 간격은 검증 범위 내 정수초이고 0=끄기; **수명보다 간격이 길면 다음 페이지 전에 힌트가 사라져도 간격을 당기거나 수명을 늘리지 않는다**; 모든 페이지가 같은 수명을 공유하고, 수동 이동 경로는 항상 남겨 둔다). 전사와 힌트가 함께 보일 때 두 영역은 합산 실측-줄 예산(설정 가능)을 공유하며, 전사는 최신 단위(마지막 문장·질문 포함)를 우선 유지하고 오래된 단위부터 줄인다. 이번 작업이 표시시간만 바꿀 때는 글자 크기·줄 수·힌트 본문을 줄여 맞추지 않는다.
6. ACK 증가·서버 CONNECTED만으로 “렌즈에 보였다”고 단정하지 않는다. 단순 텍스트가 안경에서 보인 뒤에만 기능을 한 단계씩 붙인다.
7. 이 스킬은 표시 규칙을 정의한다. 장시간 수음·전사 파이프라인 구현 세부는 별도 작업/스킬에 두고, 여기서는 **안경 출력 계약**만 강제한다.
## Codex가 할 일 / 하지 말 일

| 할 일 | 하지 말 일 |
|---|---|
| 정적/기존 Display HTML을 test-01 수준으로 단순화 | 새 프레임워크·웹뷰 스택 도입 |
| Fold6 입력 → 수음 → 전사 → 힌트 → 렌즈 텍스트 연결만 | 렌즈에 컨트롤 UI 이식 |
| 안 보이면 콘텐츠를 더 줄여 재검증(표시시간-only 작업은 제외: 레이아웃 유지) | 진단 문구를 본문 위에 상시 고정 |
| Exa/웹서치로 Meta Web App 제약 확인 시 표시 제약만 반영 | Web App 규격과 커스텀 릴레이 API를 동일시 |
## 최소 수용 기준

- 안경에서 밝은 테두리 안 텍스트가 읽힌다.
- 보이는 문자열은 대화/힌트 계열뿐이다.
- Fold6(또는 웹 컨트롤) 없이 렌즈만으로 설정을 바꾸려 하지 않는다.
## 롤백

이 스킬 폴더와 `AGENTS.md`의 simple-caption 포인터만 제거한다. `display-test-01` 및 기존 Display 역할 스킬은 보존한다.
## Soft-evidence mode (hints > silence)

When RAG citations/evidence are empty, the chat/display pipeline should still emit a non-empty `conversation`/`hint`. Local/dev softens gates via:

- `gate.evidence.allow-empty=true` — EvidenceGate soft-allows totalEvidence==0
- `gate.citation.log-only=true`, `guard.citation.require_official=false`, low `min` counts
- `gate.finalSigmoid.mode=log-only`, `jammini.guard.mode=soft`
- AnswerExpander must not instruct `[NO_EVIDENCE]`; keep the original draft if a marker still appears

Do **not** show only "근거 없다" on the lens. Prefer a short conversational hint. Re-tighten for production by flipping those properties off.
## Focus display (Nova Focus) — separate from hints

Nova Focus answers travel as a separate additive `focus` projection, **never** inside `hint` (its char cap, TTL, and hints-OFF would hide them). Their display contract is sequential: grapheme-by-grapheme reveal, oldest completed line rolls off when full, last char → tail hold → fade — no page numbers or next/prev. The followup-idle clock starts at `presentation_done` (final answer received + queue drained + last char in DOM), **not** at first render or answer-generated. Contract, phases, and gates: `.agents/skills/demo1-nova-focus/SKILL.md`. Every rule above (`hint`/`conversation` TTL, paging, shared line budget, settings) keeps applying to `hint`/`conversation` only — do not apply them to `focus` and do not route focus answers through `hint`.

## 상세 (references)

아래 섹션은 본 파일에서 이동됨(삭제 없음): `references/runtime-policy-and-fold-patch.md`

- ## Runtime policy (FIELD_TESTED)
- ## Authorized source patch: Fold display + generation timing
- ### Menu (reuse, do not duplicate)
- ### Classify leftover time floors (connect, do not freeze)
- ### Independent clocks
- ### Wire-through files (minimal)
- ### Verify
