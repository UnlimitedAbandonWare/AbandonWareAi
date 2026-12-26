package com.example.lms.api;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.example.lms.llm.ModelCapabilities;
import com.example.lms.service.SettingsService;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.springframework.http.ResponseEntity;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

final class ChatSessionDetailResponseBuilder {

    private static final Pattern SAFE_MODEL_META = Pattern.compile("[A-Za-z0-9_.:/+@-]{1,80}");
    private static final String EXPOSE_HEADERS =
            "X-Model-Used,X-RAG-Used,X-User,X-Session-Owner,X-Session-Id,X-Request-Id,X-Trace-Snapshot-Id";

    private ChatSessionDetailResponseBuilder() {
    }

    static ResponseEntity<ChatApiController.SessionDetail> build(
            ChatSession session,
            String username,
            ObjectMapper objectMapper,
            Map<String, String> settings,
            boolean exposeTrace,
            Logger log) {
        return build(session, username, objectMapper, settings, exposeTrace, false, log);
    }

    static ResponseEntity<ChatApiController.SessionDetail> build(
            ChatSession session, String username, ObjectMapper objectMapper, Map<String, String> settings,
            boolean exposeTrace, boolean exposeOwnerTrace, Logger log) {
        return build(session, username, objectMapper, settings, exposeTrace, exposeOwnerTrace, null, log);
    }

