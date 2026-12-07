<!-- SOL Role: sol-1 | Model: gpt-6.2-sol | Effort: high | Thread: 01a24e23-c9bb-7e60-a4bf-94caa117f4d6 -->

# SOL-01 · 한계 투자 가치 기반 시간 예산 정책

`TimeBudgetPivotPolicy`와 `reward_time_budget_pivot.py`는 다음 작업 단위가 추가 시간과 자원을 쓸 가치가 있는지 결정한다. 두 구현은 산식과 상태 전이 명세를 공유하고, 실행 권한과 예산은 각자의 런타임에서 관리한다.

## 1. 원시 보상과 투자 결정

- `RewardScoringEngine.score()`는 메모리 적합도를 평가하고, `reinforce()`는 그 점수로 `rewardMean`과 `hitCount`를 갱신한다. 여기에 요청 지연이나 슬롯 비용을 섞으면 같은 메모리의 학습 통계가 당시 실행 환경에 따라 달라진다. [RewardScoringEngine.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/reinforcement/RewardScoringEngine.java:48)
- `NeedleOutcomeRewarder`는 유효한 probe에 `0.5 × docsUsedInTopN + 2 × qualityDelta`, 비유효한 실행에 `−0.2`를 부여하고, 실행 결과를 기록해 causal probe에 전달한다. 투자 비용을 여기에 추가하면 probe의 기여도와 실행 당시의 자원 압력이 하나의 학습 신호에 섞인다. [NeedleOutcomeRewarder.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/search/probe/NeedleOutcomeRewarder.java:28)
- `RewardScoringEngine`, `NeedleOutcomeRewarder`, `LlmRouterBandit`, CFVM의 원시 보상 산식·갱신·저장 계약을 보존한다. 파생 정책은 이미 기록된 결과를 읽어 자기 범위의 추정치로 변환한다. 정책 평가를 위해 보상 산출기를 재호출하거나 파생 점수를 학습 표본으로 되돌리는 경로는 금지한다. `LlmRouterBandit`과 CFVM의 내부 구현은 지정 파일 범위 밖이며, 이 명세에서 두 구성요소의 보호 경계만 정의한다.

## 2. 한계 순투자 가치

후보 \(a\)는 완료 기준, 실행 비용 상한, 확보할 증거가 정해진 다음 작업 단위다. 모든 후보를 같은 상태 스냅샷과 종료 시한에서 비교하고, 이미 소비한 비용은 제외한다.

\[
V(a)=p_{\mathrm{success}}(a)\,(1-u(a))\,G(a)-C_t(a)-C_c(a)-C_o(a)-C_s(a)
\]

