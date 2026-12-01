#!/usr/bin/env python3
"""scripts/local_llm_gpu_probe.py — Local LLM & Dual-GPU Gateway Observability Probe.

Probes local Ollama / OpenAI-compatible endpoints (ports 11434, 11435),
inspects available models, and queries GPU presence without exposing secrets.

Stdlib only.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone


def probe_ollama_endpoint(port: int = 11434, timeout: float = 1.5) -> dict:
    url = f"http://127.0.0.1:{port}/api/tags"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Agy-Probe/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            if response.status == 200:
                data = json.loads(response.read().decode("utf-8"))
                models = [m.get("name") for m in data.get("models", [])]
                return {"alive": True, "port": port, "models": models}
    except Exception as e:
        return {"alive": False, "port": port, "error": str(e)}
    return {"alive": False, "port": port}


def probe_gpu_hardware() -> dict:
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return {"available": False, "reason": "nvidia-smi not in PATH"}

    try:
        res = subprocess.run(
            [nvidia_smi, "--query-gpu=name,memory.total,memory.free,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if res.returncode == 0:
            gpus = []
            for line in res.stdout.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 4:
                    gpus.append({
                        "name": parts[0],
                        "memory_total_mb": parts[1],
                        "memory_free_mb": parts[2],
                        "utilization_pct": parts[3],
                    })
            return {"available": True, "count": len(gpus), "gpus": gpus}
    except Exception as e:
        return {"available": False, "error": str(e)}

    return {"available": False, "reason": "non-zero exit from nvidia-smi"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Local LLM & GPU Gateway Probe")
    parser.add_argument("--json", action="store_true", help="Output compact JSON")
    args = parser.parse_args(argv)

    ep_11434 = probe_ollama_endpoint(11434)
    ep_11435 = probe_ollama_endpoint(11435)
    gpu_info = probe_gpu_hardware()

    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "ollama_primary_11434": ep_11434,
        "ollama_secondary_11435": ep_11435,
        "gpu_hardware": gpu_info,
        "langchain4j_version_pin": "1.0.1",
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== Local LLM & GPU Gateway Probe ===")
        print(f"Ollama 11434: {'ALIVE (' + str(len(ep_11434.get('models', []))) + ' models)' if ep_11434.get('alive') else 'OFFLINE'}")
        print(f"Ollama 11435: {'ALIVE (' + str(len(ep_11435.get('models', []))) + ' models)' if ep_11435.get('alive') else 'OFFLINE'}")
        if gpu_info.get("available"):
            print(f"GPU Hardware: {gpu_info.get('count')} GPUs detected")
            for g in gpu_info.get("gpus", []):
                print(f" - {g['name']} | Free: {g['memory_free_mb']}MB / {g['memory_total_mb']}MB | Util: {g['utilization_pct']}%")
        else:
            print(f"GPU Hardware: Not detected ({gpu_info.get('reason', gpu_info.get('error'))})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