    @SuppressWarnings("unchecked")
    static ResponseEntity<ChatApiController.SessionDetail> build(
            ChatSession session, String username, ObjectMapper objectMapper, Map<String, String> settings,
            boolean exposeTrace, boolean exposeOwnerTrace, Map<String, Object> latestRunState, Logger log) {
        var raw = Optional.ofNullable(session.getMessages())
                .orElse(Collections.emptyList())
                .stream()
                .sorted(Comparator.comparing(ChatMessage::getCreatedAt,
                        Comparator.nullsLast(Comparator.naturalOrder()))
                        .thenComparing(ChatMessage::getId,
                                Comparator.nullsLast(Comparator.naturalOrder())))
                .toList();

        List<ChatApiController.MessageDto> messages = new ArrayList<>();
        Map<Long, ChatApiController.TurnTraceDto> tracesByAssistant = new LinkedHashMap<>();
        Map<Long, String> snapshotIdsByAssistant = new LinkedHashMap<>();
        Map<Long, AnswerExecutionTrace> executionTraces = new LinkedHashMap<>();
        Map<Long, com.example.lms.dto.ChatStreamEvent.ExecutionModeSnapshot> executionModesByAssistant = new LinkedHashMap<>();
        Map<Long, List<com.example.lms.dto.RagEvidenceMetadata>> evidenceByAssistant = new LinkedHashMap<>();
        Map<Long, List<com.example.lms.dto.ChatStreamEvent.PlanStageSnapshot>> planStagesByAssistant = new LinkedHashMap<>();
        Set<Long> legacyTraceOwners = new HashSet<>();
        Set<Long> repeatedLegacyOwners = new HashSet<>();
        Set<Long> ambiguousTraceOwners = new HashSet<>();
        Set<Long> assistantMessageIds = new HashSet<>();
        Set<Long> explicitTraceOwners = new HashSet<>();
        Set<Long> uniqueLegacyCandidates = exposeTrace ? uniqueLegacyCandidates(raw) : Set.of();
        Map<ChatMessage, ChatTraceMetaMessageRestorer.SnapshotPointer> pointers = new IdentityHashMap<>();
        for (var message : raw) {
            if ("assistant".equals(message.getRole()) && message.getId() != null && message.getId() > 0L) {
                assistantMessageIds.add(message.getId());
            } else if ("system".equals(message.getRole())) {
                ChatTraceMetaMessageRestorer.parseSnapshotPointer(message.getContent(), message.getId()).ifPresent(pointer -> {
                    pointers.put(message, pointer);
                    if (pointer.assistantMessageId() != null) explicitTraceOwners.add(pointer.assistantMessageId());
                });
            }
        }
        String lastModelMeta = null;
        Long legacyAssistantCandidate = null;
        boolean legacyAssistantAmbiguous = false;
        for (var m : raw) {
            String role = m.getRole();
            String content = m.getContent();

            if ("system".equals(role)) {
                if (content != null) {
                    String modelMeta = ChatModelMetaSupport.extractModelUsed(content);
                    if (modelMeta != null) {
                        lastModelMeta = modelMeta;
                        continue;
                    }
                    {
                        var pointer = Optional.ofNullable(pointers.get(m));
                        if (pointer.isPresent()) {
                            Long assistantId = pointer.get().assistantMessageId();
                            if (exposeTrace && assistantId == null && pointer.get().legacyFallbackAllowed()
                                    && !legacyAssistantAmbiguous && uniqueLegacyCandidates.contains(legacyAssistantCandidate)
                                    && !explicitTraceOwners.contains(legacyAssistantCandidate)) {
                                assistantId = legacyAssistantCandidate;
                            }
                            if (assistantId != null && assistantMessageIds.contains(assistantId)
                                    && !ambiguousTraceOwners.contains(assistantId)) {
                                String existing = snapshotIdsByAssistant.get(assistantId);
                                if (existing != null && (!existing.equals(pointer.get().snapshotId())
                                        || !Objects.equals(evidenceByAssistant.get(assistantId), pointer.get().evidence())
                                        || !Objects.equals(planStagesByAssistant.get(assistantId), pointer.get().planStages())
                                        || !Objects.equals(executionTraces.get(assistantId), pointer.get().executionTrace()))) {
                                    tracesByAssistant.remove(assistantId);
                                    executionModesByAssistant.remove(assistantId);
                                    evidenceByAssistant.remove(assistantId);
                                    planStagesByAssistant.remove(assistantId);
                                    executionTraces.remove(assistantId);
                                    ambiguousTraceOwners.add(assistantId);
                                } else if (existing == null) {
                                    snapshotIdsByAssistant.put(assistantId, pointer.get().snapshotId());
                                    evidenceByAssistant.put(assistantId, pointer.get().evidence());
                                    planStagesByAssistant.put(assistantId, pointer.get().planStages());
                                    if (pointer.get().assistantMessageId() != null) {
                                        var mode = ChatStreamSignalBuilder.executionModeSnapshot(pointer.get().diagnostics());
                                        if (mode != null) executionModesByAssistant.put(assistantId, mode);
                                        if (pointer.get().executionTrace() != null)
                                            executionTraces.put(assistantId, pointer.get().executionTrace());
                                    }
                                    if (exposeTrace) tracesByAssistant.put(assistantId, new ChatApiController.TurnTraceDto(
                                            assistantId,
                                            pointer.get().snapshotId(),
                                            mergeModelMetaField(pointer.get().projection(), pointer.get().diagnostics(),
                                                    lastModelMeta, session.getId(), m.getId())));
                                }
                            }
                            if (exposeTrace) lastModelMeta = null;
                        }
                    }
                    Optional<ChatApiController.MessageDto> traceMeta =
                            ChatTraceMetaMessageRestorer.restore(m.getId(), content, m.getCreatedAt(), exposeTrace);
                    if (traceMeta.isPresent()) {
                        if (legacyAssistantCandidate != null && !legacyAssistantAmbiguous
                                && uniqueLegacyCandidates.contains(legacyAssistantCandidate)
                                && ChatTraceMetaMessageRestorer.hasLegacyTrace(content)
                                && !legacyTraceOwners.add(legacyAssistantCandidate)) {
                            repeatedLegacyOwners.add(legacyAssistantCandidate);
                        }
                        messages.add(traceMeta.get());
                    }
                }
                continue;
            }

            if ("assistant".equals(role)) {
                if (m.getId() == null || m.getId() <= 0L || legacyAssistantCandidate != null) {
                    legacyAssistantAmbiguous = true;
                } else {
                    legacyAssistantCandidate = m.getId();
                }
            } else {
                legacyAssistantCandidate = null;
                legacyAssistantAmbiguous = false;
            }
            messages.add(new ChatApiController.MessageDto(m.getId(), role, content, m.getCreatedAt()));
        }

        legacyTraceOwners.removeAll(repeatedLegacyOwners);
        legacyTraceOwners.removeAll(snapshotIdsByAssistant.keySet());
        var traceTurnIds = exposeOwnerTrace ? ownerTraceTurnIds(session, raw, pointers) : Map.<Long, Long>of();
        messages.replaceAll(message -> {
            if (!"assistant".equals(message.role()) || message.turnId() == null) return message;
            Long id = message.turnId();
            if (!executionModesByAssistant.containsKey(id) && !evidenceByAssistant.containsKey(id)
                    && !legacyTraceOwners.contains(id) && !(exposeOwnerTrace && executionTraces.containsKey(id))) return message;
            return new ChatApiController.MessageDto(id, message.role(), message.content(), message.timestamp(),
                    executionModesByAssistant.get(id), evidenceByAssistant.get(id), planStagesByAssistant.get(id),
                    legacyTraceOwners.contains(id) ? true : null,
                    exposeOwnerTrace ? executionTraces.get(id) : null,
                    ambiguousTraceOwners.contains(id) ? null : traceTurnIds.get(id));
        });

        Map<String, Object> savedSettings = Collections.emptyMap();
        String meta = session.getSessionMeta();
        if (meta != null && !meta.isBlank()) {
            try {
                savedSettings = objectMapper.readValue(meta, Map.class);
                ChatSessionMetaMerger.normalizeExecutionMode(savedSettings);
            } catch (Exception e) {
                log.warn("Failed to parse session_meta for session {}: errorHash={} errorLength={}",
                        SafeRedactor.hashValue(String.valueOf(session.getId())),
                        SafeRedactor.hashValue(e.getMessage()),
                        e.getMessage() == null ? 0 : e.getMessage().length());
            }
        }

        String modelUsed = Optional.ofNullable(session.getMessages())
                .orElse(Collections.emptyList())
                .stream()
                .filter(m -> "system".equals(m.getRole()))
                .map(m -> ChatModelMetaSupport.extractModelUsed(m.getContent()))
                .filter(Objects::nonNull)
                .reduce((p, c) -> c)
                .orElse(null);
        String effectiveModel;
        if (modelUsed == null || modelUsed.isBlank() || ChatModelMetaSupport.isWrapperLabel(modelUsed)) {
            String cfgModel = settings == null ? null : settings.get(SettingsService.KEY_OPENAI_MODEL);
            effectiveModel = (cfgModel != null && !cfgModel.isBlank())
                    ? cfgModel
                    : ModelCapabilities.DEFAULT_LOCAL_CHAT_MODEL;
        } else {
            effectiveModel = modelUsed;
        }

        ChatApiController.SessionDetail detail = new ChatApiController.SessionDetail(
                session.getId(),
                session.getTitle(),
                session.getCreatedAt(),
                messages,
                effectiveModel,
                savedSettings,
                List.copyOf(tracesByAssistant.values()),
                exposeOwnerTrace ? latestRunState : null);

        ResponseEntity.BodyBuilder ok = ResponseEntity.ok();
        ok.header("X-Model-Used", effectiveModel);
        String owner = Optional.ofNullable(session.getAdministrator())
                .map(com.example.lms.domain.Administrator::getUsername)
                .orElse(username != null ? username : "anonymousUser");
        ok.header("X-Session-Owner", owner);
        ok.header("X-User", owner);
        ok.header("Access-Control-Expose-Headers", EXPOSE_HEADERS);
        return ok.body(detail);
    }

