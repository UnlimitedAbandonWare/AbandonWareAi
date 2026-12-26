"""Privacy and coverage checks for the registered Desktop session analyzer."""

import json
import sys

import pytest

import agy_desktop_session_patterns as analyzer


@pytest.fixture
def registered_sample(tmp_path, monkeypatch):
    monkeypatch.setattr(analyzer.Path, "home", classmethod(lambda cls: tmp_path))
    marks = tmp_path / "marks"
    marks.mkdir()

    def register(number, lines):
        conversation = f"00000000-0000-0000-0000-{number:012d}"
        (marks / f"{conversation}.mark").touch()
        target = tmp_path / analyzer.BRAIN_PATH / conversation / analyzer.TRANSCRIPT_PATH
        target.parent.mkdir(parents=True)
        target.write_bytes(b"".join(
            (line if isinstance(line, bytes) else json.dumps(line).encode()) + b"\n"
            for line in lines
        ))
        return target

    return marks, register


def test_registered_usage_and_declared_work(registered_sample, capsys, monkeypatch):
    marks, register = registered_sample
    read_call = {"name": "read_file", "args": {"Path": "PRIVATE_SAMPLE_PATH", "StartLine": 1}}
    command_call = {"name": "run_command", "args": {
        "CommandLine": "git diff | rg PRIVATE_SAMPLE_COMMAND"}}
    register(1, [{
        "type": "PLANNER_RESPONSE", "status": "DONE",
        "input_tokens": 300, "output_tokens": 17, "cache_read_tokens": 500,
        "tool_calls": [read_call, read_call, command_call, command_call,
                       {"name": "mcp__PRIVATE_SAMPLE_SERVER"},
                       {"tool_name": "PRIVATE_SAMPLE_UNKNOWN"}, {"args": {}}, None],
    }, {
        "type": "PLANNER_RESPONSE", "status": "DONE",
        "input_tokens": False, "output_tokens": 0, "cache_read_tokens": -1,
        "tool_calls": [{"name": "read_file",
                        "args": {"Path": "PRIVATE_SAMPLE_PATH", "StartLine": 2}}],
    }, {"type": "TOOL_RESULT", "status": "ERROR", "input_tokens": 9999},
        {"type": "USER_INPUT", "content": "<USER_REQUEST>PRIVATE_SAMPLE_PROMPT</USER_REQUEST>"}])
    register(2, [{"type": "PLANNER_RESPONSE", "tool_calls": [read_call, command_call]}])
    monkeypatch.setattr(sys, "argv", ["analyzer", "--marks-dir", str(marks)])
    assert analyzer.main() == 0
    result = capsys.readouterr()
    counts = json.loads(result.out)
    assert "PRIVATE_SAMPLE" not in result.out + result.err
    assert counts["registered"] == counts["read"] == 2
    assert counts["user_steps"] == 1
    assert counts["tool_calls"]["read_file"] == 4
    assert counts["tool_calls"]["run_command"] == 3
    assert counts["other_tool_calls"] == {
        "mcp_prefixed": 1, "unclassified": 1, "missing_name": 2}
    assert counts["repeated_identical_calls"] == {"read_file": 1, "run_command": 1}
    assert counts["command_mentions"]["git"] == counts["command_mentions"]["rg"] == 3
    assert counts["records_with_error_status"] == 1
    assert counts["planner_usage"] == {
        "records": 3,
        "input_tokens": {"sum": 300, "records": 1},
        "output_tokens": {"sum": 17, "records": 2},
        "cache_read_tokens": {"sum": 500, "records": 1},
    }


def test_tail_excludes_prior_usage_and_keeps_coverage(registered_sample):
    marks, register = registered_sample
    complete = {"type": "PLANNER_RESPONSE", "input_tokens": 19}
    target = register(3, [{"type": "PLANNER_RESPONSE", "input_tokens": 400,
                           "content": "x" * 300}, complete, b"{"])
    max_bytes = len(json.dumps(complete).encode()) + 13
    counts = analyzer.aggregate(marks, 7, 24, max_bytes)
    assert counts["read"] == counts["files_cut"] == counts["cut_records"] == 1
    assert counts["bytes_read"] == max_bytes < target.stat().st_size
    assert counts["invalid_records"] == 1
    assert counts["planner_usage"]["records"] == 1
    assert counts["planner_usage"]["input_tokens"] == {"sum": 19, "records": 1}
    assert counts["planner_usage"]["output_tokens"] == {"sum": 0, "records": 0}


