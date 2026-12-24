import json
from pathlib import Path

import pytest

import dot_tool_pick as picker


ROOT = Path(__file__).resolve().parents[1]
ID1 = "20261221-120000-test-first-abcdef"
ID2 = "brief-abcdef0123456789abcdef01"
REPORT = "data/agent-handoff/devin-fixture/report.md"
RUNNER = "python -B scripts/devin_runner.py result"
FLEET = "python -B scripts/devin_fleet_orchestrate.py validate"
OFFLOAD = "python -B scripts/devin_offload_cli.py"


def pick(ask):
    return picker.pick(ROOT, ask, for_agent="codex")


def commands(row):
    return " ".join([row["primaryCommand"], *row["fallbacks"],
                     row.get("preflight", {}).get("nextCommand") or "",
                     *(item["command"] for item in row.get("checks", []))]).strip()


@pytest.mark.parametrize("ask", [
    "데빈 지시서만 써줘. 실제로 제출하지 마.",
    "Only draft a Devin brief for 'devin dispatch'. Do not submit it.",
    'Draft a Devin directive titled "devin dispatch and git commit".',
    "Write a Devin brief, don't actually run devin dispatch.",
])
def test_devin_directive_is_a_draft(ask):
    row = pick(ask)
    assert row["intent"] == "devin-brief-draft"
    assert not commands(row)
    assert row["executionStatus"] == "NOT_RUN"


@pytest.mark.parametrize("ask", [
    "github 최신 커밋 읽고 보고서",
    "Read the latest GitHub commit on branch commit and write a report.",
    'Read the latest GitHub commit on branch "git commit" and report.',
])
def test_github_read_is_never_commit(ask):
    row = pick(ask)
    assert row["intent"] == "github-commit-read"
    assert "conditional_local_git" not in commands(row)
    assert "agent_git_vibe_commit" not in commands(row)


def test_explicit_actions_still_route():
    assert "devin_runner.py dispatch" in commands(pick("queue a devin offload PASTE_DEVIN brief"))
    assert "conditional_local_git.py" in commands(pick("review commit history, then commit owned paths"))
    assert "conditional_local_git.py" in commands(pick("git commit"))


@pytest.mark.parametrize(("ask", "verb"), [
    (f"데빈 실행 ID {ID1}와 {ID2}의 결과를 조회해줘", "result"),
    (f"Devin result run IDs {ID1}, {ID2}, {ID1} only", "result"),
    (f"Check Devin status --run-id {ID1} --run-id {ID2}", "result"),
    (f"handoff report for devin result run-id {ID1} only", "result"),
])
def test_scoped_devin_reads_keep_every_id(ask, verb):
    row = pick(ask)
    ids = [ID1] if ID2 not in ask else [ID1, ID2]
    assert row["primaryCommand"] == f"{RUNNER} " + " ".join(ids)
    assert row["fallbacks"] == []


@pytest.mark.parametrize("ask", [
    "Devin result run-id example.run only",
    "Devin result run ids ../bad",
    "Check Devin status --run-id --watch",
    "handoff report format check",
    f"handoff report format check C:/{REPORT}",
    f"handoff report format check ../{REPORT}",
    f"handoff report format check {REPORT} and data/agent-handoff/devin-other/report.md",
])
def test_unsafe_or_missing_scope_is_held(ask):
    row = pick(ask)
    assert not commands(row)
    assert row["preflight"]["status"] == "held"


def test_format_is_one_safe_report_and_separate_from_result():
    query = f"python -B scripts/devin_report_gate.py --report \"{REPORT}\""
    row = pick(f"handoff report format check for {REPORT} only")
    assert row["primaryCommand"] == query
    assert row["fallbacks"] == []
    row = pick(f"Devin result run-id {ID1} and check report format for {REPORT}")
    assert row["primaryCommand"] == f"{RUNNER} {ID1}"
    assert row["checks"] == [{"intent": "handoff-report", "command": query}]
    assert row["fallbacks"] == []


