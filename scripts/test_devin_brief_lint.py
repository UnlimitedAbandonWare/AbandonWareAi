#!/usr/bin/env python3
"""Synthetic fixtures for devin_brief_lint. Stdlib only."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_brief_lint as lint  # noqa: E402


GOOD = """[ANTI-STOP] 읽고 끝까지 하세요.
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src

한 줄 목표
scripts\\devin_brief_lint.py 검사기를 추가합니다.

수정 허용
- scripts\\devin_brief_lint.py
- scripts\\test_devin_brief_lint.py

절대 금지
push, commit, 전체 테스트, 비밀값, chat.js

G0 준비
G1 구현
G2 테스트
G3 보고
G4 정리
G5 기록

Acceptance
A1 PASS 조건. 안 돌린 것은 NOT_RUN.

보고 첫 줄은 외부 API: 입니다.
ledger: data\\agent-handoff\\devin-example\\
[ANTI-STOP] 계획만 쓰고 멈추지 마세요.
"""

HANDOFF = """전체 개선을 알아서 전부 해 주세요.
설계도 새로 해 주세요.
"""

SPLIT = GOOD.replace(
    "G5 기록",
    "\n".join("WP%s 단계" % n for n in range(12)),
)


class BriefLintTests(unittest.TestCase):
    def test_good(self):
        result = lint.lint_text(GOOD)
        self.assertEqual(result["fit"], "GOOD")
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["stepCount"], 6)

    def test_handoff_without_files(self):
        result = lint.lint_text(HANDOFF)
        self.assertEqual(result["fit"], "HANDOFF")
        self.assertIn("unbounded_scope", result["missing"])
        self.assertTrue(result["suggestions"])

    def test_split_when_too_many_steps(self):
        result = lint.lint_text(SPLIT)
        self.assertEqual(result["fit"], "SPLIT")
        self.assertGreater(result["stepCount"], 10)
        self.assertIn("step_count", result["missing"])

    def test_split_when_bottom_anti_stop_missing(self):
        text = GOOD.replace("[ANTI-STOP] 계획만 쓰고 멈추지 마세요.\n", "")
        result = lint.lint_text(text)
        self.assertEqual(result["fit"], "SPLIT")
        self.assertIn("anti_stop_bottom", result["missing"])

    def test_set_location_must_be_first_command(self):
        text = GOOD.replace(
            "Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src",
            "python -B scripts\\devin_brief_lint.py\nSet-Location C:\\AbandonWare\\demo-1\\demo-1\\src",
            1,
        )
        result = lint.lint_text(text)
        self.assertIn("set_location_first", result["missing"])

    def test_lease_hold_without_wait_warns(self):
        text = GOOD + "\nHOLD\n- live lease 충돌 시 HOLD로 종료.\n"
        result = lint.lint_text(text)
        self.assertIn("LEASE_HOLD_WITHOUT_WAIT", result["warnings"])
        self.assertEqual("GOOD", result["fit"])  # WARN은 차단이 아니다

    def test_lease_hold_with_wait_no_warn(self):
        text = GOOD + ("\nHOLD\n- live lease 충돌 시 lease-wait "
                       "--max-min auto 실행 후 재개.\n")
        result = lint.lint_text(text)
        self.assertNotIn("LEASE_HOLD_WITHOUT_WAIT",
                         result.get("warnings") or [])

    def test_phrase_with_file_list_is_not_handoff(self):
        text = GOOD.replace("한 줄 목표", "한 줄 목표\n전체를 다 고쳐 달라는 말은 쓰지 않습니다.", 1)
        result = lint.lint_text(text)
        self.assertEqual(result["fit"], "GOOD")

    # --- add-only: ADMIN_CHECK_UNDER_VIBE_OPEN (devin-admin-login-no-ask) ---

    def _enabled_vibe_cfg(self):
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".yaml", delete=False, encoding="utf-8")
        tmp.write("enabled: true\n")
        tmp.close()
        return Path(tmp.name)

    def _disabled_vibe_cfg(self):
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".yaml", delete=False, encoding="utf-8")
        tmp.write("enabled: false\n")
        tmp.close()
        return Path(tmp.name)

    def test_admin_check_in_acceptance_warns_under_vibe_open(self):
        cfg = self._enabled_vibe_cfg()
        try:
            text = GOOD.replace(
                "A1 PASS 조건. 안 돌린 것은 NOT_RUN.",
                "A1 관리자 로그인 성공과 로그아웃 후 차단을 실제 계정으로 검증.\n"
                "A2 PASS 조건. 안 돌린 것은 NOT_RUN.")
            result = lint.lint_text(text, vibe_open_path=cfg)
        finally:
            cfg.unlink(missing_ok=True)
        self.assertIn("ADMIN_CHECK_UNDER_VIBE_OPEN", result["warnings"])
        self.assertTrue(any("DEFERRED_SECURITY" in s for s in result["suggestions"]))

    def test_admin_check_outside_acceptance_no_warn(self):
        cfg = self._enabled_vibe_cfg()
        try:
            text = GOOD + ("\n참고\n- 상용구의 admin 로그인·로그아웃 차단 줄은 "
                           "관찰용 메모다 (Acceptance 아님).\n")
            result = lint.lint_text(text, vibe_open_path=cfg)
        finally:
            cfg.unlink(missing_ok=True)
        self.assertNotIn("ADMIN_CHECK_UNDER_VIBE_OPEN",
                         result.get("warnings") or [])

    def test_admin_check_no_warn_when_vibe_disabled(self):
        cfg = self._disabled_vibe_cfg()
        try:
            text = GOOD.replace(
                "A1 PASS 조건. 안 돌린 것은 NOT_RUN.",
                "A1 관리자 로그인 성공과 로그아웃 후 차단을 실제 계정으로 검증.\n"
                "A2 PASS 조건. 안 돌린 것은 NOT_RUN.")
            result = lint.lint_text(text, vibe_open_path=cfg)
        finally:
            cfg.unlink(missing_ok=True)
        self.assertNotIn("ADMIN_CHECK_UNDER_VIBE_OPEN",
                         result.get("warnings") or [])

    def test_vibe_open_boilerplate_rule_consistent_across_docs(self):
        # W1 일치 검사: 두 문서의 VIBE-OPEN-BOILERPLATE-RULE 블록 문장 동일.
        root = Path(__file__).resolve().parent.parent
        docs = (root / "docs/security/VIBE_OPEN.md",
                root / ".agents/skills/demo1-codex-plugin-roles/SKILL.md")
        for doc in docs:
            if not doc.is_file():
                self.skipTest("%s absent in this worktree" % doc)
        blocks = []
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            start = text.find("<!-- VIBE-OPEN-BOILERPLATE-RULE v1 -->")
            end = text.find("<!-- /VIBE-OPEN-BOILERPLATE-RULE v1 -->")
            self.assertGreater(start, -1, doc.name)
            self.assertGreater(end, start, doc.name)
            block = " ".join(text[start:end].split())
            blocks.append(block)
        self.assertEqual(blocks[0], blocks[1])
        self.assertIn("TEMPLATE_BOILERPLATE", blocks[0])
        self.assertIn("DEFERRED_SECURITY", blocks[0])
        self.assertIn("다시 묻지 않는다", blocks[0])


# --- add-only: PASTE_GROK_* 분기 (grok-takeover-kit WP4) ---
GROK_GOOD = GOOD.replace(
    "push, commit, 전체 테스트, 비밀값, chat.js",
    "push, commit, 전체 테스트, 비밀값, chat.js, .env·비밀 파일 열람",
) + (
    "\n공통 규칙\n"
    "- 라이브 호출 상한: 외부 모델 호출 최대 20회.\n"
    "- 같은 목표 PARTIAL 3회 연속이면 종료하고 티켓으로 넘긴다.\n"
)


class GrokBriefBranchTests(unittest.TestCase):
    def test_grok_kind_detected_and_good(self):
        result = lint.lint_text(GROK_GOOD, brief_name="PASTE_GROK_role-takeover_20261012.txt")
        self.assertEqual(result["briefKind"], "grok")
        self.assertEqual(result["fit"], "GOOD")
        self.assertEqual(result["missing"], [])

    def test_grok_missing_env_deny(self):
        result = lint.lint_text(GOOD, brief_name="PASTE_GROK_noenv_20261012.txt")
        self.assertIn("forbid_env_access", result["missing"])
        self.assertEqual(result["fit"], "SPLIT")

    def test_grok_missing_live_cap_and_partial3(self):
        text = GOOD.replace(
            "push, commit, 전체 테스트, 비밀값, chat.js",
            "push, commit, 전체 테스트, 비밀값, chat.js, .env 읽기 금지")
        result = lint.lint_text(text, brief_name="PASTE_GROK_nocap_20261012.txt")
        self.assertIn("live_call_cap", result["missing"])
        self.assertIn("partial3_exit", result["missing"])

    def test_devin_kind_unchanged(self):
        result = lint.lint_text(GOOD, brief_name="PASTE_DEVIN_example_20261012.txt")
        self.assertEqual(result["briefKind"], "devin")
        self.assertEqual(result["fit"], "GOOD")
        self.assertEqual(result["missing"], [])

    def test_generic_kind_when_no_prefix(self):
        result = lint.lint_text(GOOD, brief_name="notes.txt")
        self.assertEqual(result["briefKind"], "generic")
        self.assertEqual(result["fit"], "GOOD")
        result2 = lint.lint_text(GOOD)
        self.assertEqual(result2["briefKind"], "generic")

    def test_takeover_flip_line_warns(self):
        text = GROK_GOOD + "\n전환: grok_takeover를 true로 바꾼다.\n"
        result = lint.lint_text(text, brief_name="PASTE_GROK_flip_20261012.txt")
        self.assertIn("GROK_TAKEOVER_FLAG_FLIP", result["warnings"])

    def test_takeover_hold_line_no_warn(self):
        text = GROK_GOOD + "\nHOLD\n- grok_takeover를 true로 바꾸는 일은 금지.\n"
        result = lint.lint_text(text, brief_name="PASTE_GROK_hold_20261012.txt")
        self.assertNotIn("GROK_TAKEOVER_FLAG_FLIP", result.get("warnings") or [])


# --- add-only: devin20-w10 acceptance-contract warnings ---
# 근거: data/agent-handoff/devin20-opt-20261125/w10/audit.json (최근 200런 중
# BLOCKED 100, NEEDS_CONFIRM 38, DONE 전부 acc=UNKNOWN, verifies 8건뿐).
PINNED_GOOD = GOOD.replace(
    "수정 허용\n- scripts\\devin_brief_lint.py\n- scripts\\test_devin_brief_lint.py",
    "수정 허용: scripts\\devin_brief_lint.py, scripts\\test_devin_brief_lint.py")
VERBATIM_LINE = ("\n출력 계약: result.json의 acceptance[].check 문자열은 위 "
                 "Acceptance 항목을 VERBATIM(그대로) 복사한다.\n")
RUNNABLE_LINE = "\n검증: python -B -m unittest scripts/test_devin_brief_lint.py exits 0\n"


class AcceptanceContractWarningTests(unittest.TestCase):
    def _locks(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def _add_lease(self, root, name, targets=None, expires="2999-01-01T00:00:00+00:00",
                   write_json=True):
        lock = Path(root) / (name + ".lock")
        lock.mkdir(parents=True, exist_ok=True)
        if write_json:
            doc = {"leaseId": "a" * 32, "expiresAtUtc": expires,
                   "targetPaths": list(targets or [])}
            (lock / "lease.json").write_text(json.dumps(doc), encoding="utf-8")
        return lock

    def test_verbatim_guidance_missing_warns(self):
        result = lint.lint_text(GOOD, lease_dir=self._locks())
        self.assertIn("RESULT_JSON_VERBATIM_MISSING", result["warnings"])
        self.assertEqual("GOOD", result["fit"])  # 경고는 차단이 아니다

    def test_verbatim_guidance_present_no_warn(self):
        result = lint.lint_text(GOOD + VERBATIM_LINE, lease_dir=self._locks())
        self.assertNotIn("RESULT_JSON_VERBATIM_MISSING",
                         result.get("warnings") or [])

    def test_verbatim_no_acceptance_no_warn(self):
        result = lint.lint_text(HANDOFF, lease_dir=self._locks())
        self.assertNotIn("RESULT_JSON_VERBATIM_MISSING",
                         result.get("warnings") or [])

    def test_no_runnable_verify_command_warns(self):
        result = lint.lint_text(GOOD, lease_dir=self._locks())
        self.assertIn("NO_RUNNABLE_VERIFY_COMMAND", result["warnings"])

    def test_runnable_verify_command_no_warn(self):
        result = lint.lint_text(GOOD + RUNNABLE_LINE, lease_dir=self._locks())
        self.assertNotIn("NO_RUNNABLE_VERIFY_COMMAND",
                         result.get("warnings") or [])

    def test_no_acceptance_items_no_runnable_warn(self):
        result = lint.lint_text(HANDOFF, lease_dir=self._locks())
        self.assertNotIn("NO_RUNNABLE_VERIFY_COMMAND",
                         result.get("warnings") or [])

    def test_active_lease_overlap_warns(self):
        locks = self._locks()
        self._add_lease(locks, "peer-lane",
                        targets=["scripts/devin_brief_lint.py"])
        result = lint.lint_text(PINNED_GOOD, lease_dir=locks)
        self.assertIn("LEASE_SCOPE_OVERLAP", result["warnings"])
        self.assertTrue(any("peer-lane" in s for s in result["suggestions"]))

    def test_expired_lease_overlap_still_warns(self):
        locks = self._locks()
        self._add_lease(locks, "stale-lane",
                        targets=["scripts/devin_brief_lint.py"],
                        expires="2020-01-01T00:00:00+00:00")
        result = lint.lint_text(PINNED_GOOD, lease_dir=locks)
        # 디스패처는 만료 리스의 targetPaths도 충돌로 BLOCK한다 (devin_dispatch.ps1:643-648).
        self.assertIn("LEASE_SCOPE_OVERLAP", result["warnings"])

    def test_lease_parent_dir_overlap_warns(self):
        locks = self._locks()
        self._add_lease(locks, "tree-lane", targets=["scripts"])
        result = lint.lint_text(PINNED_GOOD, lease_dir=locks)
        self.assertIn("LEASE_SCOPE_OVERLAP", result["warnings"])

    def test_disjoint_lease_no_overlap_warn(self):
        locks = self._locks()
        self._add_lease(locks, "other-lane", targets=["docs/readme.md"])
        result = lint.lint_text(PINNED_GOOD, lease_dir=locks)
        self.assertNotIn("LEASE_SCOPE_OVERLAP", result.get("warnings") or [])
        self.assertNotIn("LEASE_SCOPE_UNPROVEN", result.get("warnings") or [])

    def test_corrupt_lease_row_warns(self):
        locks = self._locks()
        self._add_lease(locks, "broken-lane", write_json=False)
        result = lint.lint_text(PINNED_GOOD, lease_dir=locks)
        self.assertIn("LEASE_SCOPE_UNPROVEN", result["warnings"])

    def test_empty_locks_dir_no_lease_warn(self):
        result = lint.lint_text(PINNED_GOOD, lease_dir=self._locks())
        self.assertNotIn("LEASE_SCOPE_OVERLAP", result.get("warnings") or [])
        self.assertNotIn("LEASE_SCOPE_UNPROVEN", result.get("warnings") or [])

    def test_missing_locks_dir_no_lease_warn(self):
        locks = Path(self._locks()) / "absent"
        result = lint.lint_text(PINNED_GOOD, lease_dir=locks)
        self.assertNotIn("LEASE_SCOPE_OVERLAP", result.get("warnings") or [])

    def test_no_pinned_paths_skips_lease_scan(self):
        locks = self._locks()
        self._add_lease(locks, "broken-lane", write_json=False)
        self._add_lease(locks, "peer-lane", targets=["scripts"])
        result = lint.lint_text(HANDOFF, lease_dir=locks)
        self.assertNotIn("LEASE_SCOPE_OVERLAP", result.get("warnings") or [])
        self.assertNotIn("LEASE_SCOPE_UNPROVEN", result.get("warnings") or [])

    def test_canonical_target_mirrors_contract(self):
        canon = lint._canonical_target
        self.assertEqual("scripts/devin_brief_lint.py",
                         canon("scripts\\devin_brief_lint.py"))
        self.assertEqual("a/b/c.py", canon("./A/B/C.py"))
        self.assertEqual("", canon("../x.py"))
        self.assertEqual("", canon("a/.git/x.py"))

    def test_paths_overlap_mirrors_contract(self):
        self.assertTrue(lint._paths_overlap("a/b.py", "a/b.py"))
        self.assertTrue(lint._paths_overlap("a/b/c.py", "a/b"))
        self.assertTrue(lint._paths_overlap("a/b", "a/b/c.py"))
        self.assertFalse(lint._paths_overlap("a/bx.py", "a/b"))
        self.assertFalse(lint._paths_overlap("ab/c.py", "a/b"))


if __name__ == "__main__":
    unittest.main()
