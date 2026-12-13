"""Build a detached F4 from the pinned F3 archive and explicitly listed replacements."""
import argparse
import difflib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED

DOC = Path(__file__).resolve().parent
ROOT = DOC.parents[2]
F3_DOC = ROOT / "docs/ops/astra-integration-f-20261208"
PROOF = ROOT / "var/astra-integration-f-20261208/build-proof"
F3 = PROOF / "f3-conditional/f3-anchor-lf"
F4 = ROOT / "var/astra-integration-f4-20261208"
BASE_ARCHIVE = F3_DOC / "f3-build-inputs.zip"
BASE_ZIP = "3974378ef8dfe499007c7862a190249409a1afcbca3c7b3e120e10ea241ef8c7"
BASE_JAR = "42b6233b4ede4b3189476183e5b11d7561897313878032cdaf59c144084a3a4d"
spec = importlib.util.spec_from_file_location("f3_builder", PROOF / "f3-conditional/replay.py")
f3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f3)
c = f3.common


def stage(work):
    base = c.read(F3 / "plan.json")["inputs"]
    if (c.sha(BASE_ARCHIVE), c.sha(F3 / "release/src111_merge15.jar")) != (BASE_ZIP, BASE_JAR):
        raise ValueError("F3 inputs differ from the accepted seal")
    packet = c.read(DOC / "postimages.json")
    if packet["baseJarSha256"] != BASE_JAR or packet["baseSourceSha256"] != BASE_ZIP:
        raise ValueError("invalid patch base")
    inputs = base.copy()
    product = []
    patch = []
    with ZipFile(BASE_ARCHIVE) as archive:
        if c.files(archive) != set(base) or len(base) != 2821:
            raise ValueError("F3 input inventory mismatch")
        work.mkdir(parents=True, exist_ok=False)
        for name in sorted(base.keys() | packet["files"].keys()):
            rel = PurePosixPath(name)
            if rel.is_absolute() or ".." in rel.parts or ":" in name or "\\" in name:
                raise ValueError("unexpected source path")
            body = archive.read(name) if name in base else b""
            if name in base and c.digest(body) != base[name]:
                raise ValueError("F3 source digest mismatch: " + name)
            if name in packet["files"]:
                row = packet["files"][name]
                if row["before"] != base.get(name) or not name.endswith(".java"):
                    raise ValueError("patch preimage mismatch")
                if name.startswith("main/java/") and name in base:
                    product.append(name)
                elif not (name.startswith("src/test/java/") and name not in base):
                    raise ValueError("unexpected source change")
                after = (DOC / "postimages" / name).read_bytes()
                if c.digest(after) != row["after"] or body == after:
                    raise ValueError("patch postimage mismatch")
                patch.extend(difflib.diff_bytes(difflib.unified_diff, body.splitlines(True), after.splitlines(True),
                                                b"a/" + name.encode() if name in base else b"/dev/null",
                                                b"b/" + name.encode()))
                inputs[name] = c.digest(after)
                body = after
            dest = work / "source" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(body)
    plan = {"approvedPacketSha256": c.sha(DOC / "postimages.json"), "changedSources": product,
            "baseJarSha256": BASE_JAR, "baseSourceSha256": BASE_ZIP, "inputs": inputs,
            "focusedSelectors": packet.get("focusedSelectors", [])}
    c.check_sources(work, plan)
    c.save(work / "plan.json", plan)
    (work / "f3-to-f4.patch").write_bytes(b"".join(patch))
    with ZipFile(work / "source-inputs.zip", "x", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        for name in sorted(inputs):
            archive.write(work / "source" / name, name)


def bind(work):
    plan = c.read(work / "plan.json")
    _, output, dest = f3.layout(work, plan)
    compiled = output / "build/f-portable/root"
    built = compiled / "libs/src111_merge15.jar"
    compiler = compiled / "classes/java/main"
    prior = c.read(F3 / "release/smoke-binding.json")
    with ZipFile(F3 / "release/src111_merge15.jar") as old, ZipFile(built) as new:
        changed, deltas = c.changed_classes(old, new, plan["changedSources"], compiler)
        for row in prior["classes"]:
            name = row["entry"]
            if name in changed or name in deltas:
                continue
            file = compiler / name.removeprefix(c.CLASSES)
            if c.digest(new.read(name)) != row["sha256"] or c.sha(file) != row["sha256"]:
                raise ValueError("inherited class mismatch")
            changed[name] = (file, row["sha256"])
    dest.mkdir(exist_ok=False)
    jar = dest / built.name
    shutil.copyfile(built, jar)
    digest = c.sha(jar)
    if digest != c.sha(built):
        raise ValueError("seal copy mismatch")
    classes = []
    for name, (file, checksum) in sorted(changed.items()):
        target = dest / "bound-classes" / name.removeprefix(c.CLASSES)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, target)
        classes.append({"path": target.relative_to(ROOT).as_posix(), "entry": name, "sha256": checksum})
    sources = {Path(row["path"]).relative_to((F3 / "source").relative_to(ROOT)).as_posix() for row in prior["sources"]}
    sources.update(plan["changedSources"])
    sources = [{"path": (work / "source" / name).relative_to(ROOT).as_posix(),
                "sha256": plan["inputs"][name]} for name in sorted(sources)]
    def observed(rows):
        return [{"path": row["path"], "currentSha256": row["sha256"], "expectedCandidateSha256": row["sha256"]} for row in rows]
    manifest = dest / "source-build.json"
    binding = dest / "smoke-binding.json"
    c.save(manifest, {"schema": "demo1.rag-llm.integrated-source-build.v2", "selectedExecutionPath": "packaged_jar",
                      "sourceFiles": observed(sources), "newAssets": observed(prior["assets"]),
                      "freshProductClasses": {row["entry"].removeprefix(c.CLASSES): row["sha256"] for row in classes}})
    c.save(binding, {"root": str(ROOT), "jarSha256": digest, "selectedExecutionPath": "packaged_jar",
                     "sources": sources, "classes": classes, "assets": prior["assets"],
                     "sourceBuildManifest": {"path": manifest.relative_to(ROOT).as_posix(), "sha256": c.sha(manifest)}})
    sys.path.insert(0, str(ROOT))
    from scripts.smoke_isolated_jar import verify_runtime_binding
    c.save(dest / "smoke-binding-verified.json", verify_runtime_binding(jar, binding))
    c.save(dest / "seal.json", {"path": str(jar), "sha256": digest, "baselineJarSha256": BASE_JAR,
                                "sourceSha256": c.sha(work / "source-inputs.zip"), "changedClassEntries": deltas})


