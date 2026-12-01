package com.example.lms.service.rag.kg;

import com.example.lms.domain.ChatSession;
import com.example.lms.domain.enums.MemoryProfile;
import com.example.lms.dto.AttachmentDto;
import com.example.lms.file.FileIngestionService;
import com.example.lms.repository.AttachmentSourceRepository;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.repository.ChatSessionRepository;
import com.example.lms.service.AttachmentSourceStore;
import com.example.lms.service.rag.graph.BrainStateProperties;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.graph.GeneralGraphSourceAuthority;
import com.example.lms.service.rag.graph.GraphRagChunkingService;
import com.example.lms.service.rag.graph.KgChunk.SourceRef;
import com.example.lms.service.rag.graph.Neo4jKgChunkWriter;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.handler.KnowledgeGraphHandler;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.service.service.rag.bm25.Bm25Index;
import com.example.lms.service.rag.knowledge.UniversalContextLexicon;
import com.example.lms.service.vector.DocumentChunkingService;
import com.example.lms.storage.LocalFileStorageService;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.JsonNode;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import org.apache.commons.codec.digest.DigestUtils;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.api.condition.DisabledIfEnvironmentVariable;
import org.neo4j.driver.AuthTokens;
import org.neo4j.driver.GraphDatabase;
import org.neo4j.driver.Values;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.domain.EntityScan;
import org.springframework.boot.test.autoconfigure.orm.jpa.DataJpaTest;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.FilterType;
import org.springframework.context.annotation.Import;
import org.springframework.data.jpa.repository.config.EnableJpaRepositories;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

/** Real frozen source, H2 authority and owned Neo4j; this is not an A2 quality verdict. */
@DataJpaTest(showSql = false, properties = {"spring.jpa.hibernate.ddl-auto=create-drop"})
@ContextConfiguration(classes = SeededGraphAuthorityReceiptTest.JpaConfiguration.class)
@EnabledIfEnvironmentVariable(named = "Q2_GRAPH_PROBE_URI", matches = "bolt://127\\.0\\.0\\.1:25\\d{3}")
class SeededGraphAuthorityReceiptTest {
    @Configuration(proxyBeanMethods = false)
    @EntityScan(basePackageClasses = ChatSession.class)
    @EnableJpaRepositories(basePackageClasses = ChatSessionRepository.class,
            includeFilters = @ComponentScan.Filter(type = FilterType.ASSIGNABLE_TYPE,
                    classes = {ChatSessionRepository.class, ChatMessageRepository.class, AttachmentSourceRepository.class}))
    @Import({GeneralGraphSourceAuthority.class, AttachmentSourceStore.class, LocalFileStorageService.class})
    static class JpaConfiguration {
        @Bean ObjectMapper mapper() { return new ObjectMapper(); }
    }

    @DynamicPropertySource
    static void storageRoot(DynamicPropertyRegistry properties) {
        properties.add("lms.upload-dir", () -> receiptPath().getParent().resolve("retained-frozen-source").toString());
    }

    static Path receiptPath() {
        Path root = Path.of("data/agent-handoff/codex-autonomy/graphrag-seeded-hop-a2-authority-c65719f8")
                .toAbsolutePath().normalize();
        Path result = Path.of(System.getenv("Q2_GRAPH_PROBE_RECEIPT")).toAbsolutePath().normalize();
        if (!result.startsWith(root)) throw new IllegalArgumentException("receipt_outside_owned_task");
        return result;
    }

    @Autowired ChatSessionRepository sessions;
    @Autowired ChatMessageRepository messages;
    @Autowired AttachmentSourceStore sources;
    @Autowired GeneralGraphSourceAuthority authority;
    @Autowired LocalFileStorageService storage;
    @Autowired ObjectMapper mapper;

