package ai.abandonware.nova.orch.compress;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.graph.KgChunk.SourceRef;
import com.example.lms.service.rag.handler.SeededGraphWitness;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.PathEdge;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class GraphWitnessCompositionTest {
    private static final String FIRST_SOURCE = "attachment:00000000-0000-0000-0000-000000000001";
    private static final String SECOND_SOURCE = "attachment:00000000-0000-0000-0000-000000000002";

    @Test
    void keepsBothIndependentOriginalLocatorsForTheUniqueAuthorizedPath() throws Exception {
        var scope = scope();
        var edges = List.of(edge("edge-one", "intake", "registry", FIRST_SOURCE),
                edge("edge-two", "registry", "terminal", SECOND_SOURCE));
        var rows = new ArrayList<Content>();
        for (int i = 0; i < 10; i++) {
            rows.add(row(scope, "filler-" + i, "filler " + i,
                    ("Calibration checklist " + i + ": coordinate thresholds and measurement notes. ").repeat(28), List.of()));
        }
        rows.add(row(scope, FIRST_SOURCE, "lines 2-7", "Intake transfers through the intermediate ledger.", edges));
        rows.add(row(scope, SECOND_SOURCE, "lines 15-20", "The destination uses the stock release authority.", edges));

        var cfg = new NovaOrchestrationProperties();
        var result = new DynamicContextCompressor(cfg).composeForPrompt("Calibration relationship report", List.of(), rows, scope);
        assertTrue(result.decision().activated());
        assertEquals(5, result.rag().size());
        Set<String> locators = result.rag().stream().map(c -> c.textSegment().metadata().toMap())
                .filter(md -> SeededGraphWitness.orderedEdgeCount(SeededGraphWitness.verifiedJson(md, scope)) == 2)
                .map(md -> md.get("sourceId") + ":" + md.get("locator")).collect(Collectors.toSet());
        assertEquals(Set.of(FIRST_SOURCE + ":lines 2-7", SECOND_SOURCE + ":lines 15-20"), locators);
    }

    private static GeneralGraphScope scope() throws Exception {
        var session = new ChatSession("test", "synthetic-path-owner", "ANON");
        session.setId(91L);
        var applyPolicy = GeneralGraphScope.class.getDeclaredMethod("withPolicy", long.class, boolean.class);
        applyPolicy.setAccessible(true);
        return (GeneralGraphScope) applyPolicy.invoke(
                GeneralGraphScope.authorize(session, null, "synthetic-path-owner").orElseThrow(), 2L, true);
    }

    private static PathEdge edge(String id, String start, String end, String source) {
        return new PathEdge(id, start, end, "RELATED_TO", "CONNECTS", List.of(new SourceRef(source, 3L, source)));
    }

    private static Content row(GeneralGraphScope scope, String source, String locator, String text, List<PathEdge> edges)
            throws Exception {
        var metadata = new LinkedHashMap<String, Object>(Map.of(
                "source", "attachment", "sourceId", source, "sourceRevision", 3L, "chunkId", source,
                "locator", locator, "doc_id", source, "general_graph_owner_namespace", scope.ownerNamespace(),
                "general_graph_session_id", scope.sessionId(), "general_graph_consent_epoch", scope.consentEpoch()));
        if (!edges.isEmpty()) {
            metadata.put("graphPath", "Intake -[CONNECTS]-> Registry; Registry -[CONNECTS]-> Terminal");
            var issue = SeededGraphWitness.class.getDeclaredMethod("issue", Map.class, GeneralGraphScope.class, List.class);
            issue.setAccessible(true);
            issue.invoke(null, metadata, scope, edges);
            assertEquals(2, SeededGraphWitness.orderedEdgeCount(SeededGraphWitness.verifiedJson(metadata, scope)));
        }
        return Content.from(TextSegment.from(text, new Metadata(metadata)));
    }
}
