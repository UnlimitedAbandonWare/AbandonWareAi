package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.rag.content.Content;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import java.util.function.Function;

/**
 * Thin orchestration facade.
 * <p>
 * The heavy pipeline lives in {@link ChatWorkflow}. This class exists to keep
 * the
 * public surface stable for controllers and to provide a compact, compile-time
 * visible
 * API (incl. {@link ChatResult}) while avoiding a God-class.
 */
@Service
@RequiredArgsConstructor
public class ChatService {

    private final ChatWorkflow workflow;
    private final java.util.concurrent.atomic.AtomicReference<Function<String,
            java.util.function.Consumer<AcceptedSyncDelivery.Accepted>>> acceptedSyncTarget =
            new java.util.concurrent.atomic.AtomicReference<>();

    /** Register the existing display component for its lifecycle, with capacity one. */
    public boolean registerAcceptedSyncTarget(Function<String,
            java.util.function.Consumer<AcceptedSyncDelivery.Accepted>> target) {
        return target != null && (acceptedSyncTarget.compareAndSet(null, target) || acceptedSyncTarget.get() == target);
    }

    /** Retire only this exact component's callback; a replacement cannot be removed. */
    public void unregisterAcceptedSyncTarget(Function<String,
            java.util.function.Consumer<AcceptedSyncDelivery.Accepted>> target) {
        acceptedSyncTarget.compareAndSet(target, null);
    }

    /** Snapshot an already active same-owner target before the existing generation. */
    public AcceptedSyncDelivery acceptedSyncDelivery(String owner, boolean syncSurface,
                                                     reactor.core.scheduler.Scheduler scheduler) {
        java.util.function.Consumer<AcceptedSyncDelivery.Accepted> target = null;
        var registration = acceptedSyncTarget.get();
        try {
            if (syncSurface && registration != null) target = registration.apply(owner);
        } catch (RuntimeException unavailable) {
            org.slf4j.LoggerFactory.getLogger(ChatService.class).debug("accepted sync target unavailable");
        }
        return new AcceptedSyncDelivery(target, scheduler);
    }

    public ChatResult continueChat(ChatRequestDto req) {
        noteCitationIntent(req);
        return workflow.continueChat(req);
    }

    public ChatResult continueChat(ChatRequestDto req, Function<String, List<String>> externalCtxProvider) {
        noteCitationIntent(req);
        return workflow.continueChat(req, failSoftContextProvider(externalCtxProvider));
    }

    /** Internal owner-checked context path deliberately bypasses the response cache. */
    public ChatResult continueChat(ChatRequestDto req, Function<String,List<String>> externalCtxProvider,ChatConversationContext context) {
        noteCitationIntent(req);
        return workflow.continueChat(req,failSoftContextProvider(externalCtxProvider),context);
    }

    private static void noteCitationIntent(ChatRequestDto req) {
        if (req != null && "STRICT".equalsIgnoreCase(req.getMode())) {
            ChatRunExecutionContext.requireStrictCitations();
        }
    }

    /**
     * Fail-soft adapter for external context providers (search plugin bridge).
     * Empty results, null returns, timeouts and provider errors degrade to an
     * empty context so a retrieval outage cannot fail the whole request;
     * cancellation still propagates. A {@link ChatWorkflow.WebEvidenceSupplier}
     * keeps its typed evidence channel so the workflow's instanceof
     * discrimination and Content metadata survive the wrap.
     */
    private static Function<String, List<String>> failSoftContextProvider(
            Function<String, List<String>> provider) {
        if (provider == null) {
            return null;
        }
        if (provider instanceof ChatWorkflow.WebEvidenceSupplier supplier) {
            return new ChatWorkflow.WebEvidenceSupplier() {
                @Override
                public List<Content> evidence(String query) {
                    try {
                        List<Content> supplied = supplier.evidence(query);
                        if (supplied == null) {
                            return List.of();
                        }
                        List<Content> sanitized = new java.util.ArrayList<>(supplied.size());
                        for (Content item : supplied) {
                            try {
                                if (item != null && item.textSegment() != null) {
                                    sanitized.add(item);
                                }
                            } catch (RuntimeException badElement) {
                            }
                        }
                        return java.util.Collections.unmodifiableList(sanitized);
                    } catch (java.util.concurrent.CancellationException cancelled) {
                        throw cancelled;
                    } catch (RuntimeException failure) {
                        org.slf4j.LoggerFactory.getLogger(ChatService.class).debug(
                                "web evidence supplier soft-fallback engaged: {}",
                                failure.getClass().getSimpleName());
                        return List.of();
                    }
                }

                @Override
                public List<String> apply(String query) {
                    try {
                        List<String> texts = new java.util.ArrayList<>();
                        for (Content item : evidence(query)) {
                            try {
                                String text = item.textSegment().text();
                                if (text != null) {
                                    texts.add(text);
                                }
                            } catch (RuntimeException badElement) {
                            }
                        }
                        return texts;
                    } catch (java.util.concurrent.CancellationException cancelled) {
                        throw cancelled;
                    } catch (RuntimeException failure) {
                        org.slf4j.LoggerFactory.getLogger(ChatService.class).debug(
                                "web evidence apply soft-fallback engaged: {}",
                                failure.getClass().getSimpleName());
                        return List.of();
                    }
                }

                @Override
                public boolean priorTurnEvidence() {
                    try {
                        return supplier.priorTurnEvidence();
                    } catch (java.util.concurrent.CancellationException cancelled) {
                        throw cancelled;
                    } catch (RuntimeException failure) {
                        org.slf4j.LoggerFactory.getLogger(ChatService.class).debug(
                                "web evidence prior-turn flag soft-fallback engaged: {}",
                                failure.getClass().getSimpleName());
                        return false;
                    }
                }

                @Override
                public Function<String, List<String>> freshSearchFallback() {
                    return failSoftContextProvider(supplier.freshSearchFallback());
                }
            };
        }
        return query -> {
            try {
                List<String> supplied = provider.apply(query);
                return supplied == null ? List.of() : supplied;
            } catch (java.util.concurrent.CancellationException cancelled) {
                throw cancelled;
            } catch (RuntimeException failure) {
                org.slf4j.LoggerFactory.getLogger(ChatService.class).debug(
                        "external context provider soft-fallback engaged: {}",
                        failure.getClass().getSimpleName());
                return List.of();
            }
        };
    }

