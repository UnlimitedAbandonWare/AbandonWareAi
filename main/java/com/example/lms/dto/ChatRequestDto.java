package com.example.lms.dto;

import com.example.lms.search.TraceStore;
import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.annotation.JsonAlias;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.annotation.JsonIgnore;
import lombok.*;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import java.util.List;
import java.util.Arrays;
import java.util.Objects;

/**
 * ChatService v7 호환 ChatRequestDto
 */
@Data
@JsonIgnoreProperties(ignoreUnknown = true)
@NoArgsConstructor
@AllArgsConstructor
@Builder(toBuilder = true, builderClassName = "Builder")
public class ChatRequestDto {
        @Builder.Default // null means the caller did not override the server default
        private Boolean useVerification = null;
        /* ────────── ① 필수 프롬프트 ────────── */
        private String message;

        /**
         * Optional system prompt identifier or literal system prompt text.
         * If it looks like an id (e.g. "projection.final"), the server may resolve
         * it against classpath prompt assets (e.g. prompts/system/projection.final.md).
         */
        private String systemPrompt;

        /**
         * Optional trait identifiers that map to additional system-prompt snippets.
         * Typically resolved from classpath resources (e.g. prompts/traits/{id}.md).
         */
        private List<String> traits;
        private List<Message> history;

        /**
         * Optional answer mode: "fact" | "creative" | "balanced".
         * When null or unrecognised, the server falls back to BALANCED.
         */
        private String mode;

        /**
         * Optional memory mode: "full" | "hybrid" | "ephemeral".
         * When null or unrecognised, the server falls back to HYBRID.
         */
        @JsonProperty("memoryMode")
        @JsonAlias({ "memory_mode" })
        private String memoryMode;
        /** Owner-scoped user preferences; never literal system instructions or provider parameters. */
        private String customInstructions;
        private String responseTone;
        private String responseLength;
        private String responseLanguage;

        /* ────────── ② 모델 & 샘플링 ────────── */

        /**
         * Optional requested model id.
         * When null/blank, the server chooses via settings/routing policy.
         * Prefer logical ids like "llmrouter.auto" if enabled.
         */
        private String model;
        /** Frozen Display-only provider hint. Public chat JSON cannot set it. */
        @JsonIgnore
        private String focusReasoningEffort;
        /** Exact manual selection: fail visibly instead of changing provider/model. */
        private Boolean strictModelSelection;
        public boolean isStrictModelSelection() { return Boolean.TRUE.equals(strictModelSelection); }
        private String modelSelectionMode;
        /** Null inherits defaults/session; explicit AUTO remains an override. */
        private com.example.lms.domain.enums.ExecutionMode executionMode;
        @JsonIgnore @Setter(AccessLevel.NONE)
        private transient ChatSettingsSnapshot chatSettingsSnapshot;
        public record ChatSettingsSnapshot(java.util.Map<String, Object> user,
                java.util.Map<String, Object> admin, java.util.Map<String, Object> request,
                java.util.Map<String, Object> factory, String ownerMemoryScope) {
                public ChatSettingsSnapshot(java.util.Map<String, Object> user,
                        java.util.Map<String, Object> admin, java.util.Map<String, Object> request,
                        java.util.Map<String, Object> factory) {
                        this(user, admin, request, factory, null);
                }
                public ChatSettingsSnapshot(java.util.Map<String, Object> user,
                        java.util.Map<String, Object> admin, java.util.Map<String, Object> request) {
                        this(user, admin, request, null);
                }
                public ChatSettingsSnapshot {
                        factory = factory == null ? null : java.util.Map.copyOf(factory);
                }
        }
        public void bindChatSettingsSnapshot(ChatSettingsSnapshot snapshot) {
                if (chatSettingsSnapshot != null) throw new IllegalStateException("settings_already_bound");
                chatSettingsSnapshot = java.util.Objects.requireNonNull(snapshot);
        }
        /** Request preference only; server plan, master flag, scope and shared budget must approve. */
        private boolean contextPreparationRequested;
        @JsonIgnore
        private transient Runnable contextSourceCheck;

        private Double temperature;
        @JsonProperty("top_p")
        private Double topP;
        private Double frequencyPenalty;
        private Double presencePenalty;
        private Integer maxTokens;

