#!/usr/bin/env python3
"""launch_grokbot_move_absorption.py — Orchestrate Devin 20 + Codex SOL 6.1 Ultra 4 Swarm.

Absorbs all memory, skills, tools, and routines from grokbot-session-move-20261111.zip into demo-1.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[1]
HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff" / "grokbot-absorption-20261111"
HANDOFF_DIR.mkdir(parents=True, exist_ok=True)

DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"
AGY_DEVIN = REPO_ROOT / "scripts" / "agy_devin.py"
AGY_CODEX_SOL = REPO_ROOT / "scripts" / "agy_codex_sol.py"

DEVIN_TASKS = [
    {
        "topic": "skill-abara-probe-verify",
        "goal": "Verify and validate abara-probe-dynamic-prompt skill preflight and ensure dynamic prompt logic adheres to SWE-2",
        "files": ".agents/skills/abara-probe-dynamic-prompt/SKILL.md, .agents/skills/INDEX.md",
        "steps": "D1: abara-probe-dynamic-prompt SKILL.md 검증; D2: UAW 동적 프롬프트 리빌드 및 불확실성 감소 규약 검사; D3: 검증 결과 기록"
    },
    {
        "topic": "skill-memhub-channel-verify",
        "goal": "Verify and test demo1-memhub-ram-channel skill and 18790 port isolation from G2 launcher",
        "files": ".agents/skills/demo1-memhub-ram-channel/SKILL.md, docs/runbooks/MEMHUB_PORT_ISOLATION.md",
        "steps": "D1: memhub-ram-channel SKILL.md 검토; D2: 18790 포트 충돌 방지 및 RAM 허브 격리 규약 점검; D3: 결과 기록"
    },
    {
        "topic": "skill-headless-spec-verify",
        "goal": "Verify devin-cli-headless-spec skill for 20-slot parallel headless execution",
        "files": ".agents/skills/devin-cli-headless-spec/SKILL.md, docs/runbooks/DEVIN_HEADLESS_SPEC.md",
        "steps": "D1: devin-cli-headless-spec 명세 검토; D2: 헤드리스 spec-in exit-code-out 파이프라인 정합성 점검; D3: 결과 기록"
    },
    {
        "topic": "skill-port-aware-reload-verify",
        "goal": "Verify port-aware-reload skill and lock/guard/health check for fixed-port services (18180)",
        "files": ".agents/skills/port-aware-reload/SKILL.md, docs/runbooks/PORT_AWARE_RELOAD_GUIDE.md",
        "steps": "D1: port-aware-reload SKILL.md 검토; D2: 18180 재기동 락 및 헬스 체크 절차 점검; D3: 결과 기록"
    },
    {
        "topic": "skill-rebacktrack-got-verify",
        "goal": "Verify re-backtrack-got-sol61 skill with GOT judge node and SOL 6.1 Codex CLI",
        "files": ".agents/skills/re-backtrack-got-sol61/SKILL.md, docs/runbooks/RE_BACKTRACK_GOT_GUIDE.md",
        "steps": "D1: re-backtrack-got-sol61 SKILL.md 검토; D2: 역추적 심판 노드 및 SOL 6.1 연계 규약 점검; D3: 결과 기록"
    },
    {
        "topic": "agent-pool-bom-utf8-verify",
        "goal": "Verify UTF-8 BOM encoding and scope parsing in agent-pool/pool.ps1 to prevent scope_unproven",
        "files": "C:/Users/nninn/grokbot-tools/agent-pool/pool.ps1, var/grokbot-export-20261111/workspace/agent-pool/pool.ps1",
        "steps": "D1: pool.ps1 BOM 바이트(0xEF, 0xBB, 0xBF) 검증; D2: 한글 '수정 허용:' 정규식 파싱 테스트; D3: 결과 기록"
    },
    {
        "topic": "shared-profile-memory-ingest",
        "goal": "Ingest and structure 25 shared profile facts into data/agent-handoff/grokbot/shared_profile_20261111.md",
        "files": "data/agent-handoff/grokbot/shared_profile_20261111.md, docs/GROKBOT_BOT_RULES.md",
        "steps": "D1: 25개 공유 프로필 팩트 검토; D2: 데스크톱/Fold6 머신ID 및 모델 우선순위 최신화; D3: 결과 기록"
    },
    {
        "topic": "shared-journal-memory-ingest",
        "goal": "Ingest and structure 35 shared journal facts into data/agent-handoff/grokbot/shared_journal_20261111.md",
        "files": "data/agent-handoff/grokbot/shared_journal_20261111.md, docs/PROJECT_STATUS.md",
        "steps": "D1: 35개 공유 저널 팩트 검토; D2: TPC 퍼펙트 큐브 및 포트 리로드 이력 색인화; D3: 결과 기록"
    },
    {
        "topic": "memsync-tick-reconcile",
        "goal": "Reconcile Grok and dot memsync state and verify auto-ACK loop consistency",
        "files": "data/agent-handoff/MEMORY_FOR_DOT.md, data/agent-handoff/DOT_OUTBOX.md",
        "steps": "D1: memsync tick 상태 점검; D2: Grok 새 세션 신호 처리 및 맞장구(ACK) 정합성 확인; D3: 결과 기록"
    },
    {
        "topic": "perfect-cube-harness-verify",
        "goal": "Verify perfect-cube/cube.py 77-block library test harness and TPC-PERFECT-CUBE AGENTS.md block",
        "files": "C:/Users/nninn/grokbot-tools/perfect-cube/README.md, AGENTS.md",
        "steps": "D1: cube.py 오프라인 테스트 114개 결과 확인; D2: TPC-PERFECT-CUBE 블록 규약 대조; D3: 결과 기록"
    },
    {
        "topic": "toolkit-targeter-sync",
        "goal": "Verify C:/Users/nninn/grokbot-tools/toolkit-targeter/ doctor status and conditional trigger rules",
        "files": "C:/Users/nninn/grokbot-tools/toolkit-targeter/rules.json, C:/Users/nninn/grokbot-tools/toolkit-targeter/README.md",
        "steps": "D1: toolkit-targeter doctor 실행 점검; D2: 트리거 규칙 정합성 검사; D3: 결과 기록"
    },
    {
        "topic": "dsc-signal-collector-verify",
        "goal": "Verify DOT Signal Collector (DSC) observation mode and scoreboard consistency",
        "files": "C:/Users/nninn/grokbot-tools/dsc/README.md, C:/Users/nninn/grokbot-tools/dsc/config.json",
        "steps": "D1: DSC scoreboard 및 증분 독해 상태 점검; D2: observe 모드 안전성 확인; D3: 결과 기록"
    },
    {
        "topic": "coding-rules-ssot-sync",
        "goal": "Synchronize and audit coding-rules (COMMON, JAVA-SPRING, NESTJS-TS, PYTHON)",
        "files": "docs/agents-rules/coding-rules/INDEX.md, docs/agents-rules/coding-rules/COMMON.md",
        "steps": "D1: coding-rules 5개 문서 정합성 점검; D2: 다중 에이전트 소유권 및 주석 규약 확인; D3: 결과 기록"
    },
    {
        "topic": "18180-local-chat-probe",
        "goal": "Probe local 18180 /chat and /actuator/health endpoint and document HTTP status",
        "files": "docs/runbooks/RUNTIME_HEALTH_REPORT_20261111.md, docs/PRIMARY_SURFACE.md",
        "steps": "D1: http://127.0.0.1:18180/chat 로컬 응답 점검; D2: 18180 포트 소유 프로세스 상태 확인; D3: 결과 기록"
    },
    {
        "topic": "caddy-public-ssl-probe",
        "goal": "Probe public https://abandonwareai.kro.kr/chat reachability and Caddy auto-TLS status",
        "files": "docs/runbooks/CADDY_REVERSE_PROXY_REPORT.md, docs/PRIMARY_SURFACE.md",
        "steps": "D1: 공개 HTTPS 도메인 연결성 점검; D2: Caddy 리버스 프록시 및 인증서 갱신 상태 확인; D3: 결과 기록"
    },
    {
        "topic": "bot-roster-ingest",
        "goal": "Ingest and catalog 30 bots roster from var/grokbot-export-20261111/bots/ROSTER.md",
        "files": "data/agent-handoff/grokbot/BOT_ROSTER_20261111.md, docs/GROKBOT_MEMORY_INDEX.md",
        "steps": "D1: 30개 봇 역할 및 마지막 관측 시점 색인화; D2: 활성 봇과 대기 봇 분류; D3: 결과 기록"
    },
    {
        "topic": "routines-definitions-audit",
        "goal": "Audit routine definitions in var/grokbot-export-20261111/bots/routines/ and mark active vs retired",
        "files": "data/agent-handoff/grokbot/ROUTINES_AUDIT_20261111.md, var/grokbot-export-20261111/bots/routines/README.md",
        "steps": "D1: 11개 루틴 JSON 정의 분석; D2: UAW BOT 및 오케스트레이션 루틴 유효성 점검; D3: 결과 기록"
    },
    {
        "topic": "transcripts-action-items-audit",
        "goal": "Analyze recent bot transcripts and compile open action items into a unified ledger",
        "files": "data/agent-handoff/grokbot/OPEN_ACTION_ITEMS_20261111.md, var/grokbot-export-20261111/status/BOT_STATUS.md",
        "steps": "D1: 봇별 최근 대화 요약 분석; D2: ChatGPT OAuth 수동 로그인 및 지출 우선순위 쟁점 정리; D3: 결과 기록"
    },
    {
        "topic": "fleet-ram-governor-check",
        "goal": "Run devin-cap-governor inspection and verify 20 Devin sessions respect RAM limit",
        "files": "data/agent-handoff/devin-fleet-governor-20261111/STATUS.md, var/grokbot-export-20261111/workspace/devin-cap-governor/README.md",
        "steps": "D1: 여유 RAM(현재 ~35GB) 및 프로세스 수 측정; D2: Floor 6/Ceiling 20 상한 준수 확인; D3: 결과 기록"
    },
    {
        "topic": "full-absorption-synthesis",
        "goal": "Compile final comprehensive absorption ledger for grokbot-session-move-20261111",
        "files": "data/agent-handoff/grokbot-absorption-20261111/FINAL_ABSORPTION_REPORT.md, docs/PROJECT_STATUS.md",
        "steps": "D1: 20개 데빈 세션 및 4개 SOL 6.1 결과물 종합; D2: 메모리/스킬/도구/포트 흡수 완료 증거 문서화; D3: 종합 보고서 작성"
    }
]

SOL_TASKS = [
    {
        "id": "SOL-1",
        "title": "GrokBot Shared Memory & Rules SSOT Absorption",
        "prompt": """[SOL-1: GrokBot Shared Memory & Rules SSOT Absorption]
