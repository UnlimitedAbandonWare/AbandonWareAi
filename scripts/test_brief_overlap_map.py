"""test_brief_overlap_map.py — stdlib unittest for scripts/brief_overlap_map.py.

Covers: scope extraction (수정 허용 + confirmed-facts file:line), config-key
extraction, pairwise overlap matrix sharing scripts.orch.intent.overlaps,
same-file -> QUEUED_BEHIND, same-key -> MERGE_INTO, unrelated -> GO,
active-lease overlap, BRIEF_MAP.md + .json emission.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import brief_overlap_map as bom  # noqa: E402


BRIEF_A = """# DEVIN — alpha brief
## 1. 확인된 사실
- scripts/alpha_tool.py:12 already parses the queue
## 공통 규칙
- 수정 허용(예산): scripts/alpha_tool.py, configs/alpha-keys.yaml
- 변경 금지: main/**
## 설정
- search.enabled 를 켠다
"""

BRIEF_B = """# DEVIN — beta brief
## 1. 확인된 사실
- nothing to confirm
## 공통 규칙
- 수정 허용(예산): scripts/alpha_tool.py (확장)
"""

BRIEF_C = """# DEVIN — gamma brief
## 공통 규칙
- 수정 허용(예산): scripts/gamma_tool.py 신규
## 설정
- search.enabled 토글 추가
"""

BRIEF_D = """# DEVIN — delta brief
## 공통 규칙
- 수정 허용(예산): scripts/delta_tool.py 신규
"""

OWNER_YAML = json.dumps({
    "schema": "awx.config-key-owners.v1",
    "owners": {"search.*": {"owner": "alpha", "files": ["configs/alpha-keys.yaml"]}},
})


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class OverlapMapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bom-test-"))
        self.briefs = self.tmp / "briefs"
        self.briefs.mkdir()
        _write(self.briefs, "PASTE_DEVIN_alpha_20261013.txt", BRIEF_A)
        _write(self.briefs, "PASTE_DEVIN_beta_20261013.txt", BRIEF_B)
        _write(self.briefs, "PASTE_DEVIN_gamma_20261013.txt", BRIEF_C)
        _write(self.briefs, "PASTE_DEVIN_delta_20261013.txt", BRIEF_D)
        (self.tmp / "configs").mkdir(exist_ok=True)
        _write(self.tmp, "configs/config-key-owners.yaml", OWNER_YAML)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _scan(self, order=None):
        return bom.scan_briefs([self.briefs], today="20261013")

    def test_extract_scopes(self):
        items = self._scan()
        alpha = next(i for i in items if i.slug == "alpha")
        self.assertIn("scripts/alpha_tool.py", alpha.files_write)
        self.assertTrue(any(r[0] == "scripts/alpha_tool.py" for r in alpha.facts_refs))

    def test_extract_keys(self):
        items = self._scan()
        alpha = next(i for i in items if i.slug == "alpha")
        gamma = next(i for i in items if i.slug == "gamma")
        self.assertIn("search.enabled", alpha.config_keys)
        self.assertIn("search.enabled", gamma.config_keys)

    def test_verdict_same_file_queued(self):
        verdicts = bom.verdicts(self._scan(), order=["alpha", "beta", "gamma", "delta"])
        self.assertEqual(verdicts["beta"].kind, "QUEUED_BEHIND")
        self.assertIn("alpha", verdicts["beta"].peer)

    def test_verdict_same_key_merge(self):
        verdicts = bom.verdicts(self._scan(), order=["alpha", "beta", "gamma", "delta"])
        self.assertEqual(verdicts["gamma"].kind, "MERGE_INTO")
        self.assertIn("alpha", verdicts["gamma"].peer)

    def test_verdict_unrelated_go(self):
        verdicts = bom.verdicts(self._scan(), order=["alpha", "beta", "gamma", "delta"])
        self.assertEqual(verdicts["delta"].kind, "GO")
        self.assertEqual(verdicts["alpha"].kind, "GO")

    def test_owner_prefix_merge(self):
        items = self._scan()
        verdicts = bom.verdicts(items, order=["alpha", "beta", "gamma", "delta"],
                                owners=bom.load_owners(self.tmp / "configs/config-key-owners.yaml"))
        self.assertEqual(verdicts["gamma"].kind, "MERGE_INTO")

    def test_lease_overlap(self):
        lockdir = self.tmp / "__patch_drop__" / "source-edit-locks" / "foreign-topic.lock"
        lockdir.mkdir(parents=True)
        (lockdir / "lease.json").write_text(json.dumps({
            "taskId": "foreign-topic", "targetPaths": ["scripts/alpha_tool.py"],
        }), encoding="utf-8")
        items = self._scan()
        hits = bom.lease_overlaps(self.tmp, items[0])
        self.assertEqual(hits[0]["owner"], "foreign-topic")

    def test_render_outputs(self):
        out = self.tmp / "data" / "agent-relay"
        items = self._scan()
        result = bom.build_map(self.tmp, items, order=["alpha", "beta", "gamma", "delta"])
        md, payload = bom.render(result)
        self.assertIn("QUEUED_BEHIND", md)
        self.assertIn("MERGE_INTO", md)
        self.assertEqual(payload["schema"], "awx.brief-map.v1")
        bom.write_map(out, md, payload)
        self.assertTrue((out / "BRIEF_MAP.md").is_file())
        self.assertTrue((out / "BRIEF_MAP.json").is_file())

    def test_duplicate_sha_deduped(self):
        _write(self.briefs, "PASTE_DEVIN_alpha-copy_20261013.txt", BRIEF_A)
        slugs = [i.slug for i in self._scan()]
        self.assertEqual(slugs.count("alpha"), 1)
        self.assertEqual(len(slugs), 4)


if __name__ == "__main__":
    unittest.main()
