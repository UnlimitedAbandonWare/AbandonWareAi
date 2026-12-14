package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;

import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

final class ChatSessionMetaMerger {

    private ChatSessionMetaMerger() {
    }

    // Only active controls are migrated. Historical assistant receipts retain the requested mode.
    static void normalizeExecutionMode(Map<String, Object> meta) {
        if (meta == null || Boolean.TRUE.equals(meta.get("executionModePolicy"))) return;
        if ("SELF_ASK".equals(meta.get("executionMode"))) meta.put("executionMode", "AUTO");
        if ("SELF_ASK".equals(meta.get("execution_mode"))) meta.put("execution_mode", "AUTO");
    }

    private static Object savedExecutionMode(Map<String, Object> meta) {
        Object canonical = meta.get("executionMode");
        return canonical == null || canonical instanceof String text && text.isBlank()
                ? meta.get("execution_mode") : canonical;
    }

    private static void pinNewOAuthDefault(Map<String, Object> meta, ChatRequestDto request) {
        var snapshot = request.getChatSettingsSnapshot();
        if (request.getSessionId() != null || request.getModel() != null
                || request.getModelSelectionMode() != null || request.getStrictModelSelection() != null
                || snapshot == null || snapshot.factory() == null || meta.containsKey("model")
                || overridesModel(snapshot.user()) || overridesModel(snapshot.admin())) return;
        Object model = snapshot.factory().get("model");
        if ("strict".equals(snapshot.factory().get("modelSelectionMode")) && model instanceof String route
                && com.example.lms.llm.ChatGptOAuthRegistration.isRoute(route)) {
            meta.put("model", route);
            meta.put("modelSelectionMode", "strict");
        }
    }

