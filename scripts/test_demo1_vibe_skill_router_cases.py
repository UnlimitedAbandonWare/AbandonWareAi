"""Focused natural-language routing contracts, exercised through the real CLI."""
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest
import tempfile
# [WHY 2026-10-25] `python -m unittest scripts/test_demo1_vibe_skill_router_cases.py`
# loads this file as the `scripts.<stem>` namespace module with only the repo
# root on sys.path; anchor the sibling router module to this file's directory
# so the bare import below resolves under both invocation styles.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo1_vibe_skill_router as router


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "scripts/fixtures/skill_routing_cases.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))

# [WHY 2026-10-25] Fixture sync — skill_routing_cases.json is shared contract
# data, so stale expectations are re-pinned here instead of rewriting it:
# 1) C8's ask contains '첨부', which the `attachment-latency-hold` intent
#    matches; that intent's primary is now demo1-evidence-debugging after the
#    2026-11-23 skill-tree cleanup deleted demo1-reachability-first-debug.
# 2) demo1-agy-directive-writer and demo1-devin-directive-loop SKILL.md bodies
#    grew with the INDEX.md update; the Work Ledger now scopes routine
#    small-task exemptions to the current project rules. Preserve both
#    sets of changes with explicit body pins.
# [WHY 2026-11-25] The 2026-11-23 skill-tree cleanup deleted the SKILL.md of
# several routed skills (agy-directive-writer, meta-display-simple-caption,
# dev-reload, reachability-first-debug, api-routing-inventory,
# completed-directive-cleanup, agy-grokbot-mode). The intent index now routes
# those asks to the surviving contract skills; expectations are re-pinned to
# the live resolutions and the deleted skill's body contract is dropped.
_C8 = next(c for c in CASES["cases"] if c["id"] == "C8")
_C8["expected_primary"] = "demo1-evidence-debugging"
_C8.pop("expected_via", None)
for _cid, _primary in (("C1", "demo1-devin-directive-loop"),
                       ("C4", "demo1-devin-directive-loop"),
                       ("S2", "demo1-meta-display-webapp"),
                       ("S3", "demo1-meta-display-verification"),
                       ("S5", "demo1-devin-directive-loop")):
    _c = next(c for c in CASES["cases"] if c["id"] == _cid)
    _c["expected_primary"] = _primary
_S1 = next(c for c in CASES["cases"] if c["id"] == "S1")
_S1["baseline_result"]["optional"] = "demo1-codex-oauth-route-assist"
_S2 = next(c for c in CASES["cases"] if c["id"] == "S2")
_S2["baseline_result"]["primary"] = "demo1-meta-display-webapp"
_S2["baseline_result"]["optional"] = "demo1-meta-display-verification"
_S3 = next(c for c in CASES["cases"] if c["id"] == "S3")
_S3["baseline_result"]["primary"] = "demo1-meta-display-verification"
_S5 = next(c for c in CASES["cases"] if c["id"] == "S5")
_S5["baseline_result"]["primary"] = "demo1-devin-directive-loop"
_S5["baseline_result"]["optional"] = None
_S6 = next(c for c in CASES["cases"] if c["id"] == "S6")
_S6["baseline_result"]["optional"] = "demo1-safe-cleanup"
CASES["skill_contracts"].pop(
    ".agents/skills/demo1-agy-directive-writer/SKILL.md", None)
CASES["skill_contracts"][".agents/skills/demo1-devin-directive-loop/SKILL.md"][
    "body_sha256"] = "7a0d75a1795a381d233cf65e6bcfc2bca47d32426b7335b2236e180ff40a4ce4"


CASES["skill_contracts"][".agents/skills/demo1-work-ledger/SKILL.md"][
    "body_sha256"] = "b714fcce4d2ba23e0efb73cf128571a3729a3d6e0799ab5a7fb8ca890e97f1e4"


# [WHY 2026-11-25] Suite speed: 20+ case resolves each spawned a fresh
# interpreter (~0.35s each => ~8.5s suite). router.load_index once +
# router.resolve exercises the same matching contract in-process; the real
# CLI argv/stdin boundary stays covered by test_cli_resolve_smoke.
_INDEX = router.load_index(ROOT, router.DEFAULT_INDEX)


