"""Run inside the extracted reproduction kit with Python 3.11+, JDK 17 and cached Gradle 8.7."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

kit = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--gradle", required=True, type=Path)
parser.add_argument("--out", required=True, type=Path)
arg = parser.parse_args()
work = arg.out.resolve()
work.mkdir(parents=True, exist_ok=False)
source = work / "src"
output = work / "out"
def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
expected = json.loads((kit / "integrity.json").read_text(encoding="utf-8"))
for name, checksum in expected["files"].items():
    if sha(kit / name) != checksum:
        raise ValueError("kit file mismatch: " + name)
with ZipFile(kit / "source-inputs.zip") as archive:
    archive.extractall(source)
if shutil.which("java") is None or 'version "17.' not in subprocess.run(
        ["java", "-version"], capture_output=True, text=True, check=True).stderr:
    raise RuntimeError("JDK 17 required")
allow = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP", "USERPROFILE",
         "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "JAVA_HOME", "GRADLE_USER_HOME"}
child = {name:value for name, value in os.environ.items() if name.upper() in allow}
subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(kit / "portable-gradle.ps1"),
                "-GradleBat", str(arg.gradle.resolve(strict=True)), "-Source", str(source), "-Output", str(output)],
               check=True, cwd=work, env=child)
build = output / "build/f-portable/root"
jar = build / "libs/src111_merge15.jar"
with ZipFile(jar) as archive:
    classes = {name: hashlib.sha256(archive.read(name)).hexdigest() for name in archive.namelist()
               if name.startswith("BOOT-INF/classes/") and name.endswith(".class")}
if classes != expected["productClasses"]:
    raise ValueError("compiled application class inventory or content differs from the accepted candidate")
result = {"candidateJarSha256": expected["candidateSha256"], "rebuiltJarSha256": sha(jar),
          "matchedApplicationClasses": len(classes)}
for scope, all_tests in (("original", True), ("regressions", False)):
    dest = work / scope
    dest.mkdir()
    shutil.copyfile(kit / "ExactETests.java", dest / "ExactETests.java")
    (dest / "seal.json").write_text(json.dumps({"path":str(jar), "sha256":sha(jar)}), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("junit_runner", kit / "exact-e-tests.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    runner.HERE = runner.RELEASE = dest
    runner.ROOT, runner.BUILD = source, build
    runner.CLASSPATH = build / "astra-e/test-runtime-classpath.txt"
    if not all_tests:
        runner.SELECTORS = ("com.example.lms.service.rag.handler.SeededGraphAlternateProjectionTest",)
    sys.argv = ["exact-e-tests"] + (["--all"] if all_tests else [])
    if runner.main():
        raise RuntimeError("packaged tests failed")
    receipt = next(dest.glob("*-receipt.json"))
    value = json.loads(receipt.read_text(encoding="utf-8"))
    count = 748 if all_tests else 5
    if value["counts"] != [count, count, 0, 0] or not value["workflowLoadedFromPackage"]:
        raise ValueError("unexpected packaged test result")
    result[scope] = {"counts":value["counts"], "exit":value["junitExit"], "xmlSha256":value["xmlSha256"]}
(work / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
