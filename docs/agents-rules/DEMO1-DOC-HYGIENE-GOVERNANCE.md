# DEMO1-DOC-HYGIENE-GOVERNANCE — 통합 문서·잔여물 보존 표준 (2026-11-26)

보고서·임시파일·백업·규칙 충돌 잔여물이 다시 쌓이지 않게 하는 단일 거버넌스. 실행 도구는 `scripts/doc_maintenance.py`(일일 가역 정리)와 `scripts/doc_tier_check.py`/`scripts/agents_md_budget.py`(문서 링크·앵커 무결성 경고)이며, 설정 SSOT는 `configs/doc-maintenance.json`이다.

## 1. 스캔 클래스 (residueScans)

| class id | dir | maxDepth | minAgeDays | 대상 |
|---|---|---|---|---|
| root-residue | `.` (루트 직계 파일만) | 0 | 7 | `*.args` `*.bak` `*.tmp` `*.temp` `*.orig` `*.old` `*.pend` `*.partial` `*.preimage.md` + 0바이트 파일(`includeZeroByte`) |
| docs-reports-stale | `docs/reports` | 8 | 30 | 보고서 트리 전체 |
| playwright-cli-stale | `.playwright-cli` | 6 | 14 | 스크린샷·트레이스 잔여물 |
| scratch-expired | `scratch` | 8 | 30 | 만료 스크래치 산출물 |

- `dir`은 안전 상대경로만 허용: `main` `app` `src` `build` `.git` `node_modules` `.agents` `.codex` `.windsurf` `data` `backups` 첫 세그먼트와 `docs/kb` `scripts` `configs` `tools` 전체, SENSITIVE 세그먼트 포함 경로는 설정 단계에서 `residueScan-dir-denied`로 거절.
- `maxScan`(기본 20000) 초과 시 해당 클래스만 `truncated`로 기록하고 계속. 접근거부 디렉터리는 건너뛰고 `denied` 카운트, 스캔-삭제 경쟁으로 사라진 파일은 `vanished`로 기록 — 조용한 실패 대신 증거로 남긴다.

## 2. 절대 게이트 (무조건 유지)

- git 추적 파일, basename이 참조 코퍼스(docs/scripts/configs/.agents 등)에 등장하는 파일, lease 충돌 파일, `KEEP_NAME_RE`(REPORT/PLAN/INDEX/journal/checkpoint/manifest/decision/README 등), SENSITIVE/PROTECTED 경로 세그먼트는 후보에서 제외.
- `maximumFilesPerRun`(≤50)·`maximumBytesPerRun` 예산은 레거시(kb/backups)와 residue 파이프라인이 공유.
- 기록되지 않은 것은 옮기지 않고, 검증되지 않은 것은 삭제하지 않는다. 모르는 것(UNKNOWN)은 절대 지우지 않는다(DEMO1-GIT-LOCAL-FIRST 위생 분류와 동일).

## 3. 가역 아카이브 (D:\auto)

- `archiveRoot`(현재 `D:/auto/doc-maintenance`) 아래 `<runId>/files/<repo-relative>`에 보존. reparse/junction 해결 경로가 다르거나 루트 내부로 resolve되면 `unsafe-archive-root`/`archive-root-inside-root`로 BLOCK.
- 이동은 크로스볼륨 copy→sha256 검증→원본 삭제 순서. `manifest.json`은 엔트리마다 갱신(`{repoRelativePath, archivedTo, bytes, sha256, sha256VerifiedAfterMove, class, mtimeNs}`) — 중단된 실행도 완료분은 복원 가능.
- 복원: `python -B scripts/doc_maintenance.py --restore <runId>` — repo 격리 manifest가 없으면 `archiveRoot/<runId>/manifest.json`을 읽어 sha 검증 후 원래 경로로 되돌린다(대상 존재·추적·lease면 BLOCK).
- dry-run(인자 없음)은 항상 쓰기 0. `--apply`만 lease 검사를 실제로 수행(dry-run은 `deferred-to-apply`).

## 4. 문서 링크·앵커 무결성 경고 (게이트 아님)

- `DOC_LINK_DEAD` (doc_tier_check, WARN): `AGENTS.md` `GEMINI.md` `AGENTS-INDEX.md`의 마크다운 링크·백틱 repo 경로 대상이 부재. `agents_md_budget.py check`는 `WARN LINK_DEAD`로 동일 대상을 인쇄.
- `DOC_LINK_REDIRECT` (WARN): 인덱스 `- ID:` 항목의 `docs/agents-rules/<ID>.md`가 없지만 같은 줄에 실존 대체 포인터가 있음 — ID 자체 문서를 만들거나 명시적 리다이렉트 표기로 정리.
- `RULE_REVISION_ANCHOR_DRIFT` (WARN): `rule-revisions.json` 핀 `{source,line,sha256}`의 라인이 drift했으나 동일 sha256을 가진 라인이 파일 내 정확히 한 곳 존재 → 체커가 재앵커된 복사본으로 평가하고 drift를 보고. sha가 0곳/2곳 이상 매치면 원래대로 HOLD(ERROR). 수정 방법: `rule-revisions.json`의 `ref.line`을 보고된 새 라인으로 갱신.

## 5. 새 잔여물 예방

- 실행·테스트·리뷰 산출물은 기본 `data/agent-handoff/<task>/` 아래에 두고, 루트·`docs/reports`·`scratch`에 새 파일을 만들면 스캔 대상이 된다는 전제로 이름을 붙인다(임시면 삭제, 보존이면 KEEP 이름).
- 삭제 대신 아카이브 이동이 기본값. 즉시 삭제는 KEEP/추적 파일에도 적용되지 않으며 항상 이 표준 밖 수동 판단이다.
