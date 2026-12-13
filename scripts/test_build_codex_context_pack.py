#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_codex_context_pack.py 단위 테스트.

임시 디렉터리에 가짜 원본을 만들어 생성 -> --check exit 0 -> 원본 수정 -> --check exit 3
흐름을 검증한다. 외부 서비스/서버 의존 없음.
"""
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
import contextlib
import io
import json
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_codex_context_pack.py"
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(0, str(ROOT))


def _load_module():
    spec = importlib.util.spec_from_file_location("build_codex_context_pack", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FAKE_AGENTS = """# FAKE AGENTS

## 규칙 묶음 A
- 규칙 1: 절대 git push 금지
- 규칙 2: 시크릿 출력 금지

## 규칙 묶음 B
- 규칙 3: 테스트는 focused만
본문 잡담 줄.
"""

FAKE_ROUTING = """# ROUTING
## A. 작업유형 -> 스킬
| 작업 | 스킬 |
|---|---|
| 컴파일 | compile-verify-smoke |
"""

FAKE_SKILL = """---
name: "{name}"
description: "Use when {name} is needed for fake testing"
---
# {name}
Body line that must NOT be hashed.
"""

FAKE_REPO_SKILL = """---
name: "{name}"
description: "Use when {name} needs w1 w2 w3 w4 w5 w6 w7 w8 w9 w10"
---
# {name}
Repo body line that must NOT leak into the pack.
"""


def make_tree(base: Path) -> Path:
    """가짜 원본 2종 + 스킬 2개를 가진 임시 루트 생성."""
    (base / "docs" / "agents-rules").mkdir(parents=True)
    (base / "AGENTS.md").write_text(FAKE_AGENTS, encoding="utf-8")
    (base / "docs" / "agents-rules" / "DEMO1-ROUTING-TABLE.md").write_text(
        FAKE_ROUTING, encoding="utf-8"
    )
    # head:60 소비 경계 검증용으로 100줄 생성
    status = "# STATUS\n" + "".join(f"- status line {i}\n" for i in range(1, 100))
    (base / "docs" / "PROJECT_STATUS.md").write_text(status, encoding="utf-8")
    skills = base / "skills"
    for name in ("sk-one", "sk-two"):
        (skills / name).mkdir(parents=True)
        (skills / name / "SKILL.md").write_text(
            FAKE_SKILL.format(name=name), encoding="utf-8"
        )
    repo_skills = base / ".agents" / "skills"
    for name in ("repo-one", "repo-two"):
        (repo_skills / name).mkdir(parents=True)
        (repo_skills / name / "SKILL.md").write_text(
            FAKE_REPO_SKILL.format(name=name), encoding="utf-8"
        )
    return skills


class PackCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ctxpack-test-"))
        self.mod = _load_module()
        self.skills = make_tree(self.tmp)
        self.out = self.tmp / "out" / "CONTEXT_PACK.md"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _build(self):
        return self.mod.build_pack(
            root=self.tmp, skills_dir=self.skills, out=self.out
        )

    def _check(self):
        return self.mod.check_pack(
            root=self.tmp, skills_dir=self.skills, pack=self.out
        )

    def test_build_then_check_fresh(self):
        self._build()
        self.assertTrue(self.out.is_file())
        self.assertEqual(self._check(), 0)

    def test_picker_first_without_reading_routing_table(self):
        table = self.tmp / "docs" / "agents-rules" / "DEMO1-ROUTING-TABLE.md"
        table.unlink()
        self._build()
        text = self.out.read_text(encoding="utf-8")
        self.assertIn('scripts/dot_tool_pick.py "<요청>" --text', text)
        self.assertEqual(self._check(), 0)

    def test_directive_first_line_and_budget(self):
        self._build()
        text = self.out.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(
            lines[0],
            "Codex 규칙: 이 pack을 세션 시작 시 1회만 읽고, 원본은 해당 앵커가 필요할 때만 열 것.",
        )
        self.assertLessEqual(len(lines), 200)
        self.assertLessEqual(len(text.encode("utf-8")), 12 * 1024)

    def test_stale_on_agents_change(self):
        self._build()
        (self.tmp / "AGENTS.md").write_text(
            FAKE_AGENTS + "- 규칙 4: 추가됨\n", encoding="utf-8"
        )
        self.assertEqual(self._check(), 3)

    def test_status_head_boundary(self):
        self._build()
        # 60줄 밖 수정 -> 소비 바이트 불변 -> fresh 유지
        p = self.tmp / "docs" / "PROJECT_STATUS.md"
        p.write_text(
            p.read_text(encoding="utf-8").replace("line 80", "line 80 CHANGED"),
            encoding="utf-8",
        )
        self.assertEqual(self._check(), 0)
        # 첫 60줄 안쪽 수정 -> stale
        p.write_text(
            p.read_text(encoding="utf-8").replace("line 5", "line 5 CHANGED"),
            encoding="utf-8",
        )
        self.assertEqual(self._check(), 3)

    def test_skill_frontmatter_boundary(self):
        self._build()
        sk = self.skills / "sk-one" / "SKILL.md"
        # 본문(프런트매터 밖) 수정 -> fresh
        sk.write_text(
            sk.read_text(encoding="utf-8") + "\nextra body\n", encoding="utf-8"
        )
        self.assertEqual(self._check(), 0)
        # description 수정 -> stale
        sk.write_text(
            sk.read_text(encoding="utf-8").replace("fake testing", "REAL testing"),
            encoding="utf-8",
        )
        self.assertEqual(self._check(), 3)

    def test_repo_skills_digest_compact(self):
        self._build()
        text = self.out.read_text(encoding="utf-8")
        self.assertIn(".agents/skills/*/SKILL.md[frontmatter]", text)
        self.assertIn("- repo-one | Use when repo-one needs w1 w2 w3 w4", text)
        self.assertIn("- repo-two |", text)
        self.assertNotIn("w9", text)  # trigger 는 8단어에서 절단
        self.assertNotIn("must NOT leak", text)  # 본문 비소비
        self.assertEqual(self._check(), 0)

    def test_user_skills_use_one_compact_digest_source(self):
        self._build()
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("| ~/.codex/skills/*/SKILL.md[frontmatter] |", text)
        self.assertNotIn("~/.codex/skills/sk-one/SKILL.md", text)
        self.assertEqual(text.count("## ~/.codex/skills/*/SKILL.md[frontmatter]"), 1)
        digest = self.mod.pack_digest(self.tmp, self.skills, self.out, cache=False)
        self.assertEqual(digest["sources"], 4)

    def test_duplicate_skill_rows_are_deduped_across_digest_sources(self):
        sk = self.skills / "sk-one" / "SKILL.md"
        sk.write_text(FAKE_REPO_SKILL.format(name="repo-one"), encoding="utf-8")
        self._build()
        text = self.out.read_text(encoding="utf-8")
        self.assertEqual(text.count("- repo-one | Use when repo-one needs"), 1)
        self.assertIn("deduped 1 duplicate skill row", text)

    def test_rule_lines_dedupe_repeated_doc_pointer_mentions(self):
        (self.tmp / "AGENTS.md").write_text(
            "# Rules\n"
            "- Open alpha `docs/agents-rules/SAME.md`\n"
            "- Open alpha docs/agents-rules/SAME.md\n"
            "- Open beta `docs/agents-rules/SAME.md`\n",
            encoding="utf-8",
        )
        self._build()
        text = self.out.read_text(encoding="utf-8")
        self.assertEqual(text.count("Open alpha"), 1)
        self.assertEqual(text.count("docs/agents-rules/SAME.md"), 1)
        self.assertIn("Open beta `↩L", text)

    def test_prior_cycle_verified_tool_hints_are_embedded(self):
        class FakeRecall:
            @staticmethod
            def recall(*args, **kwargs):
                return {"entries": [{
                    "source": "git", "sourceFreshness": "current",
                    "ref": "a" * 40, "summary": "Reuse context pack",
                    "verified": True,
                    "details": "Failed-Approach: reread every skill | Pattern: reuse fresh pack",
                }]}

            @staticmethod
            def format_compact_digest(result, max_bytes=250):
                return ("[git:current:verified] aaaaaaaaaaaa Reuse context pack; "
                        "pitfall=reread every skill; reuse=reuse fresh pack")

        with patch.object(self.mod, "_experience_recall_module", return_value=FakeRecall):
            self._build()
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("## Prior-cycle verified tool hints (fresh only)", text)
        self.assertIn("[git:current:verified]", text)
        self.assertIn("pitfall=reread every skill", text)

    def test_repo_skill_frontmatter_boundary(self):
        self._build()
        sk = self.tmp / ".agents" / "skills" / "repo-one" / "SKILL.md"
        sk.write_text(
            sk.read_text(encoding="utf-8") + "\nbody addition\n",
            encoding="utf-8",
        )
        self.assertEqual(self._check(), 0)
        sk.write_text(
            sk.read_text(encoding="utf-8").replace("w1 w2", "w1 CHANGED"),
            encoding="utf-8",
        )
        self.assertEqual(self._check(), 3)

    def test_repo_skill_add_or_remove_is_stale(self):
        self._build()
        newdir = self.tmp / ".agents" / "skills" / "repo-new"
        newdir.mkdir(parents=True)
        (newdir / "SKILL.md").write_text(
            FAKE_REPO_SKILL.format(name="repo-new"), encoding="utf-8"
        )
        self.assertEqual(self._check(), 3)
        shutil.rmtree(self.tmp / ".agents" / "skills")
        self.assertEqual(self._check(), 3)
        self._build()
        self.assertEqual(self._check(), 0)

    def test_on_disk_bytes_match_utf8_content(self):
        self._build()
        raw = self.out.read_bytes()
        text = self.out.read_text(encoding="utf-8")
        self.assertEqual(len(raw), len(text.encode("utf-8")))
        self.assertNotIn(b"\r", raw)

    def test_missing_source_is_stale(self):
        self._build()
        (self.tmp / "AGENTS.md").unlink()
        self.assertEqual(self._check(), 3)

    def test_sixty_repo_skills_stay_within_byte_and_line_budget(self):
        mod = _load_module()
        skills_root = self.tmp / ".agents" / "skills"
        for i in range(60):
            d = skills_root / f"many-skill-{i:02d}"
            d.mkdir(parents=True, exist_ok=True)
            (d / "SKILL.md").write_text(
                FAKE_REPO_SKILL.format(name=f"many-skill-{i:02d}"),
                encoding="utf-8",
            )
        self._build()
        raw = self.out.read_bytes()
        self.assertLessEqual(len(raw), mod.MAX_BYTES)
        self.assertLessEqual(len(raw.decode("utf-8").splitlines()), mod.MAX_LINES)

    def test_body_horizontal_rules_without_top_frontmatter_ignored(self):
        d = self.tmp / ".agents" / "skills" / "no-top-fm"
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            "# Body Only\n\n---\nname: LEAKED\ndescription: MUST_NOT_INDEX\n---\n",
            encoding="utf-8",
        )
        self._build()
        text = self.out.read_text(encoding="utf-8")
        self.assertNotIn("LEAKED", text)
        self.assertNotIn("MUST_NOT_INDEX", text)

    def test_cli_end_to_end(self):
        env_out = self.tmp / "cli" / "CONTEXT_PACK.md"
        base = [
            sys.executable,
            "-B",
            str(SCRIPT),
            "--root",
            str(self.tmp),
            "--skills-dir",
            str(self.skills),
            "--out",
            str(env_out),
        ]
        r = subprocess.run(base, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        r = subprocess.run(base + ["--check"], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        (self.tmp / "AGENTS.md").write_text("# changed\n", encoding="utf-8")
        r = subprocess.run(base + ["--check"], capture_output=True)
        self.assertEqual(r.returncode, 3)

    def test_cached_pack_matches_uncached_and_skips_reads(self):
        with patch.object(self.mod.datetime, 'datetime', wraps=self.mod.datetime.datetime) as clock:
            clock.now.return_value = self.mod.datetime.datetime(2026, 1, 1).astimezone()
            self.mod.build_pack(self.tmp, self.skills, self.out, cache=False)
            expected = self.out.read_bytes()
            self._build()
            with patch.object(self.mod._ScanCache, '_read_source', side_effect=AssertionError('reread')):
                self._build()
            self.assertEqual(self.out.read_bytes(), expected)

    def test_json_stale_and_limits_preserve_existing_pack(self):
        args = ['--root', str(self.tmp), '--skills-dir', str(self.skills),
                '--out', str(self.out), '--json']
        def invoke(extra):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = self.mod.main(args + extra)
            return code, json.loads(out.getvalue())
        self.assertEqual(invoke([])[0], 0)
        self.assertEqual(invoke(['--check'])[0], 0)
        before = self.out.read_bytes()
        self.assertEqual(invoke(['--max-bytes', '1'])[0], 2)
        self.assertEqual(invoke(['--max-files', '1'])[0], 2)
        self.assertEqual(self.out.read_bytes(), before)
        (self.tmp / 'AGENTS.md').write_text('# changed\n', encoding='utf-8')
        code, result = invoke(['--check'])
        self.assertEqual(code, 3)
        self.assertEqual(result['schemaVersion'], 1)
        self.assertEqual(result['check'], 'STALE')


class DigestCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ctxpack-digest-"))
        self.mod = _load_module()
        self.skills = make_tree(self.tmp)
        self.out = self.tmp / "out" / "CONTEXT_PACK.md"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _digest(self):
        out = io.StringIO()
        args = ['--root', str(self.tmp), '--skills-dir', str(self.skills),
                '--out', str(self.out), '--digest']
        with contextlib.redirect_stdout(out):
            code = self.mod.main(args)
        return code, out.getvalue().strip()

    def test_digest_fresh_then_stale_one_line(self):
        self.mod.build_pack(self.tmp, self.skills, self.out)
        code, line = self._digest()
        self.assertEqual(code, 0)
        self.assertTrue(line.startswith("PACK-DIGEST FRESH sources="))
        (self.tmp / 'AGENTS.md').write_text('# changed\n', encoding='utf-8')
        code, line = self._digest()
        self.assertEqual(code, 3)
        self.assertTrue(line.startswith("PACK-DIGEST STALE"))
        self.assertIn("AGENTS.md", line)

    def test_digest_missing_pack(self):
        code, line = self._digest()
        self.assertEqual(code, 3)
        self.assertTrue(line.startswith("PACK-DIGEST MISSING"))

    def test_pack_digest_function_matches_check(self):
        self.mod.build_pack(self.tmp, self.skills, self.out)
        d = self.mod.pack_digest(self.tmp, self.skills, self.out,
                                 cache=False)
        self.assertEqual(d['check'], 'FRESH')
        self.assertEqual(d['sources'], 4)
        self.assertEqual(d['stale'], [])
        (self.tmp / 'AGENTS.md').write_text('# changed\n', encoding='utf-8')
        d = self.mod.pack_digest(self.tmp, self.skills, self.out,
                                 cache=False)
        self.assertEqual(d['check'], 'STALE')
        self.assertIn('AGENTS.md', d['staleTop'])


class SolVerify2ContextPackTest(unittest.TestCase):
    def test_bom_crlf_frontmatter_and_shared_skills_dir_warm_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            skills = root / ".agents" / "skills"
            sdir = skills / "demo-skill"
            sdir.mkdir(parents=True)
            (sdir / "SKILL.md").write_bytes(
                b"\xef\xbb\xbf---\r\nname: demo-skill\r\ndescription: BOM skill check\r\n---\r\n# Body\r\n"
            )
            (root / "AGENTS.md").write_text("# rules\n- item 1\n", encoding="utf-8")
            (root / "GEMINI.md").write_text("# gem\n- item 2\n", encoding="utf-8")
            (root / "docs").mkdir(parents=True)
            (root / "docs" / "PROJECT_STATUS.md").write_text("# status\n", encoding="utf-8")
            out = Path(tmp) / "pack.md"
            from scripts import build_codex_context_pack as mod
            mod.build_pack(root, skills, out, cache=True)
            mod.build_pack(root, skills, out, cache=True)
            rc = mod.check_pack(root, skills, out, cache=True, json_output=False)
            self.assertEqual(rc, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("demo-skill | BOM skill check", text)
            self.assertIn("generationSha256:", text)
            self.assertIn("generatedAtUtc:", text)

    def test_same_mtime_content_change_detected_without_touching_fresh_pack(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            skills = root / ".agents" / "skills"
            skills.mkdir(parents=True)
            agents = root / "AGENTS.md"
            agents.write_text("# rules v1\n- a\n", encoding="utf-8")
            (root / "docs").mkdir(parents=True)
            (root / "docs" / "PROJECT_STATUS.md").write_text("# status\n", encoding="utf-8")
            out = Path(tmp) / "CONTEXT_PACK.md"
            res1 = self.mod.refresh_pack(root, skills, out) if hasattr(self, "mod") else __import__("scripts.build_codex_context_pack", fromlist=["refresh_pack"]).refresh_pack(root, skills, out)
            self.assertEqual(res1["action"], "written")
            before_bytes = out.read_bytes()
            before_stat = out.stat()
            mod = __import__("scripts.build_codex_context_pack", fromlist=["refresh_pack"])
            res_noop = mod.refresh_pack(root, skills, out)
            self.assertEqual(res_noop["action"], "unchanged")
            self.assertFalse(res_noop["written"])
            self.assertEqual(out.read_bytes(), before_bytes)
            self.assertEqual(out.stat().st_mtime_ns, before_stat.st_mtime_ns)
            st = agents.stat()
            agents.write_text("# rules v2\n- b\n", encoding="utf-8")
            os.utime(agents, ns=(st.st_atime_ns, st.st_mtime_ns))
            d = mod.startup_digest(root, skills, out)
            self.assertEqual(d["check"], "STALE")
            self.assertIn("AGENTS.md", d["staleTop"])
            self.assertTrue(d["generationSha256"])
            self.assertTrue(d["payloadSha256"])

    def test_digest_detects_payload_edit_without_source_change(self):
        from scripts import build_codex_context_pack as mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills = root / ".agents" / "skills"
            skills.mkdir(parents=True)
            (root / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
            out = root / "CONTEXT_PACK.md"
            mod.refresh_pack(root, skills, out)
            initial = mod.startup_digest(root, skills, out)
            out.write_bytes(out.read_bytes().replace(b"generatedAtUtc", b"generatedAtUTc", 1))
            stale = mod.startup_digest(root, skills, out)
            self.assertEqual("STALE", stale["check"])
            self.assertEqual(initial["generationSha256"], stale["generationSha256"])
            self.assertNotEqual(initial["payloadSha256"], stale["payloadSha256"])
            self.assertIn("pack body hash differs", stale["stale"])
            self.assertEqual("written", mod.refresh_pack(root, skills, out)["action"])

    def test_startup_digest_is_strictly_no_write_and_lock_contention_returns_locked(self):
        from unittest.mock import patch
        mod = __import__("scripts.build_codex_context_pack", fromlist=["refresh_pack"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            skills = root / ".agents" / "skills"
            skills.mkdir(parents=True)
            (root / "AGENTS.md").write_text("# r1\n- x\n", encoding="utf-8")
            (root / "docs").mkdir(parents=True)
            (root / "docs" / "PROJECT_STATUS.md").write_text("# st\n", encoding="utf-8")
            out = Path(tmp) / "pack.md"
            mod.refresh_pack(root, skills, out)
            (root / "AGENTS.md").write_text("# r2\n- y\n", encoding="utf-8")
            before_bytes = out.read_bytes()
            before_mtime = out.stat().st_mtime_ns
            rc = mod.main(["--root", str(root), "--skills-dir", str(skills), "--out", str(out), "--startup-digest", "--json"])
            self.assertEqual(rc, 3)
            self.assertEqual(out.read_bytes(), before_bytes)
            self.assertEqual(out.stat().st_mtime_ns, before_mtime)
            lock_path = out.with_name(out.name + ".lock")
            with mod._FileLock(lock_path, timeout=0.5):
                locked = mod.refresh_pack(root, skills, out, lock_timeout=0.05)
                self.assertEqual(locked["action"], "LOCKED")
                self.assertFalse(locked["written"])
            with patch.object(mod.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    mod.refresh_pack(root, skills, out, lock_timeout=0.5)
            self.assertEqual(out.read_bytes(), before_bytes)

    def test_prior_cycle_tool_hints_prefers_catalog_over_git_when_available(self):
        from scripts import build_codex_context_pack as mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cat_calls = {"n": 0}
            git_calls = {"n": 0}

            class FakeCat:
                @staticmethod
                def query_catalog(_root, **kwargs):
                    cat_calls["n"] += 1
                    return {
                        "status": "ok",
                        "entries": [
                            {"id": "HK-1", "validityClass": "IMMEDIATE_REUSE", "sourceFreshness": "current", "wasPreviouslyLoaded": True, "summary": "fast hint 1", "reuseGuidance": "use catalog"},
                            {"id": "HK-2", "validityClass": "IMMEDIATE_REUSE", "sourceFreshness": "current", "wasPreviouslyLoaded": False, "summary": "fast hint 2", "reuseGuidance": "avoid cold git"},
                        ],
                    }

                @staticmethod
                def format_compact_digest(res, max_bytes=320):
                    return "\n".join(f"- {e['id']}: {e['summary']}" for e in res["entries"])

            class FakeGit:
                @staticmethod
                def recall(_root, **kwargs):
                    git_calls["n"] += 1
                    return {"entries": []}

            with patch.object(mod, "_catalog_module", return_value=FakeCat):
                with patch.object(mod, "_experience_recall_module", return_value=FakeGit):
                    hints = mod.prior_cycle_tool_hints(root)
            self.assertEqual(cat_calls["n"], 1)
            self.assertEqual(git_calls["n"], 0)
            self.assertEqual(len(hints), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
