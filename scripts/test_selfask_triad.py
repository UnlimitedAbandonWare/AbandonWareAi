"""Self-check for selfask_triad.py — synthetic branch answers only.

Run: python -B scripts/test_selfask_triad.py
Exit 0 = all cases behaved as expected; 1 = a case disagreed.

Uses per-run synthetic fixtures and a fake OAuth adapter. No provider calls.
"""
from __future__ import annotations

from argparse import Namespace
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import awx_codex_review_adapter as oauth
import selfask_triad as triad

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "selfask_triad.py"


def run_tool(*args: str) -> tuple[int, dict, str]:
    proc = subprocess.run(
        [sys.executable, "-B", str(TOOL), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT))
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[0])
    except (json.JSONDecodeError, IndexError):
        payload = {"stdout": proc.stdout[:300], "stderr": proc.stderr[:300]}
    return proc.returncode, payload, proc.stderr


def branch_md(marker: str | None = "M", cite: str | None = None,
              stance: str = "SUPPORT", tier: str = "T2") -> str:
    lines = ["## 1. finding"]
    if marker is not None:
        lines.append(f"task_received={marker}")
    lines += ["x", "## 2. evidence"]
    if cite:
        lines.append(f"- {cite} - ref")
    lines += ["## 3. uncertainty", "- none",
              "## 4. recommended next check", "- none",
              f"stance: {stance}", f"evidence_tier: {tier}"]
    return "\n".join(lines) + "\n"


def judge_case(root: Path, stem: str, stances: tuple[str, ...],
               lines: tuple[int, ...], tiers=("T2", "T2", "T2")):
    paths = []
    for index, (stance, line, tier) in enumerate(zip(stances, lines, tiers)):
        path = root / f"{stem}-{index}.md"
        if stance == "NOT_RUN":
            paths.append(stance)
        else:
            path.write_text(branch_md(cite=f"scripts/selfask_triad.py:{line}",
                                      stance=stance, tier=tier), encoding="utf-8")
            paths.append(str(path))
    return run_tool("judge", *paths, "--root", str(ROOT), "--marker", "M")


