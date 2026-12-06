[CODEX GPT-6.2-SOL SUCCESS] Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-153224-exec-9b2btalx

--- Output ---
**Antigravity 호스트가 네이티브 `CHECKPOINT` 생성, 단계별 출력 저장, 프롬프트 캐시를 제어합니다. 저장소는 체크포인트를 관측하고 검증된 작업 상태를 복구합니다.**  
**`campaign.json`을 정본으로 유지하고, Anchor·검증 원장·격리된 주장·Tombstone을 최대 2,400바이트 카드로 투영합니다. 검증 대상 파일이 1바이트라도 바뀌면 해당 `PASS`는 `STALE_PASS`로 강등됩니다.**  
**`PreInvocation` 훅은 네이티브 체크포인트당 900바이트 미만의 재앵커를 한 번만 반환합니다. 40분·wave 경계는 복구 스냅샷을 갱신하고, MCP는 고정된 스냅샷을 조회합니다.**

## 현재 경계와 소스 근거

| 경계 | 현재 동작과 설계 근거 |
|---|---|
| **Antigravity 호스트** | 호스트가 `transcript.jsonl`의 `CHECKPOINT`, `.system_generated/steps/*/output.txt`, 모델 요청의 캐시 프리픽스를 관리합니다. 캠페인 본 세션에서 단계 출력 파일과 `cache_read_tokens` 필드를 확인했고 `CHECKPOINT`는 0건이었습니다. 캠페인에 열거된 장시간 세션 두 개에서는 `CHECKPOINT` 17건 모두 `DONE`과 `# Resuming from a compaction` 제목이 일치했습니다. 약 512K는 관측 가설로 두고 이벤트로 트리거합니다. 토큰 계측으로 프리픽스 구성이나 캐시 적중을 확정할 수 없습니다. [CAMPAIGN.md:12](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12) · [agy_fleet_hook.py:114](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:114) · [session_telemetry_extract.py:232](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/session_telemetry_extract.py:232) |
| **훅과 MCP** | `PreInvocation` 훅이 `injectSteps`를 반환합니다. 현재 중복 방지 키는 invocation 번호와 프롬프트 해시를 결합한 TTL 키입니다. 플릿 조회 키에도 프롬프트가 포함되어 지시가 바뀌면 달라질 수 있습니다. `agy_turn_cockpit`은 요청 시 상태를 반환하며, 장시간 실행 중인 MCP의 리로드 목록에는 등록된 도구 핸들러가 포함되지 않습니다. [.agents/hooks.json:4](/C:/AbandonWare/demo-1/demo-1/src/.agents/hooks.json:4) · [agy_fleet_hook.py:159](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:159) · [agy_fleet_hook.py:307](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:307) · [task_completion_gate.py:247](/C:/AbandonWare/demo-1/demo-1/src/scripts/task_completion_gate.py:247) · [agy_fleet_mcp.py:85](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:85) · [agy_fleet_mcp.py:219](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:219) |
| **캠페인 엔진** | 현행 `WAVE_CARD_SCHEMA`는 1,600B 카드입니다. 드리프트는 `intentSha256` 불일치 또는 미완료 작업이 있는 상태에서 마일스톤 이후 2,400초 경과로 판단합니다. 지시 수집은 revision과 240자 요약을 남기며 후속 wave는 상태 저장 뒤 별도로 추가합니다. 일반 `PASS` 경로는 `passed` 인자와 당시 파일 해시를 저장합니다. 새 계약에서는 이 경로들의 결과를 수락 전에 증거와 결합해야 합니다. [agy_continuous_engine.py:49](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:49) · [agy_continuous_engine.py:1638](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1638) · [agy_continuous_engine.py:1674](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1674) · [agy_continuous_engine.py:1818](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1818) |
| **Codex 인계** | `checkpoint_doctor`의 revision CAS·명시적 supersession·파일 해시 및 전달 영수증 검사를 재사용합니다. `resume_card.py`는 현재 지시 참조와 revision이 일치할 때 계약을 읽고, 기록된 완료 상태에는 증거 검사 여부를 명시합니다. 인계는 스냅샷 해시와 기존 실행 ID를 연결합니다. [checkpoint_doctor.py:410](/C:/AbandonWare/demo-1/demo-1/src/scripts/checkpoint_doctor.py:410) · [checkpoint_doctor.py:547](/C:/AbandonWare/demo-1/demo-1/src/scripts/checkpoint_doctor.py:547) · [resume_card.py:101](/C:/AbandonWare/demo-1/demo-1/src/tools/codex-context/resume_card.py:101) · [resume_card.py:149](/C:/AbandonWare/demo-1/demo-1/src/tools/codex-context/resume_card.py:149) |

## 상태 계약과 2,400B 카드

