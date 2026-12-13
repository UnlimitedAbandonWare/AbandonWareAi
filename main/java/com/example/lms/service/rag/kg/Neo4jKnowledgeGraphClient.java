package com.example.lms.service.rag.kg;

import com.example.lms.search.TraceStore;
import jakarta.annotation.PreDestroy;
import org.neo4j.driver.AuthTokens;
import org.neo4j.driver.Config;
import org.neo4j.driver.Driver;
import org.neo4j.driver.GraphDatabase;
import org.neo4j.driver.Record;
import org.neo4j.driver.Session;
import org.neo4j.driver.SessionConfig;
import org.neo4j.driver.Values;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Instant;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CancellationException;
import java.util.concurrent.TimeUnit;
import java.util.function.Function;
import java.util.regex.Pattern;

public class Neo4jKnowledgeGraphClient {

    private static final Logger log = LoggerFactory.getLogger(Neo4jKnowledgeGraphClient.class);
    private static final String NEO4J_QUERY_FAILED = "neo4j_query_failed";
    private static final String NEO4J_UPSERT_FAILED = "neo4j_upsert_failed";
    private static final String NEO4J_RECOMMEND_FAILED = "neo4j_recommend_failed";
    static final String LOOKUP_RELATION_QUERY = """
            MATCH (e:KgEntity {domain: $domain})-[r:KG_REL|RELATED_TO]->(target:KgEntity {domain: $domain})
            WHERE (toLower(e.name) IN $entities
              OR ($query <> '' AND size(e.name) >= 3 AND $query CONTAINS toLower(e.name)))
              AND e.scopeKey = 'PUBLIC' AND target.scopeKey = 'PUBLIC'
              AND r.source = 'graphdb_manual_learning' AND r.scopeKey = 'PUBLIC'
            RETURN e.name AS entity,
                   coalesce(e.type, '') AS entityType,
                   coalesce(e.confidence, 1.0) AS entityConfidence,
                   e.lastAccessedAt AS lastAccessedAt,
                   coalesce(r.kind, 'RELATIONSHIP_ASSOCIATED_WITH') AS kind,
                   coalesce(r.confidence, 1.0) AS relationshipConfidence,
                   coalesce(r.source, 'neo4j') AS relationshipSource,
                   target.name AS target
            LIMIT $limit
            """;

    private final Neo4jKnowledgeGraphProperties properties;
    private volatile Driver driver;

    static final String PRIVATE_SOURCE_QUERY = """
            CALL {
                MATCH (recent:KgChunkNode {scopeKey: $scopeKey})
                WITH recent ORDER BY toInteger(split(recent.sourceId, ':')[1]) DESC LIMIT 4
                RETURN recent AS selected, 2 AS priority
                UNION ALL
                MATCH (c:KgChunkNode {scopeKey: $scopeKey})-[:CONTAINS_ENTITY]->
                      (e:KgEntity {scopeKey: $scopeKey})
                WHERE $query CONTAINS toLower(e.name)
                WITH c, e LIMIT 16
                OPTIONAL MATCH (e)-[:RELATED_TO {scopeKey: $scopeKey}]-
                      (neighbor:KgEntity {scopeKey: $scopeKey})<-[:CONTAINS_ENTITY]-
                      (related:KgChunkNode {scopeKey: $scopeKey})
                WITH c, related LIMIT 32
                WITH collect(DISTINCT c) AS direct, collect(DISTINCT related) AS relatedChunks
                UNWIND direct + relatedChunks AS selected
                RETURN selected, CASE WHEN selected IN direct THEN 0 ELSE 1 END AS priority
            }
            WITH selected, priority ORDER BY priority, selected.chunkId
            WITH selected.sourceId AS sourceId, selected.sourceRevision AS sourceRevision,
                 head(collect({chunkId:selected.chunkId, priority:priority})) AS best
            RETURN sourceId, sourceRevision, best.chunkId AS chunkId
            ORDER BY best.priority, sourceRevision DESC, sourceId
            LIMIT $limit
            """;

    public List<com.example.lms.service.rag.graph.KgChunk.SourceRef> lookupSources(
            com.example.lms.service.rag.graph.GeneralGraphScope scope, String query, int limit) {
        if (scope == null || !scope.memoryEnabled() || disabledReason() != null || query == null || query.isBlank())
            return List.of();
        try (Session session = openSession()) {
            return session.executeRead(tx -> tx.run(PRIVATE_SOURCE_QUERY, Values.parameters(
                    "scopeKey", scope.indexNamespace(), "query", query.toLowerCase(Locale.ROOT),
                    "limit", Math.max(1, Math.min(limit, 20)))).list(row ->
                    new com.example.lms.service.rag.graph.KgChunk.SourceRef(
                            row.get("sourceId").asString(""), row.get("sourceRevision").asLong(0),
                            row.get("chunkId").asString(""))));
        } catch (Exception unavailable) {
            TraceStore.put("retrieval.kg.private.neo4jStatus", "unavailable");
            return List.of();
        }
    }

    public Neo4jKnowledgeGraphClient(Neo4jKnowledgeGraphProperties properties) {
        this.properties = properties;
    }

