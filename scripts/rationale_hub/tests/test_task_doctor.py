# -*- coding: utf-8 -*-
"""pytest -q scripts/rationale_hub/tests/test_task_doctor.py

Fixture-injected only: the PowerShell sampler is faked, so these tests never
touch the real task scheduler.  task_doctor itself is read-only diagnostics.
"""
import importlib
import json
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parents[1]


@pytest.fixture()
def td():
    sys.path.insert(0, str(HUB))
    sys.modules.pop("task_doctor", None)
    return importlib.import_module("task_doctor")


def mk(name="X", state="Ready", result=0, last="2026-11-10T02:00:00+09:00",
       next_="2026-11-10T03:00:00+09:00", actions=None, triggers=None):
    return {"name": name, "state": state, "last": last, "result": result,
            "next": next_, "triggers": triggers or ["MSFT_TaskTimeTrigger"],
            "actions": actions if actions is not None else
            [{"execute": r"C:\Windows\System32\cmd.exe", "arguments": "/c ok.cmd",
              "script": r"C:\ok\ok.cmd", "exe_exists": True, "script_exists": True}]}


def ps_of(payload):
    """Fake injectable PowerShell: returns canned JSON, records the call."""
    calls = []

    def fake(script, timeout=60):
        calls.append(script)
        return json.dumps(payload)
    fake.calls = calls
    return fake


def test_missing_script_file_is_launcher_missing(td):
    t = mk(name="AWX_ChatGPT_OAuth_Keepalive", result=1, next_="",
           actions=[{"execute": r"C:\Windows\System32\cmd.exe", "arguments": "/c missing.cmd",
                     "script": r"C:\gone\oauth_keepalive.cmd", "exe_exists": True, "script_exists": False}])
    d = td.diagnose(t)
    assert d["classification"] == "LAUNCHER_MISSING" and "oauth_keepalive.cmd" in d["reason"]


def test_missing_execute_is_launcher_missing(td):
    t = mk(result=1, actions=[{"execute": r"C:\gone\run.exe", "arguments": "",
                               "script": None, "exe_exists": False, "script_exists": None}])
    assert td.diagnose(t)["classification"] == "LAUNCHER_MISSING"


def test_result_zero_is_ok(td):
    assert td.diagnose(mk(result=0))["classification"] == "OK"


def test_running_and_never_run_results_are_ok(td):
    assert td.diagnose(mk(result=267009, state="Running"))["classification"] == "OK"
    assert td.diagnose(mk(result=267011, last="", next_=""))["classification"] == "OK"


def test_already_running_refusal(td):
    d = td.diagnose(mk(name="MemHubWaveRunner", result=0x800710E0, state="Running"))
    assert d["classification"] == "ALREADY_RUNNING" and d["result_hex"] == "0x800710E0"


def test_signed_int32_result_is_normalized(td):
    d = td.diagnose(mk(result=0x800710E0 - 0x100000000))
    assert d["classification"] == "ALREADY_RUNNING" and d["result_hex"] == "0x800710E0"


def test_semantic_exit_one_with_future_run(td):
    d = td.diagnose(mk(name="GrokBot-HashVerify", result=1))
    assert d["classification"] == "SEMANTIC_EXIT" and "exit 1" in d["reason"]


def test_oneshot_stale_when_no_next_run(td):
    d = td.diagnose(mk(name="awx-rag-limited-1f25bd92b1", result=1, next_=""))
    assert d["classification"] == "ONESHOT_STALE"


def test_unknown_nonzero_is_real_failure(td):
    d = td.diagnose(mk(name="AiDealWatcher-TlsGateway", result=0x80070002))
    assert d["classification"] == "REAL_FAILURE"


def test_doctor_uses_injected_ps_and_returns_rows(td):
    payload = [mk(name="A", result=0), mk(name="B", result=1, next_="")]
    fake = ps_of(payload)
    rows = td.doctor(ps=fake)
    assert fake.calls and len(rows) == 2
    by_name = {r["name"]: r["classification"] for r in rows}
    assert by_name == {"A": "OK", "B": "ONESHOT_STALE"}
    assert rows[0]["classification"] == "ONESHOT_STALE"  # failures sort first
    json.dumps(rows)  # serializable


def test_every_row_has_fix_and_owner(td):
    for res in (1, 0x800710E0, 0x80070002):
        d = td.diagnose(mk(result=res, next_="" if res == 1 else "x"))
        assert d["fix"] and d["owner"]


def test_result_table_covers_known_codes(td):
    for k in (0, 1, 267009, 267011, 0x800710E0):
        assert k in td.RESULT_TABLE
