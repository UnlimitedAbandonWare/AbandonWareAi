#!/usr/bin/env python3
"""dot_tool_pick.py — 작업별 자동 도구·스킬 선택표 (no --help guessing).

dot(Codex)가 세션 시작/압축 후에 ask 텍스트 하나로 정답 도구·스킬·정확한
CLI 구문을 얻는다. `--help` 탐침과 SKILL.md 재독을 없애는 것이 목적.

Usage:
    python -B scripts/dot_tool_pick.py "<task or symptom>"   # JSON pick
    python -B scripts/dot_tool_pick.py --ask "<ask>"         # --task 또는 positional 과 동일
    python -B scripts/dot_tool_pick.py "<ask>" --text        # 한 줄 모드
    python -B scripts/dot_tool_pick.py --table               # 마크다운 트리거 표
    python -B scripts/dot_tool_pick.py --verify              # 매핑된 파일/스킬 존재 검증
    python -B scripts/dot_tool_pick.py --recipe <intent>     # 정답 1줄 명령 (list = 전체 표)

Exit codes: 0 ok (또는 --verify 전부 존재) / 2 usage (알 수 없는 recipe 포함)
            / 3 --verify에 누락 있음.
"""
from __future__ import annotations

import argparse
import difflib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys

if __package__:
    from .dot_scoped_route import action_text, requested_actions, scoped_route
else:
    from dot_scoped_route import action_text, requested_actions, scoped_route


