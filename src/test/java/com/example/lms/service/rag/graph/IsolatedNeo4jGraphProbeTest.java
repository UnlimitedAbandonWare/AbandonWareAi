package com.example.lms.service.rag.graph;

import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphProperties;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.neo4j.driver.AuthTokens;
import org.neo4j.driver.GraphDatabase;

import java.net.URI;
import java.nio.file.Path;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.LinkedHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.test.util.ReflectionTestUtils;

import com.example.lms.service.ChatWorkflow;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.service.rag.handler.KnowledgeGraphHandler;
import com.example.lms.service.rag.handler.KnowledgeGraphRetrievalHandler;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.search.TraceStore;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import dev.langchain4j.model.embedding.EmbeddingModel;
import org.mockito.ArgumentCaptor;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

/** Real graph-to-prompt probe with fixture entity discovery/model; no shared graph/provider. */
@EnabledIfEnvironmentVariable(named = "Q2_GRAPH_PROBE_URI", matches = "bolt://127\\.0\\.0\\.1:25\\d{3}")
class IsolatedNeo4jGraphProbeTest {
    @Test void publishedSyntheticChunksRoundTripThroughExistingWriterAndClient() throws Exception {
        URI uri = URI.create(System.getenv("Q2_GRAPH_PROBE_URI"));
        assertEquals("127.0.0.1", uri.getHost());
        assertTrue(uri.getPort() >= 25000 && uri.getPort() <= 25999);
        Path output = Path.of(System.getenv("Q2_GRAPH_PROBE_RECEIPT")).toAbsolutePath().normalize();
        Path allowed = Path.of("data/agent-handoff/codex-graphrag-rerank-20261011/isolated-graph")
                .toAbsolutePath().normalize();
        assertTrue(output.startsWith(allowed));
        var properties = new Neo4jKnowledgeGraphProperties();
        properties.setEnabled(true);
        properties.setUri(uri.toString());
        properties.setUser("fixture-only");
        properties.setPassword("unused-fixture-" + UUID.randomUUID());
        var writer = new Neo4jKgChunkWriter(properties, new BrainStateProperties());
        var client = new Neo4jKnowledgeGraphClient(properties);
        long started = System.nanoTime();
        try (var driver = GraphDatabase.driver(uri.toString(), AuthTokens.none());
             var session = driver.session()) {
            assertEquals(0, session.run("MATCH (n) RETURN count(n) AS n").single().get("n").asLong());
            assertEquals(0, session.run("MATCH ()-[r]->() RETURN count(r) AS n").single().get("n").asLong());
            var written = writer.writeChunks(List.of(chunk("one", "Alpha", "Beta"),
                    chunk("two", "Beta", "Gamma")));
            assertEquals("written", written.status());
            assertEquals(2, written.chunkCount());
            assertEquals(4, written.entityCount());
            assertEquals(2, written.relationCount());
            var alpha = client.lookup("GENERAL", Set.of("alpha"), 10);
            assertEquals(1, alpha.size());
            assertEquals(Set.of("Beta"), alpha.get(0).relationships().get("RELATED_TO"));
            assertTrue(alpha.get(0).sources().contains("graphdb_manual_learning"));
            var beta = client.lookup("GENERAL", Set.of("beta"), 10);
            assertEquals(Set.of("Gamma"), beta.get(0).relationships().get("RELATED_TO"));
            long nodes = session.run("MATCH (n) RETURN count(n) AS n").single().get("n").asLong();
            long relations = session.run("MATCH ()-[r]->() RETURN count(r) AS n").single().get("n").asLong();
            var evidence = new LinkedHashMap<String, Object>(Map.of("status", "PASS", "documents", 2,
                    "writtenRelations", 2, "nodes", nodes, "relationships", relations,
                    "lookupCount", alpha.size() + beta.size(), "sharedWrites", 0,
                    "elapsedMs", (System.nanoTime() - started) / 1_000_000,
                    "qualityMeasured", false, "extractionMeasured", false));
            evidence.putAll(proveGraphReachesWorkflowPrompt(client));
            new ObjectMapper().writeValue(output.toFile(), evidence);
        } finally {
            client.close();
            writer.close();
        }
    }

