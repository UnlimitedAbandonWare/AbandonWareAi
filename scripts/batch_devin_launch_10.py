#!/usr/bin/env python3
"""Batch launch 10 Devin sessions for GrokBot tool optimization."""
import subprocess
import time
import sys
from pathlib import Path

sessions = [
    {
        "topic": "memsync-concurrency-opt",
        "goal": "memsync 동시성 락 및 비동기 쓰기 원자성 최적화",
        "files": "scripts/memsync.py",
        "steps": "D1: memsync.py 파일 락 및 원자적 쓰기 로직 보강; D2: memsync tick 정상 동작 및 회귀 테스트 통과 확인; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "grokbot-tick-digest-speed",
        "goal": "grokbot_tick_digest 파싱 속도 개선 및 역직렬화 예외 캐싱",
        "files": "scripts/grokbot_tick_digest.py, scripts/test_grokbot_tick_digest_revisions.py",
        "steps": "D1: grokbot_tick_digest.py 파싱 예외 핸들링 및 다이제스트 캐시 최적화; D2: test_grokbot_tick_digest_revisions.py 회귀 테스트 통과 확인; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "codex-lane-quota-atomic",
        "goal": "codex_lane_quota 다중 프로세스 슬롯 획득/반환 원자성 강화",
        "files": "scripts/codex_lane_quota.py, scripts/test_codex_lane_quota.py",
        "steps": "D1: codex_lane_quota.py 슬롯 락 및 고아 슬롯 자동 회수 로직 최적화; D2: test_codex_lane_quota.py 테스트 통과 확인; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "codex-checkpoint-scanner-perf",
        "goal": "codex_work_checkpoint 정규식/AST 파서 속도 2배 최적화 및 바이너리 조기 제외",
        "files": "scripts/codex_work_checkpoint.py, scripts/test_codex_work_checkpoint.py",
        "steps": "D1: codex_work_checkpoint.py 정규식 컴파일 사전 캐싱 및 스캔 경로 최적화; D2: test_codex_work_checkpoint.py 테스트 통과 확인; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "checkpoint-doctor-diagnostics",
        "goal": "checkpoint_doctor 진단 리포트 JSON 규격화 및 복구 안내 고도화",
        "files": "scripts/checkpoint_doctor.py",
        "steps": "D1: checkpoint_doctor.py 에러 진단 분류(AST/시크릿/권한) 및 JSON 출력 지원; D2: checkpoint_doctor.py 실행 검증; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "checkpoint-fp-autoflow-whitelist",
        "goal": "checkpoint_fp_autoflow 오탐 탐지 패턴 정밀화 및 필터 최적화",
        "files": "scripts/checkpoint_fp_autoflow.py, scripts/test_checkpoint_fp_autoflow.py",
        "steps": "D1: checkpoint_fp_autoflow.py 안전 문자열 화이트리스트 및 매칭 엔진 최적화; D2: test_checkpoint_fp_autoflow.py 테스트 통과 확인; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "grok-agy-memory-bridge-indexing",
        "goal": "grok_to_agy_memory_bridge 대용량 인덱스 캐싱 및 검색 속도 향상",
        "files": "scripts/grok_to_agy_memory_bridge.py",
        "steps": "D1: grok_to_agy_memory_bridge.py 세션 인덱스 로딩 메모리 캐싱 및 검색 최적화; D2: search/prompts 명령 동작 검증; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "server-trace-digest-streaming",
        "goal": "server_trace_digest 대용량 로그 스트리밍 청크 파서 최적화",
        "files": "scripts/server_trace_digest.py, scripts/test_server_trace_digest.py",
        "steps": "D1: server_trace_digest.py 제너레이터 기반 청크 파싱 및 메모리 절감 구현; D2: test_server_trace_digest.py 테스트 통과 확인; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "grokbot-trace-thumb-fingerprint",
        "goal": "grokbot_trace_thumb 스택트레이스 핑거프린트 생성 및 중복 에러 압축 최적화",
        "files": "scripts/grokbot_trace_thumb.py, scripts/test_grokbot_trace_thumb.py",
        "steps": "D1: grokbot_trace_thumb.py 해시 정규화 및 에러 압축 최적화; D2: test_grokbot_trace_thumb.py 테스트 통과 확인; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    },
    {
        "topic": "g2-agent-probe-robustness",
        "goal": "g2_agent_probe 및 g2_confirm_owner 타임아웃 견고화 및 단일 JSON 반환 표준화",
        "files": "scripts/g2_agent_probe.ps1, scripts/g2_confirm_owner.ps1",
        "steps": "D1: g2_agent_probe.ps1 및 g2_confirm_owner.ps1 소켓 타임아웃 및 예외 처리 강화; D2: PowerShell 파이프라인 에러 없이 JSON 출력 검증; D3: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 보고 후 종료"
    }
]

def main():
    print(f"Starting batch launch of {len(sessions)} Devin sessions...")
    launched = []
    for i, s in enumerate(sessions, 1):
        cmd = [
            sys.executable, "-B", "scripts/agy_devin.py", "launch",
            "--topic", s["topic"],
            "--goal", s["goal"],
            "--files", s["files"],
            "--steps", s["steps"]
        ]
        print(f"\n[{i}/{len(sessions)}] Launching {s['topic']}...")
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = res.stdout + res.stderr
        assigned_run = "UNKNOWN"
        for line in out.splitlines():
            if "Assigned RunDir:" in line:
                assigned_run = line.split("Assigned RunDir:")[1].strip()
            elif "Verdict:" in line:
                print("  " + line.strip())
            elif "ERROR" in line:
                print("  " + line.strip())
        print(f"  Result: returncode={res.returncode}, RunDir={assigned_run}")
        launched.append({"topic": s["topic"], "run": assigned_run, "code": res.returncode, "goal": s["goal"]})
        time.sleep(1.5)

    print("\n=== Launch Summary ===")
    for item in launched:
        print(f"{item['topic']}: code={item['code']}, RunDir={item['run']}")

if __name__ == "__main__":
    main()