        /* ────────── ③ 서비스 스위치 ────────── */
        private Long sessionId; // nullable

        @JsonProperty("sessionId")
        @JsonAlias({ "session_id", "conversationId", "conversation_id" })
        public void setSessionId(Object value) {
                this.sessionId = normalizeSessionId(value);
        }

        private static Long normalizeSessionId(Object value) {
                if (value == null) {
                        return null;
                }
                if (value instanceof Number n) {
                        return n.longValue();
                }
                String raw = String.valueOf(value).trim();
                if (raw.isEmpty()) {
                        return null;
                }
                if (raw.regionMatches(true, 0, "chat-", 0, 5)) {
                        raw = raw.substring(5).trim();
                }
                if (!raw.matches("\\d+")) {
                        return null;
                }
                try {
                        return Long.valueOf(raw);
                } catch (NumberFormatException ignore) {
                        traceSuppressed("chatRequest.sessionId", ignore);
                        return null;
                }
        }

        private static void traceSuppressed(String stage, Throwable ignored) {
                String safeStage = SafeRedactor.traceLabelOrFallback(stage, "unknown");
                String safeErrorType = errorType(ignored);
                TraceStore.put("chat.request.suppressed.stage", safeStage);
                TraceStore.put("chat.request.suppressed.errorType", safeErrorType);
                TraceStore.put("chat.request.suppressed." + safeStage, true);
                TraceStore.put("chat.request.suppressed." + safeStage + ".errorType", safeErrorType);
        }

        private static String errorType(Throwable ignored) {
                if (ignored instanceof NumberFormatException) {
                        return "invalid_number";
                }
                return ignored == null ? "unknown" : ignored.getClass().getSimpleName();
        }
        /**
         * Flag indicating whether vector retrieval (RAG) should be used. When
         * {@code null} the client has not explicitly specified a preference and the
         * controller should fall back to its configured default. This wrapper
         * type allows us to distinguish between an explicit {@code false} and an
         * unspecified value. See ChatApiController.mergeWithSettings() for
         * normalisation logic.
         */
        @JsonProperty("useRag")
        @JsonAlias("use_rag")
        @Builder.Default
        private java.lang.Boolean useRag = null;

        /**
         * Flag indicating whether live or hybrid web search should be executed for
         * this request. As with {@link #useRag}, a {@code null} value means the
         * client has not set a preference and the server should defer to its
         * defaults. When the user explicitly turns on web search this field is
         * set to {@code true} and the {@link #webSearchExplicit} flag is also
         * flipped to {@code true} via the setter.
         */
        @JsonProperty("useWebSearch")
        @JsonAlias("use_web_search")
        @Builder.Default
        private java.lang.Boolean useWebSearch = null;

        /** Main-only opt-in; null inherits session/user defaults, false is explicit OFF. */
        @Builder.Default
        private Boolean googleSearchRescueEnabled = null;

        /** Preserve the existing Workflow's primitive guard without losing nullable wire intent. */
        public boolean isGoogleSearchRescueEnabled() {
                return Boolean.TRUE.equals(googleSearchRescueEnabled);
        }

        /** Main-only opt-in; null inherits session/user defaults, false is explicit OFF. */
        @Builder.Default
        private Boolean alwaysSearchNaverBrave = null;

        /** Preserve the existing Workflow's primitive guard without losing nullable wire intent. */
        public boolean isAlwaysSearchNaverBrave() {
                return Boolean.TRUE.equals(alwaysSearchNaverBrave);
        }

        /** true → RAG 단독 실행 / false → 컨텍스트 주입 */
        private Boolean ragStandalone;

        @Builder.Default
        private boolean useAdaptive = false;
        @Builder.Default
        private boolean autoTranslate = false;
        /**
         * When {@code true} the assistant should refine its answer by performing
         * additional grammar and style polishing. A {@code null} value indicates
         * that the client has not specified a preference. This wrapper type
         * mirrors the flags for retrieval features.
         */
        @Builder.Default
        private java.lang.Boolean polish = null;

        /**
         * Optional RAG answer policy: {@code "adaptive"} (default) permits a safe
         * general answer when retrieval produced no usable evidence;
         * {@code "evidence_only"} keeps a scoped shortfall/failure notice instead
         * of substituting a fact answer. A {@code null} value means the client did
         * not specify a preference and the server default applies.
         */
        @Builder.Default
        private String ragAnswerPolicy = null;

