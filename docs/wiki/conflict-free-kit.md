---
{
  "sources": [
    {"path": "scripts/brief_overlap_map.py", "sha12": "3650567799c5"},
    {"path": "scripts/friction_kit/brief_send.py", "sha12": "8ad73ca38980"},
    {"path": "scripts/friction_kit/fk.ps1", "sha12": "a5afd3d9a918"},
    {"path": "configs/config-key-owners.yaml", "sha12": "9d0d7b577040"},
    {"path": "scripts/pc_audit/pca_common.py", "sha12": "5113aa9532c5"},
    {"path": "scripts/relay/status.py", "sha12": "ad9db5410778"}
  ],
  "verified_at": "2026-10-13T04:39:00+00:00",
  "owner_session": "devin-conflict-free-kit-07e05fdb"
}
---

# Conflict-Free Kit — 지시서 겹침 지도 · 보내기 게이트 · 멈춘 세션 감지

여러 Devin/Codex/agy 지시서가 동시에 대기해도 같은 파일·같은 설정 키를 겹쳐
고치지 못하게 하는 도구 세트. 2026-10-13 사고(순서 무시 병행 실행, 선행 산출물
없이 시작, 같은 지시서 3중 오픈, 세션 창 6개)를 막기 위해 만들었다.

## 구성

| 도구 | 역할 |
|---|---|
| `fk map` / `scripts/brief_overlap_map.py` | PASTE_*.txt 스캔 → 겹침 행렬 + GO/QUEUED_BEHIND/MERGE_INTO 판정 → `data/agent-relay/BRIEF_MAP.md`+`.json` |
| `fk send <지시서>` / `scripts/friction_kit/brief_send.py` | 중복·겹침·선행조건 게이트 → 통과 시 클립보드 복사 + `SENT.jsonl` 기록, 아니면 exit 3 |
| `configs/config-key-owners.yaml` | `search.*`/`vision.*`/`input.*`/`router.*`/`remote.*` 접두어 소유 지시서 선언 → 같은 키 정의 시 `MERGE_INTO` |
| relay `status` STALE 열 | ledger STATUS 없음 + journal 3h+ 정지 + 활성 lease 없음 → `STALE`(표시만, 자동 종료 없음) |
| `.agents/rules/brief-send-gate.md` | 지시서는 `fk send` 통과 후에만 보낸다는 규칙 |
| `.agents/skills/demo1-brief-sequencer` | 여러 지시서 대기 시 실행 절차 스킬 |

## 공유 구현(중복 없음)

- 범위 추출: `scripts.orch.intent.brief_paths` — `fk check`(`brief_preflight`)와
  같은 추출기를 `brief_overlap_map`이 그대로 호출
  (`scripts/brief_overlap_map.py:155` 스캔, `:261` 판정).
- 겹침 판정: `scripts.orch.intent.overlaps` — `fk check`의 `launch_conflicts`와
  같은 glob 교집합 함수.
- 활성 lease: `__patch_drop__/source-edit-locks/*/lease.json`의 `targetPaths` —
  `launch_conflicts`가 읽는 것과 같은 저장소.
- STALE 판정: `scripts.pc_audit.pca_common.session_stale`
  (`scripts/pc_audit/pca_common.py:129`) — pc_audit `chk_session_stale`
  (configs/pc_audit/rules.json `session_stale`)과 relay status
  (`scripts/relay/status.py:117`, 임계값 `:128`)이 같은 함수를 호출.
  임계값 기본 3h, `AWX_RELAY_STALE_HOURS` 또는 rules.json `params.hours`로 변경.
- send 게이트 단계는 `scripts/friction_kit/brief_send.py:112`(gate)와
  `:65`(선행 DONE 판정)에 있다.

## 사용 절차

```powershell
fk map --order camera-capture-finish-wp2,display-remote-input-r1,input-device-harmony,passive-websearch-signal,fast-vision-direct,domain-router-shadow,leftovers-resume-1013
fk send C:\Users\nninn\Downloads\PASTE_DEVIN_camera-capture-finish-wp2_20261013.txt --order <같은 순서>
# exit 0 → 클립보드에 복사됨 → 대상 창에 붙여넣기. exit 3 → 이유 해결 후 재시도.
```

- 선행조건: `QUEUED_BEHIND <x>`인 지시서는 `<x>`의 `STATUS=DONE`
  (relay queue DONE 행 또는 handoff `STATUS*`)이 있어야 통과.
- 재전송: 같은 sha가 `SENT.jsonl`에 있으면 거절 — `--again`으로만 재전송.
- `UNKNOWN` = 지시서 형식이 달라 추출 실패 — 수동 매핑으로 진행(HOLD 분기).

## 판정표 읽기

- `GO` — 앞 차례와 겹침 없음, 지금 보내도 됨.
- `QUEUED_BEHIND <x>` — 같은 파일 쓰기 범위 겹침 → `<x>` 완료 후.
- `MERGE_INTO <x>` — 같은 설정 키(또는 소유 접두어 키) 정의 → 키 부분만
  `<x>` 지시서에 합친다.