    @Test
    @DisabledIfEnvironmentVariable(named = "Q2_A2_INPUT", matches = ".+")
    void frozenDocumentGetsRealCurrentAuthorityAndScopedGraphReceipt() throws Exception {
        Path corpus = Path.of("data/agent-handoff/codex-autonomy/embed-doc-api4-5f599b1d/documents.jsonl");
        byte[] frozenCorpus = Files.readAllBytes(corpus);
        assertEquals("db636ec94b31", DigestUtils.sha256Hex(frozenCorpus).substring(0, 12));
        String first = new String(frozenCorpus, StandardCharsets.UTF_8).lines().filter(s -> !s.isBlank()).findFirst().orElseThrow();
        var document = mapper.readTree(first);
        byte[] bytes = document.path("text").asText().getBytes(StandardCharsets.UTF_8);
        assertEquals(document.path("textSha256").asText(), DigestUtils.sha256Hex(bytes));

        String owner = UUID.randomUUID().toString(); // only a task-owned anonymous fixture identity
        var row = new ChatSession("A2 authority receipt", owner, "ANON");
        row.setMemoryProfile(MemoryProfile.LIGHT);
        row = sessions.saveAndFlush(row);
        assertTrue(row.getId() > 0);
        assertTrue(GeneralGraphScope.authorize(row, null, UUID.randomUUID().toString()).isEmpty());
        var scope = authority.bindPolicy(GeneralGraphScope.authorize(row, null, owner).orElseThrow(), MemoryProfile.LIGHT).orElseThrow();

        var registered = registerDocument(document, scope, 0);
        assertEquals("READY",registered.state());
        var reference = registered.reference();
        var units = registered.units();

        var graphProperties = new Neo4jKnowledgeGraphProperties();
        graphProperties.setEnabled(true); graphProperties.setUri(System.getenv("Q2_GRAPH_PROBE_URI"));
        graphProperties.setUser("fixture-only"); graphProperties.setPassword("unused-fixture-driver");
        var brainProperties = new BrainStateProperties();
        try (var driver = GraphDatabase.driver(System.getenv("Q2_GRAPH_PROBE_URI"), AuthTokens.none())) {
            var writer = new Neo4jKgChunkWriter(graphProperties, brainProperties);
            ReflectionTestUtils.setField(writer, "driver", driver);
            var settings = new SeededGraphProperties(); settings.setEnabled(true);
            ReflectionTestUtils.setField(writer, "seededGraph", settings);
            // Attachment extraction is rules-only. No model bean, vector queue, or GPU is installed here.
            var ingest = new GraphRagChunkingService(brainProperties, new DocumentChunkingService(), null,
                    writer, new UniversalContextLexicon(), null, null, messages);
            ReflectionTestUtils.setField(ingest, "sourceAuthority", authority);
            ReflectionTestUtils.setField(ingest, "attachmentSources", sources);
            var report = ingest.ingestAttachmentSource(scope, reference);
            assertEquals("written", report.backend().get("neo4jStatus"));
            assertEquals(0, report.backend().get("vectorAttemptCount"));
            assertEquals(0, report.backend().get("semanticAttempts"));
            assertEquals("RULES_ONLY", report.backend().get("semanticExtraction"));
            assertEquals("unavailable", report.backend().get("vectorStatus"));
            assertEquals("partial_indexed", report.captureOutcome());
            long chunks, entities, relations;
            try (var session = driver.session()) {
                var parameters = Values.parameters("scope", scope.indexNamespace(), "source", reference.sourceId(),
                        "revision", reference.sourceRevision());
                var count = session.run("MATCH (c:KgChunkNode {scopeKey:$scope,sourceId:$source,sourceRevision:$revision}) "
                        + "OPTIONAL MATCH (c)-[:CONTAINS_ENTITY]->(e:KgEntity) "
                        + "RETURN count(DISTINCT c) AS chunks,count(DISTINCT e) AS entities", parameters).single();
                chunks = count.get("chunks").asLong(); entities = count.get("entities").asLong();
                relations = session.run("MATCH ()-[r:RELATED_TO {scopeKey:$scope,sourceId:$source,sourceRevision:$revision}]->() "
                        + "RETURN count(r) AS relations", parameters).single().get("relations").asLong();
            }
            assertTrue(chunks > 0); assertTrue(entities > 0); assertTrue(relations > 0);
            var receipt = new LinkedHashMap<String, Object>();
            receipt.put("schemaVersion", "seeded-hop.authority-receipt.v1"); receipt.put("checkedAt", Instant.now().toString());
            receipt.put("documentId", document.path("id").asText()); receipt.put("originalSource", document.path("source").asText());
            receipt.put("originalSourceSha256", document.path("sourceSha256").asText());
            receipt.put("frozenCorpusSha256", DigestUtils.sha256Hex(frozenCorpus)); receipt.put("frozenTextSha256", DigestUtils.sha256Hex(bytes));
            receipt.put("sourceId", reference.sourceId()); receipt.put("sourceRevision", reference.sourceRevision());
            receipt.put("scopeKey", scope.indexNamespace()); receipt.put("consentEpoch", scope.consentEpoch());
            receipt.put("parserVersion", FileIngestionService.PARSER_VERSION); receipt.put("parserUnits", units.size());
            receipt.put("graphChunks", chunks); receipt.put("graphEntities", entities); receipt.put("graphRelations", relations);
            receipt.put("persistedSession", true); receipt.put("currentAuthority", true); receipt.put("wrongOwnerRejected", true);
            receipt.put("noConsentRejected", true); receipt.put("staleRevisionRejected", true);
            receipt.put("graphStatus", report.backend().get("neo4jStatus")); receipt.put("captureOutcome", report.captureOutcome());
            // The attachment lane declares no required-target gate; its vacuous true is not full indexing.
            receipt.put("configuredRequiredPersistenceSatisfied", report.backend().get("requiredPersistenceSatisfied"));
            receipt.put("fullIngestionComplete", "succeeded".equals(report.captureOutcome()));
            receipt.put("vectorStatus", report.backend().get("vectorStatus"));
            receipt.put("brainStateStatus", report.backend().get("brainStateStatus"));
            receipt.put("missingPersistence", report.backend().get("requiredPersistenceMissingReason"));
            receipt.put("vectorAttempts", 0); receipt.put("semanticAttempts", 0); receipt.put("paidCalls", 0);
            receipt.put("qualityVerdict", "NOT_RUN"); receipt.put("lifetime", "owned fixture; H2 rolls back and Neo4j stops after proof");
            Files.writeString(receiptPath(), mapper.writerWithDefaultPrettyPrinter().writeValueAsString(receipt));
        }
    }