def _force_utf8_stdio() -> None:
    """Windows cp949 콘솔/임베디드 캡처에서도 출력이 깨지지 않게 한다.

    reconfigure 가능한 TextIOWrapper는 그대로 UTF-8로 전환하고, 메서드가
    없거나 닫힌 스트림(AttributeError/ValueError/OSError)은 .buffer가
    있을 때 새 TextIOWrapper(utf-8, errors=replace)로 감싼다 — print() 가
    cp949에 없는 글자(— → 등)에서 UnicodeEncodeError로 죽지 않는다.
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
            continue
        except (AttributeError, OSError, ValueError):
            pass
        buf = getattr(stream, "buffer", None)
        if buf is not None:
            try:
                setattr(sys, name, io.TextIOWrapper(
                    buf, encoding="utf-8", errors="replace",
                    line_buffering=True))
            except (OSError, ValueError):
                pass


_force_utf8_stdio()
# 자식 프로세스도 UTF-8 계열로 물려받게 한다 (agent_proc_inspect.py와 같은 관례).
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

SCHEMA = "awx.dot-tool-pick.v1"
SCRIPTS = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPTS.parent
MAX_SKILL_LOADOUT = 3

CHAN = r"C:\Users\nninn\grokbot-tools\channel\chan.py"
DISPATCH = r"C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1"
# [WHY 2026-11-09] 레거시 run-smoke-gemini2.ps1 경로는 삭제되어 verify를 RED로
# 만들었다 — focus-live-smoke는 nova-focus 절차 SSOT로 재앵커.
# [WHY 2026-11-25] demo1-nova-focus SKILL.md도 폐기(archive) — SSOT 앵커는
# docs/agents-rules/DEMO1-NOVA-FOCUS.md + agent-prompts/nova-focus/로 이동.
CROSSCHECK = r"C:\Users\nninn\grokbot-tools\crosscheck\crosscheck.py"
SMOKE = r"run-smoke.ps1"
# [WHY 2026-10-25] wave4: 한 줄 복붙용 커밋 명령 — 메시지 파일은 UTF-8 no
# BOM([IO.File]::WriteAllText + UTF8Encoding $false)으로 Reason:/Verify:/
# Constraint: 섹션을 쓰고, conditional_local_git.py 가 staged 스캔을 통과한
# owned path만 1회 로컬 커밋한다. agent_git_vibe_commit.py 도 같은 gate를
# 감싸지만, brief 지정 구문은 이 저수준 형태다.
COMMIT_CMD = ('[IO.File]::WriteAllText("<msg-file>", '
              '"Reason: <why>`nVerify: <how>`nConstraint: <limits>", '
              '(New-Object System.Text.UTF8Encoding $false)); '
              'python -B scripts/conditional_local_git.py commit --repo . '
              '--message-file <msg-file> --path <p> [--path <p2>] '
              '--preserve-foreign-staged')

SPRING_TRIAGE = "scripts/codex_triage_cli.py"
CHAT_MAIN_RESTART_COMMAND = "python -B scripts/chat_patch_verify_cycle.py --target main --skip-build-if-unchanged"
SPRING_COMMANDS = {
    "plan": "--paths <changed-paths>",
    "freshness": "--port <leased-port> --check-live-info",
    "port-owner": "--port <leased-port>",
    "diagnose": "--log-file <log-file>",
    "cycle-dry-run": "--paths <changed-paths> --port <leased-port>",
}
SPRING_HINT = ("Use codex_triage_cli.py over raw rg/PowerShell to avoid cp949 errors and timeouts. "
               "Run script tests with PYTHONPATH=scripts. --warn-only exit 0 != freshness PASS.")
_SPRING_CONTEXT_RE = re.compile(
    r"\b(?:spring|gradle|gradlew|jar|bootjar|compilejava|ports?|reload\w*|freshness)\b"
    r"|\bbuild[- ]freshness\b|스프링|포트|리로드|재기동|빌드\s*신선도",
    re.IGNORECASE,
)
_SPRING_PATH_RE = re.compile(r"(?:^|/)(?:main/(?:java|resources)(?:/|$)|build\.gradle(?:\.kts)?$)",
                             re.IGNORECASE)


def _spring_command(action: str) -> str:
    return f"python -B {SPRING_TRIAGE} spring {action} {SPRING_COMMANDS[action]} --json"


# --- 트리거 표: keywords는 소문자 substring 매치, "re:" 접두사는 regex ---------
# check: 존재 검증 대상 경로 (root 상대 또는 절대). skill: .agents/skills/<n>/SKILL.md
TRIGGERS = [
    {
        "id": "reward-time-budget-pivot",
        "keywords": [
            "보상 대비 시간 예산", "시간 예산 피벗", "한계효용 피벗", "reward_time_budget_pivot",
            "demo1-reward-time-budget-pivot", "marginal utility pivot", "예산 과투입 방지",
            "반복 실패 예산", "매몰 비용 차단", "sunk cost pivot", "시간 예산 최적화",
            "dynamic_time_budget_advisor", "보상·시간 예산 기반",
        ],
        "intent": "reward-time-budget-pivot",
        "skill": "demo1-reward-time-budget-pivot",
        "primary": "python -B scripts/reward_time_budget_pivot.py evaluate --parent-budget-sec 1800 --wall-elapsed-sec 0",
        "fallbacks": [
            "python -B scripts/dynamic_time_budget_advisor.py --goal \"<goal>\" --json",
            "python -B scripts/deadline_scope_guard.py --task-type fix --target <path> --est-seconds 600 --json",
            "python -B scripts/reward_time_budget_pivot.py compare-bench",
        ],
        "check": [
            "scripts/reward_time_budget_pivot.py",
            "scripts/dynamic_time_budget_advisor.py",
            "scripts/deadline_scope_guard.py",
        ],
        "syntax": "reward_time_budget_pivot.py evaluate|compare-bench (복합/장시간/반복실패/다중에이전트 한계효용·피벗·상위예산 보존)",
    },
    {
        "id": "focused-probe-abara",
        "keywords": ["집중탐침", "아바라", "abara", "탐침", "focused probe",
                     "정보 비대칭", "정보의 비대칭", "무작위성", "엔트로피",
                     "context bloat", "stochastic", "아바라 탐침"],
        "intent": "focused-probe-abara",
        # [WHY 2026-11-25] demo1-focused-probe-abara 스킬은 live tree에서
        # 폐기(archive만 존재) — 스크립트가 앵커이므로 skill은 None으로 둔다.
        "skill": None,
        "primary": "python -B scripts/focused_probe_abara.py probe \"<ask>\"",
        "fallbacks": [
            "python -B scripts/focused_probe_abara.py entropy \"<file>\"",
            "python -B scripts/focused_probe_abara.py compress \"<file>\" --json",
            "python -B scripts/focused_probe_abara.py brief \"<topic>\" --save-brief",
        ],
        "check": ["scripts/focused_probe_abara.py"],
        "syntax": "focused_probe_abara.py probe \"<query>\" | entropy \"<file>\" | compress \"<file>\" | brief \"<topic>\" (UAW §38, §361, §4696 집중탐침 아바라 엔트로피/비대칭 해소)",
    },
    {
        "id": "db-check",
        "keywords": ["db check", "lmsdb", "h2", "db_agent", "db 조회",
                     "db 값", "rows", "tables", "db 확인", "preset",
                     # [WHY 2026-11-10] db_agent preset 경로 매칭 정확도 보강
                     "db_agent preset", "preset counts", "preset nova-focus",
                     "preset lens-settings", "db preset", "db_agent.py"],
        "intent": "db-check",
        "skill": "demo1-db-agent-cli",
        "primary": "python -B scripts/db_agent.py preset nova-focus|lens-settings|counts",
        "fallbacks": [
            "python -B scripts/db_agent.py tables",
            "python -B scripts/db_agent.py query \"SELECT ...\"",
            "python -B scripts/db_agent.py verify-admin",
        ],
        "check": ["scripts/db_agent.py"],
        "syntax": "db_agent.py verify-admin|tables|query \"<sql>\"|preset nova-focus|lens-settings|counts  (로컬 lmsdb, .env 불필요, SELECT only)",
    },
    {
        "id": "channel-io",
        "keywords": ["channel", "chan.py", "grok_dot", "dot_outbox",
                     "outbox", "ack", "채널", "post to grok", "inbox",
                     # [WHY 2026-11-10] chan.py append/tail 구문 매칭 정확도 보강
                     "chan append", "channel append", "chan.py append",
                     "channel tail", "chan tail", "grok_dot_channel",
                     "post to channel"],
        "intent": "channel-io",
        "skill": None,
        "primary": f"python {CHAN} tail",
        "fallbacks": [
            f"python {CHAN} append --from dot --to grok --kind ACK|ASK|DONE|INFO --item \"<300자>\"",
            "data/agent-handoff/DOT_OUTBOX.md  (dot이 Downloads에 못 쓸 때 파일 대체)",
        ],
        "check": [CHAN, "data/agent-handoff/DOT_OUTBOX.md"],
        "syntax": "chan.py tail | append --from dot --to grok --kind ACK|ASK|DONE|INFO --item \"...\"  (채널 줄 300자, 통독 금지)",
    },
    {
        "id": "devin-dispatch",
        "keywords": ["devin dispatch", "devin_dispatch", "devin offload",
                     "paste_devin", "devin brief", "devin queue",
                     "데빈 지시", "devin에게", "코덱스 데빈 지휘", "codex devin dispatch"],
        "intent": "devin-dispatch",
        "skill": None,
        "primary": "python -B scripts/devin_runner.py dispatch <brief-path>",
        "fallbacks": [
            "python -B scripts/devin_task_orchestrate.py plan --brief-file <path>",
        ],
        "check": ["scripts/devin_runner.py", DISPATCH],
        "syntax": "devin_runner.py dispatch <brief-path> [--wait SECONDS] (Sub 접수 ID, 관리형 큐가 실행 허용 결정)",
    },
    {
        "id": "devin-result",
        "keywords": ["devin result", "devin completion result", "데빈 완료 결과", "데빈 실행 결과"],
        "intent": "devin-result",
        "skill": None,
        "primary": "python -B scripts/devin_runner.py result <sub-run-id>",
        "check": ["scripts/devin_runner.py"],
        "syntax": "devin_runner.py result <sub-run-id> [--wait SECONDS]",
    },
    {
        "id": "bat-run",
        "keywords": ["re:\\bbat\\b", "bat 실행", "bat run", "bat 눌", "run bat", "vibe bat",
                     "bat auto", "dot bat", "bat 실수", "배치 파일", "dot bat run"],
        "intent": "bat-run",
        "skill": None,
        "primary": "python -B scripts/dot_bat_run.py --auto",
        "fallbacks": [
            "python -B scripts/dot_bat_run.py <bat-name>",
            "python -B scripts/dot_bat_run.py --list",
        ],
        "check": ["scripts/dot_bat_run.py"],
        "syntax": "python -B scripts/dot_bat_run.py --auto (git 변경 파일 감지 후 자동 BAT 실행, pause/cp949 완전 방지)",
    },
    {
        "id": "proc-inspect",
        "keywords": ["who-owns", "port owner", "port 18180", "who owns",
                     "포트 점유", "포트 확인", "포트 소유", "process tree",
                     "프로세스 트리", "proc inspect", "who owns port",
                     "port check", "portscan", "port conflict"],
        "intent": "proc-inspect",
        "skill": None,
        "primary": "python -B scripts/agent_proc_inspect.py who-owns 18180",
        "fallbacks": [
            "python -B scripts/agent_proc_inspect.py ports --listen",
            "python -B scripts/agent_proc_inspect.py doctor",
            "python -B scripts/agent_proc_inspect.py tree",
        ],
        "check": ["scripts/agent_proc_inspect.py"],
        "syntax": "agent_proc_inspect.py who-owns <port> | ports [--listen] | tree [--pid <pid>] | doctor | loops | deadpid (proc-toolkit 원스톱 프로세스/포트 진단, cp949 안전, 토큰 폭발 방지)",
    },
    {
        "id": "meta-display-restart",
        # [WHY 2026-10-25] wave6: "restart server"는 dot의 18180 재기동 표현 —
        # 서버 재시작 ask가 라우터 폴백으로 빠지지 않게 서버 표현을 추가한다.
        "keywords": ["meta display", "18180", "verify-meta-display",
                     "디스플레이 재시작", "wear restart", "디스플레이 재기동",
                     "meta display restart", "lens server",
                     "restart server", "server restart", "restart 18180",
                     "서버 재시작", "rag restart", "start-rag"],
        "intent": "meta-display-restart",
        # [WHY 2026-11-25] demo1-dev-reload 스킬 폐기(archive) — 재기동/검증
        # 절차 SSOT는 DEMO1-SPRING-VIBE-RELOAD.md가 계승한다.
        "skill": None,
        "primary": CHAT_MAIN_RESTART_COMMAND,
        "fallbacks": [
            "python -B scripts/safe_service_port_ctl.py inspect --port 18180 --json",
            "python -B scripts/chat_patch_verify_cycle.py --target main",
            "Get-Content docs\\agents-rules\\DEMO1-SPRING-VIBE-RELOAD.md",
        ],
        "check": ["scripts/chat_patch_verify_cycle.py",
                  "scripts/safe_service_port_ctl.py",
                  "docs/agents-rules/DEMO1-SPRING-VIBE-RELOAD.md"],
        "syntax": "통합 중앙 파이프라인: chat_patch_verify_cycle.py --target main [--skip-build-if-unchanged] (단독 BAT 재기동 금지, 워커는 enqueue-verify)",
    },
    {
        "id": "focus-live-smoke",
        "keywords": ["gemini live", "focus smoke", "run-smoke-gemini",
                     "gemini2", "luna", "노바", "nova focus", "focus gemini"],
        "intent": "focus-live-smoke",
        # [WHY 2026-11-25] demo1-nova-focus 스킬 폐기(archive) — 포인터
        # 규칙 DEMO1-NOVA-FOCUS.md + spec agent-prompts/nova-focus/
        # (Text-Flow addendum 우선)가 절차 SSOT를 계승한다.
        "skill": None,
        "primary": "Get-Content docs\\agents-rules\\DEMO1-NOVA-FOCUS.md",
        "fallbacks": [
            "Get-Content agent-prompts\\nova-focus\\Nova_Focus_Text_Flow_Addendum.md",
            "python -B scripts/nova_focus_timeline_receipt.py --help",
        ],
        "check": ["docs/agents-rules/DEMO1-NOVA-FOCUS.md",
                  "agent-prompts/nova-focus/Nova_Focus_Text_Flow_Addendum.md",
                  "scripts/nova_focus_timeline_receipt.py", SMOKE],
        "syntax": "DEMO1-NOVA-FOCUS.md + agent-prompts/nova-focus/(Text-Flow addendum 우선)가 Focus Gemini/Luna 라이브 절차 SSOT — demo1-nova-focus SKILL.md·run-smoke-gemini2.ps1 폐기(2026-11-09)",
    },
    {
        "id": "lease-scope",
        "keywords": ["lease", "리스", "scope lease",
                     r"re:\bclaim\b|\b(?:list|show|scope) claims\b", "점유",
                     "agent_scope_lease"],
        "intent": "lease-scope",
        # [WHY 2026-11-25] agent-scope-lease 스킬 폐기(archive) — 리스
        # 생애주기 SSOT는 DEMO1-LEASE-LIFECYCLE.md가 계승한다.
        "skill": None,
        "primary": "python -B scripts/agent_scope_lease.py who",
        "fallbacks": [
            "python -B scripts/agent_scope_lease.py check --path <p>",
            ".\\Reclaim-Lease.bat",
        ],
        "check": ["scripts/agent_scope_lease.py",
                  "docs/agents-rules/DEMO1-LEASE-LIFECYCLE.md"],
        "syntax": "agent_scope_lease.py who | check | claim --agent codex --task <id> --topic <t> --path <p> --ttl 90 | verify --task <id> | heartbeat --task <id> | done --task <id> | abort --task <id>",
    },
    {
        "id": "coop-verify",
        "keywords": ["coop", "cooperative", "writer-begin", "공동 검증",
                     "coop_verify", "verify ticket"],
        "intent": "coop-verify",
        "skill": "awx-cooperative-verification",
        "primary": "python -B scripts/coop_verify.py writer-begin",
        "fallbacks": [
            "python -B scripts/coop_verify.py status",
            "python -B scripts/coop_verify.py run-once --ticket <id>",
        ],
        "check": ["scripts/coop_verify.py"],
        "syntax": "coop_verify.py status | writer-begin | writer-heartbeat | writer-checkpoint | writer-end | request | run-once --ticket <id>  (0==VERIFIED_PASS)",
    },
    {
        "id": "work-checkpoint",
        "keywords": ["checkpoint", "preimage", "codex_work_checkpoint",
                     "소스 수정 전", "work checkpoint"],
        "intent": "work-checkpoint",
        "skill": "demo1-work-ledger",
        "primary": "python -B scripts/codex_work_checkpoint.py begin --run <cycle> --target <path>",
        "fallbacks": [
            "python -B scripts/codex_work_checkpoint.py seal --run <cycle>",
            "python -B scripts/codex_work_checkpoint.py finish --run <cycle>",
        ],
        "check": ["scripts/codex_work_checkpoint.py"],
        "syntax": "codex_work_checkpoint.py begin --run <cycle> --target <path> | seal | finish  (변경 전 preimage 보존)",
    },
    {
        "id": "mrbd-visual-gate",
        "keywords": ["mrbd", "600x600", "lens visual", "렌즈 시각",
                     "visual gate", "lens_visual", "렌즈 화면"],
        "intent": "mrbd-visual-gate",
        "skill": None,
        "primary": "python -B scripts/mrbd_visual_gate.py --label <topic>",
        "fallbacks": [
            "node tools\\lens_visual_check\\lens_visual_check.cjs",
        ],
        "check": ["scripts/mrbd_visual_gate.py",
                  "tools/lens_visual_check/lens_visual_check.cjs"],
        "syntax": "mrbd_visual_gate.py --label <topic> [--patch <STAGED.patch>]  +  node tools\\lens_visual_check\\lens_visual_check.cjs  (600x600 PNG+results.json 없으면 최대 PARTIAL)",
    },
    {
        "id": "memory-drift",
        "keywords": ["memory pack", "dot_memory", "standing decision",
                     "drift", "드리프트", "기억 팩", "상주 결정"],
        "intent": "memory-drift",
        "skill": None,
        "primary": "Get-Content data\\agent-handoff\\DOT_MEMORY_PACK.md",
        "fallbacks": [
            "data/agent-handoff/DOT_MEMORY_LOG.md",
        ],
        "check": ["data/agent-handoff/DOT_MEMORY_PACK.md"],
        "syntax": "DOT_MEMORY_PACK.md(세션/압축 후 READ FIRST 단독 앵커) + DOT_MEMORY_LOG.md(날짜 로그) — CODEX_DRIFT_RUBRIC.md 폐기(2026-11-09)",
    },
    {
        "id": "notepad-db-pipeline",
        "keywords": ["notepad", "pipeline", "메모장", "파이프라인",
                     "notepad_db", "notepad-db", "db vs file",
                     "handoff pipeline", "db or notepad"],
        "intent": "notepad-db-pipeline",
        "skill": None,
        "primary": "python -B scripts/db_agent.py tables",
        "fallbacks": [
            "python -B scripts/db_agent.py preset counts  # 앱/런타임 상태·복잡 조회·트랜잭션 = DB",
            f"python {CHAN} tail  # 에이전트 큐·지시서·핸드오프 = 메모장 파일",
            f"powershell -NoProfile -ExecutionPolicy Bypass -File {DISPATCH} -Brief <path>",
        ],
        "check": ["scripts/db_agent.py", CHAN, DISPATCH],
        "syntax": "DB=db_agent.py(런타임 상태·복잡 조회·tx) | 메모장=chan.py·PASTE_*.txt·DOT_OUTBOX·devin_dispatch.ps1(큐/지시서/핸드오프) — NOTEPAD_DB_PIPELINE.md 폐기(2026-11-09), 새 서버·인증·Kestra 금지",
    },
    {
        "id": "git-experience-recall",
        "keywords": ["git_experience_recall", "experience recall", "prior commit lookup", "pitfall check",
                     r"re:\bcommit\s+(?:history|log)\b|커밋(?:의)?\s*(?:이력|로그|교훈|경험|실패\s*원인)|(?:지난|과거|이전)\s*변경\s*이력",
                     r"re:커밋한\s*(?:내용|변경)|(?:그때|지난번에|저번에|전에)\s*(?:왜[^\n]{0,50}(?:뺐|고쳤|바꿨|수정)|패치했던|어디까지\s*(?:검증)?했)",
                     r"re:지금도[^\n]{0,50}(?:수정|패치)[^\n]{0,24}살아\s*있|(?:수정|패치)\s*지금도\s*살아\s*있",
                     r"re:(?:지난|이전|과거)\s*(?:변경|수정|패치)(?:에서|의|\s+)[^\n?.!]{0,24}"
                     r"(?:(?:검사|검증|테스트)[^\n?.!]{0,16}(?:남았|남아)|남은\s*(?:검사|검증|테스트))",
                     r"re:\b(?:inspect|show|read)\s+(?:git\s+)?commit\s+metadata\b"],
        "intent": "git-experience-recall",
        "skill": "demo1-git-readonly-safe",
        "primary": 'python -B scripts/git_experience_recall.py --ask "<query>" --limit 3 --compact',
        "fallbacks": [
            'python -B scripts/git_experience_recall.py --ask "<query>" --limit 3 --dedupe-provenance --compact',
        ],
        "optionalCheck": ["scripts/git_experience_recall.py"],
        "syntax": "Use scoped experience recall before scanning repository history.",
    },
    {
        "id": "commit-experience",
        "keywords": ["commit-experience", "codex_git_inspect.py commit-experience"],
        "intent": "commit-experience",
        "skill": "demo1-git-readonly-safe",
        "primary": "python -B scripts/codex_git_inspect.py commit-experience --limit 3 --json",
        "check": ["scripts/codex_git_inspect.py"],
        "syntax": "Inspect structured experience recorded in commits.",
    },
    {
        "id": "git-experience-trailers",
        "keywords": ["experience trailer", r"re:\bgit commit\b.*\bexperience trailers?\b",
                     r"re:\bagent_git_vibe_commit(?:\.py)?\b.*\b(?:experience|structured) trailers?\b"],
        "intent": "git-experience-trailers",
        "skill": "demo1-git-readonly-safe",
        "primary": ("python -B scripts/agent_git_vibe_commit.py --repo . "
                    '--path <path> --message-file <file> --pattern "<experience>" --dry-run'),
        "check": ["scripts/agent_git_vibe_commit.py"],
        "syntax": "Use --pattern, --failed-approach, --follow-up or --acceptance. Commit only on explicit request.",
    },
    {
        "id": "conditional-auto-commit",
        "keywords": ["conditional auto-commit", "conditional autocommit", "git auto-commit",
                     "git autocommit", "auto-commit", "autocommit",
                     "git_autocommit", "git_auto_commit_orchestrator", "git_auto_commit_risk",
                     "awx-dailygitautocommit", "조건부 자동 커밋", "지능형 자동 커밋",
                     "위험도 기반 자동 커밋", "자동 커밋", "pre_high_risk_backup", "perf-receipt"],
        "intent": "conditional-auto-commit",
        "skill": "demo1-conditional-auto-commit",
        "primary": ("python -B scripts/git_auto_commit_orchestrator.py --repo . "
                    '--path <owned-path> --task-id <task-id> --purpose "<purpose>" '
                    "--auto-verify --dry-run --json"),
        "fallbacks": [
            "python -B scripts/git_auto_commit_risk.py classify --path <owned-path>",
            "python -B scripts/git_auto_commit_risk.py run --repo . --path <owned-path> --task-id <task-id> --purpose \"<purpose>\" --auto-verify --dry-run --json",
            "python -B scripts/git_backlog_triage.py --json",
            "python -B scripts/git_cycle_health.py --json",
        ],
        "check": ["scripts/git_auto_commit_orchestrator.py", "scripts/git_auto_commit_risk.py",
                  "scripts/git_backlog_triage.py", "scripts/git_cycle_health.py",
                  "docs/agents-rules/DEMO1-AUTO-COMMIT-CYCLE.md"],
        "syntax": "Classify risk tier, ensure pre-backup for high-risk/experimental scopes, preview an owned unit, then apply within approved scope. Publishing is separate.",
    },
    {
        "id": "conditional-commit",
        "keywords": ["commit", "local commit", "git commit",
                     "conditional commit", "커밋",
                     "preserve-foreign-staged"],
        "intent": "conditional-commit",
        # [WHY 2026-11-25] demo1-conditional-local-git 스킬 폐기(archive) —
        # 로컬-우선 Git 규칙 SSOT는 DEMO1-GIT-LOCAL-FIRST.md가 계승한다.
        "skill": None,
        "primary": COMMIT_CMD,
        "fallbacks": [
            "python -B scripts/conditional_local_git.py status",
            "python -B scripts/agent_git_vibe_commit.py --repo . "
            "--path <p> --message-file <f> --dry-run",
        ],
        "check": ["scripts/conditional_local_git.py",
                  "docs/agents-rules/DEMO1-GIT-LOCAL-FIRST.md"],
        "syntax": ("메시지 파일은 [IO.File]::WriteAllText + UTF8Encoding "
                   "$false(UTF-8 no BOM)로 Reason:/Verify:/Constraint: "
                   "섹션 작성 → conditional_local_git.py commit --repo . "
                   "--message-file <f> --path <p> [--path ...] "
                   "--preserve-foreign-staged (스캔 통과 후 1회 로컬 커밋, "
                   "push 금지)"),
    },
    {
        "id": "report-crosscheck",
        "keywords": ["verify report", "crosscheck", "cross-check",
                     "cross check", "report check", "report claims",
                     "claim check", "file:line", "크로스체크"],
        "intent": "report-crosscheck",
        "skill": None,
        "primary": "python " + CROSSCHECK + " --root .",
        "fallbacks": [
            "python " + CROSSCHECK + " --help",
            "python " + CROSSCHECK + " --channel",
        ],
        "check": [CROSSCHECK],
        "syntax": ("crosscheck.py [--root .] [--hours N] [--channel] — "
                   "에이전트 REPORT의 file:line 주장 vs 실제 소스 "
                   "read-only 대조 (--channel은 MISMATCH/SUSPECT를 "
                   "GROK_DOT_CHANNEL에 추가)"),
    },
    # [WHY 2026-10-25] wave6 dot-tool-pick-coverage: dot 상위 20 작업이
    # --task "<keywords>" 하나로 정답 기존 도구에 도달하게 한다. 전부 in-repo
    # 명령만 가리키며 새 도구는 만들지 않는다. keywords는 소문자 substring —
    # 범용 단어(check/report/model) 단독 사용은 기존 intent와 충돌하므로
    # 복합 구문 위주로 둔다.
    {
        "id": "gradle-build",
        "keywords": ["build", "compile", "gradlew", "gradle build",
                     "빌드", "컴파일"],
        "intent": "gradle-build",
        "skill": None,
        "primary": ".\\gradlew.bat compileJava",
        "fallbacks": [
            ".\\gradlew.bat build",
            ".\\gradlew.bat compileTestJava",
        ],
        "check": ["gradlew.bat"],
        "syntax": "gradlew.bat compileJava | build | compileTestJava  (Java 17 + Gradle; 라이브 검증 전 게이트)",
    },
    {
        "id": "verify-live",
        "keywords": ["verify live", "live 18180", "verify 18180",
                     "18180 health", "verify server", "live verify",
                     "verify-rag", "health check 18180"],
        "intent": "verify-live",
        "skill": "demo1-meta-display-verification",
        "primary": ".\\Verify-Meta-Display.bat",
        "fallbacks": [
            ".\\Verify-RAG.bat",
            "python -B scripts/run_verified_command.py --output "
            "var/verified/<label> -- <command>",
        ],
        "check": ["Verify-Meta-Display.bat", "Verify-RAG.bat",
                  "scripts/run_verified_command.py"],
        "syntax": "Verify-Meta-Display.bat (라이브 18180 헬스) → 실패 시 Verify-RAG.bat / run_verified_command.py --output var/verified/<label> -- <cmd>",
    },
    {
        "id": "lease-scan",
        # [WHY 2026-10-25] "scan"을 넣어 "lease scan" ask가 lease-scope보다
        # 2:1로 이기게 한다 — claim/scope 표현은 lease-scope가 그대로 받는다.
        "keywords": ["lease scan", "scan", "lease conflict",
                     "for-dot-compact", "lease_conflict", "리스 스캔",
                     "conflict scan"],
        "intent": "lease-scan",
        "skill": "demo1-lease-conflict-autoflow",
        "primary": ("python -B scripts/lease_conflict_autoflow.py "
                    "--for-dot-compact scan"),
        "fallbacks": [
            "python -B scripts/agent_scope_lease.py who",
        ],
        "check": ["scripts/lease_conflict_autoflow.py",
                  "scripts/agent_scope_lease.py"],
        "syntax": "lease_conflict_autoflow.py --for-dot-compact scan  (live/stale/foreign 리스 분류, 편집 전 필수)",
    },
    {
        "id": "journal-resume",
        "keywords": ["work journal", "journal", "work_journal",
                     "journal resume", "resume journal", "저널",
                     "journal list",
                     "아까 하던 거 이어서", "하던 거 이어서", "이어서 고치고 확인해",
                     "이어서 고쳐"],
        "intent": "journal-resume",
        "skill": "demo1-swe21-sol-orchestrator",
        "primary": "python -X utf8 -B scripts/work_journal.py list --active",
        "fallbacks": [
            "python -X utf8 -B scripts/work_journal.py resume --task <id>",
            "python -X utf8 -B scripts/work_journal.py status --task <id>",
        ],
        "check": ["scripts/work_journal.py"],
        "syntax": "work_journal.py list --active | resume --task <id> | status --task <id>  (재개 전 활성 저널·유효 검사 확인; 커밋 금지)",
    },
    {
        "id": "readonly-progress-status",
        "keywords": ["지금 어디까지 됐는지만 알려", "어디까지 됐는지만", "진행 상황만 알려",
                     "상태만 알려"],
        "intent": "readonly-progress-status",
        "skill": "session-evidence-analysis",
        "primary": "python -B scripts/codex_turn_start_cli.py --compact",
        "fallbacks": [
            "python -X utf8 -B scripts/work_journal.py list --active",
        ],
        "check": ["scripts/codex_turn_start_cli.py", "scripts/work_journal.py"],
        "syntax": "codex_turn_start_cli.py --compact  (읽기 전용 진행 조회; 큐 진행·재등록 없음)",
    },
    {
        "id": "vibe-delegate-execute",
        "keywords": ["솔이랑 데빈한테 나눠서 직접 고쳐", "알아서 나눠서 고쳐", "나눠서 직접 고쳐"],
        "intent": "vibe-delegate-execute",
        "skill": "demo1-swe21-sol-orchestrator",
        "primary": "python -B scripts/devin_fleet_orchestrate.py validate --plan <plan.json> --auto-route",
        "fallbacks": [
            "python -B scripts/agent_obs_cli.py admission",
            "python -B scripts/agy_challenger_engine.py plan --goal \"<goal>\" --model auto",
        ],
        "check": ["scripts/devin_fleet_orchestrate.py", "scripts/agent_obs_cli.py"],
        "syntax": "devin_fleet_orchestrate.py validate --plan <plan.json> --auto-route  (독립 과제 배정·회수·통합; 지시서 작성만 요청 시 devin-brief-draft)",
    },
    {
        "id": "vibe-stalled-recovery",
        "keywords": ["작업이 멈췄어", "작업 멈췄어", "결과 회수가 안 돼"],
        "intent": "vibe-stalled-recovery",
        "skill": "scoped-blocker-recovery",
        "primary": "python -B scripts/agent_obs_cli.py summary",
        "fallbacks": [
            "python -X utf8 -B scripts/work_journal.py list --active",
        ],
        "check": ["scripts/agent_obs_cli.py", "scripts/work_journal.py"],
        "syntax": "agent_obs_cli.py summary  (등록 대기·실행 중·로컬 대기 만료·제공자 거절·완료 후 미수신 구분)",
    },
    {
        "id": "vibe-stop-halt",
        "keywords": ["re:^\\s*그만[.!\\s]*$", "re:(?:^|[.!?…;\\n,])\\s*(?:아니(?:요)?,?\\s*)?그만[.!\\s]*$", "새 배정 중단", "작업 중단"],
        "intent": "vibe-stop-halt",
        "skill": "demo1-goal-complete-stop",
        "primary": "",
        "fallbacks": [],
        "check": [],
        "syntax": "새 배정·편집 중단 (중지 요청과 실제 취소 완료를 구분해 보고)",
    },
    {
        "id": "oauth-check",
        "keywords": ["oauth", "oauth route", "chatgpt-oauth",
                     "oauth status", "oauth check", "chatgpt oauth",
                     "oauth route check"],
        "intent": "oauth-check",
        "skill": "demo1-codex-oauth-route-assist",
        "primary": "python -B scripts/chatgpt_oauth_flow.py status",
        "fallbacks": [
            "python -B scripts/chatgpt_oauth_flow.py sync-models",
            "python -B scripts/lint_chatgpt_oauth_contract.py",
        ],
        "check": ["scripts/chatgpt_oauth_flow.py",
                  "scripts/lint_chatgpt_oauth_contract.py"],
        "syntax": "chatgpt_oauth_flow.py status | sync-models | refresh  (OAuth 우선 라우트 점검, 토큰 상태는 status)",
    },
    {
        "id": "rag-debug-trail",
        "keywords": ["rag debug", "debug trail", "rag trail",
                     "read-rag-debug", "rag debug trail", "디버그 트레일"],
        "intent": "rag-debug-trail",
        "skill": None,
        "primary": ".\\Read-RAG-Debug.bat",
        "fallbacks": [
            "powershell -NoProfile -ExecutionPolicy Bypass -File "
            "scripts\\read_rag_debug_trail.ps1",
        ],
        "check": ["Read-RAG-Debug.bat", "scripts/read_rag_debug_trail.ps1"],
        "syntax": "Read-RAG-Debug.bat  (RAG debug-trail read-only; exit 0=ready/3=not-running/4=degraded, SSOT var\\rag-launcher\\LATEST.json)",
    },
    {
        "id": "chat-sse-send",
        "keywords": ["chat sse", "sse send", "single send",
                     "chat_sse", "sse single", "sse capture",
                     "chat stream send"],
        "intent": "chat-sse-send",
        "skill": None,
        "primary": ("python -B scripts/chat_sse_single_send.py "
                    "--base http://127.0.0.1:18180 --message \"<msg>\""),
        "fallbacks": [],
        "check": ["scripts/chat_sse_single_send.py"],
        "syntax": "chat_sse_single_send.py --base http://127.0.0.1:18180 --message \"<msg>\"  (단일 /api/chat/stream 전송 + SSE 캡처)",
    },
    {
        "id": "gradle-truth-gate",
        "keywords": ["gradle truth", "truth gate", "gradle_truth",
                     "junit truth", "xml truth", "test xml gate",
                     "truth-gate"],
        "intent": "gradle-truth-gate",
        "skill": None,
        "primary": ("powershell -NoProfile -ExecutionPolicy Bypass -File "
                    "scripts\\gradle_truth_gate.ps1 -GradleArgs \"<args>\""),
        "fallbacks": [],
        "check": ["scripts/gradle_truth_gate.ps1"],
        "syntax": "gradle_truth_gate.ps1 -GradleArgs \"<gradle args>\"  (exit 4=WRAPPER_EXIT_LIE, 5=NO_TESTS — JUnit XML로 진실 판정)",
    },
    {
        "id": "secret-guard",
        "keywords": ["secret guard", "secret scan", "git_secret_guard",
                     "staged secret", "staged scan", "시크릿",
                     "git guard", "secret-check"],
        "intent": "secret-guard",
        "skill": "demo1-git-secret-guard",
        "primary": ("powershell -NoProfile -ExecutionPolicy Bypass -File "
                    "scripts\\git_secret_guard.ps1 -ScanAll"),
        "fallbacks": [
            ".\\Git-Guard-Fast.bat",
            "python -B scripts/git_staged_guard.py",
        ],
        "check": ["scripts/git_secret_guard.ps1", "Git-Guard-Fast.bat",
                  "scripts/git_staged_guard.py"],
        "syntax": "git_secret_guard.ps1 -ScanAll | -Path <p>  (커밋 전 시크릿 스캔; Git-Guard-Fast.bat은 빠른 전체 검사)",
    },
    {
        "id": "aux-battery",
        "keywords": ["aux battery", "battery", "battery-pack",
                     "battery pack", "aux_battery", "배터리",
                     "resume_card"],
        "intent": "aux-battery",
        "skill": None,
        "primary": ("python -B tools/codex-context/resume_card.py "
                    "--battery-pack"),
        "fallbacks": [
            "python -B tools/codex-context/resume_card.py --battery-pack "
            "--battery-out <path>",
        ],
        "check": ["tools/codex-context/resume_card.py"],
        "syntax": "resume_card.py --battery-pack [--battery-out <path>]  (AUX_BATTERY 서브메모리 다이제스트; hand-curated 파일 덮어쓰기 방지 기본값 있음)",
    },
    {
        "id": "handoff-report",
        "keywords": ["handoff report", "handoff", "report gate",
                     "devin_report_gate", "핸드오프", "handoff gate"],
        "intent": "handoff-report",
        "skill": None,
        "primary": "python -B scripts/devin_report_gate.py --root .",
        "fallbacks": [
            "python -B scripts/handoff_contract_probe.py",
        ],
        "check": ["scripts/devin_report_gate.py",
                  "scripts/handoff_contract_probe.py"],
        "syntax": "devin_report_gate.py --root .  (REPORT.md 낸 다음 게이트 — 보고 첫 줄은 '외부 API:')",
    },
    {
        "id": "brief-check",
        "keywords": ["brief check", "brief", "브리프", "brief lint",
                     "지시서 체크", "dot_brief_check", "brief-check"],
        "intent": "brief-check",
        "skill": None,
        "primary": "python -B scripts/dot_brief_check.py --brief <지시서파일>",
        "fallbacks": [
            "python -B scripts/devin_brief_lint.py <파일>",
            "python -B scripts/brief_lint.py <파일>",
        ],
        "check": ["scripts/dot_brief_check.py",
                  "scripts/devin_brief_lint.py"],
        "syntax": "dot_brief_check.py --brief <지시서파일>  (PASTE 지시서 유효성 프리플라이트; Devin 지시서는 devin_brief_lint.py)",
    },
    {
        "id": "model-probe",
        "keywords": ["model default", "default probe", "model-default",
                     "model probe", "default model", "모델 기본",
                     "model_default_probe"],
        "intent": "model-probe",
        "skill": "demo1-test-model-policy",
        "primary": "python -B scripts/model_default_probe.py --json",
        "fallbacks": [
            "python -B scripts/model_default_probe.py --focus",
            "python -B scripts/model_default_probe.py --ready",
        ],
        "check": ["scripts/model_default_probe.py"],
        "syntax": "model_default_probe.py [--json|--focus|--ready|--restarts-since <hh:mm>]  (/chat 기본 모델 체인 read-only)",
    },
    {
        "id": "trace-digest",
        "keywords": ["trace digest", "server trace", "server_trace",
                     "trace-digest", "트레이스 다이제스트", "trace dock"],
        "intent": "trace-digest",
        "skill": None,
        "primary": "python -B scripts/server_trace_digest.py",
        "fallbacks": [
            "python -B scripts/server_trace_digest.py --since <ts> "
            "--level WARN --json",
        ],
        "check": ["scripts/server_trace_digest.py"],
        "syntax": "server_trace_digest.py [--since <ts> --request <id> --level INFO --json]  (흩어진 서버 트레이스 → awx.server_trace_digest.v1 다이제스트)",
    },
    {
        "id": "docopt-inventory",
        # [WHY 2026-11-25] tools/docopt/search_inventory.py는 live tree에서
        # 폐기(docopt P2 파이프라인 종료, archive 본만 존재, 후속 도구 없음).
        # retired 트리거는 pick 추천·verify 존재검증에서 제외하고 감사 키워드만
        # 남긴다 — 같은 ask는 라우터 폴백으로 흐른다.
        "retired": True,
        "retiredNote": ("tools/docopt/search_inventory.py removed from live "
                        "tree (docopt P2 pipeline ended, no successor)"),
        "keywords": ["docopt", "search inventory", "docopt search",
                     "search_inventory", "search sources",
                     "doc inventory"],
        "intent": "docopt-inventory",
        "skill": None,
        "primary": "python -B tools/docopt/search_inventory.py --root .",
        "fallbacks": [
            "python -B tools/docopt/search_inventory.py --root . "
            "--out <search_sources.json> --md <SEARCH.md> "
            "--samples <query_samples.jsonl>",
        ],
        "check": ["tools/docopt/search_inventory.py"],
        "syntax": "tools/docopt/search_inventory.py --root . [--out <json> --md <SEARCH.md> --samples <jsonl>]  (검색 정보 소스 인벤토리, read-only)",
    },
    {
        # [WHY 2026-11-09] grok 전용 트리거를 dot-memory-recall 앞에 둔다 —
        # "그록 메모리"/"grok memory" 는 양쪽에 1:1 동점이라 파일 순서가
        # grok-memory-recall 을 고르게 해야 한다.
        "id": "grok-memory-recall",
        "keywords": ["그록봇 기억", "grok memory", "그록 메모리",
                     "grok recall",
                     "re:(?:그록|grok).*(?:메모리|기억|회상|memory|recall)",
                     "re:(?:^|\\s)그록\\s+메모리(?:$|\\s)",
                     "re:(?:^|\\b)grok\\s+memory(?:\\b|$)"],
        "intent": "grok-memory-recall",
        # [WHY 2026-11-25] demo1-dot-memory-thinking-boost 스킬 폐기 —
        # 스크립트 2개가 회상 경로의 앵커다.
        "skill": None,
        "primary": ("python -B scripts/dot_memory_thinking_boost.py recall "
                    "\"<query>\""),
        "fallbacks": [
            "python -B scripts/grok_memory_recall.py \"<query>\"",
        ],
        "check": ["scripts/dot_memory_thinking_boost.py",
                  "scripts/grok_memory_recall.py"],
        "syntax": "dot_memory_thinking_boost.py recall \"<query>\"  (그록봇 세션 인덱스 포함 5-Tier 회상)",
    },
    {
        "id": "codex-memory-handoff",
        "keywords": [
            "codex 기억 인계", "codex desktop 인계", "codex memory handoff",
            "memory handoff", "openai 생태계 연계", "openai ecosystem synergy",
            "codex_desktop_memory_handoff", "기억 인계 지시서",
            "codex desktop continuation handoff",
        ],
        "intent": "codex-memory-handoff",
        "skill": "demo1-swe21-sol-orchestrator",
        "primary": "python -B scripts/dev_knowledge_catalog.py conditional-recall --ask \"<ask>\" --json",
        "fallbacks": [
            "python -B scripts/orchestra_paste.py --id <signal-id> --agent codex --continuation",
            "python -X utf8 -B scripts/work_journal.py resume --task <task-id>",
            "python -B scripts/build_codex_context_pack.py --check",
        ],
        "check": [
            "docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md",
            "scripts/orchestra_paste.py",
            "scripts/dev_knowledge_catalog.py",
        ],
        "syntax": ("codex-memory-handoff: conditional-recall (~7ms) + orchestra_paste --continuation "
                   "(GPT Pro/DOT 비자동 동기화 경계 포함)"),
    },
    # [WHY 2026-12-13] dot-memory-recall이 '기억'/'메모리'/'recall' 단일 키워드로
    # '조건부 기억 검색' 같은 구체 질의를 훔치지 않도록 앞에 둔다.
    {
        "id": "historical-knowledge-recall",
        "keywords": [
            "과거 개발 기록", "과거 기록 검색", "역사 기록 복원", "historical knowledge",
            "dev_knowledge_catalog", "정량지표 복원", "기술적 판단 근거", "채택 기각",
            "시행착오 재발", "휴면 기능 카탈로그", "dormant feature", "rationale ledger",
            "외부 기억장", "보조 기억장", "github memory", "github_memory_hub",
            "synergy feed", "dot_and_gptpro_synergy_feed", "조건부 기억 검색",
            "conditional-recall", "conditional recall", "bm25 보류", "dot 면접",
            "dot_interview_and_portfolio_pack",
        ],
        "intent": "historical-knowledge-recall",
        "skill": None,
        "primary": "python -B scripts/dev_knowledge_catalog.py conditional-recall --ask \"<ask>\" --json",
        "fallbacks": [
            "python -B scripts/dev_knowledge_catalog.py query --ask \"<ask>\" --json",
            "python -B scripts/dev_knowledge_catalog.py export-synergy",
            "python -B scripts/dev_knowledge_catalog.py validate --json",
            "python -B scripts/vibe_preflight.py --with-historical-knowledge \"<ask>\" --json",
        ],
        "check": [
            "scripts/dev_knowledge_catalog.py",
            "docs/kb/historical-dev-knowledge-catalog.json",
            "docs/kb/GITHUB_MEMORY_HUB.ko.md",
            "docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md",
            "docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md",
        ],
        "syntax": ("dev_knowledge_catalog.py conditional-recall|query --ask \"<ask>\" [--target <path>] [--json] "
                   "(1차 ~7ms 정적 카탈로그 · 이력/미적중/드리프트 시에만 2차 Git 폴백)"),
    },
    {
        "id": "dot-memory-recall",
        "keywords": ["메모리", "기억", "회상", "과거 기록", "이전 세션",
                     "지난번", "recall", "memory"],
        "intent": "dot-memory-recall",
        # [WHY 2026-11-25] demo1-dot-memory-thinking-boost 스킬 폐기.
        "skill": None,
        "primary": ("python -B scripts/dot_memory_thinking_boost.py recall "
                    "\"<query>\""),
        "fallbacks": [
            "python -B scripts/dot_memory_thinking_boost.py recall \"<query>\" --limit 10 --json",
            "python -B scripts/grok_memory_recall.py \"<query>\"",
        ],
        "check": ["scripts/dot_memory_thinking_boost.py"],
        "syntax": "dot_memory_thinking_boost.py recall \"<query>\" [--limit N] [--json]  (5-Tier 통합 회상: PACK/LOG/briefs/sessions/REPORT, 동의어 확장+최신성 랭킹, ~1.5KB)",
    },
    {
        "id": "dot-thinking-protocol",
        "keywords": ["띵킹", "추론", "사고", "thinking", "deep think",
                     "think boost", "reasoning", "falsify"],
        "intent": "dot-thinking-protocol",
        # [WHY 2026-11-25] demo1-dot-memory-thinking-boost 스킬 폐기 —
        # DOT-THINKING-PROTOCOL.md(check 포함)가 규칙 앵커다.
        "skill": None,
        "primary": ("python -B scripts/dot_memory_thinking_boost.py think "
                    "--task \"<task>\""),
        "fallbacks": [
            "python -B scripts/dot_memory_thinking_boost.py think --task \"<task>\" --json",
            "docs/agents-rules/DOT-THINKING-PROTOCOL.md",
        ],
        "check": ["scripts/dot_memory_thinking_boost.py",
                  "docs/agents-rules/DOT-THINKING-PROTOCOL.md"],
        "syntax": "dot_memory_thinking_boost.py think --task \"<task>\" [--json]  (T0 Intent/Delta/가설반증/대안 스캐폴드 + gpt-6.2-sol ultra + 상위3 메모리 주입)",
    },
    {
        "id": "ask-audit",
        "keywords": ["ask audit", "codex_ask_audit", "질문 카드 감사",
                     "avoidable ask", "request_user_input", "ask 감사"],
        "intent": "ask-audit",
        "skill": None,
        "primary": "python -B scripts/codex_ask_audit.py --days 3",
        "fallbacks": [
            "python -B scripts/codex_ask_audit.py --json",
            "python -B scripts/codex_ask_audit.py --rollout <file.jsonl>",
        ],
        "check": ["scripts/codex_ask_audit.py"],
        "syntax": "codex_ask_audit.py [--days N] [--rollout f] [--sessions-dir d] [--json]  (선택 카드/자유문장 질문 감사, 읽기 전용, UTF-8 고정)",
    },
    {
        "id": "spring-build-diagnosis",
        "springAction": "diagnose",
        "keywords": [r"re:\b(?:gradle|spring|bootjar|compilejava)\b.{0,40}\b(?:error|fail\w*|diagnos\w*)\b",
                     r"re:\b(?:error|fail\w*|diagnos\w*)\b.{0,40}\b(?:gradle|spring|bootjar|compilejava)\b",
                     "build_error_mitigator", "빌드 실패 진단", "빌드 오류 진단", "빌드 실패 원인"],
        "intent": "spring-build-diagnosis",
        "skill": None,
        "primary": _spring_command("diagnose"),
        "fallbacks": ["python -B scripts/build_error_mitigator.py --diagnose --log-file <log-file> --json",
                      "Get-Content -LiteralPath <log-file> | python -B scripts/build_error_mitigator.py --diagnose --json"],
        "check": [SPRING_TRIAGE, "scripts/build_error_mitigator.py"],
        "syntax": SPRING_HINT,
    },
    {
        "id": "leased-port-stop",
        "springAction": "port-owner",
        "keywords": [r"re:\b(?:stop|stopping)\b.{0,40}\b(?:leased port|port lease|owned port)\b",
                     r"re:\b(?:leased port|port lease|owned port)\b.{0,30}\b(?:stop|stopping)\b",
                     "safe port stop", "safely stop port", "stop-owned", "--allow-leased-port",
                     "리스 포트 종료", "포트 안전 종료"],
        "intent": "leased-port-stop",
        "skill": None,
        "primary": _spring_command("port-owner"),
        "fallbacks": ["python -B scripts/safe_service_port_ctl.py stop-owned --port <leased-port> --owner <owner> --allow-leased-port --dry-run --json",
                      "python -B scripts/agent_port_lease.py owner-of --port <leased-port> --json"],
        "check": [SPRING_TRIAGE, "scripts/safe_service_port_ctl.py"],
        "syntax": SPRING_HINT,
    },
    {
        "id": "isolated-jar-smoke",
        "springAction": "cycle-dry-run",
        "keywords": ["isolated jar smoke", "jar smoke", "smoke_isolated_jar", "격리 jar 스모크",
                     "isolated verification", "격리 검증", "cycle-dry-run", "dev reload",
                     r"re:^reload$",
                     r"re:\b(?:spring|gradle|jar|port|server)\b.{0,32}\breload\w*\b",
                     r"re:\breload\w*\b.{0,32}\b(?:spring|gradle|jar|port|server)\b",
                     r"re:(?:spring|스프링|서버|jar|포트).{0,24}(?:리로드|재기동)",
                     r"re:\bsmoke\b.{0,30}\b(?:isolated|ephemeral)\b.{0,15}\bjar\b"],
        "intent": "isolated-jar-smoke",
        "skill": None,
        "primary": _spring_command("cycle-dry-run"),
        "fallbacks": ["python -B scripts/smoke_isolated_jar.py --jar <jar> --binding-file <binding-file> --output <output-dir> --health-static-only"],
        "check": [SPRING_TRIAGE, "scripts/smoke_isolated_jar.py"],
        "syntax": SPRING_HINT,
    },
    {
        "id": "port-lease-owner",
        "springAction": "port-owner",
        "keywords": ["port lease ownership", "port lease owner", "owns the port lease", "leased port owner",
                     "port-owner", "port-lease",
                     "port lease", "port owner", "agent_port_lease", "owner-of",
                     "포트 리스", "포트 소유", "리스 포트 소유"],
        "intent": "port-lease-owner",
        "skill": None,
        "primary": _spring_command("port-owner"),
        "fallbacks": ["python -B scripts/agent_port_lease.py owner-of --port <port> --json"],
        "check": [SPRING_TRIAGE, "scripts/agent_port_lease.py"],
        "syntax": SPRING_HINT,
    },
    {
        "id": "build-freshness",
        "springAction": "freshness",
        "keywords": ["build freshness", "stale jar", "stale jvm", "빌드 신선도",
                     "build-freshness", "build_freshness", "freshness probe", "jar freshness",
                     "artifact freshness", "jar 신선도", r"re:^(?:check )?freshness$",
                     r"re:\b(?:spring|gradle|jar)\b.{0,32}\bfreshness\b",
                     r"re:\bfreshness\b.{0,32}\b(?:spring|gradle|jar)\b"],
        "intent": "build-freshness",
        "skill": None,
        "primary": _spring_command("freshness"),
        "fallbacks": [
            "python -B scripts/build_freshness_probe.py --port <leased-port> --json --warn-only --check-live-info",
            "python -B scripts/build_freshness_probe.py --port <leased-port> --json --warn-only",
        ],
        "check": [SPRING_TRIAGE, "scripts/build_freshness_probe.py"],
        "syntax": SPRING_HINT,
    },
    {
        "id": "spring-build-plan",
        "springAction": "plan",
        "keywords": ["spring dev cycle", "spring 개발", "spring 빌드", "스프링 빌드",
                     r"re:\bspring\b.{0,32}\b(?:build|gradle|compile|bootjar)\w*\b",
                     r"re:\b(?:build|gradle|compile|bootjar)\w*\b.{0,32}\bspring\b"],
        "intent": "spring-build-plan",
        "skill": None,
        "primary": _spring_command("plan"),
        "fallbacks": [".\\gradlew.bat compileJava"],
        "check": [SPRING_TRIAGE, "gradlew.bat"],
        "syntax": SPRING_HINT,
    },
    {
        "id": "skill-doctor",
        "keywords": ["skill doctor", "antigravity skill", "스킬 감사",
                     "skill audit", "antigravity_skill_doctor", "스킬 점검",
                     "도구가 있는데 안 불러와져", "안 불러와져", "스킬 인식이 안 돼"],
        "intent": "skill-doctor",
        "skill": None,
        "primary": "python -B scripts/antigravity_skill_doctor.py --json",
        "fallbacks": [
            "python -B scripts/antigravity_skill_doctor.py --scope workspace",
        ],
        "check": ["scripts/antigravity_skill_doctor.py"],
        "syntax": "antigravity_skill_doctor.py [--scope all|workspace|global] [--json] [--strict]  (저장 위치·발견·동명 우선순위 감사)",
    },
    {
        "id": "dot-trace",
        "keywords": ["dot-trace", "dot trace", "work-evidence",
                     "work evidence", "event_append", "trace emit",
                     "dot trace emit"],
        "intent": "dot-trace",
        "skill": None,
        "primary": 'python -B data/agent-handoff/t359u/dot-trace/event_append.py --session <id> --run <runId> --kind <KIND> --summary "<sanitized>"',
        "fallbacks": [
            "python -B data/agent-handoff/t359u/dot-trace/collector.py",
        ],
        "check": ["data/agent-handoff/t359u/dot-trace/event_append.py"],
        "syntax": 'event_append.py --session <id> --run <runId> --kind <KIND> --summary "..." (dot trace 증거 추가)',
    },
    # [WHY 2026-11-10] dot-tool-pick-opt: 최신 도구 카탈로그 보강 — memsync
    # (Grok 공유 메모리 tick/note/ack)와 agy_devin(agy→Devin 디스패치 헬퍼)은
    # 기존 intent가 없어 no-match 폴백으로 빠졌다. 키워드는 도구 전용 구문
    # 위주로 둬 dot-memory-recall/devin-dispatch 트리거를 훔치지 않는다.
    {
        "id": "dot-devin-session-manager",
        "keywords": ["session manager", "세션 관리", "세션 매니저", "session-manager",
                     "dot session", "세션 정리", "session hygiene", "엔터 실행",
                     "원키 세션", "devin session", "세션 관리자", "session manager run"],
        "intent": "dot-devin-session-manager",
        "skill": None,
        "primary": "python -B scripts/dot_devin_session_manager.py",
        "fallbacks": [
            "python -B scripts/dot_devin_session_manager.py --auto",
            "python -B scripts/dot_devin_session_manager.py --status",
            "Run-Dot-Session-Manager.bat",
        ],
        "check": ["scripts/dot_devin_session_manager.py", "Run-Dot-Session-Manager.bat"],
        "syntax": "dot_devin_session_manager.py [--auto|--status|--dry-run|--timeout N]  (dot & Devin 원키 대화형 세션 매니저)",
    },
    {
        "id": "memsync",
        "keywords": ["memsync", "memsync.py", "mem sync", "memsync tick",
                     "memsync note", "memsync ack", "memory sync",
                     "메모리 싱크", "memory_for_dot", "dot->grok",
                     "dot -> grok", "grok entries", "shared memory merge"],
        "intent": "memsync",
        "skill": None,
        "primary": "python -B scripts/memsync.py tick --agent dot --print",
        "fallbacks": [
            "python -B scripts/memsync.py note --agent dot --kind "
            "DECISION|DONE|ASK --text \"<한 줄>\"",
            "python -B scripts/memsync.py ack --agent dot --id <id> "
            "--verdict agree|disagree --text \"<why>\"",
            "python -B scripts/memsync.py status",
        ],
        "check": ["scripts/memsync.py"],
        "syntax": ("memsync.py tick --agent dot --print | note --kind "
                   "DECISION|DONE|ASK --text | ack --id <id> --verdict "
                   "agree|disagree | status  (Grok 공유 메모리 병합+맞장구)"),
    },
    {
        "id": "agy-devin-runner",
        "keywords": ["agy devin", "agy_devin", "devin_runner",
                     "antigravity devin", "agy devin runner",
                     "agy devin dispatch", "agy devin monitor",
                     "agy devin reap", "agy devin status",
                     "agy devin launch", "devin fleet"],
        "intent": "agy-devin-runner",
        # [WHY 2026-11-25] demo1-agy-devin-runner 스킬 폐기(archive) —
        # AGY 보수 사용 규칙은 DEMO1-AGY-CONSERVATIVE.md가 계승한다.
        "skill": None,
        "primary": "python -B scripts/agy_devin.py status",
        "fallbacks": [
            "python -B scripts/agy_devin.py launch --brief <path>",
            "python -B scripts/agy_devin.py monitor <rundir|keyword>",
            "python -B scripts/agy_devin.py reap [--force]",
        ],
        "check": ["scripts/agy_devin.py",
                  "docs/agents-rules/DEMO1-AGY-CONSERVATIVE.md"],
        "syntax": ("agy_devin.py launch [--brief <path> --topic <t> --wait "
                   "--dry-run] | status [--json] | monitor <target> | reap "
                   "[--force]  (Antigravity→Devin 원샷 디스패치/수확 헬퍼)"),
    },
    {
        "id": "recovery-status",
        "keywords": ["recovery status", "recovery_status", "agent recovery",
                     "blocker summary", "복구 요약", "블로커", "recovery-status",
                     "stuck summary", "recovery status"],
        "intent": "recovery-status",
        "skill": "scoped-blocker-recovery",
        "primary": "python -B scripts/agent_recovery_status.py status",
        "fallbacks": [
            "python -B scripts/agent_recovery_status.py status --skip-lease-scan",
            "python -B scripts/agent_recovery_status.py guide --reason <rule>",
        ],
        "check": ["scripts/agent_recovery_status.py"],
        "syntax": "agent_recovery_status.py status [--targets <json>] [--skip-lease-scan] | guide --reason <rule>  (블로커/복구 원콜 요약, read-only)",
    },
    {
        "id": "preflight",
        "keywords": ["preflight", "agent preflight", "agent_preflight",
                     "프리플라이트", "사전 검증", "pre-edit", "소스 수정 전"],
        "intent": "preflight",
        "skill": "demo1-source-edit-three-way-preflight",
        "primary": "python -B scripts/agent_preflight.py",
        "fallbacks": [
            "python -B scripts/agent_preflight.py --fast",
            "python -B scripts/agent_preflight.py --pretty",
        ],
        "check": ["scripts/agent_preflight.py"],
        "syntax": "agent_preflight.py [--fast] [--pretty]  (소스 수정 전 통합 사전검증: deviceBus·저널·리스·envboot 원스톱)",
    },
    {
        "id": "db-inspect",
        "keywords": ["db inspect", "db_inspect", "db 상태", "db 점검",
                     "db lock", "h2 lock", "table count", "테이블 행수"],
        "intent": "db-inspect",
        "skill": "demo1-db-agent-cli",
        "primary": "python -B scripts/agent_db_inspect.py status",
        "fallbacks": [
            "python -B scripts/agent_db_inspect.py summary --md",
            "python -B scripts/agent_db_inspect.py status --no-probe",
        ],
        "check": ["scripts/agent_db_inspect.py"],
        "syntax": "agent_db_inspect.py status [--no-probe] [--md] | summary [--md]  (lmsdb/H2 진단, 파일/JVM 락, 행수 카운트)",
    },
    {
        "id": "work-pipeline",
        "keywords": ["work pipeline", "work_pipeline", "파이프라인",
                     "지시서 계획", "brief plan", "turn budget", "work pipeline plan"],
        "intent": "work-pipeline",
        "skill": "demo1-staged-method",
        "primary": "python -B scripts/agent_work_pipeline.py plan --brief-file <path>",
        "fallbacks": [
            "python -B scripts/agent_work_pipeline.py status",
            "python -B scripts/agent_work_pipeline.py verify",
        ],
        "check": ["scripts/agent_work_pipeline.py"],
        "syntax": "agent_work_pipeline.py plan --brief-file <path>  (지시서 단계별 계획 + 턴 예산 + 완료 게이트)",
    },
    {
        "id": "worker-registry",
        "keywords": ["worker registry", "worker_registry", "워커 레지스트리",
                     "에이전트 세션", "agent worker", "worker list"],
        "intent": "worker-registry",
        # [WHY 2026-11-25] demo1-multi-agent-handoff 스킬 폐기(archive) —
        # 멀티에이전트 협동 검증 규칙은 DEMO1-COOP-VERIFY-RAILS.md가 계승한다.
        "skill": None,
        "primary": "python -B scripts/agent_worker_registry.py list",
        "fallbacks": [
            "python -B scripts/agent_worker_registry.py show --worker <id>",
            "python -B scripts/agent_worker_registry.py status",
        ],
        "check": ["scripts/agent_worker_registry.py",
                  "docs/agents-rules/DEMO1-COOP-VERIFY-RAILS.md"],
        "syntax": "agent_worker_registry.py list | show --worker <id>  (멀티에이전트 워커 세션 레지스트리, JSON)",
    },
    {
        "id": "hermes-switch",
        "keywords": ["hermes switch", "hermes_model_switch", "hermes",
                     "gpu model switch", "헤르메스", "모델 교체", "3090 oom"],
        "intent": "hermes-switch",
        "skill": None,
        "primary": "python -B scripts/hermes_model_switch.py status",
        "fallbacks": [
            "python -B scripts/hermes_model_switch.py set --model <name>",
            "python -B scripts/hermes_model_switch.py doctor",
        ],
        "check": ["scripts/hermes_model_switch.py"],
        "syntax": "hermes_model_switch.py status | set --model <name> | doctor  (Hermes 로컬 모델 상태 확인·교체·진단)",
    },
    {
        "id": "tick-digest",
        "keywords": ["tick digest", "grokbot tick", "hourly digest",
                     "틱 다이제스트", "큐 요약", "grokbot_tick_digest"],
        "intent": "tick-digest",
        # [WHY 2026-11-25] demo1-orchestration-loop-routine 스킬 폐기(archive).
        "skill": None,
        "primary": "python -B scripts/grokbot_tick_digest.py --root .",
        "fallbacks": [
            "python -B scripts/grokbot_tick_digest.py --root . --dry-run",
        ],
        "check": ["scripts/grokbot_tick_digest.py"],
        "syntax": "grokbot_tick_digest.py [--root .] [--dry-run]  (GrokBot 시간별 틱 다이제스트, 저널·체크포인트 요약)",
    },
    {
        "id": "isolated-auth",
        "keywords": ["isolated auth", "agent_isolated_auth_verify", "격리 인증",
                     "auth verify", "isolated-auth", "random account verify"],
        "intent": "isolated-auth",
        # [WHY 2026-11-25] demo1-agent-admin-auto-session 스킬 폐기(archive) —
        # admin-auto 접근 규칙은 DEMO1-AGENT-ADMIN-AUTO.md가 계승한다.
        "skill": None,
        "primary": "python -B scripts/agent_isolated_auth_verify.py --task <taskId> --mode auto",
        "fallbacks": [
            "python -B scripts/agent_isolated_auth_verify.py --task <taskId> --mode http",
        ],
        "check": ["scripts/agent_isolated_auth_verify.py",
                  "docs/agents-rules/DEMO1-AGENT-ADMIN-AUTO.md"],
        "syntax": "agent_isolated_auth_verify.py --task <taskId> --mode auto|http|browser  (격리 인증 검증 러너, VIBE_OPEN 보조)",
    },
    {
        "id": "bak-cleanup",
        "keywords": ["bak cleanup", "agent_clean_bak_residue", "bak 정리",
                     "백업 정리", "clean bak", "residue cleanup", "찌꺼기 정리"],
        "intent": "bak-cleanup",
        "skill": "demo1-safe-cleanup",
        "primary": "python -B scripts/agent_clean_bak_residue.py --dry-run",
        "fallbacks": [
            "python -B scripts/agent_clean_bak_residue.py --apply",
            "python -B scripts/copy_residue_cleanup.py plan",
        ],
        "check": ["scripts/agent_clean_bak_residue.py"],
        "syntax": "agent_clean_bak_residue.py --dry-run | --apply | --status  (scripts/ 내 .bak 및 0바이트 찌꺼기 안전 격리 및 복원)",
    },
    {
        "id": "wearable-signal",
        # [WHY 2026-11-12] wearable-display-signal: MRBD(600x600 RGB)와
        # G2(576x288 Green Mono)를 분리 레인으로 라우팅 — 디바이스별
        # 배트·게이트·스킬 혼용 방지. 세부 레인 SSOT는 index 문서.
        "keywords": ["wearable", "웨어러블", "signal router", "신호 라우터",
                     "display signal", "디스플레이 신호", "wearable_signal",
                     "g2 vs mrbd", "mrbd vs g2", "안경 신호", "기기 신호",
                     "g2 신호", "mrbd 신호"],
        "intent": "wearable-signal",
        "skill": None,
        "primary": "python -B scripts/wearable_signal_router.py \"<signal>\"",
        "fallbacks": [
            "python -B scripts/wearable_signal_router.py --list",
            "python -B scripts/wearable_signal_router.py --verify",
            "Get-Content docs\\agents-rules\\DEMO1-META-DISPLAY.md",
            "Get-Content docs\\agents-rules\\DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md",
        ],
        # [WHY 2026-11-25] docs/display/WEARABLE_DISPLAY_SIGNAL_INDEX.md는
        # live tree에서 삭제됨 — 디바이스별 규칙 문서 2개가 레인 앵커를 계승
        # (라우터 --list가 내장 레인 표를 출력).
        "check": ["scripts/wearable_signal_router.py",
                  "docs/agents-rules/DEMO1-META-DISPLAY.md",
                  "docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md"],
        "syntax": ("wearable_signal_router.py \"<signal>\" [--device mrbd|g2] "
                   "[--list|--verify]  (MRBD 600x600 RGB / G2 576x288 Green "
                   "Mono 신호→디바이스 레인·스킬·명령 라우팅, 추천=NOT_RUN; "
                   "SIGNAL_INDEX 문서 폐기 → DEMO1-META-DISPLAY/DEMO1-G2-EVEN-REALITIES 규칙이 레인 앵커)"),
    },
    {
        "id": "uaw-bridge",
        # [WHY 2026-11-25] 'uaw'/'UAW.txt' asks previously fell through to
        # intent=None; the UAW dynamic skill bridge is the live UAW tool —
        # rank/observe/refresh are read-only aggregations by default.
        "keywords": ["uaw", "uaw.txt", "uaw_dynamic_skill_bridge",
                     "uaw bridge", "볼츠만", "boltzmann",
                     "스킬 랭킹", "skill ranking"],
        "intent": "uaw-bridge",
        "skill": None,
        "primary": "python -B scripts/uaw_dynamic_skill_bridge.py",
        "fallbacks": [
            "python -B scripts/uaw_dynamic_skill_bridge.py --rank <a,b,c>",
            "python -B scripts/uaw_dynamic_skill_bridge.py --refresh",
        ],
        "check": ["scripts/uaw_dynamic_skill_bridge.py"],
        "syntax": ("uaw_dynamic_skill_bridge.py [--rank a,b,c] [--refresh] "
                   "(UAW EWMA/볼츠만 스킬 랭킹 + 마찰 서킷, read-only 집계)"),
    },
    # [WHY 2026-11-25] d20-20-skill-router-tool-pick-wireup: 모듈식 Codex
    # Desktop 신규 스킬 6종 + 진입 CLI 라우팅. chat_patch_verify_cycle.py 와
    # devin_fleet_orchestrate.py 는 형제 d05-d19 레인 착륙 대기 — primary/check
    # 는 live 파일만 가리키고 대기 파일은 fallbacks+syntax 에서만 표기한다
    # (--verify allOk 와 verifiedExisting 계약 유지).
    {
        "id": "chat-deploy-verify",
        "keywords": ["/chat 검증", "배포 검증", "배포-검증", "deploy-verify",
                     "deploy verify", "chat deploy", "abandonwareai.kro.kr",
                     "kro.kr/chat", "포트 재시작", "포트 소유주 재기동",
                     "chat_patch_verify", "chat_public_browser",
                     "safe_service_port", "라이브 브라우저 검증",
                     "chat deploy verify", "재시작"],
        "intent": "chat-deploy-verify",
        "skill": "demo1-chat-deploy-verify",
        "primary": "python -B scripts/chat_patch_verify_cycle.py --target main",
        "fallbacks": [
            "python -B scripts/codex_triage_cli.py spring port-owner --port 18180 --json",
            "python -B run/g2-runtime/manage.py status",
            "python -B scripts/chat_patch_verify_cycle.py --target dev",
            "python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only",
            "python -B scripts/chat_patch_verify_cycle.py --target main --verify-only",
            "python -B scripts/central_exec_coordinator.py status --read-only",
            "node scripts/chat_public_browser_verify.mjs --url https://abandonwareai.kro.kr/chat --out var/chat-browser-verify/manual/report.json --screenshot",
        ],
        "check": ["scripts/chat_patch_verify_cycle.py",
                  "scripts/codex_triage_cli.py",
                  "run/g2-runtime/manage.py",
                  "scripts/central_exec_coordinator.py",
                  "scripts/safe_service_port_ctl.py",
                  "scripts/chat_public_browser_verify.mjs"],
        "syntax": ("generic plan: codex_triage_cli.py spring cycle-dry-run; explicit port check: spring port-owner --port 18180 --json + manage.py status + central_exec_coordinator.py status --read-only; dev 반영=--target dev; main 후보=--target main --prepare-only; 공개 승인 승격=--target main"),
    },
    {
        "id": "devin-offload-orchestrate",
        "keywords": ["devin_offload", "devin offload cli", "devin-offload",
                     "plan-check", "batch-status", "collect-results",
                     "devin fleet", "devin_fleet", "fleet orchestrate",
                     "devin orchestrate", "central_exec", "central exec",
                     "데빈 위임", "데빈 20기", "오케스트레이션", "데빈 워커"],
        "intent": "devin-offload-orchestrate",
        "skill": "demo1-devin-offload-orchestrator",
        "primary": ("python -B scripts/devin_offload_cli.py plan-check "
                    "--plan <plan.json>"),
        "fallbacks": [
            "python -B scripts/devin_offload_cli.py delegate --plan <plan.json>",
            "python -B scripts/devin_offload_cli.py batch-status <run-id...>",
            "python -B scripts/devin_offload_cli.py collect-results <run-id...>",
            "python -B scripts/central_exec_coordinator.py status",
            "python -B scripts/devin_fleet_orchestrate.py",
        ],
        "check": ["scripts/devin_offload_cli.py",
                  "scripts/central_exec_coordinator.py"],
        "syntax": ("devin_offload_cli.py plan-check|delegate|batch-status|"
                   "collect-results (devin_sub.py 브리지 래퍼, scope-disjoint "
                   "검증; devin_fleet_orchestrate.py 착륙 대기, 중앙 조정은 "
                   "central_exec_coordinator.py)"),
    },
    {
        "id": "session-preflight-cockpit",
        "keywords": ["세션 시작", "세션 프리플라이트", "통합 프리플라이트",
                     "turn start", "turn-start", "codex_turn_start",
                     "preflight cockpit", "세션 코크핏", "turn start cli",
                     "세션 시작 점검", "프리플라이트"],
        "intent": "session-preflight-cockpit",
        "skill": "demo1-session-preflight-cockpit",
        "primary": ("python -B scripts/codex_turn_start_cli.py "
                    "--ask \"<ask>\" --compact"),
        "fallbacks": [
            "python -B scripts/codex_turn_start_cli.py --json",
            "python -B scripts/codex_turn_start_cli.py --target <path>",
        ],
        "check": ["scripts/codex_turn_start_cli.py"],
        "syntax": ("codex_turn_start_cli.py [--ask a] [--target p] [--json|--compact] "
                   "(세션 시작 5종 점검 통합 1회 읽기 전용 호출; bare 프리플라이트는 "
                   "preflight 트리거 tie 우선 유지)"),
    },
    {
        "id": "safe-search-triage",
        "keywords": ["안전 검색", "safe search", "safe-search",
                     "codex_safe_search", "codex_triage", "triage cli",
                     "search triage", "트리아지", "vibe_test_sieve", "sieve",
                     "검색 트리아지", "슬라이스 검색",
                     "repo search", "code search", "코드 검색",
                     "bounded search", "guarded search", "slice file",
                     "파일 슬라이스", "sieve test"],
        "intent": "safe-search-triage",
        "skill": "demo1-safe-search-triage",
        "primary": ("python -B scripts/codex_triage_cli.py search "
                    "--pattern <re> --path <path>"),
        "fallbacks": [
            "python -B scripts/codex_triage_cli.py slice --file <f> --start 1 --end 40",
            "python -B scripts/codex_triage_cli.py ports who-owns <port>",
            "python -B scripts/codex_triage_cli.py sieve -- <cmd>",
            "python -B scripts/codex_safe_search.py",
        ],
        "check": ["scripts/codex_triage_cli.py",
                  "scripts/codex_safe_search.py",
                  "scripts/vibe_test_sieve.py"],
        "syntax": ("codex_triage_cli.py search|slice|sieve|ports|bat (rg·테스트·"
                   "포트·bat 4개 가드 도구 단일 래퍼 — 출력 상한·시크릿 차단·"
                   "타임아웃 강제)"),
    },
    {
        "id": "web-search",
        "keywords": ["web search", "web-search", "websearch", "웹 검색",
                     "internet search", "online search", "search the web",
                     "웹검색", "온라인 검색", "web query"],
        "intent": "web-search",
        "skill": None,
        "routeMode": "devin",
        "primary": 'python -B scripts/devin_search_plugin.py research --query "<public question>"',
        "fallbacks": [],
        "check": ["scripts/devin_search_plugin.py", "scripts/devin_search_research.py"],
        "syntax": ("공개 질문만 다시 써 전달. 독립 질문은 --query 반복, "
                   "최신 정보는 --recent. 미해결 항목은 fallbackTool 실행."),
    },
    {
        "id": "web-search-probe",
        "keywords": ["web probe", "web-search-probe", "web_search_probe",
                     "search probe", "exa search", "exa-code", "exa mcp",
                     "에러 지문", "지문 정제", "검색 플레이트", "probe plate"],
        "intent": "web-search-probe",
        "skill": None,
        "routeMode": "web-mcp",
        "primary": ("python -B scripts/web_search_probe_optimizer.py probe "
                    "\"<ask>\""),
        "fallbacks": [
            "python -B scripts/web_search_probe_optimizer.py fingerprint \"<ask>\"",
            "python -B scripts/search_decision_query.py decision --q \"<ask>\"",
        ],
        "check": ["scripts/web_search_probe_optimizer.py",
                  "scripts/search_decision_query.py"],
        "syntax": ("web_search_probe_optimizer.py probe|fingerprint \"<err>\" | "
                   "synthesize --results-file <f> | demo  (에러→지문→4대 Exa "
                   "플레이트 쿼리+3KB 골든 컨텍스트; 네트워크 호출 없음 — "
                   "Exa/web-search 실행은 호출자 MCP 도구)"),
    },
    {
        "id": "session-friction-audit",
        "keywords": ["세션 마찰", "마찰 분석", "session friction",
                     "codex_efficiency", "efficiency audit", "세션 효율",
                     "마찰 감사", "read stats", "codex_session_friction",
                     "codex_session_read_stats", "문서 읽기 통계",
                     "세션 읽기 통계", "friction audit"],
        "intent": "session-friction-audit",
        "skill": "demo1-session-friction-audit",
        "primary": ("python -B scripts/codex_efficiency_audit.py "
                    "--sessions-dir \"<project-session-dir>\" --isolate-repo-root "
                    "--days <N> --json"),
        "fallbacks": [
            "python -B scripts/codex_session_friction.py --days <N> --tool-summary --incremental --pretty",
            "python -B scripts/codex_session_read_stats.py --days <N> --top 15 --json",
        ],
        "check": ["scripts/codex_efficiency_audit.py",
                  "scripts/codex_session_friction.py",
                  "scripts/codex_session_read_stats.py"],
        "syntax": ("codex_efficiency_audit.py --sessions-dir <dir> --isolate-repo-root [--days N] [--json --out f] "
                   "(프로젝트 격리 1회 bounded 감사 — 반복 루프·폴링 금지, 집계 수치만 보고)"),
    },
    {
        "id": "git-readonly-safe",
        "keywords": ["안전 git", "git 조회", "codex_git_inspect",
                     "git readonly", "git read-only", "깃 조회",
                     "diff-names", "head-rev", "git 상태 조회",
                     "repo state", "읽기 전용 git", "변경 파일 목록"],
        "intent": "git-readonly-safe",
        "skill": "demo1-git-readonly-safe",
        "primary": "python -B scripts/codex_git_inspect.py head-rev",
        "fallbacks": [
            "python -B scripts/codex_git_inspect.py diff-names --untracked",
            "python -B scripts/codex_git_inspect.py diff-stat --base HEAD",
            "python -B scripts/codex_git_inspect.py file-hash <path>",
        ],
        "check": ["scripts/codex_git_inspect.py"],
        "syntax": ("codex_git_inspect.py head-rev|diff-names|diff-stat|"
                   "file-hash|changed-since (raw git status 대체 read-only "
                   "bounded 조회, --timeout 10s, exit 2/3 재시도 금지)"),
    },
]

ROUTER_FALLBACK = ("python -B scripts/demo1_vibe_skill_router.py resolve "
                   "\"<ask>\"")
SCAN_FALLBACK = ("python -B scripts/demo1_tool_placement_scan.py scan "
                 "\"<ask>\" --no-git --json")

# [WHY 2026-11-26] e05: ROUTER_FALLBACK/SCAN_FALLBACK 명령은 <ask> 템플릿 —
# 그대로 출력하면 '<ask>' 리터럴이 실행 명령처럼 보여 복붙 시 죽는다.
# pick() 이 실제 ask를 채워 내보낸다 (빈 ask면 문서화된 템플릿 유지).
def _resolve_ask_cmd(template: str, ask: str) -> str:
    """'<ask>' 플레이스홀더에 실제 ask 텍스트를 채운다.

    따옴표 래퍼 안에 들어가므로 ask 내부의 " 는 ' 로 강등하고 공백을 정규화
    한다 — 출력이 항상 실행 가능한 1줄 명령이 되게 한다.
    """
    if not isinstance(template, str) or "<ask>" not in template:
        return template
    safe = " ".join(str(ask or "").split()).replace('"', "'").strip()
    if not safe:
        return template
    safe = re.sub(r"[$\x60%&|<>;^!]", " ", safe)
    return template.replace("<ask>", safe[:160])


_PLACEHOLDER_RE = re.compile(r"<[a-zA-Z][\w.-]*>")
# --flag <placeholder> 또는 --flag "<placeholder>" 단위 — 에이전트 변형 명령이
# 플레이스홀더 인자를 통째로 버리는 것을 막기 위한 보존 단위.
_FLAG_PLACEHOLDER_RE = re.compile(
    r"(--?[A-Za-z][\w-]*)\s+(\"[^\"]*<[^\"]+>\"|<[A-Za-z][\w.-]*>)")


def _merge_agent_cmd(variant: str, original: str) -> str:
    """--for 에이전트 변형으로 교체할 때 원본의 플레이스홀더 인자를 보존한다.

    agent_tool_find 의 per-agent cmd 는 완전한 대체 명령이라 원본 primary 의
    --flag <ph> 인자가 사라진다 (예: mrbd agy 변형이 --label <topic> 손실).
    변형에 없는 <ph> 토큰을 (가능하면 --flag 컨텍스트와 함께) 뒤에 붙인다.
    """
    if not variant:
        return original or ""
    units = [m.group(0) for m in _FLAG_PLACEHOLDER_RE.finditer(original or "")]
    rest = _FLAG_PLACEHOLDER_RE.sub("\0", original or "")
    units += [m.group(0) for m in _PLACEHOLDER_RE.finditer(rest)]
    keep = [u for u in units
            if not any(p in variant for p in _PLACEHOLDER_RE.findall(u))]
    return (variant + " " + " ".join(keep)).strip() if keep else variant


# [WHY 2026-11-26] e05: pick 결과의 concise routeMode — codex_offload_advisor
# 의 기존 _COMMAND_RULES 분류를 그대로 재사용해 실행 경로를 6종으로 압축한다.
ROUTE_MODES = ("local-cli", "script", "devin", "browser", "web-mcp",
               "sol-verify")
_ROUTE_MODE_WEB_RE = re.compile(
    r"\bexa\b|web[_-]?search|web[_-]?fetch|\bmcp\b", re.IGNORECASE)
_ROUTE_MODE_DEVIN_RE = re.compile(r"devin", re.IGNORECASE)


def _route_mode(command, entry=None) -> str:
    """primaryCommand → routeMode (entry.routeMode 오버라이드 우선, fail-soft)."""
    override = (entry or {}).get("routeMode")
    if override in ROUTE_MODES:
        return override
    text = str(command or "")
    if _ROUTE_MODE_WEB_RE.search(text):
        return "web-mcp"
    try:
        from codex_offload_advisor import classify_command
        cls = classify_command(text) or {}
        cat, dec = cls.get("category") or "", cls.get("decision") or ""
    except Exception:
        cat, dec = "", ""
    if cat == "browser-evidence-run":
        return "browser"
    if cat == "delegation-call" or _ROUTE_MODE_DEVIN_RE.search(text):
        return "devin"
    if cat == "verify-judge":
        return "sol-verify"
    if cat == "delegable-script":
        return "script"
    if dec == "OFFLOAD_DEVIN":
        return "devin"
    return "local-cli"

CORE_TIER1_IDS = {
    "db-check", "channel-io", "devin-dispatch", "proc-inspect", "bat-run",
    "lease-scope", "memsync", "conditional-commit", "agy-devin-runner",
}
HIGH_FREQ_TIER2_IDS = {
    "recovery-status", "preflight", "db-inspect", "work-pipeline", "worker-registry",
    "coop-verify", "verify-live", "work-checkpoint", "mrbd-visual-gate",
    "bak-cleanup", "brief-check", "handoff-report", "tick-digest", "secret-guard",
}

# [WHY 2026-10-25] Instant recipes: the top-15 dot workflow intents map to the
# exact copy-paste 1-liner so Codex never burns tokens re-deriving flags after
# a compaction. Like pick(), recipes only recommend — executionStatus stays
# NOT_RUN; commands carry <placeholders> where caller context is required.
RECIPES = {
    "compile": {
        "aliases": ["build", "gradle", "gradlew", "compile-java"],
        "command": ".\\gradlew.bat compileJava",
        "why": "Java 소스 변경 후 라이브 검증 전 게이트 (Java 17 + Gradle)",
        "fallbacks": [".\\gradlew.bat compileTestJava"],
    },
    "deploy-18180": {
        "aliases": ["deploy", "restart-18180", "restart-meta",
                    "reload-18180", "meta-restart"],
        "command": CHAT_MAIN_RESTART_COMMAND,
        "why": "18180 반영과 재기동은 중앙 검증 사이클에서 처리",
        "fallbacks": [],
    },
    "smoke-focus": {
        "aliases": ["focus-smoke", "gemini-smoke", "nova-smoke",
                    "run-smoke-gemini"],
        "command": "Get-Content docs\\agents-rules\\DEMO1-NOVA-FOCUS.md",
        "why": ("Focus Gemini/Luna 라이브 절차 = DEMO1-NOVA-FOCUS.md + "
                "agent-prompts/nova-focus/ SSOT (demo1-nova-focus SKILL.md·"
                "run-smoke-gemini2.ps1 폐기)"),
        "fallbacks": ["python -B scripts/nova_focus_timeline_receipt.py --help"],
    },
    "smoke-chat": {
        "aliases": ["chat-smoke", "verify-chat", "chat-fast",
                    "chat-boundaries"],
        "command": ".\\Verify-Chat-Fast.bat",
        "why": "오프라인 chat-stream 경계 fast verify (node --test, 라이브 전송 아님)",
        "fallbacks": ["node --test src\\test\\js\\chat-stream-boundaries.test.cjs"],
    },
    "proc-inspect": {
        "aliases": ["who-owns", "port-check", "port-owner", "ports-listen", "proc-tree"],
        "command": "python -B scripts/agent_proc_inspect.py who-owns 18180",
        "why": "18180 등 포트 점유 프로세스 및 프로세스 트리 원샷 진단 (토큰 100토큰 압축, cp949 안전)",
        "fallbacks": [
            "python -B scripts/agent_proc_inspect.py ports --listen",
            "python -B scripts/agent_proc_inspect.py doctor",
            "python -B scripts/agent_proc_inspect.py tree",
        ],
    },
    # [WHY 2026-10-25] wave4 dispatch: bare `commit`은 conditional_local_git
    # 경로로 해소된다. git-commit의 "commit" alias보다 id 매치가 먼저 오도록
    # 이 항목을 git-commit 앞에 둔다 — git-commit은 자기 id와 나머지 alias를
    # 그대로 유지한다.
    "commit": {
        # [WHY 2026-10-25] wave9-recipes: selective/why 표현도 같은
        # conditional_local_git 1줄로 해소 — 신규 id 대신 alias 추가로
        # --recipe list 중복 행을 막는다.
        "aliases": ["conditional-commit", "cond-commit", "clg-commit",
                    "local-git-commit", "selective-commit", "why-commit",
                    "commit-paths"],
        "command": COMMIT_CMD,
        "why": ("UTF-8 no-BOM Reason/Verify/Constraint 메시지 파일 + staged "
                "스캔 통과 후 owned path만 1회 로컬 커밋 (push 금지)"),
        "fallbacks": ["python -B scripts/conditional_local_git.py status"],
    },
    "git-commit": {
        "aliases": ["commit", "local-commit", "vibe-commit", "git-ship"],
        "command": ("python -B scripts/agent_git_vibe_commit.py --repo . "
                    "--path <owned-path> --message-file <file>"),
        "why": "유일 로컬 커밋 경로 — owned path만 stage+scan+commit, push 금지",
        "fallbacks": ["python -B scripts/agent_git_vibe_commit.py --repo . "
                      "--path <p> --message-file <f> --dry-run"],
    },
    "db-query": {
        "aliases": ["db", "lmsdb", "db-check", "sql", "db-read", "query"],
        "command": "python -B scripts/db_agent.py preset counts",
        "why": "로컬 lmsdb 읽기 전용 (.env 불필요, SELECT only); 임의 SQL은 fallback",
        "fallbacks": ["python -B scripts/db_agent.py query \"SELECT ...\"",
                      "python -B scripts/db_agent.py preset nova-focus",
                      "python -B scripts/db_agent.py preset lens-settings"],
    },
    "journal-resume": {
        "aliases": ["resume", "journal", "work-journal",
                    "handoff-resume", "journal-list"],
        "command": "python -B scripts/work_journal.py list --active",
        "why": "재개 전 활성 저널 확인 — 태스크 상세는 status --task <id>",
        "fallbacks": ["python -B scripts/work_journal.py status --task <id>"],
    },
    "lease-scan": {
        "aliases": ["lease", "leases", "scope-lease", "who", "lease-who"],
        "command": "python -B scripts/agent_scope_lease.py who",
        "why": "편집 전 scope lease 현황 — claim에는 --agent/--task/--path 필요",
        "fallbacks": ["python -B scripts/agent_scope_lease.py check --path <p>"],
    },
    "mrbd-gate": {
        "aliases": ["mrbd", "visual-gate", "600x600", "mrbd-visual"],
        "command": "python -B scripts/mrbd_visual_gate.py --label <topic>",
        "why": "MRBD UI 변경 전·후 artifact — HIGH 남으면 DONE 아님",
        "fallbacks": ["python -B scripts/mrbd_visual_gate.py --patch <STAGED.patch>"],
    },
    "lens-gate": {
        "aliases": ["lens", "lens-visual", "lens-check", "lensvv",
                    "lens-render"],
        "command": "node tools\\lens_visual_check\\lens_visual_check.cjs",
        "why": "Meta 렌즈 600x600 실렌더 PNG+results.json — 없으면 최대 PARTIAL",
        "fallbacks": ["node tools\\lens_visual_check\\lens_visual_check.cjs --serve-source"],
    },
    "verify-cmd": {
        "aliases": ["verify", "verified-command", "rvc", "evidence-run",
                    "run-verified"],
        "command": ("python -B scripts/run_verified_command.py --output "
                    "var/verified/<label> -- <command>"),
        "why": "검증 명령 1개 + 신선 JUnit 증거 보존 — exit code 그대로 통과",
        "fallbacks": ["python -B scripts/run_verified_command.py status "
                      "--output var/verified/<label>",
                      "python -B scripts/run_verified_command.py reference --output var/verified/<label> "
                      "--evidence-context <current-inputs.json> --receipt-sha256 <original-sha256>"],
    },
    "brief-check": {
        "aliases": ["brief", "brief-lint", "lint-brief", "devin-lint",
                    "brief-linter"],
        "command": "python -B scripts/devin_brief_lint.py <brief-file>",
        "why": "PASTE 지시서 넣기 전 SWE-2 적합 lint",
    },
    "parallel-preflight": {
        "aliases": ["preflight", "parallel", "lane-preflight", "lanes",
                    "parallel-lanes"],
        "command": ("python -B scripts/codex_parallel_preflight.py --root . "
                    "--goal-key <KEY> --lane <lane> --scope <paths> "
                    "--agent <id> --json"),
        "why": "병렬 레인 중복·점유·쿼터 1회 판독 — --strict는 위반 시 exit 7",
        "fallbacks": [],
    },
    "oauth-sync": {
        "aliases": ["oauth", "oauth-status", "sync-models",
                    "chatgpt-oauth", "oauth-models"],
        "command": "python -B scripts/chatgpt_oauth_flow.py sync-models",
        "why": "OAuth 우선 모델 목록 동기화 — 토큰 상태는 status",
        "fallbacks": ["python -B scripts/chatgpt_oauth_flow.py status",
                      "python -B scripts/chatgpt_oauth_flow.py refresh"],
    },
    "channel-tail": {
        "aliases": ["channel", "tail", "chan", "chan-tail", "grok-dot",
                    "channel-read"],
        "command": "python " + CHAN + " tail",
        "why": "GROK_DOT 채널 꼬리만 — 통독 금지, 채널 줄 300자",
        "fallbacks": ["python " + CHAN + " append --from dot --to grok "
                      "--kind ACK|ASK|DONE|INFO --item \"<300자>\""],
    },
    "crosscheck": {
        "aliases": ["verify-report", "report-check", "cross-check",
                    "report-crosscheck", "claim-check"],
        "command": "python " + CROSSCHECK + " --root .",
        "why": ("에이전트 REPORT의 file:line 주장 vs 실제 소스 read-only "
                "대조 — 옵션은 --help 먼저 확인"),
        "fallbacks": ["python " + CROSSCHECK + " --hours 24",
                      "python " + CROSSCHECK + " --channel"],
    },
    # [WHY 2026-10-25] wave9-recipes: friction kit 회귀·warmup 계획 조회도
    # --recipe 1줄로 고정 — 압축 후 플래그 재파생 금지. 추천 전용, 실행 아님.
    "friction-test": {
        "aliases": ["friction", "friction-kit", "fk-test", "fk",
                    "friction-kit-tests"],
        "command": ("python -B -m unittest "
                    "scripts.friction_kit.test_friction"),
        "why": "friction kit 회귀 스위트 — dot 지시서·큐 도구 계약 고정",
        "fallbacks": ["python -B -m unittest discover -s "
                      "scripts\\friction_kit -p \"test_*.py\""],
    },
    "warmup-plan": {
        "aliases": ["warmup", "completion-audit-warmup", "audit-warmup",
                    "completion-audit", "warmup-lookup"],
        "command": ("$p='data\\agent-handoff\\devin-wave10-completion-"
                    "audit-warmup-plan-261025\\WARMUP_PLAN.md'; "
                    "if (Test-Path $p) { Get-Content $p } else { "
                    "Get-ChildItem data\\agent-handoff -Directory "
                    "-Filter '*warmup*' | Select-Object -ExpandProperty "
                    "Name }"),
        "why": ("completion-audit warm-up 계획 조회 — wave10 슬롯 산출물 "
                "경로; 미착륙 시 warmup 후보 폴더 목록으로 대체"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter '*completion-audit*'"],
    },
    # [WHY 2026-10-25] wave12 dot-tool-pick-wave11-recipes: wave11이 확정한
    # fast-lane 테스트 명령 4개 + stale-assert triage 핸드오프 경로를 1줄
    # 레시피로 고정 — 압축 후 러너를 재파생하지 않게 한다. selective-commit
    # 1줄(Reason/Verify/Constraint 메시지)은 기존 `commit` 레시피가 이미
    # 커버하므로 신규 id를 만들지 않는다. 추천 전용, 실행 아님.
    "test-clg": {
        "aliases": ["clg-test", "clg", "conditional-local-git-test",
                    "test-conditional-local-git"],
        "command": ("python -B -m pytest "
                    "scripts/test_conditional_local_git.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave11 fast lane — 40 tests/25 subtests ~42s "
                "(setUpClass template + copytree fixture)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_conditional_local_git"],
    },
    "test-git-vibe": {
        "aliases": ["git-vibe-test", "vibe-commit-test",
                    "test-agent-git-vibe-commit", "git-vibe"],
        "command": ("python -B -m pytest "
                    "scripts/test_agent_git_vibe_commit.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave11 fast lane — 24 tests/7 subtests ~44s "
                "(class-template + copytree)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_agent_git_vibe_commit"],
    },
    "test-lease-autoflow": {
        "aliases": ["lease-autoflow-test", "lease-conflict-test",
                    "test-lease-conflict-autoflow", "lease-autoflow"],
        "command": ("python -B -m unittest "
                    "scripts.test_lease_conflict_autoflow"),
        "why": ("wave11 in-proc lane — 40 tests (run_tool in-proc "
                "conversion, serial)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_lease_conflict_autoflow -v"],
    },
    "test-scope-lease": {
        "aliases": ["scope-lease-test", "agent-scope-lease-test",
                    "test-agent-scope-lease"],
        "command": "python -B scripts/test_agent_scope_lease.py",
        "why": ("wave11 direct-run lane — 28 tests (1 skip expected; "
                "unittest.main() guard)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_agent_scope_lease"],
    },
    "stale-assert-triage": {
        "aliases": ["stale-assert", "assert-triage", "wave11-triage",
                    "stale-tests", "stale-test-triage"],
        "command": ("Get-Content data\\agent-handoff\\devin-wave11-stale-"
                    "assert-triage-261025\\FOR_GROK.md"),
        "why": ("8-target stale-assert verdict map (TEST-STALE / "
                "SOURCE-DRIFT / DECISION-NEEDED) — dot 판정 대기 항목 포함"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave11-"
                      "stale-assert-triage-261025\\REPORT.md"],
    },
    # [WHY 2026-10-25] wave13 dot-tool-pick-wave12-recipes: wave12/13이
    # 확정한 verify one-liner 3개(git-ship-release-main·scoped-blocker·
    # git-ship pytest 레인)와 wave12 FOR_GROK 결정 경로 나열을 1줄 레시피로
    # 고정 — 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "test-git-ship-release-main": {
        "aliases": ["git-ship-release-main-test", "release-main-test",
                    "test-git-ship-release", "git-ship-rm-test"],
        "command": ("python -B -m pytest "
                    "scripts/test_git_ship_release_main.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave12/13 verify lane — git_ship release-main 템플릿 "
                "회귀 pytest"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_git_ship_release_main"],
    },
    "test-scoped-blocker": {
        "aliases": ["scoped-blocker-test", "test-scoped-blocker-recovery",
                    "scoped-blocker-recovery-test", "blocker-recovery-test"],
        "command": ("python -B -m pytest "
                    "scripts/test_scoped_blocker_recovery.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave12/13 verify lane — scoped-blocker-recovery 회귀 "
                "pytest"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_scoped_blocker_recovery"],
    },
    "test-git-ship": {
        "aliases": ["git-ship-test", "git-ship-pytest", "ship-test",
                    "test-git-ship-pytest"],
        "command": ("python -B -m pytest "
                    "scripts/test_git_ship.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave12/13 verify lane — git_ship 회귀 pytest "
                "(commit 라우팅은 기존 git-commit 레시피)"),
        "fallbacks": ["python -B -m unittest scripts.test_git_ship"],
    },
    "wave12-decisions": {
        "aliases": ["wave12-for-grok", "wave12-decision-paths",
                    "for-grok-wave12", "wave12-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave12-*-261025\\"
                    "FOR_GROK.md | Select-Object -ExpandProperty "
                    "FullName"),
        "why": ("wave12 슬롯의 FOR_GROK.md 결정 대기 경로 일괄 나열 — "
                "판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave12-*-261025'"],
    },
    # [WHY 2026-10-25] wave14 dot-tool-pick-wave13-recipes: wave13이 확정한
    # verify one-liner 2개(rag-quant·harmony-evidence pytest 레인), wave13
    # FOR_GROK 결정 경로 나열, conditional_local_git 커밋 메시지 계약을 1줄
    # 레시피로 고정 — 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행
    # 아님. git-commit-message-template은 commit 레시피와 같은 COMMIT_CMD를
    # 쓰되 why에 거절 reason 코드를 싣는다(계약 문맥용 id).
    "test-rag-quant": {
        "aliases": ["rag-quant-test", "rag-quant",
                    "test-dynamic-rag-quant-audit",
                    "test-source-health-scorecard", "source-health-test"],
        "command": ("python -B -m pytest "
                    "scripts/test_dynamic_rag_quant_audit.py "
                    "scripts/test_source_health_scorecard.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave13 verify lane — dynamic RAG quant audit + source "
                "health scorecard 회귀 pytest (잔여7 진단 근거)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_dynamic_rag_quant_audit"],
    },
    "test-harmony-evidence": {
        "aliases": ["harmony-evidence-test", "harmony-test",
                    "test-harmony-evidence-contract",
                    "harmony-contract-test"],
        "command": ("python -B -m pytest "
                    "scripts/test_harmony_evidence_contract.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave13 verify lane — harmony evidence contract 회귀 "
                "pytest (report verdict 분리 계약)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_harmony_evidence_contract"],
    },
    "test-harmony-completion": {
        "aliases": ["harmony-launcher-test", "harmony-receipt-test"],
        "command": ("python -B -m unittest scripts.test_uaw_devin_harmony_orchestrator "
                    "scripts.test_harmony_completion_receipt"),
        "why": "Harmony 브리프 접수, 실행 세대 바인딩, GREEN 영수증, 결과 출력 회귀",
    },
    "wave13-decisions": {
        "aliases": ["wave13-for-grok", "wave13-decision-paths",
                    "for-grok-wave13", "wave13-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave13-*-261025\\"
                    "FOR_GROK.md | Select-Object -ExpandProperty "
                    "FullName"),
        "why": ("wave13 슬롯의 FOR_GROK.md 결정 대기 경로 일괄 나열 — "
                "판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave13-*-261025'"],
    },
    "git-commit-message-template": {
        "aliases": ["commit-message-template", "commit-msg-template",
                    "commit-template", "clg-message-template",
                    "reason-verify-constraint"],
        "command": COMMIT_CMD,
        "why": ("conditional_local_git commit 메시지 계약 — 메시지 파일에 "
                "Reason:/Verify:/Constraint: 섹션이 없으면 exit 2 "
                "reason=message-missing-reason-verify-constraint로 거절 "
                "(hint=message_hint); UTF-8 no-BOM + --message-file + "
                "--path 반복 + --preserve-foreign-staged"),
        "fallbacks": ["python -B scripts/conditional_local_git.py "
                      "preflight --files <p>",
                      "python -B scripts/conditional_local_git.py status"],
    },
    # [WHY 2026-10-25] wave15 dot-tool-pick-wave14-recipes: wave14 잔여7
    # 진단이 확정한 fixture 복원 라인(rescue verification 세트 robocopy/
    # Copy-Item), wave13+wave14 FOR_GROK 결정 경로 나열, concurrent-source-
    # edit pytest 레인을 1줄 레시피로 고정 — 압축 후 러너를 재파생하지 않게
    # 한다. 추천 전용, 실행 아님. 복원 명령은 그대로 출력하되 robocopy가
    # 쓰기를 하므로 실행 책임은 호출자에게 있다.
    "restore-rag-quant-fixtures": {
        "aliases": ["rag-quant-restore", "restore-verification",
                    "rag-quant-fixtures", "restore-rag-quant",
                    "verification-restore"],
        "command": ("$R='C:\\AbandonWare\\_rescue\\cleanup-old-artifacts-"
                    "apply-9eec93c2\\verification'; robocopy "
                    "\"$R\\structural-repair-waves\" "
                    "\"verification\\structural-repair-waves\" /E; "
                    "Copy-Item "
                    "\"$R\\structural-repair-closure-journal.jsonl\" "
                    "\"verification\\\"; Copy-Item "
                    "\"$R\\structural-design-debt-ledger.jsonl\" "
                    "\"verification\\\"; Copy-Item "
                    "\"$R\\dynamic-rag-quant-audit-metrics.json\" "
                    "\"verification\\\"; Copy-Item "
                    "\"$R\\structural-design-baseline.json\" "
                    "\"verification\\\""),
        "why": ("wave14 잔여7 진단 Step1 — rescue 검증 세트 복원으로 "
                "7F->4F 예상(나머지 4는 v1 postimage drift 결정 필요); 근거 "
                "data/agent-handoff/devin-wave14-rag-quant-residual7-diag-"
                "261025/FOR_GROK.md"),
        "fallbacks": ["python -B -m pytest "
                      "scripts/test_dynamic_rag_quant_audit.py "
                      "scripts/test_source_health_scorecard.py "
                      "-q -p no:cacheprovider"],
    },
    "wave14-decisions": {
        "aliases": ["wave14-for-grok", "wave14-decision-paths",
                    "for-grok-wave14", "wave14-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave13-contract-runspace-"
                    "candidate-261025\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave14-*-261025\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave13 contract-runspace 후보 + wave14 슬롯의 FOR_GROK.md "
                "중 존재하는 경로만 나열 — 판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave14-*-261025'"],
    },
    "test-concurrent-source-edit": {
        "aliases": ["concurrent-source-edit-test",
                    "test-concurrent-edit", "concurrent-edit-test"],
        "command": ("python -B -m pytest "
                    "scripts/test_concurrent_source_edit.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave14 verify lane — concurrent source edit 회귀 "
                "pytest"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_concurrent_source_edit"],
    },
    # [WHY 2026-10-25] wave16 dot-tool-pick-wave15-recipes: wave15 슬롯의
    # FOR_GROK 결정 경로 나열, rag-quant drift republish plan 포인터
    # (FOR_GROK 경로 + 그 안의 verify 라인), wave15 slow-tests Part A
    # contract-runspace apply-check verify 라인을 1줄 레시피로 고정 —
    # 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave15-decisions": {
        "aliases": ["wave15-for-grok", "wave15-decision-paths",
                    "for-grok-wave15", "wave15-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave15-*-261025\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave15 슬롯의 FOR_GROK.md 결정 대기 경로 중 존재하는 "
                "것만 나열 — 판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave15-*-261025'"],
    },
    "rag-quant-republish-plan": {
        "aliases": ["rag-quant-republish", "republish-plan",
                    "rag-quant-plan", "wave15-rag-quant-plan",
                    "rag-drift-republish"],
        "command": ("$p='data\\agent-handoff\\devin-wave15-rag-quant-"
                    "drift-reconcile-plan-261025\\FOR_GROK.md'; "
                    "if (Test-Path $p) { (Resolve-Path $p).Path } "
                    "else { 'MISSING ' + $p }; "
                    "'.\\gradlew.bat dynamicRagQuantAudit "
                    "sourceHealthScorecard; python -B -m pytest "
                    "scripts/test_dynamic_rag_quant_audit.py "
                    "scripts/test_source_health_scorecard.py -q'"),
        "why": ("wave15 rag-quant drift republish plan — FOR_GROK 경로"
                "(존재 시 절대경로, 없으면 MISSING 표시) + 그 안의 "
                "republish verify 라인(4F->0F 기대)을 함께 출력"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave15-"
                      "rag-quant-drift-reconcile-plan-261025\\"
                      "FOR_GROK.md"],
    },
    "contract-runspace-apply-check": {
        "aliases": ["contract-runspace", "runspace-apply-check",
                    "contract-runspace-check", "slow-tests-part-a",
                    "wave15-apply-check"],
        "command": ("python -B -m pytest "
                    "scripts/test_concurrent_source_edit.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave15 slow-tests Part A (Invoke-Guard -> in-proc "
                "runspace) 적용 후 verify — expected 6 passed, "
                "wall < ~25s (baseline 56.99s)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_concurrent_source_edit"],
    },
    # [WHY 2026-10-25] wave17 dot-tool-pick-wave16-recipes: wave16 슬롯의
    # FOR_GROK 결정 경로 나열, change-plane speed 후보 apply+verify 라인
    # (product agent_change_plane.py 를 건드리므로 적용 여부는 dot 결정),
    # git-ship-easy unittest 회귀 레인(579a87f8 착륙분)을 1줄 레시피로
    # 고정 — 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave16-decisions": {
        "aliases": ["wave16-for-grok", "wave16-decision-paths",
                    "for-grok-wave16", "wave16-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave16-*-261025\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave16 슬롯의 FOR_GROK.md 결정 대기 경로 중 존재하는 "
                "것만 나열 — 판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave16-*-261025'"],
    },
    "change-plane-speed-apply-check": {
        "aliases": ["change-plane-speed", "change-plane-apply-check",
                    "wave16-change-plane", "change-plane-candidate",
                    "apply-change-plane-speed"],
        "command": ("git apply "
                    "data/agent-handoff/devin-wave16-change-plane-"
                    "speed-candidate-261025/candidate.diff; "
                    "python -B scripts/test_agent_change_plane.py"),
        "why": ("wave16 change-plane speed 후보 적용+검증 — expected "
                "13 tests OK, wall ~50-55s (baseline 79.9s); product "
                "agent_change_plane.py 를 건드리므로 적용 여부는 dot "
                "결정"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave16-"
                      "change-plane-speed-candidate-261025\\FOR_GROK.md"],
    },
    "test-git-ship-easy": {
        "aliases": ["git-ship-easy-test", "test-git-ship-easy-unittest",
                    "ship-easy-test", "git-ship-easy"],
        "command": ("python -B -m unittest "
                    "scripts.test_git_ship_easy"),
        "why": ("wave16 git-ship-easy speed 후보 착륙분 회귀 레인 — "
                "expected Ran 56 tests OK ~66s (committed 579a87f8)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_git_ship_easy -v"],
    },
    # [WHY 2026-10-25] wave18 dot-tool-pick-wave17-recipes: wave17 슬롯의
    # FOR_GROK 결정 경로 나열, git-ship-easy spawn-cache 후보
    # apply-check+apply+verify 라인(product git_ship_easy.py 를 건드리므로
    # 적용 여부는 dot 결정), canonical candidate.diff 생성 레시피 포인터
    # (FOR_GROK 경로 + git apply --check 게이트)를 1줄 레시피로 고정 —
    # 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave17-decisions": {
        "aliases": ["wave17-for-grok", "wave17-decision-paths",
                    "for-grok-wave17", "wave17-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave17-*-261025\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave17 슬롯의 FOR_GROK.md 결정 대기 경로 중 존재하는 "
                "것만 나열 — 판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave17-*-261025'"],
    },
    "git-ship-easy-spawn-cache-apply-check": {
        "aliases": ["git-ship-easy-spawn-cache", "spawn-cache-apply-check",
                    "wave17-git-ship-easy", "git-ship-easy-apply",
                    "apply-spawn-cache"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave17-git-ship-easy-"
                    "product-spawn-diag-261025/candidate.diff; "
                    "if ($LASTEXITCODE -eq 0) { git apply "
                    "data/agent-handoff/devin-wave17-git-ship-easy-"
                    "product-spawn-diag-261025/candidate.diff; "
                    "python -B -m unittest scripts.test_git_ship_easy }"),
        "why": ("wave17 git-ship-easy spawn-cache 후보(_inv_cached, "
                "1126->1017 spawns -9.7%) apply-check+적용+검증 — "
                "expected Ran 56 tests OK ~65-80s; product "
                "git_ship_easy.py 를 건드리므로 적용 여부는 dot 결정"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave17-"
                      "git-ship-easy-product-spawn-diag-261025\\"
                      "FOR_GROK.md"],
    },
    "candidate-diff-recipe": {
        "aliases": ["candidate-diff", "diff-recipe", "candidate-diff-howto",
                    "apply-hygiene", "diff-generation-recipe"],
        "command": ("$p='data\\agent-handoff\\devin-wave17-candidate-diff-"
                    "apply-hygiene-261025\\FOR_GROK.md'; "
                    "if (Test-Path $p) { (Resolve-Path $p).Path } "
                    "else { 'MISSING ' + $p }; "
                    "'git apply --check <candidate.diff>  # repo root, "
                    "exit 0 mandatory before REPORT'"),
        "why": ("canonical candidate.diff 생성 레시피 포인터 — a/ b/ "
                "fixture + git diff --no-index --no-prefix, LF 고정, "
                "PS > 리다이렉트 금지(UTF-16); git apply --check exit 0 "
                "게이트 없이 REPORT 금지 (wave17 apply-hygiene 확정)"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave17-"
                      "candidate-diff-apply-hygiene-261025\\FOR_GROK.md"],
    },
    # [WHY 2026-10-26] wave19 dot-tool-pick-wave18-recipes: wave18 슬롯의
    # FOR_GROK 결정 경로 나열, 재생성 wave13 contract-runspace 후보
    # apply-check+apply+verify 라인(product contract ps1 을 건드리므로
    # 적용 여부는 dot 결정 — wave15 Part A 후보는 절대 아님: 동일
    # Invoke-Guard 함수를 재작성하므로 최대 1개만 적용 가능, PS 5.1 바인딩
    # 실패 확인됨), wave18 suite-speed 착륙분(committed d5760da9) unittest
    # 회귀 레인 2개를 1줄 레시피로 고정 — 압축 후 러너를 재파생하지 않게
    # 한다. 추천 전용, 실행 아님.
    "wave18-decisions": {
        "aliases": ["wave18-for-grok", "wave18-decision-paths",
                    "for-grok-wave18", "wave18-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave18-*-261025\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave18 슬롯의 FOR_GROK.md 결정 대기 경로 중 존재하는 "
                "것만 나열 — 판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave18-*-261025'"],
    },
    "contract-runspace-regen-apply-check": {
        "aliases": ["contract-runspace-regen", "runspace-regen",
                    "wave18-regen-apply", "wave18-runspace",
                    "regen-broken-candidates"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave18-regen-broken-"
                    "candidates-261025/wave13-contract-runspace."
                    "candidate.diff; "
                    "if ($LASTEXITCODE -eq 0) { git apply "
                    "data/agent-handoff/devin-wave18-regen-broken-"
                    "candidates-261025/wave13-contract-runspace."
                    "candidate.diff; "
                    "python -B -m pytest "
                    "scripts/test_concurrent_source_edit.py "
                    "-q -p no:cacheprovider }"),
        "why": ("wave18 regen wave13-contract-runspace 후보 "
                "apply-check+apply+verify — expected 6 passed "
                "(sandbox 28.24s); product contract ps1 을 건드리므로 "
                "적용 여부는 dot 결정 — NEVER wave15 Part A 후보: "
                "동일 Invoke-Guard 재작성이라 최대 1개만 적용 가능, "
                "Part A 는 PS 5.1 바인딩 실패 확인됨"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave18-"
                      "regen-broken-candidates-261025\\FOR_GROK.md"],
    },
    "suite-speed-wave18": {
        "aliases": ["suite-speed", "wave18-suite-speed",
                    "awx-runtime-toolkit-test", "scope-lease-speed",
                    "test-awx-runtime-toolkit"],
        "command": ("python -B -m unittest "
                    "scripts.test_awx_runtime_toolkit; "
                    "python -B -m unittest "
                    "scripts.test_agent_scope_lease"),
        "why": ("wave18 suite-speed 후보 착륙분 회귀 레인 (committed "
                "d5760da9) — expected Ran 27 tests OK ~43s + "
                "Ran 28 tests OK (skipped=1) ~72s"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_awx_runtime_toolkit -v",
                      "python -B -m unittest "
                      "scripts.test_agent_scope_lease -v"],
    },
    # [WHY 2026-10-26] wave20 dot-tool-pick-wave19-recipes: wave19 슬롯의
    # FOR_GROK 결정 경로 나열, wave19 contract-runspace combined 후보
    # apply-check+apply+verify 라인(product contract ps1 + quant test 를
    # 건드리므로 적용 여부는 dot 결정 — wave15 Part A 후보는 절대 아님:
    # 동일 Invoke-Guard 재작성, PS 5.1 바인딩 실패 확인됨), wave19
    # slow-tests 리맵 next_top5_speed_targets 포인터(committed f7bf0259
    # persistent pwsh host, scope_lease 74->33s)를 1줄 레시피로 고정 —
    # 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave19-decisions": {
        "aliases": ["wave19-for-grok", "wave19-decision-paths",
                    "for-grok-wave19", "wave19-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave19-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave19 슬롯의 FOR_GROK.md 결정 대기 경로 중 존재하는 "
                "것만 나열 — 판정 필요 항목 재탐색 없이 한 줄로"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave19-*-261026'"],
    },
    "contract-runspace-combined-apply-check": {
        "aliases": ["contract-runspace-combined", "runspace-combined",
                    "wave19-runspace", "wave19-apply-check",
                    "combined-candidate-apply"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave19-contract-runspace-"
                    "combined-candidate-261026/candidate.diff; "
                    "if ($LASTEXITCODE -eq 0) { git apply "
                    "data/agent-handoff/devin-wave19-contract-runspace-"
                    "combined-candidate-261026/candidate.diff; "
                    "python -B -m pytest "
                    "scripts/test_concurrent_source_edit.py "
                    "-q -p no:cacheprovider; "
                    "python -B -m pytest "
                    "scripts/test_dynamic_rag_quant_audit.py "
                    "-q -p no:cacheprovider }"),
        "why": ("wave19 combined 후보(wave13 runspace Invoke-Guard + "
                "wave15 Part B cache) apply-check+apply+verify — "
                "expected concurrent_source_edit 6 passed (sandbox "
                "63.84->26.87s), dynamic_rag_quant_audit "
                "4F+121P+201sub verdict neutral (4F 는 pre-existing "
                "fixture drift); product contract ps1 + test file 을 "
                "건드리므로 적용 여부는 dot 결정 — NEVER wave15 "
                "Part A: 동일 Invoke-Guard 재작성이라 최대 1개만 "
                "적용 가능, PS 5.1 바인딩 실패 확인됨"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave19-"
                      "contract-runspace-combined-candidate-261026\\"
                      "FOR_GROK.md"],
    },
    "slow-tests-w19-top5": {
        "aliases": ["slow-tests-w19", "w19-top5", "slow-tests-top5",
                    "next-top5-speed-targets", "speed-targets-w19"],
        "command": ("$p='data\\agent-handoff\\devin-wave19-slow-tests-"
                    "remap-w19-261026\\SLOW_TESTS_W19.json'; "
                    "if (Test-Path $p) { (Resolve-Path $p).Path } "
                    "else { 'MISSING ' + $p }; "
                    "'next_top5_speed_targets: rank1 "
                    "test_awx_mcp_toolbox >=180s(TIMEOUT cap), rank2 "
                    "test_script_standards 147.9s, rank3 "
                    "test_agent_scope_lease 94.5s, rank4 "
                    "test_agent_change_plane 92.4s, rank5 "
                    "test_scoped_blocker_recovery 89.8s'"),
        "why": ("wave19 slow-tests full-sweep 리맵(381py+34ps1, "
                "521s wall)의 next_top5_speed_targets 포인터 — "
                "wave18/19 suite-speed 착륙 효과 확인됨(committed "
                "f7bf0259 persistent pwsh host, scope_lease "
                "74->33s); rank1-5 요약은 command 라인 출력 참조"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave19-"
                      "slow-tests-remap-w19-261026\\FOR_GROK.md"],
    },
    # [WHY 2026-10-26] wave21 dot-tool-pick-wave20-recipes: wave20 슬롯의
    # FOR_GROK 결정 경로 나열(열린 dot 결정 = script_standards speed 후보 +
    # mcp_toolbox subprocess.run memoizer 후보), wave20 scoped-blocker
    # persistent pwsh host 착륙분 회귀 레인(committed 65a27075,
    # 78.7->44.6s), wave20 mcp-toolbox memoizer 후보 apply-check+apply+
    # verify 라인(test-only diff지만 적용 여부는 dot 결정)을 1줄 레시피로
    # 고정 — 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave20-decisions": {
        "aliases": ["wave20-for-grok", "wave20-decision-paths",
                    "for-grok-wave20", "wave20-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave20-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave20 슬롯의 FOR_GROK.md 결정 대기 경로 중 존재하는 "
                "것만 나열 — 열린 dot 결정 = script_standards speed 후보 "
                "+ mcp_toolbox subprocess.run memoizer 후보"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave20-*-261026'"],
    },
    "scoped-blocker-verify": {
        "aliases": ["scoped-blocker-pwsh-verify", "verify-scoped-blocker",
                    "wave20-scoped-blocker", "pwsh-host-verify",
                    "scoped-blocker-landed"],
        "command": "python -B scripts/test_scoped_blocker_recovery.py",
        "why": ("wave20 scoped-blocker persistent pwsh host 착륙분 회귀 "
                "레인 (committed 65a27075, 78.7->44.6s, powershell "
                "spawns 114->47) — expected Ran 47 tests OK ~45-55s"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_scoped_blocker_recovery"],
    },
    "mcp-toolbox-cache-apply-check": {
        "aliases": ["mcp-toolbox-cache", "mcp-toolbox-apply-check",
                    "wave20-mcp-toolbox", "memoizer-apply-check",
                    "mcp-toolbox-speed-diag"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave20-mcp-toolbox-"
                    "speed-diag-261026/candidate.diff; "
                    "if ($LASTEXITCODE -eq 0) { git apply "
                    "data/agent-handoff/devin-wave20-mcp-toolbox-"
                    "speed-diag-261026/candidate.diff; "
                    "python -B -m pytest "
                    "scripts/test_awx_mcp_toolbox.py "
                    "-q -p no:cacheprovider }"),
        "why": ("wave20 mcp_toolbox subprocess.run memoizer 후보 "
                "apply-check+apply+verify — expected same 250 tests, "
                "same 10 pre-existing failures, wall ~300-350s "
                "(baseline 624.1s, saving ~290s); test-only diff지만 "
                "적용 여부는 dot 결정"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave20-"
                      "mcp-toolbox-speed-diag-261026\\FOR_GROK.md"],
    },
    # [WHY 2026-10-26] wave22 dot-tool-pick-wave21-recipes: wave21 슬롯의
    # FOR_GROK 결정 경로 나열(열린 dot 결정 = mcp_toolbox memoizer 후보 +
    # 10fail-triage 의 silent-catch 회귀 2건), scoped-blocker borrowers
    # 착륙분 verify 레인(committed 0f65959c, 65a27075 borrow 회귀 수정),
    # lease-autoflow persistent pwsh host 착륙분 verify 레인(committed
    # ecb26fe8, 58.8->16.9s)을 1줄 레시피로 고정 — 압축 후 러너를
    # 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave21-decisions": {
        "aliases": ["wave21-for-grok", "wave21-decision-paths",
                    "for-grok-wave21", "wave21-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave21-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave21 슬롯의 FOR_GROK.md 결정 대기 경로 중 존재하는 "
                "것만 나열 — 열린 dot 결정 = devin-wave20-mcp-toolbox-"
                "speed-diag-261026 의 mcp_toolbox memoizer 후보 + "
                "devin-wave21-mcp-toolbox-10fail-triage-261026 의 "
                "silent-catch 회귀 2건"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave21-*-261026'"],
    },
    "scoped-blocker-borrowers-verify": {
        "aliases": ["scoped-blocker-borrowers", "borrowers-verify",
                    "wave21-scoped-blocker", "scoped-blocker-borrow-fix",
                    "borrow-regression-verify"],
        "command": ("python -B -m pytest "
                    "scripts/test_concurrent_source_edit.py "
                    "scripts/test_source_lease_lifecycle.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave21 scoped-blocker borrowers 착륙분 회귀 레인 "
                "(committed 0f65959c — 65a27075 의 _drain_ps/"
                "_stop_ps_host 미복사 borrow 회귀 수정) — expected "
                "19 passed + 2 skipped"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_concurrent_source_edit",
                      "python -B -m unittest "
                      "scripts.test_source_lease_lifecycle"],
    },
    "lease-autoflow-verify": {
        "aliases": ["lease-autoflow-speed", "wave21-lease-autoflow",
                    "verify-lease-autoflow", "lease-autoflow-pwsh",
                    "autoflow-verify"],
        "command": "python -B scripts/test_lease_conflict_autoflow.py",
        "why": ("wave21 lease-autoflow persistent pwsh host 착륙분 회귀 "
                "레인 (committed ecb26fe8, 58.8->16.9s) — expected "
                "Ran 40 tests OK"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_lease_conflict_autoflow"],
    },
    # [WHY 2026-10-26] wave23 dot-tool-pick-wave22-recipes: wave22 착륙
    # 커밋 2개의 verify 레인(e123c3f2 test_awx_device_work_boundaries
    # borrower fix, c1ec9f92 scoped-blocker suite-shared env-keyed pwsh
    # host pool), 여전히 열린 dot 결정 목록(wave22 슬롯 FOR_GROK glob +
    # 미해결 wave20 mcp_toolbox memoizer 후보와 wave21 silent-catch 2건),
    # 착륙 예정인 wave23 borrow-helper guard 레인 포인터를 1줄 레시피로
    # 고정 — 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave22-decisions": {
        "aliases": ["wave22-for-grok", "wave22-decision-paths",
                    "for-grok-wave22", "wave22-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave20-mcp-toolbox-"
                    "speed-diag-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave21-mcp-toolbox-"
                    "10fail-triage-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave22-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave22 슬롯의 FOR_GROK.md + 여전히 열린 dot 결정 "
                "경로 중 존재하는 것만 나열 — 열린 dot 결정 = "
                "devin-wave20-mcp-toolbox-speed-diag-261026 의 "
                "mcp_toolbox memoizer 후보 + devin-wave21-mcp-toolbox-"
                "10fail-triage-261026 의 silent-catch 회귀 2건 "
                "(wave22 borrower fix e123c3f2·shared pool c1ec9f92 는 "
                "착륙 완료)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave22-*-261026'"],
    },
    "device-boundaries-verify": {
        "aliases": ["awx-device-boundaries", "device-work-boundaries-test",
                    "wave22-device-boundaries", "borrower-fix-verify",
                    "test-awx-device-work-boundaries"],
        "command": "python -B scripts/test_awx_device_work_boundaries.py",
        "why": ("wave22 borrower fix 착륙분 회귀 레인 (committed "
                "e123c3f2 — ExistingSourceGuardTest 에 _drain_ps/"
                "_stop_ps_host borrow 추가, 0f65959c 와 같은 패턴) — "
                "expected Ran 15 tests, errors=0"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_awx_device_work_boundaries"],
    },
    "scoped-blocker-shared-host-verify": {
        "aliases": ["shared-host-verify", "scoped-blocker-pool-verify",
                    "wave22-scoped-blocker", "scoped-blocker-shared-pool",
                    "pwsh-pool-verify"],
        "command": "python -B scripts/test_scoped_blocker_recovery.py",
        "why": ("wave22 scoped-blocker suite-shared env-keyed pwsh host "
                "pool 착륙분 회귀 레인 (committed c1ec9f92, "
                "50.2->20.1s -60%, host spawns ~47->~2) — expected "
                "Ran 47 tests OK ~20-25s"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_scoped_blocker_recovery",
                      "python -B -m pytest "
                      "scripts/test_concurrent_source_edit.py "
                      "scripts/test_source_lease_lifecycle.py "
                      "-q -p no:cacheprovider"],
    },
    "borrow-helper-guard-lane": {
        "aliases": ["borrow-helper-guard", "wave23-borrow-guard",
                    "borrow-guard-lane", "helper-borrow-guard",
                    "borrow-helper-lane"],
        "command": ("$p='data\\agent-handoff\\devin-wave23-borrow-"
                    "helper-guard-261026\\FOR_GROK.md'; "
                    "if (Test-Path $p) { (Resolve-Path $p).Path } "
                    "else { 'MISSING ' + $p }; "
                    "'python -B -m pytest "
                    "scripts/test_awx_device_work_boundaries.py "
                    "scripts/test_concurrent_source_edit.py "
                    "scripts/test_source_lease_lifecycle.py "
                    "-q -p no:cacheprovider'"),
        "why": ("wave23 borrow-helper guard 레인 포인터 — 착륙 시 "
                "FOR_GROK 절대경로(미착륙이면 MISSING 표시) + "
                "ScopedBlockerTests donor borrower 3종 회귀 라인을 "
                "함께 출력; guard 제안 = borrow-completeness lint "
                "(근거 devin-wave22-pwsh-host-borrower-audit-261026 "
                "FOR_GROK)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave23-borrow-helper-guard-*'"],
    },
    # [WHY 2026-10-26] wave24 dot-tool-pick-wave23-recipes: wave23 착륙
    # 커밋 2개의 verify 레인(09ebbeb5 wave22 레시피 4종 착륙분 자체 회귀,
    # 313465f1 borrow-helper guard 신규 AST lint), 여전히 열린 dot 결정
    # 목록(wave23 슬롯 FOR_GROK glob + 미해결 wave20 mcp_toolbox memoizer
    # 후보와 wave21 silent-catch 2건), wave23 mcp-toolbox stale-artifact
    # regen 계획 포인터를 1줄 레시피로 고정 — 압축 후 러너를 재파생하지
    # 않게 한다. 추천 전용, 실행 아님.
    "wave23-decisions": {
        "aliases": ["wave23-for-grok", "wave23-decision-paths",
                    "for-grok-wave23", "wave23-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave20-mcp-toolbox-"
                    "speed-diag-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave21-mcp-toolbox-"
                    "10fail-triage-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave23-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave23 슬롯의 FOR_GROK.md + 여전히 열린 dot 결정 "
                "경로 중 존재하는 것만 나열 — 열린 dot 결정 = "
                "devin-wave20-mcp-toolbox-speed-diag-261026 의 "
                "mcp_toolbox memoizer 후보 + devin-wave21-mcp-toolbox-"
                "10fail-triage-261026 의 silent-catch 회귀 2건 "
                "(wave23 커밋 09ebbeb5·313465f1 은 착륙 완료, "
                "stale-artifacts 는 regen plan 단계)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave23-*-261026'"],
    },
    "tool-pick-self-verify": {
        "aliases": ["wave23-tool-pick", "dot-tool-pick-verify",
                    "tool-pick-tests", "test-dot-tool-pick",
                    "tool-pick-recipes-verify"],
        "command": ("python -B -m pytest scripts/test_dot_tool_pick.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave23 wave22-recipes 착륙분 자체 회귀 레인 (committed "
                "09ebbeb5 — wave22-decisions/device-boundaries-verify/"
                "scoped-blocker-shared-host-verify/borrow-helper-guard-"
                "lane 4종 + Wave23RecipeAdditionTest) — 착륙 시점 "
                "146 passed + 129 subtests, 이후 wave는 추가만 허용"),
        "fallbacks": ["python -B scripts/test_dot_tool_pick.py"],
    },
    "borrow-helper-guard-verify": {
        "aliases": ["bhg-verify", "borrow-helper-guard-test",
                    "wave23-bhg", "helper-guard-verify",
                    "borrow-guard-verify"],
        "command": "python -B scripts/test_borrow_helper_guard.py",
        "why": ("wave23 borrow-helper guard 착륙분 회귀 레인 (committed "
                "313465f1 — donor member 복사 borrower 의 self.-helper "
                "AST lint) — expected Ran 2 OK, missing=0; 커밋 시점 "
                "latent=1(NotebookLifetimeTests)은 wave22 e123c3f2 "
                "패턴으로 해소되어 현재 latent=0"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_borrow_helper_guard"],
    },
    "mcp-toolbox-regen-plan": {
        "aliases": ["mcp-toolbox-stale-artifacts", "wave23-mcp-toolbox",
                    "stale-artifacts-regen", "mcp-toolbox-stale-plan",
                    "mcp-toolbox-regen"],
        "command": ("$p='data\\agent-handoff\\devin-wave23-mcp-toolbox-"
                    "stale-artifacts-plan-261026\\FOR_GROK.md'; "
                    "if (Test-Path $p) { (Resolve-Path $p).Path } "
                    "else { 'MISSING ' + $p }; "
                    "'python -B -m pytest "
                    "scripts/test_awx_mcp_toolbox.py "
                    "-k test_completion_audit_reports --tb=short -q'"),
        "why": ("wave23 mcp-toolbox stale-artifacts regen plan 포인터 "
                "— 8건 artifact 실패 재생성 순서(행 1-5 로컬 regen -> "
                "행 6 scorecard -> 행 8 live bootRun; 행 7 은 "
                "producer-gap dot 결정)와 재실행 라인을 함께 출력; "
                "후보 diff = test_awx_mcp_toolbox "
                "residualVolatileStateCount 4->3 re-baseline (근거 "
                "devin-wave23-mcp-toolbox-stale-artifacts-plan-261026 "
                "FOR_GROK)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave23-mcp-toolbox-*'"],
    },
    # [WHY 2026-10-26] wave25 dot-tool-pick-wave24-recipes: wave24 슬롯의
    # 산출 — 여전히 열린 dot 결정 목록(wave24 슬롯 FOR_GROK glob +
    # goal_next_auto -OutputDir 후보 + 미해결 wave20 mcp_toolbox
    # memoizer 후보, wave21 silent-catch 2건, wave23 mcp_toolbox
    # stale-assert re-baseline), notebook lease lifecycle 착륙분 회귀
    # 레인(13 passed + 2 skipped, guard latent=0), wave24 -OutputDir
    # 후보 diff 의 apply-check 레인을 1줄 레시피로 고정 — 압축 후
    # 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave24-decisions": {
        "aliases": ["wave24-for-grok", "wave24-decision-paths",
                    "for-grok-wave24", "wave24-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave20-mcp-toolbox-"
                    "speed-diag-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave21-mcp-toolbox-"
                    "10fail-triage-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave23-mcp-toolbox-"
                    "stale-artifacts-plan-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave24-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave24 슬롯의 FOR_GROK.md + 여전히 열린 dot 결정 "
                "경로 중 존재하는 것만 나열 — 열린 dot 결정 = "
                "devin-wave24-goal-next-auto-outputdir-diag-261026 의 "
                "goal_next_auto -OutputDir 후보(candidate.diff, "
                "apply-check exit 0) + devin-wave20-mcp-toolbox-"
                "speed-diag-261026 의 mcp_toolbox memoizer 후보 + "
                "devin-wave21-mcp-toolbox-10fail-triage-261026 의 "
                "silent-catch 회귀 2건 + devin-wave23-mcp-toolbox-"
                "stale-artifacts-plan-261026 의 stale-assert "
                "re-baseline 후보"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave24-*-261026'"],
    },
    "notebook-lifetime-verify": {
        "aliases": ["notebook-lifetime", "lease-lifecycle-verify",
                    "wave24-notebook", "source-lease-lifecycle",
                    "notebook-lifetime-tests"],
        "command": ("python -B -m pytest "
                    "scripts/test_source_lease_lifecycle.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave24 notebook lease lifecycle 착륙분 회귀 레인 — "
                "expected 13 passed + 2 skipped, guard latent=0 "
                "(wave23 borrow-helper guard 시점의 latent=1 "
                "NotebookLifetimeTests 케이스는 해소됨)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_source_lease_lifecycle"],
    },
    "goal-next-auto-outputdir-apply-check": {
        "aliases": ["goal-next-outputdir", "outputdir-apply-check",
                    "wave24-goal-next-auto", "gna-outputdir-check",
                    "goal-next-auto-candidate"],
        "command": ("git apply --check "
                    "data\\agent-handoff\\devin-wave24-goal-next-auto-"
                    "outputdir-diag-261026\\candidate.diff"),
        "why": ("wave24 goal_next_auto -OutputDir 후보 diff 무결성 "
                "레인 — candidate.diff 가 현재 소스에 여전히 깨끗이 "
                "적용되는지 apply-check 만 수행(exit 0 = clean; 실제 "
                "적용은 dot 결정 사항)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff\\devin-wave24-"
                      "goal-next-auto-outputdir-diag-261026"],
    },
    # [WHY 2026-10-26] wave26 dot-tool-pick-wave25-recipes: wave25 슬롯의
    # 산출 — 여전히 열린 dot 결정 목록(devin-wave25-*-261026 FOR_GROK
    # glob + wave24 slow-tests-remap 카드), scoped-blocker-pool 후보의
    # 회귀 레인(47 passed + 15 subtests, commit bed7b29d 기준),
    # wave24->wave25 goal_next_auto 후보 diff stacked apply-check 레인을
    # 1줄 레시피로 고정 — 압축 후 러너를 재파생하지 않게 한다.
    # 추천 전용, 실행 아님. scoped-blocker-verify 는 wave21 직접실행
    # 레시피가 선점한 id 이므로 pytest 레인은 scoped-blocker-pytest-verify
    # 로 둔다(brief 지정명 충돌 회피).
    "wave25-decisions": {
        "aliases": ["wave25-for-grok", "wave25-decision-paths",
                    "for-grok-wave25", "wave25-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave24-slow-tests-remap-"
                    "w24-261026\\FOR_GROK.md, "
                    "data\\agent-handoff\\devin-wave25-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave25 슬롯의 FOR_GROK.md + 여전히 열린 dot 결정 "
                "경로 중 존재하는 것만 나열 — 열린 dot 결정 = "
                "devin-wave25-scoped-blocker-pool-speed-diag-261026 의 "
                "test_scoped_blocker_recovery pool-speed 후보"
                "(candidate.diff, apply-check exit 0, 47/47 양쪽) + "
                "devin-wave24-slow-tests-remap-w24-261026 의 remap 카드"
                "(wave20 memoizer 적용 순서·test_script_standards "
                "후보 부재)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave25-*-261026'"],
    },
    "scoped-blocker-pytest-verify": {
        "aliases": ["scoped-blocker-tests", "sbr-verify",
                    "wave25-scoped-blocker", "scoped-blocker-pytest",
                    "sbr pytest"],
        "command": ("python -B -m pytest "
                    "scripts/test_scoped_blocker_recovery.py "
                    "-q -p no:cacheprovider"),
        "why": ("scoped blocker recovery 회귀 레인 — expected "
                "47 passed + 15 subtests (commit bed7b29d 기준 "
                "베이스라인; wave25 pool-speed 후보는 candidate.diff "
                "상태로 repo 파일 미적용)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_scoped_blocker_recovery"],
    },
    "goal-next-auto-stacked-apply-check": {
        "aliases": ["goal-next-stacked", "gna-stacked-check",
                    "wave25-goal-next-auto", "goal-next-auto-stacked",
                    "stacked-apply-check", "gna stacked"],
        "command": ("$r=$PWD.Path; "
                    "$t=Join-Path $env:TEMP 'gna-stacked-check'; "
                    "Remove-Item $t -Recurse -Force "
                    "-ErrorAction SilentlyContinue; "
                    "New-Item -ItemType Directory -Force "
                    "\"$t\\scripts\" | Out-Null; "
                    "Copy-Item \"$r\\scripts\\goal_next_auto.ps1\" "
                    "\"$t\\scripts\\\"; "
                    "git -C $t apply --check \"$r\\data\\agent-handoff\\"
                    "devin-wave24-goal-next-auto-outputdir-diag-261026\\"
                    "candidate.diff\"; "
                    "if ($LASTEXITCODE -eq 0) { git -C $t apply "
                    "\"$r\\data\\agent-handoff\\devin-wave24-goal-next-"
                    "auto-outputdir-diag-261026\\candidate.diff\" }; "
                    "if ($LASTEXITCODE -eq 0) { git -C $t apply --check "
                    "\"$r\\data\\agent-handoff\\devin-wave25-goal-next-"
                    "auto-residual-isolation-diag-261026\\candidate.diff"
                    "\" }"),
        "why": ("wave24->wave25 goal_next_auto 후보 stacked 무결성 "
                "레인 — 두 candidate.diff 가 같은 파일 쌍"
                "(scripts/goal_next_auto.ps1 + wave24 신규 "
                "test_goal_next_auto_outputdir_evidence_root.ps1)을 "
                "건드리므로 %TEMP% 복사본에 wave24 를 실제 적용한 뒤 "
                "wave25 를 apply-check(exit 0 = 여전히 clean, "
                "실검증 2026-10-26: W24 check/apply/W25 check 전부 0; "
                "실제 repo 적용은 dot 결정 사항)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff\\devin-wave24-"
                      "goal-next-auto-outputdir-diag-261026, "
                      "data\\agent-handoff\\devin-wave25-goal-next-auto-"
                      "residual-isolation-diag-261026"],
    },
    # [WHY 2026-10-26] wave27 dot-tool-pick-wave26-recipes: wave26 슬롯의
    # 산출 — 여전히 열린 dot 결정 목록(devin-wave26-*-261026 FOR_GROK
    # glob), test_script_standards 회귀 레인(12 passed, commit
    # 3651520e 의 공유 collect() fixture 착륙 기준 ~72s), wave20
    # memoizer compat 판정 카드(masked=0, 실측 ~30s)를 1줄 레시피로
    # 고정 — 압축 후 러너를 재파생하지 않게 한다.
    # 추천 전용, 실행 아님.
    "wave26-decisions": {
        "aliases": ["wave26-for-grok", "wave26-decision-paths",
                    "for-grok-wave26", "wave26-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave26-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave26 슬롯의 FOR_GROK.md 중 존재하는 것만 나열 — "
                "열린 dot 결정 = devin-wave26-script-standards-"
                "speed-diag-261026 의 shared collect() fixture 후보"
                "(candidate.diff, apply-check exit 0, 138.4s->73.9s) + "
                "devin-wave26-mcp-toolbox-memoizer-triage-compat-"
                "261026 의 wave20 memoizer compat 판정(masked=0, 실측 "
                "~30s) — dot-tool-pick-wave25-recipes 카드는 비차단 "
                "확인만"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave26-*-261026'"],
    },
    "script-standards-verify": {
        "aliases": ["script-standards", "standards-verify",
                    "wave26-script-standards", "test-script-standards",
                    "ssv-verify"],
        "command": ("python -B -m pytest "
                    "scripts/test_script_standards.py "
                    "-q -p no:cacheprovider"),
        "why": ("script_standards 회귀 레인 — expected 12 passed, "
                "~72s (commit 3651520e shared collect() fixture 착륙 "
                "기준; AWX_TEST_ROOT additive override 포함, 기본 실행 "
                "불변)"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_script_standards"],
    },
    "mcp-memoizer-compat-evidence": {
        "aliases": ["mcp-memoizer", "memoizer-compat",
                    "wave26-memoizer", "memoizer-compat-evidence",
                    "mcp-memoizer-compat"],
        "command": ("Get-Content data\\agent-handoff\\devin-wave26-"
                    "mcp-toolbox-memoizer-triage-compat-261026\\"
                    "FOR_GROK.md"),
        "why": ("wave20 mcp_toolbox memoizer compat 판정 카드 — live "
                "A/B 결과 FAILED node-id sets identical (masked=0, "
                "added=0), apply-check exit 0, 실측 wall saving ~30s "
                "(wave20 290s 추정 대비 주의)"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave26-"
                      "mcp-toolbox-memoizer-triage-compat-261026\\"
                      "REPORT.md"],
    },
    # [WHY 2026-10-26] wave28 dot-tool-pick-wave27-recipes: wave27 슬롯의
    # 산출 — 여전히 열린 dot 결정 목록(devin-wave27-*-261026 FOR_GROK
    # glob; slow-tests-remap-w27 은 FOR_GROK 없는 진단 산출), wave27
    # goal_next_auto stacked single diff 채택 전 apply-check 레인
    # (wave24+wave25 순차 적용과 byte-identical, post-apply verify =
    # diff 자체가 새로 만드는 add-only ps1, 17 PASS), wave27
    # silent-catch 후보 재검증 카드의 adopt-check 레인(wave21 diff
    # verbatim, post-apply verify = HarmonyBreakStatusTest 2 node
    # ids, expect 2 passed)을 1줄 레시피로 고정 — 압축 후 러너를
    # 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "wave27-decisions": {
        "aliases": ["wave27-for-grok", "wave27-decision-paths",
                    "for-grok-wave27", "wave27-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave27-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave27 슬롯의 FOR_GROK.md 중 존재하는 것만 나열 — "
                "열린 dot 결정 = devin-wave27-goal-next-auto-stacked-"
                "single-diff-261026 의 stacked single-diff 채택 "
                "(candidate.diff, apply-check exit 0, wave24->wave25 "
                "순차 적용과 byte-identical, staging 17/17 GREEN) + "
                "devin-wave27-silent-catch-candidate-refresh-261026 "
                "의 wave21 silent-catch 후보 재검증 카드(apply-check "
                "exit 0, staging RED 2 failed -> GREEN 2 passed) — "
                "devin-wave27-slow-tests-remap-w27-261026 은 "
                "FOR_GROK 없는 진단 산출"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave27-*-261026'"],
    },
    "goal-next-auto-single-diff-adopt-check": {
        "aliases": ["goal-next-single-diff", "gna-single-diff",
                    "wave27-goal-next-auto", "goal-next-auto-single-diff",
                    "gna-single-diff-adopt", "single-diff-adopt-check"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave27-goal-next-auto-"
                    "stacked-single-diff-261026/candidate.diff"),
        "why": ("wave27 goal_next_auto stacked single diff 채택 전 "
                "무결성 레인 — 단일 candidate.diff 가 wave24+wave25 "
                "순차 적용과 byte-identical 결과를 냄; apply-check "
                "exit 0 = clean(2026-10-26 실검증). 채택 후 verify = "
                "powershell -NoProfile -ExecutionPolicy Bypass -File "
                "scripts/test_goal_next_auto_outputdir_evidence_root."
                "ps1 (diff 가 새로 만드는 add-only 테스트, expect "
                "exit 0 + 17 PASS) — 실제 적용은 dot 결정 사항"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave27-"
                      "goal-next-auto-stacked-single-diff-261026\\"
                      "FOR_GROK.md"],
    },
    "silent-catch-adopt-check": {
        "aliases": ["silent-catch-apply-check", "wave27-silent-catch",
                    "silent-catch-adopt", "sca-adopt-check",
                    "silent-catch-verify"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave27-silent-catch-"
                    "candidate-refresh-261026/candidate.diff"),
        "why": ("wave27 silent-catch 후보 adopt-check 레인 — wave21 "
                "candidate.diff verbatim 갱신본, apply-check exit 0 "
                "(2026-10-26 재검증, staging RED 2 failed -> GREEN "
                "2 passed). 채택 후 verify = python -B -m pytest "
                "scripts/test_awx_mcp_toolbox.py::HarmonyBreakStatus"
                "Test::test_harmony_scan_requires_acme_gateway_"
                "helper_failure_breadcrumbs scripts/test_awx_mcp_"
                "toolbox.py::HarmonyBreakStatusTest::test_harmony_"
                "scan_requires_attachment_path_resolution_breadcrumb "
                "-v (expect 2 passed) — 실제 적용은 dot 결정 사항"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave27-"
                      "silent-catch-candidate-refresh-261026\\"
                      "FOR_GROK.md"],
    },
    # [WHY 2026-10-26] wave29 dot-tool-pick-wave28-recipes: wave28 슬롯의
    # 산출 — 여전히 열린 dot 결정 목록(devin-wave28-*-261026 FOR_GROK
    # glob: adoption-bundle-readiness 3-후보 번들 카드 + wave27-recipes
    # 비차단 tool-pick 카드), wave28 adoption-bundle 채택 전 apply-check
    # 레인(결합 candidate.diff 5파일 +168/-32, live tree exit 0 — 채택
    # 시 같은 sitting 에서 db_gap_scanner 산출물을 재생성한 뒤 그
    # FOR_GROK 의 ordered adoption table 대로 post-apply verify),
    # wave27 slow-tests-remap 판정 카드(toolbox ~597s 가 #1, Option
    # A+B+C)을 1줄 레시피로 고정 — 압축 후 러너를 재파생하지 않게 한다.
    # 추천 전용, 실행 아님.
    "wave28-decisions": {
        "aliases": ["wave28-for-grok", "wave28-decision-paths",
                    "for-grok-wave28", "wave28-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave28-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave28 슬롯의 FOR_GROK.md 중 존재하는 것만 나열 — "
                "열린 dot 결정 = devin-wave28-dot-adoption-bundle-"
                "readiness-261026 의 3-후보 번들 채택(candidate.diff "
                "apply-check exit 0, ordered adoption table, "
                "post-apply verify = FOR_GROK recipe 블록) + "
                "devin-wave28-dot-tool-pick-wave27-recipes-261026 "
                "의 비차단 tool-pick 카드(wave27-* 레시피 land 결정)"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave28-*-261026'"],
    },
    "adoption-bundle-adopt-check": {
        "aliases": ["adoption-bundle-adopt",
                    "adoption-bundle-apply-check",
                    "wave28-adoption-bundle", "bundle-adopt-check",
                    "adoption-bundle-verify", "wave28-bundle-adopt"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave28-dot-adoption-"
                    "bundle-readiness-261026/candidate.diff"),
        "why": ("wave28 adoption-bundle 채택 전 무결성 레인 — 3 open "
                "후보(wave27 goal-next-auto single diff + wave27 "
                "silent-catch refresh + wave23 mcp-toolbox "
                "stale-assert re-baseline)의 결합 candidate.diff "
                "(5파일 +168/-32), apply-check exit 0(2026-10-26 "
                "live tree 실검증). 채택 시 = 같은 sitting 에서 "
                "db_gap_scanner 산출물을 재생성한 뒤 그 FOR_GROK.md "
                "의 ordered adoption table 에 적힌 post-apply "
                "verify 들을 실행한다(gap_matrix.json 은 ~24h 에 "
                "재-stale) — 실제 적용은 dot 결정 사항"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave28-"
                      "dot-adoption-bundle-readiness-261026\\"
                      "FOR_GROK.md"],
    },
    "slow-tests-w27-ranking": {
        "aliases": ["wave27-slow-tests", "slow-tests-w27",
                    "slow-tests-ranking", "w27-slow-tests",
                    "slow-tests-remap-w27", "toolbox-597s"],
        "command": ("Get-Content data\\agent-handoff\\devin-wave27-"
                    "slow-tests-remap-w27-261026\\FOR_GROK.md"),
        "why": ("w27 slow-tests remap 판정 카드 — 15개 serial 측정, "
                "3651520e 확정(-63.3s); test_awx_mcp_toolbox.py "
                "~597s 가 #1(매 wave TIMEOUT, wave20/26 memoizer "
                "미적용) — 결정 = Option A(candidate.diff 채택, "
                "~30s 예상) + B(250-test 파일 shard 또는 "
                "module-scope fixture) + C(test_agent_change_plane.py "
                "pwsh-host recipe ~30s)"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave24-"
                      "slow-tests-remap-w24-261026\\FOR_GROK.md"],
    },
    # [WHY 2026-10-26] wave30 dot-tool-pick-wave29-recipes: wave29 슬롯의
    # 산출 — 여전히 열린 dot 결정 목록(devin-wave29-*-261026 FOR_GROK
    # glob: mcp-toolbox shard/fixture diag 후보 카드 + wave28-recipes
    # 비차단 tool-pick 카드; change-plane-pwsh-host-speed 카드는
    # d8c566d9 커밋으로 이미 반영되어 잔여 결정만 남음), wave29
    # change-plane persistent pwsh host post-commit verify 레인
    # (13 OK ~20s; test_borrow_helper_guard.py latent=0 유지 조건)을
    # 1줄 레시피로 고정 — 압축 후 러너를 재파생하지 않게 한다.
    # 추천 전용, 실행 아님.
    "wave29-decisions": {
        "aliases": ["wave29-for-grok", "wave29-decision-paths",
                    "for-grok-wave29", "wave29-pending"],
        "command": ("Get-ChildItem "
                    "data\\agent-handoff\\devin-wave29-*-261026\\"
                    "FOR_GROK.md -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty FullName"),
        "why": ("wave29 슬롯의 FOR_GROK.md 중 존재하는 것만 나열 — "
                "열린 dot 결정 = devin-wave29-mcp-toolbox-shard-"
                "fixture-diag-261026 의 test_awx_mcp_toolbox.py "
                "shard/fixture memoizer 후보(candidate.diff 채택 "
                "여부; staged 16 real spawns -> 3, 174.7s -> 33.2s) + "
                "devin-wave29-dot-tool-pick-wave28-recipes-261026 "
                "의 비차단 tool-pick 카드(wave28-* 3레시피 + "
                "Wave29RecipeAdditionTest land, 189 passed / 178 "
                "subtests GREEN). devin-wave29-change-plane-pwsh-"
                "host-speed-261026 카드는 d8c566d9 커밋으로 이미 "
                "반영 — post-commit verify = change-plane-verify"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave29-*-261026'"],
    },
    "change-plane-verify": {
        "aliases": ["change-plane-test", "agent-change-plane-verify",
                    "change-plane-13ok", "test-agent-change-plane",
                    "change-plane-postcommit"],
        "command": "python -B scripts/test_agent_change_plane.py",
        "why": ("wave29 change-plane persistent pwsh host(d8c566d9)의 "
                "post-commit verify — expect 13 OK, wall ~20s "
                "(pre-patch 77.28s -> staged 20.37s). 부수 가드: "
                "test_borrow_helper_guard.py 는 latent=0 을 유지해야 "
                "한다 — _run_ps 는 mock.patch.object 주입인 in-proc "
                "트윈이지 borrowed helper 가 아니므로 latent 증가는 "
                "가드 위반 신호다"),
        "fallbacks": ["python -B -m pytest scripts/test_agent_change_"
                      "plane.py -q -p no:cacheprovider"],
    },
    # [WHY 2026-10-26] wave31 dot-tool-pick-wave30-recipes: wave30 슬롯의
    # 산출 — wave29 mcp-toolbox shard/fixture diag 후보의 채택 전
    # apply-check 레인(test-side memoizer: PYTEST_* env vars를 env
    # fingerprint에서 제외해 cross-test dedup 해금 — staged subset 16
    # real spawns -> 3, 174.7s -> 33.2s, masked=0; full-suite 증명은
    # wave31 pending)과 wave30 adoption-bundle recheck 카드(wave28
    # one-shot bundle이 924e1079/d8c566d9/9ee6f77f 이후에도
    # STILL_VALID — live apply-check exit 0 재검증 + staging ordered
    # verifies GREEN; compileJava는 양 레인 NOT_RUN)을 1줄 레시피로
    # 고정 — 압축 후 러너를 재파생하지 않게 한다. 추천 전용, 실행 아님.
    "mcp-toolbox-memoizer-check": {
        "aliases": ["mcp-toolbox-memoizer", "wave29-memoizer-check",
                    "shard-fixture-apply-check", "toolbox-memoizer-check",
                    "mcp-memoizer-adopt-check", "wave29-shard-fixture"],
        "command": ("git apply --check "
                    "data/agent-handoff/devin-wave29-mcp-toolbox-"
                    "shard-fixture-diag-261026/candidate.diff"),
        "why": ("wave29 mcp-toolbox shard/fixture diag 후보의 채택 전 "
                "무결성 레인 — test-side memoizer가 PYTEST_* env vars를 "
                "env fingerprint에서 제외해 cross-test dedup 해금 "
                "(wave20 memoizer는 PYTEST_CURRENT_TEST 때문에 캐시 "
                "미스 — wave26 실측 ~30s에 그침). staged subset: 16 "
                "real spawns -> 3, wall 174.7s -> 33.2s (-81%), "
                "masked=0 added=0, live tree apply-check exit 0. "
                "full-suite 증명(250 tests, 기대 ~290-340s)은 wave31 "
                "pending — 실제 적용은 dot 결정 사항"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave29-"
                      "mcp-toolbox-shard-fixture-diag-261026\\"
                      "FOR_GROK.md"],
    },
    "adoption-bundle-still-valid": {
        "aliases": ["adoption-bundle-recheck", "bundle-still-valid",
                    "wave30-bundle-recheck", "adoption-recheck",
                    "wave30-adoption-recheck", "bundle-recheck-w30"],
        "command": ("Get-Content data\\agent-handoff\\devin-wave30-"
                    "adoption-bundle-recheck-261026\\FOR_GROK.md"),
        "why": ("wave30 recheck 카드 — wave28 one-shot adoption "
                "bundle(3 open 후보 결합 candidate.diff 5파일 +168/-32)"
                "이 924e1079/d8c566d9/9ee6f77f 이후에도 STILL_VALID: "
                "live tree git apply --check exit 0 재검증 + staging "
                "apply 후 ordered verifies 전부 GREEN(goal_next "
                "17/17 PASS, silent-catch 2 passed, stale-assert 1 "
                "passed) + post-image sha256 wave28 기록과 동일. "
                "compileJava는 양쪽 read-only 레인 모두 NOT_RUN — "
                "채택은 dot 결정"),
        "fallbacks": ["git apply --check "
                      "data/agent-handoff/devin-wave28-dot-adoption-"
                      "bundle-readiness-261026/candidate.diff"],
    },
    # [WHY 2026-10-26] wave32 dot-tool-pick-wave31-recipes: wave31 슬롯의
    # 산출 — 73b8c92a 이후에도 열린 dot 결정의 단일 픽업(wave28 ONE-SHOT
    # adoption bundle STILL_VALID + wave29 mcp memoizer 후보의 wave31
    # full-suite 증명 폴더)과 tool-pick 자체 회귀 레인(73b8c92a 시점
    # 201 passed / 193 subtests, ~33s)을 1줄 레시피로 고정 — 압축 후
    # 러너를 재파생하지 않게 한다. tool-pick-self-verify id 는 wave23
    # 선점 — w32 접미사로 충돌 회피. 추천 전용, 실행 아님.
    "wave31-decisions": {
        "aliases": ["wave31-for-grok", "wave31-decision-paths",
                    "for-grok-wave31", "wave31-pending"],
        "command": ("Get-Content data\\agent-handoff\\"
                    "GROK_INBOX_FOR_DOT.md -Tail 4"),
        "why": ("73b8c92a 이후 열린 dot 결정의 단일 픽업 — wave28 "
                "ONE-SHOT adoption bundle STILL_VALID(05:04 재입증 "
                "유지) + wave29 mcp memoizer 후보의 wave31 full-suite "
                "증명(ADOPT_READY)이 data\\agent-handoff\\devin-wave31-"
                "mcp-toolbox-memoizer-fullsuite-261026\\ 에 있음 — "
                "채택은 dot 결정 사항"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave31-*-261026'"],
    },
    "tool-pick-self-verify-w32": {
        "aliases": ["wave32-tool-pick", "tool-pick-verify-w32",
                    "self-verify-w32", "tool-pick-regression-w32"],
        "command": ("python -B -m pytest scripts/test_dot_tool_pick.py "
                    "-q -p no:cacheprovider"),
        "why": ("wave32 자체 회귀 레인 — 73b8c92a 착륙 시점 "
                "201 passed / 193 subtests GREEN, ~33s. wave23의 "
                "tool-pick-self-verify(같은 명령, 146 passed 기준)와 "
                "id 충돌 회피를 위해 w32 접미사 — 이후 wave는 추가만 "
                "허용"),
        "fallbacks": ["python -B scripts/test_dot_tool_pick.py"],
    },
    # [WHY 2026-10-26] wave33 dot-tool-pick-wave32-recipes: wave32 슬롯의
    # 산출 — d90681b6 이후에도 열린 dot 결정의 단일 픽업(wave28 ONE-SHOT
    # adoption bundle이 b5454392 mcp memoizer 적용 후에도 git apply
    # --check=0 유지)과 wave32 slow-tests serial ranking 카드
    # (toolbox 제외 top-8, test_script_standards 77s 1위 /
    # test_git_ship_easy 69s 2위)을 1줄 레시피로 고정 — 압축 후
    # 러너를 재파생하지 않게 한다. slow-tests-ranking alias는 w27
    # 선점 — w32 접미사로 충돌 회피. 추천 전용, 실행 아님.
    "wave32-decisions": {
        "aliases": ["wave32-for-grok", "wave32-decision-paths",
                    "for-grok-wave32", "wave32-pending"],
        "command": ("Get-Content data\\agent-handoff\\"
                    "GROK_INBOX_FOR_DOT.md -Tail 3"),
        "why": ("d90681b6 이후 열린 dot 결정의 단일 픽업 — wave28 "
                "ONE-SHOT adoption bundle이 b5454392(mcp memoizer "
                "적용) 이후에도 git apply --check=0 STILL_VALID — "
                "채택은 dot 결정 사항"),
        "fallbacks": ["Get-ChildItem data\\agent-handoff -Directory "
                      "-Filter 'devin-wave32-*-261026'"],
    },
    "slow-tests-w32-ranking": {
        "aliases": ["wave32-slow-tests", "slow-tests-w32",
                    "slow-tests-ranking-w32", "w32-slow-tests",
                    "slow-tests-remap-w32", "script-standards-77s"],
        "command": ("Get-Content data\\agent-handoff\\devin-wave32-"
                    "slow-tests-remap-w32-261026\\REPORT.md"),
        "why": ("w32 slow-tests remap serial top-8 (toolbox 제외) — "
                "test_script_standards 77.46s 1위, test_git_ship_easy "
                "69.37s 2위, test_git_ship_release_main 51.65s 3위; "
                "change_plane 71->23s d8c566d9 확인. "
                "slow-tests-ranking alias는 w27 레시피 선점 — "
                "추천 전용"),
        "fallbacks": ["Get-Content data\\agent-handoff\\"
                      "GROK_INBOX_FOR_DOT.md -Tail 3"],
    },
    # [WHY 2026-10-26] wave34 dot-tool-pick-wave33-recipes: wave33 슬롯의
    # 산출 — ed2f0270 로 복구된 prepush nonascii 회귀 확인 레인(cp949
    # child stdout strict utf-8 decode 제거, TEST_BUG -> 25/25 GREEN)과
    # wave33 script-standards diag memoizer PARTIAL 카드(-20.7%,
    # 12/12, <=50s CPU floor 미달, candidate.diff Grok commit pending)을
    # 1줄 레시피로 고정 — 압축 후 러너를 재파생하지 않게 한다.
    # script-standards alias 는 w26, script-standards-77s 는 w33 선점 —
    # w33 접미사로 충돌 회피. 추천 전용, 실행 아님.
    "prepush-nonascii-fixed": {
        "aliases": ["prepush-nonascii", "nonascii-prepush-fixed",
                    "git-secret-guard-nonascii", "cp949-nonascii-fix",
                    "prepush-nonascii-w34", "nonascii-fixed-w34"],
        "command": ("python -B -m pytest "
                    "scripts/test_git_secret_guard_prepush.py "
                    "-q -p no:cacheprovider -k nonascii"),
        "why": ("prepush nonascii 회귀 확인 레인 — ed2f0270 이 cp949 "
                "child stdout 의 strict utf-8 decode 를 제거해 "
                "TEST_BUG 였던 nonascii 경로 테스트가 복구(현재 "
                "25/25 GREEN). -k nonascii 는 2건만 빠르게 재검증 — "
                "추천 전용"),
        "fallbacks": ["python -B -m pytest "
                      "scripts/test_git_secret_guard_prepush.py "
                      "-q -p no:cacheprovider"],
    },
    "script-standards-partial-w33": {
        "aliases": ["script-standards-diag-memoizer",
                    "wave33-script-standards",
                    "standards-diag-memoizer-w33",
                    "w33-standards-partial",
                    "script-standards-memoizer-w33", "diag-memoizer-w33"],
        "command": ("Get-Content data\\agent-handoff\\devin-wave33-"
                    "script-standards-diag-memoizer-261026\\FOR_GROK.md"),
        "why": ("wave33 script-standards diag memoizer 카드 — 77.46s "
                "-> ~62s(-20.7%), 12/12 PASS, <=50s 목표는 검증된 "
                "CPU floor 로 미달; candidate.diff 채택은 Grok commit "
                "pending — 결정 = PARTIAL-as-is 수용 vs CPU phase "
                "후속 레인"),
        "fallbacks": ["Get-Content data\\agent-handoff\\devin-wave33-"
                      "script-standards-diag-memoizer-261026\\REPORT.md",
                      "git apply --check data/agent-handoff/devin-wave33-"
                      "script-standards-diag-memoizer-261026/"
                      "candidate.diff"],
    },
    # [WHY 2026-10-26] wave35 dot-tool-pick-wave34-recipes: wave34 슬롯의
    # 산출 — 199be638 git-ship-easy fast 착륙분 회귀 레인(56 passed + 7
    # subtests ~34s, w32 serial ranking 69.37s 2위 -> ~34s)과 46c6ed8e
    # script-standards diag memoizer 착륙분(12 passed ~62s, <=50s 는
    # 검증된 CPU-bound floor — accept as-is 결정)을 1줄 verify 레시피로
    # 고정 — 압축 후 러너를 재파생하지 않게 한다. git-ship-easy alias 는
    # w16, script-standards 는 w26, script-standards-memoizer-w33 은 w34
    # 선점 — w34/w33 접미사로 충돌 회피. 추천 전용, 실행 아님.
    "git-ship-easy-fast-w34": {
        "aliases": ["git-ship-easy-fast", "wave34-git-ship-easy",
                    "ship-easy-fast-w34", "git-ship-easy-w34",
                    "fast-git-ship-easy", "git-ship-easy-34s"],
        "command": ("python -B -m pytest "
                    "scripts/test_git_ship_easy.py "
                    "-q -p no:cacheprovider"),
        "why": ("199be638 git-ship-easy fast 착륙분 회귀 레인 — "
                "expected 56 passed + 7 subtests ~34s (w32 serial "
                "ranking 69.37s 2위 -> ~34s) — 추천 전용"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_git_ship_easy -v"],
    },
    "script-standards-memo-w33": {
        "aliases": ["script-standards-memo", "standards-memo-w33",
                    "wave33-script-standards-memo", "script-standards-w33",
                    "standards-memoizer-landed", "script-standards-62s"],
        "command": ("python -B -m pytest "
                    "scripts/test_script_standards.py "
                    "-q -p no:cacheprovider"),
        "why": ("46c6ed8e script-standards diag memoizer 착륙분 회귀 "
                "레인 — expected 12 passed ~62s; <=50s 목표는 검증된 "
                "CPU-bound floor 로 미달이며 accept as-is 결정됨 — "
                "추천 전용"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_script_standards"],
    },
    # [WHY 2026-10-26] wave36 dot-tool-pick-wave35-recipes: wave35 슬롯의
    # 산출 — c0e11b6b git-ship-release-main fast 착륙분 회귀 레인(23
    # passed ~30s, 착륙 전 51s; test_git_ship_easy memo helpers 재사용,
    # remote get-url memo 는 setUp 이 remote URL 을 바꾸지 않는다고
    # 가정)을 1줄 verify 레시피로 고정 — 압축 후 러너를 재파생하지 않게
    # 한다. git-ship-release-main-test alias 는 w13 선점 — w35 접미사로
    # 충돌 회피. 추천 전용, 실행 아님.
    "git-ship-release-main-fast-w35": {
        "aliases": ["git-ship-release-main-fast", "wave35-git-ship-rm",
                    "ship-release-main-fast-w35", "git-ship-rm-fast-w35",
                    "fast-git-ship-release-main",
                    "git-ship-release-main-30s"],
        "command": ("python -B -m pytest "
                    "scripts/test_git_ship_release_main.py "
                    "-q -p no:cacheprovider"),
        "why": ("c0e11b6b git-ship-release-main fast 착륙분 회귀 레인 — "
                "expected 23 passed ~30s (착륙 전 51s; "
                "test_git_ship_easy memo helpers 재사용, remote get-url "
                "memo 는 setUp 이 remote URL 을 바꾸지 않는다고 가정) — "
                "추천 전용"),
        "fallbacks": ["python -B -m unittest "
                      "scripts.test_git_ship_release_main"],
    },
    # [WHY 2026-11-09] dot-memory-thinking-boost: 메모리/띵킹 1줄 레시피 —
    # 세션 시작·압축 후 재습득 없이 recall/think 정답 구문을 그대로 복붙한다.
    "memory": {
        "aliases": ["recall", "dot-memory", "memory-recall",
                    "grok-memory", "기억", "메모리"],
        "command": ("python -B scripts/dot_memory_thinking_boost.py recall "
                    "\"<query>\""),
        "why": ("5-Tier 통합 회상 (PACK/LOG/briefs/sessions/REPORT) — "
                "동의어 확장 + 최신성 랭킹, read-only $0"),
        "fallbacks": ["python -B scripts/grok_memory_recall.py \"<query>\""],
    },
    "think": {
        "aliases": ["thinking", "think-boost", "deep-think",
                    "thinking-protocol", "띵킹", "추론"],
        "command": ("python -B scripts/dot_memory_thinking_boost.py think "
                    "--task \"<task>\""),
        "why": ("DOT-THINKING-PROTOCOL T0 스캐폴드 + gpt-6.2-sol ultra "
                "지시 + 상위3 메모리 자동 주입"),
        "fallbacks": ["docs/agents-rules/DOT-THINKING-PROTOCOL.md"],
    },
    # [WHY 2026-11-25] d20-20-skill-router-tool-pick-wireup: 모듈식 신규 스킬
    # 6종의 진입 CLI 를 1줄 레시피로 등록 — 압축 후에도 플래그 재파생 없이
    # 복붙한다. chat_patch_verify_cycle.py·devin_fleet_orchestrate.py 는 형제
    # 레인 착륙 대기이므로 레시피 command 는 live 진입점만 가리킨다.
    "chat-deploy-cycle": {
        "aliases": ["chat-deploy-verify", "deploy-verify", "chat-deploy",
                    "chat-cycle-verify"],
        "command": "python -B scripts/chat_patch_verify_cycle.py --target main",
        "why": ("/chat 통합 배포-검증 사이클 — generic planning(spring cycle-dry-run), 명시적 포트/런타임 확인(spring port-owner, manage.py status, coord status --read-only), dev 반영(--target dev), 후보 준비(--target main --prepare-only), 승인 후 main 승격(--target main)"),
        "fallbacks": [
            "python -B scripts/codex_triage_cli.py spring port-owner --port 18180 --json",
            "python -B run/g2-runtime/manage.py status",
            "python -B scripts/chat_patch_verify_cycle.py --target dev",
            "python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only",
            "python -B scripts/chat_patch_verify_cycle.py --target main --verify-only",
            "python -B scripts/central_exec_coordinator.py status --read-only",
            "node scripts/chat_public_browser_verify.mjs --url https://abandonwareai.kro.kr/chat --out var/chat-browser-verify/manual/report.json --screenshot",
        ],
    },
    "devin-offload": {
        "aliases": ["devin-offload-orchestrate", "offload-orchestrate",
                    "devin-orch", "fleet-orchestrate"],
        "command": ("python -B scripts/devin_offload_cli.py plan-check "
                    "--plan <plan.json>"),
        "why": ("Devin 워커 위임 오케스트레이션 — plan-check→delegate→"
                "batch-status→collect-results (devin_sub.py 브리지 래퍼)"),
        "fallbacks": ["python -B scripts/devin_offload_cli.py "
                      "batch-status <run-id...>"],
    },
    "turn-start": {
        "aliases": ["session-preflight", "preflight-cockpit",
                    "turn-start-cli", "session-cockpit"],
        "command": ("python -B scripts/codex_turn_start_cli.py "
                    "--ask \"<ask>\" --compact"),
        "why": ("세션 시작 통합 프리플라이트 — preflight+lease who+tool pick+"
                "cockpit+memsync 1회 읽기 전용 호출"),
        "fallbacks": ["python -B scripts/codex_turn_start_cli.py --json"],
    },
    "safe-search": {
        "aliases": ["safe-search-triage", "search-triage", "codex-triage",
                    "safe-triage"],
        "command": ("python -B scripts/codex_triage_cli.py search "
                    "--pattern <re> --path <path>"),
        "why": ("안전 검색/트리아지 통합 CLI — rg·sieve·ports·bat 가드 도구 "
                "단일 래퍼, 출력 상한·시크릿 차단 강제"),
        "fallbacks": ["python -B scripts/codex_triage_cli.py "
                      "ports who-owns 18180"],
    },
    "friction-audit": {
        "aliases": ["session-friction", "efficiency-audit",
                    "session-friction-audit", "friction-audit-cli"],
        "command": ("python -B scripts/codex_efficiency_audit.py "
                    "--days 3 --json"),
        "why": ("세션 마찰·효율·읽기 지표 1회 bounded 감사 — 반복 루프 금지, "
                "집계 수치만 보고"),
        "fallbacks": ["python -B scripts/codex_session_friction.py "
                      "--days 3 --tool-summary --incremental --pretty"],
    },
    "git-inspect": {
        "aliases": ["git-readonly", "git-readonly-safe", "safe-git",
                    "repo-state"],
        "command": "python -B scripts/codex_git_inspect.py head-rev",
        "why": ("raw git status 대체 — bounded read-only 조회 "
                "(--no-optional-locks, timeout 10s, exit 2/3 재시도 금지)"),
        "fallbacks": ["python -B scripts/codex_git_inspect.py "
                      "diff-names --untracked"],
    },
}


# [WHY 2026-11-10] dot-tool-pick-opt: 매 호출마다 pattern 문자열을 re 모듈
# 캐시에 조회하던 비용을 모듈 로드 1회 컴파일로 고정한다.
_WS_RE = re.compile(r"\s+")
_GIT_WRITE_ROUTES = {"conditional-commit", "conditional-auto-commit", "git-experience-trailers"}
_GIT_MESSAGE_DRAFT = re.compile(
    r"(?:깃\s*)?커밋\s*(?:메시지|문구)\s*(?:문안)?(?:만|을|를)?\s*(?:써|작성|초안|제안)"
    r"|\b(?:draft|write|suggest)\s+(?:a\s+)?(?:git\s+)?commit\s+message\b"
)
_GIT_COMMIT_DENIED = re.compile(
    r"\b(?:do not|don't|must not|never|no)\s+(?:(?:run|perform|make)\s+(?:a\s+)?)?"
    r"(?:git\s+)?(?:auto[- ]?)?commit\b"
    r"|커밋\s*(?:은|는|을|를)?\s*(?:하지\s*(?:말|마|않)|금지|없이)"
)
_GIT_COMMIT_REQUESTED = re.compile(
    r"(?:^|[,.;]|\b(?:then|and)\b)\s*(?:please\s+)?(?:git\s+)?commit\b(?!\s+(?:history|log)\b)"
    r"|커밋\s*(?:해|하자|하라|(?:을\s*)?진행)"
)
_RECIPE_WS_RE = re.compile(r"[\s_]+")
_FM_KV_RE = re.compile(r"^(name|description)\s*:\s*(.*)$")
_FM_DEDENT_RE = re.compile(r"^\S")

_RECIPE_INDEX = None


def _recipe_norm(name: str) -> str:
    # [WHY 2026-10-25] 공백·밑줄을 하이픈으로 정규화해 case-insensitive + alias
    # 매칭을 한 경로로 처리한다 ("Restart 18180" == "restart-18180").
    if not isinstance(name, str):
        return ""
    return _RECIPE_WS_RE.sub("-", name.lower()).strip("-")


def _recipe_index():
    """RECIPES id+정규화 alias -> rid 를 첫-등록 우선으로 펼친 O(1) 맵(lazy).

    원래 순회 의미와 동일: RECIPES 순서상 먼저 오는 항목이 id든 alias든
    key를 먼저 점유하면 그것이 답이다 (setdefault = first-wins).
    """
    global _RECIPE_INDEX
    if _RECIPE_INDEX is None:
        table = {}
        for rid, entry in RECIPES.items():
            table.setdefault(rid, rid)
            for alias in entry.get("aliases") or []:
                key = _recipe_norm(alias)
                if key:
                    table.setdefault(key, rid)
        _RECIPE_INDEX = table
    return _RECIPE_INDEX


def recipe_lookup(name: str):
    """정규화된 이름으로 recipe id 또는 alias를 찾아 (id, entry) 반환."""
    key = _recipe_norm(name)
    if not key:
        return None, None
    rid = _recipe_index().get(key)
    if rid is None:
        return None, None
    return rid, RECIPES[rid]


def cmd_recipe(name: str, as_json: bool) -> int:
    """--recipe <intent>|list — 정답 1줄 명령을 출력한다 (추천 전용, 실행 아님)."""
    if _recipe_norm(name) in ("", "list", "all"):
        if as_json:
            print(json.dumps({
                "schemaVersion": SCHEMA, "action": "recipe-list",
                "count": len(RECIPES),
                "recipes": {rid: {"aliases": e.get("aliases") or [],
                                  "command": e["command"],
                                  "why": e.get("why"),
                                  "fallbacks": e.get("fallbacks") or []}
                            for rid, e in RECIPES.items()},
                "executionStatus": "NOT_RUN"}, ensure_ascii=True, indent=1))
        else:
            for rid, e in RECIPES.items():
                print("%-20s %s" % (rid, e["command"]))
        return 0
    rid, entry = recipe_lookup(name)
    if entry is None:
        # [WHY 2026-11-26] e05/D14 1b: 알 수 없는 recipe 이름은 exit 2 를
        # 그대로 내되 difflib 가장근접 후보를 붙여 호출자가 재탐색 없이
        # 바로 올바른 id를 고를 수 있게 한다.
        index = _recipe_index()
        close = difflib.get_close_matches(
            _recipe_norm(name), sorted(index), n=3, cutoff=0.55)
        suggestions = sorted({index[c] for c in close})
        if as_json:
            print(json.dumps({
                "schemaVersion": SCHEMA, "action": "recipe", "ok": False,
                "error": "unknown-recipe", "matched": _recipe_norm(name),
                "suggestions": suggestions,
                "known": list(RECIPES)}, ensure_ascii=True, indent=1))
        else:
            hint = (" did you mean: %s?" % ", ".join(suggestions)
                    if suggestions else "")
            print("error: unknown recipe '%s' — run --recipe list%s"
                  % (name or "", hint), file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps({
            "schemaVersion": SCHEMA, "action": "recipe", "ok": True,
            "recipe": rid, "matched": _recipe_norm(name),
            "aliases": entry.get("aliases") or [],
            "command": entry["command"], "why": entry.get("why"),
            "fallbacks": entry.get("fallbacks") or [],
            "executionStatus": "NOT_RUN"}, ensure_ascii=True, indent=1))
    else:
        print(entry["command"])
    return 0


def _norm(text: str) -> str:
    if not isinstance(text, str):
        return ""
    return _WS_RE.sub(" ", text.lower()).strip()


def _prepare_keywords(keywords):
    """키워드 리스트를 1회 매칭 가능한 형태로 준비한다.

    반환: ((is_regex, matcher), ...) — plain 키워드는 소문자 문자열,
    're:' 키워드는 컴파일된 re.Pattern. 비문자열/깨진 regex는 skip —
    원래 루프의 skip 의미와 동일하다.
    """
    prepared = []
    for kw in keywords or []:
        if not isinstance(kw, str):
            continue
        if kw.startswith("re:"):
            try:
                prepared.append((True, re.compile(kw[3:], re.IGNORECASE)))
            except re.error:
                continue
        else:
            if kw.isascii() and kw.isalpha() and len(kw) <= 4:
                prepared.append((True, re.compile(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", re.I)))
            else:
                prepared.append((False, kw.lower()))
    return tuple(prepared)


def _entry_matchers(entry: dict):
    """트리거 entry의 준비된 매처를 entry에 캐시해 재사용한다.

    keywords 리스트가 통째로 교체되면(_kwpre_src identity 비교) 다시 준비
    하므로 런타임 패치에도 stale가 되지 않는다.
    """
    src = entry.get("keywords")
    pre = entry.get("_kwpre")
    if pre is None or entry.get("_kwpre_src") is not src:
        pre = _prepare_keywords(src)
        entry["_kwpre"] = pre
        entry["_kwpre_src"] = src
    return pre


def _match_count(keywords, text: str) -> int:
    count = 0
    for kw in keywords or []:
        if isinstance(kw, tuple) and len(kw) == 2:
            # [WHY 2026-11-10] _prepare_keywords 산출물 — 컴파일/소문자화를
            # 매 호출 반복하지 않는다. 깨진 matcher는 skip (fail-soft).
            is_rx, obj = kw
            if is_rx:
                try:
                    if obj.search(text):
                        count += 1
                except (AttributeError, re.error):
                    continue
            elif isinstance(obj, str) and obj in text:
                count += 1
        elif isinstance(kw, str):
            if kw.startswith("re:"):
                try:
                    if re.search(kw[3:], text, re.IGNORECASE):
                        count += 1
                except re.error:
                    continue
            elif kw.lower() in text:
                count += 1
    return count


def spring_cycle_command(ask: str | None, targets=()) -> str | None:
    """Return a static command template for a Spring-related turn."""
    query = _norm(ask)
    for entry in TRIGGERS:
        if entry.get("springAction") and _match_count(_entry_matchers(entry), query):
            return entry["primary"]
    if any(_SPRING_CONTEXT_RE.search(value) or _SPRING_PATH_RE.search(value.replace("\\", "/"))
           for value in (query, *targets)):
        return _spring_command("plan")
    return None


def _resolve_path(root: Path, p: str) -> Path:
    cand = Path(p)
    return cand if cand.is_absolute() else root / p


def _skill_md(root: Path, name: str) -> Path:
    return root / ".agents" / "skills" / name / "SKILL.md"


def _frontmatter_ok(path: Path) -> bool:
    """SKILL.md frontmatter에 name + 비어있지 않은 description이 있는지."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    if not lines or lines[0].strip() != "---":
        return False
    fm = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        fm.append(line)
    else:
        return False
    found = {"name": False, "description": False}
    for i, line in enumerate(fm):
        m = _FM_KV_RE.match(line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val and val not in (">-", ">", "|", "|-"):
            found[key] = True
        elif val in (">-", ">", "|", "|-") or not val:
            # folded/empty 인라인 → 다음 들여쓰기 줄에 내용이 있어야 함
            for nxt in fm[i + 1:]:
                if _FM_DEDENT_RE.match(nxt):
                    break
                if nxt.strip():
                    found[key] = True
                    break
    return found["name"] and found["description"]


def _skill_info(root: Path, name: str) -> dict:
    md = _skill_md(root, name)
    try:
        exists = md.is_file()
    except OSError:
        exists = False
    return {"name": name,
            "path": str(md.relative_to(root)).replace("\\", "/"),
            "exists": exists,
            "frontmatterOk": exists and _frontmatter_ok(md)}


def _dedupe_skill_names(values) -> list:
    out, seen = [], set()
    for value in values:
        if not isinstance(value, str):
            continue
        name = value.strip()
        key = name.casefold()
        if name and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def _router_fallback_loadout(router_fallback: dict,
                             max_skills: int = MAX_SKILL_LOADOUT) -> dict:
    empty = {"skills": [], "droppedSkills": [], "requiredOverflow": [],
             "maxSkills": max_skills, "status": "unresolved"}
    if not isinstance(router_fallback, dict) or router_fallback.get("status") != "resolved":
        return empty
    guards = router_fallback.get("guards") or []
    if isinstance(guards, str):
        guard_values = [guards]
    elif isinstance(guards, (list, tuple)):
        guard_values = list(guards)
    else:
        guard_values = []
    required = _dedupe_skill_names([router_fallback.get("primary"), *guard_values])
    required_overflow = required[max_skills:]
    skills = required[:max_skills]
    dropped = []
    seen = {name.casefold() for name in required}
    for name in _dedupe_skill_names([router_fallback.get("optional")]):
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        if len(skills) < max_skills:
            skills.append(name)
        else:
            dropped.append(name)
    return {"skills": skills, "droppedSkills": dropped,
            "requiredOverflow": required_overflow, "maxSkills": max_skills,
            "status": "unsatisfiable-required-over-max" if required_overflow else "ok"}


def _router_fallback_route(root: Path, router_fallback: dict) -> dict:
    route = {"intent": None, "skill": None, "public": {},
             "missingPaths": [], "verifiedExisting": True}
    if not isinstance(router_fallback, dict) or router_fallback.get("status") != "resolved":
        return route
    intent = router_fallback.get("intent")
    if isinstance(intent, str) and intent.strip():
        route["intent"] = intent.strip()
    primary = router_fallback.get("primary")
    primary_name = primary.strip() if isinstance(primary, str) and primary.strip() else None
    if primary_name:
        route["skill"] = _skill_info(root, primary_name)
    loadout = _router_fallback_loadout(router_fallback)
    if not (loadout["skills"] or loadout["droppedSkills"] or loadout["requiredOverflow"]):
        return route
    for name in loadout["skills"]:
        if primary_name and name.casefold() == primary_name.casefold():
            info = route["skill"]
        else:
            info = _skill_info(root, name)
        if not info["exists"]:
            route["missingPaths"].append(info["path"])
            route["verifiedExisting"] = False
        if not info["frontmatterOk"]:
            route["verifiedExisting"] = False
    summary = {"source": "routerFallback", "maxSkills": loadout["maxSkills"],
               "skillCount": len(loadout["skills"]),
               "droppedSkills": list(loadout["droppedSkills"]),
               "status": loadout["status"]}
    if loadout["requiredOverflow"]:
        summary["requiredOverflow"] = list(loadout["requiredOverflow"])
    route["public"] = {"skillLoadout": list(loadout["skills"]),
                       "loadoutDropped": list(loadout["droppedSkills"]),
                       "loadoutSummary": summary}
    return route


# [WHY 2026-10-25] The 2-tool selector prioritizes active scope claims:
# recommendations are backed by real file probes, so verifiedExisting reports
# measured availability instead of being assumed True on a no-match ask.
def _fallback_preflight(root: Path, ask: str = "") -> dict:
    """Probe candidate files once; recommendations never execute commands."""
    candidates = [(_resolve_ask_cmd(ROUTER_FALLBACK, ask),
                   "scripts/demo1_vibe_skill_router.py"),
                  (_resolve_ask_cmd(SCAN_FALLBACK, ask),
                   "scripts/demo1_tool_placement_scan.py"),
                  ("python -B scripts/dot_tool_pick.py --table", "scripts/dot_tool_pick.py")]
    checks = []
    for command, rel in candidates:
        try:
            regular = stat.S_ISREG((root / rel).stat().st_mode)
            status, reason = ("available", "file-present") if regular else ("unavailable", "not-a-file")
        except (FileNotFoundError, NotADirectoryError):
            status, reason = "unavailable", "missing"
        except PermissionError:
            status, reason = "denied", "access-denied"
        except OSError:
            status, reason = "error", "probe-error"
        checks.append({"command": command, "path": rel, "status": status, "reason": reason})
    primary = checks[0]
    next_command = next((row["command"] for row in checks if row["status"] == "available"), None)
    if primary["status"] == "denied":
        reason, action, next_command = "primary-denied", "stop-denied-path", None
    elif primary["status"] == "error":
        reason, action, next_command = "primary-probe-error", "inspect-probe-failure", None
    elif primary["status"] == "available":
        reason, action = "primary-available", "run-primary-command"
    else:
        reason = "primary-missing" if primary["reason"] == "missing" else "primary-not-file"
        action = "use-available-fallback" if next_command else "report-unavailable"
    return {
        "verifiedExisting": all(row["status"] == "available" for row in checks),
        "missingPaths": [row["path"] for row in checks if row["reason"] == "missing"],
        "executionStatus": "NOT_RUN",
        "preflight": {"scope": "fallback-script-files", "status": primary["status"],
                      "reason": reason, "checks": checks,
                      "nextAction": action, "nextCommand": next_command},
    }


def _uaw_reweight(root: Path, scored, cached_only: bool = False):
    """Break keyword-score ties with UAW's session mention and friction signals."""
    if not scored:
        return scored, None
    try:
        import uaw_dynamic_skill_bridge as uaw
        keys = [(e.get("skill") or e["id"]) for _, _, e in scored]
        cache = uaw.load_fresh_cache(root, skill_names=keys, allow_full=True) if cached_only else None
        if cached_only and (cache is None or cache.get("errors")):
            return scored, None
        dyn = uaw.rank_skills(keys, root=root, precomputed=cache)
        probs = dyn.get("scores") or {}
        if not probs:
            return scored, None

        def tie_order(item):
            match, order, entry = item
            row = probs.get(entry.get("skill") or entry["id"]) or {}
            return match, bool(row.get("circuitOpen")), -row.get("p", 1.0 / len(scored)), order

        merged = sorted(scored, key=tie_order)
        info = {"temperature": dyn.get("temperature"),
                "gear": dyn.get("gear"),
                "circuitStatus": dyn.get("circuitStatus"),
                "openSkills": dyn.get("openSkills") or [],
                "scores": {k: (v or {}).get("p") for k, v in probs.items()},
                "rankedSkills": dyn.get("rankedSkills") or [],
                "evidenceSource": "session-mention-proxy",
                "selectionScope": "equal-keyword-score"}
        return merged, info
    except Exception:
        return scored, None


_VIBE_KOREAN_ARBITER_RANK = {
    "vibe-stop-halt": 500,
    "readonly-progress-status": 400,
    "brief-check": 300,
    "vibe-delegate-execute": 200,
    "journal-resume": 100,
}


_DIRECTIVE_ONLY_RE = re.compile(r"지시서\s*만|지시서(?:만|를)?\s*(?:써\s*(?:주|줘)|작성)")


def _vibe_korean_arbiter(scored, text: str = ""):
    """Apply stop > readonly-status > directive-only > delegate-execute > resume when competing Korean intents co-match."""
    ids = {e["id"] for _, _, e in scored}
    if text and _DIRECTIVE_ONLY_RE.search(text) and not (ids & {"vibe-stop-halt", "readonly-progress-status"}):
        scored = [item for item in scored if item[2]["id"] not in {"vibe-delegate-execute", "journal-resume"}]
    ranks = [_VIBE_KOREAN_ARBITER_RANK[e["id"]] for _, _, e in scored if e["id"] in _VIBE_KOREAN_ARBITER_RANK]
    if len(ranks) < 2:
        return scored
    top = max(ranks)
    return [
        item for item in scored
        if item[2]["id"] not in _VIBE_KOREAN_ARBITER_RANK or _VIBE_KOREAN_ARBITER_RANK[item[2]["id"]] == top
    ]


def _git_candidates(scored, text: str, commit_denied: bool):
    ids = {entry["id"] for _, _, entry in scored}
    if commit_denied:
        excluded = _GIT_WRITE_ROUTES
    elif "git-experience-recall" in ids and ids & _GIT_WRITE_ROUTES:
        excluded = ({"git-experience-recall"} if _GIT_COMMIT_REQUESTED.search(text)
                    else _GIT_WRITE_ROUTES)
    else:
        return scored
    return [item for item in scored if item[2]["id"] not in excluded]


def _uaw_field(root: Path, keys, chosen: Optional[str] = None,
               cached_only: bool = False):
    """반환 딕셔너리 주입용 uawDynamic 필드 (fail-soft → None)."""
    info = None
    try:
        import uaw_dynamic_skill_bridge as uaw
        cache = uaw.load_fresh_cache(root, skill_names=keys, allow_full=True) if cached_only else None
        if cached_only and (cache is None or cache.get("errors")):
            return None
        info = uaw.dynamic_field(keys, root=root, precomputed=cache)
    except Exception:
        return None
    if not info:
        return None
    if chosen:
        info["boltzmannScore"] = (info.get("scores") or {}).get(
            chosen, info.get("boltzmannScore"))
    return info


def _load_positive_stats(root: Path) -> dict:
    """Read cached patternReuse positive stats cleanly without scanning raw traces."""
    try:
        # Direct script execution only adds scripts/ to sys.path. The allocator
        # package imports scripts.orch before its own path bootstrap runs.
        if str(DEFAULT_ROOT) not in sys.path:
            sys.path.insert(0, str(DEFAULT_ROOT))
        from scripts.orch.dyn.adaptive_allocator import load_allocation_strategy
        strategy = load_allocation_strategy(repo_root=Path(root))
        reuse = strategy.get("patternReuse") if isinstance(strategy, dict) else None
        return reuse if isinstance(reuse, dict) else {}
    except Exception:
        return {}


def _vibe_router_fallback(root: Path, ask: str, router_cmd: str, reason: str) -> dict:
    """Resolve the read-only vibe-router fallback in-process, fail-soft and auditably."""
    meta = {
        "reason": reason,
        "command": router_cmd,
        "status": "not_run",
        "executionStatus": "NOT_RUN",
        "via": "command",
    }
    try:
        try:
            import demo1_vibe_skill_router as vibe_router
        except ImportError:
            from scripts import demo1_vibe_skill_router as vibe_router
        index_path = Path(root) / vibe_router.DEFAULT_INDEX
        if not index_path.is_file():
            meta["status"] = "unavailable"
            meta["errorType"] = "index-missing"
            return meta
        positive_stats = _load_positive_stats(Path(root))
        resolved = vibe_router.resolve(
            vibe_router.load_index(root, vibe_router.DEFAULT_INDEX),
            ask,
            root,
            positive_stats=positive_stats or None,
        )
        if isinstance(resolved, dict):
            meta["status"] = "error" if resolved.get("status") == "error" else "resolved"
            meta["via"] = resolved.get("via") or ("error" if resolved.get("status") == "error" else "match")
            for key in ("intent", "primary", "optional", "guards", "score", "access", "readOnly", "notes", "reason", "positiveTieBreak"):
                if key in resolved and resolved.get(key) is not None:
                    meta[key] = resolved.get(key)
            if resolved.get("status") == "error":
                meta["errorType"] = resolved.get("reason") or "router-error"
        return meta
    except Exception as exc:
        meta["status"] = "error"
        meta["errorType"] = type(exc).__name__
        return meta


def _analysis_candidates(root, ask, text, scored):
    """Resolve mixed requests using the index, preserving explicit command routes."""
    if not re.search(r"에이전트|스킬|세션", text):
        return scored, None
    if re.search(r"게임\s*스킬|지시서\s*만|랭킹.{0,12}(?:제외|금지|지\s*(?:마|말|않))", text):
        scored = [item for item in scored if item[2]["id"] != "uaw-bridge"]
    if (any(e["id"] != "session-friction-audit" for _, _, e in scored)
            or not re.search(r"로그(?!인)|성능|계량|실패|마찰|효율", text)):
        return scored, None
    if scored and not re.search(r"브라우저|채팅|지시서\s*만|지\s*(?:마|말|않)|제외|금지", text):
        return scored, None
    resolved = _vibe_router_fallback(root, ask, "", "session-analysis")
    if resolved.get("primary") == "demo1-session-friction-audit":
        if not scored:
            scored = [(-1, i, e) for i, e in enumerate(TRIGGERS)
                      if e["id"] == "session-friction-audit"]
        return scored, _router_fallback_route(root, resolved)
    if re.search(r"지시서\s*만|지\s*(?:마|말|않)|제외|금지", text):
        return [], None
    return scored, None


def _skydive_pick(root: Path, ask: str) -> Optional[dict]:
    # Drafts and quoted data can mention any static trigger. Never run their body.
    tagged = bool(re.search(r"\[SD[가-힣]+\]", ask))
    organizing = bool(re.search(r"정리|분류|색인|목록|보관|복원|되돌려|옮겨|\$organize-windows-dev-tools", ask))
    if not tagged and not organizing and not re.search(r"""[:：]|^\s*[>"'“‘\x60]""", ask):
        return None
    decision = {}
    try:
        try:
            import demo1_vibe_skill_router as router
        except ImportError:
            from scripts import demo1_vibe_skill_router as router
        if tagged or router.is_reference_only(ask):
            index = router.load_index(root, router.DEFAULT_INDEX) if tagged else {}
            decision = router.skydive_recommendation(index, ask, root) or {}
        elif organizing and (router._TOOLS_TARGET.search(ask) or router._TOOLS_EXPLICIT in ask):
            index = router.load_index(root, router.DEFAULT_INDEX)
            decision = router.windows_tools_recommendation(index, ask, root)
            if decision is None:
                return None
        else:
            return None
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError):
        decision = {"reason": "skydive-index-unavailable"}
    name = decision.get("primary")
    skill = _skill_info(root, name) if name else None
    ready = bool(skill and skill["frontmatterOk"])
    return {
        "schemaVersion": SCHEMA, "ask": "", "intent": decision.get("intent"),
        "skill": skill if ready else None, "verifiedExisting": ready,
        "primaryCommand": "", "fallbacks": [], "missingPaths": [],
        "readOnly": decision.get("readOnly", True), "executionStatus": "NOT_RUN",
        "preflight": {"status": "no-tool-needed" if ready else "held",
                      "nextCommand": None, "nextAction": "read-skill" if ready else "no-action",
                      "reason": decision.get("reason") or decision.get("via") or "skydive-entry"},
    }


