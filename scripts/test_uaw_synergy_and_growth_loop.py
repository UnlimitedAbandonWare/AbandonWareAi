import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import uaw_synergy_and_growth_loop as loop  # noqa: E402


class TestUawSynergyAndGrowthLoop(unittest.TestCase):
    def test_analyze_synergy_covers_all_six_categories_without_fabricating_metrics(self):
        fake_telem = {
            "observedAtUtc": "2026-12-13T04:00:00Z",
            "sources": {"agyDesktopPatterns": "ok", "codexEfficiencyAudit": "ok", "verifiedTraceIndexEntries": 282},
            "metrics": {"agyToolSuccessRate": 0.992, "codexCommandSuccessRate": 0.8307},
        }
        res = loop.analyze_synergy(telemetry=fake_telem)
        self.assertTrue(res["allSixCategoriesCovered"])
        self.assertEqual(set(res["categoryCounts"].keys()), set(loop.SYNERGY_CATEGORIES))
        # Unobserved post-patch metrics must remain NOT_OBSERVED, never fabricated numbers
        syn05 = next(item for item in res["items"] if item["id"] == "SYN-05")
        self.assertEqual(syn05["observedUsage"], "NOT_OBSERVED")
        self.assertEqual(syn05["successRate"], "NOT_OBSERVED")

    def test_verify_retrieval_passes_all_twelve_queries_with_zero_leaks(self):
        res = loop.verify_retrieval()
        self.assertTrue(res["allPassed"], msg=json.dumps(res, ensure_ascii=False, indent=2))
        self.assertEqual(res["totalCases"], 12)
        self.assertEqual(res["passedCases"], 12)
        self.assertEqual(res["quarantineLeakCount"], 0)
        self.assertEqual(res["unverifiedPromotionCount"], 0)

    def test_drift_detection_filters_out_modified_source_bindings(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            src_file = tmp_root / "main" / "java" / "Sample.java"
            src_file.parent.mkdir(parents=True, exist_ok=True)
            src_file.write_text("class Sample { int v = 1; }\n", encoding="utf-8")

            store = {
                "schemaVersion": "awx.uaw-knowledge-store.v1",
                "entries": [
                    {
                        "knowledgeId": "AK-TEST-DRIFT",
                        "knowledgeType": "ACCUMULATIVE",
                        "title": "Sample Drift Test",
                        "surface": "chat_runtime",
                        "status": "VERIFIED",
                        "keywords": ["sample", "drift"],
                        "summary": "Sample entry bound to Sample.java.",
                        "sourceAndVersion": {
                            "baseCommit": "HEAD",
                            "sourceBindings": [
                                {"repoPath": "main/java/Sample.java", "symbol": "Sample", "sha256": "0" * 64}
                            ],
                        },
                        "applyAndExcludeConditions": {"applyWhen": "always", "excludeWhen": "never"},
                        "verificationStatusAndEvidence": {"verificationStatus": "VERIFIED", "evidence": "test"},
                        "relatedToolsAndDesigns": [],
                        "revalidationTriggers": [],
                        "supersedesOrConflictsWith": [],
                    }
                ],
            }
            store_path = tmp_root / "store.json"
            store_path.write_text(json.dumps(store), encoding="utf-8")

            res_filtered = loop.query_knowledge(
                "sample drift", knowledge_path=store_path, root=tmp_root, include_stale=False
            )
            self.assertEqual(res_filtered["totalMatches"], 0)
            self.assertEqual(res_filtered["filteredOut"]["DRIFT"], 1)

            res_included = loop.query_knowledge(
                "sample drift", knowledge_path=store_path, root=tmp_root, include_stale=True
            )
            self.assertEqual(res_included["totalMatches"], 1)
            self.assertEqual(res_included["results"][0]["currency"], "DRIFT")

    def test_evaluate_growth_covers_verdicts_and_current_knowledge(self):
        res = loop.evaluate_growth()
        self.assertTrue(res["verifiedKnowledgeCurrent"])
        self.assertTrue(res["antiOvergeneralizationRules"]["singleFailurePermanentBanForbidden"])
        self.assertTrue(res["antiOvergeneralizationRules"]["singleSuccessUniversalRuleForbidden"])
        for verdict in loop.GROWTH_VERDICTS:
            self.assertGreaterEqual(res["verdictCounts"][verdict], 1)

    def test_refresh_verified_bindings_preserves_history_and_blocks_missing_symbol(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            ok_file = tmp_root / "main" / "java" / "Keep.java"
            ok_file.parent.mkdir(parents=True, exist_ok=True)
            ok_file.write_text("class Keep { void verifiedMethod() {} }\n", encoding="utf-8")

            bad_file = tmp_root / "main" / "java" / "Removed.java"
            bad_file.write_text("class Removed { void otherMethod() {} }\n", encoding="utf-8")

            store = {
                "schemaVersion": "awx.uaw-knowledge-store.v1",
                "entries": [
                    {
                        "knowledgeId": "AK-REFRESH-OK",
                        "knowledgeType": "ACCUMULATIVE",
                        "title": "Symbol still present",
                        "surface": "chat_runtime",
                        "status": "VERIFIED",
                        "keywords": ["keep"],
                        "summary": "Keep verifiedMethod.",
                        "sourceAndVersion": {
                            "baseCommit": "HEAD",
                            "sourceBindings": [
                                {"repoPath": "main/java/Keep.java", "symbol": "Keep.verifiedMethod", "sha256": "1" * 64}
                            ],
                        },
                        "applyAndExcludeConditions": {"applyWhen": "a", "excludeWhen": "b"},
                        "verificationStatusAndEvidence": {"verificationStatus": "VERIFIED", "evidence": "unit"},
                        "relatedToolsAndDesigns": [],
                        "revalidationTriggers": [],
                        "supersedesOrConflictsWith": [],
                    },
                    {
                        "knowledgeId": "AK-REFRESH-BLOCKED",
                        "knowledgeType": "ACCUMULATIVE",
                        "title": "Symbol disappeared",
                        "surface": "chat_runtime",
                        "status": "VERIFIED",
                        "keywords": ["removed"],
                        "summary": "Missing symbol must not auto-refresh.",
                        "sourceAndVersion": {
                            "baseCommit": "HEAD",
                            "sourceBindings": [
                                {"repoPath": "main/java/Removed.java", "symbol": "Removed.goneMethod", "sha256": "2" * 64}
                            ],
                        },
                        "applyAndExcludeConditions": {"applyWhen": "a", "excludeWhen": "b"},
                        "verificationStatusAndEvidence": {"verificationStatus": "VERIFIED", "evidence": "unit"},
                        "relatedToolsAndDesigns": [],
                        "revalidationTriggers": [],
                        "supersedesOrConflictsWith": [],
                    },
                ],
            }
            store_path = tmp_root / "store.json"
            store_path.write_text(json.dumps(store), encoding="utf-8")

            rep = loop.refresh_verified_bindings(knowledge_path=store_path, root=tmp_root)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["outcome"], "refreshed")
            self.assertEqual([r["knowledgeId"] for r in rep["refreshedEntries"]], ["AK-REFRESH-OK"])
            self.assertEqual([b["knowledgeId"] for b in rep["blockedEntries"]], ["AK-REFRESH-BLOCKED"])

            updated_doc = json.loads(store_path.read_text(encoding="utf-8"))
            b0 = updated_doc["entries"][0]["sourceAndVersion"]["sourceBindings"][0]
            self.assertEqual(b0["previousSha256"], "1" * 64)
            self.assertNotEqual(b0["sha256"], "1" * 64)

            noop_rep = loop.refresh_verified_bindings(knowledge_path=store_path, root=tmp_root)
            self.assertEqual(noop_rep["outcome"], "noop_unchanged")
            self.assertEqual(noop_rep["writes"], 0)


if __name__ == "__main__":
    unittest.main()