        /**
         * When true the chat pipeline will generate a structured summary of the
         * assistant's final answer (TL;DR, key points and action items) using
         * Gemini. The summary will be saved to long-term memory and emitted
         * to the front-end via SSE. Defaults to false.
         */
        @Builder.Default
        private boolean understandingEnabled = false;

        /*
         * Indicates the origin of the user's input. When the
         * client submits a request generated via the Web Speech API,
         * this field should be set to "voice". For all other inputs
         * (typed text or programmatic requests) it defaults to
         * "text". Downstream services can use this hint to adjust
         * query correction or disambiguation strategies.
         */
        @Builder.Default
        private String inputType = "text";

        /** Optional client declaration only; never ownership, authorization, routing or hardware proof. */
        public enum ClientSurface {
                EVEN_G2;

                @com.fasterxml.jackson.annotation.JsonCreator(mode = com.fasterxml.jackson.annotation.JsonCreator.Mode.DELEGATING)
                public static ClientSurface fromJson(Object value) {
                        if ("EVEN_G2".equals(value)) return EVEN_G2;
                        throw new IllegalArgumentException("unsupported_client_surface");
                }
        }
        private ClientSurface clientSurface;

        /* ────────── ④ 토큰 한도 ────────── */
        @Builder.Default
        private Integer maxMemoryTokens = 7_500;
        @Builder.Default
        private Integer maxRagTokens = 5_000;

        /*
         * ────────── ⑤ 검색 모드 ──────────
         *
         * Controls how the backend performs web search. When set to AUTO (default)
         * the system will decide dynamically whether to execute a web query based on
         * the question complexity and the assistant’s own analysis. OFF disables
         * live web search entirely. FORCE_LIGHT performs a single lightweight
         * search with a short snippet limit, while FORCE_DEEP runs a full multi-step
         * search with self-ask decomposition and verification. This field is
         * independent of the existing retrieval.mode setting and gives the user
         * explicit control over the search plugin. See {@link
         * com.example.lms.gptsearch.dto.SearchMode} for mode definitions.
         */
        @JsonProperty("searchMode")
        @Getter(AccessLevel.NONE)
        private com.example.lms.gptsearch.dto.SearchMode searchMode;

        public com.example.lms.gptsearch.dto.SearchMode getSearchMode() {
                return searchMode == null ? com.example.lms.gptsearch.dto.SearchMode.AUTO : searchMode;
        }

        /** Keep omission distinct from an explicit AUTO without exposing a nullable effective mode. */
        @JsonIgnore
        public boolean isSearchModeExplicit() {
                return searchMode != null;
        }

        /**
         * Optional list of preferred web search providers. When null or empty the
         * system will choose from the providers configured for the entry point.
         * Clients can specify provider IDs supported by that entry point.
         * This attribute is ignored when searchMode is OFF.
         */
        @JsonProperty("webProviders")
        @Builder.Default
        private java.util.List<String> webProviders = java.util.Arrays.asList("NAVER", "BRAVE");

        /* ────────── ⑤ 검색 개수(top-k) ────────── */
        /** 프런트 슬라이더로 넘어오는 웹 스니펫 개수(네이버 display와 동기) */
        @JsonProperty("webTopK")
        @Builder.Default
        private Integer webTopK = 8;

        /**
         * 검색 쿼리 개수/확장 힌트 (UAW Autolearn 등에서 활용).
         * 기본값 0 → 시스템 기본 동작.
         */
        @JsonProperty("searchQueries")
        @Builder.Default
        private Integer searchQueries = 0;

        /*
         * ───── 축적 검색 모드 ─────
         *
         * When true the web retrieval layer will perform a broad "accumulation" search.
         * In accumulation mode the system will fan out to all available providers,
         * disable strict domain filtering and apply a looser relatedness cutoff on
         * full page content. This setting is only honoured when web search is
         * enabled (useWebSearch=true) and precision search is requested. Defaults
         * to false.
         */
        @JsonProperty("accumulation")
        @Builder.Default
        private Boolean accumulation = false;