def legacy_cases(scratch: Path) -> list[tuple]:
    cases = []
    votes = []
    for axis in ("definer", "aliaser", "challenger"):
        (scratch / (axis + ".py")).write_text("# same underlying evidence\n", encoding="utf-8")
        vote = scratch / (axis + ".md")
        vote.write_text(branch_md(cite=axis + ".py:1"), encoding="utf-8")
        votes.append(str(vote))
    args = ["judge", *votes, "--root", str(scratch), "--require-independent-sources"]
    code, out, _ = run_tool(*args)
    cases.append(("copied-evidence-holds-policy-change",
                  code == 4 and out.get("distinctSupportingSources") == 1, out))
    (scratch / "challenger.py").write_text("# independent reproduction\n", encoding="utf-8")
    code, out, _ = run_tool(*args)
    cases.append(("distinct-evidence-permits-policy-change",
                  code == 0 and out.get("distinctSupportingSources") == 2, out))
    for axis, vote in zip(("definer", "aliaser", "challenger"), votes):
        summary = scratch / (axis + "-summary.md")
        summary.write_text(axis + " paraphrased the same original.\n", encoding="utf-8")
        Path(vote).write_text(branch_md(cite=summary.name + ":1"), encoding="utf-8")
    code, out, _ = run_tool(*args)
    cases.append(("paraphrased-summaries-require-primary-citations",
                  code == 4 and out.get("distinctSupportingSources") == 0, out))

    code, out, _ = judge_case(scratch, "q1", ("SUPPORT", "OPPOSE", "UNSURE"), (1, 1, 2))
    cases.append(("fixture-q1-ask-once", code == 3
                  and out.get("verdict") == "ASK_ONCE"
                  and len(out.get("conflicts", [])) >= 1, out))

    code, out, _ = judge_case(scratch, "q2", ("SUPPORT", "UNSURE", "SUPPORT"), (1, 2, 3))
    cases.append(("fixture-q2-auto", code == 0
                  and out.get("verdict") == "AUTO", out))

    code, out, _ = judge_case(scratch, "q3", ("SUPPORT", "OPPOSE", "UNSURE"), (1, 2, 3),
                              ("T2", "T1", "T2"))
    cases.append(("fixture-q3-hold", code == 4
                  and out.get("verdict") == "HOLD", out))

    code, out, _ = judge_case(scratch, "q-distinct-oppose", ("SUPPORT", "SUPPORT", "OPPOSE"), (1, 1, 2),
                              ("T2", "T2", "T2"))
    cases.append(("distinct-anchor-t2-counterexample-not-outvoted",
                  code == 4 and out.get("verdict") == "HOLD"
                  and "counterexample-opposition" in str(out.get("reason") or ""), out))

    # one branch NOT_RUN -> judged with remaining two, axis named
    code, out, _ = judge_case(scratch, "not-run", ("SUPPORT", "NOT_RUN", "SUPPORT"), (1, 2, 3))
    cases.append(("not-run-branch", code == 0
                  and out.get("verdict") == "AUTO"
                  and out.get("not_run") == ["aliaser"], out))

    td = scratch
    if td.is_dir():
        no_marker = td / "definer.md"
        no_marker.write_text(branch_md(marker=None), encoding="utf-8")
        good = td / "aliaser.md"
        good.write_text(branch_md(cite="scripts/selfask_triad.py:1"),
                        encoding="utf-8")
        good2 = td / "challenger.md"
        good2.write_text(branch_md(cite="scripts/selfask_triad.py:1"),
                         encoding="utf-8")
        code, out, _ = run_tool("judge", str(no_marker), str(good),
                                str(good2), "--root", str(ROOT))
        cases.append(("missing-marker-invalid",
                      code == 4 and out.get("verdict") == "HOLD"
                      and out.get("invalid") == ["definer"], out))

        bad_cite = td / "definer_bad.md"
        bad_cite.write_text(
            branch_md(cite="scripts/no_such_file_xyz.py:1"),
            encoding="utf-8")
        code, out, _ = run_tool("judge", str(bad_cite), str(good),
                                str(good2), "--root", str(ROOT))
        cases.append(("missing-cite-invalid",
                      code == 4 and out.get("verdict") == "HOLD"
                      and out.get("invalid") == ["definer"], out))

        oor = td / "definer_oor.md"
        oor.write_text(
            branch_md(cite="scripts/selfask_triad.py:999999"),
            encoding="utf-8")
        code, out, _ = run_tool("judge", str(oor), str(good), str(good2),
                                "--root", str(ROOT))
        cases.append(("cite-out-of-range-invalid",
                      code == 4 and out.get("verdict") == "HOLD", out))

        wrong_marker = td / "definer_wm.md"
        wrong_marker.write_text(branch_md(marker="OTHER"), encoding="utf-8")
        code, out, _ = run_tool("judge", str(wrong_marker), str(good),
                                str(good2), "--root", str(ROOT),
                                "--marker", "M")
        cases.append(("marker-mismatch-invalid",
                      code == 4 and out.get("verdict") == "HOLD", out))

        conflict = td / "conflict_case.md"
        conflict.write_text(
            branch_md(cite="scripts/selfask_triad.py:1",
                      stance="OPPOSE"), encoding="utf-8")
        code, out, _ = run_tool("judge", str(conflict), str(good),
                                str(good2), "--root", str(ROOT))
        cases.append(("conflict-detect-ask-once",
                      code == 3 and out.get("verdict") == "ASK_ONCE"
                      and any("selfask_triad.py:1" in c.get("anchor", "")
                              for c in out.get("conflicts", [])), out))
        no_cite = td / "definer_no_evidence.md"
        no_cite.write_text(branch_md().replace("\nx\n", "\nscripts/selfask_triad.py:1\n"),
                           encoding="utf-8")
        code, out, _ = run_tool("judge", str(no_cite), str(good), str(good2), "--root", str(ROOT))
        cases.append(("judge-requires-evidence-section-citation", code == 4
                      and out.get("invalid") == ["definer"] and out.get("supporters") == 2, out))

    td = scratch / "packet"
    td.mkdir()
    if td.is_dir():
        code, out, _ = run_tool("packet", "--question",
                                "is x wired?", "--paths", "a/b.java",
                                "--task", "compact-evidence-test",
                                "--out", td)
        pkt_dir = Path(out.get("packetDir", ""))
        cases.append(("packet-files", code == 0 and pkt_dir.is_dir()
                      and (pkt_dir / "definer.prompt.md").is_file()
                      and (pkt_dir / "aliaser.prompt.md").is_file()
                      and (pkt_dir / "challenger.prompt.md").is_file()
                      and "SELFASK-TRIAD-" in out.get("marker", "")
                      and "task_received=" + out.get("marker", "?")
                          in (pkt_dir / "definer.prompt.md").read_text(
                              encoding="utf-8"), out))
        # Bind the existing task flag and one timestamp to every branch;
        # delivery metadata must survive real CLI packet generation.
        prompts = [(pkt_dir / f"{role}.prompt.md").read_text(encoding="utf-8")
                   for role in ("definer", "aliaser", "challenger")
                   if (pkt_dir / f"{role}.prompt.md").is_file()]
        cases.append(("packet-task-time-binding",
                      len(prompts) == 3 and out.get("taskId") == "compact-evidence-test"
                      and all("taskId: compact-evidence-test" in p
                              and "packetGeneratedAtUtc: "
                                  + out.get("generatedAtUtc", "MISSING") in p
                              and "- a/b.java" in p for p in prompts), out))

    # rewrite: strong-evidence bypass when trigger absent and paths exist
    code, out, _ = run_tool("rewrite", "--question", "is x wired?",
                            "--paths", "scripts/selfask_triad.py")
    cases.append(("rewrite-bypass-strong-evidence", code == 0
                  and out.get("bypass") == "strong_evidence"
                  and out.get("rewritten") is False
                  and out.get("verdict") == "AUTO"
                  and out.get("subqueries") == [], out))

    # rewrite: explicit trigger fans out into the 3 UAW axes
    code, out, _ = run_tool("rewrite", "--question", "cache lock error",
                            "--trigger", "unexpected_red", "--json")
    axes = [s.get("axis") for s in out.get("subqueries", [])]
    cases.append(("rewrite-trigger-unexpected-red", code == 0
                  and out.get("rewritten") is True
                  and out.get("bypass") is None
                  and out.get("selfAskCount") == 3
                  and sorted(axes) == ["aliaser", "challenger", "definer"]
                  and all(s.get("query") for s in out["subqueries"]), out))

    # rewrite: zero_hit trigger emits expanded search queries
    code, out, _ = run_tool("rewrite", "--question", "spawn_agent timeout",
                            "--trigger", "zero_hit", "--json")
    cases.append(("rewrite-trigger-zero-hit", code == 0
                  and out.get("rewritten") is True
                  and out.get("selfAskCount") == 3
                  and len(out.get("subqueries", [])) == 3, out))

    # rewrite: --infer-trigger activates conditionally only on conflict/ambiguity/multi-hop
    code_clear, out_clear, _ = run_tool("rewrite", "--question", "Print current version string",
                                        "--infer-trigger", "--json")
    code_neg_conf, out_neg_conf, _ = run_tool("rewrite", "--question", "No port conflict. Print version.",
                                              "--infer-trigger", "--json")
    code_no_ev_conf, out_no_ev_conf, _ = run_tool(
        "rewrite", "--question", "No clear evidence of a conflict. Print version.",
        "--infer-trigger", "--json",
    )
    code_ko_verb_neg, out_ko_verb_neg, _ = run_tool(
        "rewrite", "--question", "포트 18180 충돌하지 않음",
        "--infer-trigger", "--json",
    )
    code_dup_paths, out_dup_paths, _ = run_tool(
        "rewrite", "--question", "Print version",
        "--paths", "scripts/selfask_triad.py,./scripts/selfask_triad.py,scripts/../scripts/selfask_triad.py",
        "--infer-trigger", "--json",
    )
    code_missing_paths, out_missing_paths, _ = run_tool(
        "rewrite", "--question", "Print version",
        "--paths", "nonexistent1.py,nonexistent2.py,nonexistent3.py",
        "--infer-trigger", "--json",
    )
    code_vs_dot, out_vs_dot, _ = run_tool("rewrite", "--question", "A vs. B latency check",
                                          "--infer-trigger", "--json")
    code_no_restart_conf, out_no_restart_conf, _ = run_tool(
        "rewrite", "--question", "No restart because of a conflict.",
        "--infer-trigger", "--json",
    )
    code_no_logs_but_conf, out_no_logs_but_conf, _ = run_tool(
        "rewrite", "--question", "No logs but conflict confirmed.",
        "--infer-trigger", "--json",
    )
    code_conf, out_conf, _ = run_tool("rewrite", "--question", "SOL 6.1 vs 6.2 혼재 및 반례 검증",
                                      "--infer-trigger", "--json")
    cases.append(("rewrite-conditional-infer-trigger",
                  code_clear == 0 and out_clear.get("rewritten") is False and out_clear.get("bypass") == "low_risk"
                  and code_neg_conf == 0 and out_neg_conf.get("rewritten") is False
                  and code_no_ev_conf == 0 and out_no_ev_conf.get("rewritten") is False
                  and code_ko_verb_neg == 0 and out_ko_verb_neg.get("rewritten") is False
                  and code_dup_paths == 0 and out_dup_paths.get("rewritten") is False
                  and code_missing_paths == 0 and out_missing_paths.get("rewritten") is False
                  and code_vs_dot == 0 and out_vs_dot.get("rewritten") is True and out_vs_dot.get("trigger") == "ambiguous_goal"
                  and code_no_restart_conf == 0 and out_no_restart_conf.get("rewritten") is True
                  and out_no_restart_conf.get("trigger") == "unexpected_red"
                  and code_no_logs_but_conf == 0 and out_no_logs_but_conf.get("rewritten") is True
                  and out_no_logs_but_conf.get("trigger") == "unexpected_red"
                  and code_conf == 0 and out_conf.get("rewritten") is True
                  and out_conf.get("triggerSource") == "inferred_risk",
                  {"clear": out_clear, "neg": out_neg_conf, "no_ev": out_no_ev_conf, "dup": out_dup_paths, "missing": out_missing_paths, "vs_dot": out_vs_dot, "no_restart_conf": out_no_restart_conf, "no_logs_but": out_no_logs_but_conf, "conf": out_conf}))
    return cases