def pick(root: Path, ask: str, for_agent: Optional[str] = None,
         uaw_cached_only: bool = True) -> dict:
    # [WHY 2026-11-10] fail-soft: 비문자열 ask는 빈 ask로 강등해 no-match
    # 폴백 경로를 그대로 탄다 (이전에는 .lower()/ask[:200]에서 크래시).
    if not isinstance(ask, str):
        ask = ""
    entry = _skydive_pick(root, ask)
    if entry is not None:
        return entry
    text = _norm(action_text(ask))
    commit_denied = bool(_GIT_COMMIT_DENIED.search(text))
    explicit_commit = bool(_GIT_COMMIT_REQUESTED.search(text))
    scoped = scoped_route(root, ask, text, explicit_commit=explicit_commit, denied_commit=commit_denied)
    if scoped:
        command = scoped.get("command", "")
        checks = scoped.get("checks", [])
        scripts = [item.split()[2] for item in [command, *(check["command"] for check in checks)] if item]
        missing = [path for path in scripts if not (root / path).is_file()]
        if missing:
            preflight = {"status": "unavailable", "reason": "primary-missing", "nextCommand": None,
                         "nextAction": "inspect-missing-primary", "missingPaths": missing}
        elif not command or scoped.get("status") == "held":
            preflight = {"status": scoped["status"], "reason": scoped["reason"], "nextCommand": None,
                         "nextAction": scoped["action"]}
        else:
            preflight = {}
        return {
            "schemaVersion": SCHEMA, "ask": ask[:200], "intent": scoped["intent"],
            "triggerId": scoped["intent"], "primaryCommand": command, "fallbacks": [],
            "routeMode": scoped.get("routeMode", "web-mcp" if scoped["intent"] == "github-commit-read" else "local-cli"),
            "holds": scoped.get("holds", []), "target": scoped.get("target"),
            "checks": checks, "heldIds": scoped.get("heldIds", 0), "syntaxHint": scoped.get("reason") or command,
            "missingPaths": missing, "skill": None, "verifiedExisting": bool(command) and not missing,
            "executionStatus": "NOT_RUN", **({"preflight": preflight} if preflight else {}),
        }
    text = requested_actions(text)
    if _GIT_MESSAGE_DRAFT.search(text) and not explicit_commit:
        return {
            "schemaVersion": SCHEMA, "ask": ask[:200], "intent": "commit-message-draft",
            "primaryCommand": "", "fallbacks": [], "missingPaths": [],
            "skill": None, "verifiedExisting": False, "executionStatus": "NOT_RUN",
            "preflight": {"status": "no-tool-needed", "nextAction": "draft-message",
                          "reason": "user asked for message text"},
        }
    scored = []
    for order, entry in enumerate(TRIGGERS):
        if entry.get("retired"):
            continue
        try:
            score = _match_count(_entry_matchers(entry), text)
        except Exception:
            # [WHY 2026-11-10] fail-soft: 깨진 트리거 하나가 전체 pick을
            # 죽이지 않는다 — 그 entry만 0점 처리하고 계속 진행한다.
            score = 0
        if score:
            scored.append((-score, order, entry))
    scored = _git_candidates(scored, text, commit_denied)
    scored, audit_route = _analysis_candidates(root, ask, text, scored)
    scored = _vibe_korean_arbiter(scored, text)
    scored.sort(key=lambda item: (item[0], item[1]))
    if not scored:
        # [WHY 2026-11-10] Zero-Miss Fallback: agent_tool_find 2차 탐색으로
        # intent: None 탈락 방지 및 에이전트 도구 원스톱 제공
        atf_error = None
        try:
            import agent_tool_find as atf
            found = None if commit_denied else atf.find(root, text, agent=for_agent)
            if found and found.get("toolId") and found.get("verifiedExisting"):
                tool_id = found["toolId"]
                cmd = _resolve_ask_cmd(found["command"], ask)
                uaw_dyn = _uaw_field(root, [tool_id],
                                     cached_only=uaw_cached_only)
                safe_ask = " ".join(ask.split()).replace('"', "'")[:60]
                router_fallback = {
                    **_vibe_router_fallback(root, ask, _resolve_ask_cmd(ROUTER_FALLBACK, ask), "static-no-match-atf-hit"),
                    "agentToolFind": {"status": "hit", "toolId": tool_id},
                }
                router_route = _router_fallback_route(root, router_fallback)
                return {
                    "schemaVersion": SCHEMA,
                    "ask": ask[:200],
                    "intent": router_route["intent"] or tool_id,
                    "triggerId": f"atf-{tool_id}",
                    "priority": "tier2-high-freq",
                    "frequencyRank": 15,
                    "skill": router_route["skill"],
                    "primaryCommand": cmd,
                    "routeMode": _route_mode(cmd),
                    "fallbacks": [
                        f"python -B scripts/agent_tool_find.py \"{safe_ask}\"",
                        _resolve_ask_cmd(ROUTER_FALLBACK, ask),
                    ],
                    "verifiedExisting": router_route["verifiedExisting"],
                    "executionStatus": "NOT_RUN",
                    "missingPaths": list(dict.fromkeys(router_route["missingPaths"])),
                    "syntaxHint": found.get("syntaxHint") or cmd,
                    "bridge": "agent_tool_find",
                    "matchStatus": "static-no-match-atf-hit",
                    "routerFallback": router_fallback,
                    **router_route["public"],
                    **({"uawDynamic": uaw_dyn} if uaw_dyn else {}),
                }
        except Exception as exc:
            atf_error = type(exc).__name__

        # [WHY 2026-10-25] Firepower-first routing: on a no-match ask, probe the
        # fallback ladder once and surface the first runnable command instead
        # of printing a dead primary path.
        fallback = _fallback_preflight(root, ask)
        uaw_dyn = _uaw_field(root, [(e.get("skill") or e["id"])
                                    for e in TRIGGERS],
                             cached_only=uaw_cached_only)
        router_cmd = _resolve_ask_cmd(ROUTER_FALLBACK, ask)
        router_fallback = _vibe_router_fallback(root, ask, router_cmd, "static-and-atf-no-match")
        router_fallback["agentToolFind"] = ({"status": "error", "errorType": atf_error} if atf_error else {"status": "no-verified-tool-match"})
        router_route = _router_fallback_route(root, router_fallback)
        missing_paths = list(dict.fromkeys([
            *(fallback.get("missingPaths") or []),
            *router_route["missingPaths"],
        ]))
        verified_existing = bool(fallback.get("verifiedExisting")) and router_route["verifiedExisting"]
        out = {
            "schemaVersion": SCHEMA, "ask": ask[:200],
            "intent": router_route["intent"],
            "skill": router_route["skill"], "priority": "unranked", "frequencyRank": 99,
            "matchStatus": "static-and-atf-no-match",
            "routerFallback": router_fallback,
            "primaryCommand": router_cmd,
            "routeMode": _route_mode(router_cmd),
            "fallbacks": [_resolve_ask_cmd(SCAN_FALLBACK, ask),
                          "python -B scripts/dot_tool_pick.py --table"],
            **fallback,
            **router_route["public"],
            **({"uawDynamic": uaw_dyn} if uaw_dyn else {}),
            "syntaxHint": (fallback["preflight"]["nextCommand"] or
                           fallback["preflight"]["nextAction"]),
        }
        out["verifiedExisting"] = verified_existing
        out["missingPaths"] = missing_paths
        return out
    # UAW can reorder equally matched candidates. Exact routes retain precedence.
    # Exact Spring-cycle actions outrank generic build/port routes and preserve their safety flags.
    spring_entry = min((item for item in scored if item[2].get("springAction")),
                       key=lambda item: item[1], default=None)
    scored, uaw_dyn = _uaw_reweight(root, scored, cached_only=uaw_cached_only)
    entry = (spring_entry or scored[0])[2]
    skill_name = entry.get("skill")
    skill_info = None
    skill_ok = True
    if skill_name:
        # [WHY 2026-11-10] is_file 1회 probe + OSError fail-soft — 깨진 root
        # 나 잠긴 경로에서도 pick이 죽지 않고 존재 없음으로 분류한다.
        skill_info = _skill_info(root, skill_name)
        skill_ok = skill_info["frontmatterOk"]
    missing = []
    # Optional integrations are reported by pick when absent during rollout.
    for p in [*(entry.get("check") or []), *entry.get("optionalCheck", [])]:
        try:
            if not _resolve_path(root, p).is_file():
                missing.append(p)
        except OSError:
            missing.append(p)

    entry_id = entry["id"]
    priority = entry.get("priority")
    if not priority:
        if entry_id in CORE_TIER1_IDS:
            priority = "tier1-core"
        elif entry_id in HIGH_FREQ_TIER2_IDS:
            priority = "tier2-high-freq"
        else:
            priority = "tier3-specialized"

    freq_rank = entry.get("frequencyRank") or (
        1 if priority == "tier1-core" else (10 if priority == "tier2-high-freq" else 30)
    )

    primary_cmd = entry["primary"]
    # Keep exact Devin commands and the trailer route's message-file dry run.
    if for_agent and not spring_entry and entry_id not in {"devin-dispatch", "devin-result", "git-experience-trailers"}:
        try:
            import agent_tool_find as atf
            for t in atf.TOOLS:
                if t["id"] == entry_id or (t.get("path") and t["path"] in primary_cmd):
                    cmd_map = t.get("cmd") or {}
                    if for_agent in cmd_map:
                        # [WHY 2026-11-26] e05/D14 Q3-2: 에이전트 변형이 원본의
                        # 플레이스홀더 인자(--label <topic> 등)를 버리지 않게 머지.
                        primary_cmd = _merge_agent_cmd(cmd_map[for_agent],
                                                       entry["primary"])
                        break
        except Exception:
            pass
    # [WHY 2026-11-26] e05: '<ask>' 리터럴을 내보내지 않는다 — remap 머지 후
    # 실제 ask를 채운다 (다른 <placeholder> 토큰은 문서화 계약으로 유지).
    if entry_id == "web-search" and for_agent == "agy":
        primary_cmd = entry["primary"].replace(" research --query ", " research --host antigravity --query ", 1)
    primary_cmd = _resolve_ask_cmd(primary_cmd, ask)

    chosen_key = entry.get("skill") or entry["id"]
    if uaw_dyn:
        uaw_dyn["boltzmannScore"] = (uaw_dyn.get("scores") or {}).get(
            chosen_key, uaw_dyn.get("boltzmannScore"))
    # For a matched route, never print an execution hint pointing at a file
    # already proven missing. Keep the configured mapping in the JSON for audit.
    normalized_command = primary_cmd.replace("\\", "/").casefold()
    absent_primary = [path for path in missing
                      if path.replace("\\", "/").casefold() in normalized_command]
    preflight = ({"status": "unavailable", "reason": "primary-missing", "nextCommand": None,
                  "nextAction": "inspect-missing-primary", "missingPaths": absent_primary}
                 if absent_primary else None)
    return {
        "schemaVersion": SCHEMA, "ask": ask[:200],
        "intent": entry["intent"], "triggerId": entry["id"],
        "priority": priority,
        "frequencyRank": freq_rank,
        "skill": skill_info,
        **(audit_route["public"] if audit_route else {}),
        "primaryCommand": primary_cmd,
        "routeMode": _route_mode(primary_cmd, entry),
        "fallbacks": [_resolve_ask_cmd(f, ask)
                      for f in (entry.get("fallbacks") or [])],
        **({"uawDynamic": uaw_dyn} if uaw_dyn else {}),
        **({"preflight": preflight} if preflight else {}),
        "verifiedExisting": skill_ok and not missing,
        # [WHY 2026-10-25] The selector recommends but never executes; the
        # explicit NOT_RUN stops callers from treating a suggestion as a run.
        "executionStatus": "NOT_RUN",
        "missingPaths": missing,
        "syntaxHint": preflight["reason"] if preflight else entry.get("syntax"),
    }


