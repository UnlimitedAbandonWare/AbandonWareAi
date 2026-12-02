# 그록봇 다른 계정 이식 매뉴얼

작성: 2026-11-15 (Asia/Seoul). 비밀키·토큰은 넣지 않았습니다.

이 계정에서 뽑은 팩은 두 개입니다. 둘 다 새 세션에 올리세요.

- `/workspace/grokbot_migration_20261115_1448.zip` (기본 팩: 사용자 스킬, 봇 설정, 메모리)
- `/workspace/grokbot_migration_extra_20261115_1535.zip` (추가 팩: 대화 요약, 추가 봇 설정, 예전 팩 참고, 루틴 재설정 메모)

다른 네 계정 데이터는 이 ZIP에 없습니다. 각 계정 봇에게 아래 「다른 계정 내보내기」 문구를 그대로 보내 같은 형식 ZIP을 받으세요.

## 순서

1. **새 계정으로 로그인**하고, 이식용 그록봇을 하나 만듭니다. 이름은 비슷하게 두어도 됩니다.
2. **이 대화(또는 새 봇 대화)에 ZIP 두 개를 업로드**합니다. 기본 팩을 먼저, 추가 팩을 같이 주면 됩니다.
3. **새 봇에게 아래 「흡수 지시문」을 붙여 넣습니다.** 봇이 `README_MIGRATION.md` 순서대로 흡수합니다.
4. **스킬**: 사용자 스킬은 같은 이름으로 `UpdateSkill` 합니다. 덮어쓰기 전에 새 계정에 이미 있는 동명 스킬이 있으면 백업하고, ZIP 내용으로 맞춥니다. 보조 파일이 있는 스킬은 ZIP 안 폴더 구조를 그대로 따릅니다.
5. **메모리**: ZIP의 메모리 항목을 `UpdateMemory`로 다시 만듭니다. 예전 11-12 팩의 대량 메모리는 참고용입니다. 지금 계정에서 쓰는 것만 우선 넣으세요.
6. **루틴**: 파일로 옮겨지지 않습니다. 추가 팩의 루틴 재설정 메모를 보고 새 계정에서 다시 만듭니다.
7. **커넥터**: Slack, GitHub, 메일 등은 새 계정에서 다시 연결·인증합니다.
8. **CLI 로그인**: Devin, Codex/SOL, Grok CLI 등은 새 세션/PC에서 다시 로그인합니다.
9. **머신 등록**: 작업용 Windows PC(`DESKTOP-M5NOV6K`)를 새 봇에 다시 등록합니다. 프로젝트 루트는 `C:\AbandonWare\demo-1\demo-1\src` 입니다.
10. **Allow 규칙**: 바이브 코딩 셸, `devin_dispatch.ps1` / `codex_dispatch.ps1` 실행 허용 규칙을 새 봇에도 다시 넣습니다. 시크릿 값은 적지 말고, 규칙만 옮깁니다.
11. **실행 중인 Devin/SOL 확인** (이식 직전/직후):
    - `powershell -NoProfile -File C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1 -Status`
    - G2 Fast Agent 보고: `C:\AbandonWare\demo-1\demo-1\src\docs\grokbot-handoff\g2_fast_agent\`
    - 보고 파일: `DEVIN1_SURVEY.md`, `DEVIN2_FASTPATH.md`, `DEVIN3_LATENCY.md`, `SOL1_WIRE.md`, `SOL2_VERIFY.md`
    - 이 런은 이 계정에서 띄운 것이므로, 계정만 바꾸면 자동으로 따라오지 않습니다. 같은 PC에서 프로세스가 살아 있으면 새 봇이 위 경로와 `-Status`로 이어서 보면 됩니다.

## 이번 G2 Fast Agent 런 (2026-11-15, Asia/Seoul)

모두 시작됨. 작업은 에이전트가 이어서 수행합니다. 보고는 `C:\AbandonWare\demo-1\demo-1\src\docs\grokbot-handoff\g2_fast_agent\` 에 남습니다.

| 역할 | 모델 | 시작(Asia/Seoul) | 런 디렉터리 / PID | 상태 |
|------|------|------------------|-------------------|------|
| Devin1 조사 | swe-2-max | 16:41:33 | `C:\Users\nninn\grokbot-tools\devin-dispatch\runs\20261115-164133_PASTE_DEVIN_g2-fast-agent-d1-survey_20261115_108eace6` / 디스패치 PID 85288, devin.exe 107204 / hash `bbbc83bf7b10` | started |
| Devin2 빠른 경로 | swe-2-max | 16:44:46 | `C:\Users\nninn\grokbot-tools\devin-dispatch\runs\20261115-164446_PASTE_DEVIN_g2-fast-agent-d2-fastpath_20261115_bbf15e8c` / 디스패치 PID 59336, devin.exe 105372 / hash `4645c39faeda` | started |
| Devin3 지연 하니스 | swe-2-max | 16:51:05 | `C:\Users\nninn\grokbot-tools\devin-dispatch\runs\20261115-165105_PASTE_DEVIN_g2-fast-agent-d3-latency_20261115_2b9378f9` / 디스패치 PID 109468 / hash `65297227ffd4` | started |
| SOL1 배선 | gpt-6.1-sol ultra | 16:42:54 | `C:\AbandonWare\demo-1\demo-1\src\var\grokbot-codex-runs\20261115-164254-PASTE_CODEX_g2-fast-agent-s1-wire_20261115-34e460ede0d041768967724a89c28d3c` / PID 76316 / briefHash `ec4fadd67e5e2342` | started |
| SOL2 설정·18180·검증 | gpt-6.1-sol ultra | 16:43:17 | `C:\AbandonWare\demo-1\demo-1\src\var\grokbot-codex-runs\20261115-164317-PASTE_CODEX_g2-fast-agent-s2-verify_20261115-1e1d9d1d4227482481fac088d25d37c6` / PID 82124 / briefHash `4e3c0b03fc8773f7` | started |

지시서: `C:\Users\nninn\Downloads\PASTE_DEVIN_g2-fast-agent-d1-survey_20261115.txt` 등 같은 파일명.
상태 확인: `powershell -NoProfile -File C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1 -Status`

## 새 봇에 붙여 넣을 흡수 지시문

```
이 ZIP(기본 팩 grokbot_migration_20261115_1448.zip, 있으면 추가 팩 grokbot_migration_extra_20261115_1535.zip)을 흡수해 주세요.
순서는 README_MIGRATION.md를 따르세요.
1) 사용자 스킬은 같은 이름으로 UpdateSkill 하세요. 동명이 있으면 백업 후 ZIP 내용으로 맞추세요.
2) 메모리는 UpdateMemory로 다시 만드세요. 예전 대량 팩은 참고이고, 현재 쓰는 항목을 우선하세요.
3) 루틴, 커넥터, CLI 로그인, 머신 등록, Allow 규칙은 파일이 아니라 재설정이 필요합니다. ZIP 안 메모를 보고 목록만 정리한 뒤, 비밀값은 만들지 말고 제가 확인한 뒤 연결하게 안내하세요.
4) 시크릿·토큰·키는 재생성하거나 제가 넣겠습니다. ZIP에 있어도 채팅에 출력하지 마세요.
5) 흡수 후 스킬/메모리/봇 설정 목록과, 다시 연결해야 할 항목만 짧게 보고해 주세요.
```

## 다른 계정 내보내기 (그대로 보내기)

```
이 계정의 그록봇 데이터(스킬, 메모리, 봇 설정, 대화에서 필요한 결정/진행 중 일/규칙 요약)를 이사용 ZIP으로 전부 내보내 주세요. 비밀키와 토큰은 빼고, README_MIGRATION.md를 넣어 새 봇이 같은 이름으로 스킬·메모리를 흡수할 수 있게 해 주세요.
```

## 주의

- 루틴·커넥터·CLI 로그인·머신 등록·Allow 규칙은 ZIP만으로 복구되지 않습니다.
- 실행 중인 Devin/Codex 프로세스는 계정과 별개로 PC에 남아 있을 수 있습니다. 새 봇은 위 경로와 dispatch `-Status`로 상태를 확인하면 됩니다.
- 이식 후에도 작업 루트는 `C:\AbandonWare\demo-1\demo-1\src`, 도구 루트는 `C:\Users\nninn\grokbot-tools` 입니다.
