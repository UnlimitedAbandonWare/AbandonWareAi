"""Execute the selected ChatWorkflow composition block with fault-injected ports.

This compiles the unchanged block read from the active source, not a Python
reimplementation. It proves local commit/rollback semantics only: dependency
integration, the complete ChatWorkflow and the served JVM require separate checks.
No provider, Spring context or private prompt is used.
"""
from pathlib import Path
import hashlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "main/java/com/example/lms/service/ChatWorkflow.java"
START = "        DynamicContextCompressor.PromptContextComposition promptComposition = null;"
END = '        recordPreparationSubstage("memory_context_compress",'

HARNESS = r'''
import java.util.*;
import java.util.stream.Collectors;

public class PromptCompositionProbe {
    record Metadata(Map<String, Object> toMap) {}
    record TextSegment(Metadata metadata) {}
    record Content(String id, String locator, Map<String, Object> attributes) {
        Content(String id) { this(id, null, Map.of()); }
        TextSegment textSegment() { return new TextSegment(new Metadata(attributes)); }
    }
    record ActiveTopic(boolean scopesMemory) {}
    static class RagEvidenceAttributionService {
        static String publicWebLocatorKey(Content doc) { return doc == null ? null : doc.locator(); }
        static boolean isGraphEvidence(Map<String, Object> meta) { return Boolean.TRUE.equals(meta.get("graph")); }
    }
    __WORKFLOW_PREDICATES__
    static String mode;
    static int filterCalls;
    static class TraceStore {
        static final Map<String, Object> values = new HashMap<>();
        static void put(String key, Object value) { values.put(key, value); }
    }
    static class DynamicContextCompressor {
        static class PromptContextComposition {
            final List<Content> web, rag;
            PromptContextComposition(List<Content> web, List<Content> rag) {
                this.web = web; this.rag = rag;
            }
            List<Content> web() {
                if (mode.equals("web-failure")) throw new IllegalStateException("web");
                return web;
            }
            List<Content> rag() {
                if (mode.equals("rag-failure")) throw new IllegalStateException("rag");
                return rag;
            }
        }
        PromptContextComposition composeForPrompt(String q, List<Content> w, List<Content> r) {
            if (mode.equals("compose-failure")) throw new IllegalStateException("compose");
            if (mode.equals("null-result")) return null;
            return proposed;
        }
        String compressMemoryForPrompt(String q, String memory) {
            if (mode.equals("memory-failure")) throw new IllegalStateException("memory");
            return "compressed-memory";
        }
    }
    static final List<Content> compressedWeb = List.of(new Content("compressed-web"));
    static final List<Content> compressedRag = List.of(new Content("compressed-rag"));
    static List<Content> filteredWeb;
    static DynamicContextCompressor.PromptContextComposition proposed;
    static List<Content> filterRequestScopedOfficialPromptWebDocs(
            Object req, Object hints, String query, List<Content> docs, String phase) {
        filterCalls++;
        require("post_compression".equals(phase), "wrong filter phase");
        require("synthetic-evidence-query".equals(query), "filter must use the evidence query");
        if (mode.equals("filter-failure")) throw new IllegalStateException("filter");
        require(docs == compressedWeb, "filter must inspect the proposed web evidence");
        return mode.equals("empty-filter") ? List.of() : filteredWeb;
    }
    static void require(boolean value, String why) {
        if (!value) throw new AssertionError(why);
    }
    public static void main(String[] args) {
        mode = args[0];
        Content a = new Content("source-a", "https://example.invalid/a", Map.of());
        Content b = new Content("source-b", "https://example.invalid/b", Map.of());
        Content c = new Content("source-c", "https://example.invalid/c", Map.of());
        Content graph = new Content("graph", null, Map.of("graph", true));
        Content refute = new Content("refutation", null, Map.of("relation_direction", "REFUTE"));
        List<Content> originalWeb = switch (mode) {
            case "empty-citable", "replace-only-locator" -> List.of(a);
            case "collapse-locators", "replace-second-locator" -> List.of(a, b);
            case "keep-two-original-locators" -> List.of(a, b, c);
            case "lose-web-graph" -> List.of(graph);
            case "lose-refute" -> List.of(refute);
            default -> List.of(new Content("original-web"));
        };
        List<Content> originalRag = List.of(mode.equals("lose-vector-graph") ? graph : new Content("original-rag"));
        filteredWeb = switch (mode) {
            case "empty-citable" -> List.of();
            case "collapse-locators" -> List.of(a, new Content("source-a-duplicate", a.locator(), Map.of()));
            case "replace-only-locator" -> List.of(c);
            case "replace-second-locator" -> List.of(a, c);
            case "keep-two-original-locators" -> List.of(a, b);
            default -> List.of(new Content("eligible-web"));
        };
        List<Content> promptWebDocs = originalWeb;
        List<Content> promptVectorDocs = originalRag;
        String memoryCtx = "original-memory", finalQuery = "synthetic-question";
        String evidenceQuery = "synthetic-evidence-query";
        ActiveTopic activeTopic = new ActiveTopic(mode.equals("topic-scoped"));
        Object req = new Object(), metaHints = new Object();
        proposed = new DynamicContextCompressor.PromptContextComposition(compressedWeb, compressedRag);
        DynamicContextCompressor promptContextCompressor =
                mode.equals("absent") ? null : new DynamicContextCompressor();
__ACTIVE_BLOCK__
        boolean failed = Set.of("compose-failure", "web-failure", "rag-failure", "filter-failure").contains(mode);
        boolean lineageFallback = Set.of("empty-citable", "collapse-locators", "replace-only-locator",
                "replace-second-locator", "lose-web-graph", "lose-vector-graph", "lose-refute").contains(mode);
        boolean committed = !failed && !lineageFallback && !Set.of("absent", "null-result").contains(mode);
        if (committed) {
            require(mode.equals("empty-filter") ? promptWebDocs.isEmpty() : promptWebDocs == filteredWeb,
                    "committed web evidence must be the filtered candidate");
            require(promptVectorDocs == compressedRag, "both evidence lanes must commit together");
            require(promptComposition == proposed, "publish the composition object only after successful preparation");
        } else {
            require(promptWebDocs == originalWeb, "failed preparation must preserve original web evidence");
            require(promptVectorDocs == originalRag, "failed preparation must preserve original vector evidence");
            require(promptComposition == null, "failed preparation must not publish a successful decision");
        }
        require(Boolean.TRUE.equals(TraceStore.values.get("prompt.context.composer.failSoft")) == failed,
                "failure trace must agree with the actual commit");
        require(Boolean.TRUE.equals(TraceStore.values.get("prompt.context.composer.sourceLineageFallback"))
                == lineageFallback, "source lineage fallback trace must agree with the actual commit");
        if (failed) require("chatworkflow_exception_original_returned".equals(
                TraceStore.values.get("prompt.context.composer.reason")), "fallback reason changed");
        require(filterCalls == (committed || lineageFallback || mode.equals("filter-failure") ? 1 : 0),
                "filter must run once, only on an available candidate");
        require((mode.equals("absent") || mode.equals("memory-failure") || activeTopic.scopesMemory())
                ? "original-memory".equals(memoryCtx) : "compressed-memory".equals(memoryCtx),
                "independent memory compression contract changed");
        if (mode.equals("memory-failure")) require(Boolean.FALSE.equals(
                TraceStore.values.get("prompt.memory.compressor.activated")), "memory failure must stay independent");
        System.out.println("PASS " + mode);
    }
}
'''


class PromptCompositionTransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.javac, cls.java = shutil.which("javac"), shutil.which("java")
        if not cls.javac or not cls.java:
            raise RuntimeError("JDK required: selected-source behavior NOT_RUN")
        source_bytes = SOURCE.read_bytes()
        source = source_bytes.decode("utf-8")
        if source.count(START) != 1 or source.count(END) != 1:
            raise RuntimeError("composition seam moved: update the selected-source boundary explicitly")
        start = source.index(START)
        end = source.index(END, start)
        cls.source_hash = hashlib.sha256(source_bytes).hexdigest()
        cls.temp = tempfile.TemporaryDirectory(prefix="prompt-composition-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name)
        probe = cls.folder / "PromptCompositionProbe.java"
        predicates = []
        for signature in ("Set<String> citableWebLocatorKeys(",
                          "boolean isGraphPassage(", "boolean hasRefuteRelationPassage("):
            marker = "    private static " + signature
            if source.count(marker) != 1:
                raise RuntimeError("composition predicate moved: " + signature)
            predicate_start = source.index(marker)
            predicate_end = source.index("\n    }", predicate_start) + len("\n    }")
            predicates.append(source[predicate_start:predicate_end])
        active_block = source[start:end].replace("ChatWorkflow::", "PromptCompositionProbe::")
        probe.write_text(HARNESS.replace("__ACTIVE_BLOCK__", active_block)
                         .replace("__WORKFLOW_PREDICATES__", "\n".join(predicates)), encoding="utf-8")
        result = subprocess.run([cls.javac, "-encoding", "UTF-8", "-d", str(cls.folder), str(probe)],
                                capture_output=True, text=True, encoding="utf-8", timeout=45)
        if result.returncode:
            raise AssertionError("active composition block did not compile:\n" + result.stderr)

    def check_scenario(self, scenario):
        self.assertEqual(hashlib.sha256(SOURCE.read_bytes()).hexdigest(), self.source_hash,
                         "source changed after compilation; evidence is stale")
        result = subprocess.run([self.java, "-cp", str(self.folder), "PromptCompositionProbe", scenario],
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "PASS " + scenario)

    def test_success_commits_both_lanes_and_decision(self):
        self.check_scenario("success")

    def test_empty_policy_result_is_a_valid_commit(self):
        self.check_scenario("empty-filter")

    def test_empty_policy_result_preserves_citable_original(self):
        self.check_scenario("empty-citable")

    def test_two_distinct_locators_cannot_be_replaced_by_duplicates(self):
        self.check_scenario("collapse-locators")

    def test_equal_count_source_substitution_does_not_preserve_lineage(self):
        for scenario in ("replace-only-locator", "replace-second-locator"):
            with self.subTest(scenario=scenario):
                self.check_scenario(scenario)

    def test_budget_can_remove_a_third_source_if_two_original_sources_survive(self):
        self.check_scenario("keep-two-original-locators")

    def test_graph_evidence_cannot_be_lost_in_either_lane(self):
        for scenario in ("lose-web-graph", "lose-vector-graph"):
            with self.subTest(scenario=scenario):
                self.check_scenario(scenario)

    def test_refuting_evidence_cannot_be_removed(self):
        self.check_scenario("lose-refute")

    def test_topic_scoped_memory_stays_uncompressed(self):
        self.check_scenario("topic-scoped")

    def test_policy_failure_preserves_both_originals_and_no_success_decision(self):
        self.check_scenario("filter-failure")

    def test_web_accessor_failure_preserves_originals(self):
        self.check_scenario("web-failure")

    def test_vector_accessor_failure_preserves_both_originals(self):
        self.check_scenario("rag-failure")

    def test_composer_failure_preserves_originals(self):
        self.check_scenario("compose-failure")

    def test_null_composition_preserves_originals(self):
        self.check_scenario("null-result")

    def test_optional_module_absence_preserves_originals(self):
        self.check_scenario("absent")

    def test_memory_failure_does_not_undo_evidence_commit(self):
        self.check_scenario("memory-failure")


if __name__ == "__main__":
    unittest.main(verbosity=2)
