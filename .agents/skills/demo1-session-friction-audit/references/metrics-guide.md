# demo1-session-friction-audit — 지표·플래그 상세 (references/metrics-guide.md)

프로젝트 루트 `C:\AbandonWare\demo-1\demo-1\src`에서 실행한다. 세 스크립트 모두 Codex rollout `*.jsonl`을 읽기 전용으로 스캔한다(기본 sessions dir `~/.codex/sessions`).

## 1. codex_efficiency_audit.py (묶음 리포트, 기본 진입점)

```
python -B scripts/codex_efficiency_audit.py
    [--sessions-dir PATH]  (default ~/.codex/sessions)
    [--days N]             (default 3)
    [--max-files N]        (default 24; 1-100)
    [--top N]              (default 10; 1-50)
    [--repo-root PATH]
    [--json] [--md] [--out PATH] [--pretty]
```

내부에서 `codex_session_friction`·`codex_session_read_stats`·`uaw_dynamic_skill_bridge`를 in-process로 재사용하므로 같은 창을 따로 재실행하지 않는다.

출력 섹션:
- `topRepeatedScripts` — 반복 호출된 PowerShell/Bash/Python 스크립트.
- `failureClusters` — tool family×스크립트별 실패 클러스터(rg/git 등).
- `tokenWaste` — AGENTS.md/SKILL.md 재읽기·truncated stdout 토큰 낭비.
- `uawFailurePattern` — UAW CFVM JB/CB 9-패턴 추세 + 실패 EWMA.
- `offloadCandidates` / `offloadRoi` — Devin 오프로드 후보와 ROI 추정.

## 2. codex_session_friction.py (friction 세부, 필요 시)

```
python -B scripts/codex_session_friction.py
    [--sessions-dir PATH]          (default ~/.codex/sessions)
    [--days N]                     (default 3; filename-date window)
    [--samples N]                  (max evidence samples per class; default 6)
    [--json-out PATH]
    [--tool-summary]
    [--sol-amplification]
    [--pretty]
```

보고 항목: truncation 횟수·토큰 낭비, wait-call 수, spawn_agent 구성, code-mode 에러 시그니처, checkpoint flow 거절, secret-pattern hold(마스킹됨 — 파일/줄/패턴명만, 매칭 원문 미출력), apply_patch 실패, MCP 실패 분류, compaction 수, 세션별 누적 토큰 추정.
`--tool-summary`는 aggregate-only shell 도구 리포트, `--sol-amplification`은 SOL-vs-Devin 증폭 섹션만 출력한다.

## 3. codex_session_read_stats.py (문서 읽기 지표, 필요 시)

```
python -B scripts/codex_session_read_stats.py
    [--sessions PATH ...]
    [--mode calls|occurrences|shell-read]
    [--days N]                     (default 7)
    [--date-source name|mtime]     (default name)
    [--since ISO] [--until ISO]
    [--max-files N] [--tail-kib N]
    [--json] [--top N]             (default 15)
```

AGENTS.md/SKILL.md/agents-rules/INDEX 문서 mention과 tool-output 바이트를 짝지어 센다. mention은 possible read의 proxy이며 한 call의 바이트를 여러 문서 라벨이 공유할 수 있다.

## 보고 규칙

- 집계만: counts·비율·failure class. 프롬프트/응답 원문·세션 ID·raw rollout 파일명·절대경로는 출력하지 않는다(스크립트가 마스킹한 샘플도 재인용만).
- 커버리지 4종을 항상 쓴다: 적용된 창(`--days` 또는 `--since`~`--until`), eligible vs selected/read 파일 수, tail cut(`--max-files`/`--tail-kib`), invalid/unpaired 레코드 수.
- 토큰·바이트는 단위를 붙이고 추정치는 estimate로 표기한다.
- `AWX_SESSION_ANALYSIS_DISABLE=1` 또는 사용자의 metrics 스킵 요청 = 스캔 금지, 사유만 기록. 도움말·예시 프롬프트는 스캔을 요구하지 않는다.
- 401/403/429·스크립트 부재 = 재시도 0, 해당 스크립트 `NOT_RUN` + `access-boundary`/`script-missing` 사유.

## 권장 산출 형식

| 항목 | 내용 |
|---|---|
| window | 실제 적용된 days/since-until |
| coverage | eligible/selected/read, tail cut, invalid |
| findings | topRepeatedScripts·failureClusters·tokenWaste 등 집계 수치 |
| recommendation | 검증된 명령 1건의 후속 점검 또는 스크립트화 제안 |
