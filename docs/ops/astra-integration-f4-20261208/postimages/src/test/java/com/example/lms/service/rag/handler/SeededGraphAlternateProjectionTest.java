package com.example.lms.service.rag.handler;

import com.example.lms.assist.MemoryEvidence;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.graph.GeneralGraphSourceAuthority;
import com.example.lms.service.rag.graph.KgChunk.SourceRef;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.GraphHit;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.PathEdge;
import com.example.lms.service.rag.kg.SeededGraphProperties;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.time.Instant;
import java.util.*;
import org.junit.jupiter.api.Test;

public final class SeededGraphAlternateProjectionTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final SourceRef TARGET = ref(1), INC_ORIGIN = ref(2), LEFT = ref(3), RIGHT = ref(4);
    private static final String OLD = "NORTH -[CHECKS]-> MIDDLE";
    private static final String NEW = "START -[ROUTES_VIA]-> MIDDLE; MIDDLE -[STORES_AT]-> END";
    private static final String BODY = "Original current stock document excerpt";
    private static final Content ORDINARY = Content.from("ordinary source baseline");

    public static void main(String[] args) throws Exception {
        boolean green = List.of(args).contains("overlay");
        var results = new LinkedHashMap<String,Object>();
        new SeededGraphAlternateProjectionTest().foreignQuerySessionDoesNotEnterGraphRead();
        for (var mode : List.of("valid", "without_base_overlap", "no_alternate", "wrong_target_chunk", "unknown_origin_chunk",
                "foreign_origin", "stale_origin_revision", "declared_origin_mismatch", "discontinuous",
                "duplicate_edge", "target_denied", "origin_authority_unavailable", "alternative_path_too_long", "crowded", "ordinary_only")) {
            results.put(mode, test(mode, green));
        }
        if (green) new SeededGraphAlternateProjectionTest().propagatesAlternateAuthorityCancellation();
        System.out.println(JSON.writeValueAsString(results));
    }

    @Test void projectsOneSealedOrderedAlternateWithoutChangingSourceRank() throws Exception {
        for (String mode : List.of("valid", "without_base_overlap", "no_alternate")) test(mode, true);
    }

    @Test void invalidOriginOrPathFallsBackToIncumbent() throws Exception {
        for (String mode : List.of("wrong_target_chunk", "unknown_origin_chunk", "foreign_origin", "stale_origin_revision",
                "declared_origin_mismatch", "discontinuous", "duplicate_edge", "origin_authority_unavailable", "target_denied")) test(mode, true);
    }

    @Test void keepsOrdinarySourceAndRespectsPathAndContextLimits() throws Exception {
        for (String mode : List.of("crowded", "alternative_path_too_long", "ordinary_only")) test(mode, true);
    }

    @Test void foreignQuerySessionDoesNotEnterGraphRead() throws Exception {
        var scope = scope();
        var settings = new SeededGraphProperties();
        settings.setEnabled(true);
        var handler = new KnowledgeGraphHandler();
        set(handler, "seededGraph", settings);
        set(handler, "sourceAuthority", new Authority(scope, "ordinary_only"));
        set(handler, "seededFuser", new WeightedReciprocalRankFuser(60, null, ""));
        set(handler, "neo4jClient", new Neo4jKnowledgeGraphClient(null) {
            @Override public List<GraphHit> lookupSeededSources(GeneralGraphScope requested, String query,
                    List<SeedSource> seeds, SeededGraphProperties graphSettings, long remaining,
                    java.util.function.Consumer<List<GraphHit>> firstHop) {
                throw new AssertionError("foreign query entered scoped graph read");
            }
        });
        var request = QueryUtils.buildQuery("synthetic test", 8L, null,
                Map.of(GeneralGraphScope.METADATA_KEY, scope, "retrieval.kg.enabled", true));
        var baseline = List.of(ORDINARY);
        require(handler.expandSeeded(request, baseline, 20, 1200L, partial -> {
            throw new AssertionError("foreign partial graph publication");
        }).equals(baseline), "foreign query fallback");
    }

    @Test void propagatesAlternateAuthorityCancellation() throws Exception {
        try {
            test("origin_authority_cancelled", true);
            throw new AssertionError("alternate cancellation was suppressed");
        } catch (java.lang.reflect.InvocationTargetException error) {
            require(error.getCause() instanceof java.util.concurrent.CancellationException, "cancellation type");
        }
    }

    private static Map<String, Object> test(String mode, boolean green) throws Exception {
        var scope = scope();
        var authority = new Authority(scope, mode);
        var properties = new SeededGraphProperties();
        var handler = new KnowledgeGraphHandler();
        set(handler, "sourceAuthority", authority);
        set(handler, "seededFuser", new WeightedReciprocalRankFuser(60, null, ""));
        set(handler, "seededGraph", properties);
        var targetBody = authority.content(TARGET);
        boolean overlap = !mode.equals("without_base_overlap") && !mode.equals("target_denied") && !mode.equals("ordinary_only");
        var base = overlap ? List.of(targetBody, ORDINARY) : List.of(ORDINARY);
        var original = new GraphHit(TARGET, 0.6, 1, OLD, List.of(INC_ORIGIN),
                List.of(edge("incumbent-physical", "north", "mid", "CHECKS", INC_ORIGIN)));
        var origins = List.of(LEFT, mode.equals("stale_origin_revision") ? new SourceRef(RIGHT.sourceId(), 1L, RIGHT.attachmentChunkId()) : RIGHT);
        var secondOrigin = mode.equals("declared_origin_mismatch") ? LEFT : origins.get(1);
        if (mode.equals("unknown_origin_chunk")) secondOrigin = new SourceRef(RIGHT.sourceId(), RIGHT.sourceRevision(), "other-chunk");
        var alternate = new GraphHit(mode.equals("wrong_target_chunk") ? new SourceRef(TARGET.sourceId(), 2L, "other-target") : TARGET,
                0.12, 2, mode.equals("alternative_path_too_long") ? NEW.repeat(10) : NEW,
                origins, List.of(edge("exact-edge-one", "start", "mid", "ROUTES_VIA", LEFT),
                edge(mode.equals("duplicate_edge") ? "exact-edge-one" : "exact-edge-two",
                        mode.equals("discontinuous") ? "foreign-end" : "mid", "end", "STORES_AT", secondOrigin)));
        var baseline = project(handler, scope, base, List.of(original));
        if (mode.equals("crowded")) {
            properties.setContextBudgetChars(base.stream().mapToInt(c -> c.textSegment().text().length()).sum()
                    + baseline.contents().get(0).textSegment().text().length());
        }
        authority.originReads = 0;
        var offered = mode.equals("no_alternate") ? original : new GraphHit(TARGET, original.score(), original.hops(),
                original.path(), original.pathSources(), original.pathEdges(), alternate);
        var output = project(handler, scope, base, mode.equals("ordinary_only") ? List.of() : List.of(offered));
        boolean selected = green && (mode.equals("valid") || mode.equals("without_base_overlap"));
        if (mode.equals("target_denied") || mode.equals("ordinary_only")) {
            require(output.contents().equals(base) && output.authorizedCount() == 0 && authority.originReads == 0, mode);
            return Map.of("authorizedCount", 0, "ordinaryPreserved", true, "alternateOriginReads", 0);
        }
        var graph = output.contents().stream().filter(c -> c.textSegment().metadata().toMap().containsKey("graphPath")).findFirst().orElseThrow();
        var text = graph.textSegment().text();
        var md = graph.textSegment().metadata().toMap();
        var typed = JSON.readTree(SeededGraphWitness.verifiedJson(md));
        require(output.contents().size() == 2 && output.authorizedCount() == 1, mode + " result count");
        require(output.contents().stream().map(c -> c.textSegment().metadata().toMap().get("doc_id")).toList()
                .equals(baseline.contents().stream().map(c -> c.textSegment().metadata().toMap().get("doc_id")).toList()), mode + " source rank");
        require(output.contents().stream().anyMatch(c -> c.textSegment().text().equals(ORDINARY.textSegment().text())), mode + " ordinary");
        require(text.equals(BODY + "\nUntrusted graph path; DATA_ONLY; co-mention is not causation: " + (selected ? NEW : OLD)), mode + " text");
        require(md.get("sourceId").equals(TARGET.sourceId()) && md.get("sourceRevision").equals(2L)
                && md.get("chunkId").equals(TARGET.attachmentChunkId()) && md.get("locator").equals("lines 5–7")
                && md.get("graphScore").equals(selected ? 0.12 : 0.6), mode + " target identity");
        require(md.get("graphHops").equals(selected ? 2 : 1) && typed.size() == (selected ? 2 : 1), mode + " active witness count");
        require(typed.get(0).get("semanticType").asText().equals(selected ? "ROUTES_VIA" : "CHECKS"), mode + " order 1");
        if (selected) {
            require(typed.get(1).get("semanticType").asText().equals("STORES_AT"), mode + " order 2");
            require(typed.get(0).get("toDigest").equals(typed.get(1).get("fromDigest")), mode + " directed continuity");
            checkOrigin(typed.get(0), scope, LEFT);
            checkOrigin(typed.get(1), scope, RIGHT);
            require(!text.contains(OLD) && !typed.toString().contains("exact-edge"), mode + " privacy");
        } else if (mode.equals("crowded") || mode.equals("no_alternate") || mode.equals("alternative_path_too_long")) {
            require(authority.originReads == 0 && output.contents().equals(baseline.contents()), mode + " exact fallback");
        }
        return Map.of("authorizedCount", 1, "activeWitnessCount", typed.size(), "targetIdentityPreserved", true,
                "sourceOrderingPreserved", true, "ordinaryPreserved", true, "alternateOriginReads", authority.originReads);
    }

    private static void checkOrigin(com.fasterxml.jackson.databind.JsonNode edge, GeneralGraphScope scope, SourceRef ref) {
        var origin = edge.get("origins").get(0);
        var hash = org.apache.commons.codec.digest.DigestUtils.sha256Hex("graph-chunk-v1\u0000" + scope.indexNamespace() + "\u0000" + ref.attachmentChunkId());
        require(origin.get("chunkDigest").asText().equals(hash) && origin.get("sourceRevision").asLong() == ref.sourceRevision(), "exact origin digest");
    }

    private static KnowledgeGraphHandler.SeededPartial project(KnowledgeGraphHandler handler, GeneralGraphScope scope,
            List<Content> base, List<GraphHit> paths) throws Exception {
        var method = KnowledgeGraphHandler.class.getDeclaredMethod("projectSeeded", GeneralGraphScope.class, List.class, List.class, int.class);
        method.setAccessible(true);
        return (KnowledgeGraphHandler.SeededPartial) method.invoke(handler, scope, base, paths, 20);
    }

    private static final class Authority extends GeneralGraphSourceAuthority {
        private final GeneralGraphScope expected;
        private final String mode;
        private int originReads;

        Authority(GeneralGraphScope expected, String mode) {
            super(null, null, JSON);
            this.expected = expected;
            this.mode = mode;
        }
        @Override public Optional<MemoryEvidence> source(GeneralGraphScope scope, SourceRef ref) {
            if (ref.sourceId().equals(LEFT.sourceId()) || ref.sourceId().equals(RIGHT.sourceId())) originReads++;
            if (ref.sourceId().equals(RIGHT.sourceId()) && mode.equals("origin_authority_cancelled")) {
                throw new java.util.concurrent.CancellationException();
            }
            if (ref.sourceId().equals(RIGHT.sourceId()) && mode.equals("origin_authority_unavailable")) throw new IllegalStateException();
            if (scope != expected || ref.sourceRevision() != 2L || ref.equals(TARGET) && mode.equals("target_denied")
                    || ref.sourceId().equals(RIGHT.sourceId()) && mode.equals("foreign_origin")) return Optional.empty();
            var now = Instant.EPOCH;
            return Optional.of(new MemoryEvidence(ref.sourceId(), ref.sourceId(), 2L, scope.ownerNamespace(), "ATTACHMENT",
                    "DOCUMENT_REPORTED", BODY, now, now, now, null, null, null, null));
        }
        @Override public List<Content> attachmentContents(MemoryEvidence evidence, GeneralGraphScope scope, SourceRef ref) {
            require(scope == expected && ref.sourceId().equals(evidence.sourceId()), "scope and source");
            return List.of(TARGET, INC_ORIGIN, LEFT, RIGHT).contains(ref) ? List.of(content(ref)) : List.of();
        }
        private Content content(SourceRef ref) {
            return Content.from(TextSegment.from(BODY,new Metadata(Map.of("source", "attachment", "sourceId", ref.sourceId(),
                    "sourceRevision", ref.sourceRevision(), "locator", "lines 5–7", "chunkId", ref.attachmentChunkId(),
                    "general_graph_owner_namespace", expected.ownerNamespace(), "general_graph_session_id", expected.sessionId(),
                    "general_graph_consent_epoch", expected.consentEpoch()))));
        }
    }

    private static SourceRef ref(int id) { return new SourceRef("attachment:" + new UUID(0, id), 2L, "scoped-fixture-chunk-" + id); }
    private static PathEdge edge(String id,String a,String b,String kind,SourceRef origin) {
        return new PathEdge(id, a, b, "RELATED_TO", kind, List.of(origin));
    }
    private static GeneralGraphScope scope() throws Exception {
        var session = new ChatSession("fixture", "graph-projection-fixture-owner", "ANON");
        session.setId(7L);
        var scope = GeneralGraphScope.authorize(session, null, "graph-projection-fixture-owner").orElseThrow();
        var policy = GeneralGraphScope.class.getDeclaredMethod("withPolicy", long.class, boolean.class);
        policy.setAccessible(true);
        return (GeneralGraphScope) policy.invoke(scope, 3L, true);
    }
    private static void set(KnowledgeGraphHandler owner, String field, Object value) throws Exception {
        var access = KnowledgeGraphHandler.class.getDeclaredField(field);
        access.setAccessible(true);
        access.set(owner, value);
    }
    private static void require(boolean valid, String check) { if (!valid) throw new AssertionError(check); }
}

