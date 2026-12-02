#!/usr/bin/env python3
"""Launch remaining 5 Devin sessions with 8-second safety delay."""
import subprocess
import time
import sys

remaining_sessions = [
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
    print(f"Launching {len(remaining_sessions)} remaining Devin sessions with 8s gap...")
    for i, s in enumerate(remaining_sessions, 1):
        cmd = [
            sys.executable, "-B", "scripts/agy_devin.py", "launch",
            "--topic", s["topic"],
            "--goal", s["goal"],
            "--files", s["files"],
            "--steps", s["steps"]
        ]
        print(f"\n[{i}/{len(remaining_sessions)}] Launching {s['topic']}...")
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        for line in (res.stdout + res.stderr).splitlines():
            if "Assigned RunDir:" in line or "Verdict:" in line or "ERROR" in line:
                print("  " + line.strip())
        print(f"  Exit code: {res.returncode}")
        if i < len(remaining_sessions):
            print("  Waiting 8 seconds for singleton lock to clear...")
            time.sleep(8)

if __name__ == "__main__":
    main()
