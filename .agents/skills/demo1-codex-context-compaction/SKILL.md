---
name: demo1-codex-context-compaction
description: "Use when a long Codex session nears compaction, after a compaction, or before a big log/test dump: keep state in files, compact at WP boundaries, and resume from a 1-page card instead of re-reading history — 컨텍스트 압축"
---

# Codex context compaction (demo-1)

압축 요약은 기억이 아니라 포인터여야 한다. 상태는 파일에, 대화에는 경로만.

## 왜 (2026-10-12 실측, 세션 01a12ded)
- 압축 3회, 압축 후에도 남는 양 ~155 KB: 앱 컨텍스트 52 KB + AGENTS.md 24 KB(매번 재주입) + 요약 68 KB.
- 요약이 68 KB인 이유: 로그·표·해시·명령 출력이 요약 안에 그대로 들어감. 이건 파일에 있어야 할 내용.

## 규칙
1. **상태 카드 1장**: 작업 폴더에 `RESUME.md`(≤40줄, ≤3 KB)를 유지한다. 목표, 최신 사용자 정정 및 승인 범위, 작업·실행 ID, 소스 지문과 변경 파일, 완료한 검증 영수증, 남은 실패와 수락 조건, 리스 및 다음 검사를 기록한다. 상세 근거는 지문에 연결된 파일로 남긴다. WP가 끝날 때마다 갱신한다.

   기존 작업 저널과 최신 사용자 지시 참조·리비전으로 카드와 인계 패킷을 함께 생성한다. 기존 영수증이 있으면 실제 경로에 `--run-ref`와 `--acceptance-ref`를 추가한다. 외부 SOL·Devin 실행은 기존 캠페인 원장의 ID·리스·수락 영수증으로 대조한다.

   ```powershell
   python -B scripts/work_journal.py handoff --task <ID> --out data/agent-handoff/codex-autonomy/<ID>/handoff.json --resume-card data/agent-handoff/codex-autonomy/<ID>/RESUME.md --latest-instruction-ref <currentUserRef> --expected-revision <currentRevision>
   ```

   `resumeCard.userStatusBound`와 카드 SHA-256을 확인한다. 지시 참조·리비전이 일치하지 않으면 현재 상태를 다시 대조한다.
2. **큰 출력은 파일로**: 테스트·gradle·netstat·diff 출력이 40줄을 넘으면 `var/codex-out/<ts>-<name>.log`로 리다이렉트하고, 대화에는 exit code + 마지막 5줄 + 경로만.
3. **WP 경계에서 수동 압축 (모델별 상한 분리)**: 자동 압축을 기다리지 말고 WP 하나 끝나 RESUME.md를 갱신한 직후 `/compact`. `gpt-6.3-astra`(창 `272k`)는 `160k`(`CONSERVE`/`CRITICAL` `144k`)를 넘기지 않도록 조기 압축·스레드 회전하고, `gpt-6.2-sol`(창 `500k`)은 `SOL62_FULL_LOAD` 기준 `372k`까지 심층 분석 범위를 유지한다(`scripts/codex_model_stamina_policy.py`). 작업 중간(파일 반쯤 수정)에는 압축하지 않는다.
4. **압축·재분석 방지 후 첫 행동**: `RESUME.md`와 최신 사용자 지시를 대조하고 `handoff.json`에서 기존 작업·실행 ID, 소스 지문, 수락 영수증을 확인한다. 하위 에이전트가 3-Pack(`<=1200`자)과 디스크 일치 `postimageSha256`을 반환했으면 상위 모델이 원시 파일을 다시 읽지 않는다(`should_skip_parent_reanalysis`). `python -B scripts/task_context.py show --task <ID>`와 기존 원장에서 필요한 상태를 확인하고 편집 전 현재 작업 리스를 재검증한다. 현재 소스 지문이 맞는 PASS를 재사용하고 지문이 바뀐 검사는 다시 실행한다.
5. **같은 내용 반복 금지**: 지시서·AGENTS.md·스킬 본문을 대화에 다시 붙이지 말고 경로+섹션명으로 인용.
6. **세션 교체 기준**: 실제 컨텍스트 한도 초과, 이전 지시 재유입, 완료 작업 반복, 또는 승인·수락 조건 유실을 확인하면 상태 카드와 현재 소스 근거를 대조한다. 체크포인트 복구 후에도 같은 이상이 계속되면 작업 ID, 상태 카드, 최신 지시서의 참조를 새 세션에 넘긴다. 인증·할당량·네트워크 문제는 해당 원인으로 처리한다.
7. **요약에 넣을 것/뺄 것**: 넣을 것 = 결정, 열린 RED, 파일:줄, 다음 한 수. 뺄 것 = 명령 출력 원문, 성공한 중간 단계 서술, 해시 목록(파일에 있음), 이미 닫힌 HOLD.

## 점검
- `RESUME.md` 3 KB 이하, 40줄 이하.
- 압축 후 첫 응답이 RESUME.md를 인용하는지.
