## SOL 4 V2 — REJECT 유지

**기본 OFF 유지.** 등록권 원자화·PID/예약 대조·고아 등록 복구가 필요하다. 읽기 전용으로 대조했고 `refresh_strategy=bool(ok)`를 확인했다. (H:755–762,1040–1042,1128–1129,1255–1287, P:639–680)

H=`devin_fleet_supervisor_helper.py` · P=`devin_fleet_progress.py` · D=`devin_sub.py` · C=`central_exec_coordinator.py`. R1–R3=`sol-05-final{,-round2,-round3}.launch.log`.

### REJECT 원문 → 현재 소스

| 반례 | 원문 | 현재 판정 |
|---|---|---|
| 점유·이중 차감 | R1:12,15 / R2:10 / R3:10 | **부분 교정.** 최신 `running`은 DISPATCHING 제외. 카운터 미확인 시 `inflight` 차감으로 외부 15+자기 미시작 5를 외부 10으로 오인한다. (H:1109–1116,1198–1202,1263–1269) |
| stale 유령·관측 실패 | R1:13 / R2:11 / R3:11 | **잔존.** `RUNNING`이면 PID 검사 생략. 39684는 이번 조회에 없고 현재 기록은 42604다. TTL·예외 fail-open 잔존. (H:1025–1027,1119–1129,1187–1197, P:1795–1798, REPORT.md:169, `.supervisor/state.json:4–9`) |
| 단독·READY 기아 | R1:14 / R2:12 / R3:12 | **교정.** 단독 차용, 모델 차단 제외, `campaign_registration_unavailable` 수요 보존. (H:1052–1067,1087–1100, P:1354–1355) |
| 동시 예약 | R1:15 / R2:13 / R3:13 | **잔존.** 그룹 내 재분할은 교정. cap 16에서 epoch 양쪽 `[4,4,3,3,3]`·`[3,3,4,4,3]` 혼합 시 **등록 19**. 락은 manifest별이며 native 가드는 실제 시작을 제한한다. (H:1255–1259,1284–1292, P:1628–1633,1816–1819, devin_dispatch.ps1:3179–3180) |
| SOL 폭주 | R1:16 / R2:14 / R3:14 | **교정.** CPU/RAM 보류 우선, 순수 fair 대기는 SOL 제외. 실제 호출 NOT_RUN. (H:955–970, P:1810–1827) |
| 회복 램프 | R1:17 / R2:15 / R3:15 | **교정.** 램프 제한 tick은 `fairShareBinding` 제외. 0→2→4 유지. (H:989–1014, P:1793–1794) |
| 그룹·동률 기아 | R1:18 / R2:16 / R3:16 | **부분 교정.** 캠페인 전파·동명 wave 분리. served=(3,0,0,0,0)의 N회 첫 배정 보장 없음. served 갱신은 호출 한정. (P:1781–1791, H:1090–1100,1198–1215,1274–1291) |

R1:22–35·R2:18–20·R3:18–20의 성능은 replay다. 3/4/5 실측 비열등, 4xx·ID 보존 통합, 예약/PID 재검증은 NOT_RUN. (REPORT.md:99–114,153–159,193)

- **d01 → d20.** `20261206-073706-…/sub-run.json:18–21,45–55`는 `DELIVERY_UNKNOWN/sub_registration_owner_exited`, tries=0, pid=0, campaign 없음. **ledger에 hash·identity·run ID 없음.** plan도 campaign 바인딩이 없다. reader는 인덱스 부재로 후보 0, bridge는 campaign 필수로 탈락. d01 조회 2회 후 HOLD → d20 정체. 미발사·바인딩·claim을 확인해 ledger 락 안에서 기존 ID를 복구한다. (D:54,841–870,2474–2475,2908–2919, P:68–88,639–680,1420–1428,1210–1214, 캠페인 manifest:14–29,51,823–832, plan:346–354)
- **d13.** reap당 lookup **21회·597.74ms**. 읽기 전용 status도 배타 락에서 reap한다. lookup 공유, status는 원자 교체본 조회, 변경은 generation 재대조. (C:210–219,245–285,313–327,1041–1045,1082–1087, d13 보고서:57–62,86–89)