@pytest.mark.parametrize(("ask", "command"), [
    ("Validate Devin plan for 1 independent task in plans/small.json",
     f'{OFFLOAD} plan-check --plan "plans/small.json"'),
    ("Validate Devin plan for 3 independent tasks in plans/small.json",
     f'{OFFLOAD} plan-check --plan "plans/small.json"'),
    ("Validate Devin plan for 4 tasks in plans/fleet.json",
     f'{FLEET} --plan "plans/fleet.json" --max-workers 20 --auto-route'),
    ("데빈 20개 작업 계획 검증 --plan plans/fleet.json",
     f'{FLEET} --plan "plans/fleet.json" --max-workers 20 --auto-route'),
    ("Validate existing Devin plan for 2 tasks in plans/fleet.json",
     f'{FLEET} --plan "plans/fleet.json" --max-workers 20 --auto-route'),
    ("Validate Devin plan for 3 tasks with dependencies in plans/fleet.json",
     f'{FLEET} --plan "plans/fleet.json" --max-workers 20 --auto-route'),
    ("Validate Devin plan for 1 pinned task in plans/fleet.json",
     f'{FLEET} --plan "plans/fleet.json" --max-workers 20 --auto-route'),
])
def test_plan_validation_is_sized_and_never_launches(ask, command, tmp_path):
    import re

    width = int(re.search(r"\d+", ask).group())
    plan = tmp_path / ("plans/small.json" if "small.json" in ask else "plans/fleet.json")
    plan.parent.mkdir()
    plan.write_text(json.dumps({"tasks": [{}] * width}), encoding="utf-8")
    row = picker.pick(tmp_path, ask)
    assert row["primaryCommand"] == command
    assert row["fallbacks"] == []


@pytest.mark.parametrize("ask", [
    "Validate Devin plan for 21 tasks in plans/fleet.json",
    "Validate Devin plan for 2 tasks in plans/a.json and plans/b.json",
    "Validate Devin plan for 2 tasks in ../plans/fleet.json",
])
def test_plan_scope_mismatch_or_overflow_holds(ask):
    row = pick(ask)
    assert not commands(row)
    assert row["preflight"]["status"] == "held"

def test_plan_file_count_disagreement_is_held(tmp_path):
    plan = tmp_path / "fleet.json"
    plan.write_text('{"tasks": [{}, {}, {}, {}]}', encoding="utf-8")
    row = picker.pick(tmp_path, "Validate Devin plan for 3 independent tasks --plan fleet.json")
    assert not commands(row)
    assert row["preflight"]["reason"] == "plan-task-count-mismatch"


@pytest.mark.parametrize("ask", [
    f"Devin results run IDs {ID1} {ID2}",
    f"데빈 실행 결과 {ID1}와 {ID2}를 확인해줘",
])
def test_neighbor_run_ids_are_preserved(ask):
    assert pick(ask)["primaryCommand"] == f"{RUNNER} {ID1} {ID2}"


def test_scoped_routes_are_passive_in_text_and_json(capsys):
    ask = f"Devin result run-id {ID1} and check report format for {REPORT}"
    assert pick(ask)["routeMode"] == "local-cli"
    assert picker.main(["--root", str(ROOT), "--text", "--task", ask]) == 0
    output = capsys.readouterr().out
    assert f"{RUNNER} {ID1}" in output
    assert f'--report "{REPORT}"' in output

def test_valid_id_survives_invalid_sibling():
    row = pick(f"Devin result run ids {ID1}, ../bad, {ID2}, {ID1}")
    assert row["primaryCommand"] == f"{RUNNER} {ID1} {ID2}"
    assert row["heldIds"] == 1


@pytest.mark.parametrize("ask", [
    "devin dispatch 없이 데빈 지시서만 작성해줘",
    "Devin dispatch 없이 scripts/dot_tool_pick.py만 검토해줘",
    "데빈 지시서만 작성하고 offload는 하지 마",
    "Devin dispatch 하지 말고 조회만 해줘",
    "데빈에게 위임하지 말고 지시서만 초안 작성해 줘",
])
def test_exclusions_also_filter_mixed_language_actions(ask):
    assert not commands(pick(ask))


