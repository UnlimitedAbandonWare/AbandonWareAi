#!/usr/bin/env python3
"""agent_tool_find.py — 자연어 한 줄 → 신규 에이전트 도구 실행 명령 (no --help guessing).

dot_tool_pick.py(작업→스킬·도구 라우팅)의 확장판: 최근 제작된 에이전트 실무
도구(agent_proc_inspect, agent_db_inspect, grokbot_tick_digest,
hermes_model_switch, memsync 등)를 Devin/GrokBot/Codex/agy가 --help 탐침
없이 자연어로 찾아 1줄 명령을 바로 얻는다. `--for <agent>`로 에이전트별
최적 호출 구문을 고른다.

Usage:
    python -B scripts/agent_tool_find.py "<query>"                     # JSON pick
    python -B scripts/agent_tool_find.py "<query>" --for devin         # 에이전트 맞춤 명령
    python -B scripts/agent_tool_find.py "<query>" --for grok --text   # 1줄 명령만 출력
    python -B scripts/agent_tool_find.py --list                        # 카탈로그 표
    python -B scripts/agent_tool_find.py --verify                      # 등록 경로 존재 확인

Exit codes: 0 ok (--verify 전부 존재 포함) / 2 usage / 3 --verify 누락 있음.
Master catalog doc: docs/agent-tooling/MULTI_AGENT_TOOLS_INDEX.md
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.agent-tool-find.v1"
SCRIPTS = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPTS.parent
AGENTS = ("grok", "devin", "codex", "agy")
CATALOG_DOC = "docs/agent-tooling/MULTI_AGENT_TOOLS_INDEX.md"
DOT_PICK = "python -B scripts/dot_tool_pick.py \"<task>\""

# --- 도구 카탈로그: keywords는 소문자 substring 매치, "re:" 접두사는 regex ----
# cmd.default = 공용 1줄 명령; 에이전트 키는 그 에이전트에 최적화된 변형.
#   grok : 채널 붙여넣기용 --md/짧은 출력 선호
#   devin: 디스패치 증거용 JSON + exit code 중시
#   codex: 기본 + syntax 힌트
#   agy  : 보수 운용 — 읽기 전용/status/dry-run 우선
TOOLS = [
    {
        "id": "proc-inspect",
        "tool": "agent_proc_inspect.py",
        "path": "scripts/agent_proc_inspect.py",
        "keywords": ["port", "who-owns", "who owns", "process", "proc",
                     "18180", "pid", "프로세스", "포트", "점유", "tree",
                     "deadpid", "restart loop", "doctor", "portscan",
                     "port conflict", "listening"],
        "summary": "프로세스/포트 원스톱 진단 (who-owns·ports·tree·doctor·loops·deadpid)",
        "cmd": {
            "default": "python -B scripts/agent_proc_inspect.py who-owns 18180",
            "grok": "python -B scripts/agent_proc_inspect.py who-owns 18180 --md",
            "devin": "python -B scripts/agent_proc_inspect.py who-owns 18180 --md",
            "codex": "python -B scripts/agent_proc_inspect.py who-owns 18180",
            "agy": "python -B scripts/agent_proc_inspect.py ports --listen",
        },
        "syntax": ("agent_proc_inspect.py who-owns <port> [--md] | ports "
                   "[--listen] | tree [--pid <pid>] [--depth <d>] | doctor | "
                   "loops [--min <n>] | deadpid  (cp949 안전, --json 기본)"),
        "output": "JSON(기본) 또는 --md 5줄 핸드오프 마크다운",
        "exits": "0 성공·발견 / 2 미발견·finding / 1 usage",
    },
    {
        "id": "db-inspect",
        "tool": "agent_db_inspect.py",
        "path": "scripts/agent_db_inspect.py",
        "keywords": ["db", "lmsdb", "h2", "rows", "row count", "db 상태",
                     "db 확인", "db lock", "잠금", "snapshot", "tables",
                     "디비", "db inspect", "db 점검"],
        "summary": "lmsdb/H2 진단 (파일·JVM 락·live HTTP + 에이전트 관심 테이블 행수)",
        "cmd": {
            "default": "python -B scripts/agent_db_inspect.py status",
            "grok": "python -B scripts/agent_db_inspect.py status --md",
            "devin": "python -B scripts/agent_db_inspect.py status",
            "codex": "python -B scripts/agent_db_inspect.py summary --md",
            "agy": "python -B scripts/agent_db_inspect.py status --no-probe",
        },
        "syntax": ("agent_db_inspect.py status [--no-probe] [--md] | summary "
                   "[--md] [--db-path <p>] [--via auto|file|live] "
                   "[--no-snapshot]  (SELECT only, 비밀 키 자동 마스킹)"),
        "output": "1줄 JSON 또는 --md ≤5줄 마크다운",
        "exits": "0 진단 완료 / 2 usage / 5 내부 실패",
    },
    {
        "id": "tick-digest",
        "tool": "grokbot_tick_digest.py",
        "path": "scripts/grokbot_tick_digest.py",
        "keywords": ["tick", "digest", "hourly", "grokbot hourly", "틱",
                     "다이제스트", "tick digest", "queue digest", "큐 요약",
                     "journal digest", "grokbot-hourly"],
        "summary": "GrokBot 헬퍼 레인 단일 소유자 시간별 틱 다이제스트 (저널·체크포인트·릴레이 큐 → grokbot-hourly/)",
        "cmd": {
            "default": "python -B scripts/grokbot_tick_digest.py --root .",
            "grok": "python -B scripts/grokbot_tick_digest.py --root .",
            "devin": "python -B scripts/grokbot_tick_digest.py --root . --dry-run",
            "codex": "python -B scripts/grokbot_tick_digest.py --root . --dry-run",
            "agy": "python -B scripts/grokbot_tick_digest.py --root . --dry-run",
        },
        "syntax": ("grokbot_tick_digest.py [--root .] [--state-dir <d>] "
                   "[--owner <o>] [--snapshot <json>] [--dry-run] "
                   "[--max-journals N] [--max-cycles N] [--max-lines N]  "
                   "(read-only 메타데이터, 명령 실행·네트워크·큐 변경 없음)"),
        "output": "data/agent-handoff/grokbot-hourly/ 아래 state.json·current_status.md·report.md (원자적 갱신)",
        "exits": "0 ok / 2 usage / 7 owner-conflict / 1 error",
    },
    {
        "id": "hermes-switch",
        "tool": "hermes_model_switch.py",
        "path": "scripts/hermes_model_switch.py",
        "keywords": ["hermes", "model switch", "ollama model", "gpu model",
                     "3090", "oom", "모델 교체", "모델 변경", "로컬 모델",
                     "hermes4", "hermes3", "qwen", "전원 스파이크", "vram"],
        "summary": "Hermes 로컬 GPU 기본 모델 안전 교체 (RTX 3090 OOM·전원 스파이크 크래시 예방)",
        "cmd": {
            "default": "python -B scripts/hermes_model_switch.py status",
            "grok": "python -B scripts/hermes_model_switch.py status",
            "devin": "python -B scripts/hermes_model_switch.py status",
            "codex": "python -B scripts/hermes_model_switch.py switch hermes4-14b",
            "agy": "python -B scripts/hermes_model_switch.py status",
        },
        "syntax": ("hermes_model_switch.py status | switch [hermes4-14b | "
                   "hermes3-8b | qwen3.5-9b | qwen3-coder-30b | <ollama name>]  "
                   "(config.yaml 자동 백업 후 교체)"),
        "output": "콘솔 텍스트: 현재 모델 + 프리셋 안전도 + Ollama 로드 상태",
        "exits": "0 ok / 1 switch 실패",
    },
    {
        "id": "memsync",
        "tool": "memsync.py",
        "path": "scripts/memsync.py",
        "keywords": ["memsync", "memory", "shared memory", "note", "ack",
                     "outbox", "공유 메모리", "메모리 싱크", "기억", "맞장구",
                     "memory_for", "dot_outbox", "grok inbox", "세션 기억"],
        "summary": "Grok Bot ↔ dot(Codex) 공유 메모리 (tick·note·ack·print·status)",
        "cmd": {
            "default": "python -B scripts/memsync.py tick --agent dot --print",
            "grok": "python -B scripts/memsync.py tick --agent grok --print",
            "devin": "python -B scripts/memsync.py status",
            "codex": "python -B scripts/memsync.py tick --agent dot --print",
            "agy": "python -B scripts/memsync.py status",
        },
        "syntax": ("memsync.py tick [--agent grok|dot|auto] [--session TAG] "
                   "[--print] | note --agent <a> --kind KIND --text \"...\" | "
                   "ack --agent <a> --id ID --verdict agree|disagree|question | "
                   "print --agent <a> | status"),
        "output": "stdout 다이제스트 + shared-memory/journal.jsonl·SHARED_MEMORY.md·MEMORY_FOR_{GROK,DOT}.md 갱신",
        "exits": "0 ok / 2 usage",
    },
    {
        "id": "worker-registry",
        "tool": "agent_worker_registry.py",
        "path": "scripts/agent_worker_registry.py",
        "keywords": ["worker", "workers", "registry", "spawn", "워커", "worker registry",
                     "retry-decision", "heartbeat", "worker blocked",
                     "worker error", "cause code", "agent_worker"],
        "summary": "멀티에이전트 워커 세션 레지스트리 (단일 JSON, cause code 필수, 재시도 정책 내장)",
        "cmd": {
            "default": "python -B scripts/agent_worker_registry.py list",
            "grok": "python -B scripts/agent_worker_registry.py status",
            "devin": "python -B scripts/agent_worker_registry.py status",
            "codex": "python -B scripts/agent_worker_registry.py status",
            "agy": "python -B scripts/agent_worker_registry.py list",
        },
        "syntax": ("agent_worker_registry.py register|heartbeat|instruct|"
                   "report|classify --state blocked|error --cause CODE | "
                   "retry-decision --id W | retry|close --id W | sweep "
                   "[--mark] | status [--id W] | list  (원자적 registry.json)"),
        "output": "JSON (decision·liveness·cause code 포함), data/agent-handoff/workers/registry.json",
        "exits": "0 ok / 2 usage·io / 3 not-found / 4 policy-refused",
    },
    {
        "id": "memory-primer",
        "tool": "grokbot_memory_primer.py",
        "path": "scripts/grokbot_memory_primer.py",
        "keywords": ["primer", "memory primer", "session start", "세션 시작",
                     "3-tier", "working memory", "프라이머", "컨텍스트 프라이머",
                     "lost-in-the-middle", "grokbot memory"],
        "summary": "GrokBot 세션 시작용 3-Tier 메모리 프라이머 (read-only, $0 로컬)",
        "cmd": {
            "default": "python -B scripts/grokbot_memory_primer.py",
            "grok": "python -B scripts/grokbot_memory_primer.py --format markdown --copy",
            "devin": "python -B scripts/grokbot_memory_primer.py --format json",
            "codex": "python -B scripts/grokbot_memory_primer.py --format markdown",
            "agy": "python -B scripts/grokbot_memory_primer.py --format text --antigravity",
        },
        "syntax": ("grokbot_memory_primer.py [--format markdown|text|json] "
                   "[--antigravity] [--max-chars 2500] [--copy] [--quiet]  (read-only)"),
        "output": "stdout 프라이머 (markdown/text/json), --copy 시 클립보드",
        "exits": "0 ok",
    },
    {
        "id": "skill-catalog",
        "tool": "grokbot_skill_catalog.py",
        "path": "scripts/grokbot_skill_catalog.py",
        "keywords": ["recipe", "skill catalog", "grokbot recipe", "레시피",
                     "handover", "핸드오버 레시피", "catalog match",
                     "skill match", "grokbot skill"],
        "summary": "GrokBot 핸드오버 레시피/스킬 카탈로그 (전체 팩 대신 매치 1개만 로드)",
        "cmd": {
            "default": "python -B scripts/grokbot_skill_catalog.py match \"<kw>\"",
            "grok": "python -B scripts/grokbot_skill_catalog.py match \"<kw>\"",
            "devin": "python -B scripts/grokbot_skill_catalog.py --json list",
            "codex": "python -B scripts/grokbot_skill_catalog.py list",
            "agy": "python -B scripts/grokbot_skill_catalog.py list",
        },
        "syntax": ("grokbot_skill_catalog.py list | match \"<kw>\" | "
                   "show <name> [--json]  (read-only, .agents/skills/"
                   "demo1-agy-directive-writer/references/grokbot-current/ 인덱스)"),
        "output": "레시피 표 또는 매치된 레시피 + 핵심 스텝 (--json 가능)",
        "exits": "0 ok / 2 usage",
    },
    {
        "id": "isolated-auth",
        "tool": "agent_isolated_auth_verify.py",
        "path": "scripts/agent_isolated_auth_verify.py",
        "keywords": ["auth verify", "isolated", "login verify", "인증 검증",
                     "격리 검증", "로그인 테스트", "auth test", "proto-open",
                     "browser auth", "isolated_pass", "계정 테스트"],
        "summary": "격리 인증 검증 러너 (무작위 계정 + 별도 포트, browser/http 모드, VIBE_OPEN 보조)",
        "cmd": {
            "default": "python -B scripts/agent_isolated_auth_verify.py --task <taskId> --mode auto",
            "grok": "python -B scripts/agent_isolated_auth_verify.py --task <taskId> --mode http --dry-run",
            "devin": "python -B scripts/agent_isolated_auth_verify.py --task <taskId> --owner devin --out <evidence-dir>",
            "codex": "python -B scripts/agent_isolated_auth_verify.py --task <taskId> --mode auto",
            "agy": "python -B scripts/agent_isolated_auth_verify.py --task <taskId> --dry-run",
        },
        "syntax": ("agent_isolated_auth_verify.py --task <taskId> [--owner "
                   "<o>] [--range 18200-18399] [--timeout-sec 900] [--out <dir>] "
                   "[--dry-run] [--mode auto|browser|http]  (18180~18182 보호 포트 회피)"),
        "output": "stdout 결과 JSON — verdict ISOLATED_PASS | DEFERRED_SECURITY | ISOLATED_FAIL | NOT_RUN",
        "exits": "0 ISOLATED_PASS·DEFERRED / 2 ISOLATED_FAIL / 3 NOT_RUN",
    },
    {
        "id": "recovery-status",
        "tool": "agent_recovery_status.py",
        "path": "scripts/agent_recovery_status.py",
        "keywords": ["recovery", "blocker", "lease blocked", "journal stuck",
                     "복구", "막힘", "stuck", "hold", "blocked",
                     "recovery status", "next action", "lease conflict"],
        "summary": "블로커/복구 원콜 요약 (리스·저널·nextActions; 5+ 명령 드릴 대체)",
        "cmd": {
            "default": "python -B scripts/agent_recovery_status.py status",
            "grok": "python -B scripts/agent_recovery_status.py status",
            "devin": "python -B scripts/agent_recovery_status.py status",
            "codex": "python -B scripts/agent_recovery_status.py status",
            "agy": "python -B scripts/agent_recovery_status.py status",
        },
        "syntax": ("agent_recovery_status.py status [--targets <json>] "
                   "[--skip-lease-scan] | guide --reason <rule> | observe-run "
                   "--run-id <id> < obs.json  (read-only, release/reclaim 없음)"),
        "output": "JSON — leases·journals·nextActions 필드",
        "exits": "0 ok(hold 포함) / 2 usage·subprocess",
    },
    {
        "id": "preflight",
        "tool": "agent_preflight.py",
        "path": "scripts/agent_preflight.py",
        "keywords": ["preflight", "session entry", "시작 전 점검", "프리플라이트",
                     "task entry", "before edit", "편집 전", "entry check",
                     "devicebus", "changeplane"],
        "summary": "에이전트 공용 작업 진입 프리플라이트 (deviceBus·저널·리스·changePlane·시그널 한 번에)",
        "cmd": {
            "default": "python -B scripts/agent_preflight.py",
            "grok": "python -B scripts/agent_preflight.py --agent grok",
            "devin": "python -B scripts/agent_preflight.py --agent devin",
            "codex": "python -B scripts/agent_preflight.py --agent codex",
            "agy": "python -B scripts/agent_preflight.py --offline-readonly",
        },
        "syntax": ("agent_preflight.py [--agent <a>] [--root .] "
                   "[--offline-readonly]  (read-only 관측 JSON, exit 0 항상)"),
        "output": "JSON 1개 — 관측 필드 전부 observation, 추측 없음",
        "exits": "0 항상(리포트 생성 불가 시만 비0)",
    },
    {
        "id": "work-pipeline",
        "tool": "agent_work_pipeline.py",
        "path": "scripts/agent_work_pipeline.py",
        "keywords": ["pipeline", "work plan", "brief plan", "phase plan",
                     "파이프라인", "작업 계획", "turn budget", "phase",
                     "done-check", "plan brief"],
        "summary": "붙여넣은 지시서 → 단계별 작업 계획 + 턴 예산 + 완료 주장 게이트",
        "cmd": {
            "default": "python -B scripts/agent_work_pipeline.py plan --brief-file <path>",
            "grok": "python -B scripts/agent_work_pipeline.py plan --brief-file <path> --summary plan.md",
            "devin": "python -B scripts/agent_work_pipeline.py plan --brief-file <path> --out plan.json",
            "codex": "python -B scripts/agent_work_pipeline.py plan --brief-file <path>",
            "agy": "python -B scripts/agent_work_pipeline.py done-check --task <taskId>",
        },
        "syntax": ("agent_work_pipeline.py plan --brief-file <p> | --brief "
                   "\"<text>\" [--out plan.json] [--summary plan.md] | update "
                   "--plan <json> --done <ids> | done-check [--task <id>] "
                   "[--text \"<claim>\"]"),
        "output": "JSON plan + markdown 요약 (phase class·턴 예산 포함)",
        "exits": "0 ok / 2 usage",
    },
    {
        "id": "vector-checkpoint",
        "tool": "check_vector_checkpoint_receipt.py",
        "path": "scripts/check_vector_checkpoint_receipt.py",
        "keywords": ["vector", "checkpoint", "receipt", "vector receipt",
                     "flush", "durable", "saveState", "벡터", "체크포인트",
                     "영수증", "ingest", "r1", "r2", "r3", "vector flush"],
        "summary": "벡터 체크포인트 영수증/무결성 진단 (P6 원칙 3: durable 영수증 없는 Checkpoint 전진 금지)",
        "cmd": {
            "default": "python -B scripts/check_vector_checkpoint_receipt.py --source-root .",
            "devin": "python -B scripts/check_vector_checkpoint_receipt.py --source-root .",
            "grok": "python -B scripts/check_vector_checkpoint_receipt.py --source-root .",
            "codex": "python -B scripts/check_vector_checkpoint_receipt.py --source-root .",
            "agy": "python -B scripts/check_vector_checkpoint_receipt.py --source-root .",
        },
        "syntax": "check_vector_checkpoint_receipt.py [--checkpoint <p>] [--jsonl <p>] [--receipts <p>] [--source-root .]",
        "output": "JSON 진단 결과 (violations, staticFindings)",
        "exits": "0 ok / 2 violations / 3 usage",
    },
    {
        "id": "router-consistency",
        "tool": "probe_front_router_consistency.py",
        "path": "scripts/probe_front_router_consistency.py",
        "keywords": ["router", "consistency", "query complexity", "classifier",
                     "gate", "라우터", "일관성", "복잡도", "gate divergence",
                     "model file flip", "jev rerank", "router consistency"],
        "summary": "프론트 라우터 및 쿼리 복잡도 일관성 프로브 (P6 원칙 4: 1차 분류 및 역할 분리)",
        "cmd": {
            "default": "python -B scripts/probe_front_router_consistency.py --root .",
            "devin": "python -B scripts/probe_front_router_consistency.py --root .",
            "grok": "python -B scripts/probe_front_router_consistency.py --root .",
            "codex": "python -B scripts/probe_front_router_consistency.py --root .",
            "agy": "python -B scripts/probe_front_router_consistency.py --root .",
        },
        "syntax": "probe_front_router_consistency.py [--root <dir>]",
        "output": "JSON 진단 결과 (static findings, mock rerank)",
        "exits": "0 ok / 2 findings / 3 usage",
    },
    {
        "id": "common-verifier",
        "tool": "common_verifier.py",
        "path": "scripts/common_verifier.py",
        "keywords": ["common verifier", "verifier", "adjudicate", "공통 검증",
                     "검증기", "원칙 1", "pass 검증", "spec verify",
                     "verified_pending_approval", "adjudicator"],
        "summary": "에이전트 독립 공통 검증기 (P6 원칙 1: PASS 증거 직접 실행 및 5대 차단 조건 검증)",
        "cmd": {
            "default": "python -B scripts/common_verifier.py verify --argv \"<cmd>\"",
            "devin": "python -B scripts/common_verifier.py verify --argv \"python -B scripts/test_example.py\"",
            "grok": "python -B scripts/common_verifier.py adjudicate --result <result.json>",
            "codex": "python -B scripts/common_verifier.py verify --spec <spec.json>",
            "agy": "python -B scripts/common_verifier.py adjudicate --result <result.json>",
        },
        "syntax": "common_verifier.py verify --spec <spec.json> | verify --argv \"<cmd>\" | adjudicate --result <res.json>",
        "output": "JSON 결과 + stdout 1줄 요약 (verified=.. verdict=..)",
        "exits": "0 VERIFIED_PENDING_APPROVAL / 2 blocked / 3 usage",
    },
    {
        "id": "devin-runner",
        "tool": "devin_runner.py",
        "path": "scripts/devin_runner.py",
        "keywords": ["devin runner", "devin status", "devin fleet", "devin queue",
                     "데빈 러너", "데빈 상태", "데빈 슬롯", "데빈 프리플라이트",
                     "devin preflight", "devin dispatch", "devin_runner"],
        "summary": "데빈 원스톱 러너, 디스패처, 모니터 (슬롯, RAM, 린트 프리플라이트)",
        "cmd": {
            "default": "python -B scripts/devin_runner.py status",
            "devin": "python -B scripts/devin_runner.py status",
            "grok": "python -B scripts/devin_runner.py status",
            "codex": "python -B scripts/devin_runner.py status",
            "agy": "python -B scripts/devin_runner.py status",
        },
        "syntax": "devin_runner.py status | preflight \"<brief>\" | dispatch \"<brief>\" | monitor | queue | reap",
        "output": "콘솔 요약 (<25줄) 또는 JSON",
        "exits": "0 ok / 1/2 error",
    },
    {
        "id": "fleet-pulse",
        "tool": "devin_fleet_pulse.py",
        "path": "scripts/devin_fleet_pulse.py",
        "keywords": ["fleet pulse", "devin pulse", "플릿 펄스", "데빈 심박",
                     "devin heartbeat", "hang watch", "fleet_pulse"],
        "summary": "데빈 플릿 전체 맥박 및 활성 작업/정체 상태 즉시 감시",
        "cmd": {
            "default": "python -B scripts/devin_fleet_pulse.py",
            "devin": "python -B scripts/devin_fleet_pulse.py --json",
            "grok": "python -B scripts/devin_fleet_pulse.py",
            "codex": "python -B scripts/devin_fleet_pulse.py",
            "agy": "python -B scripts/devin_fleet_pulse.py --json",
        },
        "syntax": "devin_fleet_pulse.py [--json]",
        "output": "요약 텍스트 또는 JSON",
        "exits": "0 ok",
    },
    {
        "id": "db-agent",
        "tool": "db_agent.py",
        "path": "scripts/db_agent.py",
        "keywords": ["db agent", "lmsdb preset", "db query", "db 테이블",
                     "db tables", "db_agent", "verify-admin", "db_agent.py"],
        "summary": "lmsdb H2 SELECT-only 동적 DB 질의/검증 (비밀키 자동 마스킹, 프리셋 제공)",
        "cmd": {
            "default": "python -B scripts/db_agent.py preset nova-focus|lens-settings|counts",
            "devin": "python -B scripts/db_agent.py preset nova-focus",
            "grok": "python -B scripts/db_agent.py preset counts",
            "codex": "python -B scripts/db_agent.py tables",
            "agy": "python -B scripts/db_agent.py verify-admin",
        },
        "syntax": "db_agent.py preset nova-focus|lens-settings|counts | tables | query \"<sql>\" | verify-admin",
        "output": "포맷된 텍스트 테이블 또는 JSON",
        "exits": "0 ok / 1 fail",
    },
    {
        "id": "vibe-commit",
        "tool": "agent_git_vibe_commit.py",
        "path": "scripts/agent_git_vibe_commit.py",
        "keywords": ["vibe commit", "safe commit", "git commit", "커밋",
                     "안전 커밋", "단일 커밋", "agent_git_vibe_commit", "vibe_commit"],
        "summary": "staged 시크릿 검사 통과 후 안전한 단일 로컬 커밋 수행",
        "cmd": {
            "default": "python -B scripts/agent_git_vibe_commit.py --path <p> --reason \"<why>\" --verify \"<how>\"",
            "devin": "python -B scripts/agent_git_vibe_commit.py --path <p> --reason \"<why>\" --verify \"<how>\"",
            "grok": "python -B scripts/agent_git_vibe_commit.py --path <p> --reason \"<why>\" --verify \"<how>\"",
            "codex": "python -B scripts/agent_git_vibe_commit.py --path <p> --reason \"<why>\" --verify \"<how>\"",
            "agy": "python -B scripts/agent_git_vibe_commit.py --path <p> --reason \"<why>\" --verify \"<how>\"",
        },
        "syntax": "agent_git_vibe_commit.py --path <path> --reason \"<why>\" --verify \"<how>\"",
        "output": "커밋 결과 stdout",
        "exits": "0 ok / 1 fail / 2 blocked",
    },
    {
        "id": "doc-tier",
        "tool": "doc_tier_check.py",
        "path": "scripts/doc_tier_check.py",
        "keywords": ["doc tier", "tier check", "문서 티어", "티어 검사",
                     "규칙 충돌", "t0", "t1", "t2", "doc_tier"],
        "summary": "T0(사용자 확정·코드 앵커) > T1 > T2 > T3 > T4 규칙 충돌 검증",
        "cmd": {
            "default": "python -B scripts/doc_tier_check.py",
            "devin": "python -B scripts/doc_tier_check.py",
            "grok": "python -B scripts/doc_tier_check.py",
            "codex": "python -B scripts/doc_tier_check.py",
            "agy": "python -B scripts/doc_tier_check.py",
        },
        "syntax": "doc_tier_check.py [--strict]",
        "output": "검증 결과 stdout",
        "exits": "0 ok / 1 violation",
    },
    {
        "id": "mrbd-gate",
        "tool": "mrbd_visual_gate.py",
        "path": "scripts/mrbd_visual_gate.py",
        "keywords": ["mrbd", "visual gate", "비주얼 게이트", "렌즈 검증",
                     "mrbd gate", "600x600", "screenshot", "mrbd_visual_gate"],
        "summary": "MRBD 렌즈 UI 비주얼 렌더 검증 (600x600 PNG 게이트)",
        "cmd": {
            "default": "python -B scripts/mrbd_visual_gate.py",
            "devin": "python -B scripts/mrbd_visual_gate.py",
            "grok": "python -B scripts/mrbd_visual_gate.py",
            "codex": "python -B scripts/mrbd_visual_gate.py",
            "agy": "python -B scripts/mrbd_visual_gate.py",
        },
        "syntax": "mrbd_visual_gate.py [--patch]",
        "output": "아티팩트 및 스크린샷 검증 결과",
        "exits": "0 통과 / 1/2 결함",
    },
]

_BY_ID = {t["id"]: t for t in TOOLS}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


# [WHY 2026-11-10] dot_tool_pick는 순수 substring이라 "teleport"가 "port"에
# 걸리는 오탐이 있었다 — 여기서는 ASCII 영숫자 양옆만 경계로 보는 커스텀
# boundary로 감싼다. 한글 인접(예: "점유하고")은 경계로 인정되고 "lmsdb" 속
# "db" 같은 단어 내부 매치는 차단된다.
_BOUNDARY = r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])"


def _match_count(entry: dict, text: str) -> int:
    keywords = entry.get("keywords") or []
    tool_id = entry.get("id", "").lower()
    tool_name = entry.get("tool", "").lower()
    score = 0
    if tool_id and tool_id in text:
        score += 15
    if tool_name and tool_name in text:
        score += 20
    for kw in keywords:
        if not isinstance(kw, str):
            continue
        if kw.startswith("re:"):
            try:
                if re.search(kw[3:], text, re.IGNORECASE):
                    score += 5
            except re.error:
                continue
        else:
            try:
                if re.search(_BOUNDARY % re.escape(kw.lower()), text,
                             re.IGNORECASE):
                    words = len(kw.split())
                    score += (words * 3) + 2
            except re.error:
                continue
    return score


def _agent_cmd(entry: dict, agent: str) -> str:
    cmds = entry.get("cmd") or {}
    return cmds.get(agent) or cmds.get("default") or ""


def _entry_missing(root: Path, entry: dict) -> list:
    return [entry["path"]] if not (root / entry["path"]).is_file() else []


def find(root: Path, query: str, agent: str = None) -> dict:
    """쿼리 최상위 도구를 골라 JSON dict를 돌려준다. 추천만 하고 실행은 안 한다."""
    text = _norm(query)
    scored = []
    for order, entry in enumerate(TOOLS):
        score = _match_count(entry, text)
        if score:
            scored.append((-score, order, entry))
    scored.sort(key=lambda item: (item[0], item[1]))
    agent = agent if agent in AGENTS else None
    if not scored:
        return {
            "schemaVersion": SCHEMA, "query": query[:200], "agent": agent,
            "toolId": None, "tool": None,
            "command": "python -B scripts/dot_tool_pick.py \"%s\""
                       % query[:80].replace('"', ""),
            "verifiedExisting": (DEFAULT_ROOT / "scripts/dot_tool_pick.py").is_file(),
            "executionStatus": "NOT_RUN",
            "missingPaths": [],
            "note": "no catalog match — 작업→스킬 라우팅은 dot_tool_pick.py가 SSOT",
        }
    entry = scored[0][2]
    missing = _entry_missing(root, entry)
    return {
        "schemaVersion": SCHEMA, "query": query[:200], "agent": agent,
        "toolId": entry["id"], "tool": entry["tool"], "path": entry["path"],
        "command": _agent_cmd(entry, agent or "default"),
        "agentCommands": {a: _agent_cmd(entry, a) for a in AGENTS},
        "summary": entry["summary"],
        "syntaxHint": entry["syntax"],
        "outputFormat": entry["output"],
        "exitCodes": entry["exits"],
        "verifiedExisting": not missing,
        "executionStatus": "NOT_RUN",
        "missingPaths": missing,
        "runnerUp": scored[1][2]["id"] if len(scored) > 1 else None,
        "catalogDoc": CATALOG_DOC,
    }


def cmd_list(agent: str = None) -> int:
    print("| toolId | tool | summary | command |")
    print("|---|---|---|---|")
    for entry in TOOLS:
        cmd = _agent_cmd(entry, agent or "default")
        print("| %s | %s | %s | `%s` |" %
              (entry["id"], entry["tool"], entry["summary"], cmd))
    return 0


def cmd_verify(root: Path) -> int:
    missing = []
    for entry in TOOLS:
        miss = _entry_missing(root, entry)
        missing.extend(miss)
        mark = "OK" if not miss else "MISSING"
        print("%-8s %s" % (mark, entry["path"]))
    doc = root / CATALOG_DOC
    print("%-8s %s" % ("OK" if doc.is_file() else "MISSING", CATALOG_DOC))
    if not doc.is_file():
        missing.append(CATALOG_DOC)
    if missing:
        print("MISSING=%d" % len(missing))
        return 3
    print("ALL_PRESENT=%d" % (len(TOOLS) + 1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("query", nargs="?", default=None,
                    help="자연어 작업/증상 한 줄")
    ap.add_argument("--for", dest="agent", choices=AGENTS, default=None,
                    help="에이전트별 맞춤 1줄 명령 선택")
    ap.add_argument("--text", action="store_true",
                    help="명령 한 줄만 출력 (JSON 대신)")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--list", action="store_true", help="카탈로그 표")
    ap.add_argument("--verify", action="store_true",
                    help="등록된 도구 파일·카탈로그 문서 존재 확인")
    ap.add_argument("--devin-guide", action="store_true",
                    help="데빈 전용 알고리즘 도구 사양 가이드 출력")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if args.verify:
        return cmd_verify(root)
    if getattr(args, "devin_guide", False):
        guide = root / "docs/agent-tooling/DEVIN_ALGORITHM_TOOLS_GUIDE.md"
        if guide.is_file():
            print(guide.read_text(encoding="utf-8", errors="replace"))
            return 0
        print("MISSING: %s" % guide)
        return 3
    if args.list:
        return cmd_list(args.agent)
    if not args.query:
        ap.print_usage()
        return 2
    result = find(root, args.query, args.agent)
    if args.text:
        print(result["command"])
        return 0
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
