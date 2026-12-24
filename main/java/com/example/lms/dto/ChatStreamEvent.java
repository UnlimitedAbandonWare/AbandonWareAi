package com.example.lms.dto;

import com.example.lms.trace.SafeRedactor;
import com.example.lms.service.guard.PIISanitizer;
import com.example.lms.service.rag.fusion.RrfScoreBreakdown;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * SSE event payload.
 *
 * <p>Event types are intentionally separated by signal ownership: status drives
 * the status line, evidence drives the evidence rail, trace drives operator
 * diagnostics, and scoreDelta drives normalized drawdown cards. Each typed
 * signal carries only the unit/range that its UI owner renders; raw queries,
 * snippets, keys, owner tokens, Authorization headers, and environment values
 * must stay out of this DTO.</p>
 */
public record ChatStreamEvent(
        String type,
        String data,
        String html,
        String modelUsed,
        Boolean ragUsed,
        Long sessionId,
        String answerMode,
        Long traceTurnId,
        LearningContextMetadata learningContext,
        List<RagEvidenceMetadata> evidence,
        StatusSignal statusSignal,
        TraceSignal traceSignal,
        ScoreDeltaSignal scoreDelta,
        PipelineSnapshot pipelineSnapshot,
        DebugFxSignal debugFxSignal,
        List<TransformerBlockSignal> transformerBlocks,
        SelectionEntropySignal selectionEntropySignal,
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        ChatResponseDto.GenerationTermination generationTermination,
        @com.fasterxml.jackson.annotation.JsonUnwrapped GenerationObservation observation,
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        String evidenceHint,
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult googleSearchRescue,
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        ChatResponseDto.AnswerPersistence answerPersistence,
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        ExecutionEventSignal executionEvent
) {
        public ChatStreamEvent(String type, String data, String html, String modelUsed, Boolean ragUsed,
                Long sessionId, String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence, StatusSignal statusSignal, TraceSignal traceSignal,
                ScoreDeltaSignal scoreDelta, PipelineSnapshot pipelineSnapshot, DebugFxSignal debugFxSignal,
                List<TransformerBlockSignal> transformerBlocks, SelectionEntropySignal selectionEntropySignal,
                ChatResponseDto.GenerationTermination generationTermination, GenerationObservation observation,
                String evidenceHint, com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult googleSearchRescue,
                ChatResponseDto.AnswerPersistence answerPersistence) {
                this(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext,
                        evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, generationTermination, observation,
                        evidenceHint, googleSearchRescue, answerPersistence, null);
        }

        public ChatStreamEvent(String type, String data, String html, String modelUsed, Boolean ragUsed,
                Long sessionId, String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence, StatusSignal statusSignal, TraceSignal traceSignal,
                ScoreDeltaSignal scoreDelta, PipelineSnapshot pipelineSnapshot, DebugFxSignal debugFxSignal,
                List<TransformerBlockSignal> transformerBlocks, SelectionEntropySignal selectionEntropySignal,
                ChatResponseDto.GenerationTermination generationTermination, GenerationObservation observation,
                String evidenceHint, com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult googleSearchRescue) {
                this(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext,
                        evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, generationTermination, observation,
                        evidenceHint, googleSearchRescue, null, null);
        }

        public ChatStreamEvent withAnswerPersistence(ChatResponseDto.AnswerPersistence persistence) {
                return new ChatStreamEvent(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId,
                        learningContext, evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, generationTermination, observation,
                        evidenceHint, googleSearchRescue, persistence, executionEvent);
        }

        public ChatStreamEvent withExecutionEvent(ExecutionEventSignal nextExecutionEvent) {
                return new ChatStreamEvent(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId,
                        learningContext, evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, generationTermination, observation,
                        evidenceHint, googleSearchRescue, answerPersistence, nextExecutionEvent);
        }

        public ChatStreamEvent(String type, String data, String html, String modelUsed, Boolean ragUsed,
                Long sessionId, String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence, StatusSignal statusSignal, TraceSignal traceSignal,
                ScoreDeltaSignal scoreDelta, PipelineSnapshot pipelineSnapshot, DebugFxSignal debugFxSignal,
                List<TransformerBlockSignal> transformerBlocks, SelectionEntropySignal selectionEntropySignal,
                ChatResponseDto.GenerationTermination generationTermination, GenerationObservation observation, String evidenceHint) {
                this(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext,
                        evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, generationTermination, observation, evidenceHint, null);
        }
        public ChatStreamEvent withGoogleSearchRescue(com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult result) {
                return new ChatStreamEvent(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId,
                        learningContext, evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot,
                        debugFxSignal, transformerBlocks, selectionEntropySignal, generationTermination, observation, evidenceHint, result, answerPersistence, executionEvent);
        }
        public ChatStreamEvent(String type, String data, String html, String modelUsed, Boolean ragUsed,
                Long sessionId, String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence, StatusSignal statusSignal, TraceSignal traceSignal,
                ScoreDeltaSignal scoreDelta, PipelineSnapshot pipelineSnapshot, DebugFxSignal debugFxSignal,
                List<TransformerBlockSignal> transformerBlocks, SelectionEntropySignal selectionEntropySignal,
                ChatResponseDto.GenerationTermination generationTermination, GenerationObservation observation) {
                this(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext,
                        evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, generationTermination, observation, null);
        }
        public ChatStreamEvent(String type, String data, String html, String modelUsed, Boolean ragUsed,
                Long sessionId, String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence, StatusSignal statusSignal, TraceSignal traceSignal,
                ScoreDeltaSignal scoreDelta, PipelineSnapshot pipelineSnapshot, DebugFxSignal debugFxSignal,
                List<TransformerBlockSignal> transformerBlocks, SelectionEntropySignal selectionEntropySignal,
                ChatResponseDto.GenerationTermination generationTermination) {
                this(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext,
                        evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, generationTermination, null);
        }
        public ChatStreamEvent withObservation(Map<String, Object> trace) {
                return new ChatStreamEvent(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId,
                        learningContext, evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot,
                        debugFxSignal, transformerBlocks, selectionEntropySignal, generationTermination,
                        GenerationObservation.from(trace), ChatResponseDto.evidenceHintFrom(trace), googleSearchRescue, answerPersistence, executionEvent);
        }
        public ChatStreamEvent(String type, String data, String html, String modelUsed, Boolean ragUsed,
                Long sessionId, String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence, StatusSignal statusSignal, TraceSignal traceSignal,
                ScoreDeltaSignal scoreDelta, PipelineSnapshot pipelineSnapshot, DebugFxSignal debugFxSignal,
                List<TransformerBlockSignal> transformerBlocks, SelectionEntropySignal selectionEntropySignal) {
                this(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext,
                        evidence, statusSignal, traceSignal, scoreDelta, pipelineSnapshot, debugFxSignal,
                        transformerBlocks, selectionEntropySignal, null);
        }

        public static ChatStreamEvent terminal(ChatResponseDto response) {
                return new ChatStreamEvent("final", response.getContent(), null, response.getModelUsed(),
                        response.isRagUsed(), response.getSessionId(), null, null,
                        response.getLearningContext(), response.getEvidence(), null, null, null, null,
                        null, List.of(), null, response.getGenerationTermination(), response.getObservation(),
                        response.getEvidenceHint());
        }
        public ChatStreamEvent(
                String type,
                String data,
                String html,
                String modelUsed,
                Boolean ragUsed,
                Long sessionId,
                String answerMode,
                Long traceTurnId,
                LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence,
                StatusSignal statusSignal,
                TraceSignal traceSignal,
                ScoreDeltaSignal scoreDelta,
                PipelineSnapshot pipelineSnapshot,
                DebugFxSignal debugFxSignal,
                List<TransformerBlockSignal> transformerBlocks) {
                this(type, data, html, modelUsed, ragUsed, sessionId, answerMode, traceTurnId,
                        learningContext, evidence, statusSignal, traceSignal, scoreDelta,
                        pipelineSnapshot, debugFxSignal, transformerBlocks, null);
        }

        public ChatStreamEvent {
                evidenceHint = "근거 없음".equals(evidenceHint) ? "근거 없음" : null;
                learningContext = learningContext == null ? LearningContextMetadata.empty() : learningContext;
                evidence = evidence == null ? List.of() : List.copyOf(evidence);
                transformerBlocks = transformerBlocks == null ? List.of() : List.copyOf(transformerBlocks);
        }

        public static ChatStreamEvent status(String msg) {
                return new ChatStreamEvent("status", readableStreamText(msg), null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null, List.of());
        }

        public static ChatStreamEvent status(StatusSignal signal) {
                String msg = signal == null ? null : signal.message();
                return new ChatStreamEvent("status", msg, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), signal, null, null, null, null, List.of());
        }

        public static ChatStreamEvent trace(String html) {
                return trace(html, null);
        }

        public static ChatStreamEvent trace(String html, TraceSignal signal) {
                return trace(html, signal, null);
        }

        public static ChatStreamEvent trace(String html, TraceSignal signal, PipelineSnapshot pipelineSnapshot) {
                return new ChatStreamEvent("trace", null, html, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, signal, null, pipelineSnapshot, null, List.of());
        }

        public static ChatStreamEvent token(String chunk) {
                return new ChatStreamEvent("token", chunk, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null, List.of());
        }

        public static ChatStreamEvent evidence(List<RagEvidenceMetadata> evidence) {
                return new ChatStreamEvent("evidence", null, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), evidence == null ? List.of() : List.copyOf(evidence),
                        null, null, null, null, null, List.of());
        }

        public static ChatStreamEvent scoreDelta(ScoreDeltaSignal signal) {
                return new ChatStreamEvent("scoreDelta", null, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, signal, null, null, List.of());
        }

        public static ChatStreamEvent debugFx(DebugFxSignal signal) {
                return new ChatStreamEvent("debug_fx", null, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, signal, List.of());
        }

        public static ChatStreamEvent transformer(List<TransformerBlockSignal> blocks) {
                return new ChatStreamEvent("transformer", null, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null,
                        blocks == null ? List.of() : List.copyOf(blocks));
        }

        public static ChatStreamEvent selectionEntropy(SelectionEntropySignal signal) {
                return new ChatStreamEvent("selection_entropy", null, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null,
                        List.of(), signal);
        }

        /**
         * Emit an early event carrying the resolved session id.
         */
        public static ChatStreamEvent sessionReady(Long sessionId) {
                return sessionReady(sessionId, null);
        }

        /**
         * Emit the resolved session together with an opaque exact-run capability.
         * Existing clients safely ignore the additive data field.
         */
        public static ChatStreamEvent sessionReady(Long sessionId, String runToken) {
                return sessionReady(sessionId, runToken, null);
        }

        public static ChatStreamEvent sessionReady(Long sessionId, String runToken, TraceSignal traceSignal) {
                return new ChatStreamEvent("session", runToken, null, null, null, sessionId, null, null,
                        LearningContextMetadata.empty(), List.of(), null, traceSignal, null, null, null, List.of());
        }

        public static ChatStreamEvent done(String modelUsed, boolean ragUsed, Long sessionId) {
                return done(modelUsed, ragUsed, sessionId, null);
        }

        public static ChatStreamEvent done(String modelUsed, boolean ragUsed, Long sessionId, String answerMode) {
                return done(modelUsed, ragUsed, sessionId, answerMode, null);
        }

        public static ChatStreamEvent done(
                String modelUsed,
                boolean ragUsed,
                Long sessionId,
                String answerMode,
                Long traceTurnId) {
                return done(modelUsed, ragUsed, sessionId, answerMode, traceTurnId, LearningContextMetadata.empty());
        }

        public static ChatStreamEvent done(
                String modelUsed,
                boolean ragUsed,
                Long sessionId,
                String answerMode,
                Long traceTurnId,
                LearningContextMetadata learningContext) {
                return done(modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext, List.of());
        }

        public static ChatStreamEvent done(
                String modelUsed,
                boolean ragUsed,
                Long sessionId,
                String answerMode,
                Long traceTurnId,
                LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence) {
                return done(modelUsed, ragUsed, sessionId, answerMode, traceTurnId, learningContext, evidence, null);
        }

        public static ChatStreamEvent done(
                String modelUsed,
                boolean ragUsed,
                Long sessionId,
                String answerMode,
                Long traceTurnId,
                LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence,
                PipelineSnapshot pipelineSnapshot) {
                return new ChatStreamEvent("final", null, null, modelUsed, ragUsed, sessionId, answerMode,
                        traceTurnId, learningContext == null ? LearningContextMetadata.empty() : learningContext,
                        evidence == null ? List.of() : List.copyOf(evidence), null, null, null, pipelineSnapshot, null, List.of());
        }

        public static ChatStreamEvent doneWithAnswer(
                String answer,
                String modelUsed,
                boolean ragUsed,
                Long sessionId,
                String answerMode,
                Long traceTurnId,
                LearningContextMetadata learningContext,
                List<RagEvidenceMetadata> evidence,
                PipelineSnapshot pipelineSnapshot) {
                return new ChatStreamEvent("final", answer, null, modelUsed, ragUsed, sessionId, answerMode,
                        traceTurnId, learningContext == null ? LearningContextMetadata.empty() : learningContext,
                        evidence == null ? List.of() : List.copyOf(evidence), null, null, null, pipelineSnapshot, null, List.of());
        }

        public static ChatStreamEvent error(String msg) {
                return new ChatStreamEvent("error", msg, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null, List.of());
        }

        public static ChatStreamEvent thought(String msg) {
                return new ChatStreamEvent("thought", readableStreamText(msg), null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null, List.of());
        }

        public static ChatStreamEvent understanding(String json) {
                return new ChatStreamEvent("understanding", json, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null, List.of());
        }

        public static ChatStreamEvent executionEvent(ExecutionEventSignal signal) {
                String msg = signal == null ? null : signal.narration();
                return new ChatStreamEvent("execution_event", msg, null, null, null, null, null, null,
                        LearningContextMetadata.empty(), List.of(), null, null, null, null, null, List.of())
                        .withExecutionEvent(signal);
        }

        /**
         * Structured, redacted real-time agent execution event signal (Codex-style lifecycle & commentary).
         * Never carries raw prompts, queries, tool arguments/outputs, private reasoning, secrets, or absolute paths.
         */
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        public record ExecutionEventSignal(
                String eventType,
                String lifecycleState,
                String actorId,
                String operationIdHash,
                String taskIdHash,
                Long seq,
                Long occurredAtEpochMs,
                Integer count,
                Long durationMs,
                String verdict,
                String targetPath,
                String changeKind,
                String narration
        ) {
                public static final java.util.Set<String> ALLOWED_EVENT_TYPES = java.util.Set.of(
                        "TASK_STARTED", "PLAN_UPDATED", "SEARCH_STARTED", "SEARCH_COMPLETED", "EVIDENCE_FOUND",
                        "TOOL_STARTED", "TOOL_COMPLETED", "TOOL_FAILED", "FILE_CHANGED",
                        "VALIDATION_STARTED", "VALIDATION_COMPLETED", "TASK_COMPLETED", "TASK_CANCELLED");
                public static final java.util.Set<String> ALLOWED_LIFECYCLE_STATES = java.util.Set.of(
                        "PLANNED", "STARTED", "RUNNING", "WAITING", "COMPLETED", "PARTIAL", "FAILED", "CANCELLED", "SKIPPED");
                public static final java.util.Set<String> ALLOWED_CHANGE_KINDS = java.util.Set.of(
                        "ADDED", "MODIFIED", "DELETED");
                private static final Pattern SAFE_ACTOR_OR_CODE = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$");
                private static final Pattern SAFE_REL_PATH = Pattern.compile("^(?!/|[A-Za-z]:)(?!.*(?:^|/)\\.\\.(?:/|$))[A-Za-z0-9_./-]{1,160}$");
                private static final Pattern FORBIDDEN_TARGET_PATH = Pattern.compile("(?i)(?:^|/)(?:\\.env|\\.secret|auth\\.json|id_rsa|id_ed25519)|\\.(?:pem|key|pfx|p12|jks)$");

                public ExecutionEventSignal {
                        eventType = eventType != null && ALLOWED_EVENT_TYPES.contains(eventType) ? eventType : "PLAN_UPDATED";
                        lifecycleState = lifecycleState != null && ALLOWED_LIFECYCLE_STATES.contains(lifecycleState) ? lifecycleState : "RUNNING";
                        actorId = sanitizeToken(actorId, "orchestrator");
                        operationIdHash = sanitizeOptionalToken(operationIdHash);
                        taskIdHash = sanitizeOptionalToken(taskIdHash);
                        seq = nonNegative(seq);
                        occurredAtEpochMs = nonNegative(occurredAtEpochMs);
                        count = nonNegative(count);
                        durationMs = nonNegative(durationMs);
                        verdict = sanitizeOptionalToken(verdict);
                        targetPath = sanitizeWorkspacePath(targetPath);
                        changeKind = changeKind != null && ALLOWED_CHANGE_KINDS.contains(changeKind) ? changeKind : null;
                        narration = sanitizeNarration(narration);
                }

                public ExecutionEventSignal withSeqAndTask(long nextSeq, String nextTaskIdHash) {
                        return new ExecutionEventSignal(
                                eventType, lifecycleState, actorId, operationIdHash,
                                nextTaskIdHash != null ? nextTaskIdHash : taskIdHash,
                                nextSeq, occurredAtEpochMs != null ? occurredAtEpochMs : System.currentTimeMillis(),
                                count, durationMs, verdict, targetPath, changeKind, narration);
                }

                public Map<String, Object> toTraceMap() {
                        java.util.LinkedHashMap<String, Object> out = new java.util.LinkedHashMap<>();
                        if (seq != null) out.put("seq", seq);
                        out.put("eventType", eventType);
                        out.put("lifecycleState", lifecycleState);
                        if (actorId != null) out.put("actorId", actorId);
                        if (operationIdHash != null) out.put("operationIdHash", operationIdHash);
                        if (("SEARCH_STARTED".equals(eventType) || "SEARCH_COMPLETED".equals(eventType))
                                && taskIdHash != null && taskIdHash.matches("hash:[0-9a-f]{12}")) {
                                out.put("taskIdHash", taskIdHash);
                        }
                        if (count != null) out.put("count", count.longValue());
                        if (durationMs != null) out.put("durationMs", durationMs);
                        if (verdict != null) out.put("verdict", verdict);
                        if (targetPath != null) out.put("targetPath", targetPath);
                        if (changeKind != null) out.put("changeKind", changeKind);
                        if (narration != null) out.put("narration", narration);
                        return Map.copyOf(out);
                }

                private static String sanitizeToken(String raw, String fallback) {
                        String cleaned = clean(raw);
                        if (cleaned == null || !SAFE_ACTOR_OR_CODE.matcher(cleaned).matches()
                                || cleaned.matches("(?i)^(sk-|AIza|eyJ|gh[pousr]_).*")) {
                                return fallback;
                        }
                        return cleaned;
                }

                private static String sanitizeOptionalToken(String raw) {
                        return sanitizeToken(raw, null);
                }

                public static String sanitizeWorkspacePath(String raw) {
                        if (raw == null) return null;
                        String normalized = raw.trim().replace('\\', '/');
                        while (normalized.startsWith("./")) normalized = normalized.substring(2);
                        if (normalized.isEmpty()
                                || !SAFE_REL_PATH.matcher(normalized).matches()
                                || FORBIDDEN_TARGET_PATH.matcher(normalized).find()) {
                                return null;
                        }
                        return normalized;
                }

                public static String sanitizeNarration(String raw) {
                        String cleaned = cleanSignal(raw);
                        if (cleaned == null || PIISanitizer.containsPrivateData(cleaned)) {
                                return null;
                        }
                        if (!cleaned.equals(SafeRedactor.redact(cleaned))) {
                                return null;
                        }
                        return cleaned.length() <= 160 ? cleaned : cleaned.substring(0, 160);
                }
        }

        /**
         * Status signal for loader/stream-card rendering.
         *
         * <p>Units: remainingMs and tookMs are milliseconds. Ranges: time values
         * are non-negative. Security: labels are redacted and truncated. UI owner:
         * loader text plus the stream status card.</p>
         */
        public record StatusSignal(
                String phase,
                String code,
                String message,
                Long remainingMs,
                Long tookMs,
                Boolean cancelled
        ) {
                public static final String PUBLIC_ACTIVITY_FALLBACK_MESSAGE = "질문에 나온 대상의 정보를 확인하고 있습니다";
                private static final int PUBLIC_ACTIVITY_MESSAGE_MAX_CHARS = 80;
                private static final int PUBLIC_ACTIVITY_TARGET_MAX_CHARS = 40;
                private static final int PUBLIC_ACTIVITY_TARGET_MAX_WORDS = 6;
                private static final Pattern PUBLIC_TARGET_UNSAFE_CHARS = Pattern.compile(
                        "[\\p{C}<>'\"`\\[\\]{}\\\\/:@=;!?！？]");
                private static final Pattern QUERY_LIKE_TARGET = Pattern.compile(
                        "(?:^(?:who|what|when|where|why|how|tell|explain|compare)\\b"
                                + "|^(?:누구|무엇|뭐|어디|언제|왜|어떻게|알려|설명|비교)(?:\\s|$)"
                                + "|(?:누구야|누구냐|누구인가요|뭐야|뭔가요|알려줘|비교해줘|설명해줘|주세요|인가요|까요)$)",
                        Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

                public StatusSignal {
                        phase = cleanSignal(phase);
                        code = cleanSignal(code);
                        message = cleanSignal(message);
                        remainingMs = nonNegative(remainingMs);
                        tookMs = nonNegative(tookMs);
                }

                public static StatusSignal of(String phase, String code, String message,
                                              Long remainingMs, Long tookMs, Boolean cancelled) {
                        return new StatusSignal(phase, code, message, remainingMs, tookMs, cancelled);
                }

                /**
                 * Build a public progress label for an observed search/answer stage.
                 * The target must already be a concise public-search-eligible name;
                 * private, prompt-like, or malformed candidates never reach the SSE.
                 */
                public static String publicActivityMessage(String stage, String publicSearchTargetName) {
                        String action = switch (canonicalPublicActivityStage(stage)) {
                                case "analysis", "preparation", "analysis_preparation",
                                        "question_analysis_started", "search_strategy_started" ->
                                        "정보를 확인할 방법을 준비하고 있습니다";
                                case "provider_request", "provider_request_dispatched", "provider_request_sent",
                                        "source_search_started", "web_search_running", "search_expansion_started" ->
                                        "공개 검색 요청을 보냈습니다";
                                case "candidate_sources_filtered", "source_candidates_filtered", "sources_filtered",
                                        "candidate_filtering", "source_filtering" ->
                                        "후보 출처를 걸러 확인하고 있습니다";
                                case "official_source_matched", "verified_source_matched",
                                        "official_verified_source_matched", "official_or_verified_source_matched",
                                        "search_verification_started" ->
                                        "공식 또는 검증된 출처를 확인했습니다";
                                case "comparison_answer_synthesis", "answer_synthesis", "comparison_synthesis",
                                        "answer_generation_started", "answer_preparation_ready" ->
                                        "정보를 비교해 답변을 구성하고 있습니다";
                                default -> null;
                        };
                        if (action == null) {
                                return PUBLIC_ACTIVITY_FALLBACK_MESSAGE;
                        }
                        return composePublicActivityMessage(action, publicSearchTargetName);
                }

                public static String sanitizedPublicSearchTargetName(String candidate) {
                        String value = clean(candidate);
                        if (value == null || !containsLetterOrDigit(value)
                                || value.length() < 2
                                || value.length() > PUBLIC_ACTIVITY_TARGET_MAX_CHARS
                                || value.split("\\s+").length > PUBLIC_ACTIVITY_TARGET_MAX_WORDS
                                || PUBLIC_TARGET_UNSAFE_CHARS.matcher(value).find()
                                || QUERY_LIKE_TARGET.matcher(value).find()
                                || !value.equals(SafeRedactor.redact(value))
                                || PIISanitizer.containsPrivateData(value)) {
                                return null;
                        }
                        return value;
                }

                private static String composePublicActivityMessage(String action, String publicSearchTargetName) {
                        String target = sanitizedPublicSearchTargetName(publicSearchTargetName);
                        if (target == null) {
                                return PUBLIC_ACTIVITY_FALLBACK_MESSAGE;
                        }
                        return limitUtf16Chars("'" + target + "' " + action, PUBLIC_ACTIVITY_MESSAGE_MAX_CHARS);
                }

                private static String canonicalPublicActivityStage(String stage) {
                        String value = clean(stage);
                        return value == null ? "" : value.toLowerCase(Locale.ROOT)
                                .replace('-', '_').replace(' ', '_').replace('/', '_');
                }

                private static String limitUtf16Chars(String value, int maxChars) {
                        if (value == null || value.length() <= maxChars) {
                                return value;
                        }
                        int end = Math.max(0, maxChars);
                        if (end < value.length() && end > 0 && Character.isHighSurrogate(value.charAt(end - 1))) {
                                end--;
                        }
                        return value.substring(0, end);
                }

                private static boolean containsLetterOrDigit(String value) {
                        for (int offset = 0; offset < value.length();) {
                                int codePoint = value.codePointAt(offset);
                                if (Character.isLetterOrDigit(codePoint)) {
                                        return true;
                                }
                                offset += Character.charCount(codePoint);
                        }
                        return false;
                }
        }

        /**
         * Typed, allowlisted projection of request-scoped selection entropy.
         * The replay reference is a validated 12-hex fingerprint, never the seed.
         */
        public record SelectionEntropySignal(
                String schema,
                String mode,
                String algorithmVersion,
                Boolean replayAccepted,
                String coherenceStatus,
                String replayReference,
                String decisionDigest,
                Integer decisionCount,
                Integer drawCount,
                Integer stableTieBreakCount,
                Integer candidateDriftCount,
                Integer routerDrawCount,
                Integer strategyDrawCount,
                Integer ensembleDrawCount,
                Boolean completionOrderDeterministic,
                String reasonCode
        ) {
        }

        /**
         * Trace signal for operator diagnostics.
         *
         * <p>Units: counts are events per request. Ranges: counts are
         * non-negative. Security: identifiers are hashes and labels are
         * redacted/truncated; trace HTML is emitted only by the controller's
         * debug/exposeTrace gate. UI owner: trace panel, trace card, and
         * orchestration badges.</p>
         */
        public record TraceSignal(
                String traceIdHash,
                String requestIdHash,
                String sessionIdHash,
                Integer eventCount,
                String failureClass,
                String reasonCode,
                Map<String, Integer> stageCounts,
                @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
                String detailStatus,
                @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
                String detailReason
        ) {
                public TraceSignal(String traceIdHash, String requestIdHash, String sessionIdHash,
                        Integer eventCount, String failureClass, String reasonCode, Map<String, Integer> stageCounts) {
                        this(traceIdHash, requestIdHash, sessionIdHash, eventCount, failureClass, reasonCode,
                                stageCounts, null, null);
                }

                public TraceSignal {
                        traceIdHash = cleanSignal(traceIdHash);
                        requestIdHash = cleanSignal(requestIdHash);
                        sessionIdHash = cleanSignal(sessionIdHash);
                        failureClass = cleanSignal(failureClass);
                        reasonCode = cleanSignal(reasonCode);
                        eventCount = eventCount == null ? null : Math.max(0, eventCount);
                        stageCounts = stageCounts == null ? Map.of() : Map.copyOf(stageCounts);
                        if (detailStatus != null && !List.of("observed", "not_observed", "not_requested", "summary_only")
                                .contains(detailStatus)) detailStatus = null;
                        if (detailStatus == null || (detailReason != null && !List.of("raw_detail_unavailable",
                                "raw_search_detail_unavailable", "web_search_not_requested", "detail_render_failed",
                                "sse_utf8_limit").contains(detailReason))) detailReason = null;
                }

                public TraceSignal withDetail(String status, String reason) {
                        return new TraceSignal(traceIdHash, requestIdHash, sessionIdHash, eventCount, failureClass,
                                reasonCode, stageCounts, status, reason);
                }
        }

        /**
         * Score drawdown signal for orchestration score cards.
         *
         * <p>Units: ratios. Ranges: scoreDelta, dropRatio, maxDrawdown,
         * expectedDelta, rawScoreDelta and appliedScoreDrop are clamped to [0,1]. Security:
         * stage/guard/clamp labels are redacted/truncated. UI owner: the
         * scoreDelta/dropRatio/maxDrawdown/expectedDelta cards.</p>
         */
        public record ScoreDeltaSignal(
                Double scoreDelta,
                Double dropRatio,
                Double maxDrawdown,
                Double expectedDelta,
                Double rawScoreDelta,
                String clampName,
                String stage,
                String guard,
                Long eventId,
                @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
                Double appliedScoreDrop
        ) {
                public ScoreDeltaSignal(Double scoreDelta, Double dropRatio, Double maxDrawdown,
                                        Double expectedDelta, Double rawScoreDelta, String clampName,
                                        String stage, String guard, Long eventId) {
                        this(scoreDelta, dropRatio, maxDrawdown, expectedDelta, rawScoreDelta,
                                clampName, stage, guard, eventId, null);
                }

                public ScoreDeltaSignal {
                        scoreDelta = clamp01(scoreDelta);
                        dropRatio = clamp01(dropRatio);
                        maxDrawdown = clamp01(maxDrawdown);
                        expectedDelta = clamp01(expectedDelta);
                        rawScoreDelta = clamp01(rawScoreDelta);
                        appliedScoreDrop = clamp01(appliedScoreDrop);
                        clampName = cleanSignal(clampName);
                        stage = cleanSignal(stage);
                        guard = cleanSignal(guard);
                        eventId = nonNegative(eventId);
                }
        }

        /**
         * Lightweight UI effect signal for diagnostics. Values are labels and counts
         * only; raw prompts, snippets, queries, tokens, and HTML must not be placed here.
         */
        public record DebugFxSignal(
                String phase,
                String code,
                String effect,
                String message,
                Long eventId,
                Map<String, String> labels
        ) {
                public DebugFxSignal {
                        phase = cleanSignal(phase);
                        code = cleanSignal(code);
                        effect = cleanSignal(effect);
                        message = cleanSignal(message);
                        eventId = nonNegative(eventId);
                        labels = cleanSignalMap(labels);
                }
        }

        /**
         * UI-owned transformer block status. Values are short labels, counts, and
         * redacted reason codes only; no raw prompt, query, snippet, key, token,
         * or header data may be copied into this surface.
         */
        public record TransformerBlockSignal(
                String id,
                String label,
                String phase,
                String status,
                String reason,
                Integer order,
                Long tookMs
        ) {
                public TransformerBlockSignal {
                        id = cleanSignal(id);
                        label = cleanSignal(label);
                        phase = cleanSignal(phase);
                        status = cleanSignal(status);
                        reason = cleanReason(reason);
                        order = nonNegative(order);
                        tookMs = nonNegative(tookMs);
                }
        }

        /**
         * Redacted orchestration snapshot shared by trace/final events.
         *
         * <p>Security: counts, labels, and already-redacted reason codes only.
         * Raw queries, snippets, prompts, keys, tokens, and headers must not be
         * copied into this surface.</p>
         */
        public record PipelineSnapshot(
                String planId,
                String route,
                String answerMode,
                Long traceTurnId,
                Integer webCount,
                Integer vectorCount,
                Integer finalContextCount,
                Double citationCoverage,
                Double finalSigmoid,
                String failureClass,
                String disabledReason,
                String finalContextCountSource,
                Boolean planWhenPresent,
                String planWhen,
                String planWhenPost,
                Boolean planLateActivation,
                List<PlanStageSnapshot> planStages,
                AgentWebSearchSnapshot agentWebSearch,
                ContextUsageSnapshot contextUsage,
                ExecutionModeSnapshot executionMode,
                List<VectorRetrievalSnapshot> vectorRetrievals,
                RetrievalFusionSnapshot retrievalFusion,
                OAuthOptionsSnapshot oauthOptions
        ) {
                public PipelineSnapshot(String planId, String route, String answerMode,
                                        Long traceTurnId, Integer webCount, Integer vectorCount,
                                        Integer finalContextCount, Double citationCoverage,
                                        Double finalSigmoid, String failureClass, String disabledReason,
                                        String finalContextCountSource, Boolean planWhenPresent,
                                        String planWhen, String planWhenPost, Boolean planLateActivation,
                                        List<PlanStageSnapshot> planStages, AgentWebSearchSnapshot agentWebSearch,
                                        ContextUsageSnapshot contextUsage, ExecutionModeSnapshot executionMode,
                                        List<VectorRetrievalSnapshot> vectorRetrievals) {
                        this(planId, route, answerMode, traceTurnId, webCount, vectorCount,
                                finalContextCount, citationCoverage, finalSigmoid, failureClass, disabledReason,
                                finalContextCountSource, planWhenPresent, planWhen, planWhenPost,
                                planLateActivation, planStages, agentWebSearch, contextUsage, executionMode,
                                vectorRetrievals, null, null);
                }
                public PipelineSnapshot(String planId, String route, String answerMode,
                                        Long traceTurnId, Integer webCount, Integer vectorCount,
                                        Integer finalContextCount, Double citationCoverage,
                                        Double finalSigmoid, String failureClass, String disabledReason,
                                        String finalContextCountSource, Boolean planWhenPresent,
                                        String planWhen, String planWhenPost, Boolean planLateActivation,
                                        List<PlanStageSnapshot> planStages, AgentWebSearchSnapshot agentWebSearch,
                                        ContextUsageSnapshot contextUsage, ExecutionModeSnapshot executionMode) {
                        this(planId, route, answerMode, traceTurnId, webCount, vectorCount,
                                finalContextCount, citationCoverage, finalSigmoid, failureClass, disabledReason,
                                finalContextCountSource, planWhenPresent, planWhen, planWhenPost,
                                planLateActivation, planStages, agentWebSearch, contextUsage, executionMode, null);
                }
                public PipelineSnapshot(String planId, String route, String answerMode,
                                        Long traceTurnId, Integer webCount, Integer vectorCount,
                                        Integer finalContextCount, Double citationCoverage,
                                        Double finalSigmoid, String failureClass, String disabledReason,
                                        String finalContextCountSource, Boolean planWhenPresent,
                                        String planWhen, String planWhenPost, Boolean planLateActivation,
                                        List<PlanStageSnapshot> planStages, AgentWebSearchSnapshot agentWebSearch,
                                        ContextUsageSnapshot contextUsage) {
                        this(planId, route, answerMode, traceTurnId, webCount, vectorCount,
                                finalContextCount, citationCoverage, finalSigmoid, failureClass, disabledReason,
                                finalContextCountSource, planWhenPresent, planWhen, planWhenPost,
                                planLateActivation, planStages, agentWebSearch, contextUsage, null);
                }
                public PipelineSnapshot(String planId, String route, String answerMode,
                                        Long traceTurnId, Integer webCount, Integer vectorCount,
                                        Integer finalContextCount, Double citationCoverage,
                                        Double finalSigmoid, String failureClass, String disabledReason,
                                        String finalContextCountSource, Boolean planWhenPresent,
                                        String planWhen, String planWhenPost, Boolean planLateActivation,
                                        List<PlanStageSnapshot> planStages, AgentWebSearchSnapshot agentWebSearch) {
                        this(planId, route, answerMode, traceTurnId, webCount, vectorCount,
                                finalContextCount, citationCoverage, finalSigmoid, failureClass,
                                disabledReason, finalContextCountSource, planWhenPresent, planWhen,
                                planWhenPost, planLateActivation, planStages, agentWebSearch, null);
                }
                public PipelineSnapshot(String planId, String route, String answerMode,
                                        Long traceTurnId, Integer webCount, Integer vectorCount,
                                        Integer finalContextCount, Double citationCoverage,
                                        Double finalSigmoid, String failureClass, String disabledReason,
                                        String finalContextCountSource, Boolean planWhenPresent,
                                        String planWhen, String planWhenPost, Boolean planLateActivation,
                                        List<PlanStageSnapshot> planStages) {
                        this(planId, route, answerMode, traceTurnId, webCount, vectorCount,
                                finalContextCount, citationCoverage, finalSigmoid, failureClass,
                                disabledReason, finalContextCountSource, planWhenPresent, planWhen,
                                planWhenPost, planLateActivation, planStages, null);
                }

                public PipelineSnapshot(String planId, String route, String answerMode,
                                        Long traceTurnId, Integer webCount, Integer vectorCount,
                                        Integer finalContextCount, Double citationCoverage,
                                        Double finalSigmoid, String failureClass, String disabledReason) {
                        this(planId, route, answerMode, traceTurnId, webCount, vectorCount,
                                finalContextCount, citationCoverage, finalSigmoid, failureClass,
                                disabledReason, null, null, null, null, null, null);
                }

                public PipelineSnapshot {
                        planId = cleanSignal(planId);
                        route = cleanSignal(route);
                        answerMode = cleanSignal(answerMode);
                        traceTurnId = nonNegative(traceTurnId);
                        webCount = nonNegative(webCount);
                        vectorCount = nonNegative(vectorCount);
                        finalContextCount = nonNegative(finalContextCount);
                        citationCoverage = clamp01(citationCoverage);
                        finalSigmoid = clamp01(finalSigmoid);
                        failureClass = cleanSignal(failureClass);
                        disabledReason = cleanReason(disabledReason);
                        finalContextCountSource = "reported".equals(finalContextCountSource)
                                || "web_vector_estimate".equals(finalContextCountSource)
                                ? finalContextCountSource : null;
                        planWhen = cleanPlanWhen(planWhen);
                        planWhenPost = cleanPlanWhen(planWhenPost);
                        planStages = planStages == null ? null : List.copyOf(planStages);
                        vectorRetrievals = vectorRetrievals == null ? null : List.copyOf(vectorRetrievals);
                }
        }

        /** Store boundary observations only; request flags and aggregate counts are not receipts. */
        public record VectorRetrievalSnapshot(String executionId, String outcome, Integer storeAttempts,
                                              Integer storeResponses, Integer rawMatchCount, Integer keptCount,
                                              Boolean bindingVerified, String skipReason) {
                public VectorRetrievalSnapshot(String executionId, String outcome, Integer storeAttempts,
                                               Integer storeResponses, Integer rawMatchCount, Integer keptCount,
                                               Boolean bindingVerified) {
                        this(executionId, outcome, storeAttempts, storeResponses, rawMatchCount, keptCount,
                                bindingVerified, null);
                }
                public VectorRetrievalSnapshot(String executionId, String outcome, Integer storeAttempts,
                                               Integer storeResponses, Integer rawMatchCount, Integer keptCount) {
                        this(executionId, outcome, storeAttempts, storeResponses, rawMatchCount, keptCount, false);
                }
                public VectorRetrievalSnapshot {
                        bindingVerified = Boolean.TRUE.equals(bindingVerified);
                        boolean identity = executionId != null && executionId.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");
                        if (!identity) executionId = null;
                        outcome = java.util.Set.of("OK", "ZERO", "FILTER_ZERO", "ERROR", "NOT_RUN", "UNKNOWN")
                                .contains(outcome == null ? "" : outcome) ? outcome : "UNKNOWN";
                        boolean counts = storeAttempts != null && storeResponses != null
                                && storeAttempts >= 0 && storeAttempts <= 1000000
                                && storeResponses >= 0 && storeResponses <= storeAttempts;
                        boolean results = rawMatchCount != null && keptCount != null && rawMatchCount >= 0
                                && rawMatchCount <= 1000000 && keptCount >= 0 && keptCount <= rawMatchCount;
                        if (!identity || !counts || !bindingVerified
                                || (java.util.Set.of("OK", "ZERO", "FILTER_ZERO").contains(outcome)
                                    && (!results || storeResponses == 0 || !storeResponses.equals(storeAttempts)))
                                || ("OK".equals(outcome) && keptCount <= 0)
                                || ("ZERO".equals(outcome) && (rawMatchCount != 0 || keptCount != 0))
                                || ("FILTER_ZERO".equals(outcome) && (rawMatchCount <= 0 || keptCount != 0))
                                || ("NOT_RUN".equals(outcome) && storeAttempts != 0)
                                || ("ERROR".equals(outcome) && (storeAttempts == 0 || storeResponses != 0))) outcome = "UNKNOWN";
                        if (!counts) { storeAttempts = null; storeResponses = null; }
                        if (!java.util.Set.of("OK", "ZERO", "FILTER_ZERO").contains(outcome)) {
                                rawMatchCount = null; keptCount = null;
                        }
                        if (!"NOT_RUN".equals(outcome) || skipReason == null
                                || !java.util.Set.of("rag_disabled", "request_budget_low", "web_evidence_ready")
                                        .contains(skipReason)) skipReason = null;
                }
        }

        /** Observed result of the request's hybrid query-list merge. */
        public record RetrievalFusionSnapshot(String method, int nonemptyInputs, int outputCount,
                @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
                List<RrfScoreBreakdown.Row> scoreBreakdown) {
            public RetrievalFusionSnapshot(String method, int nonemptyInputs, int outputCount) {
                this(method, nonemptyInputs, outputCount, null);
            }
        }

        /** Allowed option values from the direct OAuth request plus the provider's echo. */
        public record OAuthOptionsSnapshot(String effortSent, String verbositySent,
                                           boolean effortEchoed, boolean verbosityEchoed, String droppedOption) {}

        public record ExecutionModeSnapshot(String requested, String effective, String reason,
                                            Integer queryCount, Integer httpAttempts, Boolean expanded) {
                public ExecutionModeSnapshot {
                        requested = java.util.Set.of("AUTO", "STRIKE", "SELF_ASK").contains(requested == null ? "" : requested) ? requested : null;
                        effective = java.util.Set.of("AUTO", "STRIKE", "SELF_ASK").contains(effective == null ? "" : effective) ? effective : null;
                        reason = java.util.Set.of("base-retrieval", "user-strike", "user-self-ask", "evidence-gap",
                                "safety-gate", "search-off", "deadline-or-cancel", "evidence-sufficient",
                                "simple-query", "global-disabled", "cheap-search-mode", "search-budget")
                                .contains(reason == null ? "" : reason) ? reason : null;
                        queryCount = queryCount != null && queryCount >= 0 && queryCount <= 3 ? queryCount : null;
                        httpAttempts = httpAttempts != null && httpAttempts >= 0 && httpAttempts <= 6 ? httpAttempts : null;
                }
        }

        /** Numeric request-local projection; memory text and model metadata remain private. */
        public record ContextUsageSnapshot(Integer inputTokens, Integer contextLimitTokens,
                                           String countMethod, String limitSource,
                                           Integer memoryBeforeChars, Integer memoryAfterChars,
                                           Boolean memoryCompressionActivated, String memoryCompressionReason,
                                           Boolean memoryIncluded) {
                public ContextUsageSnapshot {
                        inputTokens = inputTokens != null && inputTokens >= 0 ? inputTokens : null;
                        countMethod = inputTokens != null && "char_estimate".equals(countMethod) ? countMethod : null;
                        contextLimitTokens = contextLimitTokens != null && contextLimitTokens > 0
                                && "model_spec_snapshot".equals(limitSource) ? contextLimitTokens : null;
                        limitSource = contextLimitTokens != null ? "model_spec_snapshot" : null;
                        memoryBeforeChars = memoryBeforeChars != null && memoryBeforeChars >= 0 ? memoryBeforeChars : null;
                        memoryAfterChars = memoryAfterChars != null && memoryAfterChars >= 0 ? memoryAfterChars : null;
                        memoryCompressionReason = java.util.Set.of("disabled", "empty_input", "below_threshold",
                                "all_lines_dropped", "exception_original_returned", "overflow",
                                "history_context_contamination", "overflow_and_contamination")
                                .contains(memoryCompressionReason == null ? "" : memoryCompressionReason)
                                ? memoryCompressionReason : null;
                }
        }

        /** Request-local outcome only; provider text and evidence never enter this projection. */
        public record AgentWebSearchSnapshot(String status, String reasonCode, Integer returnedCount,
                                             List<SearchProviderSnapshot> providers) {
                public AgentWebSearchSnapshot(String status, String reasonCode, Integer returnedCount) {
                        this(status, reasonCode, returnedCount, List.of());
                }
                public AgentWebSearchSnapshot {
                        status = "OK".equals(status) || "FAIL_SOFT".equals(status) || "SKIPPED".equals(status)
                                ? status : null;
                        reasonCode = "OK".equals(status) ? null : cleanReason(reasonCode);
                        returnedCount = nonNegative(returnedCount);
                        providers = providers == null ? List.of() : providers.stream().limit(32).toList();
                }
        }

        /** Allowlisted receipt fields only; no request body, query, credential or raw error. */
        public record SearchProviderSnapshot(String provider, String outcome, String failureReason,
                Integer httpStatus, Boolean clientAttemptObserved, Boolean providerReceiptObserved,
                Integer returnedCount, Integer afterFilterCount, Boolean cacheHit,
                String maskedBy, String recoveredAt, String freshness, String providerAttemptId) {
                public SearchProviderSnapshot {
                        provider = provider != null && List.of("naver", "brave", "serpapi", "tavily", "exa").contains(provider) ? provider : "unknown";
                        outcome = outcome != null && List.of("OK", "TRUE_ZERO", "FILTER_ZERO", "FAIL_SOFT", "SKIPPED", "CACHE_HIT", "UNKNOWN")
                                .contains(outcome) ? outcome : "UNKNOWN";
                        failureReason = cleanReason(failureReason);
                        httpStatus = Boolean.TRUE.equals(providerReceiptObserved) && httpStatus != null
                                && httpStatus >= 100 && httpStatus <= 599 ? httpStatus : null;
                        returnedCount = nonNegative(returnedCount);
                        afterFilterCount = nonNegative(afterFilterCount);
                        maskedBy = maskedBy != null && List.of("naver", "brave", "serpapi", "tavily", "exa").contains(maskedBy) ? maskedBy : null;
                        try { recoveredAt = recoveredAt == null ? null : java.time.Instant.parse(recoveredAt).toString(); }
                        catch (RuntimeException invalidTime) { recoveredAt = null; }
                        freshness = freshness != null && List.of("recent", "stale", "not_observed").contains(freshness) ? freshness : "not_observed";
                        providerAttemptId = Boolean.TRUE.equals(clientAttemptObserved) && !Boolean.TRUE.equals(cacheHit)
                                && providerAttemptId != null && providerAttemptId.matches("hash:[a-f0-9]{12}")
                                ? providerAttemptId : null;
                }
        }

        public record PlanStageSnapshot(String stage, String status, Integer count,
                                        Long durationMs, String reason) {
                public PlanStageSnapshot {
                        stage = cleanSignal(stage);
                        status = cleanSignal(status);
                        count = nonNegative(count);
                        durationMs = nonNegative(durationMs);
                        reason = cleanReason(reason);
                }
        }

        private static String cleanPlanWhen(String value) {
                return "true".equals(value) || "false".equals(value) || "unknown".equals(value)
                        ? value : null;
        }

        private static Integer nonNegative(Integer value) {
                return value == null ? null : Math.max(0, value);
        }

        private static Long nonNegative(Long value) {
                return value == null ? null : Math.max(0L, value);
        }

        private static Double clamp01(Double value) {
                if (value == null || !Double.isFinite(value)) {
                        return null;
                }
                return Math.max(0.0d, Math.min(1.0d, value));
        }

        private static String cleanSignal(String value) {
                String s = clean(value);
                if (s == null) {
                        return null;
                }
                s = s.replaceAll("(?i)(authorization|ownerToken|api[-_]?key|client[-_]?secret|secret|token)\\s*[:=]\\s*[^\\s,;]+",
                        "$1=<redacted>");
                s = s.replaceAll("(?i)Bearer\\s+[^\\s,;]+", "Bearer <redacted>");
                s = s.replaceAll("(?i)\\bsb_(?:secret|publishable)_[A-Za-z0-9_-]{10,}\\b", "<redacted>");
                return s.length() <= 240 ? s : s.substring(0, 240);
        }

        private static String readableStreamText(String value) {
                String s = cleanSignal(value);
                if (s == null) {
                        return null;
                }
                if (s.contains("* ... *&#47;") || s.contains("\uFFFD")) {
                        return "debug stream update";
                }
                return s;
        }

        private static String cleanReason(String value) {
                String s = clean(value);
                if (s == null) {
                        return null;
                }
                return SafeRedactor.traceLabelOrFallback(s, null);
        }

        private static Map<String, String> cleanSignalMap(Map<String, String> value) {
                if (value == null || value.isEmpty()) {
                        return Map.of();
                }
                java.util.LinkedHashMap<String, String> out = new java.util.LinkedHashMap<>();
                value.forEach((k, v) -> {
                        String key = cleanSignal(k);
                        if (key != null && out.size() < 32) {
                                String safeValue = cleanSignal(v);
                                out.put(key, safeValue == null ? "" : safeValue);
                        }
                });
                return Map.copyOf(out);
        }

        private static String clean(String value) {
                if (value == null) {
                        return null;
                }
                String s = value.replace('\u0000', ' ').replaceAll("\\s+", " ").trim();
                return s.isEmpty() ? null : s;
        }
}
