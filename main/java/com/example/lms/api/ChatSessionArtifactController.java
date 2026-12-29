package com.example.lms.api;

import com.abandonware.ai.agent.tool.AgentToolArtifactWriter;
import com.example.lms.debug.buildinfo.AwxBuildTag;
import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.trace.DecisiveChangeRecorder;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.TraceSnapshotStore;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.nio.charset.StandardCharsets;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * Session-owner-authorized artifact discovery, inspection, reuse metadata, and export endpoints
 * for the primary {@code /chat} surface.
 */
@RestController
@RequestMapping("/api/chat")
public class ChatSessionArtifactController {

    private static final List<String> DEFAULT_TOOL_FAMILIES = List.of("tool-response", "tool");
    private static final int MAX_LIST_LIMIT = 50;

    private final ChatHistoryService historyService;
    private final ClientOwnerKeyResolver ownerKeyResolver;
    private final ObjectProvider<AgentToolArtifactWriter> artifactWriterProvider;
    private final ObjectProvider<TraceSnapshotStore> traceSnapshotStoreProvider;
    private final ObjectMapper objectMapper;

    @Value("${lms.interview-demo.enabled:false}")
    private boolean interviewDemo;

    public ChatSessionArtifactController(
            ChatHistoryService historyService,
            ClientOwnerKeyResolver ownerKeyResolver,
            ObjectProvider<AgentToolArtifactWriter> artifactWriterProvider,
            ObjectProvider<TraceSnapshotStore> traceSnapshotStoreProvider,
            ObjectMapper objectMapper) {
        this.historyService = historyService;
        this.ownerKeyResolver = ownerKeyResolver;
        this.artifactWriterProvider = artifactWriterProvider;
        this.traceSnapshotStoreProvider = traceSnapshotStoreProvider;
        this.objectMapper = objectMapper;
    }

    @GetMapping("/sessions/{id}/artifacts")
    public ResponseEntity<?> listSessionArtifacts(
            @PathVariable("id") Long id,
            @RequestParam(value = "limit", defaultValue = "25") int limit,
            Authentication authentication) {
        if (id == null || id <= 0) {
            return ResponseEntity.notFound().build();
        }
        ChatSession session = historyService.getSessionWithMessages(id);
        if (session == null || !id.equals(session.getId())) {
            return ResponseEntity.notFound().build();
        }
        OwnerResolution auth = authorizeExactOwner(session, authentication);
        if (!auth.allowed()) {
            return forbiddenResponse(id, auth.reasonCode());
        }

        int boundedLimit = Math.max(1, Math.min(MAX_LIST_LIMIT, limit));
        List<Map<String, Object>> items = new ArrayList<>();
        collectToolArtifacts(id, auth.ownerIdentity(), boundedLimit, items);
        if (items.size() < boundedLimit) {
            collectTraceBundleArtifacts(session, boundedLimit - items.size(), items);
        }

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("schemaVersion", "awx.chat-session-artifacts.v1");
        body.put("sessionId", Long.toString(id));
        body.put("sourceVersion", AwxBuildTag.tag());
        body.put("count", items.size());
        body.put("items", List.copyOf(items));
        return ResponseEntity.ok()
                .header("Cache-Control", "no-store")
                .header("X-Content-Type-Options", "nosniff")
                .body(body);
    }

