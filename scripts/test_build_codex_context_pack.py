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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_codex_context_pack.py"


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

    def test_missing_source_is_stale(self):
        self._build()
        (self.tmp / "AGENTS.md").unlink()
        self.assertEqual(self._check(), 3)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