def cmd_table() -> int:
    print("| ask 예시 | intent | primaryCommand | skill |")
    print("|---|---|---|---|")
    examples = {
        "db-check": "DB 테이블/행 확인",
        "channel-io": "채널 읽기·ACK/DONE 게시",
        "devin-dispatch": "Devin에 작업 offload",
        "meta-display-restart": "Meta Display/18180 재기동·검증",
        "focus-live-smoke": "Focus Gemini/Luna 라이브 스모크",
        "lease-scope": "파일 scope lease",
        "coop-verify": "협동 compile/test 검증",
        "work-checkpoint": "소스 수정 전 checkpoint",
        "mrbd-visual-gate": "MRBD 600x600 실화면 검증",
        "memory-drift": "상주 결정/드리프트 확인",
        "notepad-db-pipeline": "DB vs 메모장 파이프라인 선택",
    }
    for e in TRIGGERS:
        intent = e["intent"] + (" (retired)" if e.get("retired") else "")
        print("| %s | `%s` | `%s` | %s |" % (
            examples.get(e["id"], intent), intent,
            e["primary"].replace("|", "\\|"),
            e["skill"] or "-"))
    return 0


def cmd_verify(root: Path) -> int:
    rows = []
    ok = True
    for e in TRIGGERS:
        if e.get("retired"):
            # [WHY 2026-11-25] 폐기 카탈로그 항목은 존재검증을 건너뛰고
            # 감사 행만 남긴다 — allOk에 영향 없음.
            rows.append({"trigger": e["id"], "retired": True,
                         "note": e.get("retiredNote")})
            continue
        for p in e.get("check") or []:
            try:
                exists = _resolve_path(root, p).is_file()
            except OSError:
                exists = False
            rows.append({"trigger": e["id"], "path": p, "exists": exists})
            ok = ok and exists
        sk = e.get("skill")
        if sk:
            md = _skill_md(root, sk)
            try:
                exists = md.is_file()
            except OSError:
                exists = False
            fm = _frontmatter_ok(md) if exists else False
            rows.append({"trigger": e["id"],
                         "path": ".agents/skills/%s/SKILL.md" % sk,
                         "exists": exists, "frontmatterOk": fm})
            ok = ok and exists and fm
    out = {"schemaVersion": SCHEMA, "action": "verify",
           "allOk": ok, "checks": rows}
    print(json.dumps(out, ensure_ascii=True, indent=1))
    return 0 if ok else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ask", nargs="?", default="")
    # [WHY 2026-10-25] --task 는 positional ask 의 정확한 별칭이다: Grok Bot
    # 기억·루틴·dot 지시서가 이미 `--task "<keywords>"` 형태를 출력하므로
    # 문서화된 호출이 exit 2(unrecognized)로 죽지 않게 그대로 받아들인다.
    ap.add_argument("--task", "--ask", metavar="ASK", default=None,
                    help="positional ask 의 정확한 별칭 (동시 지정 불가)")
    ap.add_argument("--text", action="store_true", help="한 줄 출력")
    ap.add_argument("--table", action="store_true", help="마크다운 트리거 표")
    ap.add_argument("--verify", action="store_true",
                    help="매핑된 도구/스킬 파일 존재+frontmatter 검증")
    ap.add_argument("--recipe", metavar="INTENT",
                    help="정답 1줄 명령 ('list' = 전체 레시피 표)")
    ap.add_argument("--list-recipes", action="store_true",
                    help="--recipe list 와 동일")
    ap.add_argument("--json", dest="as_json", action="store_true",
                    help="recipe 출력을 JSON으로 (ask 모드는 기본이 JSON)")
    ap.add_argument("--for", dest="for_agent", choices=["grok", "devin", "codex", "agy"],
                    help="에이전트별 맞춤 실행 명령 (grok/devin/codex/agy)")
    ap.add_argument("--uaw-refresh", dest="uaw_refresh",
                    action="store_true", default=False,
                    help="UAW 동적 가중치를 라이브 세션 스캔으로 갱신 "
                         "(기본: 신선 캐시만 읽는 cached-only fast path)")
    ap.add_argument("--no-uaw-refresh", dest="uaw_refresh",
                    action="store_false",
                    help="cached-only UAW 읽기 강제 (기본 동작과 동일)")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    if args.table:
        return cmd_table()
    if args.verify:
        return cmd_verify(root)
    if args.list_recipes or args.recipe is not None:
        return cmd_recipe(args.recipe if args.recipe is not None else "list",
                          args.as_json)
    # [WHY 2026-10-25] ask 해소: --task 와 positional 이 둘 다 오면 어느 쪽을
    # 쓸지 모호하므로 usage error(exit 2)로 명확히 거부한다. 하나만 오면
    # ask 하나로 해소해 기존 pick 경로를 그대로 타고, 둘 다 없으면 기존과
    # 동일한 빈-ask 오류로 떨어진다.
    if args.task is not None and args.ask:
        ap.error("--task 와 positional ask 는 동시에 지정할 수 없다")
    ask = args.task if args.task is not None else args.ask
    if not ask:
        ap.error("ask 텍스트가 필요하다 (--task/--table/--verify 중 하나)")
        return 2
    out = pick(root, ask, for_agent=args.for_agent,
               uaw_cached_only=not args.uaw_refresh)
    if args.text:
        sk = (out.get("skill") or {}).get("name") or "none"
        # [WHY 2026-10-25] Text output surfaces the probed nextCommand/nextAction
        # instead of the raw primary, so the printed run-line is always runnable.
        preflight = out.get("preflight") or {}
        detail = (" | availability=%s | execution=%s | next=%s" % (
            preflight["status"], out["executionStatus"], preflight["nextAction"])
            if preflight else " | execution=" + out["executionStatus"])
        command = preflight.get("nextCommand") if preflight else out.get("primaryCommand")
        guidance = "run: " + command if command else "action: " + preflight["nextAction"]
        hint = out.get("syntaxHint") if command else preflight["reason"]
        print("intent=%s | skill=%s | %s | hint: %s%s" % (
            out.get("intent"), sk, guidance,
            hint, detail))
        if command:
            for check in out.get("checks", []):
                print("check=%s | run: %s" % (check["intent"], check["command"]))
    else:
        print(json.dumps(out, ensure_ascii=True, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