    // The final stream identifies the persisted system row. Bind it to an assistant only
    // through a unique explicit pointer in this owner's session, never by text or order.
    private static Map<Long, Long> ownerTraceTurnIds(ChatSession session, List<ChatMessage> rows,
            Map<ChatMessage, ChatTraceMetaMessageRestorer.SnapshotPointer> pointers) {
        if (session.getId() == null || pointers.isEmpty()) return Map.of();
        Map<Long, Integer> rowCounts = new LinkedHashMap<>();
        Map<Long, Integer> targetCounts = new LinkedHashMap<>();
        Map<String, Integer> snapshotCounts = new LinkedHashMap<>();
        Set<Long> localAssistants = new HashSet<>();
        for (ChatMessage row : rows) {
            if (row.getId() != null) rowCounts.merge(row.getId(), 1, Integer::sum);
            if ("assistant".equals(row.getRole()) && row.getSession() != null
                    && session.getId().equals(row.getSession().getId())) localAssistants.add(row.getId());
            var pointer = pointers.get(row);
            if (pointer == null) continue;
            snapshotCounts.merge(pointer.snapshotId(), 1, Integer::sum);
            if (pointer.assistantMessageId() != null) targetCounts.merge(pointer.assistantMessageId(), 1, Integer::sum);
        }
        Map<Long, Long> links = new LinkedHashMap<>();
        pointers.forEach((row, pointer) -> {
            Long trace = row.getId();
            Long target = pointer.assistantMessageId();
            if (trace == null || trace <= 0 || target == null || target <= 0 || trace.equals(target)
                    || row.getSession() == null || !session.getId().equals(row.getSession().getId())
                    || !localAssistants.contains(target) || rowCounts.getOrDefault(target, 0) != 1
                    || rowCounts.get(trace) != 1 || targetCounts.get(target) != 1
                    || pointer.snapshotId() == null || snapshotCounts.get(pointer.snapshotId()) != 1) return;
            links.put(target, trace);
        });
        return links;
    }

