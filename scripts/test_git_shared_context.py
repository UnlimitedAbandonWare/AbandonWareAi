import hashlib
import json
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import git_shared_context as context


class BlobWarningTests(unittest.TestCase):
    def test_python_warning_identifies_each_path_for_the_same_blob(self):
        paths = ("scripts/one.py", "tools/two.py")
        source = b"def pattern():\n    return '\\d'\n"
        oid = "a" * 40
        header = f"{oid} blob {len(source)}\n".encode("ascii")
        batch = (header + source + b"\n") * len(paths)
        with patch.object(context, "git", side_effect=[header * len(paths), batch]), \
                warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter("always")
            parsed = context.parse_blobs(Path("."), [(path, oid) for path in paths])

        category = SyntaxWarning if sys.version_info >= (3, 12) else DeprecationWarning
        self.assertEqual([(w.filename, w.lineno, w.category) for w in seen],
                         [(f"<{path}>", 2, category) for path in paths])
        expected = context.symbols(".py", b"def pattern():\n    return '\\\\d'\n")
        self.assertEqual(expected["coverage"], "ast")
        self.assertEqual(parsed, dict.fromkeys(paths, expected))


class GitStageTests(unittest.TestCase):
    def test_reconcile_refreshes_missing_guidance_once_without_bypassing_approval(self):
        branch, sha, parent = context.WORK_BRANCH, "a" * 40, "b" * 40
        paths = {path: "c" * 40 for path, _ in context.INDEX_LINKS}
        with patch.object(context, "inventory", return_value=(paths, 0)), patch.object(context, "resolve", return_value=None):
            files, meta = context.build(Path("."), branch, sha, "published", {}, {}, "PASS",
                                        time.monotonic(), validator=sha)

        def read(root, command, spec):
            self.assertEqual(command, "show")
            return files[spec.split(":", 1)[1]]

        def reconcile():
            return context.publish(Path("."), branch, "origin", time.monotonic(), reconcile=True)

        with patch.multiple(context, git=read, resolve=lambda *_: "d" * 40,
                            approved_remote=lambda *a, **kw: None, ensure_object=lambda *a, **kw: None,
                            remote_head=lambda root, name, ref: parent if "ai-context/" in ref else sha,
                            verify_metadata_history=lambda *_: None, metadata_tree=lambda *_: files), \
                patch.object(context.os, "environ", {}):
            self.assertEqual(reconcile()["result"], "unchanged")
            files["INDEX.md"] = b"".join(line for line in files["INDEX.md"].splitlines(True)
                                         if not line.startswith(b"5. Return corrections"))
            files["CHECKPOINT.json"] = context.encoded(dict(meta, indexSha256=context.digest(files["INDEX.md"])))
            with self.assertRaisesRegex(context.ContextError, "publication-approval-absent"):
                reconcile()

    def test_migration_validates_parent_links_using_its_own_scope(self):
        extra = ("docs/kb/extra.md", "Future reference")
        paths = {path: "c" * 40 for path, _ in (*context.INDEX_LINKS, extra)}
        with patch.object(context, "inventory", return_value=(paths, 0)), patch.object(context, "resolve", return_value=None):
            files, _ = context.build(Path("."), context.WORK_BRANCH, "a" * 40, "published",
                                     {}, {}, "PASS", time.monotonic(), validator="b" * 40)
        self.assertNotIn(extra[0].encode(), files["INDEX.md"])
        with patch.object(context, "SCOPE_VERSION", 5), patch.object(context, "INDEX_LINKS", (*context.INDEX_LINKS, extra)):
            _, previous = context.load_previous(*(files[k] for k in context.SNAPSHOT_FILES),
                                                context.WORK_BRANCH, "published", files["INDEX.md"])
        self.assertIn(extra[0], previous)
        self.assertIn(b".ai-context/OPERATIONS.md", files["INDEX.md"].split(b"- [Reviewed")[0])

    def test_publication_requires_all_seven_pinned_references(self):
        sha = "a" * 40
        refs = [f"- [link]({context.REPO}/blob/{sha}/{path})\n".encode() for path, _ in context.INDEX_LINKS]
        self.assertEqual(len(refs), 7)
        self.assertTrue(context.complete_references(b"".join(refs), sha))
        for missing in refs:
            with self.subTest(missing=missing):
                self.assertFalse(context.complete_references(b"".join(refs).replace(missing, b""), sha))
        self.assertFalse(context.complete_references(b"".join(refs), "b" * 40))

    def test_checkpoint_rejects_rehashed_mixed_snapshots_and_missing_digests(self):
        branch, sha, validator = context.WORK_BRANCH, "a" * 40, "b" * 40
        with patch.object(context, "inventory", return_value=({".ai-context/MEMORY.md": "c" * 40}, 0)), \
                patch.object(context, "resolve", return_value=None):
            files, meta = context.build(Path("."), branch, sha, "published", {}, {}, "PASS",
                                        time.monotonic(), validator=validator)
        def load(checkpoint, latest=files["LATEST.md"], entry=files["INDEX.md"]):
            return context.load_checkpoint(context.encoded(checkpoint), files["SOURCE_MAP.json"],
                                           files["DELTA.json"], latest, branch, "published", entry)
        self.assertEqual(load(meta), meta)
        for key in ("latestSha256", "indexSha256"):
            with self.subTest(missing=key), self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
                load({k: v for k, v in meta.items() if k != key})
        for original in (branch, sha, validator):
            latest = files["LATEST.md"].replace(original.encode(), b"d" * 40)
            with self.subTest(mixed=original), self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
                load(dict(meta, latestSha256=context.digest(latest)), latest=latest)
        entry = files["INDEX.md"].replace(sha.encode(), b"d" * 40)
        with self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
            load(dict(meta, indexSha256=context.digest(entry)), entry=entry)
        extra = b"- prepared source: [contradiction](unverified)\n" + files["LATEST.md"]
        with self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
            load(dict(meta, latestSha256=context.digest(extra)), latest=extra)
        for entry in (f"({context.REPO}/tree/{branch})".encode(), files["INDEX.md"].split(b"- [Reviewed")[0]):
            with self.subTest(truncated=len(entry)), self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
                context.load_previous(context.encoded(dict(meta, indexSha256=context.digest(entry))),
                                      files["SOURCE_MAP.json"], files["DELTA.json"], files["LATEST.md"],
                                      branch, "published", entry)

    def test_checkpoint_rejects_missing_memory_hub_or_feed_even_after_rehash(self):
        paths = ("docs/kb/GITHUB_MEMORY_HUB.ko.md", "docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md")
        inventory = {path: "c" * 40 for path in paths}
        with patch.object(context, "inventory", return_value=(inventory, 0)), \
                patch.object(context, "resolve", return_value=None):
            files, meta = context.build(Path("."), context.WORK_BRANCH, "a" * 40, "prepared",
                                        {}, {}, "NOT_RUN", time.monotonic())
        for path in paths:
            entry = b"".join(line for line in files["INDEX.md"].splitlines(True) if path.encode() not in line)
            checkpoint = context.encoded(dict(meta, indexSha256=context.digest(entry)))
            with self.subTest(missing=path), self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
                context.load_previous(checkpoint, files["SOURCE_MAP.json"], files["DELTA.json"],
                                      files["LATEST.md"], context.WORK_BRANCH, "prepared", entry)

    def test_same_source_scope_upgrade_cannot_be_reversed_by_older_validator(self):
        branch, sha = context.WORK_BRANCH, "a" * 40
        hub = "docs/kb/GITHUB_MEMORY_HUB.ko.md"
        with tempfile.TemporaryDirectory() as temp, patch.object(context, "resolve", return_value=sha), \
                patch.object(context, "git") as git, patch.object(context, "inventory") as inventory:
            root = Path(temp)
            output = root / "snapshot.json"
            git.return_value.returncode = 0
            inventory.return_value = ({".ai-context/MEMORY.md": "b" * 40}, 0)
            with patch.object(context, "SCOPE_VERSION", 3):
                context.local(root, branch, output, time.monotonic())
            self.assertNotIn(hub, json.loads(output.read_bytes())["INDEX.md"])
            inventory.return_value = ({".ai-context/MEMORY.md": "b" * 40, hub: "c" * 40}, 0)
            result = context.local(root, branch, output, time.monotonic())
            self.assertEqual(result["previousSourceSha"], sha)
            self.assertEqual(result["scopeVersion"], context.SCOPE_VERSION)
            good = output.read_bytes()
            self.assertIn(f"/blob/{sha}/{hub}", json.loads(good)["INDEX.md"])
            with patch.object(context, "SCOPE_VERSION", 3):
                with self.assertRaisesRegex(context.ContextError, "newer-context-scope"):
                    context.local(root, branch, output, time.monotonic())
            self.assertEqual(output.read_bytes(), good)
            self.assertEqual(context.local(root, branch, output, time.monotonic())["result"], "unchanged")

    def test_option_prefixed_failures_are_distinct_and_redacted(self):
        cases = [
            (("-c", "fetch.negotiationAlgorithm=noop", "fetch", "--stdin", "origin"),
             "missing-source-blobs"),
            (("-c", "core.fileMode=false", "diff-index", "--quiet", "HEAD"),
             "publication-guard"),
            (("-c", "core.hooksPath=.githooks", "-c", "publish.allowRef=private",
              "push", "origin", "private"), "context-push"),
        ]
        with patch.object(context.subprocess, "run") as run:
            run.return_value.returncode = 128
            run.return_value.stderr = b"private path and remote URL"
            for args, stage in cases:
                with self.subTest(stage=stage), self.assertRaises(context.ContextError) as exc:
                    context.git(Path("."), *args)
                self.assertEqual(str(exc.exception), f"git-{stage}-exit-128")
                self.assertEqual(exc.exception.receipt, {})


class SharedContextTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / "repo"
        self.root.mkdir()
        self.remote = self.root.parent / "remote.git"
        self.branch = context.VALIDATION_BRANCH
        self.ref = f"refs/heads/ai-context/{self.branch}"
        self.output = self.root.parent / "context.json"
        self.git("init", "-q", "--initial-branch", self.branch)
        self.git("init", "-q", "--bare", str(self.remote))
        self.git("remote", "add", "origin", str(self.remote))
        self.file = "scripts/service.py"
        self.write(self.file, "def initial():\n    return 1\n")
        self.initial = self.commit("initial")

    def git(self, *args):
        return context.git(self.root, "-c", "user.name=Fixture", "-c",
                           "user.email=fixture@example.invalid", *args).decode().strip()

    def write(self, path, body):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def refresh(self):
        return context.local(self.root, self.branch, self.output, time.monotonic())

    def snapshot(self):
        return json.loads(self.output.read_bytes())

    def push_and_publish(self):
        self.git("push", "origin", self.branch)
        with patch.object(context, "verify_checkout"):
            return self.publish()

    def publish(self, **kwargs):
        return context.publish(self.root, self.branch, "origin", time.monotonic(), fixture=True, **kwargs)

    def test_duplicate_and_dirty_input(self):
        self.write(self.file, "def uncommitted():\n    pass\n")
        self.assertEqual(self.refresh()["sourceFilesRead"], 1)
        first = self.output.read_bytes()
        self.assertIn(b"initial", first)
        self.assertNotIn(b"uncommitted", first)
        with patch.object(context, "inventory", side_effect=AssertionError):
            self.assertEqual(self.refresh()["result"], "unchanged")
        self.assertEqual(first, self.output.read_bytes())

    def test_ancestry_error_keeps_last_known_snapshot(self):
        self.refresh()
        previous = self.output.read_bytes()
        self.write(self.file, "def newer():\n    pass\n")
        self.commit("newer")
        original = context.git

        def fail_ancestry(root, *args, **kwargs):
            if args[0] == "merge-base":
                return context.subprocess.CompletedProcess(args, 128)
            return original(root, *args, **kwargs)

        with patch.object(context, "git", side_effect=fail_ancestry):
            with self.assertRaisesRegex(context.ContextError, "source-ancestry-unavailable"):
                self.refresh()
        self.assertEqual(previous, self.output.read_bytes())

    def test_missing_event_rename_delete_and_rewrite(self):
        self.refresh()
        self.write(self.file, "def added():\n    pass\n")
        self.commit("missed event")
        self.git("mv", self.file, "scripts/new.py")
        self.write("main/resources/application.yml", "password: private-text\n")
        self.commit("rename")
        receipt = self.refresh()
        self.assertEqual(receipt["previousSourceSha"], self.initial)
        delta = json.loads(self.snapshot()["DELTA.json"])
        self.assertEqual(delta, {
            "main/resources/application.yml": {"status": "A"},
            self.file: {"status": "D", "removedSymbols": ["initial"]},
            "scripts/new.py": {"status": "A", "addedSymbols": ["added"]},
        })
        self.assertNotIn(b"private-text", self.output.read_bytes())
        self.git("reset", "--hard", self.initial)
        receipt = self.refresh()
        self.assertEqual(receipt["transition"], "history-rewrite-or-missing-base")
        self.assertNotIn("scripts/new.py", json.loads(self.snapshot()["SOURCE_MAP.json"]))

    def test_branch_fence_and_generated_metadata(self):
        self.refresh()
        snapshot = self.snapshot()
        with self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
            context.load_previous(snapshot["CHECKPOINT.json"].encode(),
                                  snapshot["SOURCE_MAP.json"].encode(),
                                  snapshot["DELTA.json"].encode(),
                                  snapshot["LATEST.md"].encode(), "main", "local")
        self.write(".ai-context/CHECKPOINT.json", "{}\n")
        self.commit("synthetic generated file")
        receipt = self.refresh()
        self.assertEqual(receipt["changedPathsInScope"], 0)
        self.assertEqual(receipt["sourceFilesRead"], 0)
        self.write(".ai-context/OPERATIONS.md", "Reviewed operational notes.\n")
        self.commit("reviewed context document")
        self.assertEqual(self.refresh()["changedPathsInScope"], 1)
        self.assertIn(".ai-context/OPERATIONS.md", json.loads(self.snapshot()["DELTA.json"]))

    def test_secret_values_comments_and_links_are_excluded(self):
        self.write("main/resources/.env.prod", "SENSITIVE_EXAMPLE=secret-value\n")
        self.write("main/java/pkg/Sample.java", '''
// class Bogus
public class Sample {
    private String secret = "class StringPrompt";
    @GetMapping("/route-that-is-not-exported")
    public String actual() { return secret; }
}
''')
        self.commit("safe metadata fixture")
        self.refresh()
        payload = self.output.read_bytes()
        for fragment in (b"SENSITIVE_EXAMPLE", b".env.prod", b"secret-value",
                         b"Bogus", b"StringPrompt", b"route-that-is-not-exported"):
            self.assertNotIn(fragment, payload)
        self.assertIn(b"actual", payload)

    def test_real_push_publication_duplicate_and_failure(self):
        receipt = self.push_and_publish()
        self.assertEqual(receipt["sourceSha"], self.initial)
        published = context.remote_head(self.root, "origin", self.ref)
        self.assertEqual(receipt["contextCommit"], published)
        with patch.object(context, "verify_checkout", side_effect=AssertionError):
            self.assertEqual(self.publish()["result"], "unchanged")
        self.write(self.file, "def next_version():\n    return 2\n")
        latest = self.commit("next")
        with self.assertRaisesRegex(context.ContextError, "checkout-must-match"):
            self.publish()
        self.git("push", "origin", self.branch)
        with patch.object(context, "verify_checkout",
                          side_effect=context.ContextError("fixture-test-failed")):
            with self.assertRaisesRegex(context.ContextError, "fixture-test-failed"):
                self.publish()
        self.assertEqual(context.remote_head(self.root, "origin", self.ref), published)
        receipt = self.push_and_publish()
        self.assertEqual(receipt["sourceSha"], latest)
        self.assertEqual(receipt["sourceFilesRead"], 1)
        self.assertEqual(self.git("rev-parse", f"{receipt['contextCommit']}^"), published)

    def test_race_keeps_previous_snapshot(self):
        published = self.push_and_publish()["contextCommit"]
        self.write(self.file, "def current():\n    pass\n")
        self.commit("next")
        self.git("push", "origin", self.branch)

        def advance_during_validation(_):
            self.write(self.file, "def new_tip():\n    pass\n")
            self.commit("racing source")
            self.git("push", "origin", self.branch)

        with patch.object(context, "verify_checkout", side_effect=advance_during_validation):
            with self.assertRaisesRegex(context.ContextError, "remote-tip-changed"):
                self.publish()
        self.assertEqual(context.remote_head(self.root, "origin", self.ref), published)

    def test_commit_and_map_evidence(self):
        self.refresh()
        data = self.snapshot()
        receipt = json.loads(data["CHECKPOINT.json"])
        self.assertEqual(receipt["test"], "NOT_RUN")
        self.assertEqual(receipt["documentBaselineSha"], context.DOC_BASE)
        self.assertEqual(receipt["sourceMapSha256"],
                         hashlib.sha256(data["SOURCE_MAP.json"].encode()).hexdigest())
        self.assertTrue(set(json.loads(data["SOURCE_MAP.json"])) == {self.file})

    def test_duplicate_rejects_corrupted_delta(self):
        self.refresh()
        snapshot = self.snapshot()
        snapshot["DELTA.json"] = "{}\n"
        self.output.write_bytes(context.encoded(snapshot))
        with self.assertRaisesRegex(context.ContextError, "invalid-checkpoint"):
            self.refresh()

    def test_python_body_change_keeps_symbol_name(self):
        self.refresh()
        self.write(self.file, "def initial():\n    return 2\n")
        self.commit("body change")
        self.refresh()
        delta = json.loads(self.snapshot()["DELTA.json"])
        self.assertEqual(delta[self.file], {"status": "M", "modifiedPythonSymbols": ["initial"]})

    def test_scope_upgrade_indexes_unchanged_reviewed_document(self):
        path = ".ai-context/OPERATIONS.md"
        self.write(path, "Reviewed operational notes.\n")
        self.commit("reviewed context document")
        safe_path = context.safe_path
        with patch.object(context, "SCOPE_VERSION", 1), patch.object(
                context, "safe_path", side_effect=lambda name: name != path and safe_path(name)):
            self.refresh()
        self.write(self.file, "def next_version():\n    pass\n")
        self.commit("change source")
        self.refresh()
        self.assertIn(path, json.loads(self.snapshot()["SOURCE_MAP.json"]))
        self.assertNotIn(path, json.loads(self.snapshot()["DELTA.json"]))

    def test_race_at_push_is_reported_and_reconciles(self):
        self.push_and_publish()
        self.write(self.file, "def before_publish():\n    pass\n")
        old_source = self.commit("before publication")
        self.git("push", "origin", self.branch)
        normal_git = context.git

        def race(root, *args, **options):
            if args[0] == "push" and args[-1].endswith(self.ref):
                self.write(self.file, "def latest():\n    pass\n")
                self.commit("source advanced")
                self.git("push", "origin", self.branch)
            return normal_git(root, *args, **options)

        with patch.object(context, "verify_checkout"), patch.object(context, "git", side_effect=race):
            with self.assertRaisesRegex(context.ContextError, "published-but-source-tip-advanced"):
                self.publish()
        receipt = self.push_and_publish()
        self.assertEqual(receipt["previousSourceSha"], old_source)
        self.assertEqual(receipt["sourceSha"], self.git("rev-parse", "HEAD"))

    def test_reconcile_last_unhandled_push_with_old_validator(self):
        published = self.push_and_publish()
        for revision in range(2, 7):
            self.write(self.file, f"def scheduled():\n    return {revision}\n")
            latest = self.commit(f"unhandled push {revision}")
            self.git("push", "origin", self.branch)
        self.git("reset", "--hard", self.initial)
        with patch.object(context, "verify_checkout") as verify:
            receipt = self.publish(reconcile=True)
        verify.assert_called_once_with(self.root)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)
        self.assertEqual(receipt["sourceSha"], latest)
        self.assertEqual(receipt["validatorSha"], self.initial)
        self.assertEqual(receipt["previousContextCommit"], published["contextCommit"])
        self.assertEqual(receipt["sourceFilesRead"], 1)
        self.assertEqual(receipt["productTest"], "NOT_RUN")
        self.assertIn("scheduled", self.git("show", f"{receipt['contextCommit']}:DELTA.json"))
        with patch.object(context, "verify_checkout", side_effect=AssertionError):
            repeat = self.publish(reconcile=True)
        self.assertEqual(repeat["contextCommit"], receipt["contextCommit"])
        self.assertEqual(repeat["sourceFilesRead"], 0)

    def test_publication_rejects_unapproved_bootstrap_and_nonlocal_fixture(self):
        with patch.object(context, "approved_remote"), patch.object(
                context, "remote_head", side_effect=[self.initial, None]), patch.object(
                context, "verify_checkout", side_effect=AssertionError):
            with self.assertRaisesRegex(context.ContextError, "approved-context-seed-required"):
                context.publish(self.root, self.branch, "origin", time.monotonic())
        self.git("remote", "set-url", "origin", context.REPO)
        with self.assertRaisesRegex(context.ContextError, "fixture-origin-must-be-local"):
            self.publish()

    def test_network_bootstrap_binds_approval_to_current_source_and_validator(self):
        self.git("push", "origin", self.branch)
        with patch.object(context, "approved_remote"), patch.object(context, "verify_hook"), patch.object(
            context, "verify_checkout"
        ), patch.dict(context.os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            with self.assertRaisesRegex(context.ContextError, "context-seed-sha-mismatch"):
                context.publish(self.root, self.branch, "origin", time.monotonic(), seed_sha="a" * 40)
            self.write(self.file, "def concurrent():\n    pass\n")
            current = self.commit("new source")
            self.git("push", "origin", self.branch)
            self.git("reset", "--hard", self.initial)
            with self.assertRaisesRegex(context.ContextError, "context-seed-validator-mismatch"):
                context.publish(self.root, self.branch, "origin", time.monotonic(),
                                reconcile=True, seed_sha=current)
            self.assertIsNone(context.remote_head(self.root, "origin", self.ref))
            self.git("reset", "--hard", current)
            with patch.dict(context.os.environ, {"AWX_PUBLISH_APPROVED": ""}):
                with self.assertRaisesRegex(context.ContextError, "publication-approval-absent"):
                    context.publish(self.root, self.branch, "origin", time.monotonic(), seed_sha=current)
            seeded = context.publish(self.root, self.branch, "origin", time.monotonic(), seed_sha=current)
        self.assertEqual(seeded["sourceSha"], current)
        self.assertEqual(seeded["validatorSha"], current)
        self.assertEqual(seeded["contextCommit"], context.remote_head(self.root, "origin", self.ref))
        self.assertEqual(self.git("rev-list", "--count", seeded["contextCommit"]), "1")
        with patch.object(context, "approved_remote"):
            repeat = context.publish(self.root, self.branch, "origin", time.monotonic())
        self.assertEqual(repeat["result"], "unchanged")
        self.assertEqual(repeat["contextCommit"], seeded["contextCommit"])

    def test_network_publication_requires_approval_and_current_guard(self):
        self.push_and_publish()
        self.write(self.file, "def pending():\n    pass\n")
        self.commit("publish gate")
        self.git("push", "origin", self.branch)
        before = context.remote_head(self.root, "origin", self.ref)
        for approval in ("", "0"):
            with patch.object(context, "approved_remote"), patch.dict(
                    context.os.environ, {"AWX_PUBLISH_APPROVED": approval}):
                with self.assertRaisesRegex(context.ContextError, "publication-approval-absent"):
                    context.publish(self.root, self.branch, "origin", time.monotonic())
        with patch.object(context, "approved_remote"), patch.dict(context.os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            with self.assertRaisesRegex(context.ContextError, "publication-guard-missing"):
                context.publish(self.root, self.branch, "origin", time.monotonic())
        self.assertEqual(context.remote_head(self.root, "origin", self.ref), before)

    def test_scope_migration_removes_private_paths_from_every_snapshot(self):
        private = ("main/resources/application-prod.yml", "main/resources/bootstrap.properties",
                   "scripts/logs/access.py", "scripts/logs/README.md", "tools/models/index.py",
                   "configs/api-key-backup.json", "scripts/user@example.invalid.py")
        for path in private:
            self.write(path, "def private_marker():\n    pass\n")
        self.commit("old metadata scope")
        safe_path = context.safe_path
        with patch.object(context, "SCOPE_VERSION", 2), patch.object(
                context, "safe_path", side_effect=lambda path: path in private or safe_path(path)):
            self.refresh()
        old = self.output.read_bytes()
        self.assertIn(b"private_marker", old)
        for missing_old_object in (False, True):
            with self.subTest(missing_old_object=missing_old_object):
                self.output.write_bytes(old)
                if missing_old_object:
                    snapshot = self.snapshot()
                    meta = json.loads(snapshot["CHECKPOINT.json"])
                    meta["sourceSha"] = "a" * 40
                    snapshot["CHECKPOINT.json"] = context.encoded(meta).decode()
                    self.output.write_bytes(context.encoded(snapshot))
                self.assertEqual(self.refresh()["result"], "refreshed")
                for path in private:
                    self.assertNotIn(path.encode(), self.output.read_bytes())
                self.assertNotIn(b"private_marker", self.output.read_bytes())

    def test_dependency_candidate_from_previously_indexed_importer(self):
        importer = "scripts/intake.py"
        self.write(importer, "from app.service import initial\ndef run():\n    return initial()\n")
        self.commit("existing importer")
        self.refresh()
        self.write(self.file, "def initial():\n    return 2\n")
        self.commit("only service changed")
        self.assertEqual(self.refresh()["sourceFilesRead"], 1)
        delta = json.loads(self.snapshot()["DELTA.json"])
        self.assertEqual(delta[self.file]["importerCandidates"], [importer])
        self.assertEqual(delta[self.file]["importerCandidateCount"], 1)

    def test_reconcile_batches_sparse_source_blob_fetch(self):
        self.write("scripts/second.py", "def second():\n    pass\n")
        self.write("unrelated.txt", "fixture\n")
        sha = self.commit("sparse inputs")
        self.git("push", "origin", self.branch)
        context.git(self.remote, "config", "uploadpack.allowFilter", "true")
        context.git(self.remote, "config", "uploadpack.allowAnySHA1InWant", "true")
        clone = self.root.parent / "sparse"
        self.git("clone", "--no-checkout", "--filter=blob:none", "--branch", self.branch,
                 self.remote.as_uri(), str(clone))
        missing = {"GIT_NO_LAZY_FETCH": "1"}
        unrelated = self.git("rev-parse", f"{sha}:unrelated.txt").encode()
        lookup = lambda: context.git(clone, "cat-file", "--batch-check",
                                     data=unrelated + b"\n", env=missing)
        self.assertIn(b" missing", lookup())

        with patch.object(context, "git", wraps=context.git) as observed:
            _, checkpoint = context.build(clone, self.branch, sha, "published", {}, {}, "PASS",
                                          time.monotonic(), remote="origin")
        fetches = [call for call in observed.call_args_list if "fetch" in call.args]
        self.assertEqual(len(fetches), 1)
        self.assertIn("--stdin", fetches[0].args)
        self.assertEqual(len(fetches[0].kwargs["data"].splitlines()), 2)
        self.assertEqual(checkpoint["sourceFilesRead"], 2)
        self.assertIn(b" missing", lookup())

        previous_path = self.root.parent / "legacy-partial"
        self.git("clone", "--no-checkout", "--filter=blob:none", "--branch", self.branch,
                 self.remote.as_uri(), str(previous_path))
        _, prepared = context.build(previous_path, self.branch, sha, "prepared", {}, {}, "NOT_RUN",
                                    time.monotonic())
        self.assertEqual(prepared["sourceMapSha256"], checkpoint["sourceMapSha256"])

    def test_partitioned_map_validates_hashes_before_reuse(self):
        mapping = {f"scripts/example-{number}.py": {"blob": "a" * 40} for number in range(30)}
        with patch.object(context, "MAX_BYTES", 1024):
            files = context.pack_mapping("SOURCE_MAP.json", mapping)
            context.validate_publication_files(files)
        self.assertGreater(len(files), 2)
        manifest = files["SOURCE_MAP.json"]
        self.assertEqual(context.read_mapping("SOURCE_MAP.json", manifest, files.get), mapping)
        with patch.dict(files, {"SOURCE_MAP-001.json": b"out of scope"}):
            target = max(mapping)
            selected = context.read_mapping("SOURCE_MAP.json", manifest, files.get, path=target)
            self.assertEqual(selected[target], mapping[target])
        false_range = json.loads(manifest)
        false_range["shards"][0]["first"] = "false-first"
        with self.assertRaisesRegex(context.ContextError, "context-shard-invalid"):
            context.read_mapping("SOURCE_MAP.json", context.encoded(false_range), files.get)
        overlapping = json.loads(manifest)
        overlapping["shards"][1] = {**overlapping["shards"][0], "file": "SOURCE_MAP-002.json"}
        first_payload = files["SOURCE_MAP-001.json"]
        with self.assertRaisesRegex(context.ContextError, "context-shard-invalid"):
            context.read_mapping("SOURCE_MAP.json", context.encoded(overlapping), lambda _: first_payload)
        files["SOURCE_MAP-001.json"] = b"{}\n"
        with self.assertRaisesRegex(context.ContextError, "context-shard-invalid"):
            context.read_mapping("SOURCE_MAP.json", manifest, files.get)

    def test_publication_rejects_intervening_nonmetadata_commit(self):
        clean = self.push_and_publish()["contextCommit"]
        clean_tree = self.git("rev-parse", f"{clean}^{{tree}}")
        outside_context = self.git("rev-parse", "HEAD^{tree}")
        crossed = self.git("commit-tree", outside_context, "-p", clean, "-m", "foreign tree")
        restored = self.git("commit-tree", clean_tree, "-p", crossed, "-m", "restore visible files")
        self.git("push", "origin", f"{restored}:{self.ref}")
        with self.assertRaisesRegex(context.ContextError, "context-history-outside-generated-scope"):
            self.publish(reconcile=True)

    def test_pre_push_guard_is_invoked_on_network_write_path(self):
        first = self.push_and_publish()["contextCommit"]
        self.write(".githooks/pre-push", "#!/bin/sh\nexit 42\n")
        (self.root / ".githooks/pre-push").chmod(0o755)
        self.write("scripts/git_secret_guard.ps1", "# fixture\n")
        self.write("scripts/git_guard_fast.py", "# fixture\n")
        self.write("scripts/git_publish_review.py", "# private-chat-upload-path fixture\n")
        self.commit("veto hook fixture")
        self.git("push", "origin", self.branch)
        with patch.object(context, "approved_remote"), patch.object(context, "verify_checkout"), patch.dict(
                context.os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            with self.assertRaisesRegex(context.ContextError, "git-.*exit"):
                context.publish(self.root, self.branch, "origin", time.monotonic(), reconcile=True)
        self.assertEqual(context.remote_head(self.root, "origin", self.ref), first)

    def test_indexes_kb_architecture_and_portfolio_without_private_paths(self):
        kb_hub = "docs/kb/GITHUB_MEMORY_HUB.ko.md"
        kb_feed = "docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md"
        kb_index = "docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md"
        kb_json = "docs/kb/historical-dev-knowledge-catalog.json"
        adr = "docs/adr/0001-decision.md"
        arch = "docs/architecture/feature-status.md"
        port = "docs/portfolio/EVIDENCE_INDEX.ko.md"
        for p in (kb_hub, kb_feed, kb_index, kb_json, adr, arch, port):
            self.write(p, "{}\n" if p.endswith(".json") else f"# {p}\n")
        self.write("docs/kb/.env.secret", "SECRET=nope\n")
        self.commit("add kb adr architecture portfolio docs")
        receipt = self.refresh()
        self.assertGreaterEqual(receipt["changedPathsInScope"], 7)
        snap = self.snapshot()
        smap = json.loads(snap["SOURCE_MAP.json"])
        for p in (kb_hub, kb_feed, kb_index, kb_json, adr, arch, port):
            self.assertIn(p, smap)
        self.assertNotIn("docs/kb/.env.secret", smap)
        self.assertNotIn(b"SECRET", self.output.read_bytes())
        self.assertIn(kb_hub, snap["INDEX.md"])
        self.assertIn(kb_feed, snap["INDEX.md"])
        self.assertIn(kb_index, snap["INDEX.md"])
        self.assertIn(kb_json, snap["INDEX.md"])


if __name__ == "__main__":
    unittest.main()