        /**
         * Optional list of role or source scope hints. Clients may specify
         * categories such as "OFFICIAL", "WIKI", "NEWS" or "BLOG" to bias the
         * search providers or ranking heuristics. When null or empty no
         * additional scope hints are applied. The list is passed verbatim to
         * downstream handlers via the query metadata.
         */
        @JsonProperty("roleScope")
        @Builder.Default
        private java.util.List<String> roleScope = null;

        /**
         * Optional domain allowlist profile name. When specified and the
         * {@code officialSourcesOnly} flag is true, the web search handler will
         * restrict results to the domains associated with the given profile.
         * Common profile names include "official" (the default government and
         * academic whitelist) and "jul14" (a relaxed allowlist including
         * popular blogs and forums). When null no specific profile is
         * selected and the handler falls back to the default profile defined
         * in the application configuration.
         */
        @JsonProperty("domainProfile")
        private String domainProfile;

        /*
         * Advanced retrieval controls
         *
         * If true, the retrieval layer should filter results to only those
         * originating from trusted, official domains. The list of official
         * domains is configured via the property `search.official.domains`.
         * When false or null, all domains are considered and ranked.
         */
        @Builder.Default
        private Boolean officialSourcesOnly = false;

        /**
         * User-selected search scopes. Allowed values include "web" to
         * enable live/hybrid web search and "documents" to enable vector
         * database retrieval. When the list is null or empty, both
         * retrieval modes are assumed enabled. The frontend encodes this
         * field as a JSON array of strings.
         */
        @Builder.Default
        private java.util.List<String> searchScopes = java.util.Collections.emptyList();

        /**
         * 정밀 검색(대용량 웹 스캔) 실행 여부. When true the web search layer will
         * retrieve the full bodies of the top N results and combine them into
         * a single context for summarization. Defaults to false.
         */
        @Builder.Default
        private Boolean precisionSearch = null;

        /**
         * 정밀 검색 시 스캔할 URL 개수. If null, the system will fall back to
         * the standard {@code webTopK} value or a default of 10. Only used
         * when {@code precisionSearch} is true.
         */
        private Integer precisionTopK;

        /**
         * Optional base64 encoded image payload. If provided, downstream
         * services may invoke multimodal models to extract information
         * from the image. The payload should not include any data URI
         * prefix (e.g., "data:image/png;base64,") and consist solely of
         * the raw base64 data. When null, no image was attached.
         */
        private String imageBase64;

        /**
         * Optional MIME type for {@link #imageBase64}. The public request guard
         * accepts only the bounded image allowlist.
         */
        @JsonProperty("imageMediaType")
        @JsonAlias("image_media_type")
        private String imageMediaType;

        /**
         * Optional source identifier for a single-image snapshot request.
         * When non-null (e.g. "fold_camera", "file_pick"), the server treats this
         * as an explicit vision request and preserves the image through the
         * pipeline regardless of the global conversation.harmony.mode setting.
         */
        @JsonProperty("snapshotSource")
        @JsonAlias("snapshot_source")
        private String snapshotSource;

        /**
         * source 키로 묶인 추가 스냅샷 이미지 목록(최대 2장). 비어 있으면 단일
         * {@link #imageBase64} 경로를 그대로 쓴다. 첫 번째 이미지는 하위호환을 위해
         * imageBase64/imageMediaType에도 그대로 담긴다.
         */
        @JsonProperty("images")
        private List<ImageAttachment> images;

        /** source 키로 묶인 스냅샷 이미지 한 장 — source는 기존 allowlist(watch|phone|glasses)다. */
        public record ImageAttachment(String source,String imageBase64,String imageMediaType){
                public String resolvedMediaType(){
                        return imageMediaType==null||imageMediaType.isBlank()
                                ?"image/png"
                                :imageMediaType.trim().toLowerCase(java.util.Locale.ROOT);
                }
        }

        @JsonIgnore
        public String resolvedImageMediaType() {
                return imageMediaType == null || imageMediaType.isBlank()
                                ? "image/png"
                                : imageMediaType.trim().toLowerCase(java.util.Locale.ROOT);
        }

