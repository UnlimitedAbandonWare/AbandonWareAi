package com.example.lms.service.rag.handler;

import com.example.lms.assist.MemoryEvidence;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.graph.*;
import com.example.lms.service.rag.kg.*;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.service.service.rag.bm25.Bm25Index;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.*;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class KnowledgeGraphSeededHopTest {
    Neo4jKnowledgeGraphClient client = mock(Neo4jKnowledgeGraphClient.class);
    GeneralGraphSourceAuthority authority = mock(GeneralGraphSourceAuthority.class);
    GeneralGraphSourceAuthority renderer = new GeneralGraphSourceAuthority(null,null,new ObjectMapper());
    SeededGraphProperties settings = new SeededGraphProperties();
    Bm25Index bm25 = mock(Bm25Index.class);
    KnowledgeGraphHandler handler = new KnowledgeGraphHandler(null,client,null);
    GeneralGraphScope scope;
    Query query;
    @BeforeEach void setup() {
        var session = new ChatSession("fixture","owner","ANON"); session.setId(7L);
        scope = ReflectionTestUtils.invokeMethod(GeneralGraphScope.authorize(session,null,"owner").orElseThrow(),"withPolicy",1L,true);
        query = QueryUtils.buildQuery("relationship",7L,null,Map.of(GeneralGraphScope.METADATA_KEY,scope));
        ReflectionTestUtils.setField(handler,"sourceAuthority",authority);
        ReflectionTestUtils.setField(handler,"seededGraph",settings);
        ReflectionTestUtils.setField(handler,"seededFuser",new WeightedReciprocalRankFuser(60,null,""));
        ReflectionTestUtils.setField(handler,"seededBm25",bm25);
        when(authority.source(eq(scope),any(KgChunk.SourceRef.class))).thenAnswer(call -> Optional.of(evidence(call.getArgument(1))));
        when(authority.evidenceContent(any())).thenAnswer(call -> renderer.evidenceContent(call.getArgument(0)));
        when(client.lookupSeededSources(any(),anyString(),anyList(),any(),anyLong())).thenReturn(List.of());
    }
    @AfterEach void clear() { com.example.lms.search.TraceStore.clear(); }
    MemoryEvidence evidence(KgChunk.SourceRef ref) {
        return new MemoryEvidence("e",ref.sourceId(),ref.sourceRevision(),scope.ownerNamespace(),"USER","USER_REPORTED",
                "Fixture original " + ref.sourceId(),null,null,null,null,null,null,null);
    }
    Content content(int id) { return renderer.evidenceContent(evidence(new KgChunk.SourceRef("chat-message:"+id,1))); }
    Neo4jKnowledgeGraphClient.GraphHit hit(int id, int edgeId) {
        return new Neo4jKnowledgeGraphClient.GraphHit(new KgChunk.SourceRef("chat-message:"+id,1),0.01,1,
                "Alpha -[CO_MENTIONED_WITH]-> Beta",List.of(new KgChunk.SourceRef("chat-message:"+edgeId,1)));
    }
    @Test void flagOffReturnsOriginalIdentityAndMakesNoSeededCalls() {
        var base = List.of(content(1));
        assertSame(base,handler.expandSeeded(query,base,8));
        verifyNoInteractions(client,bm25,authority);
    }
    @Test void currentDenseSourcesBecomeRankedSeedsWithoutBm25CallAtZeroWeight() {
        settings.setEnabled(true);
        handler.expandSeeded(query,List.of(content(1),content(2)),8);
        verify(client).lookupSeededSources(eq(scope),eq("relationship"),argThat(seeds -> seeds.size()==2
                && seeds.get(0).source().sourceId().equals("chat-message:1") && seeds.get(0).score()>seeds.get(1).score()),same(settings),anyLong());
        verifyNoInteractions(bm25);
    }
    @Test void graphVotePromotesOverlappingSourceAndKeepsPath() {
        settings.setEnabled(true);
        when(client.lookupSeededSources(any(),anyString(),anyList(),any(),anyLong())).thenReturn(List.of(hit(2,1)));
        var result = handler.expandSeeded(query,List.of(content(1),content(2),content(3)),8);
        assertEquals("chat-message:2",result.get(0).textSegment().metadata().toMap().get("sourceId"));
        assertTrue(result.get(0).textSegment().text().contains("DATA_ONLY; co-mention is not causation"));
        assertEquals(3,result.size());
    }
    @Test void revokedRelationSourceCannotSupplyGraphPath() {
        settings.setEnabled(true);
        when(client.lookupSeededSources(any(),anyString(),anyList(),any(),anyLong())).thenReturn(List.of(hit(2,99)));
        when(authority.source(scope,new KgChunk.SourceRef("chat-message:99",1))).thenReturn(Optional.empty());
        var base = List.of(content(1));
        assertSame(base,handler.expandSeeded(query,base,8));
    }
    @Test void contextBudgetDropsGraphAdditionWithoutTruncatingOriginal() {
        settings.setEnabled(true);settings.setContextBudgetChars(0);
        when(client.lookupSeededSources(any(),anyString(),anyList(),any(),anyLong())).thenReturn(List.of(hit(2,1)));
        var base = List.of(content(1));
        assertSame(base,handler.expandSeeded(query,base,8));
    }
    @Test void unsupportedBm25IdsCannotBecomePrivateGraphSeeds() {
        settings.setEnabled(true);settings.setBm25Weight(0.3);
        when(bm25.search(anyString(),anyInt())).thenReturn(List.of(Map.entry("unscoped-document",10.0)));
        handler.expandSeeded(query,List.of(content(1)),8);
        verify(client).lookupSeededSources(eq(scope),anyString(),argThat(seeds -> seeds.size()==1
                && seeds.get(0).source().sourceId().equals("chat-message:1")),same(settings),anyLong());
        assertEquals("no_authorized_source_matches",com.example.lms.search.TraceStore.get("retrieval.kg.seeded.bm25Status"));
    }
    @Test void distinctAttachmentPassagesSurviveGraphFusion() {
        settings.setEnabled(true);
        when(client.lookupSeededSources(any(),anyString(),anyList(),any(),anyLong())).thenReturn(List.of(hit(2,1)));
        String id = "attachment:" + UUID.randomUUID();
        var passages = new ArrayList<Content>();
        for (String locator : List.of("page:1", "page:2")) {
            passages.add(Content.from(dev.langchain4j.data.segment.TextSegment.from("Original " + locator,
                    new dev.langchain4j.data.document.Metadata(Map.of("source","attachment","sourceId",id,
                            "sourceRevision",1L,"locator",locator)))));
        }
        var result = handler.expandSeeded(query,passages,8);
        assertEquals(3,result.size());
        assertEquals(2,result.stream().filter(c -> id.equals(c.textSegment().metadata().toMap().get("sourceId"))).count());
    }
    @Test void clientDoesNotSwallowCancellationOrStartAnotherStage() {
        var properties = new Neo4jKnowledgeGraphProperties();
        properties.setEnabled(true); properties.setUri("bolt://127.0.0.1:25999");
        properties.setUser("fixture"); properties.setPassword("synthetic-only-cancellation");
        var realClient = new Neo4jKnowledgeGraphClient(properties);
        var driver = mock(org.neo4j.driver.Driver.class);
        var session = mock(org.neo4j.driver.Session.class);
        ReflectionTestUtils.setField(realClient,"driver",driver);
        when(driver.session(any(org.neo4j.driver.SessionConfig.class))).thenReturn(session);
        when(session.executeRead(any(),any(org.neo4j.driver.TransactionConfig.class)))
                .thenThrow(new java.util.concurrent.CancellationException("fixture_cancel"));
        when(session.beginTransaction(any(org.neo4j.driver.TransactionConfig.class)))
                .thenThrow(new java.util.concurrent.CancellationException("fixture_cancel"));
        assertThrows(java.util.concurrent.CancellationException.class,
                () -> realClient.lookupSeededSources(scope,"relationship",List.of(),settings));
    }
    @Test void exhaustedBudgetPreventsAnotherTransactionAndCapsServerTimeout() throws Exception {
        var properties = new Neo4jKnowledgeGraphProperties();
        properties.setEnabled(true); properties.setUri("bolt://127.0.0.1:25999");
        properties.setUser("fixture"); properties.setPassword("synthetic-only-timeout");
        var realClient = new Neo4jKnowledgeGraphClient(properties);
        var driver = mock(org.neo4j.driver.Driver.class);
        var session = mock(org.neo4j.driver.Session.class);
        var tx = mock(org.neo4j.driver.Transaction.class);
        var rows = mock(org.neo4j.driver.Result.class);
        ReflectionTestUtils.setField(realClient,"driver",driver);
        when(driver.session(any(org.neo4j.driver.SessionConfig.class))).thenReturn(session);
        when(session.beginTransaction(any(org.neo4j.driver.TransactionConfig.class))).thenReturn(tx);
        when(tx.run(anyString(),anyMap())).thenAnswer(call -> { Thread.sleep(35); return rows; });
        when(rows.list(any())).thenReturn(List.of());
        assertTrue(realClient.lookupSeededSources(scope,"relationship",List.of(),settings,20).isEmpty());
        var timeout = org.mockito.ArgumentCaptor.forClass(org.neo4j.driver.TransactionConfig.class);
        verify(session,times(1)).beginTransaction(timeout.capture());
        assertTrue(timeout.getValue().timeout().toMillis() > 0);
        assertTrue(timeout.getValue().timeout().toMillis() <= 20);
        assertEquals("deadline_exhausted",com.example.lms.search.TraceStore.get("retrieval.kg.seeded.status"));
        clearInvocations(driver,session);
        assertTrue(realClient.lookupSeededSources(scope,"relationship",List.of(),settings,0).isEmpty());
        verifyNoInteractions(driver,session);
    }
    @Test void subMillisecondRemainderCannotBecomeUnlimitedServerTimeout() throws Exception {
        var session = mock(org.neo4j.driver.Session.class);
        var method = Neo4jKnowledgeGraphClient.class.getDeclaredMethod("seededRead",org.neo4j.driver.Session.class,
                long.class,java.util.function.Function.class);
        method.setAccessible(true);
        var failed = assertThrows(java.lang.reflect.InvocationTargetException.class,() -> method.invoke(null,session,
                System.nanoTime()+100_000L,(java.util.function.Function<org.neo4j.driver.Transaction,Object>)tx -> null));
        assertInstanceOf(java.util.concurrent.TimeoutException.class,failed.getCause());
        verifyNoInteractions(session);
    }
}