Analyze and verify the ingestion of the 60 shared memory facts (25 profile + 35 journal) from var/grokbot-export-20261111/memory/ into demo-1.
Verify alignment between:
1. User 2026-10-03 decision (Codex credit -> Paid API -> Free -> Ollama) vs configs/agent-api-spend-guard.yaml.
2. PC machineId (7dd2c567-8c78-46c0-8732-b129fbc48cae) and Fold6 (25ad65bf-0f02-4939-9edb-53c282a8388d).
3. Update recommendations for docs/GROKBOT_BOT_RULES.md and data/agent-handoff/DOT_MEMORY_PACK.md.
Provide concrete file:line evidence and a PASS/CAUTION verdict.
"""
    },
    {
        "id": "SOL-2",
        "title": "5 Missing Skills Architecture & Preflight Review",
        "prompt": """[SOL-2: 5 Missing Skills Architecture & Preflight Review]
Review the 5 newly installed skills from grokbot-session-move-20261111:
1. abara-probe-dynamic-prompt
2. demo1-memhub-ram-channel
3. devin-cli-headless-spec
4. port-aware-reload
5. re-backtrack-got-sol61
Verify they meet demo-1 UAW / SWE-2 / LangChain4j standards, respect STRICT_ZERO product source protection, and have zero secret leakage risk.
Confirm registration in .agents/skills/INDEX.md.
"""
    },
    {
        "id": "SOL-3",
        "title": "Tooling Safety & UTF-8 BOM Scope Parser Verification",
        "prompt": """[SOL-3: Tooling Safety & UTF-8 BOM Scope Parser Verification]