class FakeOAuth:
    status_factory = None

    def __init__(self, *, references=None, failure=None, mutate=None, mutate_at=2, findings=None):
        self.calls = []
        self.references = references
        self.failure = failure
        self.mutate = mutate
        self.mutate_at = mutate_at
        self.findings = findings

    def run(self, review):
        self.calls.append(review)
        idx = len(self.calls) - 1
        if self.failure:
            return {"ok": False, "attemptCount": 1, "reason": self.failure}
        if idx == self.mutate_at and self.mutate:
            self.mutate()
        refs = self.references if self.references is not None else [f"line-{idx + 1}"]
        verdict, findings = (self.findings[idx] if self.findings is not None else
                             ("supported" if idx < 2 else "needs_changes", [{"evidenceIds": refs}]))
        return {"ok": True, "status": "completed", "attemptCount": 1,
                "model": oauth.REVIEW_PROFILES[review["reviewProfile"]],
                "verdict": verdict, "findings": findings}


def selective_cases(scratch: Path) -> list[tuple]:
    question = "Locate the helper without changing config."
    source = scratch / "source.py"
    original = "# positive\n# alternate\n# counterexample\n"
    source.write_text(original, encoding="utf-8")
    anchors = [f"source.py:{line}" for line in range(1, 4)]
    cases = []
    for mode, trigger, bypass in (("OFF", "multi_hop", "mode_off"),
                                  ("AUTO", None, "low_risk")):
        argv = ["run", "--question", question, "--mode", mode, "--evidence", anchors[0]]
        if trigger:
            argv += ["--trigger", trigger]
        code, out, _ = run_tool(*argv)
        cases.append((f"run-{mode.lower()}-bypass", code == 0
                      and out.get("dispatchCount") == 0 and out.get("selfAskCount") == 0
                      and out.get("bypass") == bypass and out.get("roles") == []
                      and out.get("selectedQuery") == question, out))

    code, out, _ = run_tool("rewrite", "--question", question)
    cases.append(("rewrite-default-low-risk", code == 0 and out.get("query") == question
                  and out.get("selfAskCount") == 0 and out.get("trigger") is None, out))

    for mode, trigger in (("AUTO", "multi_hop"), ("ON", None)):
        adapter = FakeOAuth()
        args = Namespace(question=question, paths="", mode=mode, trigger=trigger)
        with patch.object(oauth, "installed_adapter", return_value=adapter):
            out = triad.run_roles(triad.rewrite_payload(args), scratch, anchors)
        cases.append((f"run-{mode.lower()}-bounded-roles", out["dispatchCount"] == 3
                      and len({row["requestId"] for row in adapter.calls}) == 3
                      and len({row["changeSummary"] for row in adapter.calls}) == 3
                      and all(question in row["changeSummary"] and row["timeoutMs"] <= 25_000
                              for row in adapter.calls)
                      and [row["reviewProfile"] for row in adapter.calls] ==
                          ["selfask-positive", "selfask-negative", "selfask-counterexample"]
                      and [(row["requestedModel"], row["requestedEffort"]) for row in out["roles"][:-1]] ==
                          [("gpt-6-luna", "high"), ("gpt-6.2-sol", "medium"), ("gpt-6.2-sol", "high")]
                      and [row["perspective"] for row in out["roles"]]
                          == ["positive", "negative", "counterexample", "neutral"]
                      and out["roles"][-1]["attemptCount"] == 0
                      and len(out["judge"]["verifiedBranches"]) == 3, out))

    (scratch / "auth.json").write_text("synthetic fixture\n", encoding="utf-8")
    (scratch / "apikey.txt").write_text("synthetic fixture\n", encoding="utf-8")
    with patch.object(oauth, "installed_adapter", side_effect=AssertionError("must not dispatch")):
        out = triad.run_roles(triad.rewrite_payload(args), scratch,
                              ["source.py:99", "../source.py:1", "auth.json:1", "apikey.txt:1"])
    cases.append(("run-no-usable-input-fails-soft", out["dispatchCount"] == 0
                  and out["judge"]["verifiedBranches"] == [] and out["judge"]["verdict"] == "HOLD"
                  and out["fallbackReason"] == "no_verified_evidence"
                  and out["selectedQuery"] == question, out))

    linked = scratch / "linked.py"
    os.link(scratch / "apikey.txt", linked)
    cases.append(("outbound-evidence-rejects-hardlinks",
                  triad._source_evidence(scratch, ["linked.py:1"]) == [], {}))

    for label, adapter, expected_attempts in (
            ("unknown-id", FakeOAuth(references=["unknown"]), 3),
            ("source-changed", FakeOAuth(mutate=lambda: source.write_text("# changed\n", encoding="utf-8")), 3),
            ("source-changed-after-first-role",
             FakeOAuth(mutate=lambda: source.write_text("# changed\n", encoding="utf-8"), mutate_at=0), 1),
            ("transport-stops-fanout", FakeOAuth(failure="turn-failed"), 1)):
        source.write_text(original, encoding="utf-8")
        with patch.object(oauth, "installed_adapter", return_value=adapter):
            out = triad.run_roles(triad.rewrite_payload(args), scratch, anchors)
        cases.append((label, out["dispatchCount"] == expected_attempts
                      and len(adapter.calls) == expected_attempts
                      and out["judge"]["verifiedBranches"] == []
                      and out["judge"]["verdict"] == "HOLD"
                      and out["selectedQuery"] == question, out))
        if label == "source-changed-after-first-role":
            cases.append(("invalidated-receipts", out["fallbackReason"] == "source_evidence_invalidated"
                          and [row["attemptCount"] for row in out["roles"]] == [1, 0, 0, 0], out))
    return cases