    /** Keeps the producing mode on this result only, across the list-based workflow contract. */
    public static List<String> scopedPrefetch(List<String> snippets, com.example.lms.gptsearch.dto.SearchMode mode) {
        return snippets == null || snippets.isEmpty() ? List.of() : new ScopedPrefetch(snippets, mode);
    }

    static final class ScopedPrefetch extends java.util.AbstractList<String> {
        private final List<String> snippets;
        final com.example.lms.gptsearch.dto.SearchMode mode;

        private ScopedPrefetch(List<String> snippets, com.example.lms.gptsearch.dto.SearchMode mode) {
            this.snippets = java.util.Collections.unmodifiableList(new java.util.ArrayList<>(snippets));
            this.mode = mode;
        }

        @Override public String get(int index) { return snippets.get(index); }
        @Override public int size() { return snippets.size(); }
    }

    public ChatResult ask(String userMsg) {
        return workflow.ask(userMsg);
    }

    /** Called by /api/chat/cancel */
    public void cancelSession(Long sessionId) {
        workflow.cancelSession(sessionId);
    }

    /**
     * Build a composite cache key from a chat request.
     * <p>
     * Kept here because the cache SpEL expression references this class.
     */
    public static String cacheKey(ChatRequestDto req) {
        if (req == null)
            return "";

        MessageDigest digest = sha256();
        appendFingerprint(digest, "verifiedRequestOwnerHash", req.getVerifiedRequestOwnerHash());
        appendFingerprint(digest, "message", req.getMessage());
        appendFingerprint(digest, "systemPrompt", req.getSystemPrompt());
        appendFingerprint(digest, "traits", req.getTraits());
        appendFingerprint(digest, "history", req.getHistory());
        appendFingerprint(digest, "mode", req.getMode());
        appendFingerprint(digest, "memoryMode", req.getMemoryMode());
        appendFingerprint(digest, "customInstructions", req.getCustomInstructions());
        appendFingerprint(digest, "responseTone", req.getResponseTone());
        appendFingerprint(digest, "responseLength", req.getResponseLength());
        appendFingerprint(digest, "responseLanguage", req.getResponseLanguage());
        appendFingerprint(digest, "model", req.getModel());
        appendFingerprint(digest, "strictModelSelection", req.getStrictModelSelection());
        appendFingerprint(digest, "modelSelectionMode", req.getModelSelectionMode());
        appendFingerprint(digest, "executionMode", req.getExecutionMode());
        appendFingerprint(digest, "temperature", req.getTemperature());
        appendFingerprint(digest, "topP", req.getTopP());
        appendFingerprint(digest, "frequencyPenalty", req.getFrequencyPenalty());
        appendFingerprint(digest, "presencePenalty", req.getPresencePenalty());
        appendFingerprint(digest, "maxTokens", req.getMaxTokens());
        appendFingerprint(digest, "sessionId", req.getSessionId());
        appendFingerprint(digest, "useRag", req.getUseRag());
        appendFingerprint(digest, "useWebSearch", req.getUseWebSearch());
        appendFingerprint(digest, "useVerification", req.getUseVerification());
        appendFingerprint(digest, "ragStandalone", req.getRagStandalone());
        appendFingerprint(digest, "ragAnswerPolicy", req.getRagAnswerPolicy());
        appendFingerprint(digest, "useAdaptive", req.isUseAdaptive());
        appendFingerprint(digest, "autoTranslate", req.isAutoTranslate());
        appendFingerprint(digest, "polish", req.getPolish());
        appendFingerprint(digest, "understandingEnabled", req.isUnderstandingEnabled());
        appendFingerprint(digest, "inputType", req.getInputType());
        appendFingerprint(digest, "maxMemoryTokens", req.getMaxMemoryTokens());
        appendFingerprint(digest, "maxRagTokens", req.getMaxRagTokens());
        appendFingerprint(digest, "searchMode", req.getSearchMode());
        appendFingerprint(digest, "webProviders", req.getWebProviders());
        appendFingerprint(digest, "alwaysSearchNaverBrave", req.getAlwaysSearchNaverBrave());
        appendFingerprint(digest, "webTopK", req.getWebTopK());
        appendFingerprint(digest, "searchQueries", req.getSearchQueries());
        appendFingerprint(digest, "accumulation", req.getAccumulation());
        appendFingerprint(digest, "roleScope", req.getRoleScope());
        appendFingerprint(digest, "domainProfile", req.getDomainProfile());
        appendFingerprint(digest, "officialSourcesOnly", req.getOfficialSourcesOnly());
        appendFingerprint(digest, "searchScopes", req.getSearchScopes());
        appendFingerprint(digest, "precisionSearch", req.getPrecisionSearch());
        appendFingerprint(digest, "precisionTopK", req.getPrecisionTopK());
        appendFingerprint(digest, "imageBase64", req.getImageBase64());
        appendFingerprint(digest, "attachmentIds", req.getAttachmentIds());
        appendFingerprint(digest, "webSearchExplicit", req.getWebSearchExplicit());
        ChatRequestDto.RetrievalRequestIntent intent = req.getRetrievalRequestIntent();
        appendFingerprint(digest, "retrievalIntent.webSearch", intent == null ? null : intent.webSearch());
        appendFingerprint(digest, "retrievalIntent.rag", intent == null ? null : intent.rag());
        appendFingerprint(digest, "profile", req.getProfile());
        appendFingerprint(digest, "guardLevel", req.getGuardLevel());
        appendFingerprint(digest, "memoryProfile", req.getMemoryProfile());

        String messageHash = SafeRedactor.hash12(req.getMessage());
        return "chat:v3:" + (messageHash == null ? "none" : messageHash)
                + ":" + HexFormat.of().formatHex(digest.digest());
    }