        /** Optional list of attachment IDs associated with this message */
        private java.util.List<String> attachmentIds;
        /** Explicit consent for this request's used attachments; omitted means no graph collection. */
        private Boolean attachmentGraphConsent;
        @JsonIgnore @Getter(AccessLevel.NONE) @Setter(AccessLevel.NONE)
        private transient java.util.List<com.example.lms.service.rag.graph.KgChunk.SourceRef> usedAttachmentSources;
        @JsonIgnore
        public java.util.List<com.example.lms.service.rag.graph.KgChunk.SourceRef> getUsedAttachmentSources(){
                return usedAttachmentSources==null?java.util.List.of():usedAttachmentSources;
        }
        public void bindUsedAttachmentSources(java.util.List<com.example.lms.service.rag.graph.KgChunk.SourceRef> sources){
                usedAttachmentSources=java.util.List.copyOf(sources);
        }

        /**
         * Server-bound identity used only to authorize attachment document reads.
         * It is never accepted from or returned to the wire.
         */
        @JsonIgnore
        @Getter(AccessLevel.NONE)
        @Setter(AccessLevel.NONE)
        private transient AttachmentOwnerIdentity attachmentOwnerIdentity;

        @JsonIgnore @Getter(AccessLevel.NONE) @Setter(AccessLevel.NONE)
        private transient String verifiedRequestOwnerHash;
        @JsonIgnore public String getVerifiedRequestOwnerHash() { return verifiedRequestOwnerHash; }
        public void bindVerifiedRequestOwner(AttachmentOwnerIdentity identity) {
                String hash=Objects.requireNonNull(identity).hash();
                if (verifiedRequestOwnerHash != null && !verifiedRequestOwnerHash.equals(hash))
                        throw new IllegalStateException("request_owner_already_bound");
                verifiedRequestOwnerHash=hash;
                if (attachmentOwnerIdentity == null && attachmentIds != null && !attachmentIds.isEmpty()) {
                        bindAttachmentOwnerIdentity(identity);
                }
        }

        @JsonIgnore @Getter(AccessLevel.NONE) @Setter(AccessLevel.NONE)
        private transient com.example.lms.llm.gateway.LlmRouteDecision mainRouteDecision;
        @JsonIgnore
        public com.example.lms.llm.gateway.LlmRouteDecision getMainRouteDecision() { return mainRouteDecision; }
        public void bindMainRouteDecision(com.example.lms.llm.gateway.LlmRouteDecision decision) {
                if (mainRouteDecision != null && !mainRouteDecision.equals(decision))
                        throw new IllegalStateException("main_route_already_bound");
                mainRouteDecision = Objects.requireNonNull(decision);
        }

        @JsonIgnore @ToString.Exclude @Getter(AccessLevel.NONE) @Setter(AccessLevel.NONE)
        private transient String continuedWebQuery;

        @JsonIgnore
        public String getContinuedWebQuery() {
                return continuedWebQuery;
        }

        public void bindContinuedWebQuery(String query) {
                continuedWebQuery = query;
        }

        @JsonIgnore
        public AttachmentOwnerIdentity getAttachmentOwnerIdentity() {
                return attachmentOwnerIdentity;
        }

        public void bindAttachmentOwnerIdentity(AttachmentOwnerIdentity ownerIdentity) {
                this.attachmentOwnerIdentity = Objects.requireNonNull(ownerIdentity, "ownerIdentity");
        }

        /** Server authorization only; public session IDs and metadata cannot grant graph access. */
        @JsonIgnore
        @Getter(AccessLevel.NONE)
        @Setter(AccessLevel.NONE)
        private transient com.example.lms.service.rag.graph.GeneralGraphScope generalGraphScope;

        @JsonIgnore
        public com.example.lms.service.rag.graph.GeneralGraphScope getGeneralGraphScope() {
                return generalGraphScope;
        }

        public void bindGeneralGraphScope(com.example.lms.service.rag.graph.GeneralGraphScope scope) {
                this.generalGraphScope = scope;
        }

        /* ───── Jackson Setter : 부작용 제거 ───── */
        /**
         * Set whether to enable RAG (vector retrieval).
         *
         * The previous implementation implicitly enabled the web search flag
         * whenever RAG was turned on. This coupling caused the web search
         * toggle to flip on unexpectedly whenever the client enabled RAG.
         * To honour the user's explicit intent, the setter now only updates
         * the {@code useRag} field and does not modify {@code useWebSearch}.
         *
         * @param useRag true to enable retrieval via the vector database, false
         *               otherwise
         */
        public void setUseRag(java.lang.Boolean useRag) {
                // Assign the wrapper field directly. Do not toggle web search implicitly.
                this.useRag = useRag;
        }

