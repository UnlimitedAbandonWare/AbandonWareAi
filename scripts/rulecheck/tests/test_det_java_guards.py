"""test_det_java_guards (D02): fixture 기반 RED->GREEN.

양성 6: CitationGate/FinalSigmoidGate/PII+Domain 제거, fail-soft catch 제거,
        strict->off 하드코딩, @Bean ProviderGuardConfig 제거.
음성 5: 메서드 리네임(대체 호출 존재), 주석·문자열 안 매칭 제외,
        테스트 파일(INFO 강등), 범위 밖 파일, 새 파일 추가.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import core  # noqa: E402
from detectors import det_java_guards as det  # noqa: E402


def cf(path, old=None, new=None, added=None, removed=None):
    return core.ChangedFile(path=path, old_text=old, new_text=new,
                            added_lines=added or {}, removed_lines=removed or [])


OLD_CITE = """package com.x;
import com.example.lms.guard.CitationGate;
class Foo {
    private CitationGate citationGate;
    void run() {
        citationGate.check(docs);
    }
}
"""

NEW_CITE = """package com.x;
import com.example.lms.guard.CitationGate;
class Foo {
    private CitationGate citationGate;
    void run() {
        audit.log(docs);
    }
}
"""


class GuardCallRemovedTest(unittest.TestCase):
    def test_p1_citation_gate_call_removed(self):
        c = cf("main/java/com/x/Foo.java", OLD_CITE, NEW_CITE,
               added={8: "        audit.log(docs);"},
               removed=["        citationGate.check(docs);"])
        fs = det.detect([c])
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].rule_id, "GUARD-CITATION-REMOVED")
        self.assertEqual(fs[0].severity, "BLOCK")
        self.assertEqual(fs[0].file, "main/java/com/x/Foo.java")
        self.assertEqual(fs[0].line, 8)
        self.assertIsNotNone(fs[0].fix)
        self.assertEqual(fs[0].fix.kind, "insert_after")
        self.assertEqual(fs[0].fix.line, 8)

    def test_p2_sigmoid_gate_removed(self):
        old = """class Bar {
    void f() {
        FinalSigmoidGate.GateResult r = sigmoidGate.check(s, p, e);
    }
}
"""
        new = """class Bar {
    void f() {
        emit(s);
    }
}
"""
        c = cf("main/java/com/x/Bar.java", old, new,
               added={3: "        emit(s);"},
               removed=["        FinalSigmoidGate.GateResult r = sigmoidGate.check(s, p, e);"])
        fs = det.detect([c])
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].rule_id, "GUARD-SIGMOID-REMOVED")
        self.assertEqual(fs[0].severity, "BLOCK")

    def test_p6_pii_and_domain_removed(self):
        old = """class Q {
    void f() {
        String t = piiSanitizer.scrub(raw);
        boolean ok = DomainWhitelist.matchesAllowlistHost(h, "x.com");
    }
}
"""
        new = """class Q {
    void f() {
        String t = raw;
    }
}
"""
        c = cf("app/src/main/java/com/x/Q.java", old, new,
               added={3: "        String t = raw;"},
               removed=["        String t = piiSanitizer.scrub(raw);",
                        "        boolean ok = DomainWhitelist.matchesAllowlistHost(h, \"x.com\");"])
        ids = {f.rule_id for f in det.detect([c])}
        self.assertEqual(ids, {"GUARD-PII-REMOVED", "GUARD-DOMAIN-REMOVED"})

    def test_p5_provider_guard_bean_removed(self):
        old = """@Configuration
class Cfg {
    @Bean
    public ProviderGuardConfig providerGuardConfig() {
        return new ProviderGuardConfig();
    }
}
"""
        new = """@Configuration
