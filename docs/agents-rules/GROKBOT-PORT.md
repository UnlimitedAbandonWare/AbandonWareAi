# GROKBOT-PORT — Grok Bot 이식 키트 (한 명령 절차)

## 언제 쓰는가
Grok Bot 설정·메모리·스킬을 다른 곳으로 옮길 때. 묶음(bundle)이
Downloads에 있으면 `scripts\grokbot_port.ps1 -Action <...>` 한 줄로 끝낸다.

## 3가지 대상
- **A 새 Grok Bot 계정**: 스크립트가 로그인/생성은 못 함. `-Action all`이
  `FIRST-RUN.md` 경로와 새 봇에게 붙여넣을 한 문단을 출력 → 수동 붙여넣기.
- **B agy(Antigravity)**: `-Action agy` — 스킬을
  `~\.gemini\antigravity\skills\grokbot-<이름>`으로 복사(frontmatter name도
  grokbot- 접두)하고 always_on 규칙을 `.agents\rules\`에 설치.
- **C 다른 에이전트**: B와 같은 형식(스킬 dir + 규칙 .md)을 대상 에이전트의
  스킬/규칙 위치에 둔다.

## 묶음 구조 (grokbot-migration-<YYYYMMDD>)
- `part1` = `grokbot-migration-<날짜>.zip`: HANDOVER.md, FIRST-RUN.md,
  memory_facts.md, manifest.json, skills/, tools/pc/, briefs-recent/.
- `part2` = `...-part2.zip`: briefs-all, workspace-scripts/dirs,
  user-memory-local, memory_log_extra.md.
- `part3` = `...-part3.zip`: box workspace 텍스트, codex-config-redacted,
  NOT_INCLUDED_index.tsv.
- `part4` = `...-part4.zip`: profile.json, settings.json.
- 부 사이 중복 파일은 sha256으로 제거 — `-Action verify`가 0인지 확인.

## 옮겨지지 않는 것
대화 기록, 다른 봇의 메모리, 커넥터 로그인, Codex auth — **새로 로그인**.

## 비밀값 규칙
`.env`, `auth.json`, history 파일은 묶음/스캔/출력에서 제외. `key`/`token`/
`secret`/`password` 값이 있는 줄은 `<REDACTED>`로 치환. 테스트용 `FAKE` 값과
스킬 이름 `self-ask-`는 허용 오탐.

## 명령
```powershell
scripts\grokbot_port.ps1 -Action verify -Bundle <Downloads>   # 번들 검증 표
scripts\grokbot_port.ps1 -Action agy    -Date <YYYYMMDD>      # agy 설치
scripts\grokbot_port.ps1 -Action agy    -Date <YYYYMMDD> -Undo  # 되돌리기
scripts\grokbot_port.ps1 -Action import -Date <YYYYMMDD>      # dry-run
scripts\grokbot_port.ps1 -Action import -Date <YYYYMMDD> -Apply # 백업 후 반영
scripts\grokbot_port.ps1 -Action all    -Date <YYYYMMDD>      # 위 전부 + 안내
```

## import 동작
`var\grokbot-export-<날짜>\part1\memory_facts.md` →
`grokbot_port_v2.py convert` → `v2-import\memory\{MEMORY_PROFILE,
MEMORY_LOG,SHARED_USER_MEMORY}.md` → `grokbot_bot_import.py` dry-run.
`-Apply`일 때만 대상 3파일을 `.bak-port-<ts>` 백업 후 `--apply`.
섹션 A~D는 그대로, E 이후는 D 뒤에 자기 `##` 헤더로 붙는다. ★줄/날짜 파싱과
sha12 멱등(재실행 episodes_new=0)은 importer 규칙을 그대로 따른다.

## 되돌리기
- agy: `-Action agy -Undo` — 생성된 export dir, `grokbot-*` 스킬,
  `grokbot-migration-<날짜>.md` 규칙만 제거(규칙은 제거 전 .bak-port 백업).
- import: `.bak-port-<ts>` 파일을 원래 경로로 복사.
- 원본 Downloads zip은 절대 수정하지 않는다.
