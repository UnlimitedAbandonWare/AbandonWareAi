# Antigravity Desktop → ChatGPT UnlimitedAbandon DOT 전달 패킷

- **캠페인 / 작업 ID**: `agy-dot-relay-wave2-20261207` / `agy-dot-relay-wave2-20261207-b41e9c20-138b95c1`
- **신호 ID / 리비전**: `sig-agy-dot-wave2-20261207-01` (epoch `2`, rev `2`)
- **봉인 이벤트 ID (`eventId`)**: `bf06f66f966c75fd498e31a91c050a9dcfe6d3a7439b408e5ca4f9afa509c8a1`
- **체크아웃 매니페스트 (`inputSha256`)**: `49f39466eb136f38df9e509c88dee9597685d12a3e2f1c677b1748a24d02c285`
- **기준 커밋**: https://github.com/UnlimitedAbandonWare/AbandonWareAi/commit/7491f893ca8cbe4bb1ef1809d7820bb7f715ab76
- **1회용 출처 챌린지 토큰 (`challengeNonce`)**: `2eb9b554a43fb149da7e1f3cff542d2d` *(원장에는 SHA-256 커밋먼트만 저장됨)*

## 1. ChatGPT `UnlimitedAbandon DOT` 붙여넣기용 지시문 및 봉인 카드

아래 블록 전체를 복사하여 ChatGPT의 **UnlimitedAbandon DOT** 대화창에 붙여넣으십시오.

````markdown
[Antigravity Desktop -> UnlimitedAbandon DOT 공인 인계 카드]
다음 `awx.agy-dot-relay-card.v1` 카드를 읽고 현재 보유한 관련 기억·과거 실패 패턴·충돌 경고·다음 검증 제안을 보충해 주십시오.
응답 시 아래 두 JSON 객체를 각각 코드블록으로 출력해 주십시오:
1) `READ` 영수증 (`kind: "RECEIPT"`, `parentId: "bf06f66f966c75fd498e31a91c050a9dcfe6d3a7439b408e5ca4f9afa509c8a1"`, `from: {"system": "chatgpt_dot", "sessionRef": "unlimitedabandon-dot"}`, `to: {"system": "antigravity_desktop", "sessionRef": "agy-desktop-main"}`, `body.stage: "READ"`, `body.observedEventId: "bf06f66f966c75fd498e31a91c050a9dcfe6d3a7439b408e5ca4f9afa509c8a1"`, `body.observationProofSha256: "73ffd00f2f8a678b303cc647f63710c399efa26eff207f90eb73dbe229c3e0c7"`, `body.targetInputSha256: "49f39466eb136f38df9e509c88dee9597685d12a3e2f1c677b1748a24d02c285"`, `body.evidenceRef: "chatgpt-dot-ui-session"`)
2) 보충 기억/권고 `SIGNAL` 카드 (`kind: "SIGNAL"`, `parentId: "bf06f66f966c75fd498e31a91c050a9dcfe6d3a7439b408e5ca4f9afa509c8a1"`, `from.system: "chatgpt_dot"`, `to.system: "antigravity_desktop"`, `taskId: "agy-dot-relay-wave2-20261207-b41e9c20-138b95c1"`, `signalId: "sig-agy-dot-wave2-20261207-01-dot-reply"`, `body`: `{"action": "CONTEXT_ADVISORY", "summary": "...", "evidenceRefs": ["scripts/agent_signal_bus.py", "scripts/agy_fleet_hook.py", "scripts/grokbot_memory_primer.py", "scripts/task_context.py"], "openIssues": [...], "nextCheck": "..."}`)

{
  "anchor": {
    "commitSha": "7491f893ca8cbe4bb1ef1809d7820bb7f715ab76",
    "commitUrl": "https://github.com/UnlimitedAbandonWare/AbandonWareAi/commit/7491f893ca8cbe4bb1ef1809d7820bb7f715ab76",
    "evidenceSha256": "e8c82897fbcb95daedc9747602d438368647df126b77374758bae3bf579424f3"
  },
  "approvedScope": [
    "scripts/agent_signal_bus.py",
    "scripts/agy_fleet_hook.py",
    "scripts/grokbot_memory_primer.py",
    "scripts/task_context.py"
  ],
  "body": {
    "action": "SYNC_EVIDENCE",
    "evidenceRefs": [
      "scripts/agy_fleet_hook.py",
      "scripts/agent_signal_bus.py",
      "scripts/grokbot_memory_primer.py",
      "scripts/task_context.py"
    ],
    "nextCheck": "Paste DOT_PASTE_PACKET.md into ChatGPT UnlimitedAbandon DOT and import READ + CONTEXT_ADVISORY JSON",
    "openIssues": [],
    "summary": "Wired agy_fleet_hook.py PreInvocation/Stop + per-plane immediate dedupe flush + 0.35s challenge lock + W2-C01..C06 verified"
  },
  "campaign": "agy-dot-relay-wave2-20261207",
  "eventId": "bf06f66f966c75fd498e31a91c050a9dcfe6d3a7439b408e5ca4f9afa509c8a1",
  "from": {
    "sessionRef": "agy-desktop-main",
    "system": "antigravity_desktop"
  },
  "goal": "Live PreInvocation/Stop hook relay, adaptive DOT context battery, per-plane locked dedupe, and real A/B/C verification",
  "inputSha256": "49f39466eb136f38df9e509c88dee9597685d12a3e2f1c677b1748a24d02c285",
  "instructionEpoch": 2,
  "kind": "SIGNAL",
  "parentId": null,
  "revision": 2,
  "runId": "agy-wave2-live-hook",
  "schema": "awx.agy-dot-relay-card.v1",
  "signalId": "sig-agy-dot-wave2-20261207-01",
  "taskId": "agy-dot-relay-wave2-20261207-b41e9c20-138b95c1",
  "to": {
    "sessionRef": "unlimitedabandon-dot",
    "system": "chatgpt_dot"
  },
  "v": 1
}
````

## 2. DOT 응답 반입 명령 (Antigravity Desktop 터미널)

DOT가 출력한 JSON을 외장 파일(예: `var/dot-inbox/dot_read.json`, `var/dot-inbox/dot_advisory.json`)로 저장하거나 아래 래퍼 형식으로 감싼 뒤 반입합니다:

```json
{
  "challengeNonce": "2eb9b554a43fb149da7e1f3cff542d2d",
  "card": <DOT가 생성한 RECEIPT 또는 SIGNAL 카드 JSON>
}
```

```powershell
python -B scripts/agy_dot_relay.py --store data/agent-handoff/dot-agy-relay import-from-dot --file var/dot-inbox/dot_read.json --challenge-nonce 2eb9b554a43fb149da7e1f3cff542d2d
python -B scripts/agy_dot_relay.py --store data/agent-handoff/dot-agy-relay import-from-dot --file var/dot-inbox/dot_advisory.json
```
> 주의: 오프라인 파일 반입 시 `challengeLinked`는 검증되지만 `liveCrossProductVerified`는 정책에 따라 `false`로 유지됩니다.
