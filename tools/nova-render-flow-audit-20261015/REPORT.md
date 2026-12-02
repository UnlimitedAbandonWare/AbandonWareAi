# R7 표시 흐름 검증 결과

첫 유용 표시 이벤트가 가려진 마지막 글자를 너무 일찍 인정하던 문제를 최소 수정했고, focused 37/37 GREEN을 확인했습니다. 답변 속도 개선은 NOT_PROVEN입니다.

- ProjectRoot: `C:\AbandonWare\demo-1\demo-1\src`
- Contract: `DEMO1-DISPLAY-FIVE-HOUR-20261015-R7`
- Task: `nova-render-flow-audit-20261015`, agent `codex-r7-render`
- 권한: 최신 사용자 위임의 R7 자기 소유 실제 RED→최소 GREEN. 과거 지도는 writer 후보였으므로 최신 명시 위임을 근거로 범위를 고정했습니다.
- 활성 sourceSet: `build.gradle.kts:830`의 main/resources. Java/다른 제품 파일은 수정하지 않았습니다.

## 확인한 문제와 수정

`display-focus-flow.js:70`의 first_visible 다음에 usefulPending을 즉시 발행하므로, 4줄 창에서 첫 문장의 마지막 문장부호가 overflow 5번째 줄에 가려져 있어도 first_useful_visible이 발생했습니다. 실제 전체 제품 모듈과 fake RAF로 final/nonterminal stable prefix 두 경우를 RED 재현했습니다.

`main/resources/static/assets/display/display-focus-flow.js:71`에 `!shift` 조건과 설명 한 줄만 추가했습니다. 이 이벤트는 줄 이동이 끝난 다음 RAF에 발생합니다. 글자 간격·설정 기본값·그리기·first_visible·presentation_done 코드는 변경하지 않았습니다. 테스트는 기존 35개를 보존하고 마지막 paint 상태를 기록하는 fixture 필드와 두 회귀 경우를 추가했습니다(`src/test/js/display-focus-flow.test.cjs:294`).

| 검사 | runId | exit | 실제 Node 결과 |
|---|---|---:|---|
| baseline | `6290f0a2-4994-4e47-8f2e-5f18423bd999` | 0 | 35/35 PASS |
| RED | `5d20c95a-42e7-4592-91d5-bf7597ddc43e` | 1 | 37개 중 새 두 경우 FAIL, 기존 35 PASS |
| GREEN | `09d3ff3d-c6b1-4525-9577-30038d83bbff` | 0 | 37/37 PASS, skipped 0 |
| 전체 제품 preimage/current 합성 비교 | `7857aff6-dae7-4ea4-84b8-cab9ffbedb2e` | 0 | final/nonterminal 두 경우 assert 통과 |
| wiki lint | `c4600f88-711a-4f18-ae58-57b1df42eb6c` | 1 | 21페이지 중 source hash STALE 1건 |

실행 명령: `node --test src/test/js/display-focus-flow.test.cjs`, `node tools/nova-render-flow-audit-20261015/flow-witness.cjs`. 모두 기존 `scripts/run_verified_command.py`로 기록했습니다. 그 runner의 JUnit totals=0은 Node 테스트 수가 아닙니다. 위 Node 수치는 각 command.log footer에서 확인했으며 `results.json`에 별도로 저장했습니다.

## 합성 비교의 의미와 한계

20ms fake RAF, 줄당 ASCII 2자, 4줄 창, 입력 `12345678.`에서 첫 글자 시점은 전후 120ms, final 완료 시점은 전후 960ms였습니다. 첫 유용 표시만 760ms(5줄·offset 0)에서 960ms(4줄·offset 0)로 바로잡았습니다. 이는 200ms의 낙관적 측정 오차를 없앤 결과이며 속도 향상 수치가 아닙니다. 기존 focused 검사에서 hidden 복귀·grapheme·취소·replay·stable prefix·완료·retention도 함께 PASS했습니다.

실기기/실렌즈, 실제 DOM 레이아웃, served build, provider/model 호출은 NOT_RUN입니다. 모델 delta streaming의 성공도 주장하지 않습니다. 미측정 speedup/model latency 값은 JSON null입니다. 부모가 전달한 Oct13 단일 12.078초 DOM callback 표본은 과거 참고로만 기록하고 이번 검증과 합치지 않았습니다.

## diff·복구·인계

- source diff/preimage: `data/agent-handoff/codex-autonomy/nova-render-flow-audit-20261015/source-01/`
- test diff/preimage: `data/agent-handoff/codex-autonomy/nova-render-flow-audit-20261015/test-03/`
- source SHA256: `c86375b09b55a917fc16f07c4197a9929fa83651683c34cfbb8114ede10acdc0`
- test SHA256: `fa96de9a04316bc548479cea8d315c9b2d151ca97d6783d8e4f25301be38518b`
- 세부 receipt·합성 관측·안전 계수: `tools/nova-render-flow-audit-20261015/results.json`
- Downloads 지시서: `C:\Users\nninn\Downloads\DEMO1_Display_R7_RenderFlow_20261015.md`; 원본과 SHA256 일치 `d10d3abb98ee17a1351540aaf34122b513e12880be0376dda761cc828b013d74`.
- 정상 intent/native lease/checkpoint로 처리했습니다. RED 검사 checkpoint는 의도한 exit1 뒤 도구가 원복했고, 동일 테스트 바이트를 새 검사 cycle에서 적용했습니다. 최종 source/test cycle은 verified이며 제품 lease를 해제했습니다.
- `wiki_refresh.py`는 `docs/wiki/meta-display-nova-focus.md` 한 곳을 지목합니다. lint의 유일한 STALE은 flow.js의 이전 해시입니다. 공용 wiki/PROJECT_STATUS는 조정 writer 소유이므로 R7은 쓰지 않았고, 조정 세션 `01a13d46-bdb4-71e4-9e49-92e2f04f000b`에 source hash와 `flow.js:71` 앵커를 전달했습니다. 갱신 후 coordinator가 wiki_lint PASS를 확인해야 합니다.
- 부모 source thread 직접 첫 보고는 `thread not found`로 전달 실패했습니다. 동일 첫 발견/최종 근거는 이 문서·journal에 보존했고, 조정 세션 인계 메시지는 도구가 수락했습니다. 최종 보고는 플랫폼의 자동 알림 대상입니다.

IDEA: R7 표시 흐름 소유권·RED→GREEN·독립 근거를 반영했습니다. PLUS: 합성 전체 모듈 preimage/current 비교에서 첫 글자·완료 시점 유지와 200ms 측정 오차를 추가 확인했습니다. CHALLENGE 없음.

한 줄: R7 소스와 37개 focused 검사는 검증됐으며, 공용 wiki 갱신과 실기기·served·성능 검증은 분리해 인계합니다.
