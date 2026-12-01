# agent-context-packs — 세션 첫 읽기 묶음
> "무엇을 어떤 순서로 읽을지"만 담는 포인터 묶음. 본문 복사 없음 — 항상 원문 file:line을 가리킨다.

## 파일별 용도
| 파일 | 용도 |
|---|---|
| `RETRIEVAL-GUIDE.md` | 읽기·검색 순서 + intent별 쿼리 템플릿 + 멈춤 규칙 (docopt P6 수작업, ≤4,000B, guide_check 계약) |
| `DOC-PRIORITY-INDEX.md` | 작업 카테고리별 읽기 우선순위 + 규칙충돌 승자 값 (context_pack.py 생성) |
| `PACK-devin.md` / `PACK-codex.md` / `PACK-grokbot.md` | 역할별 첫 읽기 pack (context_pack.py 생성) |
| `packs.json` | 생성 입력·소스 sha12 — `--check` drift 판정 기준 |

## 재생성 (docs 원문이 바뀌었을 때)
```
python -B tools\docopt\context_pack.py --root . --inv data\agent-handoff\devin-docopt-6c7db31a\P1\inventory.json --conflicts data\agent-handoff\devin-docopt-6c7db31a\P3\CONFLICTS.md --stale data\agent-handoff\devin-docopt-6c7db31a\P3\stale.json --outdir docs\agent-context-packs --sizes data\agent-handoff\devin-docopt-6c7db31a\P5\SIZES.md
```
- drift 확인: `python -B tools\docopt\context_pack.py --root . --check --outdir docs\agent-context-packs` → exit 1 = packs.json 소스 sha12 어긋남 → 위 명령으로 재생성.
- 가이드 계약: `python -B data\agent-handoff\devin-docopt-6c7db31a\P6\guide_check.py --root .` → exit 0 = PASS.
- RETRIEVAL-GUIDE.md는 수작업 파일 — 재생성 대상 아님. 고칠 때 guide_check를 다시 돌린다.

## 되돌리기
1. 폴더 통째를 `var\backup\agent-context-packs-<yyyyMMdd>\` 로 이동 (삭제 금지 — 백업 경로는 `var\backup\`).
2. AGENTS-INDEX·skills INDEX 포인터는 STAGED patch 상태라 미적용이면 되돌릴 것 없음 — 적용됐다면 해당 줄만 제거.
3. index·pack 파일만 되돌리려면 위 재생성 명령을 다시 돌려 덮어쓴다.