`agy_context_sentinel.py`는 로그 커서·이벤트 키·카드 직렬화를 담당합니다. `agy_continuous_engine.py`는 기존 `CampaignStore` 락과 원자적 저장을 사용해 지시·증거·Tombstone·주입 상태를 갱신합니다. `stateRev`는 상태 갱신마다, `instructionEpoch`는 승인된 사용자 지시마다, `checkpointEpoch`는 새 네이티브 체크포인트마다 증가합니다. [agy_continuous_engine.py:218](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:218) · [agy_continuous_engine.py:248](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:248)

```json
{
  "v": 1,
  "campaign": "agy-ctx",
  "binding": "bind-01",
  "stateRev": 42,
  "instructionEpoch": 2,
  "checkpointEpoch": 3,
  "snapshot": {"ref":"state/42","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "immutableAnchor": {
    "goal": "주요 수락 조건을 검증한다",
    "instructionChain": [
      {"epoch":1,"directiveSha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","supersedes":null,"constraints":["c1","c3"],"nonGoals":["n1"]},
      {"epoch":2,"directiveSha256":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc","supersedes":1,"constraints":["c1"],"nonGoals":["n1"]}
    ]
  },
  "verifiedStateLedger": [
    {"id":"v1","epoch":2,"taskId":"d04","runId":"run-04","fact":"artifact-bytes","postimages":{"out/d04.md":"dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"},"receiptRef":null}
  ],
  "claimQuarantine": [
    {"id":"q1","epoch":2,"taskId":"d09","runId":"run-09","claim":"DONE","reason":"RECEIPT_MISSING"}
  ],
  "supersededTombstones": [
    {"key":"constraint:c3@1","kind":"constraint","byEpoch":2,"causeRef":"directive:2"}
  ],
  "omitted":{"instructions":0,"verified":0,"claims":0,"tombstones":0},
  "nextCheckId":"check-d09"
}
```

- **ImmutableAnchor** — 최초 목표와 확정된 지시 행은 영구 보존합니다. 신뢰된 사용자 메시지 참조와 원본 지시 바이트의 SHA-256으로 중복을 판정합니다. `expectedInstructionEpoch` CAS 한 번으로 새 지시, 유효 제약·비목표, Tombstone, 후속 wave를 함께 커밋합니다. 제약 ID는 같은 스냅샷에서 정확한 문구로 해석합니다. 현재 적용 목표가 바뀌면 새 지시 행에 기록합니다.
- **VerifiedStateLedger / ClaimQuarantine** — 파일 존재·내용 사실에는 live SHA-256을 요구합니다. 수락 조건의 `PASS`에는 독립 검증자가 발행한 영수증과 일치하는 postimage를 요구합니다. 영수증은 `taskId`, Devin `runId` 또는 SOL `threadId`, 발행자, 검증 범위·환경, 지시 epoch와 postimage에 귀속됩니다. 누락·불일치·자기 검증 주장은 격리합니다. 파일이 바뀌면 `STALE_PASS`로 강등하고 해당 DAG 의존성과 종료 판정을 다시 계산합니다. 삭제·읽기 실패는 `EVIDENCE_UNAVAILABLE`로 처리합니다. 영향받지 않은 완료 작업은 근거를 보존하고, 현재 범위에서도 유효함이 확인될 때 재사용합니다. [agy_continuous_engine.py:188](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:188) · [agy_continuous_engine.py:1478](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1478) · [agy_continuous_engine.py:1724](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1724)
- **SupersededTombstones** — 키는 `kind:scope/entity@version`입니다. 기각된 가설, 닫힌 HOLD, 교체된 상한·규칙·사용자 제약을 원인 참조와 함께 기록합니다. 요약이나 늦게 도착한 작업자 결과가 같은 키를 다시 제시하면 Tombstone이 우선합니다. 재개는 새 버전과 현재 권한 또는 새 증거를 요구합니다.
- **크기 제한** — 전체 지시 체인·증거·Tombstone·작업 ID는 스냅샷에 보존합니다. 카드에는 최신 지시와 다음 행동에 필요한 항목을 우선 싣고 생략 수를 표시합니다. UTF-8 최종 직렬화가 2,400B를 넘으면 스냅샷 참조와 해시가 든 카드로 축소하고, 권한에 필요한 항목을 조회한 뒤 재개합니다. 위 예시의 압축 JSON은 **1,139B**입니다. `snapshot.sha256`은 참조 대상 스냅샷 바이트의 해시입니다.

## 감지와 복구

