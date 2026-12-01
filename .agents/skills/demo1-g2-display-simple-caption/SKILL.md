---
name: demo1-g2-display-simple-caption
description: "Use when G2 display work decides what appears on the lens or caption · G2 렌즈 캡션"
status: "draft (New Bot/Devin 2026-11-03), dot ratifies"
---
# G2 Display · 대화·힌트만 단순 표시

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 미러 원본: `demo1-meta-display-simple-caption` + `data/agent-handoff/devin-g2-skills-261103g2/skills/` 초안. geometry는 `devin-g2b-fix576-261103g2b` 확정 SSOT로 이미 재절단됨.

안경(Even Realities G2, 576×288 px per eye · 모노 green 4bpp/16단 · SDK container 합성)에 그릴 내용은 **대화 전사/요약**과 **짧은 힌트**만이다. 휴대폰·웹은 수음·제어·설정을 맡고, 렌즈는 읽기 전용 캡션 표면으로 둔다.

## 기준 구현 (SSOT 행동)

1. **정상 표시가 확인된 단순 페이지를 기준**으로 삼는다 — G2 기준 페이지는 apply 시 확정(모노 단색, 큰 글씨 1~2덩어리, 스크롤·장식·진단 오버레이 없음; Meta의 `display-test-01` 계열을 기기 경계 너머로 재사용하지 않는다).
2. 기존 복잡한 Display 페이지를 여러 방식으로 섞어 추적하지 않는다. G2 경로가 공식 SDK container·정적 HTML이면 그 경로만 최소 수정한다.
3. 렌즈 본문 허용 필드만 사용한다:
   - `conversation` — 최신 전사 또는 짧은 대화 덩어리
   - `hint` — 짧은 힌트 카드(생성 목표·hard cap·페이지 줄 수는 G2 전용 SSOT — `application-g2-display.yml` + `G2DisplayContract`/`G2LensBudget`; Meta의 `HINT_TEXT_MAX`·`hint-target-chars`·LENS_LINE_BUDGET 13을 이식하지 않는다)
   - `hintId` — `Card.requestId`; 힌트 세대 식별자. 같은 본문의 재생성(새 id)과 같은 힌트의 재수신(같은 id)을 구분한다
4. 렌즈에 넣지 않는다: 디버그 배너, ACK/CONNECTED/owner 원문, QR, 설정 패널, 버튼 다수, 긴 RAG 덤프, 다중 카드, 자동 스크롤 피드.
5. 한 화면에 **한 덩어리**만 보여 준다. 길면 다음 페이지/다음 힌트로 넘긴다(표시 페이징이지 임의 truncate가 아니다). 576×288/eye 모노·무스크롤·단색 대비를 유지한다(`G2_640x400_MONO`·컬러 가정은 폐기 — 관측 시 policy-conflict로 기록). 각 힌트는 **최초 표시 기준으로만** 만료된다 — 동일 힌트 반복 수신·전사 갱신·페이지 전환은 수명을 연장하지 않고, 만료/교체된 힌트는 다시 수신돼도 재등장하지 않는다. 한 페이지 줄 수 설정을 넘는 힌트는 측정된 줄 높이로 페이지 분할해 전체를 보여 준다(자동 넘김 기본 켜짐 — G2도 렌즈 키 입력이 제한적이어서 페이지 전환의 주 수단이다 — + 수동 이동 병행, 간격 0=끄기; **수명보다 간격이 길면 간격을 당기거나 수명을 늘리지 않는다**; 모든 페이지가 같은 수명을 공유한다). 전사와 힌트가 함께 보일 때 두 영역은 합산 실측-줄 예산(`G2LensBudget` — 서버 추정치 총 8줄·힌트 ~6·전사 2–4·cap ~520/520은 추정값이며 simulator·기기 실측이 이긴다)을 공유하며, 전사는 최신 단위를 우선 유지하고 오래된 단위부터 줄인다. 이번 작업이 표시시간만 바꿀 때는 글자 크기·줄 수·힌트 본문을 줄여 맞추지 않는다.
6. ACK 증가·서버 CONNECTED만으로 "렌즈에 보였다"고 단정하지 않는다. 단순 텍스트가 G2에서 보인 뒤에만 기능을 한 단계씩 붙인다. 브리지 없는 환경의 합성 표시는 기기 증거가 아니다.
7. 이 스킬은 표시 규칙을 정의한다. 장시간 수음·전사 파이프라인 구현 세부와 SDK 배선 세부는 별도 작업/스킬에 두고, 여기서는 **G2 출력 계약**만 강제한다.

## 할 일 / 하지 말 일

| 할 일 | 하지 말 일 |
|---|---|
| G2 전용 정적/기존 Display 자산을 기준 수준으로 단순화 | 새 프레임워크·웹뷰 스택 도입, Meta `meta/` 자산 수정 |
| 폰 입력 → 수음 → 전사 → 힌트 → G2 렌즈 텍스트 연결만 | 렌즈에 컨트롤 UI 이식 |
| 안 보이면 콘텐츠를 더 줄여 재검증(표시시간-only 작업은 제외) | 진단 문구를 본문 위에 상시 고정 |
| Even 공식 SDK/Simulator 제약을 공식 자료로 확인 | Meta Web App 규격과 G2 SDK 계약을 동일시, 컬러·DOM 가정 이식 |

## 최소 수용 기준

- G2에서 단색 텍스트가 읽힌다(모노 green levels — 컬러 렌더 PASS는 G2 증거가 아니다).
- 보이는 문자열은 대화/힌트 계열뿐이다.
- 폰(또는 웹 컨트롤) 없이 렌즈만으로 설정을 바꾸려 하지 않는다.

## 롤백

이 스킬 폴더와 G2 simple-caption 포인터만 제거한다. G2 기준 페이지와 기존 Display 역할 스킬은 보존한다.

## Soft-evidence mode (hints > silence)

RAG citations/evidence가 비어도 chat/display 파이프라인은 비어 있지 않은 `conversation`/`hint`를 내보낸다. Local/dev는 기존 soft-gate 플래그(`gate.evidence.allow-empty`, `gate.citation.log-only`, `gate.finalSigmoid.mode=log-only` 등 — G2 전용 프로파일 키로 미러)로 완화한다. "근거 없다"만 렌즈에 보이지 않게 하고 짧은 대화형 힌트를 우선한다. Production은 해당 플래그를 꺼 다시 조인다.

## Focus display — 범위 밖(기본)

Nova Focus `focus` 투영은 Meta 렌즈 전용 계약이다. G2 측 Focus는 별도 후보 계약(dot 후보 `demo1-g2-isolated-focus-candidate`, `candidate-artifacts/g2-launcher-20261103-sol61-8c43/project-skill/SKILL.candidate.md`)이 소유한다 — `hint` 경로로 focus 답변을 흘리거나, Meta의 focus 계약을 G2에 그대로 적용하지 않는다. G2 receipts를 `/api/assist/display/focus/rendered`로 보내지 않는다(기기 식별 필드가 없다).

## 상세 (references)

G2용 runtime policy·표시 설정 patch 절차는 apply 시 `references/`로 분리한다(계획: `g2-runtime-policy-and-settings.md` — Meta판 `runtime-policy-and-fold-patch.md` 미러, Fold 의존 부분은 G2 설정 surface로 재작성).
