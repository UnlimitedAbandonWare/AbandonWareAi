"""Tests for coding_rules_length_report (tmp_path fixtures, stdlib measurement)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coding_rules_length_report as m


def _java_file(lines: int, public_methods: int = 0, long_method: int = 0) -> str:
    body = ["package t;", "public class A {"]
    for i in range(public_methods):
        body.append(f"    public int m{i}() {{ return {i}; }}")
    if long_method:
        body.append("    public void big() {")
        body += [f"        int x{i} = {i};" for i in range(long_method)]
        body.append("    }")
    while len(body) < lines - 1:
        body.append("    // pad")
    body.append("}")
    return "\n".join(body[:lines]) + "\n"


def _py_file(lines: int, def_lines: int = 0) -> str:
    body = ['"""m."""']
    if def_lines:
        body.append("def big():")
        body += [f"    x{i} = {i}" for i in range(def_lines)]
    while len(body) < lines:
        body.append("# pad")
    return "\n".join(body[:lines]) + "\n"


def _js_file(lines: int) -> str:
    body = ["function f() { return 1; }"]
    while len(body) < lines:
        body.append("// pad")
    return "\n".join(body[:lines]) + "\n"


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _entry(report, stack, path_suffix):
    return next((e for e in report["stacks"][stack]["top"]
                 if e["path"].endswith(path_suffix)), None)


def test_java_over_hard_file(tmp_path):
    _write(tmp_path, "main/java/A.java", _java_file(850))
    entry = _entry(m.build_report(tmp_path, ["java"], 10), "java", "A.java")
    assert entry["status"] == "OVER_HARD"
    assert any("file_lines" in r for r in entry["reasons"])


def test_java_over_target_file(tmp_path):
    _write(tmp_path, "main/java/A.java", _java_file(500))
    entry = _entry(m.build_report(tmp_path, ["java"], 10), "java", "A.java")
    assert entry["status"] == "OVER_TARGET"


def test_java_public_methods_over_hard(tmp_path):
    _write(tmp_path, "main/java/A.java", _java_file(120, public_methods=30))
    entry = _entry(m.build_report(tmp_path, ["java"], 10), "java", "A.java")
    assert entry["status"] == "OVER_HARD"
    assert entry["publicMethods"] >= 26
    assert any("public_methods" in r for r in entry["reasons"])


def test_java_long_method_over_hard(tmp_path):
    _write(tmp_path, "main/java/A.java", _java_file(150, long_method=90))
    entry = _entry(m.build_report(tmp_path, ["java"], 10), "java", "A.java")
    assert entry["status"] == "OVER_HARD"
    assert entry["maxMethodLines"] > 80
    assert entry["maxMethodName"] == "big"


def test_py_long_def_over_hard(tmp_path):
    _write(tmp_path, "scripts/x.py", _py_file(140, def_lines=105))
    entry = _entry(m.build_report(tmp_path, ["py"], 10), "py", "x.py")
    assert entry["status"] == "OVER_HARD"
    assert entry["maxMethodLines"] > 100


def test_py_over_target_file(tmp_path):
    _write(tmp_path, "scripts/x.py", _py_file(700))
    entry = _entry(m.build_report(tmp_path, ["py"], 10), "py", "x.py")
    assert entry["status"] == "OVER_TARGET"
    assert entry.get("maxMethodLines", 0) <= 50  # 0 값은 JSON 에서 생략된다.


def test_exclude_dirs_skipped(tmp_path):
    _write(tmp_path, "scripts/ok.py", _py_file(50))
    _write(tmp_path, "scripts/build/dup.py", _py_file(50))
    _write(tmp_path, "scripts/data/dup.py", _py_file(50))
    report = m.build_report(tmp_path, ["py"], 10)
    assert report["stacks"]["py"]["files"] == 1


def test_js_over_hard_and_comment_density(tmp_path):
    _write(tmp_path, "frontend/src/big.js", _js_file(850))
    entry = _entry(m.build_report(tmp_path, ["js"], 10), "js", "big.js")
    assert entry["status"] == "OVER_HARD"
    assert entry["commentDensity"] > 0.9


def test_json_schema_version_and_stacks(tmp_path):
    _write(tmp_path, "main/java/A.java", _java_file(50))
    report = m.build_report(tmp_path, ["java", "py", "js"], 5)
    assert report["schemaVersion"] == m.SCHEMA_VERSION
    assert set(report["stacks"]) == {"java", "py", "js"}
    assert "generatedAt" in report and "limits" in report
    json.dumps(report)  # JSON 직렬화 가능해야 한다.


def test_main_exit_zero_and_out(tmp_path, capsys):
    _write(tmp_path, "scripts/x.py", _py_file(50))
    out_path = tmp_path / "out" / "length_report.json"
    code = m.main(["--root", str(tmp_path), "--stack", "all",
                   "--top", "5", "--out", str(out_path)])
    assert code == 0
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["schemaVersion"] == m.SCHEMA_VERSION
    assert saved["stacks"]["py"]["files"] == 1
