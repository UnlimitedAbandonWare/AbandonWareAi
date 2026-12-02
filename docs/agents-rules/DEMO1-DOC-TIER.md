# DEMO1-DOC-TIER — 문서 등급·범위 우선순위 (SSOT, 2026-10-18 Grok Bot)

적용: 모든 에이전트(Codex, Devin, dot, Grok CLI, agy, Clean, Grok Bot, GPT Pro 지시서). 사용자 IDEA(2026-10-18 14:13 KST): "더 상위 문서가 이기고, 우선순위 낮은 문서(예: Even Realities)는 MRBD에 적용할 수 없다."
레지스트리(기계 판독): `docs/agents-rules/doc-tier-registry.yaml` · 검사기: `python -B scripts/doc_tier_check.py` (ERROR 있으면 exit 1).

## 1. 등급 (높을수록 이김)
| 등급 | 무엇 | 예 | 수정 규칙 |
|---|---|---|---|
| T0 | 사용자 확정 사실 + 코드 앵커 | MRBD 화면 600x600 (`meta/index.html:5`, `:13`), "대상은 MRBD뿐, G2는 참고"(사용자 2026-10-17 18:46 KST) | 사용자만 바꾼다. 에이전트는 읽기·인용만 |
| T1 | 현재 유효 규칙·숫자 SSOT | `AGENTS.md`, `docs/agents-rules/*`, `docs/volatile-knobs.md`, 이 파일 | append-only. 고칠 때는 코드 file:line 근거 + `.bak-<tag>-<ts>` + ledger 1줄 (근거 없는 재작성 금지) |
| T2 | 현재 설계·레퍼런스·스킬 | `.agents/skills/demo1-meta-display-*`, `docs/meta-display-*.md`, `docs/research/TALK-CUE-LANE-SPEC-*` | 자유 수정, 단 T0/T1과 다르면 T2가 진다 |
| T3 | 다른 기기·탐색·채택 안 된 제안 | Even G2/G1 문서, `TALK-CUE-LANE-RESEARCH-*`, `g2-conversate-output-design.md` | 맨 위 배너 1줄 필수. 해당 기기 범위 밖에서는 사실로 쓰지 않는다 |
| T4 | 기록·로그·아카이브 | `docs/PROJECT_STATUS.md` 표의 날짜 행, `docs/agent-archive/**`, `data/agent-handoff/**`, `GROK_DOT_CHANNEL.md`, `*.bak*` | 당시 기준 기록. 현재 값의 근거로 쓰지 않는다(현재 값 = T1/T0) |

## 2. 범위(scope) — 등급만으로는 부족해서 추가한 것 (PLUS)
문서 하나에 등급 하나만 주면 충돌이 남는다. 그래서 **기기(device) × 측면(facet)** 으로 범위를 같이 적는다.
- device: `mrbd`(Meta Ray-Ban Display, 현재 유일한 표시 대상) · `even-g2` · `even-r1` · `fold6` · `web-chat` · `any`.
- facet: `geometry`(해상도·화면 크기·줄 수·글자 px) · `hardware`(FOV·밝기·렌즈) · `knobs`(설정 범위·기본값) · `behavior`(UX 동작) · `input`(조작 입력).
- 규칙 A: **다른 기기 문서의 geometry/hardware 값은 MRBD에 절대 적용 안 됨** (등급 무관). 예: G2 640x350·576x288 → MRBD 아님. MRBD는 600x600.
- 규칙 B: 다른 기기의 **behavior** 는 사용자가 T0로 채택한 항목만 들어온다(문서 통째로가 아니라 결정 1줄 단위). 예: 2026-10-17 18:00 KST 사용자 채택 "전사 유지, AI cue만 idle 자동 숨김" (channel 1345).
- 규칙 C: `even-r1`(R1 링)은 MRBD의 **input** 측면에서는 현재 유효(T2, `configs/input-devices.yaml`). Even 이라는 이름만으로 T3 처리하지 않는다.
- 규칙 D: 숫자(knobs)는 **코드가 T0 앵커**, 문서는 거울. 문서와 코드가 다르면 코드가 이기고 문서를 고친다(`LensDisplayPrefs.java` MIN/MAX·`defaults()`, `receiver.js` `normDisplay`).

## 3. 충돌 처리 (에이전트 행동)
1. 같은 사실에 값이 둘 → 높은 등급이 이김. 같은 등급이면 코드 앵커 > 최신 날짜 > 나머지.
2. 낮은 쪽을 지우지 않는다. 높은 쪽을 따르고 ledger 또는 채널에 1줄: `DOC-TIER CONFLICT <fact> <winner file:line> > <loser file:line>`.
3. 왜 있는지 모르는 문서는 고치기 전에 레지스트리 `why` 를 본다. 레지스트리에 없으면 고치지 말고 레지스트리 항목부터 추가(append).
4. 다른 기기 조사 문서를 새로 만들면 첫 줄 아래에 배너 1줄:
   `> DOC-TIER: T3 · device=<기기> · MRBD 범위 밖(geometry/hardware 적용 금지) · SSOT docs/agents-rules/DEMO1-DOC-TIER.md`
5. 작업 끝에 `python -B scripts/doc_tier_check.py` → ERROR 0 확인 (MRBD 표시 작업이면 필수).

## 4. 왜 이 방식인가 (사용자 안 대비)
- 사용자 안(문서 등급) 그대로 채택 + 범위(device×facet)·코드 앵커·검사기를 더함. 등급만 쓰면 (a) R1 링 같은 유효한 Even 입력 문서까지 막고, (b) T1 문서 자체가 코드와 어긋나도 못 잡는다(실측: `volatile-knobs.md` 전사 줄 범위 1–8 vs 코드 3–8).
- 대량 편집 대신 레지스트리 1개 + T3 배너 1줄 + 검사기. 되돌리기: 이 파일·레지스트리·검사기 3개를 `var/backup/` 로 옮기고 AGENTS.md 블록 제거.
