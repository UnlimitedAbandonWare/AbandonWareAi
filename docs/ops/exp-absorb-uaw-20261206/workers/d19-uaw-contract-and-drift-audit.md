# UAW.txt 재구성 계약 및 드리프트 감사

## 결론

- 현재 작업 트리의 활성 드리프트 62행·60경로에서 **56 MATCH, 6 MODIFIED_SINCE_UAW, 0 MISSING**이다. 모든 앵커가 검색됐고 5개 파일의 바이트가 등록 지문과 다르다. [G09](../../../../UAW.txt#L601)는 **FAIL**이다.
- 패커가 읽는 두 태그와 본문을 유지하고, 줄 번호를 참조하는 규칙을 내용이 맞는 근거로 옮긴 뒤 문서를 재구성한다. 드리프트 지문은 각 변경의 소비자·동작을 검증한 뒤 갱신한다.

## 검증 근거

| 계약 | 관측과 재구성 조건 |
| --- | --- |
| 활성 드리프트 | [UAW.txt:236](../../../../UAW.txt#L236)의 열 1 `[uaw:drift-review]`부터 다음 열 1 `[uaw:` 태그 전까지, 열 1의 `UAW_DRIFT\|category\|path\|symbol\|sha256\|focus`를 읽는다. 파서는 최대 5번 분할하고 필드가 모자라는 행은 건너뛴다. 238–299행을 실제 파서와 독립 원시 바이트 SHA-256 계산으로 대조했다. 열 1·들여쓰기·다음 절 경계도 합성 입력으로 확인했다. `(path, symbol)`을 행의 키로 사용한다. `ChatWorkflow.java`와 `ChatWebRetrievalStep.java`는 각각 서로 다른 계약 2개를 추적한다. [파서](../../../../scripts/gptpro_pack_active_legacy.py#L307) |
| GPT Pro 요약·ZIP | `[uaw:changes-and-open]`의 본문(221–227행)은 `uawOpen`으로 추출된다. 태그 변경 합성 검사에서 추출이 비었다. FM5는 ZIP의 정확한 멤버명 `UAW.txt`와 `docs/PRIMARY_SURFACE.md`를 확인한다. `--root .`를 지정한 parity는 작업 트리 바이트를 대조한다. 구성요소 검사에서 UAW 누락은 FM5 실패, 끝에 줄바꿈을 추가한 바이트 변경은 parity 불일치로 잡혔다. UAW 검증기 패턴과 별도로 적용한 `PRIVATE_ENVELOPE` 패턴은 각각 0건이었다. UAW는 ZIP의 자동 envelope 검사 예외에 해당한다. [요약 추출](../../../../scripts/gptpro_pack_digest.py#L378) · [ZIP 검증](../../../../scripts/gptpro_pack_verify.py#L169) |
| 문서 계층 | `python -B scripts/doc_tier_check.py --paths UAW.txt` 결과는 **ERROR=0 WARN=0**이다. 기본 스캔은 루트 UAW를 건너뛴다. 현재 등록부에서 UAW는 T2 기본 분류이며 UAW용 T0 앵커와 개정 핀은 각각 0개다. 명시 경로 검사는 G09와 독립이다. [스캔 범위](../../../../scripts/doc_tier_check.py#L20) · [추가 경로](../../../../scripts/doc_tier_check.py#L917) |
| 외부 줄 참조 | rulecheck의 18개 UAW 참조는 필드 검사에서 모두 통과했다. 실물은 빈 줄 3개와 내용 있는 줄 15개다. 권한·기본값·TTL·로깅·정리 규칙 5개의 정확한 문장이 712–716행에 있어 대응을 확인했다. 나머지 13개는 규칙별 권위 근거를 대조해 옮긴다. 오프로드 안내와 포트 레지스트리의 줄 표기도 함께 확인한다. [카탈로그](../../../../scripts/rulecheck/rules_catalog.yaml#L12) · [줄 범위 검사](../../../../scripts/rulecheck/catalog.py#L124) · [규약 본문](../../../../UAW.txt#L712) · [오프로드 안내](../../../../scripts/codex_offload_advisor.py#L86) · [포트 레지스트리](../../../../scripts/port_reload/port_registry.json#L43) |

변경된 6행의 재검증 범위는 `239` API 스트림·요청 귀속, `241` 프롬프트·근거, `271` 답변별 trace 초기화, `273` 공식 페이지 인용 의도, `274` 현재 화면의 준비 신호, `285` 늦은 영수증·공급자 중단 우선순위다. 비교 JSON에는 행별 예상·관측 SHA-256, 소스 위치와 확인 작업을 기록했다. 승인한 변경만 지문에 반영하고, 이관 전후 행 대응표와 G09 전행 일치를 검증한다. [활성 추적 목록](../../../../UAW.txt#L238) · [행별 JSON](../../../../var/exp-absorb-uaw-20261206/workers/d19-uaw-contract-and-drift-audit/summary.json)

## 재사용할 경험과 격리

- **재사용** · 현행 소스·실제 검증 범위에 연결된 전략과 실패 반례를 보존한다. 같은 실행에서 파생된 기록은 한 원본 계보로 묶고, 관계 근거 갭과 REM 조건을 통과한 경우에만 적격 힌트를 적용한다. Java는 클래스·메서드 바인딩을, 오프라인 정책은 등록된 파일 해시를 검사한다. [경험 수명주기](../../../../UAW.txt#L202) · [오프라인 소스 적합성](../../../../scripts/orch/experience_policy.py#L210) · [Java 바인딩](../../../../main/java/com/example/lms/uaw/experience/ExecutionExperienceEvaluator.java#L463)
- **격리** · 퇴역 공급자, 요청당 콜드 Git 스캔, 검증 범위가 불명확한 완료 주장과 드리프트 중인 전략을 활성 권장안에서 제외한다. 보관본 전체 해시는 UAW.txt:5와 일치한다. 보관본의 역사 행 24개는 현재 소스 비교에서 2 일치·21 변경·1 앵커 누락이며, 활성 G09 집계 밖에 둔다. [시기별 원장](../../../../UAW.txt#L550) · [보관본 지문](../../../../UAW.txt#L5)

**NOT_RUN** · 전체 GPT Pro 팩 재생성·ZIP 종단 검증, 드리프트 6행의 동작 회귀 및 지문 갱신, Gradle/JVM 제품 테스트, 18180 재시작, 공개 브라우저·OAuth·공급자 실호출.