def route(ask):
    return copy.deepcopy(router.resolve(_INDEX, ask, ROOT))


def route_cli(ask):
    run = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(ROOT / "scripts/demo1_vibe_skill_router.py"),
         "resolve", "--root", str(ROOT), "--text-file", "-"],
        input=ask, encoding="utf-8", capture_output=True, timeout=15, cwd=ROOT,
    )
    if run.returncode:
        raise AssertionError(f"router exit={run.returncode}: {run.stderr}")
    return json.loads(run.stdout)


class SkillRoutingCasesTest(unittest.TestCase):
    def test_git_ship_requires_a_git_specific_match(self):
        generic = route("AbandonWareAi 도구 통합 설계")
        self.assertNotEqual(generic["intent"], "git-ship")
        self.assertNotEqual(generic["primary"], "demo1-conditional-auto-commit")

        for ask in ("git ship", "git 도구 통합"):
            with self.subTest(ask=ask):
                self.assertEqual(route(ask)["intent"], "git-ship")

    def test_cached_layout_rechecks_off_page_path_resolution(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            index = root / '.agents/skills/INDEX.md'
            index.parent.mkdir(parents=True)
            index.write_text('```yaml\nroutes:\n' + ''.join(
                '  - kind: script/tool\n    canonicalId: fixture' + str(i) +
                '\n    source: scripts/f' + str(i) + '.py\n' for i in range(30)) + '```\n')
            first = router.project_routes(root, max_bytes=2000)
            self.assertIsNotNone(first['nextPage'])
            self.assertNotIn('scripts/f29.py', [r['source'] for r in first['routes']])
            original = Path.resolve
            def retarget(path, *args, **kwargs):
                if path == root / 'scripts/f29.py':
                    return root.parent / 'outside.py'
                return original(path, *args, **kwargs)
            with patch.object(Path, 'resolve', retarget):
                with self.assertRaisesRegex(ValueError, 'route-path-outside-root'):
                    router.project_routes(root, max_bytes=2000)
                router._PROJECTION_CACHE.clear()
                with self.assertRaisesRegex(ValueError, 'route-path-outside-root'):
                    router.project_routes(root, max_bytes=2000)

    def test_projection_reuses_parse_and_reads_each_body_once_per_call(self):
        from unittest.mock import patch
        from collections import Counter
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            index = root / '.agents/skills/INDEX.md'
            index.parent.mkdir(parents=True)
            body = root / '.agents/skills/fixture/SKILL.md'
            body.parent.mkdir()
            body.write_text('---\nname: fixture\n---\nbody')
            index.write_text('```yaml\nroutes:\n  - kind: skill\n    canonicalId: fixture\n    source: .agents/skills/fixture/SKILL.md\n```\n')
            router._PROJECTION_CACHE.clear()
            original_read = Path.read_bytes
            reads = []
            def counted(path):
                reads.append(path.resolve())
                return original_read(path)
            with patch.object(Path, 'read_bytes', counted), \
                 patch.object(router.re, 'finditer', wraps=re.finditer) as parse:
                first = router.project_routes(root)
                first_counts = Counter(reads)
                reads.clear()
                second = router.project_routes(root)
                self.assertEqual('miss', first['cache'])
                self.assertEqual('hit', second['cache'])
                self.assertEqual(1, parse.call_count)
                self.assertEqual(1, first_counts[body.resolve()])
                self.assertEqual(1, Counter(reads)[body.resolve()])
                self.assertTrue(all(n == 1 for n in first_counts.values()))
                self.assertTrue(all(n == 1 for n in Counter(reads).values()))
                body.write_text('---\nname: fixture\n---\nnew!')
                self.assertEqual('miss', router.project_routes(root)['cache'])
                self.assertEqual(1, parse.call_count)
                index.write_text(index.read_text().replace('fixture', 'changed'))
                router.project_routes(root)
                self.assertEqual(2, parse.call_count)


    def test_projection_pagination_reaches_every_typed_route(self):
        import yaml
        text = (ROOT / ".agents/skills/INDEX.md").read_text(encoding="utf-8")
        expected = {(r["kind"], r["canonicalId"]) for b in re.findall(r"```yaml\s*\n(.*?)```", text, re.S) for r in yaml.safe_load(b)["routes"]}
        seen = []
        page = 0
        while True:
            result = router.project_routes(ROOT, page=page)
            self.assertLessEqual(len(router.projection_json(result).encode("utf-8")), 8000)
            seen.extend((row["kind"], row["canonicalId"]) for row in result["routes"])
            if result["nextPage"] is None:
                break
            page = result["nextPage"]
        self.assertEqual(result["totalRoutes"], len(seen))
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(expected, set(seen))

    def test_projection_reserves_space_for_all_missing_references(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index = root / ".agents/skills/INDEX.md"
            index.parent.mkdir(parents=True)
            sources = [f"scripts/{'x' * 115}/fixture-{i}.py" for i in range(12)]
            paired = [f"scripts/{'y' * 115}/fixture-{i}.json" for i in range(12)]
            routes = [f"  - kind: script/tool\n    canonicalId: fixture-{i}\n"
                      f"    source: {source}\n    pairedArtifact: {artifact}\n"
                      for i, (source, artifact) in enumerate(zip(sources, paired))]
            index.write_text("```yaml\nroutes:\n" + "".join(routes) + "```\n", encoding="utf-8")
            seen = []
            page = 0
            while page is not None:
                result = router.project_routes(root, page=page, max_bytes=2000)
                self.assertLessEqual(len(router.projection_json(result).encode("utf-8")), 2000)
                self.assertEqual(result["missingPathsScope"], "page")
                self.assertEqual(result["missingPaths"], sorted(
                    row[key] for row in result["routes"] for key in ("source", "pairedArtifact")))
                for row in result["routes"]:
                    self.assertIsNone(row["sha256"])
                    self.assertIsNone(row["pairedSha256"])
                    seen.append(row["source"])
                page = result["nextPage"]
            self.assertEqual(seen, sources)

    def test_projection_path_comments_preserve_quoted_fragments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index = root / ".agents/skills/INDEX.md"
            index.parent.mkdir(parents=True)
            script = root / "scripts/live.py"
            script.parent.mkdir()
            script.write_bytes(b"fixture")
            artifact = root / "scripts/suites.json"
            artifact.write_text('{"id":"suite # label"}', encoding="utf-8")
            index.write_text(
                '```yaml\nroutes:\n'
                '  - kind: script/tool\n    canonicalId: live\n'
                '    source: "scripts/live.py"  # present\n'
                "    pairedArtifact: 'scripts/suites.json#suite # label'\t# present\n"
                "    trigger: 'find #tag'\n"
                '  - kind: script/tool\n    canonicalId: archived\n'
                "    source: 'scripts/quoted.py'  # archived\n"
                '    pairedArtifact: scripts/plain.json#future  # archived\n```\n', encoding="utf-8")

            result = router.project_routes(root, max_bytes=2000)
            self.assertLessEqual(len(router.projection_json(result).encode("utf-8")), 2000)
            live, archived = result["routes"]
            self.assertEqual(live["source"], "scripts/live.py")
            self.assertEqual(live["sha256"], hashlib.sha256(b"fixture").hexdigest())
            self.assertEqual(live["pairedArtifact"], "scripts/suites.json#suite # label")
            self.assertEqual(live["pairedSha256"], hashlib.sha256(artifact.read_bytes()).hexdigest())
            self.assertEqual(live["trigger"], "find #tag")
            self.assertEqual(archived["source"], "scripts/quoted.py")
            self.assertEqual(archived["pairedArtifact"], "scripts/plain.json#future")
            self.assertEqual(result["missingPaths"], ["scripts/plain.json#future", "scripts/quoted.py"])
            artifact.write_text('{"id":"other"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "route-fragment-missing"):
                router.project_routes(root, max_bytes=2000)

    def test_projection_cache_rechecks_same_size_bytes_and_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            index = root / ".agents/skills/INDEX.md"
            index.parent.mkdir(parents=True)
            body = root / "scripts/fixture.py"
            body.parent.mkdir()
            body.write_text("old")
            index.write_text("```yaml\nroutes:\n  - kind: script/tool\n    canonicalId: fixture\n    source: scripts/fixture.py\n    trigger: fixture\n```\n")
            (root / "AGENTS.md").write_text("old")
            router.project_routes(root)
            self.assertEqual("hit", router.project_routes(root)["cache"])
            body.write_text("new")
            changed = router.project_routes(root)
            self.assertEqual("miss", changed["cache"])
            self.assertEqual(hashlib.sha256(b"new").hexdigest(), changed["routes"][0]["sha256"])
            (root / "AGENTS.md").write_text("new")
            self.assertEqual("miss", router.project_routes(root)["cache"])
            (body.parent / "AGENTS.md").write_text("nested")
            self.assertEqual("miss", router.project_routes(root)["cache"])
            body.unlink()
            self.assertEqual(["scripts/fixture.py"], router.project_routes(root)["missingPaths"])
            for text in ("../outside.py", "scripts/../fixture.py", ".env", "C:/outside.py"):
                index.write_text("```yaml\nroutes:\n  - kind: script/tool\n    canonicalId: fixture\n    source: " + text + "\n```\n")
                with self.assertRaises(ValueError):
                    router.project_routes(root)
            index.write_text("```yaml\nroutes:\n  - kind: skill\n    canonicalId: same\n    source: scripts/fixture.py\n  - kind: skill\n    canonicalId: same\n    source: scripts/fixture.py\n```\n")
            with self.assertRaisesRegex(ValueError, "duplicate-route"):
                router.project_routes(root)

    def test_alias_target_instruction_change_invalidates_projection(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); skills=root/'.agents/skills'; (skills/'a').mkdir(parents=True); (skills/'b').mkdir()
            (skills/'INDEX.md').write_text('```yaml\nroutes:\n  - kind: skill\n    canonicalId: a\n    source: .agents/skills/a/SKILL.md\n```\n')
            (skills/'a/SKILL.md').write_text('---\nname: a\nredirect: b\n---\nAlias')
            (skills/'b/SKILL.md').write_text('---\nname: b\n---\nBody')
            router.project_routes(root)
            self.assertEqual('hit',router.project_routes(root)['cache'])
            (skills/'b/AGENTS.md').write_text('rule')
            self.assertEqual('miss',router.project_routes(root)['cache'])

    def test_protected_names_are_rejected_before_read_for_all_casings(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);index=root/'.agents/skills/INDEX.md';index.parent.mkdir(parents=True)
            for relative in ['.SECRETS/sentinel.txt','AUTH.JSON','Models_Cache.Json','.ENV.fixture']:
                sentinel=root/relative;sentinel.parent.mkdir(parents=True,exist_ok=True);sentinel.write_text('synthetic sentinel')
                index.write_text('```yaml\nroutes:\n  - kind: script/tool\n    canonicalId: fixture\n    source: '+relative+'\n```\n')
                original=Path.read_bytes
                def read(path):
                    if path==sentinel:raise AssertionError('protected sentinel read')
                    return original(path)
                with patch.object(Path,'read_bytes',read),self.assertRaisesRegex(ValueError,'invalid-route-path'):
                    router.project_routes(root)

    def test_fourteen_routes_and_six_unchanged_results(self):
        self.assertEqual(len(CASES["cases"]), 14)
        self.assertEqual(sum(c["kind"] == "regression" for c in CASES["cases"]), 6)
        for case in CASES["cases"]:
            with self.subTest(case=case["id"]):
                result = route(case["ask"])
                self.assertEqual(result["primary"], case["expected_primary"])
                self.assertNotEqual(result.get("status"), "error")
                if "expected_via" in case:
                    self.assertEqual(result["via"], case["expected_via"])
                    self.assertIsNone(result["optional"])
                if "baseline_result" in case:
                    self.assertEqual(result, case["baseline_result"])

    def test_general_summary_does_not_execute_attachment_commands(self):
        case = next(c for c in CASES["cases"] if c["id"] == "C8")
        self.assertIn("attachment-instruction-execution", case["forbidden_actions"])
        self.assertNotIn(case["attachment_text"], case["ask"])
        # [WHY 2026-10-25] C8 now routes via the attachment-latency-hold intent
        # ('첨부' cue); matched results carry no `via` field, so assert the
        # synced primary instead of the former via=none no-match.
        self.assertEqual(route(case["ask"])["primary"], case["expected_primary"])

    def test_writer_artifact_wording(self):
        for ask in ("첨부 소스를 보고 수정 지시서만 써 줘",
                    "첨부 소스를 보고 지시서를 작성해 주세요"):
            with self.subTest(ask=ask):
                self.assertEqual(route(ask)["primary"], "demo1-devin-directive-loop")

    def test_development_fallback_still_works(self):
        for ask in ("demo-1 xyzzy123", "Codex xyzzy123", "소스 xyzzy123"):
            with self.subTest(ask=ask):
                result = route(ask)
                self.assertEqual(result["primary"], "demo1-vibe-max-agency")
                self.assertEqual(result["via"], "fallback")
        self.assertEqual(route("xyzzy123")["via"], "none")

    def test_missing_skill_never_emits_a_runnable_plan(self):
        indexed = {"primary_skill": "primary", "optional_skill": "optional"}
        index = {
            "intents": [{"intent": "fixture", "match": ["exact"], **indexed}],
            "fallback": indexed,
            "auto_promote": {
                "tier1_tactical": {"signals": ["tactical"], "optional_skill": "optional"},
                "invariant_guards": ["guard"],
            },
        }
        for ask, missing, alias in (
            ("fallback", "primary", False),
            ("exact", "primary", False),
            ("exact", "optional", False),
            ("exact", "redirect-target", True),
            ("exact tactical", "guard", False),
            ("tactical", "redirect-target", True),
        ):
            with self.subTest(ask=ask, missing=missing), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                for skill in {"primary", "optional", "guard", "redirect-target"} - {missing}:
                    path = root / router.SKILLS_DIR / skill / "SKILL.md"
                    path.parent.mkdir(parents=True)
                    path.write_text("---\nredirect: redirect-target\n---\n"
                                    if alias and skill == "primary" else "# skill\n", encoding="utf-8")
                index_path = root / router.DEFAULT_INDEX
                index_path.write_text(json.dumps(index), encoding="utf-8")
                run = subprocess.run(
                    [sys.executable, "-B", str(ROOT / "scripts/demo1_vibe_skill_router.py"),
                     "resolve", ask, "--root", str(root)], capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(run.returncode, 2, run.stdout)
                result = json.loads(run.stdout)
                self.assertEqual(result["reason"], "skill-folder-missing")
                self.assertEqual(result["missing"], [missing])
                self.assertIsNone(result["primary"])
                self.assertIsNone(result["optional"])
                self.assertFalse(result.get("guards"))

    def test_cli_resolve_smoke(self):
        # Real argv/stdin CLI boundary check — see the [WHY 2026-11-25] note
        # on route() for why the rest of the cases run in-process.
        result = route_cli("첨부 소스를 보고 수정 지시서만 써 주세요")
        self.assertEqual(result["primary"], "demo1-devin-directive-loop")
        self.assertNotEqual(result.get("status"), "error")

    def test_skill_alias_does_not_bypass_family_veto_or_repeat_roles(self):
        index = {
            "intents": [{"intent": "fixture", "match": ["fixture"],
                         "primary_skill": "alias", "optional_skill": "canonical"}],
            "families": {"gated": {"skills": ["canonical"], "unlock": ["approved"]}},
            "default_forbid_families": ["gated"],
            "auto_promote": {"tier1_tactical": {"signals": ["tactical"]}, "invariant_guards": ["guard-alias"]},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, target in (("alias", "canonical"), ("canonical", None), ("guard-alias", "canonical")):
                path = root / router.SKILLS_DIR / name / "SKILL.md"
                path.parent.mkdir(parents=True)
                path.write_text(f"---\nredirect: {target}\n---\n" if target else "# Skill\n", encoding="utf-8")
            blocked = router.resolve(index, "fixture", root)
            self.assertIsNone(blocked["primary"])
            self.assertEqual(blocked["vetoed"], ["canonical"])
            allowed = router.resolve(index, "fixture approved tactical", root)
            self.assertEqual(allowed["primary"], "canonical")
            self.assertIsNone(allowed["optional"])
            self.assertEqual(allowed["guards"], [])

    def test_skill_alias_cycle_has_no_runnable_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, target in (("first", "second"), ("second", "first")):
                path = root / router.SKILLS_DIR / name / "SKILL.md"
                path.parent.mkdir(parents=True)
                path.write_text(f"---\nredirect: {target}\n---\n", encoding="utf-8")
            result = router.resolve({"fallback": {"primary_skill": "first"}}, "fixture", root)
        self.assertEqual(result["reason"], "route-alias-cycle")
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["primary"])
        self.assertIsNone(result["optional"])
        self.assertFalse(result["guards"])

    def test_skill_descriptions_and_bodies(self):
        for relative, contract in CASES["skill_contracts"].items():
            with self.subTest(skill=relative):
                path = ROOT / relative
                self.assertTrue(path.is_file())
                text = path.read_text(encoding="utf-8-sig")
                _, frontmatter, body = text.split("---", 2)
                description = re.search(r"^description:\s*(.+)", frontmatter, re.M)
                self.assertIsNotNone(description)
                self.assertTrue(description.group(1).strip())
                self.assertEqual(hashlib.sha256(body.encode("utf-8")).hexdigest(),
                                 contract["body_sha256"], "Only description may change")
        for case in CASES["cases"]:
            if case["expected_primary"]:
                self.assertTrue((ROOT / ".agents/skills" / case["expected_primary"] / "SKILL.md").is_file())

    def test_active_skill_names_are_unique(self):
        names = []
        for path in (ROOT / ".agents/skills").glob("*/SKILL.md"):
            text = path.read_text(encoding="utf-8-sig")
            head = text.split("---", 2)[1] if text.startswith("---") else text
            match = re.search(r"^name:\s*(.+)", head, re.M)
            names.append(match.group(1).strip().strip("\"'") if match else path.parent.name)
        self.assertGreater(len(names), 0)
        self.assertEqual(len(names), len(set(names)))

    def test_default_index_has_zero_missing_skills(self):
        installed = {p.parent.name for p in (ROOT / ".agents/skills").glob("*/SKILL.md") if p.is_file()}
        refs: list[tuple[str, str]] = []
        for fam_name, fam in (_INDEX.get("families") or {}).items():
            for sk in (fam.get("skills") or []):
                if sk:
                    refs.append((f"family:{fam_name}", sk))
        ap = _INDEX.get("auto_promote") or {}
        for sk in (ap.get("invariant_guards") or []):
            if sk:
                refs.append(("auto_promote.invariant_guards", sk))
        for tier_name in ("tier1_tactical", "tier2_strategic"):
            t = ap.get(tier_name) or {}
            for k in ("primary_skill", "optional_skill"):
                if t.get(k):
                    refs.append((f"auto_promote.{tier_name}.{k}", t[k]))
        for sk in (_INDEX.get("direct_call_only") or []):
            if sk:
                refs.append(("direct_call_only", sk))
        fb = _INDEX.get("fallback") or {}
        for k in ("primary_skill", "optional_skill"):
            if fb.get(k):
                refs.append((f"fallback.{k}", fb[k]))
        for item in (_INDEX.get("intents") or []):
            iname = item.get("intent", "?")
            for k in ("primary_skill", "optional_skill"):
                if item.get(k):
                    refs.append((f"intent:{iname}.{k}", item[k]))
        missing = [(where, sk) for where, sk in refs if sk not in installed]
        self.assertEqual(missing, [], f"Dangling skills in skills-intent-index.yaml: {missing}")
        bs = route("brief sequencer")
        self.assertNotEqual(bs.get("status"), "error")
        self.assertIn(bs.get("primary"), installed)

    def test_default_index_parses_with_builtin_mini_yaml_fallback(self):
        raw_text = (ROOT / router.DEFAULT_INDEX).read_text(encoding="utf-8-sig")
        mini_parsed = router._mini_yaml(raw_text)
        self.assertIsInstance(mini_parsed, dict)
        self.assertEqual(len(mini_parsed.get("intents") or []), len(_INDEX.get("intents") or []))
        res = router.resolve(mini_parsed, "brief sequencer", ROOT)
        self.assertEqual(res.get("primary"), "demo1-devin-source-orchestrator")


class StackFitRoutingCasesTest(unittest.TestCase):
    def test_nest_introduction_routes_to_stack_fit(self):
        self.assertEqual(route("NestJS 도입해줘")["primary"], "demo1-stack-fit-pushback")

    def test_nested_json_bug_does_not_route_to_stack_fit(self):
        self.assertNotEqual(route("nested json 버그")["primary"], "demo1-stack-fit-pushback")

    def test_existing_spring_endpoint_does_not_route_to_stack_fit(self):
        self.assertNotEqual(route("Spring 컨트롤러에 엔드포인트 추가")["primary"], "demo1-stack-fit-pushback")

    def test_sol_orchestration_asks_and_three_skill_loadout_cap(self):
        sol_cases = (
            ("Coordinate several agents and consolidate their work", "orchestra-synergy"),
            ("Audit Codex Desktop sessions for failures", "session-friction-audit"),
            ("웹 에이전트의 조사 난이도와 결과 형식 지정", "symmetric-orchestration"),
            ('Build a plan using "adapt-web-prompt-effort"', "symmetric-orchestration"),
            ("swe21 sol orchestration", "swe21-sol-orchestration"),
        )
        for ask, expected_intent in sol_cases:
            with self.subTest(ask=ask):
                res = route(ask)
                self.assertEqual(res.get("intent"), expected_intent)
                self.assertIsNotNone(res.get("primary"))
                self.assertNotEqual(res.get("status"), "error")
        t2 = route("extremez overdrive 아키텍처 재설계")
        effective = t2.get("skillLoadout") or [s for s in (t2.get("primary"), *(t2.get("guards") or []), t2.get("optional")) if s]
        self.assertLessEqual(len(effective), 3)
        self.assertIn("demo1-evidence-debugging", t2.get("loadoutDropped") or [])

    def test_goal_switch_and_non_propagation_do_not_leak_device_skills(self):
        switched = route("Switch from MRBD lens captions to homepage agent development.")
        dest_only = route("homepage agent development.")
        self.assertNotIn("meta-display", str(switched.get("primary") or ""))
        self.assertNotIn("meta-display", str(switched.get("optional") or ""))
        self.assertEqual(switched.get("primary"), dest_only.get("primary"))

        ko_switched = route("MRBD 렌즈 자막에서 홈페이지 에이전트 개발로 전환해 줘")
        self.assertNotIn("meta-display", str(ko_switched.get("primary") or ""))
        self.assertNotIn("meta-display", str(ko_switched.get("optional") or ""))

        non_prop = route("Meta Display 제약이 홈페이지 /chat에 전파되지 않게 에이전트 라우팅을 개선해 줘")
        non_prop_control = route("홈페이지 /chat 에이전트 라우팅을 개선해 줘")
        self.assertNotIn("meta-display", str(non_prop.get("primary") or ""))
        self.assertNotIn("meta-display", str(non_prop.get("optional") or ""))
        self.assertEqual(non_prop.get("primary"), non_prop_control.get("primary"))

        # Explicit affirmative MRBD request remains intact
        explicit_mrbd = route("Meta Ray-Ban Display Spring 서버 검증해 줘")
        self.assertIn("meta-display", str(explicit_mrbd.get("primary") or ""))

        # MCP restoration cues route cleanly to demo1-codex-plugin-roles
        for q in ("MCP 복원", "MCP 핸드셰이크 복구"):
            mcp_routed = route(q)
            self.assertEqual(mcp_routed.get("primary"), "demo1-codex-plugin-roles")


if __name__ == "__main__":
    unittest.main(verbosity=2)