| 항 | 정규화 및 계산 |
|---|---|
| 성과 \(Q\) | \(q_k=\operatorname{clip}_{[0,1]}((m_k-L_k)/(U_k-L_k))\), \(Q=\sum_k w_kq_k\). 기준별 \(U_k>L_k\), \(w_k\ge0\), \(\sum_k w_k=1\). 낮을수록 좋은 지표는 방향을 먼저 반전한다. 필수 수락 기준은 개별 통과 여부로 판정한다. |
| 성공확률 \(p_{\mathrm{success}}\) | 동일 런타임·정책 버전·후보 유형에서 \(p=(s+1)/(n+2)\). \(n\)은 판정 가능한 완료 시도 수, \(s\)는 시한 내 해당 후보의 증거 기준을 충족한 수다. 미확인 결과는 성공 표본으로 집계할 수 없다. |
| 불확실성 \(u\) | \(u=1-\frac{n}{n+\kappa}d\), \(\kappa>0\). \(d\in[0,1]\)은 관측된 추정 입력의 가중 커버리지이며 입력 가중치 합은 1이다. 표본이 없으면 \(u=1\)이다. |
| 기대 이득 \(G\) | 성공을 조건으로 \(G=\sum_{k\in K(a)}w_k\min(1-q_k,\max(0,F_k(x+\Delta x,g')-F_k(x,g)))\). \(K(a)\)에는 새로 확보할 수 있는 수락 기준만 포함한다. |
| 시간 \(C_t\) | \(\lambda_t\,\hat t_{90}/T_{\mathrm{ref}}\). \(\hat t_{90}\)은 준비·대기·인계 비용을 포함한 추가 경과 시간의 p90 추정치다. |
| 연산 \(C_c\) | \(\sum_r\lambda_r\,\hat c_{90,r}/C_{\mathrm{ref},r}\). \(r\)은 토큰이나 슬롯 점유처럼 해당 런타임에서 계량하는 자원이다. |
| 기회비용 \(C_o\) | \(\lambda_o\sum_{j\in D(a)}\max(0,E[Q_j\mid\text{제시간}]-E[Q_j\mid\text{지연}])\). \(D(a)\)는 후보 때문에 지연되는 별도의 승인된 작업 집합이다. 같은 비교에서 경쟁하는 후보의 점수는 이 항에 다시 차감할 수 없다. |
| 전환 \(C_s\) | \(\lambda_s I_{\mathrm{switch}}\). 실행 경로나 소유권을 바꿀 때 드는 조정 비용을 한 번 부과한다. 이미 시간·연산·성과에 반영한 전환 비용은 제외한다. |

기준 시간과 자원량은 양수, \(\lambda\)는 유한한 음이 아닌 값으로 설정하고 평가 범위 동안 고정한다. 비용은 성과 단위로 환산하며 기준량을 넘으면 비율이 1을 초과할 수 있다. 비용 상한이나 필수 입력을 확인할 수 없는 후보는 실행 자격을 얻지 못한다. 잔여 예산 검사는 \(V\) 계산보다 우선한다.

## 3. 성과 곡선과 중복 기여 억제

기준 \(k\)마다 \(x\ge0\)는 고정 기준량으로 정규화한 유효 투입, \(g\in\{0,1\}\)은 선행조건 확인 여부다. \(0<b_1<b_2\), \(\alpha,\beta>0\), \(A_1,A_2,A_3\ge0\), \(\sum_i A_i\le1\)로 설정한다. 아래 식에서 \(z^+=\max(0,z)\)다.

\[
F_k(x,g)=
\underbrace{A_1\frac{1-e^{-\alpha\min(x,b_1)}}{1-e^{-\alpha b_1}}}_{\text{초기 충분성}}
+\underbrace{g A_2\,\operatorname{clip}_{[0,1]}\!\left(\frac{x-b_1}{b_2-b_1}\right)}_{\text{선행조건 충족 후 급상승}}
+\underbrace{g A_3(1-e^{-\beta(x-b_2)^+})}_{\text{수확 체감}}
\]

- 초기 구간에서 빠르게 최소 성과를 확보한다. 선행조건을 충족하면 중간 구간의 기울기는 \(A_2/(b_2-b_1)\)이다. 급상승이 필요한 기준에서는 이 값을 초기 구간의 끝 기울기와 마지막 구간의 시작 기울기 \(A_3\beta\)보다 크게 설정한다.
- 선행조건 작업은 후속 검증까지 한 후보로 묶어 평가할 수 있다. 묶음 전체가 시한·자원 한도에 들어올 때만 성공 시나리오에 \(g'=1\)을 사용하며, 실행 중에는 증거 확인 후에만 \(g=1\)로 전이한다.
- 중복 판정 키는 `(범위 ID, 기준 ID, 검증 대상 버전, 정규화한 증거 ID)`다. 에이전트·재시도 ID는 키에서 제외한다. 같은 증거를 대상으로 한 후보는 실행 전에 원자적으로 예약하고, 검증을 통과한 유효 예약만 한 번 반영한다. 실패하면 예약을 해제하며, 만료되거나 교체된 예약의 늦은 결과는 반영할 수 없다.
- 같은 기준에 새로운 증거가 도착해도 인정하는 파생 이득은 \(\max(0,q_{k,\mathrm{after}}-q_{k,\mathrm{before}})\)뿐이다. 독립 검증은 사전에 별도 기준으로 정의하고 독립성이 확인됐을 때만 반영한다. 중복 실행에 실제로 든 시간과 연산은 모두 계상한다.

## 4. 8상태 전이

각 결정점에서 **취소·시한·권한 → 완료 기준 → 후보 실행 가능성 → 순가치** 순으로 검사한다. 필수 기준과 충분성 임계치가 모두 충족되면 `STOP(COMPLETE)`으로 정상 결과를 확정한다. 그 전에 더 실행할 수 없으면 계약에 맞는 검증된 부분 결과가 있을 때 `RETURN_PARTIAL`, 그 외에는 `STOP`이다. 취소 후에는 해당 요청의 취소 계약을 따른다.

실행 가능한 후보 중 \(V>\varepsilon\), \(\varepsilon\ge0\)인 최고값을 택한다. 현재 경로도 이 조건을 만족하면 새 경로가 현재 경로보다 \(h\ge0\)을 **초과**해 개선될 때만 전환한다. 동점은 현재 경로, 더 짧은 \(\hat t_{90}\), 고정 후보 ID 순으로 결정한다.

| 상태 | 실행 및 다음 전이 |
|---|---|
| `CONTINUE` | 현재 경로의 계획된 단위 하나를 실행하고 증거 경계에서 재평가한다. |
| `DEEPEN` | 같은 목표에 추가 투입한다. 확인된 선행조건 또는 선행조건을 포함한 묶음의 기대 이득이 투입을 정당화해야 한다. |
| `REDUCE` | 동일 수락 기준을 충족할 수 있는 더 저렴한 단위를 실행한다. 현재 잔여 시간과 자원 상한을 적용한다. |
| `PIVOT` | 같은 목표의 대체 경로를 선택한다. 전환 비용과 전환 임계치를 적용하고 대체 경로의 첫 증거 경계에서 재평가한다. |
| `COMPACT` | 확인된 증거와 미해결 기준을 보존하면서 컨텍스트를 압축한다. 뒤따르는 작업까지 묶어 순가치를 평가하고 압축 후 예산을 다시 확인한다. |
| `HANDOFF` | 권한이 확인된 실행 주체에 증거·잔여 예산·수락 기준을 넘긴다. 인수 확인 후 소유권을 전이하고, 실패하면 기존 소유자가 남은 예산에서 재평가한다. |
| `RETURN_PARTIAL` | 허용된 부분 결과와 미충족 기준을 반환하는 종료 상태다. |
| `STOP` | 완료·취소·예산 소진·실행 가능 후보 부재 중 실제 종료 사유를 기록하는 종료 상태다. |

실행 상태는 행동 하나가 끝날 때마다 새 관측으로 재평가한다. 시작 가능 조건은 \(\hat t_{90}+\) 종료 처리 예약 시간 \(\le\) 권위 있는 잔여 시간이고, 해당 자원 상한 및 권한도 충족해야 한다. p90은 후보 선별에 쓰고, 실행 타임아웃은 실제 잔여 시간으로 제한한다.

## 5. Work A와 Work B의 실행 경계

| 경계 | Work A · `TimeBudgetPivotPolicy` | Work B · `reward_time_budget_pivot.py` |
|---|---|---|
| 소유권 | Java `/chat`의 현재 요청. 기존 활성화 조건을 통과한 요청의 단계 진입점에서 평가한다. | Python 개발 에이전트 플릿의 작업·실행 범위. 기존 디스패처가 다음 작업의 시작·할당 전에 평가한다. |
| 예산 권위 | 요청의 단조 시계 `TimeBudget`과 적용되는 단계·세션 상한 중 가장 짧은 한도. `HANDOFF`는 같은 요청 안의 승인된 단계에만 적용한다. | 디스패처의 작업 마감·슬롯·자원 한도와 소유권 기록. 대기·재시도·인계 후에도 원래 작업의 상한을 적용한다. |
| 설정과 상태 | 제안 설정 `search.zero100.pivot.*`. 요청 단위 상태와 응답별 관측 기록을 사용한다. | 플릿 설정의 독립 `reward_time_budget_pivot` 섹션. 작업·실행 ID별 원장과 영수증을 사용한다. |
| 격리 계약 | 양쪽은 산식·상태명·합성 검증 벡터를 공유할 수 있다. | 설정 로더, 활성화 값, 보정 데이터, 실행 상태, 예산 차감, 취소, 텔레메트리는 런타임별로 독립한다. 교차 호출이나 자동 설정 폴백은 허용하지 않는다. |

현재 `Zero100SessionAspect`는 진입 시 스케줄을 만들고 `proceed()` 이후 `finally`에서 예산 피드백을 기록한다. 따라서 현재 요청의 중단·축소 결정은 실제 단계 시작 전에 연결해야 한다. `TimeBudgetGuard`의 기존 fallback 신호는 후보의 실행 자격에 반영하고, `TimeBudget.remainingMillis()==0`은 별도의 실행 금지 조건으로 적용한다. `TimeBudget.cancel()`은 새 작업 시작을 막는 협력적 취소이므로 진행 중인 원격 호출에는 잔여 예산으로 제한된 타임아웃이 필요하다. [Zero100SessionAspect.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/aop/Zero100SessionAspect.java:105), [TimeBudgetGuard.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/timebudget/TimeBudgetGuard.java:44), [TimeBudget.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/abandonware/ai/addons/budget/TimeBudget.java:41)

구현 수락 시 양쪽에 같은 합성 벡터를 적용해 \(V\)와 상태 전이를 대조한다. 필수 사례는 선행조건 묶음, 중복 결과 동시 도착, 예산 0에서 신규 실행 차단, 원시 보상 갱신 계약 보존, 한쪽 설정 변경이 상대 런타임에 영향을 주지 않는 경우다. 이번에는 지정 파일 다섯 개를 읽고 설계를 대조했으며, 구현·런타임 검증은 수행 범위 밖이다.

LOOP_CHECKS: 5/5