def answer_selection_cases(scratch: Path) -> list[tuple]:
    source = scratch / "facts.py"
    source.write_text("ANSWER = 'blue'\nANSWER = 'green'\n", encoding="utf-8")
    args = Namespace(question="What is ANSWER?", paths="", mode="ON", trigger=None)
    anchors = ["facts.py:1", "facts.py:2"]
    blue = {"claim": "The first assignment sets ANSWER to blue.", "evidenceIds": ["line-1"]}
    green = {"claim": "The second assignment sets ANSWER to green.", "evidenceIds": ["line-2"]}
    cases = []
    for name, responses, expected in (
            ("corroborated-answer", [("supported", [blue])] * 3,
             {"text": blue["claim"], "citations": ["facts.py:1"]}),
            ("opposition-keeps-original", [("supported", [blue])] * 2 + [("needs_changes", [green])], None),
            ("divergent-answers-keeps-original", [("supported", [blue]), ("supported", [green]),
                                                 ("supported", [{**blue, "evidenceIds": ["line-2"]}])], None),
            ("multiple-corroborated-answers", [("supported", [blue, green])] * 3, None),
            ("missing-role-keeps-original", [("supported", [blue])] * 2 + [("insufficient_evidence", [])], None)):
        adapter = FakeOAuth(findings=responses)
        with patch.object(oauth, "installed_adapter", return_value=adapter):
            out = triad.run_roles(triad.rewrite_payload(args), scratch, anchors)
        cases.append((name, "selectedAnswer" in out and out["selectedAnswer"] == expected
                      and out["selectedQuery"] == args.question
                      and (out["fallbackReason"] is not None) == (expected is None), out))
        if name == "opposition-keeps-original":
            cases.append(("opposition-records-counterexample-fallback-reason",
                          out["judge"]["verdict"] == "HOLD"
                          and out["fallbackReason"] == "counterexample_opposed", out))
        elif name in ("divergent-answers-keeps-original", "multiple-corroborated-answers"):
            cases.append((f"{name}-fallback-reason",
                          out["fallbackReason"] == "no_corroborated_answer", out))
    adapter = FakeOAuth(
        mutate=lambda: source.write_text("# replaced\nANSWER = 'green'\n", encoding="utf-8"),
        mutate_at=0, findings=[("supported", [green])] * 3,
    )
    with patch.object(oauth, "installed_adapter", return_value=adapter):
        out = triad.run_roles(triad.rewrite_payload(args), scratch, anchors)
    sent_evidence = [[row["evidenceId"] for row in call["evidence"]] for call in adapter.calls]
    cases.append(("partial-invalidation-keeps-corroboration",
                  sent_evidence == [["line-1", "line-2"], ["line-2"], ["line-2"]]
                  and out["selectedAnswer"] == {"text": green["claim"], "citations": ["facts.py:2"]}, out))
    source.write_text("ANSWER = 'blue'\nANSWER = 'green'\n", encoding="utf-8")
    first, second = anchors
    for label, inputs in (
            ("repeated", [first] * triad.MAX_EVIDENCE + [second]),
            ("interleaved", [first, second] + [first] * (triad.MAX_EVIDENCE - 1)),
            ("alias", [first, "./facts.py:1"] * (triad.MAX_EVIDENCE // 2) + [second])):
        adapter = FakeOAuth(findings=[("supported", [green])] * 3)
        with patch.object(oauth, "installed_adapter", return_value=adapter):
            out = triad.run_roles(triad.rewrite_payload(args), scratch, inputs)
        expected_answer = {"text": green["claim"], "citations": [second]}
        cases.append((f"duplicate-anchors-{label}", out["selectedAnswer"] == expected_answer
                      and all(len(call["evidence"]) == 2 for call in adapter.calls), out))
    return cases


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    with TemporaryDirectory(prefix="selfask-triad-test-") as directory:
        scratch = Path(directory)
        cases = legacy_cases(scratch) + selective_cases(scratch) + answer_selection_cases(scratch)

    failed = 0
    for name, ok, detail in cases:
        print(f"{'PASS' if ok else 'FAIL'} {name}")
        if not ok:
            failed += 1
            print("  detail:", json.dumps(detail, ensure_ascii=False)[:400])
    print(f"total={len(cases)} failed={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
