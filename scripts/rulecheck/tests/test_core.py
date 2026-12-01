import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import core  # noqa: E402

DIFF = """diff --git a/a/X.java b/a/X.java
--- a/a/X.java
+++ b/a/X.java
@@ -3,2 +3,3 @@
-    gate.check(x);
+    // removed
+    y();
@@ -10,0 +12,1 @@
+    z();
"""

class CoreTest(unittest.TestCase):
    def test_parse(self):
        m = core.parse_unified_diff(DIFF)
        cf = m["a/X.java"]
        self.assertEqual(cf.added_lines, {3: "    // removed", 4: "    y();", 12: "    z();"})
        self.assertEqual(cf.removed_lines, ["    gate.check(x);"])

    def test_discover_failsoft(self):
        self.assertIsInstance(core.discover_detectors(), dict)

if __name__ == "__main__":
    unittest.main()