    public static final String ENTITY_FULLTEXT_INDEX = "kg_entity_seed_names";
    public record SeedSource(com.example.lms.service.rag.graph.KgChunk.SourceRef source, double score) {}
    public record GraphHit(com.example.lms.service.rag.graph.KgChunk.SourceRef source, double score,
                           int hops, String path, List<com.example.lms.service.rag.graph.KgChunk.SourceRef> pathSources,
                           List<PathEdge> pathEdges, GraphHit alternative) {
        public GraphHit(com.example.lms.service.rag.graph.KgChunk.SourceRef source, double score, int hops,
                String path, List<com.example.lms.service.rag.graph.KgChunk.SourceRef> pathSources,
                List<PathEdge> pathEdges) {
            this(source, score, hops, path, pathSources, pathEdges, null);
        }
        public GraphHit(com.example.lms.service.rag.graph.KgChunk.SourceRef source, double score, int hops,
                String path, List<com.example.lms.service.rag.graph.KgChunk.SourceRef> pathSources) {
            this(source, score, hops, path, pathSources, List.of());
        }
    }

    /** Storage identities and origin attachment chunks confined to seeded retrieval and authority checks. */
    public record PathEdge(String elementId, String startId, String endId, String storeType, String semanticType,
            List<com.example.lms.service.rag.graph.KgChunk.SourceRef> origins) {}

    static final String SEED_ENTITY_QUERY = """
            UNWIND $seeds AS seed
            MATCH (c:KgChunkNode {scopeKey:$scopeKey, sourceId:seed.sourceId, sourceRevision:seed.revision})
                  -[:CONTAINS_ENTITY]->(e:KgEntity {scopeKey:$scopeKey})
            WITH e, max(seed.score) AS score
            RETURN elementId(e) AS entityId, e.name AS name, score ORDER BY score DESC, entityId LIMIT $limit
            """;
    static final String FULLTEXT_ENTITY_QUERY = """
            CALL db.index.fulltext.queryNodes($index, $query) YIELD node, score
            WHERE node.scopeKey = $scopeKey AND score >= $minScore
            RETURN elementId(node) AS entityId, node.name AS name, score ORDER BY score DESC, entityId LIMIT $limit
            """;
    // Two fixed, bounded steps prune hubs BEFORE expanding the next adjacency list.
    // A final LIMIT alone on a variable-length path would not bound hub enumeration.
    static final String SEEDED_HOP_QUERY = """
            CALL {
                WITH $relationEndpoints AS endpoints
                WITH endpoints WHERE $relationQuery AND $maxHops = 2 AND size(endpoints) = 2
                MATCH (start:KgEntity {scopeKey:$scopeKey})
                WHERE elementId(start) = endpoints[0]
                  AND COUNT { (start)-[:RELATED_TO {scopeKey:$scopeKey}]-() } <= $degree
                MATCH (start)-[first:RELATED_TO {scopeKey:$scopeKey}]->(middle:KgEntity {scopeKey:$scopeKey})
                WHERE middle <> start AND COUNT { (middle)-[:RELATED_TO {scopeKey:$scopeKey}]-() } <= $degree
                MATCH (middle)-[second:RELATED_TO {scopeKey:$scopeKey}]->(end:KgEntity {scopeKey:$scopeKey})
                WHERE elementId(end) = endpoints[1] AND end <> middle AND end <> start AND first <> second
                  AND COUNT { (end)-[:RELATED_TO {scopeKey:$scopeKey}]-() } <= $degree
                WITH DISTINCT [first, second] AS route LIMIT 2
                RETURN collect(route) AS orderedRoutes
            }
            UNWIND $entities AS seed
            MATCH (e:KgEntity {scopeKey:$scopeKey}) WHERE elementId(e) = seed.entityId
              AND COUNT { (e)-[:RELATED_TO {scopeKey:$scopeKey}]-() } <= $degree
            CALL {
                WITH e, seed
                MATCH (e)-[r:RELATED_TO {scopeKey:$scopeKey}]-(target:KgEntity {scopeKey:$scopeKey})
                WHERE target <> e AND COUNT { (target)-[:RELATED_TO {scopeKey:$scopeKey}]-() } <= $degree
                WITH seed, target, r
                ORDER BY coalesce(r.confidence,1.0) DESC, elementId(r) LIMIT $paths
                RETURN target, seed.score * $decay * coalesce(r.confidence,1.0) AS score, 1 AS hops,
                       [startNode(r).name + ' -[' + coalesce(r.kind,'RELATED_TO') + ']-> ' + endNode(r).name] AS path,
                       [r] AS pathRelationships
                UNION ALL
                WITH e, seed
                WITH e, seed WHERE $maxHops = 2
                MATCH (e)-[r1:RELATED_TO {scopeKey:$scopeKey}]-(middle:KgEntity {scopeKey:$scopeKey})
                WHERE middle <> e AND COUNT { (middle)-[:RELATED_TO {scopeKey:$scopeKey}]-() } <= $degree
                WITH e, seed, middle, r1
                ORDER BY coalesce(r1.confidence,1.0) DESC, elementId(r1) LIMIT $paths
                MATCH (middle)-[r2:RELATED_TO {scopeKey:$scopeKey}]-(target:KgEntity {scopeKey:$scopeKey})
                WHERE target <> e AND target <> middle AND r1 <> r2
                  AND COUNT { (target)-[:RELATED_TO {scopeKey:$scopeKey}]-() } <= $degree
                WITH seed, target, r1, r2
                ORDER BY coalesce(r1.confidence,1.0) * coalesce(r2.confidence,1.0) DESC,
                         elementId(r1), elementId(r2) LIMIT $paths
                RETURN target, seed.score * $decay * $decay * coalesce(r1.confidence,1.0) * coalesce(r2.confidence,1.0) AS score,
                       2 AS hops,
                       [startNode(r1).name + ' -[' + coalesce(r1.kind,'RELATED_TO') + ']-> ' + endNode(r1).name,
                        startNode(r2).name + ' -[' + coalesce(r2.kind,'RELATED_TO') + ']-> ' + endNode(r2).name] AS path,
                       [r1, r2] AS pathRelationships
            }
            CALL {
                WITH target
                MATCH (c:KgChunkNode {scopeKey:$scopeKey})-[:CONTAINS_ENTITY]->(target)
                RETURN c ORDER BY c.sourceRevision DESC, c.sourceId LIMIT $limit
            }
            WITH c, score, hops, path, pathRelationships, orderedRoutes, last(pathRelationships) AS originEdge
            WITH c, score, hops, path, pathRelationships, orderedRoutes,
                 coalesce(originEdge.originWitnessComplete
                 AND NOT coalesce(originEdge.originChunksOverflow,false)
                 AND originEdge.scopeKey = c.scopeKey AND originEdge.sourceId = c.sourceId
                 AND originEdge.sourceRevision = c.sourceRevision AND c.sourceRevision > 0
                 AND c.chunkId <> '' AND c.chunkId IN originEdge.originChunkIds, false) AS matchesPathOrigin
            ORDER BY score DESC, hops, c.sourceId, c.chunkId

            WITH c.sourceId AS sourceId, c.sourceRevision AS sourceRevision, orderedRoutes,
                      collect({score:score,hops:hops,path:path,edges:pathRelationships,chunkId:c.chunkId,
                          matchesPathOrigin:matchesPathOrigin}) AS candidates
            WITH sourceId, sourceRevision, candidates, orderedRoutes, head(candidates) AS incumbent
            WITH sourceId, sourceRevision, candidates, orderedRoutes,
                 CASE WHEN incumbent.matchesPathOrigin THEN incumbent
                      ELSE coalesce(head([candidate IN candidates WHERE candidate.matchesPathOrigin
                             AND candidate.score=incumbent.score AND candidate.hops=incumbent.hops
                             AND candidate.chunkId=incumbent.chunkId]), incumbent) END AS best
            WITH sourceId, sourceRevision, best,
                 CASE WHEN size(orderedRoutes) = 1 THEN
                   head([candidate IN candidates WHERE candidate.hops = 2
                     AND candidate.chunkId = best.chunkId AND candidate.chunkId <> ''
                     AND candidate.edges = head(orderedRoutes) AND candidate.edges <> best.edges
                     AND all(edge IN candidate.edges WHERE edge.scopeKey = $scopeKey
                       AND edge.sourceId <> '' AND edge.sourceRevision > 0
                       AND coalesce(edge.originWitnessComplete,false)
                       AND NOT coalesce(edge.originChunksOverflow,false)
                       AND size(coalesce(edge.originChunkIds,[])) >= 1
                       AND size(coalesce(edge.originChunkIds,[])) <= 4
                       AND all(chunk IN edge.originChunkIds WHERE chunk <> '' AND size(chunk) <= 128))
                     AND size(reduce(text = '', part IN candidate.path | text + '; ' + part)) <= 402])
                 END AS alternate
            RETURN sourceId, sourceRevision, best.score AS score, best.hops AS hops,
                   best.path AS path, best.chunkId AS chunkId,
                   [r IN best.edges | {edgeId:elementId(r), fromId:elementId(startNode(r)), toId:elementId(endNode(r)),
                     storeType:type(r), semanticType:r.kind, sourceId:r.sourceId, revision:r.sourceRevision,
                     originChunks:CASE WHEN NOT coalesce(r.originWitnessComplete,false)
                                            OR coalesce(r.originChunksOverflow,false) THEN []
                                      ELSE coalesce(r.originChunkIds,[]) END}] AS pathEdges,
                   CASE WHEN alternate IS NULL THEN null ELSE {score:alternate.score, hops:alternate.hops,
                     path:alternate.path, pathEdges:[r IN alternate.edges | {edgeId:elementId(r),
                       fromId:elementId(startNode(r)), toId:elementId(endNode(r)), storeType:type(r),
                       semanticType:r.kind, sourceId:r.sourceId, revision:r.sourceRevision,
                       originChunks:r.originChunkIds}]} END AS alternative
            ORDER BY score DESC, hops, sourceId LIMIT $limit
            """;