    private static Map<String, Object> proveGraphReachesWorkflowPrompt(
            Neo4jKnowledgeGraphClient client) throws Exception {
        // Only entity discovery is a fixture. Graph rows, adapter, fusion, and prompt are real.
        KnowledgeBaseService entities = mock(KnowledgeBaseService.class);
        when(entities.inferDomain(anyString())).thenReturn("GENERAL");
        when(entities.findMentionedEntities(eq("GENERAL"), anyString()))
                .thenReturn(Set.of("alpha", "beta"));
        var handler = new KnowledgeGraphRetrievalHandler(
                new KnowledgeGraphHandler(entities, client, null, null, null));
        HybridRetriever hybrid = ReflectionTestUtils.invokeMethod(
                Class.forName("com.example.lms.service.rag.HybridRetrieverImplicitConsistencyTest"),
                "retriever", mock(com.example.lms.service.scoring.AdaptiveScoringService.class), entities,
                mock(com.example.lms.learning.NeuralPathFormationService.class),
                mock(com.example.lms.transform.QueryTransformer.class), handler);
        assertNotNull(hybrid);
        hybrid = spy(hybrid);
        ReflectionTestUtils.setField(hybrid, "fusionMode", "rrf");
        ReflectionTestUtils.setField(hybrid, "debugSequential", true);
        ReflectionTestUtils.setField(hybrid, "maxParallel", 1);
        ReflectionTestUtils.setField(hybrid, "hybridRequestTimeoutMs", 10_000L);
        EmbeddingModel embeddingFence = (EmbeddingModel) ReflectionTestUtils.getField(hybrid, "embeddingModel");
        Class<?> workflowFixture = Class.forName("com.example.lms.service.ChatWorkflowGraphRagOnlyEvidenceTest");
        ChatWorkflow workflow = ReflectionTestUtils.invokeMethod(workflowFixture, "workflow");
        ContentRetriever vectorFence = ReflectionTestUtils.invokeMethod(workflowFixture, "vector", workflow, List.of());
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        AtomicInteger rerankCalls = new AtomicInteger();
        CrossEncoderReranker reranker = (query, candidates, topN) -> {
            rerankCalls.incrementAndGet();
            return candidates.stream().limit(topN).toList();
        };
        ReflectionTestUtils.setField(workflow, "rerankers", Map.of("embeddingCrossEncoderReranker", reranker));
        var builder = spy(new StandardPromptBuilder());
        ReflectionTestUtils.setField(workflow, "promptBuilder", builder);
        ChatRequestDto request = ReflectionTestUtils.invokeMethod(workflowFixture, "request", true);
        try {
            workflow.continueChat(request.toBuilder().message("How are Alpha, Beta and Gamma related?").build(),
                    ignored -> List.of());
            verify(hybrid, times(1)).retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap());
            verifyNoInteractions(embeddingFence, vectorFence);
            assertEquals(1, rerankCalls.get(), "existing main rerank boundary exactly once");
            var captured = ArgumentCaptor.forClass(PromptContext.class);
            verify(builder, atLeastOnce()).build(captured.capture());
            boolean complete = captured.getAllValues().stream().anyMatch(context -> {
                String text = context.rag().stream().map(c -> c.textSegment().text())
                        .collect(java.util.stream.Collectors.joining("\n"));
                return text.contains("Alpha") && text.contains("Beta") && text.contains("Gamma")
                        && text.contains("RELATED_TO");
            });
            assertTrue(complete, "actual graph relationships must reach the existing PromptBuilder");
            @SuppressWarnings("unchecked") List<Content> finalEvidence = (List<Content>) TraceStore.get("finalVectorTopK");
            assertNotNull(finalEvidence);
            assertTrue(finalEvidence.size() >= 2, "both actual graph relation candidates survive fusion");
            return Map.of("workflowPromptContainsGraphEvidence", true, "fusedGraphCandidates", finalEvidence.size(),
                    "mainRerankCalls", rerankCalls.get(), "embeddingCalls", 0, "duplicateVectorReads", 0,
                    "servedHttpMeasured", false, "providerGenerationMeasured", false);
        } finally {
            ReflectionTestUtils.invokeMethod(hybrid, "shutdownRetrievalExecutor");
            ReflectionTestUtils.invokeMethod(
                    Class.forName("com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest"),
                    "clearWorkflowState");
        }
    }

    private static KgChunk chunk(String id, String source, String target) {
        return new KgChunk("q2-probe-" + id, "q2-public-probe", source + " supports " + target,
                List.of(new KgChunk.KgEntity(source, "SYSTEM", "GENERAL", 1),
                        new KgChunk.KgEntity(target, "SYSTEM", "GENERAL", 1)),
                List.of(new KgChunk.KgRelation(source, target, "RELATED_TO", 1)), "GENERAL", 1,
                Instant.now(), "GRAPHDB_MANUAL", "GRAPHDB_MANUAL_LEARNING", "synthetic",
                "graphdb_manual_learning");
    }
}