    /**
     * Only server-owned stateless requests with explicit execution choices may reuse a response.
     * Revision-dependent contexts bypass this cache because the DTO carries no durable source/config revision.
     */
    public static boolean isCacheSafe(ChatRequestDto req) {
        if (req == null
                || req.getVerifiedRequestOwnerHash() == null
                || req.getVerifiedRequestOwnerHash().isBlank()
                || req.getChatSettingsSnapshot() != null
                || req.getContextSourceCheck() != null
                || req.getGeneralGraphScope() != null
                || req.getMainRouteDecision() != null
                || !req.getUsedAttachmentSources().isEmpty()
                || req.isContextPreparationRequested()
                || req.getSessionId() != null
                || req.getModel() == null
                || req.getModel().isBlank()
                || req.getMode() == null
                || req.getMode().isBlank()
                || !"ephemeral".equalsIgnoreCase(String.valueOf(req.getMemoryMode()).trim())
                || req.getTemperature() == null
                || req.getTopP() == null
                || req.getFrequencyPenalty() == null
                || req.getPresencePenalty() == null
                || req.getMaxTokens() == null
                || !Boolean.FALSE.equals(req.getUseRag())
                || !Boolean.FALSE.equals(req.getUseWebSearch())
                || !Boolean.FALSE.equals(req.getUseVerification())
                || req.isUnderstandingEnabled()
                || (req.getHistory() != null && !req.getHistory().isEmpty())
                || (req.getAttachmentIds() != null && !req.getAttachmentIds().isEmpty())
                || (req.getImageBase64() != null && !req.getImageBase64().isBlank())) {
            return false;
        }

        ChatRequestDto.RetrievalRequestIntent intent = req.getRetrievalRequestIntent();
        return intent == null
                || (Boolean.FALSE.equals(intent.webSearch()) && Boolean.FALSE.equals(intent.rag()));
    }

    private static MessageDigest sha256() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 unavailable", error);
        }
    }

    private static void appendFingerprint(MessageDigest digest, String name, Object value) {
        appendToken(digest, name);
        if (value == null) {
            appendToken(digest, "<null>");
            return;
        }
        if (value instanceof Iterable<?> values) {
            appendToken(digest, "<list>");
            int index = 0;
            for (Object item : values) {
                appendFingerprint(digest, Integer.toString(index++), item);
            }
            appendToken(digest, "</list>");
            return;
        }
        if (value instanceof ChatRequestDto.Message message) {
            appendToken(digest, "<message>");
            appendFingerprint(digest, "role", message.getRole());
            appendFingerprint(digest, "content", message.getContent());
            appendToken(digest, "</message>");
            return;
        }
        appendToken(digest, value instanceof Enum<?> enumValue ? enumValue.name() : String.valueOf(value));
    }

    private static void appendToken(MessageDigest digest, String token) {
        byte[] bytes = token.getBytes(StandardCharsets.UTF_8);
        int length = bytes.length;
        digest.update((byte) (length >>> 24));
        digest.update((byte) (length >>> 16));
        digest.update((byte) (length >>> 8));
        digest.update((byte) length);
        digest.update(bytes);
    }
}
