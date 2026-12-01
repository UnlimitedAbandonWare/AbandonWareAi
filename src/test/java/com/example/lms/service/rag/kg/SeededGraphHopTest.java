package com.example.lms.service.rag.kg;

import com.example.lms.domain.ChatSession;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.graph.KgChunk.SourceRef;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.neo4j.driver.*;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

/** Real Cypher fixture, not a retrieval-quality dataset. No shared graph or credentials. */
@EnabledIfEnvironmentVariable(named="Q2_GRAPH_PROBE_URI", matches="bolt://127\\.0\\.0\\.1:25\\d{3}")
class SeededGraphHopTest {
    static Driver driver;
    GeneralGraphScope scope;
    Neo4jKnowledgeGraphClient client;

    @BeforeAll static void start() {
        driver = GraphDatabase.driver(System.getenv("Q2_GRAPH_PROBE_URI"), AuthTokens.none());
        try (var session = driver.session()) {
            session.run("CREATE FULLTEXT INDEX kg_entity_seed_names IF NOT EXISTS FOR (e:KgEntity) ON EACH [e.name, e.aliases]").consume();
            session.run("CALL db.awaitIndexes(30)").consume();
        }
    }
    @AfterAll static void close() { driver.close(); }
    @BeforeEach void setup() {
        var row = new ChatSession("fixture", "fixture-owner", "ANON");
        row.setId(Math.abs(UUID.randomUUID().getMostSignificantBits()) % 1000000 + 1);
        scope = ReflectionTestUtils.invokeMethod(GeneralGraphScope.authorize(row, null, "fixture-owner").orElseThrow(),
                "withPolicy", 1L, true);
        var properties = new Neo4jKnowledgeGraphProperties();
        properties.setEnabled(true); properties.setUri(System.getenv("Q2_GRAPH_PROBE_URI"));
        properties.setUser("fixture-only"); properties.setPassword("unused-fixture-" + UUID.randomUUID());
        // Structural Cypher proof includes cold planning on a new database; it is not a latency gate.
        // Production stays at 1200ms. The separate deadline regressions use 20ms/0ms/sub-ms budgets.
        properties.setTimeoutMs(10000);
        client = new Neo4jKnowledgeGraphClient(properties);
        ReflectionTestUtils.setField(client, "driver", driver);
    }
    void chunk(int id, String entity) {
        try (var session = driver.session()) {
            session.run("MERGE (c:KgChunkNode {scopeKey:$scope,sourceId:$id,sourceRevision:1}) "
                + "MERGE (e:KgEntity {scopeKey:$scope,name:$name}) MERGE (c)-[:CONTAINS_ENTITY]->(e)",
                Values.parameters("scope",scope.indexNamespace(),"id","chat-message:"+id,"name",entity)).consume();
        }
    }
    void edge(String from, String to, int source) {
        try (var session = driver.session()) {
            session.run("MATCH (a:KgEntity {scopeKey:$scope,name:$from}), (b:KgEntity {scopeKey:$scope,name:$to}) "
                + "CREATE (a)-[:RELATED_TO {scopeKey:$scope,sourceId:$id,sourceRevision:1,kind:'CO_MENTIONED_WITH',confidence:1.0}]->(b)",
                Values.parameters("scope",scope.indexNamespace(),"from",from,"to",to,"id","chat-message:"+source)).consume();
        }
    }
    // Baseline fallback deliberately exercises the old API before the feature exists.
    List<SourceRef> lookup(String query, List<SourceRef> seeds, int hops, int degree) throws Exception {
        try {
            Class<?> settingsType = Class.forName("com.example.lms.service.rag.kg.SeededGraphProperties");
            Object settings = settingsType.getConstructor().newInstance();
            settingsType.getMethod("setMaxHops",int.class).invoke(settings,hops);
            settingsType.getMethod("setMaxDegree",int.class).invoke(settings,degree);
            var seedType = Class.forName("com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient$SeedSource");
            var ranked = new ArrayList<Object>();
            for (var seed : seeds) ranked.add(seedType.getConstructor(SourceRef.class,double.class).newInstance(seed,1.0/61));
            var method = Neo4jKnowledgeGraphClient.class.getMethod("lookupSeededSources",GeneralGraphScope.class,String.class,List.class,settingsType);
            List<?> hits = (List<?>) method.invoke(client,scope,query,ranked,settings);
            var out = new ArrayList<SourceRef>();
            for (var hit : hits) out.add((SourceRef)hit.getClass().getMethod("source").invoke(hit));
            return out;
        } catch (ClassNotFoundException | NoSuchMethodException missingFeature) {
            return client.lookupSources(scope,query,20);
        }
    }
    @Test void shortEntitySubstringDoesNotBecomeSeed() throws Exception {
        chunk(1,"a");
        assertTrue(lookup("Java",List.of(),1,50).isEmpty());
    }
    @Test void unrelatedRecentChunkIsExcluded() throws Exception {
        chunk(1,"Alpha"); chunk(2,"Beta"); chunk(1000,"Unrelated"); edge("Alpha","Beta",1);
        var result = lookup("question",List.of(new SourceRef("chat-message:1",1)),1,50);
        assertTrue(result.stream().anyMatch(r -> r.sourceId().equals("chat-message:2")),
                () -> "seededStatus=" + com.example.lms.search.TraceStore.get("retrieval.kg.seeded.status")
                        + ";fulltextStatus=" + com.example.lms.search.TraceStore.get("retrieval.kg.seeded.fulltextStatus"));
        assertFalse(result.stream().anyMatch(r -> r.sourceId().equals("chat-message:1000")));
    }
    @Test void hubCannotExpandSpokes() throws Exception {
        chunk(1,"Hub");
        for(int i=2;i<55;i++){chunk(i,"Spoke"+i);edge("Hub","Spoke"+i,1);}
        assertTrue(lookup("Hub",List.of(new SourceRef("chat-message:1",1)),2,50).isEmpty());
    }
    @Test void relationalQueryReachesTwoHopSource() throws Exception {
        chunk(1,"Alpha");chunk(2,"Beta");chunk(3,"Gamma");edge("Alpha","Beta",1);edge("Beta","Gamma",2);
        for(int i=99;i<104;i++)chunk(i,"Unrelated"+i);
        var seed=List.of(new SourceRef("chat-message:1",1));
        assertFalse(lookup("relationship",seed,1,50).stream().anyMatch(r -> r.sourceId().equals("chat-message:3")));
        assertTrue(lookup("relationship",seed,2,50).stream().anyMatch(r -> r.sourceId().equals("chat-message:3")));
    }
}
