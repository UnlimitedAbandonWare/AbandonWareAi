package com.example.lms.service.rag.handler;

import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.PathEdge;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.apache.commons.codec.digest.DigestUtils;

/** Authenticity boundary between seeded retrieval and typed evidence promotion. */
public final class SeededGraphWitness {
    private static final String WITNESS = "graphEdgeWitnesses";
    private static final String SEAL = "graphEdgeWitnessSeal";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String ALGORITHM = "HmacSHA256";
    private static final SecretKeySpec PROCESS_KEY =
            new SecretKeySpec(new SecureRandom().generateSeed(32), ALGORITHM);

    private SeededGraphWitness() {}

    static void issue(Map<String, Object> metadata, GeneralGraphScope scope, List<PathEdge> edges) {
        if (!scope.ownerNamespace().equals(metadata.get("general_graph_owner_namespace"))
                || !Long.valueOf(scope.sessionId()).equals(metadata.get("general_graph_session_id"))
                || !Long.valueOf(scope.consentEpoch()).equals(metadata.get("general_graph_consent_epoch"))
                || edges.isEmpty() || edges.size() > 2 || edges.stream().anyMatch(edge -> !valid(edge))) return;
        String namespace = scope.indexNamespace();
        try {
            String json = JSON.writeValueAsString(edges.stream().map(edge -> new Witness(
                    digest("graph-edge-v1", namespace, edge.elementId()),
                    digest("graph-node-v1", namespace, edge.startId()),
                    digest("graph-node-v1", namespace, edge.endId()), edge.storeType(), edge.semanticType(),
                    edge.origins().stream().map(origin -> new Origin(
                            digest("graph-source-v1", namespace, origin.sourceId()), origin.sourceRevision(),
                            digest("graph-chunk-v1", namespace, origin.attachmentChunkId()))).toList())).toList());
            byte[] seal = seal(metadata, json);
            if (seal == null) return;
            metadata.put(WITNESS, json);
            metadata.put(SEAL, HexFormat.of().formatHex(seal));
        } catch (JsonProcessingException malformed) {
            // Optional evidence: keep the authorized retrieval content.
        }
    }

    /** Returns only opaque witnesses issued for this exact runtime evidence anchor. */
    public static String verifiedJson(Map<String, Object> metadata) {
        if (metadata == null || !(metadata.get(WITNESS) instanceof String json)
                || json.length() > 2400 || !(metadata.get(SEAL) instanceof String rawSeal)
                || !rawSeal.matches("[0-9a-f]{64}")) return "";
        byte[] expected = seal(metadata, json);
        return expected != null && MessageDigest.isEqual(expected, HexFormat.of().parseHex(rawSeal)) ? json : "";
    }

    public static String verifiedJson(Map<String, Object> metadata, GeneralGraphScope scope) {
        if (scope == null || !scope.memoryEnabled() || metadata == null
                || !scope.ownerNamespace().equals(metadata.get("general_graph_owner_namespace"))
                || !Long.valueOf(scope.sessionId()).equals(metadata.get("general_graph_session_id"))
                || !Long.valueOf(scope.consentEpoch()).equals(metadata.get("general_graph_consent_epoch"))) return "";
        return verifiedJson(metadata);
    }

    /** Counts a single directed edge or two physically distinct, joined edges. */
    public static int orderedEdgeCount(String verifiedJson) {
        try {
            var edges = JSON.readTree(verifiedJson);
            if (!edges.isArray() || edges.isEmpty() || edges.size() > 2) return 0;
            if (edges.size() == 1) return 1;
            var first = edges.get(0);
            var second = edges.get(1);
            String from = first.path("fromDigest").asText();
            String middle = first.path("toDigest").asText();
            String end = second.path("toDigest").asText();
            return !first.path("edgeDigest").equals(second.path("edgeDigest"))
                    && !middle.isBlank() && middle.equals(second.path("fromDigest").asText())
                    && !middle.equals(from) && !middle.equals(end) && !from.equals(end) ? 2 : 0;
        } catch (JsonProcessingException malformed) {
            return 0;
        }
    }

    private static boolean valid(PathEdge edge) {
        return !edge.elementId().isBlank() && !edge.startId().isBlank() && !edge.endId().isBlank()
                && "RELATED_TO".equals(edge.storeType()) && edge.semanticType().matches("[A-Za-z0-9_:-]{1,80}")
                && !edge.origins().isEmpty() && edge.origins().size() <= 4
                && edge.origins().stream().allMatch(ref -> ref.sourceRevision() > 0 && !ref.attachmentChunkId().isBlank());
    }

    private static String digest(String domain, String namespace, String value) {
        return DigestUtils.sha256Hex(domain + "\u0000" + namespace + "\u0000" + value);
    }

    private static byte[] seal(Map<String, Object> metadata, String json) {
        if (!"attachment".equals(metadata.get("source"))
                || !(metadata.get("sourceId") instanceof String sourceId) || sourceId.isBlank()
                || !(metadata.get("sourceRevision") instanceof Number revision) || revision.longValue() <= 0
                || !(metadata.get("chunkId") instanceof String chunkId) || chunkId.isBlank()
                || !(metadata.get("locator") instanceof String locator) || locator.isBlank()
                || !(metadata.get("graphPath") instanceof String path) || path.isBlank()
                || !(metadata.get("general_graph_owner_namespace") instanceof String owner) || owner.isBlank()
                || !(metadata.get("general_graph_session_id") instanceof Number session) || session.longValue() <= 0
                || !(metadata.get("general_graph_consent_epoch") instanceof Number epoch) || epoch.longValue() <= 0) return null;
        try {
            Mac mac = Mac.getInstance(ALGORITHM);
            mac.init(PROCESS_KEY);
            return mac.doFinal(JSON.writeValueAsBytes(List.of("seeded-graph-witness-v1", owner,
                    session.longValue(), epoch.longValue(), sourceId, revision.longValue(), chunkId, locator, path, json)));
        } catch (GeneralSecurityException | JsonProcessingException invalid) {
            return null;
        }
    }

    private record Witness(String edgeDigest, String fromDigest, String toDigest, String storeType,
                           String semanticType, List<Origin> origins) {}
    private record Origin(String sourceDigest, long sourceRevision, String chunkDigest) {}
}
