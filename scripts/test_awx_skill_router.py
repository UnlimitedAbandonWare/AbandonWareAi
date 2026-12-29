import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "awx_skill_router.py"


def run(*args, root=None):
    cmd = [sys.executable, "-B", str(SCRIPT), *args]
    if root:
        cmd += ["--root", str(root)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                          cwd=str(ROOT))
    out = proc.stdout.strip()
    return proc.returncode, json.loads(out) if out else {}


def _write_index(root: Path, text: str):
    idx = root / ".agents" / "skills-intent-index.yaml"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text(text, encoding="utf-8")


class SkillRouterLintTest(unittest.TestCase):
    def test_lint_live_index_clean(self):
        code, out = run("lint")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["ok"])
        self.assertEqual(out["errors"], [])
        self.assertGreaterEqual(out["counts"]["intents"], 10)

    def test_lint_detects_duplicate_and_broken(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".agents" / "skills" / "real-skill").mkdir(parents=True)
            (root / ".agents" / "skills" / "real-skill" / "SKILL.md") \
                .write_text("---\nname: real-skill\n---\n", encoding="utf-8")
            _write_index(root, """schemaVersion: 1
intents:
  - intent: a
    match: ["x"]
    primary_skill: real-skill
  - intent: a
    match: ["y"]
    primary_skill: ghost-skill
    forbid_families: [no-such-family]
families: {}
default_forbid_families: [also-missing]
""")
            code, out = run("lint", root=root)
            self.assertEqual(code, 4, out)
            joined = " ".join(out["errors"])
            self.assertIn("duplicate-intent:a", joined)
            self.assertIn("broken-skill-ref:ghost-skill", joined)
            self.assertIn("intent[a]-unknown-family:no-such-family", joined)
            self.assertIn("default-forbid-unknown-family:also-missing",
                          joined)

    def test_lint_detects_unindexed_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".agents" / "skills" / "real-skill").mkdir(parents=True)
            (root / ".agents" / "skills" / "real-skill" / "SKILL.md") \
                .write_text("x", encoding="utf-8")
            (root / ".agents" / "skills" / "new-skill").mkdir(parents=True)
            (root / ".agents" / "skills" / "new-skill" / "SKILL.md") \
                .write_text("x", encoding="utf-8")
            _write_index(root, """schemaVersion: 1
intents:
  - intent: a
    match: ["x"]
    primary_skill: real-skill
""")
            code, out = run("lint", root=root)
            self.assertEqual(code, 0, out)
            self.assertTrue(any("unindexed-skills:1:new-skill" in w
                                for w in out["warnings"]))


class SkillRouterRegressionTest(unittest.TestCase):
    def test_builtin_regression_suite(self):
        code, out = run("regression")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["passed"], out["total"])
        self.assertEqual(out["failures"], [])

    def test_resolve_korean_meta_display(self):
        code, out = run("resolve", "안경에 힌트 캡션을 보여줘")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["primary"], "demo1-meta-display-webapp")
        self.assertEqual(out["intent"], "meta-display")
        self.assertEqual(out["skillSection"], "demo1-meta-display-simple-caption")

    def test_section_must_exist_and_contain_instructions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skill = root / ".agents/skills/owner/SKILL.md"
            skill.parent.mkdir(parents=True)
            _write_index(root, """schemaVersion: 1
intents:
  - intent: focus
    match: ["nova"]
    primary_skill: owner
    skill_section: focus
""")
            for body in ("### other\ncontent", "### focus\n\n## other\ncontent",
                         "### focus\nhelp\n### focus\nambiguous"):
                skill.write_text(body, encoding="utf-8")
                code, out = run("resolve", "nova", root=root)
                self.assertEqual(code, 2, out)
                self.assertIsNone(out["primary"])
            skill.write_text("### focus\nCheck focus state.", encoding="utf-8")
            code, out = run("resolve", "nova", root=root)
            self.assertEqual(code, 0, out)
            self.assertEqual(out["skillSection"], "focus")

    def test_explicit_skills_and_unrelated_mentions(self):
        for name in ("conversation-regression", "virtual-chat-user", "rag-evidence-tracer",
                     "codex-defect-handoff", "demo1-session-preflight-cockpit"):
            code, out = run("resolve", "$" + name)
            self.assertEqual(code, 0, out)
            self.assertEqual(out["primary"], name)
            self.assertIsNone(out["optional"])
        for text in ('"$conversation-regression"', "$conversation-regression 사용 금지",
                     "$../conversation-regression", "노바라는 단어의 의미"):
            _, out = run("resolve", text)
            self.assertNotIn(out.get("intent"), ("explicit-skill", "nova-focus"))

    def test_desktop_intents_and_exclusions(self):
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            import demo1_vibe_skill_router as vibe
        finally:
            sys.path.pop(0)
        index = vibe.load_index(ROOT, vibe.DEFAULT_INDEX)
        cases = {
            "대규모 파일 탐색 전에 안전한 검색 범위를 정해줘": "demo1-safe-search-triage",
            "소스 파일 편집 전 리스를 확인해줘": "agent-scope-lease",
            "파일 소유권과 scope lease 충돌 확인": "demo1-lease-conflict-autoflow",
            "Devin 작업 배정과 결과 회수": "demo1-devin-offload-orchestrator",
            "SOL 6.2와 Devin의 역할 배분": "demo1-swe21-sol-orchestrator",
            "브라우저 네 화면 품질 벤치마크": "demo1-browser-quality",
            "채팅 브라우저 회귀": "virtual-chat-user",
            "대화 품질 평가": "conversation-quality-review",
            "대화 수정 전후 회귀 비교": "conversation-regression",
            "일반 대화의 검색 실행 여부 확인": "rag-evidence-tracer",
            "채팅 결함을 자바 담당자에게 인계해줘": "codex-defect-handoff",
            "Codex 세션 증거 분석": "session-evidence-analysis",
            "최근 세션의 반복 호출과 대기 시간 분석": "demo1-session-friction-audit",
        }
        for prompt, expected in cases.items():
            with self.subTest(prompt=prompt):
                result = vibe.resolve(index, prompt, ROOT)
                self.assertEqual(result["primary"], expected)
                self.assertNotEqual(result["optional"], expected)
        for prompt in ("$demo1-conditional-auto-commit do not use this skill",
                       "$demo1-swe21-sol-orchestrator do not use this skill",
                       "$conversation-regression or $virtual-chat-user",
                       "$conversation-regression 대신 $virtual-chat-user",
                       "대화 품질 평가 스킬 사용하지 마"):
            with self.subTest(prompt=prompt):
                result = vibe.resolve(index, prompt, ROOT)
                self.assertNotIn(result["primary"], ("demo1-conditional-auto-commit",
                                                     "demo1-swe21-sol-orchestrator",
                                                     "conversation-regression", "conversation-quality-review"))

    def test_resolve_single_primary_only(self):
        # router must never emit a 5+ skill pile: exactly one primary
        code, out = run("resolve", "Fold 안경 힌트가 안 나와요 버그 디버그")
        self.assertEqual(code, 0, out)
        self.assertIsNotNone(out["primary"])
        self.assertIsInstance(out["primary"], str)


if __name__ == "__main__":
    unittest.main()