        public void setUseWebSearch(java.lang.Boolean useWebSearch) {
                this.useWebSearch = useWebSearch;
                // When the caller explicitly sets a value (even null), mark the explicit flag
                // accordingly.
                this.webSearchExplicit = (useWebSearch != null);
        }

        /**
         * Indicates that the client explicitly toggled the web search flag. This is
         * an intent marker only; the actual {@code useWebSearch} value may be true or
         * false and must not be coerced from this marker alone.
         * A {@code null} value denotes that the client did not specify the
         * web search toggle. This flag is not serialised to the front end.
         */
        @Getter(AccessLevel.NONE)
        @Setter(AccessLevel.NONE)
        @Builder.Default
        private transient java.lang.Boolean webSearchExplicit = null;

        /**
         * Server-only snapshot of the nullable retrieval flags before defaults or
         * policy caps are applied. It intentionally carries no query or evidence.
         */
        @JsonIgnore
        @Setter(AccessLevel.NONE)
        private transient RetrievalRequestIntent retrievalRequestIntent;

        public record RetrievalRequestIntent(Boolean webSearch, Boolean rag) {
        }

        /**
         * Guard/profile mode for this request (e.g. SAFE, BRAVE, ZERO_BREAK, WILD).
         * Optional; when null the server may derive a profile from plan or defaults.
         */
        private String profile;

        /**
         * Guard level hint controlling safety gates (e.g. HIGH, NORMAL, LOW).
         */
        private String guardLevel;

        /**
         * Memory profile for the session (e.g. STRICT, BALANCED, CREATIVE).
         * When null, the server will use the default profile.
         */
        private com.example.lms.domain.enums.MemoryProfile memoryProfile;

        /*
         * ----------------------------------------------------------------------
         * Custom getters preserve existing call-site names for nullable flags.
         * Verification intentionally keeps null so the server default can apply;
         * the other boolean-style getters continue treating null as false.
         */

        /**
         * Return the raw verification preference. Null means the caller omitted it.
         *
         * @return explicit true/false, or null to use the server default
         */
        public Boolean getUseVerification() {
                return this.useVerification;
        }

        public boolean isUseVerification() {
                return Boolean.TRUE.equals(this.useVerification);
        }

        /**
         * Return whether vector retrieval is enabled. This returns
         * {@code true} only when the {@link #useRag} field is {@link Boolean#TRUE}.
         *
         * @return true if useRag is explicitly true; otherwise false
         */
        public boolean isUseRag() {
                return java.lang.Boolean.TRUE.equals(this.useRag);
        }

        // Server-side only (controller/builder). Keep it out of JSON payloads.
        @JsonIgnore
        public java.lang.Boolean getWebSearchExplicit() {
                return this.webSearchExplicit;
        }

        /**
         * Return whether web search is enabled. This returns {@code true}
         * only when {@link #useWebSearch} is {@link Boolean#TRUE}.
         *
         * @return true when web search is enabled
         */
        public boolean isUseWebSearch() {
                return java.lang.Boolean.TRUE.equals(this.useWebSearch);
        }

        /**
         * Indicate whether answer polishing has been requested. When the
         * {@link #polish} flag is {@code null} or {@code false} this returns
         * {@code false}.
         *
         * @return true if polish is explicitly true
         */
        public boolean isPolish() {
                return java.lang.Boolean.TRUE.equals(this.polish);
        }

        /**
         * Returns whether the client explicitly toggled web search. When
         * {@code true} the controller will override configured defaults.
         *
         * @return true if the client explicitly set the web search flag
         */
        public boolean isWebSearchExplicit() {
                return java.lang.Boolean.TRUE.equals(this.webSearchExplicit);
        }

        /* ────────── ⑤ 대화 이력 DTO ────────── */
        @Data
        @NoArgsConstructor
        @AllArgsConstructor
        @lombok.Builder
        public static class Message {
                private String role;
                private String content;
        }

        private String normalizeModelId(String modelId) {
                if (modelId == null || modelId.isBlank())
                        return null; // delegate to routing/config
                return modelId.trim();
        }

}