1. **세션 결합 및 증분 감지** — 검증된 workspace·`conversationId`·campaign·manifest 소유자를 결합합니다. 공유 digest의 `bound=false` 상태에서는 결합을 확정할 때까지 주입과 새 배정을 보류합니다. 결합 후 `PreInvocation`에서 파일 ID와 바이트 커서로 새 JSONL만 제한적으로 읽습니다. 줄바꿈까지 도착한 최상위 `type=CHECKPOINT`, `status=DONE`, 재개 제목을 확인합니다. 이벤트 키는 `SHA256(conversationId || NUL || created_at || NUL || SHA256(content UTF-8))`입니다. 파일 교체나 잘림 뒤에도 지속된 이벤트 키로 중복을 막습니다. 로그 원문과 단계 출력은 카드에 싣지 않습니다. [agy_fleet_hook.py:92](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:92) · [agy_fleet_hook.py:135](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:135)
2. **경계에서 스냅샷 확정** — 네이티브 이벤트, 확정된 wave 전환, 미완료 작업이 있는 상태에서 2,400초 경과를 처리합니다. 40분·wave 경계는 마지막 마일스톤 ID·wave 전환 ID로 중복 제거하고 스냅샷만 갱신합니다. 네이티브 이벤트가 함께 발견되면 동일 스냅샷을 사용합니다. 5개 SOL `threadId`와 최대 20개 Devin `runId`는 기존 manifest와 영수증으로 대조합니다. 수락과 재배정에는 현재 증거와 admission을 적용합니다. [agy_continuous_engine.py:81](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:81) · [agy_fleet_mcp.py:699](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:699)
3. **한 번만 반환** — 캠페인 락 안에서 현재 체크포인트의 발행 권리를 예약합니다. 기존 invocation TTL 중복 검사 전에 체크포인트 경로를 평가하고, 같은 이벤트를 관측한 다른 호출은 `{}`를 반환합니다. 승자는 `injectSteps`에 `ephemeralMessage` 하나를 반환합니다. 메시지는 campaign·binding·두 epoch·state revision·스냅샷 참조·SHA-256·다음 조회만 담습니다. 예시의 **전체 훅 응답은 271B**입니다. 호스트 수신 ACK가 확인되지 않은 경계에서 프로세스가 종료되면 `EMIT_UNKNOWN`을 기록하고, 자동 재주입 대신 동일 참조의 명시적 MCP 조회로 복구합니다. 보장 범위는 **repo의 자동 발행 최대 1회**입니다. [agy_fleet_hook.py:368](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:368)
4. **고정된 참조로 재개** — 제안하는 `agy_turn_cockpit(focus="continuity:<campaign>:<rev>")`는 읽기 전용입니다. 통상 응답에는 고정 포인터 또는 제한된 한 페이지를 반환합니다. 전체 2,400B 카드는 별도 명시 조회로 가져와 기존 cockpit 응답 예산을 지킵니다. 작업 배정·DAG 진행·최종 수락 직전에 revision, 현행 제약, 관련 해시를 다시 확인합니다. 후속 턴의 정적 프리픽스는 동일하게 유지하고 센티널은 반복 주입을 생략합니다. 구버전 MCP는 `CONTINUITY_UNSUPPORTED`로 다루며, 캐시 효과는 같은 모델의 실제 `cache_read_tokens`로 검증합니다. [agy_fleet_mcp.py:204](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:204) · [agy_fleet_mcp.py:237](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:237) · [agy_continuous_engine.py:1753](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1753)

## 반증 가능한 수락 조건

| 입력 | 기대 결과 |
|---|---|
| 사용자 메시지에 재개 제목 삽입 → 실제 `CHECKPOINT` 행을 두 번에 걸쳐 기록 → 훅 두 개 동시 호출 | 사용자 메시지와 미완성 행에는 주입 0회. 완성된 이벤트에만 `<900B` 응답 1회. 프로세스 재시작과 로그 재생 뒤에도 추가 주입 0회. |
| 2,399초 → 2,400초 → wave 전환과 네이티브 이벤트 동시 관측 | 2,399초에는 시간 트리거 없음. 2,400초에는 스냅샷 갱신 1회. 동시 경계에서 스냅샷 1개와 네이티브 재앵커 1개. |
| Devin 20개가 모두 `DONE`을 반환하고, 독립 영수증이 있는 산출물 하나의 바이트를 변경 | 미검증 주장은 격리. 변경된 `PASS`는 `STALE_PASS`. 해당 의존 작업과 최종 수락이 차단됨. |
| epoch 2에서 제약 교체와 HOLD 종료 후, epoch 1 요약·작업자 `PASS` 도착 | 최신 제약과 Tombstone이 유지됨. 기존 실행 ID를 유지하고, 늦은 `PASS`는 현행 범위 재검증 전까지 격리됨. |
| 한글·이스케이프를 포함한 최종 직렬화가 2,400/2,401B 또는 899/900B | 각각 허용/참조형 카드, 허용/발행 거절. 정상 후속 턴에서 센티널 출력 0B. |

`HEAD`는 `d325a1e2d00e`로 확인했습니다. 이번 검증은 저장소 소스, 허용된 로컬 로그 메타데이터, 예시의 직렬화 크기에 한정했습니다. 파일 변경·Gradle·외부 API 호출 없이 설계를 작성했으며, 실제 Desktop 훅 전달과 캐시 효과는 구현 후 수락 항목입니다.

LOOP_CHECKS: 3/3