    @GetMapping("/sessions/{id}/artifacts/{family}/{artifactId}")
    public ResponseEntity<?> getSessionToolArtifact(
            @PathVariable("id") Long id,
            @PathVariable("family") String family,
            @PathVariable("artifactId") String artifactId,
            @RequestParam(value = "download", defaultValue = "false") boolean download,
            Authentication authentication) {
        boolean trace = "answer-trace".equals(family);
        if (id == null || id <= 0 || artifactId == null || (trace
                ? !ChatTraceMetaMessageRestorer.isSafeTraceSnapshotId(artifactId)
                : !artifactId.matches("[0-9a-fA-F]{12}"))) {
            return ResponseEntity.notFound().build();
        }
        if (family == null || !family.matches("[a-zA-Z0-9_-]{1,48}")) {
            return ResponseEntity.badRequest().build();
        }
        ChatSession session = trace ? null : historyService.getSessionForRequest(id);
        if (session == null) {
            session = historyService.getSessionWithMessages(id);
        }
        if (session == null || !id.equals(session.getId())) {
            return ResponseEntity.notFound().build();
        }
        OwnerResolution auth = authorizeExactOwner(session, authentication);
        if (!auth.allowed()) {
            return forbiddenResponse(id, auth.reasonCode());
        }

        if (trace) {
            for (var entry : ownedTracePointers(session).entrySet()) {
                var ptr = entry.getValue();
                if (!artifactId.equals(ptr.snapshotId())) continue;
                // Only the validated durable fields are available here. Never include admin ring or event data.
                if (download) {
                    return ChatTraceBundleResponseBuilder.build(ptr, entry.getKey().getCreatedAt(), null,
                            objectMapper, null, AwxBuildTag::tag, ignored -> {});
                }
                return buildArtifactEntityResponse(id, family, artifactId, Map.of(
                        "artifactId", artifactId, "turnId", ptr.assistantMessageId(),
                        "summary", ptr.projection(), "diagnostics", ptr.diagnostics()), false);
            }
            return ResponseEntity.notFound().build();
        }
        AgentToolArtifactWriter writer = artifactWriterProvider == null ? null : artifactWriterProvider.getIfAvailable();
        if (writer == null) {
            return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE).build();
        }
        for (String candidateScope : sessionScopeCandidates(id, auth.ownerIdentity())) {
            Optional<Map<String, Object>> found = writer.findByArtifactId(candidateScope, family, artifactId);
            if (found.isPresent()) {
                return buildArtifactEntityResponse(id, family, artifactId.toLowerCase(), found.get(), download);
            }
        }
        return ResponseEntity.notFound().build();
    }

    private void collectToolArtifacts(
            Long sessionId, String ownerIdentity, int limit, List<Map<String, Object>> sink) {
        AgentToolArtifactWriter writer = artifactWriterProvider == null ? null : artifactWriterProvider.getIfAvailable();
        if (writer == null) {
            return;
        }
        Set<String> seenIds = new LinkedHashSet<>();
        for (String scope : sessionScopeCandidates(sessionId, ownerIdentity)) {
            List<Map<String, Object>> rows = writer.listScopedArtifacts(scope, DEFAULT_TOOL_FAMILIES, limit);
            for (Map<String, Object> row : rows) {
                if (sink.size() >= limit) {
                    return;
                }
                String artId = String.valueOf(row.getOrDefault("artifactId", ""));
                String fam = String.valueOf(row.getOrDefault("family", "tool-response"));
                if (!seenIds.add(fam + ":" + artId)) {
                    continue;
                }
                String baseUrl = "/api/chat/sessions/" + sessionId + "/artifacts/" + fam + "/" + artId;
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("artifactId", artId);
                item.put("kind", "tool-artifact");
                item.put("family", fam);
                item.put("purpose", row.getOrDefault("purpose", row.getOrDefault("idHint", "tool")));
                item.put("status", row.getOrDefault("status", "COMPLETED"));
                item.put("sourceVersion", row.getOrDefault("sourceVersion", AwxBuildTag.tag()));
                item.put("sha256", row.getOrDefault("sha256", ""));
                item.put("sizeBytes", row.getOrDefault("sizeBytes", 0));
                item.put("createdAtMillis", row.getOrDefault("createdAtMillis", 0L));
                item.put("expiresAtMillis", row.getOrDefault("expiresAtMillis", 0L));
                item.put("viewUrl", baseUrl);
                item.put("exportUrl", baseUrl + "?download=true");
                item.put("reuseSummary", "도구 실행 산출물 (" + item.get("purpose") + ", " + item.get("sizeBytes") + " B)");
                sink.add(item);
            }
        }
    }

    private static Map<ChatMessage, ChatTraceMetaMessageRestorer.SnapshotPointer> ownedTracePointers(
            ChatSession session) {
        var rows = session.getMessages();
        if (rows == null || rows.isEmpty()) return Map.of();
        Map<Long, Integer> ids = new LinkedHashMap<>();
        Map<Long, Integer> targets = new LinkedHashMap<>();
        Map<String, Integer> snapshots = new LinkedHashMap<>();
        Set<Long> assistants = new LinkedHashSet<>();
        Map<ChatMessage, ChatTraceMetaMessageRestorer.SnapshotPointer> pointers = new java.util.IdentityHashMap<>();
        for (ChatMessage row : rows) {
            if (row == null) continue;
            ids.merge(row.getId(), 1, Integer::sum);
            boolean local = row.getSession() != null && session.getId().equals(row.getSession().getId());
            if (local && "assistant".equals(row.getRole())) assistants.add(row.getId());
            if (!"system".equals(row.getRole())) continue;
            ChatTraceMetaMessageRestorer.parseSnapshotPointer(row.getContent(), row.getId()).ifPresent(ptr -> {
                snapshots.merge(ptr.snapshotId(), 1, Integer::sum);
                targets.merge(ptr.assistantMessageId(), 1, Integer::sum);
                if (local) pointers.put(row, ptr);
            });
        }
        pointers.entrySet().removeIf(entry -> {
            Long id = entry.getKey().getId();
            Long target = entry.getValue().assistantMessageId();
            return id == null || id <= 0 || target == null || target <= 0 || !assistants.contains(target)
                    || ids.get(id) != 1 || ids.get(target) != 1 || targets.get(target) != 1
                    || snapshots.get(entry.getValue().snapshotId()) != 1;
        });
        return pointers;
    }

    private void collectTraceBundleArtifacts(
            ChatSession session, int limit, List<Map<String, Object>> sink) {
        List<ChatMessage> messages = session.getMessages();
        if (messages == null || messages.isEmpty() || limit <= 0) {
            return;
        }
        var pointers = ownedTracePointers(session);
        TraceSnapshotStore ringStore = traceSnapshotStoreProvider == null ? null : traceSnapshotStoreProvider.getIfAvailable();
        Set<String> validSessionHashes = Set.of(
                SafeRedactor.hashValue(Long.toString(session.getId())),
                SafeRedactor.hashValue("chat-" + session.getId()));

        int priorCount = sink.size();
        for (int i = messages.size() - 1; i >= 0 && sink.size() - priorCount < limit; i--) {
            ChatMessage msg = messages.get(i);
            var ptr = pointers.get(msg);
            if (ptr == null) continue;
            String snapId = ptr.snapshotId();
            TraceSnapshotStore.TraceSnapshot ringSnap = ringStore == null ? null : ringStore.get(snapId).orElse(null);
            boolean ringSessionVerified = ringSnap != null
                    && ringSnap.sessionId() != null
                    && validSessionHashes.contains(ringSnap.sessionId());
            if (ringSnap != null && !ringSessionVerified) {
                DecisiveChangeRecorder.record(
                        DecisiveChangeRecorder.EventType.OWNERSHIP_GUARD_REJECTED,
                        "ChatSessionArtifactController",
                        snapId,
                        "RING_CANDIDATE",
                        "DURABLE_FALLBACK_ONLY",
                        "trace_ring_session_hash_mismatch",
                        "sessionId=" + session.getId());
            }
            long createdMs = msg.getCreatedAt() == null
                    ? 0L
                    : msg.getCreatedAt().toInstant(ZoneOffset.UTC).toEpochMilli();
            String baseTraceUrl = "/api/chat/sessions/" + session.getId() + "/artifacts/answer-trace/" + snapId;
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("artifactId", snapId);
            item.put("kind", "trace-bundle");
            item.put("family", "answer-trace");
            item.put("turnId", ptr.assistantMessageId());
            item.put("purpose", "답변 실행 트레이스 번들");
            item.put("status", ringSessionVerified ? "RING_AND_DURABLE" : "DURABLE_PROJECTION");
            item.put("sourceVersion", AwxBuildTag.tag());
            item.put("createdAtMillis", createdMs);
            item.put("viewUrl", baseTraceUrl);
            item.put("exportUrl", baseTraceUrl + "?download=true");
            item.put("reuseSummary", buildTraceReuseSummary(ptr));
            sink.add(item);
        }
    }

    private static String buildTraceReuseSummary(ChatTraceMetaMessageRestorer.SnapshotPointer ptr) {
        Map<String, Object> diag = ptr.diagnostics() == null ? Map.of() : ptr.diagnostics();
        List<String> parts = new ArrayList<>();
        Object model = diag.get("observedModel");
        if (model != null && !String.valueOf(model).isBlank()) {
            parts.add("모델=" + SafeRedactor.safeMessage(String.valueOf(model), 48));
        }
        Object route = diag.get("routeId");
        if (route != null && !String.valueOf(route).isBlank()) {
            parts.add("경로=" + SafeRedactor.safeMessage(String.valueOf(route), 48));
        }
        Object cites = diag.get("prompt.citableEvidenceCount");
        if (cites != null) {
            parts.add("인용근거=" + SafeRedactor.safeMessage(String.valueOf(cites), 16));
        }
        return parts.isEmpty() ? "보존된 답변 실행 트레이스 진단 번들" : String.join(" · ", parts);
    }

    private ResponseEntity<?> buildArtifactEntityResponse(
            Long sessionId, String family, String artifactId, Map<String, Object> artifact, boolean download) {
        Map<String, Object> envelope = new LinkedHashMap<>(artifact);
        envelope.put("schemaVersion", "awx.chat-session-artifact-detail.v1");
        envelope.put("sessionId", Long.toString(sessionId));
        if (!download) {
            return ResponseEntity.ok()
                    .header("Cache-Control", "no-store")
                    .header("X-Content-Type-Options", "nosniff")
                    .body(envelope);
        }
        try {
            byte[] jsonBytes = objectMapper.writerWithDefaultPrettyPrinter().writeValueAsBytes(envelope);
            String filename = "session-" + sessionId + "-" + family + "-" + artifactId + ".json";
            return ResponseEntity.ok()
                    .contentType(new MediaType("application", "json", StandardCharsets.UTF_8))
                    .header("Cache-Control", "no-store")
                    .header("X-Content-Type-Options", "nosniff")
                    .header("Content-Disposition", "attachment; filename=\"" + filename + "\"")
                    .body(jsonBytes);
        } catch (Exception ex) {
            return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR).build();
        }
    }

    private static List<String> sessionScopeCandidates(Long sessionId, String ownerIdentity) {
        String sid = Long.toString(sessionId);
        String ownerHash = SafeRedactor.hashValue(ownerIdentity);
        // Internal tools can supply a session label without a chat owner. Those records stay private.
        return List.of(
                sid + "|" + sid + "|" + ownerHash,
                "chat-" + sid + "|chat-" + sid + "|" + ownerHash,
                sid + "||" + ownerHash,
                "chat-" + sid + "||" + ownerHash);
    }

    private OwnerResolution authorizeExactOwner(ChatSession session, Authentication authentication) {
        String username = authentication != null && authentication.isAuthenticated()
                ? authentication.getName()
                : null;
        var adminOwner = session.getAdministrator();
        if (adminOwner != null) {
            if (username != null && username.equals(adminOwner.getUsername())) {
                return new OwnerResolution(true, "admin:" + username, "authorized_owner");
            }
            return new OwnerResolution(false, "", "admin_owner_mismatch");
        }
        String currentKey = ownerKeyResolver == null ? null : ownerKeyResolver.ownerKey();
        if (isSharedFallbackOwnerKey(currentKey)) {
            return new OwnerResolution(false, "", "shared_fallback_owner_rejected");
        }
        if (session.getOwnerKey() != null && session.getOwnerKey().equals(currentKey)) {
            return new OwnerResolution(true, "key:" + currentKey, "authorized_guest_owner");
        }
        return new OwnerResolution(false, "", "guest_owner_mismatch");
    }

    private static boolean isSharedFallbackOwnerKey(String key) {
        return key == null || key.isBlank() || key.startsWith("ipua:") || key.startsWith("system:");
    }

    private static ResponseEntity<Map<String, Object>> forbiddenResponse(Long sessionId, String reasonCode) {
        DecisiveChangeRecorder.record(
                DecisiveChangeRecorder.EventType.OWNERSHIP_GUARD_REJECTED,
                "ChatSessionArtifactController",
                "session:" + sessionId,
                "REQUESTED",
                "FORBIDDEN",
                reasonCode,
                "exact_session_owner_required");
        return ResponseEntity.status(HttpStatus.FORBIDDEN)
                .header("Cache-Control", "no-store")
                .body(Map.of("reasonCode", reasonCode));
    }

    private record OwnerResolution(boolean allowed, String ownerIdentity, String reasonCode) {}
}
