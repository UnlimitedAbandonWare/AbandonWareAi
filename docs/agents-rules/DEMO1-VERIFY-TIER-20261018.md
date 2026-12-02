# DEMO1 검증 등급(VERIFY-TIER) — 2026-10-18 VEROPT (Grok Bot)

목적: 검증을 줄이는 게 아니라 **중복 검증을 줄이고 위험한 곳에 검증을 몰기**. 가드레일(가짜 GREEN 금지, 미실행=NOT_RUN, 비밀값 비열람, push 금지, 18180 무단 재기동 금지 [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger])은 그대로.
근거(2026-10-18 15:00 KST 실측): Codex 오늘 세션 4개 tool call 238개 중 검증 실행 약 15개(6%), 읽기 약 138개(58%) — 재테스트 낭비는 작고 읽기/preflight 출력량(호출당 30–95KB)이 큼. CrossCheck UNVERIFIABLE 규칙 보강 3회: 56.7→53.7%, 49.6→45.4%, 50.6→50.3%(마지막 −0.3pp, 수확 체감). 남은 157건 중 약 47건(파일 이동·사후 재수정·preimage 라벨)은 **정직한 UNVERIFIABLE**.

## 등급
| 등급 | 대상 | 필요한 증거 | 최종 표시 |
|---|---|---|---|
| T-L (light) | 문서만 변경, 읽기 전용 조사/ledger, brief 작성 | diff + 해당 체커 1회(doc_tier_check / agents_md_budget / brief lint) exit 기록 | `REVIEWED` 로 충분 (VERIFIED 큐에 넣지 않음) |
| T-M (tool) | scripts/, grokbot-tools/ 파이썬·PS 도구 | RED→GREEN focused unittest + 최종 sha12 | `REVIEWED`; 공유 도구(chan.py·crosscheck.py·devin_dispatch.ps1)면 하루 묶음 VERIFIED 표본에 포함 |
| T-H (product) | main/java, static js, 설정·프롬프트 | RED→GREEN focused tests + 최종 해시 회귀 1회 + diff | 하루 묶음 `VERIFIED`(R8) 필수. 등급 하향 금지 |

## 중복 제거 규칙
1. 같은 sha12(소스+테스트)에서 이미 GREEN인 focused test는 재실행하지 않고 기존 receipt 경로를 인용(ECONOMY 규칙 재확인). 해시가 바뀌면 반드시 다시 실행.
2. Grok 1차 검수(REVIEWED)는 Devin ledger의 green.log/exit을 **다시 실행해 재현**하는 것이 원칙이나, T-L은 체커 1회만, T-M은 focused test 1회만. 같은 항목 2회 이상 재현 금지.
3. **과최적화 방지(스팟체크)**: T-L 로 처리한 REVIEWED 5건 중 1건은 다음 tick에서 무작위 재현. 불일치가 1건이라도 나오면 그날 T-L 폐지(전부 T-M).
4. CrossCheck UNVERIFIABLE 목표는 '전체 %'가 아니라 **고칠 수 있는 버킷**(ambiguous citation, junit XML 부재) 기준으로 잰다. 정직한 UNVERIFIABLE(파일 이동·사후 수정)을 MATCH로 바꾸는 규칙 완화는 금지. 규칙 보강 라운드가 연속 2회 <1pp 개선이면 규칙 튜닝 중단 → 증거 생성 쪽(보고서에 전체 경로·junit XML 사본 첨부) 개선으로 전환.
5. 읽기 출력: 큰 파일은 `scripts/out_lines.py`·`rg -n`·범위 읽기, 한 번의 묶음 읽기 출력은 ~12k 토큰 이하 권장(차단 아님).
6. **CHANNEL_DONE는 자기 보고**: 디스패처 verdict가 CHANNEL_DONE(채널 DONE 줄 기준)인 항목은 ledger의 green.log/exit·sha12 경로가 확인될 때만 REVIEWED. 10/18 12:50–15:00 KST 33건 중 16건(48%)이 CHANNEL_DONE(10/17 v2 집계 7/31=23%에서 증가) — 검증 '효율'이 자기 보고로 새는 지점이므로 등급을 낮추지 말 것.
7. **로그 이름은 증거가 아님**: 중간 테스트 실행은 `iter-N.log`로 저장하고, 최종 통과 실행만 `green.log`로 부른다. 검수자(REVIEWED)·CrossCheck는 파일명이 아니라 내용의 pass/fail 개수로 판정한다 (10/18 proc-port-janitor `green-unit.log`가 실제로는 pass=55 fail=3이었음).
