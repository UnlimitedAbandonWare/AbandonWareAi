"""WP2 focused local-store identity tests; no network, providers, or shared build.

Run: python -B scripts/test_orchestra_signal_link_identity.py
Synthetic handoff maps below are fixtures, not dispatcher integration evidence.
"""
import errno
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, BrokenBarrierError
from types import SimpleNamespace
from unittest.mock import patch

import orchestra_signal as sut
import owned_file_lock as lock_module

METRICS = {"links": [], "referenceChecks": 0, "orphanReferences": 0,
           "mappingAttempts": 0, "duplicateSideEffects": 0}


class LinkIdentityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wp2-orchestra-")
        self.addCleanup(self.temp.cleanup)
        self.store = Path(self.temp.name)

    def new(self, summary, parent=None, sender="user", **extra):
        args = dict(store=str(self.store), sender=sender, kind="idea", lane=None,
                    priority="P1", evidence_tier="evidence_needed", summary=summary,
                    notes=None, files=None, parent=parent, from_task="wp2-fixture",
                    from_chat=None, budget_live=0, budget_restarts=0, to="orchestra")
        args.update(extra)
        return sut.cmd_new(SimpleNamespace(**args))

    def read(self, sid):
        return sut.load_signal(self.store, sid)[0]

    def snapshot(self):
        return {str(p.relative_to(self.store)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.store.rglob("*.json")}

    def link(self, parent, child):
        result = sut.cmd_link(SimpleNamespace(store=self.store, parent=parent, child=child))
        errors = {s["id"]: sut.validate_signal(s) for s, _ in sut.iter_signals(self.store)}
        METRICS["links"].append({"test": self.id(), "valid": not any(errors.values()),
                                 "errors": {k: v for k, v in errors.items() if v}})
        return result

    def assert_valid(self):
        for sig, _ in sut.iter_signals(self.store):
            self.assertEqual([], sut.validate_signal(sig), sig["id"])

    def assert_bidirectional_edges(self):
        rows = {sig["id"]: sig for sig, _ in sut.iter_signals(self.store) if isinstance(sig, dict)}
        for sig in rows.values():
            parent_id = sig.get("parentId")
            if parent_id:
                self.assertIn(parent_id, rows)
                self.assertIn(sig["id"], rows[parent_id].get("children", []))
            for child_id in sig.get("children", []):
                self.assertIn(child_id, rows)
                self.assertEqual(sig["id"], rows[child_id].get("parentId"))

    def fail_link_write(self, fail_at):
        real_write = sut._atomic_write
        state = {"count": 0, "hit": False}

        def flaky_write(path, payload):
            state["count"] += 1
            if state["count"] == fail_at:
                state["hit"] = True
                raise PermissionError("injected link write failure")
            return real_write(path, payload)

        return patch.object(sut, "_atomic_write", side_effect=flaky_write), state

    def check_refs(self, ids):
        for sid in ids:
            METRICS["referenceChecks"] += 1
            found = sut.find_signal(self.store, sid)
            METRICS["orphanReferences"] += int(found is None)
            self.assertIsNotNone(found, sid)
            self.assertEqual(sid, self.read(sid)["id"])

    def test_legacy_creation_canonical_golden_ids(self):
        root = self.new("WP2 root", files=["b.py", "a.py"])
        child = self.new("WP2 root", parent="0123456789ab", files=["a.py", "b.py"])
        self.assertEqual("0be3ead409c5", root["id"])
        self.assertEqual("ab8c68366af1", child["id"])
        self.assert_valid()

    def test_aged_legacy_signal_lock_is_preserved(self):
        signal_path = self.store / "signal"
        marker = signal_path.with_suffix(".lock")
        original = json.dumps({"pid": os.getpid()}).encode()
        marker.write_bytes(original)
        old = time.time() - 7200
        os.utime(marker, (old, old))
        with patch.object(sut, "LOCK_TIMEOUT_SECONDS", 0):
            with self.assertRaisesRegex(sut.SignalError, "signal-lock-timeout"):
                with sut.signal_lock(signal_path):
                    self.fail("entered a live owner's critical section")
        self.assertEqual(marker.read_bytes(), original)

    def test_real_holder_exit_releases_guard_and_allows_safe_reclaim(self):
        signal_path = self.store / "signal"
        marker = signal_path.with_suffix(".lock")
        ready = self.store / "ready"
        code = (
            "from pathlib import Path; import os,sys; "
            "from contextlib import ExitStack; from orchestra_signal import signal_lock; "
            "stack=ExitStack(); stack.enter_context(signal_lock(Path(sys.argv[1]))); "
            "Path(sys.argv[2]).write_text(str(os.getpid())); sys.stdin.read(); os._exit(0)"
        )
        with subprocess.Popen([sys.executable, "-B", "-c", code, str(signal_path), str(ready)],
                              cwd=Path(sut.__file__).parent, stdin=subprocess.PIPE) as holder:
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and holder.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.is_file())
                original = marker.read_bytes()
                self.assertEqual(json.loads(original)["pid"], int(ready.read_text()))
                old = time.time() - 7200
                os.utime(marker, (old, old))
                with patch.object(sut, "LOCK_TIMEOUT_SECONDS", 0):
                    with self.assertRaisesRegex(sut.SignalError, "signal-lock-timeout"):
                        with sut.signal_lock(signal_path):
                            self.fail("entered a live owner's critical section")
                self.assertEqual(marker.read_bytes(), original)
            finally:
                holder.stdin.close()
                holder.wait(timeout=5)
        self.assertEqual(holder.returncode, 0)
        self.assertEqual(marker.read_bytes(), original)
        with sut.signal_lock(signal_path):
            self.assertNotEqual(marker.read_bytes(), original)
            self.assertEqual(json.loads(marker.read_bytes())["pid"], os.getpid())
        self.assertFalse(marker.exists())

    def test_unlock_retains_a_different_generation(self):
        signal_path = self.store / "signal"
        marker = signal_path.with_suffix(".lock")
        with sut.signal_lock(signal_path):
            successor = b'{"pid":1234,"generation":"successor"}'
            marker.write_bytes(successor)
        self.assertEqual(marker.read_bytes(), successor)

    def test_partial_owner_write_leaves_no_authoritative_marker(self):
        signal_path = self.store / "signal"
        marker = signal_path.with_suffix(".lock")
        real_temp = tempfile.NamedTemporaryFile

        def fail_after_partial_write(**options):
            stream = real_temp(**options)
            write = stream.write

            def write_partial(value):
                write(value[:11])
                raise OSError(errno.ENOSPC, "synthetic marker write failure")

            stream.write = write_partial
            return stream

        with patch.object(lock_module.tempfile, "NamedTemporaryFile", side_effect=fail_after_partial_write):
            with self.assertRaises(OSError) as raised:
                with sut.signal_lock(signal_path):
                    self.fail("partial owner marker entered the critical section")
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assertFalse(marker.exists())
        self.assertFalse(list(self.store.glob("*.owner-pending")))
        with sut.signal_lock(signal_path):
            self.assertTrue(marker.is_file())

    def test_concurrent_create_has_one_winner_across_inboxes(self):
        write = sut.write_signal
        barrier = Barrier(2)

        def create(to):
            barrier.wait(timeout=4)
            return self.new("concurrent signal", to=to)

        def delayed_write(*args, **kwargs):
            # On the old code both creates reach this seam before either writes.
            try:
                writes.wait(timeout=0.3)
            except BrokenBarrierError:
                pass
            return write(*args, **kwargs)

        writes = Barrier(2)
        with patch.object(sut, "write_signal", side_effect=delayed_write):
            with ThreadPoolExecutor(max_workers=2) as pool:
                rows = list(pool.map(create, ("codex", "gptpro")))
        self.assertEqual([False, True], sorted(row["stored"] for row in rows))
        self.assertEqual(1, len(self.snapshot()))

    def test_link_refuses_state_changed_after_snapshot(self):
        parent = self.new("snapshot parent")["id"]
        child = self.new("snapshot child")["id"]
        path = sut.find_signal(self.store, child)
        fingerprint = sut.fingerprint
        changed = False

        def change_before_fingerprint(target):
            nonlocal changed
            if target == path and not changed:
                changed = True
                sig = json.loads(path.read_bytes())
                sig["status"] = "in-progress"
                sut._atomic_write(path, sig)
            return fingerprint(target)

        with patch.object(sut, "fingerprint", side_effect=change_before_fingerprint):
            with self.assertRaisesRegex(sut.SignalError, "lost-update-conflict"):
                self.link(parent, child)
        self.assertEqual("in-progress", self.read(child)["status"])

    def test_parent_at_create_then_link(self):
        p = self.new("parent")["id"]
        c = self.new("child", parent=p, sender="grokbot")["id"]
        self.assert_valid()
        self.link(p, c)
        self.assertEqual(c, self.read(c)["id"])
        self.assertEqual([c], self.read(p)["children"])
        self.assert_valid()

    def test_link_keeps_original_id_path_and_validates(self):
        p, c = self.new("parent")["id"], self.new("child")["id"]
        original_path = sut.find_signal(self.store, c)
        self.link(p, c)
        self.assertEqual(original_path, sut.find_signal(self.store, c))
        self.assertEqual(c, self.read(c)["id"])
        self.assertEqual(p, self.read(c)["parentId"])
        self.assert_valid()

    def test_repeated_link_is_byte_idempotent(self):
        p, c = self.new("parent")["id"], self.new("child", sender="grokbot")["id"]
        self.link(p, c)
        before = self.snapshot()
        self.link(p, c)
        self.assertEqual(before, self.snapshot())
        self.assertEqual([c], self.read(p)["children"])
        self.assertEqual(1, self.read(c)["roundtrips"])
        self.assert_valid()

    def test_multiple_children_have_no_duplicates(self):
        p = self.new("parent")["id"]
        children = [self.new("child-" + str(i))["id"] for i in range(10)]
        for c in children:
            self.link(p, c)
            self.link(p, c)
        self.assertEqual(children, self.read(p)["children"])
        self.check_refs(children)
        self.assertEqual(11, len(list(sut.iter_signals(self.store))))
        self.assert_valid()

    def test_existing_descendant_and_external_references_remain_resolvable(self):
        p, c = self.new("parent")["id"], self.new("child")["id"]
        grandchildren = [self.new("grandchild-" + str(i), parent=c)["id"] for i in range(4)]
        for g in grandchildren:
            self.link(c, g)
        external_ids = [p, c, *grandchildren]
        self.link(p, c)
        self.check_refs(external_ids)
        self.assertEqual(grandchildren, self.read(c)["children"])
        for g in grandchildren:
            self.assertEqual(c, self.read(g)["parentId"])
        self.assert_valid()

    def test_new_with_linked_parent_context_dedupes_to_original_id(self):
        p, c = self.new("parent")["id"], self.new("child")["id"]
        self.link(p, c)
        before = self.snapshot()
        for _ in range(3):
            again = self.new("child", parent=p)
            self.assertFalse(again["stored"])
            self.assertEqual(c, again["id"])
        self.assertEqual(before, self.snapshot())
        self.assert_valid()

    def test_completed_mapping_survives_duplicate_handoff_receive_done(self):
        p, c = self.new("parent")["id"], self.new("work item", sender="codex")["id"]
        # Synthetic receiver/completion ledger: keyed by the already-issued ID.
        ledger = {phase: {c: phase + "-receipt"} for phase in ("handoff", "receive", "done")}
        original = json.loads(json.dumps(ledger))
        self.link(p, c)
        sut.cmd_move(SimpleNamespace(store=self.store, id=c, to="outbox/codex",
                                     status="in-progress", lane=None))
        sut.cmd_move(SimpleNamespace(store=self.store, id=c, to="archive", status="done", lane=None))
        before = self.snapshot()
        for _ in range(3):
            replay = self.new("work item", parent=p, sender="codex")
            self.assertFalse(replay["stored"])
            sid = replay["id"]
            self.check_refs([sid])
            for phase in ledger:
                METRICS["mappingAttempts"] += 1
                if sid not in ledger[phase]:
                    METRICS["duplicateSideEffects"] += 1
                    ledger[phase][sid] = "unexpected-side-effect"
            self.assertEqual(c, sid)
            self.assertEqual("done", self.read(sid)["status"])
        self.assertEqual(original, ledger)
        self.assertEqual(before, self.snapshot())
        self.assert_valid()

    def test_different_creation_parents_remain_distinct(self):
        a, b = self.new("a")["id"], self.new("b")["id"]
        x, y = self.new("child", parent=a)["id"], self.new("child", parent=b)["id"]
        self.assertNotEqual(x, y)
        self.assertEqual(x, self.new("child", parent=a)["id"])
        self.assertEqual(y, self.new("child", parent=b)["id"])
        self.assert_valid()

    def test_reparent_preserves_identity_and_removes_old_backlink(self):
        a, b = self.new("a")["id"], self.new("b")["id"]
        c = self.new("child", parent=a)["id"]
        self.link(a, c)
        self.link(b, c)
        self.assertNotIn(c, self.read(a)["children"])
        self.assertEqual([c], self.read(b)["children"])
        self.assertEqual(b, self.read(c)["parentId"])
        self.check_refs([c])
        self.assertEqual(c, self.new("child", parent=b)["id"])
        self.assert_valid()

    def test_mid_link_permission_error_write_2_rolls_back_new_link(self):
        p, c = self.new("parent")["id"], self.new("child")["id"]
        before = self.snapshot()
        failing, state = self.fail_link_write(2)
        with failing:
            with self.assertRaises(PermissionError):
                self.link(p, c)
        self.assertTrue(state["hit"])
        self.assertEqual(before, self.snapshot())
        self.assertIsNone(self.read(c)["parentId"])
        self.assertNotIn(c, self.read(p).get("children", []))
        self.assert_bidirectional_edges()
        self.assert_valid()

    def test_mid_link_permission_error_write_3_rolls_back_reparent(self):
        a, b = self.new("a")["id"], self.new("b")["id"]
        c = self.new("child", parent=a)["id"]
        self.link(a, c)
        before = self.snapshot()
        failing, state = self.fail_link_write(3)
        with failing:
            with self.assertRaises(PermissionError):
                self.link(b, c)
        self.assertTrue(state["hit"])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(a, self.read(c)["parentId"])
        self.assertEqual([c], self.read(a)["children"])
        self.assertNotIn(c, self.read(b).get("children", []))
        self.assert_bidirectional_edges()
        self.assert_valid()

    def test_continuation_refuses_missing_or_wrong_task_parent_without_writes(self):
        foreign = self.new("other task", from_task="another-task")["id"]
        before = self.snapshot()
        for parent in ("0123456789ab", foreign):
            with self.subTest(parent=parent):
                with self.assertRaisesRegex(sut.SignalError, "continuation-parent-task-mismatch"):
                    self.new("return", parent=parent, sender="agy", kind="verify-finding",
                             continuation=True, notes="Focused test completed.")
                self.assertEqual(before, self.snapshot())

    def test_continuation_reparent_rejects_different_task_and_keeps_roundtrip(self):
        from orchestra_paste import render_continuation

        parent = self.new("handoff", sender="codex", kind="codex-brief",
                          continuation=True, notes="Resume the focused test.")["id"]
        foreign = self.new("other task", from_task="another-task")["id"]
        child = self.new("return", parent=parent, sender="agy", kind="verify-finding",
                         continuation=True, notes="Focused test completed.")["id"]
        self.link(parent, child)
        before = self.snapshot()
        with self.assertRaisesRegex(sut.SignalError, "continuation-parent-task-mismatch"):
            self.link(foreign, child)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(1, self.read(child)["roundtrips"])
        self.assertIn("Focused test completed.",
                      render_continuation("codex", self.read(child), self.read(parent)))

    def test_link_rejects_duplicate_target_context_without_writes(self):
        a, b = self.new("a")["id"], self.new("b")["id"]
        c = self.new("child", parent=a)["id"]
        self.new("child", parent=b)
        before = self.snapshot()
        with self.assertRaises(sut.SignalError):
            self.link(b, c)
        self.assertEqual(before, self.snapshot())

    def test_linked_content_tamper_remains_invalid(self):
        p, c = self.new("parent")["id"], self.new("child")["id"]
        self.link(p, c)
        child = self.read(c)
        self.assertEqual([], sut.validate_signal(child))
        for field, replacement in (("summary", "changed"), ("files", ["new.py"]),
                                    ("from", "codex"), ("kind", "question"),
                                    ("identityParentId", p)):
            changed = dict(child, **{field: replacement})
            self.assertIn("id-content-hash-mismatch", sut.validate_signal(changed))

    def test_invalid_identity_parent_shape_rejected(self):
        child = self.new("child")["signal"]
        child["identityParentId"] = "bad"
        child["id"] = sut.signal_id(child)
        self.assertIn("identityParentId-not-12hex", sut.validate_signal(child))

    def test_invalid_input_cannot_be_laundered_by_link(self):
        p, c = self.new("parent")["id"], self.new("child")["id"]
        child, path = sut.load_signal(self.store, c)
        child["summary"] = "changed without rehash"
        path.write_text(json.dumps(child), encoding="utf-8")
        before = self.snapshot()
        with self.assertRaises(sut.SignalError):
            self.link(p, c)
        self.assertEqual(before, self.snapshot())

    def test_self_link_rejected_without_writes(self):
        p = self.new("parent")["id"]
        before = self.snapshot()
        with self.assertRaises(sut.SignalError):
            self.link(p, p)
        self.assertEqual(before, self.snapshot())

    def test_cycle_rejected_without_writes(self):
        p = self.new("parent")["id"]
        c = self.new("child", parent=p)["id"]
        self.link(p, c)
        before = self.snapshot()
        with self.assertRaises(sut.SignalError):
            self.link(c, p)
        self.assertEqual(before, self.snapshot())


    def test_review_f1_rejects_corrupt_duplicate_without_writes(self):
        c = self.new("original", files=["b.py", "a.py"])["id"]
        child, path = sut.load_signal(self.store, c)
        child["summary"] = "changed-without-rehash"
        path.write_text(json.dumps(child), encoding="utf-8")
        self.assertIn("id-content-hash-mismatch", sut.validate_signal(child))
        before = self.snapshot()
        with self.assertRaisesRegex(sut.SignalError, "invalid-existing"):
            self.new("changed-without-rehash", files=["a.py", "b.py"])
        self.assertEqual(before, self.snapshot())

    def test_review_f1_malformed_matching_candidate_is_structured_error(self):
        c = self.new("malformed candidate")["id"]
        child, path = sut.load_signal(self.store, c)
        child["files"] = [{"not": "a path"}, 7]
        path.write_text(json.dumps(child), encoding="utf-8")
        before = self.snapshot()
        with self.assertRaisesRegex(sut.SignalError, "invalid-existing"):
            self.new("malformed candidate")
        self.assertEqual(before, self.snapshot())

    def test_review_f1_unrelated_malformed_records_do_not_block_new(self):
        folder = self.store / "inbox/orchestra"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "000000000000.json").write_text("[]", encoding="utf-8")
        (folder / "000000000001.json").write_text(json.dumps({
            "id": "000000000001", "files": [{"not": "a path"}, 7]}), encoding="utf-8")
        result = self.new("unrelated valid request")
        self.assertTrue(result["stored"])
        self.assertEqual([], sut.validate_signal(result["signal"]))

    def test_review_f2_ambiguous_alias_rejected_in_both_orders(self):
        from unittest.mock import patch
        a, b = self.new("parent A")["id"], self.new("parent B")["id"]
        c = self.new("alias-1", parent=a)["id"]
        self.link(a, c)
        self.link(b, c)
        d = self.new("alias-1")["id"]
        self.link(a, d)
        self.assertEqual(b, self.read(c)["parentId"])
        self.assertEqual(a, self.read(d)["parentId"])
        self.assert_valid()
        before = self.snapshot()
        rows = list(sut.iter_signals(self.store))
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                ordered = list(reversed(rows)) if reverse else rows
                with patch.object(sut, "iter_signals", return_value=iter(ordered)):
                    with self.assertRaisesRegex(sut.SignalError, "ambiguous-signal-context"):
                        self.new("alias-1", parent=a)
                self.assertEqual(before, self.snapshot())
        self.check_refs([c, d])

    def test_review_f2_issued_only_wrong_parent_rejected(self):
        a, b = self.new("parent A")["id"], self.new("parent B")["id"]
        c = self.new("issued-only", parent=a)["id"]
        self.link(a, c)
        self.link(b, c)
        before = self.snapshot()
        with self.assertRaisesRegex(sut.SignalError, "identity-context-conflict"):
            self.new("issued-only", parent=a)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(c, self.new("issued-only", parent=b)["id"])
        self.assertEqual(b, self.read(c)["parentId"])
        self.assert_valid()

    def test_review_f3_marker_types_are_structured_invalid(self):
        child = self.new("marker types")["signal"]
        for marker in (7, [], {}, True):
            with self.subTest(marker=marker):
                malformed = dict(child, identityParentId=marker)
                errors = sut.validate_signal(malformed)
                self.assertIn("identityParentId-not-12hex", errors)
                self.assertIn("id-content-hash-mismatch", errors)

    def test_review_f3_marker_cli_has_json_without_traceback(self):
        import subprocess
        import sys
        child = self.new("marker CLI")["signal"]
        for i, marker in enumerate((7, [], {}, True)):
            with self.subTest(marker=marker):
                path = self.store / ("invalid-marker-" + str(i) + ".json")
                path.write_text(json.dumps(dict(child, identityParentId=marker)), encoding="utf-8")
                proc = subprocess.run([sys.executable, "-B", str(Path(sut.__file__)),
                    "validate", "--store", str(self.store), "--file", str(path)],
                    capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(0, proc.returncode, proc.stderr)
                result = json.loads(proc.stdout)
                self.assertFalse(result["valid"])
                self.assertIn("identityParentId-not-12hex", result["errors"])
                self.assertNotIn("Traceback", proc.stderr)

    def test_review_valid_identity_parent_null_and_hex_stay_valid(self):
        a = self.new("parent A")["id"]
        for parent in (None, a):
            child = self.new("valid marker", parent=parent)["signal"]
            child["identityParentId"] = parent
            self.assertEqual([], sut.validate_signal(json.loads(json.dumps(child))))

    def test_review_links_preserve_affected_current_relation_integrity(self):
        a, b = self.new("parent A")["id"], self.new("parent B")["id"]
        c, d = self.new("child")["id"], self.new("descendant")["id"]
        self.link(a, c)
        self.link(c, d)
        original_paths = {sid: sut.find_signal(self.store, sid) for sid in (a, b, c, d)}
        self.link(b, c)
        for sig, _ in sut.iter_signals(self.store):
            if sig.get("parentId"):
                self.assertIn(sig["id"], self.read(sig["parentId"])["children"])
            for sid in sig.get("children", []):
                self.assertEqual(sig["id"], self.read(sid)["parentId"])
            self.assertEqual(original_paths[sig["id"]], sut.find_signal(self.store, sig["id"]))
        self.assert_valid()


if __name__ == "__main__":
    unittest.main(verbosity=2)
