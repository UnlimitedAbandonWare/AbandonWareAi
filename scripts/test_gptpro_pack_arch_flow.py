#!/usr/bin/env python3
"""Unit tests for scripts/gptpro_pack_arch_flow.py."""
import ast
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gptpro_pack_arch_flow as af  # noqa: E402


class ArchFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="arch-flow-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _w(self, rel: str, text: str) -> str:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return rel

    def _type(self, name: str, kind: str = "class", body: str = "") -> str:
        if kind == "record":
            return f"public record {name}(String value) {{\n{body}}}\n"
        return f"public {kind} {name} {{\n{body}}}\n"

    def _fixture(self) -> list[str]:
        self._w("build.gradle.kts", (
            'plugins { id("org.springframework.boot") version "3.3.4" }\n'
            'java { sourceCompatibility = JavaVersion.VERSION_17 }\n'
            'dependencies { implementation("dev.langchain4j:langchain4j:1.0.1") }\n'
            'sourceSets {\n main {\n  java { srcDirs("main/java") }\n'
            '  resources { srcDirs("main/resources") }\n }\n'
            ' test {\n  java { setSrcDirs(listOf("src/test/java")) }\n'
            '  resources { srcDir("src/test/resources") }\n }\n}\n'
        ))
        self._w("gradle/wrapper/gradle-wrapper.properties", "distributionUrl=gradle-8.7-bin.zip\n")
        self._w("app/build.gradle.kts", "sourceSets { val main by getting { java.setSrcDirs(emptyList<String>()) } }\n")
        files = [
            self._w("main/java/com/example/lms/web/PageController.java",
                    "public class PageController {\n String chatUi() { return \"chat-ui\"; }\n}\n"),
            self._w("main/java/com/example/lms/api/ChatApiController.java",
                    "@RestController\n@RequestMapping(\"/api/chat\")\npublic class ChatApiController {\n"
                    " private final ChatService chatService;\n"
                    " @PostMapping(\"/stream\")\n public void streamChat() {}\n}\n"),
            self._w("main/java/com/example/lms/service/ChatService.java",
                    "public class ChatService {\n private final ChatWorkflow workflow;\n public void continueChat() {}\n}\n"),
            self._w("main/java/com/example/lms/service/ChatWorkflow.java",
                    "public class ChatWorkflow {\n private final StandardPromptBuilder promptBuilder;\n"
                    " public void continueChat() { promptBuilder.build(null); }\n}\n"),
            self._w("main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java",
                    "public final class DynamicRagRoutePolicy {\n public enum DynamicRagRoute {\n"
                    "  DIRECT_ANSWER(0, 0),\n  LITE_RAG(4, 1),\n  WEB_SEARCH_RAG(8, 2),\n"
                    "  GRAPH_RAG(10, 3),\n  HYBRID_AGENTIC_RAG(12, 4);\n"
                    "  DynamicRagRoute(int topK, int queries) {}\n }\n}\n"),
            self._w("main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java",
                    self._type("SearchDecisionService", body=" public SearchDecision decide() { return null; }\n")),
            self._w("main/java/com/example/lms/search/provider/HybridWebSearchProvider.java", self._type("HybridWebSearchProvider")),
            self._w("main/java/ai/abandonware/nova/orch/adapters/NovaAnalyzeWebSearchRetriever.java", self._type("NovaAnalyzeWebSearchRetriever")),
            self._w("main/java/com/example/lms/service/rag/HybridRetriever.java", self._type("HybridRetriever")),
            self._w("main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java", self._type("DynamicRetrievalHandlerChain")),
            self._w("main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java", self._type("KnowledgeGraphHandler")),
            self._w("main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java",
                    self._type("DynamicContextCompressor", body=" String composeForPrompt() { return \"\"; }\n")),
            self._w("main/java/com/example/lms/prompt/StandardPromptBuilder.java",
                    self._type("StandardPromptBuilder", body=" public String build(Object ctx) { return \"\"; }\n")),
            self._w("main/java/com/example/lms/service/FactVerifierService.java", self._type("FactVerifierService")),
            self._w("main/java/com/example/lms/dto/AnswerExecutionTrace.java", self._type("AnswerExecutionTrace", "record")),
            self._w("main/java/com/example/lms/device/DeviceSurfaceAdapter.java", self._type("DeviceSurfaceAdapter", "interface")),
            self._w("main/java/com/example/lms/device/DeviceSurfaceRegistry.java", self._type("DeviceSurfaceRegistry")),
            self._w("main/java/com/example/lms/util/QueryTypeHeuristics.java", self._type("QueryTypeHeuristics")),
            self._w("main/java/com/example/lms/search/policy/SearchPolicyEngine.java",
                    self._type("SearchPolicyEngine", body=" Object decide() { return null; }\n")),
            self._w("main/java/com/example/lms/service/ChatWebRetrievalStep.java", self._type("ChatWebRetrievalStep")),
            self._w("main/java/com/example/lms/config/RetrieverChainConfig.java", self._type("RetrieverChainConfig")),
            self._w("main/java/com/example/lms/service/ChatRerankStep.java", self._type("ChatRerankStep")),
            self._w("main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java",
                    self._type("RagEvidenceAttributionService", body=" Object promoteForPromptDetailed() { return null; }\n")),
            self._w("main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java",
                    self._type("FollowUpTopicCarryoverHelper", body=" boolean isFollowUpQuery() { return false; }\n")),
            self._w("main/java/com/example/lms/service/ChatConversationContext.java", self._type("ChatConversationContext", "record")),
            self._w("main/java/com/example/lms/service/routing/PolicyBasedModelRouter.java",
                    self._type("PolicyBasedModelRouter", body=" Object routeMain() { return null; }\n")),
            self._w("main/java/com/example/lms/api/ChatPreferencesController.java",
                    "@RestController\n@RequestMapping(\"/api/settings/preferences\")\npublic class ChatPreferencesController {\n"
                    " @GetMapping\n public Object get() { return null; }\n}\n"),
            self._w("main/java/com/example/lms/plugin/image/ImageGenerationPluginController.java",
                    "@RestController\n@RequestMapping(\"/api/image-plugin\")\npublic class ImageGenerationPluginController {\n"
                    " @GetMapping(\"/jobs/{id}\")\n public Object status() { return null; }\n}\n"),
            self._w("main/java/com/example/lms/service/ConstructorConsumer.java",
                    "public class ConstructorConsumer {\n"
                    " public ConstructorConsumer(final ChatService chatService, @NonNull ChatWorkflow workflow) {}\n"
                    " void local() { SearchDecisionService searchDecisionService; }\n}\n"),
            self._w("main/resources/static/js/chat.js",
                    "async function send(){ await fetch(\"/api/chat/stream\", {method:\"POST\"}); }\n"
                    "async function prefs(){ await fetch('/api/settings/preferences'); }\n"
                    "async function job(id){ return fetch(`/api/image-plugin/jobs/${encodeURIComponent(id)}`); }\n"),
            self._w("frontend/src/app/chat/page.js",
                    "export async function send(){ return fetch(\n  \"/api/chat/stream\",\n  {method:\"POST\"}\n); }\n"),
            self._w("frontend/src/app/api/chat/stream/route.js",
                    "export async function POST(request) {\n return relayToBackend(request, \"/api/chat/stream\");\n}\n"),
        ]
        return files

    def test_build_architecture_flow_citations_chain_di_and_wiring(self):
        included = self._fixture()
        md, meta = af.build_architecture_and_flow(self.root, included, kst_now="2026-12-01 16:30 KST")
        self.assertIn("Java 17, Spring Boot 3.3.4, Gradle 8.7, LangChain4j 1.0.1", md)
        self.assertIn("activeGradleSourceSets: main/java, main/resources", md)
        self.assertIn("`:app` sourceSets empty/inactive", md)
        self.assertEqual(meta["gradleFacts"]["testSourceSets"], ["src/test/java", "src/test/resources"])
        self.assertEqual(meta["verifiedAnchors"], meta["totalAnchors"])
        chain = ["ChatApiController", "ChatService", "ChatWorkflow", "DynamicRagRoutePolicy",
                 "SearchDecisionService", "HybridWebSearchProvider", "NovaAnalyzeWebSearchRetriever",
                 "HybridRetriever", "DynamicRetrievalHandlerChain", "KnowledgeGraphHandler",
                 "DynamicContextCompressor", "StandardPromptBuilder", "FactVerifierService",
                 "AnswerExecutionTrace", "DeviceSurfaceAdapter", "DeviceSurfaceRegistry"]
        positions = [md.index(label) for label in chain]
        self.assertEqual(positions, sorted(positions))
        for tier in af.ROUTE_ORDER:
            self.assertIn(tier, md)
        self.assertIn("| ChatApiController | ChatService |", md)
        self.assertIn("| ChatService | ChatWorkflow |", md)
        self.assertIn("| ConstructorConsumer | ChatService |", md)
        self.assertNotIn("| ConstructorConsumer | SearchDecisionService |", md)
        page_rows = [line for line in md.splitlines() if "frontend/src/app/chat/page.js" in line]
        self.assertTrue(page_rows and "ChatApiController.java" in page_rows[0], page_rows)
        self.assertIn("frontend/src/app/api/chat/stream/route.js", md)
        self.assertIn("/api/settings/preferences", md)
        self.assertIn("/api/image-plugin/jobs/${encodeURIComponent(id)}", md)
        self.assertIn("ImageGenerationPluginController.java", md)
        self.assertTrue(meta["citationCheck"]["ok"], meta["citationCheck"])
        self.assertEqual(meta["citationCheck"]["missingRefs"], [])
        self.assertGreater(meta["citationCheck"]["totalRefs"], 20)
        self.assertEqual(md, af.build_architecture_and_flow(self.root, included, kst_now="2026-12-01 16:30 KST")[0])

    def test_verify_citations_catches_missing_file_or_out_of_range_line(self):
        self._w("main/java/A.java", "class A {}\n")
        result = af.verify_citations_against_root(
            self.root,
            "ok `main/java/A.java:1` bad `main/java/A.java:9` miss `main/java/Missing.java:1`",
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["totalRefs"], 3)
        self.assertEqual(result["missingRefs"], ["main/java/A.java:9", "main/java/Missing.java:1"])

    def test_source_texts_virtual_snapshot_participates_in_citation_check(self):
        texts = {
            "build.gradle.kts": 'plugins { id("org.springframework.boot") version "3.3.4" }\nsourceSets { main { java { srcDirs("main/java") } } }\n',
            "main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java": (
                "public final class DynamicRagRoutePolicy {\n public enum DynamicRagRoute {\n"
                "  DIRECT_ANSWER,\n  LITE_RAG,\n  WEB_SEARCH_RAG,\n  GRAPH_RAG,\n  HYBRID_AGENTIC_RAG\n }\n}\n"
            ),
        }
        md, meta = af.build_architecture_and_flow(self.root, [], kst_now="fixed", source_texts=texts)
        self.assertIn("HYBRID_AGENTIC_RAG", md)
        self.assertTrue(meta["citationCheck"]["ok"], meta["citationCheck"])

    def test_dynamic_path_matching_requires_a_server_path_variable(self):
        self.assertTrue(af._segments_match("/api/jobs/{id}", "/api/jobs/{}"))
        self.assertFalse(af._segments_match("/api/chat/stream", "/api/chat/{}"))
        self.assertFalse(af._segments_match("/api/chat/stream", "/api/chat"))

    def test_write_helper_and_cli_emit_utf8_markdown(self):
        included = self._fixture()
        out = self.root / "generated" / "_ARCHITECTURE_AND_FLOW.md"
        target, md, meta = af.write_architecture_and_flow(self.root, out, kst_now="fixed", included=included)
        self.assertEqual(target, out)
        self.assertEqual(out.read_text(encoding="utf-8"), md)
        self.assertTrue(meta["citationCheck"]["ok"])
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            rc = af.main(["--root", str(self.root), "--out", str(out), "--kst-now", "fixed"])
        self.assertEqual(rc, 0)
        self.assertIn("citationOk=True", stdout.getvalue())

    def test_module_coding_rules_bounds(self):
        src = Path(af.__file__).read_text(encoding="utf-8")
        self.assertLessEqual(len(src.splitlines()), 420)
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(node.end_lineno - node.lineno + 1, 60, node.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