def test_declared_calls_match_only_contiguous_model_tool_steps(registered_sample):
    marks, register = registered_sample
    register(1, [
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 10,
         "tool_calls": [
             {"name": "read_file", "args": {"Path": "fixture.txt"}},
             {"name": "run_command", "args": {"CommandLine": "Write-Output 'Get-ChildItem'"}},
             {"name": "update_focus"},
             {"name": "schedule"},
             {"name": "unknown_private_tool"},
         ]},
        {"type": "GENERIC", "source": "MODEL", "step_index": 11, "status": "DONE"},
        {"type": "GENERIC", "source": "MODEL", "step_index": 12, "status": "ERROR"},
        {"type": "GENERIC", "source": "MODEL", "step_index": 13, "status": "DONE"},
        {"type": "GENERIC", "source": "MODEL", "step_index": 14, "status": "RUNNING"},
        {"type": "GENERIC", "source": "MODEL", "step_index": 15, "status": "DONE"},
        {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "step_index": 16, "status": "DONE",
         "content": "Get-ChildItem was mentioned here too"},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 20,
         "tool_calls": [{"name": "read_file"}, {"name": "run_command"}]},
        {"type": "GENERIC", "source": "MODEL", "step_index": 22, "status": "DONE"},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 30,
         "tool_calls": [{"name": "schedule"}]},
        {"type": "GENERIC", "source": "SYSTEM", "step_index": 31, "status": "DONE"},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 40,
         "tool_calls": [{"name": "update_focus"}]},
        b"{",
        {"type": "GENERIC", "source": "MODEL", "step_index": 41, "status": "DONE"},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 50,
         "tool_calls": [{"name": "read_file"}]},
    ])
    register(2, [{"type": "GENERIC", "source": "MODEL", "step_index": 51, "status": "DONE"}])
    counts = analyzer.aggregate(marks, 7, 24, 524288)
    assert counts["tool_step_statuses"] == {
        "read_file": {"done": 1},
        "run_command": {"error": 1},
        "update_focus": {"done": 1},
        "schedule": {"running": 1},
        "unclassified": {"done": 1},
    }
    assert "unknown_private_tool" not in json.dumps(counts)
    assert counts["tool_calls"]["schedule"] == counts["tool_calls"]["update_focus"] == 2
    assert counts["other_tool_calls"]["unclassified"] == 1
    assert counts["tool_declarations_without_step"] == 5
    assert counts["command_mentions"]["get-childitem"] == 1


def test_metadata_coverage_distinguishes_marks_turns_and_unregistered_upper_bound(registered_sample, tmp_path):
    marks, register = registered_sample
    register(1, [{"type": "PLANNER_RESPONSE", "status": "DONE"}])
    register(2, [{"type": "PLANNER_RESPONSE", "status": "DONE"}])
    first = "00000000-0000-0000-0000-000000000001"
    turn_only = "00000000-0000-0000-0000-000000000099"
    unregistered_recent = "00000000-0000-0000-0000-000000000003"
    unregistered_empty = "00000000-0000-0000-0000-000000000004"
    (marks / f"{first}.json").touch()
    (marks / f"{turn_only}.0.turn").touch()
    brain = tmp_path / analyzer.BRAIN_PATH
    recent_transcript = brain / unregistered_recent / analyzer.TRANSCRIPT_PATH
    recent_transcript.parent.mkdir(parents=True)
    recent_transcript.write_bytes(b"")
    (brain / unregistered_empty).mkdir(parents=True)

    counts = analyzer.aggregate(marks, 7, 24, 524288)

    assert counts["markFiles"] == 3
    assert counts["turnTicketFiles"] == 1
    assert counts["validRegisteredConversations"] == counts["registered"] == 2
    assert counts["brainUuidDirs"] == 4
    assert counts["brainDirsWithTranscript"] == 3
    assert counts["brainRecentTranscripts"] == 3
    assert counts["unregisteredRecentTranscriptsUpperBound"] == 1
    assert counts["projectRelevantUnregistered"] == "unknown-not-inspected"
    assert counts["read"] == 2


def test_neon_session_model_profile_buckets(registered_sample):
    marks, register = registered_sample
    register(10, [
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "model": "gemini-4-neon-xhigh",
         "input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 500, "tool_calls": []},
    ])
    register(11, [
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "model": "gemini-4-neon-high",
         "input_tokens": 80, "output_tokens": 10, "cache_read_tokens": 300, "tool_calls": []},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "model": "gemini-4-hydrogen-high",
         "input_tokens": 40, "output_tokens": 5, "cache_read_tokens": 100, "tool_calls": []},
    ])
    register(12, [
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "model": "gemini-4-neon-high",
         "input_tokens": 50, "output_tokens": 5, "cache_read_tokens": 100, "tool_calls": []},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "model": "gemini-4-carbon-high",
         "input_tokens": 50, "output_tokens": 5, "cache_read_tokens": 100, "tool_calls": []},
    ])
    counts = analyzer.aggregate(marks, 7, 24, 524288)
    profs = counts["session_model_profiles"]
    assert profs["neon_only"]["sessions"] == 1
    assert profs["mixed_neon_hydrogen"]["sessions"] == 1
    assert profs["mixed_multi_planner"]["sessions"] == 1
    assert profs["other"]["sessions"] == 0
    assert profs["hydrogen_only"]["sessions"] == 0
    assert sum(b["sessions"] for b in profs.values()) == 3