Audit the tooling scripts in C:/Users/nninn/grokbot-tools/ and workspace/:
1. Verify agent-pool/pool.ps1 UTF-8 BOM fix to ensure PowerShell 5.1 properly parses '수정 허용:' without scope_unproven failure.
2. Review perfect-cube/cube.py (TPC 77-block library + Thompson-sampling block picker) and TPC-PERFECT-CUBE block in AGENTS.md.
3. Review toolkit-targeter and DOT Signal Collector (DSC) observation mode.
Provide safety verdict and verification criteria.
"""
    },
    {
        "id": "SOL-4",
        "title": "Port Integrity, Memhub Conflict & Live Surface Audit",
        "prompt": """[SOL-4: Port Integrity, Memhub Conflict & Live Surface Audit]
Audit runtime ports and services on demo-1:
1. Port 18180: Verify local /chat and /actuator/health reachability.
2. Port 18790: Verify strict isolation between memhub RAM hub and G2 preview launcher to avoid port collision.
3. Caddy HTTPS: Verify SSL certificate status for abandonwareai.kro.kr.
4. Elevated reload runner: Confirm no permission errors block service reloads.
Report live evidence and operational recommendations.
"""
    }
]


def launch_codex_sol_tasks():
    print("=== Launching Codex SOL 6.1 Ultra (4 Slots) ===")
    sol_receipts = []
    for t in SOL_TASKS:
        tid = t["id"]
        title = t["title"]
        prompt = t["prompt"]
        print(f"[{tid}] {title}...")
        sol_dir = HANDOFF_DIR / "sol" / tid
        sol_dir.mkdir(parents=True, exist_ok=True)
        (sol_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
        
        # Dispatch via agy_codex_sol.py exec in background
        cmd = [
            sys.executable, "-B", str(AGY_CODEX_SOL), "exec", prompt,
            "--effort", "ultra", "--timeout", "300"
        ]
        log_file = sol_dir / "execution.log"
        with open(log_file, "w", encoding="utf-8") as f:
            proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT)
        
        sol_receipts.append({
            "slot": tid,
            "title": title,
            "pid": proc.pid,
            "log": str(log_file)
        })
        print(f"  -> Dispatched PID {proc.pid} | Log: {log_file}")
    
    (HANDOFF_DIR / "sol_fleet_receipt.json").write_text(json.dumps(sol_receipts, indent=2), encoding="utf-8")
    return sol_receipts


def launch_devin_tasks():
    print("\n=== Launching Devin SWE-2 (20 Slots) ===")
    devin_receipts = []
    for i, t in enumerate(DEVIN_TASKS, 1):
        topic = f"abs-d{i:02d}-{t['topic']}"
        goal = t["goal"]
        files = t["files"]
        steps = t["steps"]
        print(f"[D{i:02d}] {topic}...")
        
        cmd = [
            sys.executable, "-B", str(AGY_DEVIN), "launch",
            "--topic", topic,
            "--goal", goal,
            "--files", files,
            "--steps", steps
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        output_line = res.stdout.strip().split("\n")[-1] if res.stdout else "No stdout"
        brief_created = [l for l in res.stdout.split("\n") if "[BRIEF CREATED]" in l]
        brief_path = brief_created[0].replace("[BRIEF CREATED]", "").strip() if brief_created else "unknown"
        
        devin_receipts.append({
            "slot": f"D{i:02d}",
            "topic": topic,
            "goal": goal,
            "brief": brief_path,
            "exit_code": res.returncode,
            "last_output": output_line
        })
        print(f"  -> Exit {res.returncode} | Brief: {brief_path}")
        time.sleep(0.3)
    
    (HANDOFF_DIR / "devin_fleet_receipt.json").write_text(json.dumps(devin_receipts, indent=2, ensure_ascii=False), encoding="utf-8")
    return devin_receipts


def main():
    print(f"=== GrokBot Move Absorption Fleet Dispatch ({dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S KST')}) ===")
    sol_receipts = launch_codex_sol_tasks()
    devin_receipts = launch_devin_tasks()
    
    summary = {
        "timestamp": dt.datetime.now().isoformat(),
        "sol_count": len(sol_receipts),
        "devin_count": len(devin_receipts),
        "sol_slots": sol_receipts,
        "devin_slots": devin_receipts
    }
    (HANDOFF_DIR / "SWARM_SUMMARY.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[ALL DISPATCHED] Swarm Summary written to {HANDOFF_DIR / 'SWARM_SUMMARY.json'}")


if __name__ == "__main__":
    main()
