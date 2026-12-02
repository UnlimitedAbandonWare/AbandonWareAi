#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/build_freshness_probe.py 회귀 테스트 (읽기 전용, 외부 호출 없음).

RED  -> 모듈 import 후 무거운 모듈(argparse/subprocess/json/datetime)이
        sys.modules 에 남아 있으면 실패한다(지연 import 검증).
GREEN-> 지연 import 적용 후 통과. --json 출력·exit code·텍스트 형식 계약은
        수정 전후 동일해야 한다.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "build_freshness_probe.py")


def run_probe(*args, timeout=120):
    return subprocess.run(
        [sys.executable, "-B", SCRIPT, *args],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def make_temp_root():
    d = tempfile.mkdtemp(prefix="bfp_test_")
    src = os.path.join(d, "main", "java")
    os.makedirs(src)
    with open(os.path.join(src, "A.java"), "w", encoding="utf-8") as f:
        f.write("class A {}\n")
    return d


class TestBuildFreshnessProbe(unittest.TestCase):
    def test_module_import_leaves_heavy_modules_unloaded(self):
        code = (
            "import importlib.util,sys;"
            "s=importlib.util.spec_from_file_location('bfp_probe',%r);"
            "m=importlib.util.module_from_spec(s);"
            "s.loader.exec_module(m);"
            "heavy=[x for x in ('argparse','subprocess','json','datetime')"
            " if x in sys.modules];"
            "print('LEAKED:'+','.join(heavy) if heavy else 'OK')"
        ) % (SCRIPT,)
        out = subprocess.run(
            [sys.executable, "-B", "-c", code],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "OK")

    def test_help_fast(self):
        t = time.perf_counter()
        out = run_probe("--help")
        ms = (time.perf_counter() - t) * 1000
        self.assertEqual(out.returncode, 0)
        self.assertIn("usage:", out.stdout)
        self.assertLess(ms, 5000)  # --help 는 프로브 본체를 실행하면 안 된다

    def test_json_output_parses(self):
        root = make_temp_root()
        out = run_probe("--root", root, "--port", "9",
                        "--json", "--warn-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        doc = json.loads(out.stdout)
        self.assertEqual(doc["schema"], "awx.build-freshness-probe.v1")
        self.assertEqual(doc["verdict"], "NO_ARTIFACT")
        self.assertEqual(doc["exitCode"], 8)

    def test_exit_code_and_text_shape(self):
        root = make_temp_root()
        out = run_probe("--root", root, "--port", "9")
        self.assertEqual(out.returncode, 8)  # NO_ARTIFACT exit code 유지
        self.assertTrue(out.stdout.startswith("VERDICT: NO_ARTIFACT"))
        self.assertIn("reason :", out.stdout)


if __name__ == "__main__":
    unittest.main()