def test_korean_markers_and_quoted_command_are_separate():
    row = pick(f'예시 "run-id {ID1}" 대신 실제 실행 ID는 {ID2}의 결과만 조회해 줘')
    assert row["primaryCommand"] == f"{RUNNER} {ID2}"


def test_only_valid_surface_survives_partial_request():
    out = pick(f"실행 ID {ID1} 결과 확인, 보고서 형식 확인")
    assert out["primaryCommand"] == f"{RUNNER} {ID1}"
    assert out["holds"][0]["intent"] == "handoff-report"
    out = pick(f"Devin result run-id broken and check report format for {REPORT}")
    assert "--report" in out["primaryCommand"] and out["holds"][0]["intent"] == "devin-result"
    assert "dispatch" in commands(pick("데빈에게 작업 위임해 줘"))
    assert pick("브라우저에서 UI를 확인해 줘")["routeMode"] == "browser"
    assert "$(" not in commands(pick("zzz unknown $(example)"))


@pytest.mark.parametrize("ask", [
    '"python -B scripts/db_agent.py tables"로 DB 확인은 하지 마',
    'Do not check DB rows.',
    '브라우저에서 UI 검증하지 말고 DB 확인도 하지 마',
])
def test_negative_actions_do_not_enter_ranking(ask):
    out = pick(ask)
    assert not commands(out)
    assert out["intent"] not in {"db-check", "browser-verify"}


def test_second_clause_can_request_an_independent_read():
    assert pick("DB 확인은 하지 말고 웹 검색해 줘")["intent"] == "web-search"
    assert pick("데빈 위임은 하지 말고 DB에서 rows 조회해 줘")["intent"] == "db-check"
    out = pick(f"보고서는 작성하지 말고 기존 결과만 확인해 줘. 실행 ID는 {ID1}")
    assert out["primaryCommand"] == f"{RUNNER} {ID1}"


def test_reading_one_report_does_not_request_format_gate():
    row = pick(f"Read handoff report {REPORT} only")
    assert row["target"] == REPORT
    assert row["preflight"]["nextAction"] == "read-file"
    assert not commands(row)
    assert not commands(pick(f"Read handoff report ../{REPORT} only"))
    assert not commands(pick("데빈 지시서 내용을 검토해 줘"))


@pytest.mark.parametrize("query", [
    f"실행 ID {ID1} 결과는 조회하지 말고 실행 ID {ID2} 결과만 확인해줘",
    f"실행 ID {ID1} 말고 {ID2} 결과만 확인해줘",
    f"Devin results run-id {ID2}, not run-id {ID1}",
    f"Devin results run-id {ID2} not run-id {ID1}",
    f"Check only Devin run ID {ID2}, excluding run ID {ID1} from the result.",
    f"Check Devin status for run IDs {ID2} and {ID1}, except {ID1}.",
    f"Check Devin result for run ID {ID2}, but skip run ID {ID1}.",
    f"Read Devin result for run ID {ID2} and {ID1}, but don't look up {ID1}.",
    f"데빈 결과 run ID {ID2}, {ID1}는 제외해.",
    f"데빈 결과 실행 ID {ID1} {ID2} 중 {ID2}만 확인해줘",
    f"실행 ID {ID2}, {ID1}는 제외하고 {ID2}만 조회해줘",
    f"예시: 실행 ID {ID1}. 실제 실행 ID {ID2} 결과만 확인",
])
def test_excluded_ids_are_never_recommended(query):
    assert commands(pick(query)) == f"{RUNNER} {ID2}"


def test_malformed_middle_id_and_example_clause():
    out = pick(f"데빈 실행 ID {ID1}, broken, {ID2} 결과를 확인해줘")
    assert out["primaryCommand"] == f"{RUNNER} {ID1} {ID2}" and out["heldIds"] == 1
    assert not commands(pick("예시: devin dispatch. 지시서만 작성해줘"))
