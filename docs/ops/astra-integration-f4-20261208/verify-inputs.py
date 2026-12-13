"""Replay the patch in an empty directory and compare sealed package dependencies."""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import tempfile
from zipfile import ZipFile

doc = Path(__file__).resolve().parent
root = doc.parents[2]
old = root / "docs/ops/astra-integration-f-20261208"
lane = root / "var/astra-integration-f4-20261208"
build = lane / "candidate"
patch = build / "f3-to-f4.patch"
read = lambda p: json.loads(p.read_text(encoding="utf-8-sig"))
def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")

rows = read(doc / "postimages.json")["files"]
with tempfile.TemporaryDirectory(prefix="f4-roundtrip-") as temp, ZipFile(old / "f3-build-inputs.zip") as archive:
    tmp = Path(temp)
    for name, row in rows.items():
        if row["before"]:
            f = tmp / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(archive.read(name))
            assert sha(f) == row["before"]
    result = {}
    for action, expected in (("forward", "after"), ("reverse", "before")):
        args = ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "apply", "--no-index", "--whitespace=nowarn"]
        if action == "reverse":
            args.append("--reverse")
        subprocess.run(args + [str(patch)], cwd=tmp, check=True)
        for name, row in rows.items():
            f = tmp / name
            got = sha(f) if f.exists() else None
            assert got == row[expected], (action, name, got, row[expected])
        result[action] = True
    save(doc / "roundtrip.json", dict(result, patchSha256=sha(patch)))
    shutil.copyfile(patch, doc / "f3-to-f4.patch")
baseline = read(old / "sealed-jars.json")
prior = {k:sha(root / v["localPath"]) for k, v in baseline.items() if isinstance(v, dict) and "localPath" in v}
assert all(prior[k] == baseline[k]["expected"] for k in prior)
pinecone = read(old / "pinecone-scope.json")
with ZipFile(build / "release/src111_merge15.jar") as jar:
    matches = [dict(e, match=hashlib.sha256(jar.read("BOOT-INF/classes/" + e["class"])).hexdigest() == e["sha256"])
               for e in pinecone["identicalEntries"]]
assert all(e["match"] for e in matches)
index = root / subprocess.check_output(["git", "rev-parse", "--git-path", "index"], cwd=root, text=True).strip()
save(doc / "preservation.json", dict(sealed=prior, pineconeComponentChecks=matches, remoteBrowser="NOT_RUN",
                                    gitIndexStart=(lane / "index-pre.sha256").read_text().strip().lower(),
                                    gitIndexAtCheck=sha(index)))
print("Round trip applied to original file bytes; preserved", len(prior), "sealed JARs and", len(matches), "adapter classes.")
