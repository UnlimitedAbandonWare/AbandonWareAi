# -*- coding: utf-8 -*-
"""Fixture test for devin_result_contract_check.py (stdlib only).

Builds a fake runs/ tree + channel file + handoff root, then asserts the
checker flags exactly the contract each fixture violates:
  ok        -> no violations
  nostatus  -> status-missing
  noverdict -> verdict-missing
  noevid    -> redgreen-missing
  ro-ok     -> no violations (readonly run: RED->GREEN exempt, REPORT.md exists)
  ro-noevid -> verdict-missing + evidence-path-missing (readonly run, no REPORT.md)
"""
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_result_contract_check as chk


def _mk_run(runs_dir: Path, name: str, brief: str, stdout: str | None,
            prompt: str | None = None) -> Path:
    d = runs_dir / name
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({
        "brief": f"C:/x/PASTE_DEVIN_{brief}_20261101.txt",
        "startedAt": datetime.now(timezone.utc).isoformat(),
    }), encoding="utf-8")
    if stdout is not None:
        (d / "stdout.txt").write_text(stdout, encoding="utf-8")
    if prompt is not None:
        (d / "PROMPT.txt").write_text(prompt, encoding="utf-8")
    return d


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="rcc-"))
    runs_dir = tmp / "runs"
    handoff_root = tmp / "data" / "agent-handoff"
    runs_dir.mkdir(parents=True)
    handoff_root.mkdir(parents=True)

    # 1) fully compliant run
    _mk_run(runs_dir, "20261101-010000_PASTE_DEVIN_fake-ok_20261101_aaaa1111",
            "fake-ok", "log\nSTATUS: DONE\n")
    ok_ev = handoff_root / "fake-ok"
    ok_ev.mkdir(parents=True)
    (ok_ev / "REPORT.md").write_text("VERDICT: DONE\nbody\n", encoding="utf-8")

    # 2) STATUS line missing (channel line + REPORT fine otherwise)
    _mk_run(runs_dir, "20261101-010100_PASTE_DEVIN_fake-nostatus_20261101_bbbb2222",
            "fake-nostatus", "log only, agent forgot the trailer\n")
    ns_ev = handoff_root / "fake-nostatus"
    ns_ev.mkdir(parents=True)
    (ns_ev / "REPORT.md").write_text("VERDICT: DONE\n", encoding="utf-8")

    # 3) channel line exists but REPORT.md has no VERDICT first line
    _mk_run(runs_dir, "20261101-010200_PASTE_DEVIN_fake-noverdict_20261101_cccc3333",
            "fake-noverdict", "STATUS: DONE\n")
    nv_ev = handoff_root / "fake-noverdict"
    nv_ev.mkdir(parents=True)
    (nv_ev / "REPORT.md").write_text("# report\nno verdict here\n", encoding="utf-8")

    # 4) channel line lacks RED/GREEN/pass evidence
    _mk_run(runs_dir, "20261101-010300_PASTE_DEVIN_fake-noevid_20261101_dddd4444",
            "fake-noevid", "STATUS: DONE\n")
    ne_ev = handoff_root / "fake-noevid"
    ne_ev.mkdir(parents=True)
    (ne_ev / "REPORT.md").write_text("VERDICT: DONE\n", encoding="utf-8")

    # 5) phantom dir (no meta.json) must be skipped
    phantom = runs_dir / "20261101-010400_PASTE_DEVIN_fake-phantom_20261101_eeee5555"
    phantom.mkdir()

    # 6) readonly run (allowed list = data/agent-handoff/** only): channel line
    # has no RED/GREEN but REPORT.md exists -> clean under readonly kind
    _mk_run(runs_dir, "20261101-010500_PASTE_DEVIN_ro-ok_20261101_ffff6666",
            "ro-ok", "STATUS: DONE\n",
            prompt="- 수정 허용: data/agent-handoff/ro-ok/REPORT.md, "
                   "data/agent-handoff/ro-ok/notes.txt\n")
    ro_ev = handoff_root / "ro-ok"
    ro_ev.mkdir(parents=True)
    (ro_ev / "REPORT.md").write_text("VERDICT: DONE\nread-only audit\n",
                                     encoding="utf-8")

    # 7) readonly run with no REPORT.md under the claimed evidence folder
    _mk_run(runs_dir, "20261101-010600_PASTE_DEVIN_ro-noevid_20261101_aaaa7777",
            "ro-noevid", "STATUS: DONE\n",
            prompt="- 수정 허용: data/agent-handoff/ro-noevid/REPORT.md\n"
                   "- 변경 금지: 그 외 전부\n")

    channel = tmp / "GROK_DOT_CHANNEL.md"
    channel.write_text(
        "[2026-11-01 12:00 KST] devin -> grok | DONE | fake-ok: files a; "
        "RED exit1 -> GREEN exit0 (3 pass) | evidence: data/agent-handoff/fake-ok/\n"
        "[2026-11-01 12:01 KST] devin-dispatch -> grok | DONE | PASTE_DEVIN_fake-ok_20261101 exit=0 | C:/x\n"
        "[2026-11-01 12:01 KST] devin -> grok | DONE | fake-nostatus: files a2; "
        "RED exit1 -> GREEN exit0 (1 pass) | evidence: data/agent-handoff/fake-nostatus/\n"
        "[2026-11-01 12:02 KST] devin -> grok | DONE | fake-noverdict: files b; "
        "RED exit1 -> GREEN exit0 (2 pass) | evidence: data/agent-handoff/fake-noverdict/\n"
        "[2026-11-01 12:03 KST] devin -> grok | DONE | fake-noevid: files c | "
        "evidence: data/agent-handoff/fake-noevid/\n"
        "[2026-11-01 12:04 KST] devin -> grok | DONE | ro-ok: files none | "
        "evidence: data/agent-handoff/ro-ok/\n"
        "[2026-11-01 12:05 KST] devin -> grok | DONE | ro-noevid: files none | "
        "evidence: data/agent-handoff/ro-noevid/\n",
        encoding="utf-8",
    )

    report = chk.check_all(runs_dir=runs_dir, channel=channel,
                           root=tmp, hours=24)
    by_brief = {r["brief"]: r for r in report["runs"]}

    failures = []
    def expect(brief, viols):
        got = set(by_brief[brief]["violations"])
        if got != set(viols):
            failures.append(f"{brief}: want {sorted(viols)} got {sorted(got)}")

    expect("fake-ok", [])
    expect("fake-nostatus", ["status-missing"])
    expect("fake-noverdict", ["verdict-missing"])
    expect("fake-noevid", ["redgreen-missing"])
    expect("ro-ok", [])
    expect("ro-noevid", ["evidence-path-missing", "verdict-missing"])
    if "fake-phantom" in by_brief:
        failures.append("phantom dir was not skipped")

    # compliance table: fake- prefix covers the 4 code runs -> 25%
    row = next(r for r in report["by_prefix"] if r["prefix"] == "fake-")
    if row["compliant"] != 1 or row["runs"] != 4:
        failures.append(f"by_prefix row wrong: {row}")

    # per-kind compliance: readonly 1/2, code 1/4
    kind = {r["kind"]: r for r in report["by_kind"]}
    if kind["readonly"]["runs"] != 2 or kind["readonly"]["compliant"] != 1:
        failures.append(f"by_kind readonly wrong: {kind.get('readonly')}")
    if kind["code"]["runs"] != 4 or kind["code"]["compliant"] != 1:
        failures.append(f"by_kind code wrong: {kind.get('code')}")

    if failures:
        print("FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
