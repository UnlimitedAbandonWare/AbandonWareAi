---
doc_id: kb-example-topic-slug            # 소문자·숫자·하이픈, kb- 접두어, 파일명과 동일(<doc_id>.md)
title: "예시 주제 제목"
topic: "retrieval/rag"                     # 분류 경로
doc_kind: technical                        # 공개 승격은 technical만 허용
language: ko
created: 2026-12-12
last_verified: 2026-12-12
version: 1
sources:                                   # 공개 1차 출처(T1 공식 문서·논문·표준) 우선. HTTPS, 쿼리스트링 없음
  - url: "https://example.org/official/page"
    title: "공식 문서 제목"
    retrieved: 2026-12-12
    tier: T1
repo_evidence: []                          # 공개 문서에서는 빈 배열만 허용
license_scope: public-docs-summary         # 공개 요약의 이용 조건 확인
sharing: public                            # public | private
verification_status: candidate             # candidate | verified | rejected (검증자만 verified로 바꿈)
confidence: 0.0                            # 검증자가 0~1로 기록
related: []                                # 다른 doc_id
relations: []                              # [{subject: "A", predicate: "uses", object: "B", source: "<url 또는 path:line>"}]
query_hints:                               # 이 문서를 찾을 법한 질의 3~6개(한국어·영어 혼합 가능)
  - "어떤 문제를 해결하는가?"
  - "어떤 경우에 적용할 수 없는가?"
  - "결과를 어떻게 검증하는가?"
author: "<작업자 ID 또는 run id>"
verified_by: ""
source_sha256: ""                          # 본문 SHA-256. 승격 시 kb_promote.py가 채움
---

## 문제와 배경
해결하려는 문제와 배경을 2~5문장으로 쓴다.

## 핵심 개념
핵심 기술 개념을 정의 중심으로 쓴다. 각 주장 끝에 [S1]처럼 sources 순번을 붙인다.

## 원인과 해결 방법
원인과 해결 방법. 주장마다 출처 표기.

## 적용 조건과 제한
언제 적용되고 언제 적용되지 않는지.

## 실패 사례와 반례
실패한 접근, 반례, 혼동하기 쉬운 개념. 일회성 장애는 발생 조건과 재검토 조건을 함께 쓴다.

## 검증 결과
무엇을 어떻게 확인했는지(원문 대조·실행 결과). 확인 못 한 것은 "확인 못 함"이라고 쓴다.

<!--
작성 규칙 (적재 가드와 호환):
- 섹션(## 단위) 하나는 1,000자 안팎, 최대 1,400자. 문서 전체 300줄 이하.
- 표(|---|), 로그 줄(타임스탬프+레벨), 스택트레이스, 대화 전사, 비밀값·토큰·개인정보 금지.
- "Search Trace", "Raw Snippets", "Final Context", "Orchestration State" 문구와 "orch." 문자열 금지(적재 가드 오탐).
- 출처에 없는 내용은 쓰지 않는다. 추정은 "추정"이라고 명시한다.
-->