    private record Registered(SourceRef reference, List<Map<String, Object>> units, String state, String reason) {}

    private Registered registerDocument(JsonNode document, GeneralGraphScope scope, int sequence) throws Exception {
        byte[] bytes = document.path("text").asText().getBytes(StandardCharsets.UTF_8);
        assertEquals(document.path("textSha256").asText(), DigestUtils.sha256Hex(bytes));
        String id = UUID.randomUUID().toString();
        String name = "frozen-E2-" + sequence + ".md";
        var file = new MockMultipartFile("files", name, "text/markdown", bytes);
        String stored = storage.save(file, "a2");
        var dto = new AttachmentDto(id, name, bytes.length, "text/markdown", stored);
        long now = System.currentTimeMillis();
        sources.create(dto, scope.ownerNamespace(), Long.toString(scope.sessionId()), DigestUtils.sha256Hex(bytes), now, now + 3_600_000);
        var parsed = new FileIngestionService().extractDocument(dto.name(), dto.contentType(), bytes, List.of());
        assertEquals(DigestUtils.sha256Hex(bytes), parsed.contentSha256());
        if(!"READY".equals(parsed.state())) {
            var pending = new SourceRef("attachment:"+id,sources.find(id).orElseThrow().sourceRevision());
            assertTrue(authority.source(scope,pending).isEmpty());
            return new Registered(pending,List.of(),parsed.state(),parsed.reasonCode());
        }
        var units = new ArrayList<Map<String, Object>>();
        for (var unit : parsed.units()) {
            var fields = new LinkedHashMap<String, Object>();
            fields.put("displayName", dto.name()); fields.put("documentRole", "document");
            fields.put("locator", unit.locator()); fields.put("locatorType", unit.locatorType());
            fields.put("lineStart", unit.lineStart()); fields.put("lineEnd", unit.lineEnd());
            fields.put("startOffset", unit.startOffset()); fields.put("endOffset", unit.endOffset());
            fields.put("offsetEncoding", "UTF-16"); fields.put("text", unit.text());
            units.add(fields);
        }
        var current = sources.recordText(id, sources.find(id).orElseThrow().sourceRevision(), parsed.contentSha256(),
                FileIngestionService.PARSER_VERSION, mapper.writeValueAsString(units), "TEXT_READY").orElseThrow();
        var reference = new SourceRef("attachment:" + id, current.sourceRevision());
        assertTrue(authority.source(scope, reference).isEmpty());
        assertFalse(authority.authorizeAttachmentCollection(scope, id, reference.sourceRevision(), false));
        assertTrue(authority.authorizeAttachmentCollection(scope, id, reference.sourceRevision(), true));
        assertTrue(authority.source(scope, reference).isPresent());
        assertTrue(authority.source(scope, new SourceRef(reference.sourceId(), reference.sourceRevision() - 1)).isEmpty());
        return new Registered(reference, units, parsed.state(),parsed.reasonCode());
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "Q2_A2_INPUT", matches = ".+")
    void frozenCorpusNineCellRetrievalComparison() throws Exception {
        Path frozen = Path.of("data/agent-handoff/codex-autonomy/embed-doc-api4-5f599b1d");
        Path input = Path.of(System.getenv("Q2_A2_INPUT")).toAbsolutePath().normalize();
        assertTrue(input.startsWith(receiptPath().getParent().getParent().getParent()));
        var documents = readRows(frozen.resolve("documents.jsonl"));
        var chunks = readRows(frozen.resolve("chunks_1000_12.jsonl"));
        var queries = readRows(input);
        assertEquals(300, documents.size()); assertEquals(1202, chunks.size()); assertEquals(84, queries.size());
        assertEquals("db636ec94b31", DigestUtils.sha256Hex(Files.readAllBytes(frozen.resolve("documents.jsonl"))).substring(0,12));
        assertEquals("cfbbccc24926", DigestUtils.sha256Hex(Files.readAllBytes(frozen.resolve("chunks_1000_12.jsonl"))).substring(0,12));
        assertEquals("2d8ec8d82f05", DigestUtils.sha256Hex(Files.readAllBytes(frozen.resolve("golden.jsonl"))).substring(0,12));
        var canonical = readRows(frozen.resolve("golden.jsonl"));
        var inputReceipt = mapper.readTree(input.resolveSibling("canonical-input-receipt.json").toFile());
        assertEquals(DigestUtils.sha256Hex(Files.readAllBytes(input)),inputReceipt.path("inputSha256").asText());
        assertEquals(DigestUtils.sha256Hex(Files.readAllBytes(frozen.resolve("golden.jsonl"))),inputReceipt.path("qrelsSha256").asText());
        assertEquals(0,inputReceipt.path("calls").path("api").asInt(-1));
        for(int i=0;i<canonical.size();i++) {
            assertEquals(canonical.get(i).path("qid"),queries.get(i).path("qid"));
            assertEquals(canonical.get(i).path("query"),queries.get(i).path("query"));
        }
        String owner = UUID.randomUUID().toString();
        var row = new ChatSession("A2 frozen corpus", owner, "ANON"); row.setMemoryProfile(MemoryProfile.LIGHT);
        row = sessions.saveAndFlush(row);
        var scope = authority.bindPolicy(GeneralGraphScope.authorize(row,null,owner).orElseThrow(),MemoryProfile.LIGHT).orElseThrow();
        var properties = new Neo4jKnowledgeGraphProperties(); properties.setEnabled(true);
        properties.setUri(System.getenv("Q2_GRAPH_PROBE_URI")); properties.setUser("fixture-only");
        properties.setPassword("unused-fixture-driver");
        assertNull(properties.disabledReason());
        var settings = new SeededGraphProperties(); settings.setEnabled(true);
        var brain = new BrainStateProperties();
        var byDocument = new LinkedHashMap<String, SourceRef>();
        var bySource = new LinkedHashMap<String, String>();
        var textByDocument = new LinkedHashMap<String, String>();
        var mapping = new ArrayList<Map<String,Object>>();
        var authorizedDocuments = new java.util.HashSet<String>();
        var keyword = new Bm25Index();
        try(var driver = GraphDatabase.driver(properties.getUri(),AuthTokens.none())) {
            var writer = new Neo4jKgChunkWriter(properties,brain); ReflectionTestUtils.setField(writer,"driver",driver);
            ReflectionTestUtils.setField(writer,"seededGraph",settings);
            var ingest = new GraphRagChunkingService(brain,new DocumentChunkingService(),null,writer,
                    new UniversalContextLexicon(),null,null,messages);
            ReflectionTestUtils.setField(ingest,"sourceAuthority",authority); ReflectionTestUtils.setField(ingest,"attachmentSources",sources);
            for(var document:documents) {
                var registered = registerDocument(document,scope,mapping.size()); var ref = registered.reference();
                String id = document.path("id").asText(); byDocument.put(id,ref); bySource.put(ref.sourceId(),id);
                if("READY".equals(registered.state())) {
                    var report = ingest.ingestAttachmentSource(scope,ref);
                    assertEquals("written",report.backend().get("neo4jStatus"));
                    assertEquals(0,report.backend().get("semanticAttempts")); assertEquals(0,report.backend().get("vectorAttemptCount"));
                    assertEquals("partial_indexed",report.captureOutcome()); authorizedDocuments.add(id);
                }
                textByDocument.put(id,document.path("text").asText());
                keyword.put(new Bm25Index.Doc(ref.sourceId(),document.path("text").asText()));
                mapping.add(Map.of("documentId",id,"sourceId",ref.sourceId(),"sourceRevision",ref.sourceRevision(),
                        "frozenTextSha256",document.path("textSha256").asText(),"graphStatus",authorizedDocuments.contains(id)?"written":"parser_rejected",
                        "parserState",registered.state(),"parserReason",registered.reason(),"currentAuthority",authorizedDocuments.contains(id),"fullIngestionComplete",false));
                if(mapping.size()%50==0)System.out.println("A2_INGEST documents="+mapping.size());
            }
            var contentByChunk = new LinkedHashMap<String,Content>();
            for(var question:canonical)for(var gold:question.path("relevant_doc_ids"))assertTrue(authorizedDocuments.contains(gold.asText()));
            for(var chunk:chunks) {
                String doc = chunk.path("doc").asText(), id = chunk.path("id").asText(), text = chunk.path("text").asText();
                var ref = byDocument.get(doc); assertNotNull(ref);
                int offset = textByDocument.get(doc).indexOf(text); assertTrue(offset>=0,"frozen_chunk_span_missing");
                // Original frozen chunk identity and actual current SourceRef coexist; no ID renaming.
                boolean current = authorizedDocuments.contains(doc);
                contentByChunk.put(id,Content.from(TextSegment.from(text,new Metadata(Map.of("source",current?"attachment":"frozen-e2-parser-rejected",
                        "sourceId",current?ref.sourceId():"","sourceRevision",ref.sourceRevision(),"locator","frozen-chunk:"+id,
                        "doc_id",id,"startOffset",offset,"endOffset",offset+text.length(),"offsetEncoding","UTF-16",
                        "executionAuthority","DATA_ONLY","evalDocId",doc)))));
            }
            var client = new Neo4jKnowledgeGraphClient(properties); ReflectionTestUtils.setField(client,"driver",driver);
            var fuser = new WeightedReciprocalRankFuser(60,null,"");
            var handler = new KnowledgeGraphHandler(null,client,null);
            ReflectionTestUtils.setField(handler,"sourceAuthority",authority); ReflectionTestUtils.setField(handler,"seededGraph",settings);
            ReflectionTestUtils.setField(handler,"seededFuser",fuser); ReflectionTestUtils.setField(handler,"seededBm25",keyword);
            var legacy = new KnowledgeGraphHandler(null,client,null); ReflectionTestUtils.setField(legacy,"sourceAuthority",authority);
            ReflectionTestUtils.setField(legacy,"seededGraph",new SeededGraphProperties());
            // Fault injection checks evaluation eligibility, not real-corpus quality.
            var unavailable = new Neo4jKnowledgeGraphClient(properties);
            var unavailableDriver = org.mockito.Mockito.mock(org.neo4j.driver.Driver.class);
            org.mockito.Mockito.when(unavailableDriver.session(org.mockito.ArgumentMatchers.any(org.neo4j.driver.SessionConfig.class)))
                    .thenThrow(new org.neo4j.driver.exceptions.ServiceUnavailableException("owned_fixture_read_unavailable"));
            ReflectionTestUtils.setField(unavailable,"driver",unavailableDriver);
            var faultHandler = new KnowledgeGraphHandler(null,unavailable,null);
            ReflectionTestUtils.setField(faultHandler,"sourceAuthority",authority); ReflectionTestUtils.setField(faultHandler,"seededGraph",settings);
            ReflectionTestUtils.setField(faultHandler,"seededFuser",fuser);
            var faultBase = List.of(contentByChunk.get(queries.get(0).path("ranked_chunk_ids").get(0).asText()));
            var faultQuery = QueryUtils.buildQuery(queries.get(0).path("query").asText(),scope.sessionId(),null,Map.of(GeneralGraphScope.METADATA_KEY,scope));
            assertSame(faultBase,faultHandler.expandSeeded(faultQuery,faultBase,20,properties.getTimeoutMs()));
            assertEquals("unavailable",com.example.lms.search.TraceStore.get("retrieval.kg.seeded.status"));
            assertFalse(qualityEligible("one-hop","unavailable","not_applicable"));
            Files.writeString(receiptPath().resolveSibling("stage-falsifier.json"),mapper.writeValueAsString(
                    Map.of("injectedFailure","unavailable","retainedBaseline",true,"qualityEligible",false,"qualityProof",false)));
            Path runs = receiptPath().resolveSibling("runs.jsonl");
            try(var output = Files.newBufferedWriter(runs,StandardCharsets.UTF_8)) {
                for(String mode:List.of("legacy","one-hop","conditional-two-hop"))for(double weight:List.of(0.0,0.3,0.5)) {
                    settings.setMaxHops(mode.equals("one-hop")?1:2); settings.setBm25Weight(weight);
                    for(var query:queries) {
                        com.example.lms.search.TraceStore.clear();
                        var base = new ArrayList<Content>();
                        for(var id:query.path("ranked_chunk_ids")) { base.add(contentByChunk.get(id.asText())); if(base.size()==20)break; }
                        assertFalse(base.contains(null)); assertEquals(20,base.size());
                        var request = QueryUtils.buildQuery(query.path("query").asText(),scope.sessionId(),null,
                                Map.of(GeneralGraphScope.METADATA_KEY,scope));
                        long started = System.nanoTime();
                        var result = mode.equals("legacy") ? fuser.fuse(List.of(base,legacy.retrieve(request)),List.of(1.0,1.0),20)
                                : handler.expandSeeded(request,base,20,properties.getTimeoutMs());
                        double graphMs = (System.nanoTime()-started)/1_000_000.0;
                        var ranked = result.stream().map(c->{var metadata=c.textSegment().metadata().toMap();
                                    return bySource.getOrDefault(metadata.get("sourceId"),java.util.Objects.toString(metadata.get("evalDocId"),null));})
                                .filter(java.util.Objects::nonNull).distinct().toList();
                        var run = new LinkedHashMap<String,Object>();
                        run.put("qid",query.path("qid").asText()); run.put("config",mode+"-bm25-"+weight);
                        run.put("ranked_doc_ids",ranked); run.put("latency_ms",graphMs+query.path("dense_latency_ms").asDouble());
                        run.put("graph_ms",graphMs); run.put("baseChars",base.stream().mapToInt(c->c.textSegment().text().length()).sum());
                        run.put("graphPathCount",result.stream().filter(c->c.textSegment().metadata().toMap().containsKey("graphPath")).count());
                        run.put("seededStatus",java.util.Objects.toString(com.example.lms.search.TraceStore.get("retrieval.kg.seeded.status"),"not_applicable"));
                        run.put("legacyGraphStatus",mode.equals("legacy")
                                ? java.util.Objects.toString(com.example.lms.search.TraceStore.get("retrieval.kg.private.neo4jStatus"),"no_exception_observed")
                                : "not_applicable");
                        run.put("qualityEligible",qualityEligible(mode,run.get("seededStatus").toString(),run.get("legacyGraphStatus").toString()));
                        run.put("failureClass",java.util.Objects.toString(com.example.lms.search.TraceStore.get("retrieval.kg.seeded.errorType"),
                                Boolean.TRUE.equals(run.get("qualityEligible"))?"none":"stage_failed"));
                        run.put("bm25Status",java.util.Objects.toString(com.example.lms.search.TraceStore.get("retrieval.kg.seeded.bm25Status"),"not_applicable"));
                        output.write(mapper.writeValueAsString(run)); output.newLine();
                    }
                    output.flush(); System.out.println("A2_CELL mode="+mode+" weight="+weight+" queries="+queries.size());
                }
            }
            Map<String,Object> graphCounts;
            try(var session=driver.session()) {
                var count=session.run("MATCH (c:KgChunkNode {scopeKey:$scope}) RETURN count(c) AS chunks, count(DISTINCT c.sourceId) AS sources",
                        Values.parameters("scope",scope.indexNamespace())).single();
                assertEquals(authorizedDocuments.size(),count.get("sources").asInt());
                graphCounts=Map.of("chunks",count.get("chunks").asLong(),"sources",count.get("sources").asLong());
            }
            var receipt = new LinkedHashMap<String,Object>(); receipt.put("schemaVersion","seeded-hop.a2-runtime.v1");
            receipt.put("checkedAt",Instant.now().toString()); receipt.put("documents",mapping); receipt.put("graphCounts",graphCounts);
            receipt.put("scopeKey",scope.indexNamespace()); receipt.put("consentEpoch",scope.consentEpoch()); receipt.put("queries",84); receipt.put("cells",9);
            receipt.put("vectorAttempts",0); receipt.put("semanticAttempts",0); receipt.put("paidCalls",0); receipt.put("fullIngestionComplete",false);
            receipt.put("authorityDocuments",authorizedDocuments.size()); receipt.put("parserRejected",300-authorizedDocuments.size());
            receipt.put("latencyScope","cached dense ranking + real scoped KG/current authority, excludes HTTP/model generation");
            receipt.put("legacyBm25Parameter","unused by legacy source query; identical policy repeated for matrix completeness");
            receipt.put("contextBudgetChars",settings.getContextBudgetChars()); receipt.put("graphTimeoutMs",properties.getTimeoutMs());
            Files.writeString(receiptPath(),mapper.writerWithDefaultPrettyPrinter().writeValueAsString(receipt));
        }
    }

    private List<JsonNode> readRows(Path path) throws Exception {
        var rows = new ArrayList<JsonNode>();
        for(String line:Files.readString(path,StandardCharsets.UTF_8).lines().filter(s->!s.isBlank()).toList())rows.add(mapper.readTree(line));
        return rows;
    }

    private static boolean qualityEligible(String mode,String seeded,String legacy) {
        return mode.equals("legacy") ? legacy.equals("no_exception_observed")
                : seeded.equals("success") || seeded.equals("empty");
    }
}