    private static Set<Long> uniqueLegacyCandidates(List<ChatMessage> messages) {
        Set<Long> candidates = new HashSet<>();
        Long assistant = null;
        int assistants = 0;
        for (ChatMessage message : messages) {
            if ("system".equals(message.getRole())) continue;
            if ("assistant".equals(message.getRole())) {
                assistants++;
                assistant = message.getId();
            } else {
                if (assistants == 1 && assistant != null && assistant > 0) candidates.add(assistant);
                assistants = 0;
                assistant = null;
            }
        }
        if (assistants == 1 && assistant != null && assistant > 0) candidates.add(assistant);
        return candidates;
    }

    private static Map<String, String> mergeModelMetaField(Map<String, String> projection, Map<String, Object> diagnostics,
                                                        String modelMeta, Long sessionId, Long traceTurnId) {
        Map<String, String> merged = new LinkedHashMap<>(projection);
        // These scalars have already passed the durable diagnostic allowlist and are bound to this answer.
        for (String key : List.of("observedModel", "observedProvider", "prompt.citableEvidenceCount", "orch.mode")) {
            Object value = diagnostics.get(key);
            if (value != null) merged.put(key, String.valueOf(value));
        }
        if (modelMeta != null && !modelMeta.isBlank() && SAFE_MODEL_META.matcher(modelMeta).matches()) {
            merged.put("modelUsed", modelMeta);
        }
        // Only assistant-bound envelopes can use the session-owned detail endpoint.
        if (sessionId != null && sessionId > 0 && projection.containsKey("assistantMessageId")) {
            merged.put("sessionId", String.valueOf(sessionId));
            if (traceTurnId != null && traceTurnId > 0) merged.put("traceTurnId", String.valueOf(traceTurnId));
        }
        return Map.copyOf(merged);
    }
}