def exact_new(work):
    plan = c.read(work / "plan.json")
    source, output, release = f3.layout(work, plan)
    extra = release / "packaged-regressions"
    extra.mkdir(exist_ok=False)
    shutil.copyfile(release / "seal.json", extra / "seal.json")
    shutil.copyfile(c.E / "ExactETests.java", extra / "ExactETests.java")
    spec = importlib.util.spec_from_file_location("package_tests", c.E / "exact-e-tests.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    runner.HERE = runner.RELEASE = extra
    runner.ROOT = source
    runner.BUILD = output / "build/f-portable/root"
    runner.CLASSPATH = runner.BUILD / "astra-e/test-runtime-classpath.txt"
    runner.SELECTORS = tuple(plan["focusedSelectors"])
    if not runner.SELECTORS:
        raise ValueError("no new regression selectors")
    sys.argv = [str(c.E / "exact-e-tests.py")]
    status = runner.main()
    receipt = c.read(extra / "exact-focused-receipt.json")
    counts = receipt["counts"]
    if status or not counts or counts[0] < 1 or counts != [counts[0], counts[0], 0, 0]:
        raise ValueError("new packaged regression failure")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("stage", "build", "bind", "exact", "exact-new", "focused", "http", "accounts"))
    parser.add_argument("--work", default="candidate")
    args = parser.parse_args()
    if not args.work.isascii() or not args.work.replace("-", "").isalnum():
        parser.error("use an independent child directory name")
    work = F4 / args.work
    c.build_layout = f3.layout
    if args.phase == "stage":
        stage(work)
    elif args.phase == "build":
        f3.build(work, c.sha(DOC / "postimages.json"))
    elif args.phase == "bind":
        bind(work)
    elif args.phase == "exact":
        c.exact(work)
    elif args.phase == "exact-new":
        exact_new(work)
    elif args.phase == "focused":
        f3.focused(work)
    else:
        f3.control(work, args.phase)
