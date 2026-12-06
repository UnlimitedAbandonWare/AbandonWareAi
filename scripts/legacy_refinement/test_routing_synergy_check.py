import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).with_name("routing_synergy_check.py")
REPO_ROOT = Path(__file__).resolve().parents[2]


def write_module(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


GOOD_JAVA = """
package com.example.lms.llm.gateway;

class FallbackAwareChatModel {
    private final java.util.Set<String> usedRoutes = new java.util.LinkedHashSet<>();

    Object route(ChatModel primary, ChatModel fallback) {
        com.abandonware.ai.addons.budget.TimeBudget parent = TimeBudgetContext.get();
        long remaining = parent == null ? 1000L : Math.min(1000L, parent.remainingMillis());
        try {
            return invokeModel(primary, remaining);
        } catch (RuntimeException ex) {
            if (ex.getMessage().contains("401") || ex.getMessage().contains("403")) {
                throw ex;
            }
            if (!usedRoutes.add("remote-openai-after-local-ollama")) {
                throw new IllegalStateException("route_cycle");
            }
            return invokeModel(fallback, remaining);
        }
    }
}
"""

GOOD_PYTHON = """
NON_RETRYABLE_STATUSES = frozenset({"401", "403", "429"})

def schedule_once(task, parent_deadline, seen, subprocess):
    remaining = max(1.0, parent_deadline - __import__("time").monotonic())
    status = str(task.get("httpStatus") or "")
    if status in NON_RETRYABLE_STATUSES:
        return {"action": "stop_no_retry", "status": status}
    if task["id"] in seen:
        return {"action": "dedup_in_flight"}
    seen.add(task["id"])
    return subprocess.run(["devin", "run", task["id"]], timeout=remaining)
"""

BAD_JAVA = """
package com.example.lms.llm.gateway;

class FallbackAwareChatModel {
    Object route(ChatModel primary, ChatModel fallback, int status) {
        for (int attempt = 0; attempt < 3; attempt++) {
            try {
                return invokeModel(primary);
            } catch (RuntimeException ex) {
                if (status == 401 || status == 403) {
                    continue;
                }
                if (status == 429) {
                    continue;
                }
                return invokeModel(fallback);
            }
        }
        com.abandonware.ai.addons.budget.TimeBudget child =
                new com.abandonware.ai.addons.budget.TimeBudget(30000L);
        return null;
    }
}
"""

BAD_PYTHON = """
def rerun_failed_agent(task, subprocess):
    while task.get("httpStatus") in (401, 403, 429):
        subprocess.run(["devin", "run", task["id"]], timeout=3600)
"""


def make_fixture(root: Path, java_text: str, python_text: str) -> None:
    write_module(root, "main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java", java_text)
    write_module(root, "scripts/orch/dyn/hybrid_router.py", python_text)


def load_module():
    sys.path.insert(0, str(SCRIPT.parent))
    import routing_synergy_check as module
    return module


def run_cli(root: Path) -> dict:
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--root", str(root), "--json"],
        capture_output=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_cli_json_reports_required_sections(tmp_path):
    make_fixture(tmp_path, GOOD_JAVA, GOOD_PYTHON)
    report = run_cli(tmp_path)
    assert report["schemaVersion"] == "awx.routing-synergy-check.v1"
    assert report["mode"] == "static-offline"
    assert report["filesScanned"]["total"] == 2
    for key in ("score", "stageCoverage", "divergenceCount"):
        assert key in report["gateConsistency"]
    for key in ("riskScore", "invocationSiteCount", "unguardedLoopInvocationCount"):
        assert key in report["duplicateCallRisk"]
    for key in ("java", "python", "overall"):
        assert 0.0 <= report["synergyScores"][key] <= 100.0
    assert 0.0 <= report["parentDeadlineCompliance"]["score"] <= 100.0
    assert 0.0 <= report["nonRetryCompliance"]["score"] <= 100.0


def test_bad_fixture_detects_gate_duplicate_deadline_and_nonretry_risks(tmp_path):
    make_fixture(tmp_path, BAD_JAVA, BAD_PYTHON)
    module = load_module()
    report = module.evaluate(tmp_path)
    ids = {finding["id"] for finding in report["findings"]}
    assert "nonretry.auth-retry" in ids
    assert "nonretry.rate-limit-retry" in ids
    assert "duplicate.unguarded-loop-invocation" in ids
    assert "deadline.fresh-child-budget" in ids
    assert "deadline.unbounded-fixed-timeout" in ids
    assert any(item.startswith("gate.") for item in ids)
    assert report["duplicateCallRisk"]["riskScore"] > 0
    assert report["nonRetryCompliance"]["score"] < 100.0
    assert report["parentDeadlineCompliance"]["score"] < 100.0


def test_good_fixture_scores_above_bad_fixture(tmp_path):
    good_root = tmp_path / "good"
    bad_root = tmp_path / "bad"
    make_fixture(good_root, GOOD_JAVA, GOOD_PYTHON)
    make_fixture(bad_root, BAD_JAVA, BAD_PYTHON)
    module = load_module()
    good = module.evaluate(good_root)
    bad = module.evaluate(bad_root)
    assert good["synergyScores"]["overall"] > bad["synergyScores"]["overall"]
    assert good["duplicateCallRisk"]["riskScore"] < bad["duplicateCallRisk"]["riskScore"]


def test_live_repo_scan_covers_core_java_and_python_modules():
    module = load_module()
    report = module.evaluate(REPO_ROOT)
    modules = set(report["modules"])
    assert "main/java/ai/abandonware/nova/orch/aop/LlmRouterAspect.java" in modules
    assert "main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java" in modules
    assert "main/java/com/example/lms/llm/gateway/ChatFallbackPolicy.java" in modules
    assert "scripts/subagent_router.py" in modules
    assert "scripts/orch/dyn/hybrid_router.py" in modules
    assert report["filesScanned"]["java"] >= 10
    assert report["filesScanned"]["python"] >= 5
    assert report["summary"]["findingCount"] == len(report["findings"])


def test_json_is_valid_and_deterministic_for_same_fixture(tmp_path):
    make_fixture(tmp_path, GOOD_JAVA, GOOD_PYTHON)
    first = run_cli(tmp_path)
    second = run_cli(tmp_path)
    assert first == second