    private static boolean overridesModel(Map<String, Object> tier) {
        return tier != null && (tier.containsKey("model") || tier.containsKey("modelSelectionMode"));
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> merge(
            ObjectMapper objectMapper,
            ChatSession session,
            ChatRequestDto uiReq,
            Logger log) {
        Map<String, Object> meta = new HashMap<>();

        String rawMeta = session.getSessionMeta();
        if (rawMeta != null && !rawMeta.isBlank()) {
            try {
                meta.putAll(objectMapper.readValue(rawMeta, Map.class));
            } catch (Exception e) {
                String safeErrorType = errorType(e);
                TraceStore.put("chat.sessionMeta.suppressed.stage", "parse");
                TraceStore.put("chat.sessionMeta.suppressed.errorType", safeErrorType);
                TraceStore.put("chat.sessionMeta.suppressed.parse", true);
                TraceStore.put("chat.sessionMeta.suppressed.parse.errorType", safeErrorType);
                log.warn("Failed to parse session_meta for session {}: errorHash={} errorLength={}",
                        SafeRedactor.hashValue(String.valueOf(session.getId())),
                        SafeRedactor.hashValue(e.getMessage()),
                        e.getMessage() == null ? 0 : e.getMessage().length());
            }
        }

        // Sampling is conversation state too. Omission restores; explicit zero wins.
        normalizeExecutionMode(meta);
        if (uiReq.getExecutionMode() != null) {
            meta.put("executionMode", uiReq.getExecutionMode().name());
            meta.put("executionModePolicy", true);
        } else if (savedExecutionMode(meta) instanceof String value) {
            try { uiReq.setExecutionMode(com.example.lms.domain.enums.ExecutionMode.valueOf(value)); }
            catch (IllegalArgumentException invalid) { traceSuppressedMergeSkipped(log, "execution_mode_restore", session, invalid); }
        }
        inheritPreference(meta, "customInstructions", uiReq.getCustomInstructions(), uiReq::setCustomInstructions);
        inheritPreference(meta, "responseTone", uiReq.getResponseTone(), uiReq::setResponseTone);
        inheritPreference(meta, "responseLength", uiReq.getResponseLength(), uiReq::setResponseLength);
        inheritPreference(meta, "responseLanguage", uiReq.getResponseLanguage(), uiReq::setResponseLanguage);
        inheritNumber(meta, "temperature", uiReq.getTemperature(), uiReq::setTemperature);
        inheritNumber(meta, "topP", uiReq.getTopP(), uiReq::setTopP);
        inheritNumber(meta, "frequencyPenalty", uiReq.getFrequencyPenalty(), uiReq::setFrequencyPenalty);
        inheritNumber(meta, "presencePenalty", uiReq.getPresencePenalty(), uiReq::setPresencePenalty);
        if (uiReq.getMaxTokens() != null) meta.put("maxTokens", uiReq.getMaxTokens());
        else if (meta.get("maxTokens") instanceof Number value && value.intValue() > 0
                && value.doubleValue() == value.intValue()) uiReq.setMaxTokens(value.intValue());
        if (uiReq.getRagAnswerPolicy() != null) meta.put("ragAnswerPolicy", uiReq.getRagAnswerPolicy());
        else if (meta.get("ragAnswerPolicy") instanceof String value
                && java.util.Set.of("adaptive", "evidence_only").contains(value)) uiReq.setRagAnswerPolicy(value);

        pinNewOAuthDefault(meta, uiReq);
        if (uiReq.getModelSelectionMode() != null) meta.put("modelSelectionMode", uiReq.getModelSelectionMode());
        else if (uiReq.getStrictModelSelection() != null) meta.put("modelSelectionMode", uiReq.isStrictModelSelection() ? "strict" : "preferred");
        else if (uiReq.getModel() == null && meta.get("modelSelectionMode") instanceof String value
                && java.util.Set.of("preferred", "strict", "auto", "oauth_api").contains(value)) {
            uiReq.setModelSelectionMode(value);
            uiReq.setStrictModelSelection("strict".equals(value) || "oauth_api".equals(value));
        }

        if (uiReq.getModel() != null && !uiReq.getModel().isBlank()) {
            meta.put("model", uiReq.getModel());
        } else if (meta.get("model") instanceof String storedModel) {
            try {
                // Validate saved data with the same contract as a current request;
                // retired 5.6-family defaults restore as their admitted Sol successor.
                com.example.lms.service.ChatPreferenceService.validate(Map.of("model", storedModel));
                String restoredModel = com.example.lms.service.SettingsService
                        .normalizeRetiredDefaultModel(storedModel, null);
                uiReq.setModel(restoredModel);
                if (!restoredModel.equals(storedModel)) meta.put("model", restoredModel);
            } catch (IllegalArgumentException invalid) {
                meta.remove("model");
                traceSuppressedMergeSkipped(log, "model_restore", session, invalid);
            }
        }

        if (uiReq.isSearchModeExplicit()) {
            meta.put("searchMode", uiReq.getSearchMode().name());
        } else if (meta.containsKey("searchMode")) {
            try {
                String searchMode = textOrNull(meta.get("searchMode"));
                if (searchMode != null) {
                    uiReq.setSearchMode(SearchMode.valueOf(searchMode.toUpperCase(Locale.ROOT)));
                }
            } catch (Exception error) {
                traceSuppressedMergeSkipped(log, "search_mode_restore", session, error);
            }
        }

        inheritBoolean(meta, "useRag", uiReq.getUseRag(), uiReq::setUseRag);
        inheritBoolean(meta, "useWebSearch", uiReq.getUseWebSearch(), uiReq::setUseWebSearch);
        inheritBoolean(meta, "googleSearchRescueEnabled",
                uiReq.getGoogleSearchRescueEnabled(), uiReq::setGoogleSearchRescueEnabled);
        inheritBoolean(meta, "alwaysSearchNaverBrave",
                uiReq.getAlwaysSearchNaverBrave(), uiReq::setAlwaysSearchNaverBrave);
        inheritBoolean(meta, "precisionSearch", uiReq.getPrecisionSearch(), uiReq::setPrecisionSearch);

        if (uiReq.getSearchScopes() != null && !uiReq.getSearchScopes().isEmpty()) {
            meta.put("searchScopes", uiReq.getSearchScopes());
        } else if (meta.containsKey("searchScopes")) {
            Object stored = meta.get("searchScopes");
            if (stored instanceof List<?> scopes && scopes.stream().allMatch(String.class::isInstance)) {
                uiReq.setSearchScopes(scopes.stream().map(String.class::cast).toList());
            } else if (stored != null) {
                traceSuppressedMergeSkipped(log, "search_scopes_restore", session,
                        new IllegalArgumentException("search_scopes_not_string_list"));
            }
        }

        // Omission inherits the session choice; explicit values keep MemoryMode's own fallback semantics.
        if (uiReq.getMemoryMode() != null) {
            meta.put("memoryMode", uiReq.getMemoryMode());
        } else if (meta.get("memoryMode") instanceof String memoryMode) {
            uiReq.setMemoryMode(memoryMode);
        }

        if (uiReq.getProfile() != null && !uiReq.getProfile().isBlank()) {
            meta.put("profile", uiReq.getProfile());
        } else if (meta.containsKey("profile")) {
            Object v = meta.get("profile");
            if (v != null) {
                uiReq.setProfile(String.valueOf(v));
            }
        }

        if (uiReq.getGuardLevel() != null && !uiReq.getGuardLevel().isBlank()) {
            meta.put("guardLevel", uiReq.getGuardLevel());
        } else if (meta.containsKey("guardLevel")) {
            Object v = meta.get("guardLevel");
            if (v != null) {
                uiReq.setGuardLevel(String.valueOf(v));
            }
        }

        // Session settings document version; unknown legacy keys are preserved above.
        meta.put("schemaVersion", 1);
        return meta;
    }

    private static void inheritNumber(Map<String, Object> meta, String key, Double request,
            java.util.function.Consumer<Double> restore) {
        if (request != null) meta.put(key, request);
        else if (meta.get(key) instanceof Number number && Double.isFinite(number.doubleValue()))
            restore.accept(number.doubleValue());
    }

    private static void inheritBoolean(Map<String, Object> meta, String key, Boolean request,
            java.util.function.Consumer<Boolean> restore) {
        if (request != null) {
            meta.put(key, request);
            return;
        }
        Object candidate = meta.get(key);
        if (candidate instanceof Boolean b) {
            restore.accept(b);
        } else if (candidate instanceof String text
                && ("true".equalsIgnoreCase(text.trim()) || "false".equalsIgnoreCase(text.trim()))) {
            restore.accept(Boolean.parseBoolean(text.trim()));
        }
        // Other scalar shapes stay unrestored; parseBoolean would read them as false.
    }

    private static void traceSuppressedMergeSkipped(Logger log, String stage, ChatSession session, Exception error) {
        if (log == null) {
            return;
        }
        String safeStage = SafeRedactor.traceLabelOrFallback(stage, "unknown");
        String safeErrorType = errorType(error);
        TraceStore.put("chat.sessionMeta.suppressed.stage", safeStage);
        TraceStore.put("chat.sessionMeta.suppressed.errorType", safeErrorType);
        TraceStore.put("chat.sessionMeta.suppressed." + safeStage, true);
        TraceStore.put("chat.sessionMeta.suppressed." + safeStage + ".errorType", safeErrorType);
        String sessionId = session == null ? "" : String.valueOf(session.getId());
        log.debug("Session meta merge skipped stage={} sessionHash={} sessionLength={} errorType={}",
                safeStage,
                SafeRedactor.hashValue(sessionId),
                sessionId.length(),
                safeErrorType);
    }

    private static String errorType(Throwable error) {
        if (error == null) {
            return "unknown";
        }
        return SafeRedactor.traceLabelOrFallback(error.getClass().getSimpleName(), "unknown");
    }

    private static String textOrNull(Object value) {
        if (value == null) {
            return null;
        }
        String text = String.valueOf(value).trim();
        return text.isEmpty() ? null : text;
    }

    private static void inheritPreference(Map<String, Object> meta, String key, String value,
            java.util.function.Consumer<String> restore) {
        Object candidate = value != null ? value : meta.get(key);
        if (candidate instanceof String text) {
            // Validate saved data with the same contract as a current request before restoring it.
            com.example.lms.service.ChatPreferenceService.validate(Map.of(key, text));
            if (value != null) meta.put(key, text); else restore.accept(text);
        }
    }
}