    public List<GraphHit> lookupSeededSources(com.example.lms.service.rag.graph.GeneralGraphScope scope,
            String query, List<SeedSource> seeds, SeededGraphProperties settings) {
        var budget = com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        return lookupSeededSources(scope,query,seeds,settings,budget == null ? Long.MAX_VALUE : budget.remainingMillis());
    }

    public List<GraphHit> lookupSeededSources(com.example.lms.service.rag.graph.GeneralGraphScope scope,
            String query, List<SeedSource> seeds, SeededGraphProperties settings, long remainingMillis) {
        return lookupSeededSources(scope, query, seeds, settings, remainingMillis, hits -> {});
    }

    public List<GraphHit> lookupSeededSources(com.example.lms.service.rag.graph.GeneralGraphScope scope,
            String query, List<SeedSource> seeds, SeededGraphProperties settings, long remainingMillis,
            java.util.function.Consumer<List<GraphHit>> completedFirstHop) {
        if (scope == null || !scope.memoryEnabled() || settings == null) {
            TraceStore.put("retrieval.kg.seeded.status", "skipped_by_policy");
            return List.of();
        }
        if (disabledReason() != null) {
            TraceStore.put("retrieval.kg.seeded.status", "unavailable");
            return List.of();
        }
        TraceStore.put("retrieval.kg.seeded.status", "empty");
        if (remainingMillis <= 0) {
            TraceStore.put("retrieval.kg.seeded.status","deadline_exhausted"); return List.of();
        }
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(Math.min(remainingMillis,Math.max(1,properties.getTimeoutMs())));
        var entities = new LinkedHashMap<String, Double>();
        var names = new LinkedHashMap<String, String>();
        List<GraphHit> firstHop = List.of();
        try (Session session = openSession()) {
            var parameters = new LinkedHashMap<String,Object>();
            parameters.put("scopeKey", scope.indexNamespace());
            parameters.put("limit", settings.getSeedLimit());
            parameters.put("seeds", seeds == null ? List.of() : seeds.stream()
                    .filter(s -> s != null && s.source() != null && Double.isFinite(s.score()) && s.score() > 0)
                    .limit(settings.getSeedLimit()).map(s -> Map.of("sourceId",s.source().sourceId(),
                            "revision",s.source().sourceRevision(),"score",s.score())).toList());
            seededRead(session,deadline,tx -> tx.run(SEED_ENTITY_QUERY, parameters).list(row -> {
                String id = row.get("entityId").asString();
                names.put(id, row.get("name").asString(""));
                entities.merge(id,row.get("score").asDouble(),Math::max); return 0;
            }));
            String lexical = fulltextTerms(query);
            if (!lexical.isEmpty()) {
                try {
                    var lexicalParameters = new LinkedHashMap<>(parameters);
                    lexicalParameters.put("index", ENTITY_FULLTEXT_INDEX); lexicalParameters.put("query", lexical);
                    lexicalParameters.put("minScore", settings.getMinEntityScore());
                    var rows = seededRead(session,deadline,tx -> tx.run(FULLTEXT_ENTITY_QUERY, lexicalParameters).list());
                    for (int rank=0; rank<rows.size(); rank++) {
                        var row = rows.get(rank);
                        String id = row.get("entityId").asString();
                        names.put(id, row.get("name").asString(""));
                        entities.merge(id,1.0/(61+rank),Math::max);
                    }
                    TraceStore.put("retrieval.kg.seeded.fulltextStatus", "success");
                } catch (CancellationException cancelled) { throw cancelled; }
                catch (java.util.concurrent.TimeoutException exhausted) { throw exhausted; }
                catch (Exception missingIndex) {
                    TraceStore.put("retrieval.kg.seeded.fulltextStatus", "unavailable");
                }
            }
            if (entities.isEmpty()) return List.of();
            var activeSeeds = entities.entrySet().stream().sorted(Map.Entry.<String,Double>comparingByValue().reversed())
                    .limit(settings.getSeedLimit()).map(e -> Map.of("entityId",e.getKey(),"score",e.getValue())).toList();
            parameters.put("entities", activeSeeds);
            parameters.put("degree",settings.getMaxDegree()); parameters.put("paths",settings.getPathLimit());
            parameters.put("limit",settings.getResultLimit()); parameters.put("decay",settings.getHopDecay());
            parameters.put("maxHops",1);
            parameters.put("relationQuery", false);
            parameters.put("relationEndpoints", List.of());
            firstHop = readHops(session, parameters, deadline);
            List<GraphHit> hits = firstHop;
            boolean relationQuery = query != null && query.toLowerCase(Locale.ROOT)
                    .matches(".*(관계|연결|의존|사이|relationship|related|connect|between|depend).*");
            if (settings.getMaxHops() == 2 && (firstHop.size() < settings.getMinOneHopResults() || relationQuery)) {
                if (!firstHop.isEmpty()) completedFirstHop.accept(List.copyOf(firstHop));
                parameters.put("maxHops", 2);
                parameters.put("relationQuery", relationQuery);
                if (relationQuery) {
                    var activeIds = activeSeeds.stream().map(seed -> (String) seed.get("entityId"))
                            .collect(java.util.stream.Collectors.toSet());
                    parameters.put("relationEndpoints", orderedEndpointIds(query, names, activeIds));
                }
                var expanded = readHops(session, parameters, deadline);
                if (!expanded.isEmpty()) hits = expanded;
                TraceStore.put("retrieval.kg.seeded.twoHopStatus", expanded.isEmpty() ? "empty" : "success");
            } else {
                TraceStore.put("retrieval.kg.seeded.twoHopStatus", "skipped_by_policy");
            }
            TraceStore.put("retrieval.kg.seeded.status",hits.isEmpty()?"empty":"success");
            TraceStore.put("retrieval.kg.seeded.returnedCount",hits.size());
            return hits;
        } catch (CancellationException cancelled) { throw cancelled; }
        catch (java.util.concurrent.TimeoutException exhausted) {
            return preserveFirstHop(firstHop, "deadline_exhausted");
        } catch (Exception unavailable) {
            TraceStore.put("retrieval.kg.seeded.failureClass",failureClass(unavailable));
            return preserveFirstHop(firstHop, "unavailable");
        }
    }