### 11상태와 공급자 우회 제안

`READY` 적격 대기 → `RESERVED` 전역 등록권 → `REGISTERING` 인계 기록 → `QUEUED` 등록 영수증 → `STARTING` native 예약 → `RUNNING` PID·시작시각 → `RETURNED` 결과 → `VERIFYING` 독립 검증 → `ACCEPTED` 수락. 분기 `DELIVERY_UNKNOWN` 동일 ID 대조, `CLOSED` 실패·취소·영구 차단. 공급자·호스트·공정 대기는 별도 속성. (P:25–26,639–680,776–797,949–1001,1321–1362, D:2059–2065)

- **AWS 적용.** `devin_sub` 한 계층만 재시도. timeout은 동일 ID 조회, 확정 미발사 일시 장애만 제한 예산·지수 백오프·지터. 전역 등록권 CAS, 멱등 키 task·attempt·scope SHA. hook은 안내 dedupe. (aws_retries.txt:1, D:2790–2800,2908–2919, commander_state.py:642–653, agy_fleet_hook.py:156–165, awx_auto_trigger_engine.py:593–613)
- **제한 중 계속.** 401/403/429 재전송 0. 미발사·종료가 확인된 우선 작업만 별도 허용된 SOL 슬롯에 CAS 인계. 로컬은 도구·repo 불필요 분석, 확인된 결과는 검증 전용. 불명 전달·live claim 보존, SHA·acceptance 일치 시 재사용. (D:963–984, sol62_fallback_executor.py:191–208,288–314,353–366, provider_fallback.py:1090–1117, intent.py:326–349, know.py:28–44)

### 스트레스 명세 14개 · 전부 NOT_RUN

1. 외부 15+자기 PENDING/DISPATCHING 5 → 신규 0, 예약→PID 전환 중 이중 계상 0. (H:1263–1269)
2. 카운터 누락+Eye 파손 → 신규 0, 기존 ID 회수 계속. (H:1200–1231, P:1795–1798)
3. 최신 RUNNING+사망/재사용 PID → supervisor 재선출, 살아 있는 native 예약 보존. (H:51–88,1119–1129)
4. 단독+모델 차단 피어+일시 등록장애 복구 → 단독 몫·재시도 적격 복원. (H:1052–1067)
5. 동명 wave 두 캠페인+동일 캠페인 두 wave → 전자는 구분, 후자는 한 몫 공유. (H:1198–1215,1287–1292)
6. 5 tick을 epoch 양쪽에 배치 → 등록 ≤ cap+설정 prefetch, 실제 시작 ≤ cap. (H:1255–1287, devin_dispatch.ps1:3179–3180)
7. served=(3,0,0,0,0), 1석 반복 반환 → 배정 순서를 저장해 계속 적격인 그룹이 N회 안에 첫 배정. (H:1090–1100)
8. fair 0+CPU/RAM hold→정상 → 원인 보존, 순수 fair에서 SOL 0, CPU 회복 0→2→4. (H:955–1014, P:1810–1827)
9. d01 파일 저장 직후·ledger 저장 직후·응답 직전 각각 중단 → 같은 ID 1개, d20은 d01 수락 후 진행. (D:2908–2919, P:639–680,1210–1214)
10. 21 claim+5 status poller → reap당 lookup 1회, 읽기 경로 writer 배타 락 0. (C:210–219,322–327,1082–1087)
11. 오래된 generation+preimage 변경+동시 takeover → 신규 writer 최대 1, 구세대 인계 거절. (C:494–529, D:995–1002)
12. 401/403/429 동시 주입 → 재전송 0, 적격 SOL·로컬·검증만 진행. (D:963–984, sol62_fallback_executor.py:353–366)
13. 확정 미발사 일시 장애+MCP 재연결 → 한 계층만 지터 재시도, 등록 영수증 하나. (aws_retries.txt:1, D:2790–2800)
14. 동일 작업군 3/4/5 카나리 → 독립 PASS/h 사전 비열등 기준과 대기 개선을 함께 평가. (REPORT.md:153–159,193, external_sources_verified.json:25–33)

LOOP_CHECKS: 4/4
