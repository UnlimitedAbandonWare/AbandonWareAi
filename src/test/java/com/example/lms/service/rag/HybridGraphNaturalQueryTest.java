package com.example.lms.service.rag;

import com.example.lms.assist.MemoryEvidence;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.rag.fusion.ReciprocalRankFuser;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.graph.GeneralGraphSourceAuthority;
import com.example.lms.service.rag.graph.KgChunk;
import com.example.lms.service.rag.handler.KnowledgeGraphHandler;
import com.example.lms.service.rag.handler.RetrievalHandler;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class HybridGraphNaturalQueryTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "Aurora，한빛 중 뭐가 더 쎄냐 | Aurora, 한빛 중 뭐가 더 세냐?",
            "Aurora 한빛 중 뭐가 더 셈 | Aurora 한빛 중 뭐가 더 셈?",
            "Aurora (오로라) vs 한빛 | Aurora (오로라) vs 한빛.",
            "Aurora가 더 쎄냐 한빛이 더 쎄냐 | Aurora가 더 세냐 한빛이 더 세냐?",
            "한빛은 Aurora보다 빨라? | 한빛은 Aurora보다 빨라?"
    })
    void hybridNormalizesComparisonBeforeDispatch(String input, String expected) {
        var seen = new AtomicReference<String>();
        retrieveHybrid(input, (query, result) -> seen.set(query.text()));
        assertEquals(expected, seen.get());
    }

    @ParameterizedTest
    @ValueSource(strings = {"Aurora，한빛 중 뭐가 더 쎄냐", "Aurora 한빛 중 뭐가 더 셈",
            "Aurora (오로라) vs 한빛", "Aurora가 더 쎄냐 한빛이 더 쎄냐", "한빛은 Aurora보다 빨라?",
            "다온 말고 Aurora vs 한빛"})
    void graphLooksUpBothOperandsEvenWhenCatalogRecognizesOnlyOne(String input) {
        var catalog = mock(KnowledgeBaseService.class);
        var neo4j = mockGraph();
        when(catalog.findMentionedEntities(anyString(), anyString())).thenReturn(Set.of("Aurora"));
        new KnowledgeGraphHandler(catalog, neo4j).retrieve(Query.from(input));
        verify(neo4j).lookup("GENERAL", Set.of("Aurora", "한빛"), 8);
    }

    @ParameterizedTest
    @ValueSource(strings = {"Aurora vs 한빛 말고 다온 설명해줘", "Aurora vs 한빛? 한편 다온 설명해줘",
            "`Aurora vs 한빛` 확인해줘 https://example.org/a?x=1,2", "Aurora v2.5 vs 한빛 600x600"})
    void hybridPreservesScopedOrLiteralInput(String input) {
        var seen = new AtomicReference<String>();
        retrieveHybrid(input, (query, result) -> seen.set(query.text()));
        assertEquals(input, seen.get());
    }

    @Test
    void graphDoesNotPromoteAQuotedOrCancelledComparisonToExactNames() {
        var catalog = mock(KnowledgeBaseService.class);
        var neo4j = mockGraph();
        var graph = new KnowledgeGraphHandler(catalog, neo4j);
        String cancelled = "Aurora vs 한빛 말고 다온 설명해줘.";
        String quoted = "`Aurora vs 한빛` 확인해줘.";
        graph.retrieve(Query.from(cancelled));
        graph.retrieve(Query.from(quoted));
        verify(neo4j).lookupMentioned("GENERAL", cancelled, 8);
        verify(neo4j).lookupMentioned("GENERAL", quoted, 8);
    }

    @Test
    void privateGraphAttributionPreservesOnlyAuthorizedAttachmentProvenance() {
        var session = new ChatSession("synthetic", "owner", "ANON");
        session.setId(7L);
        var identity = GeneralGraphScope.authorize(session, null, "owner").orElseThrow();
        GeneralGraphScope scope = ReflectionTestUtils.invokeMethod(identity, "withPolicy", 2L, true);
        var query = QueryUtils.buildQuery("document fact", 7L, List.of(), Map.of(GeneralGraphScope.METADATA_KEY, scope));
        assertTrue(GeneralGraphScope.authorize(session, null, "different-owner").isEmpty());

        String id = "attachment:00000000-0000-4000-8000-000000000007";
        var reference = new KgChunk.SourceRef(id, 3);
        var evidence = new MemoryEvidence("fixture-evidence", id, 3, scope.ownerNamespace(),
                "ATTACHMENT", "DOCUMENT_REPORTED", "fixture", null, null, null, null, null, null, null);
        var graph = mockGraph();
        when(graph.lookupSources(eq(scope), anyString(), eq(16))).thenReturn(List.of(reference));
        var authority = mock(GeneralGraphSourceAuthority.class);
        when(authority.selectedAttachmentIds(scope)).thenReturn(List.of());
        when(authority.source(scope, reference)).thenReturn(Optional.empty(), Optional.of(evidence));
        var metadata = Map.<String, Object>of("source", "attachment", "sourceId", id,
                "sourceRevision", 3L, "displayName", "fixture.md", "documentRole", "document",
                "locator", "lines 4-5", "executionAuthority", "DATA_ONLY");
        var original = Content.from(TextSegment.from("Authorized attachment passage.", Metadata.from(metadata)));
        when(authority.attachmentContents(evidence)).thenReturn(List.of(original));

        var handler = new KnowledgeGraphHandler(null, graph, null, null, null);
        ReflectionTestUtils.setField(handler, "sourceAuthority", authority);
        assertTrue(handler.retrieve(Query.from("document fact")).isEmpty());
        assertTrue(handler.retrieve(query).isEmpty(), "revoked attachment authority must fence stale graph rows");
        var results = handler.retrieve(query);
        assertEquals(1, results.size());
        var recovered = results.get(0).textSegment();
        assertEquals(original.textSegment().text(), recovered.text());
        assertEquals(RagEvidenceMetadata.AttachmentProvenance.from(metadata),
                RagEvidenceMetadata.AttachmentProvenance.from(recovered.metadata().toMap()));
        assertEquals("DATA_ONLY", recovered.metadata().getString("executionAuthority"));
        assertFalse(RagEvidenceAttributionService.isGraphEvidence(original.textSegment().metadata().toMap()));
        assertTrue(RagEvidenceAttributionService.isGraphEvidence(recovered.metadata().toMap()),
                "an authorized graph lookup must be recognized as KG evidence");
    }

    private static Neo4jKnowledgeGraphClient mockGraph() {
        var neo4j = mock(Neo4jKnowledgeGraphClient.class);
        when(neo4j.isConfiguredEnabled()).thenReturn(true);
        when(neo4j.hasPassword()).thenReturn(true);
        return neo4j;
    }

    private static void retrieveHybrid(String input, RetrievalHandler handler) {
        var hybrid = new HybridRetriever(
                null, null, null, handler, new ReciprocalRankFuser(),
                null, null, null, null, null, null, null, null, null,
                null, null, null, null, null, null, null, null);
        hybrid.retrieveAll(List.of(input), 2);
    }
}