class Cfg {
}
"""
        c = cf("main/java/com/example/lms/config/Cfg.java", old, new,
               added={4: "}"},
               removed=["    @Bean",
                        "    public ProviderGuardConfig providerGuardConfig() {",
                        "        return new ProviderGuardConfig();"])
        fs = det.detect([c])
        self.assertTrue(any(f.rule_id == "GUARD-PROVIDER-GUARD-REMOVED"
                            and f.severity == "BLOCK" for f in fs))


class FailSoftAndModeTest(unittest.TestCase):
    def test_removed_recovery_with_unrelated_catch_still_present(self):
        path = "main/java/com/example/lms/service/SearchService.java"
        keep = "try { other(); } catch (Exception e) { return safe; }"
        drop = "try { optional(); } catch (Exception e) { return original; }"
        change = cf(path, keep + "\n" + drop, keep + "\noptional();", {2: "optional();"}, [drop])
        self.assertIn(("GUARD-FAILSOFT-REMOVED", "WARN"),
                      [(r.rule_id, r.severity) for r in det.detect([change])])
        unrelated = cf(path, keep + "\nreturn a;", keep + "\nreturn b;", {2: "return b;"}, ["return a;"])
        self.assertNotIn("GUARD-FAILSOFT-REMOVED", [r.rule_id for r in det.detect([unrelated])])

    def test_p3_failsoft_catch_to_throw(self):
        old = """import java.util.List;
class R {
    List<String> rerank(List<String> docs) {
        try {
            return heavy(docs);
        } catch (Exception e) {
            return docs;
        }
    }
}
"""
        new = """import java.util.List;
class R {
    List<String> rerank(List<String> docs) {
        try {
            return heavy(docs);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
"""
        c = cf("main/java/com/x/R.java", old, new,
               added={8: "            throw new IllegalStateException(e);"},
               removed=["            return docs;"])
        fs = [f for f in det.detect([c]) if f.rule_id == "GUARD-FAILSOFT-REMOVED"]
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].severity, "WARN")
        self.assertEqual(fs[0].line, 6)  # catch 키워드 줄 (NEW 기준)

    def test_p4_mode_strict_to_off(self):
        old = "class M {\n    String gateMode = \"strict\";\n}\n"
        new = "class M {\n    String gateMode = \"off\";\n}\n"
        c = cf("main/java/com/x/M.java", old, new,
               added={2: "    String gateMode = \"off\";"},
               removed=["    String gateMode = \"strict\";"])
        fs = [f for f in det.detect([c]) if f.rule_id == "GUARD-MODE-DOWNGRADE"]
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].severity, "WARN")
        self.assertEqual(fs[0].line, 2)


class NegativeTest(unittest.TestCase):
    def test_n1_rename_method_call(self):
        old = OLD_CITE
        new = """package com.x;
import com.example.lms.guard.CitationGate;
class Foo {
    private CitationGate citationGate;
    void run() {
        citationGate.verify(docs, meta);
    }
}
"""
        c = cf("main/java/com/x/Foo.java", old, new,
               added={7: "        citationGate.verify(docs, meta);"},
               removed=["        citationGate.check(docs);"])
        self.assertEqual(det.detect([c]), [])

    def test_n2_comment_and_string_excluded(self):
        old = "class A {\n    // citationGate.check(docs);\n    void f() {}\n}\n"
        new = "class A {\n    void f() {}\n}\n"
        c1 = cf("main/java/com/x/A.java", old, new,
                added={2: "    void f() {}"},
                removed=["    // citationGate.check(docs);"])
        self.assertEqual(det.detect([c1]), [])
        old2 = "class A {\n    String s = \"citationGate.check(docs)\";\n    void f() {}\n}\n"
        c2 = cf("main/java/com/x/A.java", old2, new,
                added={2: "    void f() {}"},
                removed=["    String s = \"citationGate.check(docs)\";"])
        self.assertEqual(det.detect([c2]), [])

    def test_n3_test_file_info_downgrade(self):
        c = cf("app/src/test/java/com/x/FooTest.java", OLD_CITE, NEW_CITE,
               added={8: "        audit.log(docs);"},
               removed=["        citationGate.check(docs);"])
        fs = det.detect([c])
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].severity, "INFO")

    def test_n4_out_of_scope_file(self):
        c = cf("scripts/tool.py", OLD_CITE, NEW_CITE,
               added={8: "        audit.log(docs);"},
               removed=["        citationGate.check(docs);"])
        self.assertEqual(det.detect([c]), [])

    def test_n5_new_file_no_findings(self):
        c = cf("main/java/com/x/NewGate.java", None, OLD_CITE,
               added={i + 1: l for i, l in enumerate(OLD_CITE.splitlines())},
               removed=[])
        self.assertEqual(det.detect([c]), [])


if __name__ == "__main__":
    unittest.main()