    private static List<GraphHit> preserveFirstHop(List<GraphHit> firstHop, String failure) {
        TraceStore.put("retrieval.kg.seeded.status", firstHop.isEmpty() ? failure : "partial_" + failure);
        TraceStore.put("retrieval.kg.seeded.returnedCount", firstHop.size());
        return firstHop;
    }

    /** Explicit read transaction: no managed retries may extend this optional stage's deadline. */
    private static <T> T seededRead(Session session, long deadline,
            java.util.function.Function<org.neo4j.driver.Transaction,T> read) throws java.util.concurrent.TimeoutException {
        if (Thread.currentThread().isInterrupted()) throw new CancellationException("seeded_graph_interrupted");
        long remaining = TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime());
        if (remaining <= 0) throw new java.util.concurrent.TimeoutException("seeded_graph_deadline");
        var config = org.neo4j.driver.TransactionConfig.builder()
                .withTimeout(java.time.Duration.ofMillis(remaining)).build();
        try (var tx = session.beginTransaction(config)) { return read.apply(tx); }
    }

    private List<GraphHit> readHops(Session session, Map<String,Object> parameters, long deadline) throws java.util.concurrent.TimeoutException {
        return seededRead(session,deadline,tx -> tx.run(SEEDED_HOP_QUERY,parameters).list(row -> {
            var source = new com.example.lms.service.rag.graph.KgChunk.SourceRef(row.get("sourceId").asString(""),
                    row.get("sourceRevision").asLong(0), row.get("chunkId").asString(""));
            var alternateRow = row.get("alternative");
            GraphHit alternative = alternateRow.isNull() ? null : graphHit(source, alternateRow::get, null);
            return graphHit(source, row::get, alternative);
        }));
    }

    private static GraphHit graphHit(com.example.lms.service.rag.graph.KgChunk.SourceRef source,
            Function<String, org.neo4j.driver.Value> field, GraphHit alternative) {
        var refs = field.apply("pathEdges").asList(v -> new com.example.lms.service.rag.graph.KgChunk.SourceRef(
                v.get("sourceId").asString(""), v.get("revision").asLong(0)));
        var edges = field.apply("pathEdges").asList(v -> {
            String sourceId = v.get("sourceId").asString("");
            long revision = v.get("revision").asLong(0);
            var chunks = v.get("originChunks").asList(chunk -> chunk.asString(""));
            var origins = chunks.size() > 4 ? List.<com.example.lms.service.rag.graph.KgChunk.SourceRef>of()
                    : chunks.stream().filter(id -> !id.isBlank() && id.length() <= 128).distinct().sorted()
                            .map(id -> new com.example.lms.service.rag.graph.KgChunk.SourceRef(sourceId, revision, id))
                            .toList();
            if (origins.size() != chunks.size()) origins = List.of();
            return new PathEdge(v.get("edgeId").asString(""), v.get("fromId").asString(""),
                    v.get("toId").asString(""), v.get("storeType").asString(""),
                    v.get("semanticType").asString(""), origins);
        });
        String path = String.join("; ",field.apply("path").asList(v -> v.asString(""))).replaceAll("[\\r\\n\\p{Cntrl}]"," ");
        return new GraphHit(source, field.apply("score").asDouble(0), field.apply("hops").asInt(1),
                path.substring(0,Math.min(path.length(),400)),refs,path.length() <= 400 ? edges : List.of(), alternative);
    }

    private static String fulltextTerms(String query) {
        if (query == null) return "";
        var tokens = java.util.regex.Pattern.compile("[\\p{L}\\p{Nd}]{2,40}").matcher(query);
        var terms = new LinkedHashSet<String>();
        while (tokens.find() && terms.size()<16) terms.add("\""+tokens.group().toLowerCase(Locale.ROOT)+"\"");
        return String.join(" OR ",terms);
    }

    /** Bind only two explicitly mentioned, unambiguous active vertices in mention order. */
    static List<String> orderedEndpointIds(String query, Map<String, String> names, Set<String> activeIds) {
        String text = normalizedEndpointText(query);
        var matches = new java.util.TreeMap<Integer, String>();
        for (var entry : names.entrySet()) {
            String name = normalizedEndpointText(entry.getValue());
            if (name.length() < 2 || name.length() > 120) continue;
            var matcher = Pattern.compile("(?<![\\p{L}\\p{N}_-])" + Pattern.quote(name)
                    + "(?![\\p{L}\\p{N}_-])").matcher(text);
            if (!matcher.find()) continue;
            if (matches.putIfAbsent(matcher.start(), entry.getKey()) != null || matches.size() > 2) return List.of();
        }
        return matches.size() == 2 && activeIds.containsAll(matches.values())
                ? List.copyOf(matches.values()) : List.of();
    }

    private static String normalizedEndpointText(String text) {
        return text == null ? "" : Normalizer.normalize(text, Normalizer.Form.NFC)
                .toLowerCase(Locale.ROOT).strip().replaceAll("(?U)\\s+", " ");
    }

    public boolean isConfiguredEnabled() {
        return properties != null && properties.isEnabled();
    }

    public boolean hasPassword() {
        return properties != null && properties.hasPassword();
    }

    public String endpointHost() {
        return properties == null ? "" : properties.endpointHost();
    }

    public String disabledReason() {
        return properties == null ? Neo4jKnowledgeGraphProperties.REASON_MISSING_PROPERTIES : properties.disabledReason();
    }

    public List<Neo4jKgEntry> lookup(String domain, Set<String> entities, int limit) {
        return lookup(domain, entities, "", limit);
    }

    /** Discover mentions in the published manual graph when the JPA catalogue has no match. */
    public List<Neo4jKgEntry> lookupMentioned(String domain, String query, int limit) {
        String normalized = query == null ? "" : query.trim().toLowerCase(Locale.ROOT);
        if (normalized.length() > 2048) normalized = normalized.substring(0, 2048);
        return lookup(domain, Set.of(), normalized, limit);
    }

    private List<Neo4jKgEntry> lookup(String domain, Set<String> entities, String query, int limit) {
        TraceStore.put("retrieval.kg.neo4j.failed", false);
        TraceStore.put("retrieval.kg.neo4j.failureClass", null);
        TraceStore.put("retrieval.kg.neo4j.fallback", null);
        String disabledReason = disabledReason();
        if (disabledReason != null || domain == null || domain.isBlank()
                || ((entities == null || entities.isEmpty()) && query.isBlank())) {
            return List.of();
        }
        try (Session session = openSession()) {
            List<String> entityKeys = (entities == null ? Set.<String>of() : entities).stream()
                    .filter(e -> e != null && !e.isBlank())
                    .map(e -> e.trim().toLowerCase(Locale.ROOT))
                    .distinct()
                    .toList();
            if (entityKeys.isEmpty() && query.isBlank()) {
                return List.of();
            }
            int entityLimit = Math.max(1, Math.min(limit, 100));
            int rowLimit = Math.max(entityLimit * 8, entityLimit);
            return session.executeRead(tx -> {
                var result = tx.run(LOOKUP_RELATION_QUERY,
                        Values.parameters(
                                "domain", domain,
                                "entities", entityKeys,
                                "query", query,
                                "limit", rowLimit));
                Map<String, MutableEntry> grouped = new LinkedHashMap<>();
                while (result.hasNext()) {
                    Record record = result.next();
                    addRecord(grouped, record);
                }
                return grouped.values().stream()
                        .limit(entityLimit)
                        .map(MutableEntry::toEntry)
                        .toList();
            });
        } catch (Exception ex) {
            String failureClass = failureClass(ex);
            log.warn("[AWX2AF2][search][neo4j] provider=neo4j enabled={} endpointHost={} disabledReason={} failureClass={}",
                    isConfiguredEnabled(), endpointHost(), NEO4J_QUERY_FAILED, failureClass);
            TraceStore.put("retrieval.kg.neo4j.failed", true);
            TraceStore.put("retrieval.kg.neo4j.failureClass", failureClass);
            TraceStore.put("retrieval.kg.neo4j.fallback", "empty_list");
            return List.of();
        }
    }

    public void upsertFailurePattern(
            String patternId,
            String dominantFailure,
            String hotspot,
            String restoreAction,
            double confidence,
            double riskScore,
            int matrixTile,
            double jbPressure,
            double cbPressure) {
        String disabledReason = disabledReason();
        String safePatternId = safeLabel(patternId, 96, "");
        if (disabledReason != null || safePatternId.isBlank()) {
            return;
        }
        String safeFailure = safeLabel(dominantFailure, 80, "none");
        String safeHotspot = safeLabel(hotspot, 80, "none");
        String safeAction = safeLabel(restoreAction, 80, "observe_only");
        int safeTile = Math.max(0, Math.min(99, matrixTile));
        String jbBucket = pressureBucket(jbPressure);
        String cbBucket = pressureBucket(cbPressure);
        String conditionKey = "tile:" + safeTile + "|jb:" + jbBucket + "|cb:" + cbBucket;
        try (Session session = openSession()) {
            session.executeWrite(tx -> {
                tx.run("""
                        MERGE (p:RagFailurePattern {patternId: $patternId})
                        ON CREATE SET p.firstSeenAt = datetime()
                        SET p.dominantFailure = $dominantFailure,
                            p.hotspot = $hotspot,
                            p.restoreAction = $restoreAction,
                            p.confidence = $confidence,
                            p.riskScore = $riskScore,
                            p.matrixTile = $matrixTile,
                            p.jbBucket = $jbBucket,
                            p.cbBucket = $cbBucket,
                            p.lastSeenAt = datetime(),
                            p.count = coalesce(p.count, 0) + 1
                        MERGE (c:RagComponent {name: $hotspot})
                        MERGE (cond:FailureCondition {key: $conditionKey})
                        SET cond.matrixTile = $matrixTile,
                            cond.jbBucket = $jbBucket,
                            cond.cbBucket = $cbBucket
                        MERGE (s:FailureSymptom {failureClass: $dominantFailure})
                        MERGE (a:RecoveryAction {name: $restoreAction})
                        MERGE (t:MatrixTile {tile: $matrixTile})
                        MERGE (p)-[:OBSERVED_IN]->(c)
                        MERGE (p)-[:OBSERVED_IN]->(t)
                        MERGE (p)-[:UNDER_CONDITION]->(cond)
                        MERGE (p)-[:CAUSED_SYMPTOM]->(s)
                        MERGE (p)-[r:RECOMMENDS]->(a)
                        SET r.confidence = $confidence,
                            r.updatedAt = datetime()
                        MERGE (c)-[:CAUSED_SYMPTOM]->(s)
                        """,
                        Values.parameters(
                                "patternId", safePatternId,
                                "dominantFailure", safeFailure,
                                "hotspot", safeHotspot,
                                "restoreAction", safeAction,
                                "confidence", clamp01(confidence),
                                "riskScore", clamp01(riskScore),
                                "matrixTile", safeTile,
                                "jbBucket", jbBucket,
                                "cbBucket", cbBucket,
                                "conditionKey", conditionKey));
                return null;
            });
        } catch (Exception ex) {
            String failureClass = failureClass(ex);
            log.warn("[AWX2AF2][graph][failure] provider=neo4j enabled={} endpointHost={} disabledReason={} failureClass={}",
                    isConfiguredEnabled(), endpointHost(), NEO4J_UPSERT_FAILED, failureClass);
            TraceStore.put("retrieval.kg.neo4j.upsert.failed", true);
            TraceStore.put("retrieval.kg.neo4j.upsert.failureClass", failureClass);
            TraceStore.put("retrieval.kg.neo4j.upsert.fallback", "skip_write");
        }
    }

    public List<RecoveryRecommendation> recommendRecovery(
            String patternId,
            String dominantFailure,
            String hotspot,
            int matrixTile,
            double jbPressure,
            double cbPressure,
            int topK) {
        String disabledReason = disabledReason();
        if (disabledReason != null) {
            return List.of();
        }
        String safePatternId = safeLabel(patternId, 96, "");
        String safeFailure = safeLabel(dominantFailure, 80, "none");
        String safeHotspot = safeLabel(hotspot, 80, "none");
        int safeTile = Math.max(0, Math.min(99, matrixTile));
        int limit = Math.max(1, Math.min(10, topK));
        String jbBucket = pressureBucket(jbPressure);
        String cbBucket = pressureBucket(cbPressure);
        try (Session session = openSession()) {
            return session.executeRead(tx -> {
                var exact = tx.run("""
                        MATCH (p:RagFailurePattern {patternId: $patternId})-[r:RECOMMENDS]->(a:RecoveryAction)
                        RETURN a.name AS restoreAction,
                               p.patternId AS patternId,
                               coalesce(r.confidence, p.confidence, 0.0) AS confidence,
                               'exact_pattern' AS reason
                        ORDER BY confidence DESC
                        LIMIT $limit
                        """,
                        Values.parameters("patternId", safePatternId, "limit", limit));
                List<RecoveryRecommendation> out = recommendationsFromResult(exact);
                if (out.stream().anyMatch(Neo4jKnowledgeGraphClient::actionableRecommendation)) {
                    return out;
                }
                var fallback = tx.run("""
                        MATCH (p:RagFailurePattern)-[r:RECOMMENDS]->(a:RecoveryAction)
                        WHERE p.dominantFailure = $dominantFailure
                           OR p.hotspot = $hotspot
                           OR p.matrixTile = $matrixTile
                           OR p.jbBucket = $jbBucket
                           OR p.cbBucket = $cbBucket
                        WITH p, r, a,
                             (CASE WHEN p.dominantFailure = $dominantFailure THEN 0.35 ELSE 0.0 END) +
                             (CASE WHEN p.hotspot = $hotspot THEN 0.20 ELSE 0.0 END) +
                             (CASE WHEN p.matrixTile = $matrixTile THEN 0.20 ELSE 0.0 END) +
                             (CASE WHEN p.jbBucket = $jbBucket THEN 0.10 ELSE 0.0 END) +
                             (CASE WHEN p.cbBucket = $cbBucket THEN 0.10 ELSE 0.0 END) +
                             (coalesce(r.confidence, p.confidence, 0.0) * 0.05) AS score
                        RETURN a.name AS restoreAction,
                               p.patternId AS patternId,
                               score AS confidence,
                               'similar_failure_path' AS reason
                        ORDER BY confidence DESC
                        LIMIT $limit
                        """,
                        Values.parameters(
                                "dominantFailure", safeFailure,
                                "hotspot", safeHotspot,
                                "matrixTile", safeTile,
                                "jbBucket", jbBucket,
                                 "cbBucket", cbBucket,
                                 "limit", limit));
                List<RecoveryRecommendation> fallbackOut = recommendationsFromResult(fallback);
                return fallbackOut.isEmpty() ? out : fallbackOut;
            });
        } catch (Exception ex) {
            String failureClass = failureClass(ex);
            log.warn("[AWX2AF2][graph][failure] provider=neo4j enabled={} endpointHost={} disabledReason={} failureClass={}",
                    isConfiguredEnabled(), endpointHost(), NEO4J_RECOMMEND_FAILED, failureClass);
            TraceStore.put("retrieval.kg.neo4j.recommend.failed", true);
            TraceStore.put("retrieval.kg.neo4j.recommend.failureClass", failureClass);
            TraceStore.put("retrieval.kg.neo4j.recommend.fallback", "empty_list");
            return List.of();
        }
    }

    private static String failureClass(Exception ex) {
        Throwable root = rootCause(ex);
        String className = root == null ? "" : root.getClass().getSimpleName();
        String lowerClass = className.toLowerCase(Locale.ROOT);
        String message = root == null || root.getMessage() == null
                ? ""
                : root.getMessage().toLowerCase(Locale.ROOT);
        if (root instanceof CancellationException
                || root instanceof InterruptedException
                || lowerClass.contains("cancel")
                || lowerClass.contains("interrupt")
                || message.contains("cancelled")
                || message.contains("canceled")
                || message.contains("interrupted")) {
            return "cancelled";
        }
        return className;
    }

    private static Throwable rootCause(Throwable failure) {
        Throwable current = failure;
        int depth = 0;
        while (current != null && current.getCause() != null && current.getCause() != current && depth++ < 8) {
            current = current.getCause();
        }
        return current;
    }

    private Session openSession() {
        String database = properties.getDatabase();
        if (database == null || database.isBlank()) {
            return driver().session();
        }
        return driver().session(SessionConfig.forDatabase(database.trim()));
    }

    private Driver driver() {
        Driver local = driver;
        if (local != null) {
            return local;
        }
        synchronized (this) {
            if (driver == null) {
                Config config = Config.builder()
                        .withConnectionTimeout(Math.max(1L, properties.getTimeoutMs()), TimeUnit.MILLISECONDS)
                        .build();
                driver = GraphDatabase.driver(
                        properties.getUri(),
                        AuthTokens.basic(properties.getUser(), properties.getPassword()),
                        config);
            }
            return driver;
        }
    }

    @PreDestroy
    public void close() {
        Driver local = driver;
        driver = null;
        if (local != null) {
            local.close();
        }
    }

    private static List<RecoveryRecommendation> recommendationsFromResult(org.neo4j.driver.Result result) {
        List<RecoveryRecommendation> out = new ArrayList<>();
        while (result.hasNext()) {
            Record record = result.next();
            String action = safeString(record, "restoreAction");
            if (action.isBlank()) {
                continue;
            }
            out.add(new RecoveryRecommendation(
                    action,
                    safeString(record, "patternId"),
                    clamp01(safeDouble(record, "confidence", 0.0)),
                    safeString(record, "reason")));
        }
        return List.copyOf(out);
    }

    private static boolean actionableRecommendation(RecoveryRecommendation recommendation) {
        if (recommendation == null) {
            return false;
        }
        String action = safeLabel(recommendation.restoreAction(), 80, "");
        return !action.isBlank()
                && !"observe_only".equalsIgnoreCase(action)
                && !"none".equalsIgnoreCase(action);
    }

    private static void addRecord(Map<String, MutableEntry> grouped, Record record) {
        String entity = safeString(record, "entity");
        String target = safeString(record, "target");
        if (entity.isBlank() || target.isBlank()) {
            return;
        }
        MutableEntry entry = grouped.computeIfAbsent(entity, key -> new MutableEntry(
                entity,
                safeString(record, "entityType"),
                safeDouble(record, "entityConfidence", 1.0),
                safeInstant(record, "lastAccessedAt")));
        String kind = safeString(record, "kind");
        if (kind.isBlank()) {
            kind = "RELATIONSHIP_ASSOCIATED_WITH";
        }
        entry.relationships.computeIfAbsent(kind, ignored -> new LinkedHashSet<>()).add(target);
        entry.relationshipConfidence = Math.max(entry.relationshipConfidence,
                safeDouble(record, "relationshipConfidence", 1.0));
        String source = safeString(record, "relationshipSource");
        if (!source.isBlank()) {
            entry.sources.add(source);
        }
    }

    private static String safeString(Record record, String key) {
        try {
            return record.get(key).asString("");
        } catch (Exception ignore) {
            traceValueParseSuppressed("safe_string");
            log.debug("[AWX][rag][kg] neo4j value parse skipped stage=safe_string err=parse-failure"); return "";
        }
    }

    private static double safeDouble(Record record, String key, double fallback) {
        try {
            return record.get(key).asDouble(fallback);
        } catch (Exception ignore) {
            traceValueParseSuppressed("safe_double");
            log.debug("[AWX][rag][kg] neo4j value parse skipped stage=safe_double err=parse-failure"); return fallback;
        }
    }

    private static Instant safeInstant(Record record, String key) {
        try {
            Object value = record.get(key).asObject();
            if (value instanceof Instant instant) {
                return instant;
            }
            if (value != null) {
                return Instant.parse(String.valueOf(value));
            }
        } catch (Exception ex) {
            traceValueParseSuppressed("safe_instant");
            log.debug("[AWX][rag][kg] neo4j value parse skipped stage=safe_instant err=parse-failure");
        }
        return Instant.now();
    }

    private static void traceValueParseSuppressed(String stage) {
        TraceStore.put("retrieval.kg.neo4j.valueParse.suppressed." + stage, true);
        TraceStore.put("retrieval.kg.neo4j.valueParse." + stage + ".reason", "parse-failure");
        TraceStore.put("retrieval.kg.neo4j.valueParse." + stage + ".errorType", "parse_failure");
    }

    private static String safeLabel(String value, int max, String fallback) {
        String v = value == null ? "" : value.replace('\n', ' ').replace('\r', ' ').trim();
        if (v.isBlank()) {
            v = fallback == null ? "" : fallback;
        }
        if (v.length() <= max) {
            return v;
        }
        return v.substring(0, max);
    }

    private static String pressureBucket(double value) {
        double v = clamp01(value);
        if (v >= 0.66d) {
            return "high";
        }
        if (v >= 0.33d) {
            return "medium";
        }
        return "low";
    }

    private static double clamp01(double value) {
        if (Double.isNaN(value) || Double.isInfinite(value)) {
            return 0.0d;
        }
        if (value < 0.0d) {
            return 0.0d;
        }
        if (value > 1.0d) {
            return 1.0d;
        }
        return value;
    }

    private static final class MutableEntry {
        private final String entity;
        private final String entityType;
        private final double entityConfidence;
        private final Instant lastAccessedAt;
        private final Map<String, Set<String>> relationships = new LinkedHashMap<>();
        private final List<String> sources = new ArrayList<>();
        private double relationshipConfidence = 0.0;

        private MutableEntry(String entity, String entityType, double entityConfidence, Instant lastAccessedAt) {
            this.entity = entity;
            this.entityType = entityType;
            this.entityConfidence = entityConfidence;
            this.lastAccessedAt = lastAccessedAt;
        }

        private Neo4jKgEntry toEntry() {
            return new Neo4jKgEntry(
                    entity,
                    entityType,
                    Math.max(entityConfidence, relationshipConfidence),
                    lastAccessedAt,
                    relationships,
                    sources);
        }
    }

    public record Neo4jKgEntry(
            String entity,
            String entityType,
            double confidence,
            Instant lastAccessedAt,
            Map<String, Set<String>> relationships,
            List<String> sources) {
    }

    public record RecoveryRecommendation(
            String restoreAction,
            String patternId,
            double confidence,
            String reason) {
    }
}
