package com.example.lms.api;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.postprocess.FinalAnswerPostProcessor;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.verbosity.VerbosityDetector;
import com.example.lms.trace.SafeRedactor;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.UnaryOperator;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class ChatHarmonyTracePostprocessor {
    private static final int BALANCED_MIN_CHARS = 40;
    private static final Pattern CODE_ONLY_END = Pattern.compile(
            "(?<![\\p{L}\\p{N}_])코드(?:\\s*블록(?:\\s*(?:하나|한\\s*개|1개))?)?(?:으?로)?만"
                    + "(?:\\s*(?:보여|작성해|출력해))?(?:\\s*(?:줘|주세요))?[.!\\s]*$");
    private static final Pattern USER_TOKEN = Pattern.compile("[\\p{L}\\p{Nd}]{2,}");
    private static final Pattern PUBLIC_CITATION_MARKER =
            Pattern.compile("(?<![A-Za-z0-9])\\[(?:W|V|D)\\d{1,3}](?![A-Za-z0-9])");
    private static final String CITATION_HTTP_DESTINATION = "\\((https?://[^\\s)]+)\\)";
    private static final String CITATION_MARKER_NAME = "[WVD]\\d{1,3}";
    private static final Pattern CITATION_FENCE_OPEN = Pattern.compile(
            "[ ]{0,3}(?:(~{3,})(?!~)[^\\r\\n]*|(`{3,})(?!`)[^`\\r\\n]*)");
    private static final Pattern CITATION_FENCE_CLOSE = Pattern.compile("[ ]{0,3}(~{3,}|`{3,})[ \\t]*");
    private static final Pattern CITATION_ATX_HEADING = Pattern.compile("[ ]{0,3}#{1,6}(?:[ \\t]+.*|[ \\t]*)");
    private static final Pattern CITATION_SETEXT_UNDERLINE = Pattern.compile("[ ]{0,3}(?:=+|-+)[ \\t]*");
    private static final Pattern CITATION_THEMATIC_BREAK = Pattern.compile(
            "[ ]{0,3}(?:(?:\\*[ \\t]*){3,}|(?:-[ \\t]*){3,}|(?:_[ \\t]*){3,})");
    private static final Pattern CITATION_LIST_ITEM = Pattern.compile(
            "[ ]{0,3}(?:[-+*]|\\d{1,9}[.)])(?:[ \\t]+.*|[ \\t]*)");
    private static final Pattern CITATION_INTERRUPTING_LIST_ITEM = Pattern.compile("[ ]{0,3}(?:[-+*]|1[.)])[ \\t]+\\S");
    private static final String CITATION_REFERENCE_SUFFIX =
            "[ \\t]*\\[(?!" + CITATION_MARKER_NAME + "])(?<reference>[^]\\r\\n]*)]";
    private static final Pattern CITATION_REFERENCE_LINK = Pattern.compile(
            CITATION_REFERENCE_SUFFIX, Pattern.CASE_INSENSITIVE);
    private static final Pattern PUBLIC_CITATION_LINK = Pattern.compile(
            "(?<!\\\\)\\[(?<marker>" + CITATION_MARKER_NAME + ")]"
                    + "(?:\\((?<destination>(?:[^()\\r\\n]|\\([^()\\r\\n]*\\))*)\\)"
                    + "|" + CITATION_REFERENCE_SUFFIX + ")?",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CITATION_INLINE_MATH =
            Pattern.compile(RagEvidenceAttributionService.INLINE_DOLLAR_MATH + "(?![0-9])");
    private static final Pattern CITATION_MATH_LINK_BOUNDARY = Pattern.compile(
            "https?://[^\\s<>]+|\\[" + CITATION_MARKER_NAME + "](?:\\([^\\r\\n)]*\\)|" + CITATION_REFERENCE_SUFFIX + ")",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CITATION_REFERENCE_DEFINITION_LINE = Pattern.compile(
            "(?:\\A|(?<=[\\r\\n]))[ \\t>]*(?:(?:[-+*]|\\d+[.)])[ \\t]+[ \\t>]*)*"
                    + "\\[(?<label>[^]\\r\\n]+)]:[ \\t]*[^\\r\\n]*");
    private static final Pattern MARKDOWN_DESTINATION = Pattern.compile(
            "(?:<(?<angle>[^<>\\s]+)>|(?<plain>[^\\s]+?))"
                    + "(?:[ \\t]+(?:\"[^\"\\r\\n]*\"|'[^'\\r\\n]*'|\\([^()\\r\\n]*\\)))?");
    private static final Pattern PUBLIC_CITATION_SUFFIX =
            Pattern.compile(PUBLIC_CITATION_MARKER.pattern() + "(?:" + CITATION_HTTP_DESTINATION + ")?");
    private static final Pattern DIRECT_CONDITIONAL_HOLD_REQUEST = Pattern.compile(
            "\\bif\\b(?=[^\\r\\n]{0,200}\\bofficial\\b)"
                    + "(?=[^\\r\\n]{0,200}\\b(?:evidence|source|verification)\\b)"
                    + "[^\\r\\n]{0,200}\\b(?:insufficient|missing|unavailable)\\b"
                    + "[^\\r\\n]{0,80}\\b(?:explicitly\\s+)?(?:answer|reply|respond|return)"
                    + "(?:\\s+with)?\\s+hold\\b",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CONDITIONAL_HOLD_META_REQUEST = Pattern.compile(
            "\\b(?:translate|explain|discuss|quote|paraphrase|analy[sz]e|define)\\b"
                    + "|\\bsomeone\\s+(?:might|may|could)\\s+say\\b",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CONDITIONAL_HOLD_NEGATION = Pattern.compile(
            "\\b(?:do\\s+not|don't|never|must\\s+not|should\\s+not)\\b"
                    + "[^\\r\\n]{0,80}\\b(?:answer|reply|respond|return)?\\s*(?:with\\s+)?hold\\b"
                    + "|\\b(?:is\\s+not|isn't|not)\\s+(?:insufficient|missing|unavailable)\\b",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CONDITIONAL_HOLD_ALTERNATIVE = Pattern.compile(
            "\\b(?:unless|except|otherwise)\\b",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CONFLICTING_SENTENCE_LIMIT = Pattern.compile(
            "(\\b(?:do\\s+not|don't)\\b.{0,48}\\b(?:one|two|single)[-\\s]+(?:sentences?|lines?)\\b"
                    + "|\\b(?:one|single)[-\\s]+sentence\\s+(?:is\\s+(?:insufficient|not\\s+enough)|isn't\\s+enough)\\b"
                    + "|\\b(?:one|single)[-\\s]+line\\s+per\\s+(?:item|result)\\b"
                    + "|(?:각각|(?:항목|결과|사례|오해)(?:마다|별로))(?:(?!(?:전체|최종|종합)\\s*(?:결론|답변?|요약))[^,，;；.!?]){0,48}한\\s*(?:문장|줄)\\s*씩"
                    + "|한\\s*문단(?:으로)?\\s*(?:요약|정리|설명|작성)\\s*(?:해\\s*(?:줘|주세요)|하(?:라|세요))[^\\r\\n]{0,240}(?:마지막|끝)에[^.!?\\r\\n]{0,120}한\\s*줄"
                    + "|(?:각\\s*(?:항목|결과|사례)(?:에(?:는)?|마다|별로)|(?:항목|결과|사례)(?:마다|별로))(?:(?!(?:전체|최종|종합)\\s*(?:결론|답변?|요약))[^,，;；.!?]){0,48}한\\s*줄(?:로|씩)?"
                    + "|(?:한|두)\\s*문장(?:으로|만)?\\s*(?:답하지|말하지)\\s*말)",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DIAGNOSTIC_HEADING = Pattern.compile(
            "^(?:#{1,6}\\s+|\\*\\*)?(?:진단|orchestration auto report|auto report \\(orch\\.autoReport\\.text\\)"
                    + "|fix hints(?: \\(auto\\))?|tracestore keys \\(selected\\))(?:\\*\\*)?\\s*:?$",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DIAGNOSTIC_FIELD = Pattern.compile(
            "^(?:[-*]\\s+)?(?:rid|sessionId|guard\\.[\\w.]+|orch\\.[\\w.]+|plan\\.[\\w.]+"
                    + "|aux\\.[\\w.]+|web\\.failsoft\\.[\\w.]+)\\s*[:=].*$"
                    + "|^reason\\s*=\\s*weak_draft_high_evidence\\b.*$"
                    + "|^\\[?(?:SRC:WEB|WEB:NOFILTER_SAFE)]?$",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern REPORT_FIELD = Pattern.compile(
            "^(?:[-*]\\s+)?(?:plan|mode|aux|guard|webfailsoft|missing)\\s*[:=].*$",
            Pattern.CASE_INSENSITIVE);
    private static final String NO_RELEVANT_EVIDENCE_ANSWER =
            "검색 결과가 질문과 충분히 맞지 않아 답변을 구성하기 어렵습니다.";
    private static final Set<String> USER_QUERY_STOPWORDS = Set.of(
            "현재", "설정", "방법", "한국어", "문장", "답변", "답해줘", "알려줘", "해줘",
            "디버그", "설명", "없이", "요약", "검색", "결과", "자료", "질문", "세", "두", "네",
            "다섯", "only", "answer", "explain", "debug", "sentence", "sentences", "without");
    private static final List<String> AGENT_VISIBLE_EXTERNAL_KEYS = List.of(
            "prompt.agentDebugEvidence.external.browser.status",
            "prompt.agentDebugEvidence.external.browser.evidenceNeeded",
            "prompt.agentDebugEvidence.external.browser.nextAction",
            "prompt.agentDebugEvidence.external.computerUse.status",
            "prompt.agentDebugEvidence.external.computerUse.evidenceNeeded",
            "prompt.agentDebugEvidence.external.computerUse.nextAction",
            "prompt.agentDebugEvidence.external.supabase.status",
            "prompt.agentDebugEvidence.external.supabase.evidenceNeeded",
            "prompt.agentDebugEvidence.external.supabase.nextAction");
    private static final List<String> AGENT_VISIBLE_LOCAL_LLM_KEYS = List.of(
            "prompt.agentDebugEvidence.localLlm.operatorAction.triggered",
            "prompt.agentDebugEvidence.localLlm.operatorAction.triggerReason",
            "prompt.agentDebugEvidence.localLlm.operatorAction.failureClass",
            "prompt.agentDebugEvidence.localLlm.operatorAction.nextAction",
            "prompt.agentDebugEvidence.localLlm.operatorAction.actionScore",
            "prompt.agentDebugEvidence.localLlm.operatorAction.scoreDelta",
            "prompt.agentDebugEvidence.localLlm.operatorAction.negativeSignalCount",
            "prompt.agentDebugEvidence.localLlm.operatorAction.upstreamStatus",
            "prompt.agentDebugEvidence.localLlm.operatorAction.upstreamFailureClass",
            "prompt.agentDebugEvidence.localLlm.operatorAction.upstreamNextAction");

    private ChatHarmonyTracePostprocessor() {
    }

    static String shapeAnswerForUserInstruction(Map<String, Object> meta, String userQuery, String answer) {
        return shapeAnswerForUserInstruction(meta, userQuery, answer, List.of());
    }

    static String shapeAnswerForUserInstruction(Map<String, Object> meta, String userQuery, String answer,
                                                List<RagEvidenceMetadata> finalEvidence) {
        String cleanedAnswer = exactOutputContractApplies(meta, userQuery, answer)
                ? answer
                : removeUnboundCitationLinks(answer, finalEvidence);
        if (answer != null && !answer.isBlank() && cleanedAnswer.isBlank()) {
            return NO_RELEVANT_EVIDENCE_ANSWER;
        }
        answer = cleanedAnswer;
        String text = answer == null ? "" : answer.trim();
        if (text.isBlank()) {
            return answer;
        }
        if (meta != null && Boolean.FALSE.equals(meta.get("finalAnswer.releaseAllowed"))) {
            String visible = stripInternalDiagnostics(text);
            return visible.equals(text) ? answer : visible.isBlank() ? NO_RELEVANT_EVIDENCE_ANSWER : visible;
        }
        if (exactHistoryFallback(meta)
                && "exact_remembered_values".equals(meta.get("chat.historyFallback.answerKind"))
                && SafeRedactor.hash12(text).equals(meta.get("chat.historyFallback.valueHash"))) {
            return answer;
        }
        if (exactRequestedOutputAlreadySatisfied(userQuery, text)) {
            int originalSentenceCount = sentenceCount(text);
            traceShape(meta, false, "exact_user_output_already_satisfied",
                    text.length(), text.length(), originalSentenceCount, originalSentenceCount);
            return answer;
        }
        String exactOutput = exactRequestedOutput(userQuery, text);
        if (evidenceNeededExactCandidate(exactOutput)) {
            exactOutput = null;
        }
        if (exactOutput != null) {
            int originalSentenceCount = sentenceCount(text);
            traceShape(meta, true, "exact_user_output",
                    text.length(), exactOutput.length(), originalSentenceCount, 1);
            return exactOutput;
        }
        String exactOneWordOutput = exactOneWordRequestedOutput(userQuery, text);
        if (evidenceNeededExactCandidate(exactOneWordOutput)) {
            exactOneWordOutput = null;
        }
        if (exactOneWordOutput != null) {
            int originalSentenceCount = sentenceCount(text);
            traceShape(meta, true, "exact_user_output",
                    text.length(), exactOneWordOutput.length(), originalSentenceCount, 1);
            return exactOneWordOutput;
        }
        if (userQuestionEchoAnswer(userQuery, text)) {
            int originalSentenceCount = sentenceCount(text);
            traceShape(meta, true, "user_question_echo_suppressed",
                    text.length(), NO_RELEVANT_EVIDENCE_ANSWER.length(),
                    originalSentenceCount, sentenceCount(NO_RELEVANT_EVIDENCE_ANSWER));
            return NO_RELEVANT_EVIDENCE_ANSWER;
        }
        if (currentUiModeStatusAnswer(meta, text)) {
            int originalSentenceCount = sentenceCount(text);
            traceShape(meta, false, "ui_mode_status_preserved",
                    text.length(), text.length(), originalSentenceCount, originalSentenceCount);
            return answer;
        }
        if (agentDebugExternalProofAnswer(meta, text)) {
            int originalSentenceCount = sentenceCount(text);
            traceShape(meta, false, "agent_debug_external_proof_preserved",
                    text.length(), text.length(), originalSentenceCount, originalSentenceCount);
            return answer;
        }
        String visible = stripInternalDiagnostics(text);
        if (!visible.equals(text)) {
            if (visible.isBlank()) {
                visible = NO_RELEVANT_EVIDENCE_ANSWER;
            }
            traceShape(meta, true, visible.equals(NO_RELEVANT_EVIDENCE_ANSWER)
                            ? "internal_diagnostic_answer_suppressed" : "internal_diagnostics_removed",
                    text.length(), visible.length(), sentenceCount(text), sentenceCount(visible));
            text = visible;
            answer = visible;
        }
        String citationCleaned = stripUnsupportedCitationMarkers(meta, text);
        if (!citationCleaned.equals(text)) {
            int originalSentenceCount = sentenceCount(text);
            int cleanedSentenceCount = sentenceCount(citationCleaned);
            String citationReason = "retrieval_off_direct".equals(
                    traceLabel(meta.get("chat.disambiguation.skipReason"), ""))
                    || "retrieval_off_direct".equals(
                    traceLabel(meta.get("answer.guardRecovery.skipped"), ""))
                    ? "retrieval_off_citation_markers_removed"
                    : "unverified_release_citation_markers_removed";
            traceShape(meta, true, citationReason,
                    text.length(), citationCleaned.length(), originalSentenceCount, cleanedSentenceCount);
            text = citationCleaned;
            answer = citationCleaned;
        }
        int requestedSentenceCount = requestedSentenceCount(userQuery);
        String notice = generalKnowledgePrefix(meta, text, requestedSentenceCount > 0);
        if (requestedSentenceCount <= 0) {
            // The evidence panel retains the release status. Only unwrap a complete, single code block.
            if (!notice.isEmpty() && CODE_ONLY_END.matcher(
                    com.example.lms.gptsearch.decision.ConstraintRoutingResolver.stripQuotedAndCodeSpans(userQuery)).find()) {
                String code = text.substring(notice.length()).strip();
                if (code.startsWith("```") && code.endsWith("\n```") && code.indexOf("```", 3) == code.length() - 3
                        && !code.substring(code.indexOf('\n'), code.length() - 3).isBlank()) {
                    traceShape(meta, true, "single_code_block", text.length(), code.length(), sentenceCount(text), 1);
                    return code;
                }
            }
            return answer;
        }
        boolean evidenceFallback = evidenceFallbackDiagnosticAnswer(text);
        int originalSentenceCount = sentenceCount(text);
        if (officialEvidenceInsufficientFallback(text)
                && explicitConditionalHoldRequest(userQuery)) {
            traceShape(meta, true, "conditional_hold_user_request",
                    text.length(), "HOLD".length(), originalSentenceCount, 1);
            return "HOLD";
        }
        // Keep the disclosure visible without spending the user's sentence budget on it.
        if (!notice.isEmpty()) {
            String body = text.substring(notice.length()).strip();
            // A failed search can wrap an already disclosed general-knowledge answer.
            String searchNotice = "";
            if (notice.startsWith("[")) {
                String inner = generalKnowledgePrefix(meta, body, false);
                if (!inner.isEmpty()) {
                    searchNotice = notice;
                    notice = inner;
                    body = body.substring(inner.length()).strip();
                }
            }
            String shaped = firstUserFacingSentences(body, requestedSentenceCount, userQuery,
                    evidenceFallback, finalEvidence);
            if (shaped != null && !shaped.isBlank()) {
                String label = notice.startsWith("[") ? notice
                        : notice.startsWith(com.example.lms.service.ChatWorkflow.GENERAL_KNOWLEDGE_NOTICE_KO)
                        ? "[일반 지식 · 외부 근거 미확인 · 정보가 틀릴 수 있음] "
                        : notice.startsWith("> ⚠️ 주의") ? "[일반 지식 · 외부 근거 미확인] "
                        : "[General knowledge · externally unverified] ";
                String result = searchNotice + label + shaped;
                traceShape(meta, true, "bounded_general_knowledge_notice",
                        text.length(), result.length(), originalSentenceCount, sentenceCount(result));
                return result;
            }
        }
        if (originalSentenceCount <= requestedSentenceCount && text.length() <= maxSatisfiedAnswerChars(requestedSentenceCount)) {
            if (containsMarkdownHeading(text)) {
                String cleaned = firstUserFacingSentences(text, requestedSentenceCount, userQuery, evidenceFallback, finalEvidence);
                if (cleaned != null && !cleaned.isBlank() && !cleaned.equals(text)) {
                    int cleanedSentenceCount = sentenceCount(cleaned);
                    traceShape(meta, true, sentenceShapeReason(requestedSentenceCount, false),
                            text.length(), cleaned.length(), originalSentenceCount, cleanedSentenceCount);
                    return cleaned;
                }
                if (evidenceFallback && (cleaned == null || cleaned.isBlank())) {
                    traceShape(meta, true, sentenceShapeReason(requestedSentenceCount, false) + "_no_relevant_candidate",
                            text.length(), NO_RELEVANT_EVIDENCE_ANSWER.length(),
                            originalSentenceCount, sentenceCount(NO_RELEVANT_EVIDENCE_ANSWER));
                    return NO_RELEVANT_EVIDENCE_ANSWER;
                }
            }
            traceShape(meta, false, sentenceShapeReason(requestedSentenceCount, true),
                    text.length(), text.length(), originalSentenceCount, originalSentenceCount);
            return text;
        }
        String shaped = firstUserFacingSentences(text, requestedSentenceCount, userQuery, evidenceFallback, finalEvidence);
        if (evidenceFallback && (shaped == null || shaped.isBlank())) {
            traceShape(meta, true, sentenceShapeReason(requestedSentenceCount, false) + "_no_relevant_candidate",
                    text.length(), NO_RELEVANT_EVIDENCE_ANSWER.length(),
                    originalSentenceCount, sentenceCount(NO_RELEVANT_EVIDENCE_ANSWER));
            return NO_RELEVANT_EVIDENCE_ANSWER;
        }
        if (shaped == null || shaped.isBlank() || shaped.equals(text)) {
            traceShape(meta, false, sentenceShapeReason(requestedSentenceCount, false) + "_no_safe_candidate",
                    text.length(), text.length(), originalSentenceCount, originalSentenceCount);
            return text;
        }
        int shapedSentenceCount = sentenceCount(shaped);
        traceShape(meta, true, sentenceShapeReason(requestedSentenceCount, false),
                text.length(), shaped.length(), originalSentenceCount, shapedSentenceCount);
        return shaped;
    }

    static void enrich(Map<String, Object> meta, String answer, String answerMode) {
        if (meta == null) {
            return;
        }
        String text = answer == null ? "" : answer.trim();
        int answerLength = text.length();
        int sentenceCount = sentenceCount(text);
        int evidenceCount = evidenceCount(meta);
        boolean blankGuarded = answerLength == 0
                || truthy(meta.get("chatApi.emptyFinalText"))
                || ChatApiController.isEmptyFinalTextFallback(text);
        boolean fallbackMode = containsIgnoreCase(answerMode, "fallback")
                || containsIgnoreCase(String.valueOf(meta.get("answer.mode")), "fallback");
        String shapeReason = traceLabel(meta.get("chat.harmony.postprocess.shapeReason"), "");
        boolean shapeRespected = "one_sentence_user_request".equals(shapeReason)
                || "one_sentence_user_request_already_satisfied".equals(shapeReason)
                || "sentence_count_user_request".equals(shapeReason)
                || "sentence_count_user_request_already_satisfied".equals(shapeReason)
                || "exact_user_output".equals(shapeReason)
                || "exact_user_output_already_satisfied".equals(shapeReason)
                || "ui_mode_status_preserved".equals(shapeReason)
                || "agent_debug_external_proof_preserved".equals(shapeReason);
        boolean exactHistoryFallback = exactHistoryFallback(meta);

        String decision;
        String reason;
        if (blankGuarded) {
            decision = "blank_guard";
            reason = "blank_answer_guarded";
        } else if (shapeRespected) {
            decision = "smooth_chat";
            reason = "answer_shape_respected";
        } else if (exactHistoryFallback) {
            decision = "smooth_chat";
            reason = "history_fallback_exact_answer";
        } else if (fallbackMode) {
            decision = "fallback_evidence";
            reason = "fallback_mode_answer";
        } else if (evidenceCount == 0 && answerLength < BALANCED_MIN_CHARS) {
            decision = "evidence_limited";
            reason = "short_answer_without_context";
        } else {
                decision = "smooth_chat";
            reason = "answer_flow_balanced";
        }

        boolean degraded = !"smooth_chat".equals(decision);
        double weightedScore = exactHistoryFallback
                ? 0.65d
                : roundedScore(answerLength, sentenceCount, evidenceCount, fallbackMode, blankGuarded);
        meta.put("chat.harmony.postprocess.applied", Boolean.TRUE);
        meta.put("chat.harmony.postprocess.agentVisible", Boolean.TRUE);
        meta.put("chat.harmony.postprocess.degraded", degraded);
        meta.put("chat.harmony.postprocess.decision", decision);
        meta.put("chat.harmony.postprocess.reason", reason);
        meta.put("chat.harmony.postprocess.weightedScore", weightedScore);
        meta.put("chat.harmony.postprocess.answerLength", answerLength);
        meta.put("chat.harmony.postprocess.sentenceCount", sentenceCount);
        meta.put("chat.harmony.postprocess.evidenceCount", evidenceCount);
        meta.put("prompt.agentDebugEvidence.chatHarmony.applied", Boolean.TRUE);
        meta.put("prompt.agentDebugEvidence.chatHarmony.agentVisible", Boolean.TRUE);
        meta.put("prompt.agentDebugEvidence.chatHarmony.degraded", degraded);
        meta.put("prompt.agentDebugEvidence.chatHarmony.decision", decision);
        meta.put("prompt.agentDebugEvidence.chatHarmony.reason", reason);
        meta.put("prompt.agentDebugEvidence.chatHarmony.weightedScore", weightedScore);
        meta.put("prompt.agentDebugEvidence.chatHarmony.evidenceCount", evidenceCount);
        traceHarmonyBreadcrumbs(degraded, decision, reason, weightedScore, answerLength, sentenceCount, evidenceCount);
        copyVirtualMatrixBreadcrumbs(meta);
        promoteLlmStageBoundaryUpstream(meta);
        copyAgentVisibleExternalBreadcrumbs(meta);
        copyAgentVisibleLocalLlmBreadcrumbs(meta);
        traceDebugAiNextAction(meta, decision, reason);
    }

    private static boolean exactHistoryFallback(Map<String, Object> meta) {
        if (meta == null) {
            return false;
        }
        String answerKind = traceLabel(meta.get("chat.historyFallback.answerKind"), "");
        return truthy(meta.get("chat.historyFallback.exactCodeOnly"))
                || truthy(meta.get("chat.historyFallback.exactValueOnly"))
                || "exact_code_only".equalsIgnoreCase(answerKind)
                || "exact_value_only".equalsIgnoreCase(answerKind);
    }

    private static boolean agentDebugExternalProofAnswer(Map<String, Object> meta, String answer) {
        if (meta == null || !truthy(meta.get("chat.agentDebugEvidence.directAnswer"))) {
            return false;
        }
        String lower = answer == null ? "" : answer.toLowerCase(Locale.ROOT);
        return lower.contains("browser:")
                && lower.contains("computer:")
                && lower.contains("supabase:");
    }

    private static boolean currentUiModeStatusAnswer(Map<String, Object> meta, String answer) {
        if (meta == null || !truthy(meta.get("chat.uiModeStatus.directAnswer"))) {
            return false;
        }
        String lower = answer == null ? "" : answer.toLowerCase(Locale.ROOT);
        return lower.contains("search:")
                && lower.contains("rag:")
                && lower.contains("request-local evidence");
    }

    private static boolean exactOutputContractApplies(Map<String, Object> meta, String userQuery, String answer) {
        String text = answer == null ? "" : answer.trim();
        if (text.isBlank()) {
            return false;
        }
        if (exactHistoryFallback(meta)
                && "exact_remembered_values".equals(meta.get("chat.historyFallback.answerKind"))
                && SafeRedactor.hash12(text).equals(meta.get("chat.historyFallback.valueHash"))) {
            return true;
        }
        if (exactRequestedOutputAlreadySatisfied(userQuery, text)) {
            return true;
        }
        String exactOutput = exactRequestedOutput(userQuery, text);
        if (evidenceNeededExactCandidate(exactOutput)) {
            exactOutput = null;
        }
        if (exactOutput != null) {
            return true;
        }
        String exactOneWordOutput = exactOneWordRequestedOutput(userQuery, text);
        if (evidenceNeededExactCandidate(exactOneWordOutput)) {
            exactOneWordOutput = null;
        }
        return exactOneWordOutput != null;
    }

    private static String removeUnboundCitationLinks(String answer, List<RagEvidenceMetadata> finalEvidence) {
        if (answer == null || answer.isBlank()) return answer;
        String source = removeCitationReferenceDefinitionLines(answer, Set.of(), true);
        boolean citationRemoved = !source.equals(answer);
        List<CitationSpan> literals = citationLiteralSpans(source);
        boolean referenceDefinitions = !citationReferenceDefinitions(source, literals).isEmpty();
        Matcher link = PUBLIC_CITATION_LINK.matcher(source).useTransparentBounds(true);
        Set<String> removedReferenceLabels = new HashSet<>();
        StringBuilder cleaned = new StringBuilder(source.length());
        int position = 0;
        for (CitationSpan prose : citationProseSpans(source, literals)) {
            link.region(prose.start(), prose.end());
            while (link.find()) {
                String replacement = citationLinkReplacement(
                        source, link, finalEvidence, referenceDefinitions, removedReferenceLabels);
                citationRemoved |= replacement.isEmpty();
                cleaned.append(source, position, link.start()).append(replacement);
                position = link.end();
            }
        }
        String result = cleaned.append(source, position, source.length()).toString();
        result = removeCitationReferenceDefinitionLines(result, removedReferenceLabels, false);
        return citationRemoved ? cleanupCitationRemovalWhitespace(result) : result;
    }

    private static String citationLinkReplacement(String answer, Matcher link, List<RagEvidenceMetadata> finalEvidence,
                                                  boolean referenceDefinitions, Set<String> removedReferenceLabels) {
        String marker = link.group("marker");
        String reference = link.group("reference");
        if (isWebCitationMarker(marker)) {
            if (reference != null && !reference.isBlank()) {
                removedReferenceLabels.add(reference.strip().toLowerCase(Locale.ROOT));
            }
            return webCitationReplacement(answer, link, marker, finalEvidence);
        }
        String rawDestination = link.group("destination");
        if (rawDestination != null) {
            String url = citationDestinationUrl(rawDestination);
            boolean bound = url != null && finalEvidence != null && finalEvidence.stream().anyMatch(evidence ->
                    evidence != null && marker.equals(evidence.marker()) && url.equals(evidence.source()));
            return bound ? "[" + marker + "](" + url + ")" : "";
        }
        if (reference != null) {
            return referenceDefinitions ? "" : link.group();
        }
        return referenceDefinitions || citationLinkSyntaxFollows(answer, link.end())
                ? "\\[" + marker + "]" : link.group();
    }

    private static String webCitationReplacement(String answer, Matcher link, String marker,
                                                 List<RagEvidenceMetadata> finalEvidence) {
        RagEvidenceMetadata binding = uniqueFinalWebEvidence(finalEvidence, marker);
        if (binding == null) {
            return "";
        }
        String rawDestination = link.group("destination");
        if (rawDestination != null) {
            String url = citationDestinationUrl(rawDestination);
            return FinalAnswerPostProcessor.matchesWebCitationDestination(binding.source(), url)
                    ? "[" + marker + "](" + url + ")" : "";
        }
        if (link.group("reference") != null) {
            return "";
        }
        if (citationLinkSyntaxFollows(answer, link.end())) {
            return "\\[" + marker + "]";
        }
        return link.group();
    }

    private static boolean citationLinkSyntaxFollows(String value, int markerEnd) {
        int suffix = markerEnd;
        while (suffix < value.length() && Character.isWhitespace(value.charAt(suffix))) suffix++;
        if (suffix == value.length()) return false;
        // A link can still wrap an inline literal beyond the prose match.
        return value.charAt(suffix) == '(' || (value.charAt(suffix) == '['
                && CITATION_REFERENCE_LINK.matcher(value).region(markerEnd, value.length()).lookingAt());
    }

    private static String removeCitationReferenceDefinitionLines(String value, Set<String> labels,
                                                                 boolean webMarkerLabels) {
        if (value == null || value.isBlank()
                || (!webMarkerLabels && (labels == null || labels.isEmpty()))) {
            return value;
        }
        int position = 0;
        StringBuilder visible = new StringBuilder(value.length());
        for (CitationReferenceDefinition definition : citationReferenceDefinitions(value, citationLiteralSpans(value))) {
            String label = definition.label();
            if ((webMarkerLabels && isWebCitationMarker(label))
                    || (labels != null && labels.contains(label.strip().toLowerCase(Locale.ROOT)))) {
                visible.append(value, position, definition.start());
                position = citationLineEnd(value, definition.contentEnd());
            }
        }
        return position == 0 ? value : visible.append(value, position, value.length()).toString();
    }

    private static List<CitationReferenceDefinition> citationReferenceDefinitions(String value, List<CitationSpan> literals) {
        List<CitationReferenceDefinition> definitions = new ArrayList<>();
        Matcher definition = CITATION_REFERENCE_DEFINITION_LINE.matcher(value);
        int literalIndex = 0;
        while (definition.find()) {
            while (literalIndex < literals.size() && literals.get(literalIndex).end() <= definition.start()) {
                literalIndex++;
            }
            if (literalIndex == literals.size() || definition.start() < literals.get(literalIndex).start()) {
                definitions.add(new CitationReferenceDefinition(definition.start(), definition.end(),
                        definition.group("label")));
            }
        }
        return definitions;
    }

    private static boolean isWebCitationMarker(String marker) {
        return marker != null && !marker.isEmpty()
                && (marker.charAt(0) == 'W' || marker.charAt(0) == 'w');
    }

    private static RagEvidenceMetadata uniqueFinalWebEvidence(List<RagEvidenceMetadata> finalEvidence, String marker) {
        if (finalEvidence == null || finalEvidence.isEmpty() || marker == null) {
            return null;
        }
        RagEvidenceMetadata candidate = null;
        int matches = 0;
        for (RagEvidenceMetadata source : finalEvidence) {
            if (source != null && marker.equals(source.marker())) {
                matches++;
                candidate = source;
            }
        }
        if (matches != 1 || candidate == null || !"WEB".equalsIgnoreCase(candidate.kind())) {
            return null;
        }
        return safePublicEvidenceUrl(candidate.source()) ? candidate : null;
    }

    private static boolean safePublicEvidenceUrl(String url) {
        return url != null && !url.isBlank()
                && RagEvidenceAttributionService.sanitizePublicUrl(url) != null;
    }

    private static String citationDestinationUrl(String rawDestination) {
        if (rawDestination == null || rawDestination.isBlank()) {
            return null;
        }
        Matcher destination = MARKDOWN_DESTINATION.matcher(rawDestination.strip());
        if (!destination.matches()) {
            return null;
        }
        return destination.group("angle") != null ? destination.group("angle") : destination.group("plain");
    }

    private static String cleanupCitationRemovalWhitespace(String value) {
        if (value == null || value.isBlank()) {
            return value;
        }
        return transformCitationProse(value, ChatHarmonyTracePostprocessor::cleanCitationWhitespaceSegment);
    }

    private static String cleanCitationWhitespaceSegment(String value) {
        return value
                .replaceAll("[ \\t]{2,}", " ")
                .replaceAll("[ \\t]+([.,!?;:，。！？])", "$1")
                .replaceAll("(?m)^[ \\t]+$", "");
    }

    private static String removeCitationMarkersOutsideLiterals(String answer) {
        return transformCitationProse(answer, prose -> PUBLIC_CITATION_LINK.matcher(prose).replaceAll(""));
    }

    private static String stripEmphasisOutsideCitationLiterals(String value) {
        if (value == null || value.isBlank()) {
            return value == null ? "" : value;
        }
        return transformCitationProse(value, ChatHarmonyTracePostprocessor::stripMarkdownEmphasisArtifacts);
    }

    private static String transformCitationProse(String value, UnaryOperator<String> transform) {
        StringBuilder cleaned = new StringBuilder(value.length());
        int position = 0;
        for (CitationSpan literal : citationLiteralSpans(value)) {
            cleaned.append(transform.apply(value.substring(position, literal.start())));
            cleaned.append(value, literal.start(), literal.end());
            position = literal.end();
        }
        cleaned.append(transform.apply(value.substring(position)));
        return cleaned.toString();
    }

    private record CitationSpan(int start, int end) {}

    private record CitationReferenceDefinition(int start, int contentEnd, String label) {}

    private record CitationQuotePrefix(int depth, int contentStart) {}

    private record CitationFence(int start, int quoteDepth, String delimiter) {}

    private static List<CitationSpan> citationLiteralSpans(String text) {
        List<CitationSpan> literals = new ArrayList<>();
        CitationProse prose = new CitationProse(text, literals);
        var displayMath = citationDisplayMathSpans(text);
        int displayIndex = 0;
        CitationFence fence = null;
        for (int lineStart = 0; lineStart < text.length();) {
            int contentEnd = citationLineContentEnd(text, lineStart);
            int lineEnd = citationLineEnd(text, contentEnd);
            CitationQuotePrefix quote = citationQuotePrefix(text, lineStart, contentEnd);
            String content = text.substring(quote.contentStart(), contentEnd);
            if (fence != null && quote.depth() < fence.quoteDepth()) {
                literals.add(new CitationSpan(fence.start(), lineStart));
                fence = null;
            }
            while (displayIndex < displayMath.size() && displayMath.get(displayIndex).start() < lineStart) {
                displayIndex++;
            }
            if (fence == null && displayIndex < displayMath.size()
                    && displayMath.get(displayIndex).start() == lineStart) {
                var display = displayMath.get(displayIndex++);
                prose.flushProse(lineStart);
                literals.add(new CitationSpan(lineStart, display.end()));
                lineStart = display.end();
                continue;
            }
            if (fence != null) {
                if (quote.depth() == fence.quoteDepth() && closesCitationFence(content, fence.delimiter())) {
                    literals.add(new CitationSpan(fence.start(), lineEnd));
                    fence = null;
                }
            } else if (content.strip().isEmpty()) {
                prose.flushProse(lineStart);
            } else {
                fence = openingCitationFence(content, lineStart, quote.depth());
                if (fence != null) {
                    prose.flushProse(lineStart);
                } else {
                    prose.acceptLine(content, quote.depth(), lineStart, lineEnd);
                }
            }
            lineStart = lineEnd;
        }
        if (fence != null) {
            literals.add(new CitationSpan(fence.start(), text.length()));
        } else {
            prose.flushProse(text.length());
        }
        return literals;
    }

    private static List<RagEvidenceAttributionService.MarkdownCodeSpan> citationDisplayMathSpans(String text) {
        if (!text.contains("$$") && !text.contains("\\[")) return List.of();
        Matcher links = CITATION_MATH_LINK_BOUNDARY.matcher(text);
        return RagEvidenceAttributionService.markdownCodeSpans(text).stream()
                .filter(span -> text.startsWith("$$", span.start()) || text.startsWith("\\[", span.start()))
                .filter(span -> !links.region(span.start(), span.end()).find())
                .toList();
    }

    private static final class CitationProse {
        private final String text;
        private final List<CitationSpan> literals;
        private boolean proseOpen;
        private int proseStart;
        private int proseDepth;
        private boolean inListItem;

        private CitationProse(String text, List<CitationSpan> literals) {
            this.text = text;
            this.literals = literals;
        }

        private void acceptLine(String content, int depth, int lineStart, int lineEnd) {
            if (CITATION_ATX_HEADING.matcher(content).matches()) {
                flushProse(lineStart);
                addCitationInlineSpans(text, lineStart, lineEnd, literals);
                return;
            }
            boolean setextUnderline = proseOpen && depth == proseDepth
                    && CITATION_SETEXT_UNDERLINE.matcher(content).matches();
            if (setextUnderline || CITATION_THEMATIC_BREAK.matcher(content).matches()) {
                flushProse(lineStart);
                return;
            }
            if (proseOpen && (depth > proseDepth || isInterruptingListItem(content, inListItem))) {
                flushProse(lineStart);
            }
            if (!proseOpen) {
                proseOpen = true;
                proseStart = lineStart;
                inListItem = isAnyListItem(content);
                proseDepth = depth;
            }
        }

        private void flushProse(int end) {
            if (proseOpen) {
                addCitationInlineSpans(text, proseStart, end, literals);
            }
            proseOpen = false;
            inListItem = false;
        }
    }

    private static boolean isAnyListItem(String content) {
        return CITATION_LIST_ITEM.matcher(content).matches();
    }

    private static boolean isInterruptingListItem(String content, boolean inListItem) {
        return inListItem ? isAnyListItem(content) : CITATION_INTERRUPTING_LIST_ITEM.matcher(content).lookingAt();
    }

    private static int citationLineContentEnd(String text, int lineStart) {
        int end = lineStart;
        while (end < text.length() && text.charAt(end) != '\r' && text.charAt(end) != '\n') end++;
        return end;
    }

    private static int citationLineEnd(String text, int contentEnd) {
        if (contentEnd == text.length()) return contentEnd;
        return text.charAt(contentEnd) == '\r' && contentEnd + 1 < text.length()
                && text.charAt(contentEnd + 1) == '\n' ? contentEnd + 2 : contentEnd + 1;
    }

    private static CitationQuotePrefix citationQuotePrefix(String text, int lineStart, int contentEnd) {
        int contentStart = lineStart;
        int depth = 0;
        while (contentStart < contentEnd) {
            int marker = contentStart;
            while (marker < contentEnd && isHorizontalSpace(text.charAt(marker))) marker++;
            if (marker == contentEnd || text.charAt(marker) != '>') break;
            depth++;
            contentStart = marker + 1;
            if (contentStart < contentEnd && isHorizontalSpace(text.charAt(contentStart))) contentStart++;
        }
        return new CitationQuotePrefix(depth, contentStart);
    }

    private static boolean isHorizontalSpace(char c) {
        return c == ' ' || c == '\t';
    }

    private static CitationFence openingCitationFence(String content, int lineStart, int quoteDepth) {
        Matcher open = CITATION_FENCE_OPEN.matcher(content);
        if (!open.matches()) return null;
        return new CitationFence(lineStart, quoteDepth, open.group(1) != null ? open.group(1) : open.group(2));
    }

    private static boolean closesCitationFence(String content, String delimiter) {
        Matcher close = CITATION_FENCE_CLOSE.matcher(content);
        return close.matches() && close.group(1).startsWith(delimiter);
    }

    private static void addCitationInlineSpans(String text, int start, int end, List<CitationSpan> literals) {
        Matcher math = CITATION_INLINE_MATH.matcher(text).useTransparentBounds(true);
        Matcher links = CITATION_MATH_LINK_BOUNDARY.matcher(text);
        for (int i = start; i < end;) {
            char current = text.charAt(i);
            // A delimiter inside a link destination cannot open math or interrupt citation validation.
            if ((current == '[' || current == 'h' || current == 'H') && links.region(i, end).lookingAt()) {
                i = links.end();
                continue;
            }
            if (current == '$' && math.region(i, end).lookingAt()
                    && !links.region(i, math.end()).find()) {
                literals.add(new CitationSpan(i, math.end()));
                i = math.end();
                continue;
            }
            if (current == '\\' && i + 1 < end && isMarkdownAsciiPunctuation(text.charAt(i + 1))) {
                i += 2;
                continue;
            }
            if (current != '`') {
                i++;
                continue;
            }
            int openStart = i;
            i = citationBacktickRunEnd(text, i, end);
            int tickLen = i - openStart;
            for (int j = i; j < end;) {
                if (text.charAt(j) != '`') {
                    j++;
                    continue;
                }
                // Backslashes are literal while looking for the closing run.
                int closeEnd = citationBacktickRunEnd(text, j, end);
                if (closeEnd - j == tickLen) {
                    literals.add(new CitationSpan(openStart, closeEnd));
                    i = closeEnd;
                    break;
                }
                j = closeEnd;
            }
        }
    }

    private static int citationBacktickRunEnd(String text, int start, int end) {
        int next = start + 1;
        while (next < end && text.charAt(next) == '`') {
            next++;
        }
        return next;
    }

    private static boolean isMarkdownAsciiPunctuation(char value) {
        return "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~".indexOf(value) >= 0;
    }

    private static List<CitationSpan> citationProseSpans(String text, List<CitationSpan> literals) {
        List<CitationSpan> prose = new ArrayList<>();
        int position = 0;
        for (CitationSpan literal : literals) {
            if (position < literal.start()) prose.add(new CitationSpan(position, literal.start()));
            position = literal.end();
        }
        if (position < text.length()) prose.add(new CitationSpan(position, text.length()));
        return prose;
    }

    private static String stripUnsupportedCitationMarkers(Map<String, Object> meta, String answer) {
        if (answer == null || answer.isBlank() || !citationMarkersUnsupported(meta)) {
            return answer == null ? "" : answer;
        }
        String cleaned = removeCitationMarkersOutsideLiterals(answer);
        if (cleaned.equals(answer)) {
            return answer;
        }
        return cleanupCitationRemovalWhitespace(stripEmphasisOutsideCitationLiterals(cleaned)).trim();
    }

    private static boolean citationMarkersUnsupported(Map<String, Object> meta) {
        if (meta == null || evidenceCount(meta) > 0) {
            return false;
        }
        String skipReason = traceLabel(meta.get("chat.disambiguation.skipReason"), "");
        String guardSkipped = traceLabel(meta.get("answer.guardRecovery.skipped"), "");
        if ("retrieval_off_direct".equals(skipReason)
                || "retrieval_off_direct".equals(guardSkipped)) {
            return true;
        }
        return Boolean.TRUE.equals(meta.get("finalAnswer.releaseAllowed"))
                && Boolean.FALSE.equals(meta.get("finalAnswer.evidenceReleaseRequired"))
                && "evidence_unverified_release".equals(
                        traceLabel(meta.get("finalAnswer.releaseReason"), ""))
                && meta.get("prompt.citableEvidenceCount") instanceof Number citable
                && citable.doubleValue() == 0.0d
                && meta.get("prompt.citableEvidenceRenderedCount") instanceof Number rendered
                && rendered.doubleValue() == 0.0d
                && meta.get("rag.evidence.promotion.promotedCount") instanceof Number promoted
                && promoted.doubleValue() == 0.0d;
    }

    private static String stripMarkdownEmphasisArtifacts(String value) {
        if (value == null || value.isBlank()) {
            return value == null ? "" : value;
        }
        return value
                .replaceAll("\\*\\*([^*\\r\\n]{1,240})\\*\\*", "$1")
                .replaceAll("(?<!\\*)\\*\\*(?!\\*)", "");
    }

    private static boolean explicitOneSentenceRequest(String lower) {
        return lower.contains("one sentence")
                || lower.contains("single sentence")
                || lower.contains("one-line")
                || lower.contains("one line")
                || containsStandaloneKoreanPhrase(lower, "\ud55c \ubb38\uc7a5")
                || containsStandaloneKoreanPhrase(lower, "\ud55c\ubb38\uc7a5")
                || containsStandaloneKoreanPhrase(lower, "\ud55c \uc904")
                || containsStandaloneKoreanPhrase(lower, "\ud55c\uc904");
    }

    private static String generalKnowledgePrefix(Map<String, Object> meta, String text, boolean bounded) {
        if (meta == null || !Boolean.TRUE.equals(meta.get("finalAnswer.releaseAllowed"))) return "";
        Object reason = meta.get("finalAnswer.releaseReason");
        if (!"verification_insufficient_parametric_release".equals(reason)
                && !"evidence_unverified_release".equals(reason)) return "";
        // A search failure is a disclosure, not the first sentence of the answer.
        if (bounded) {
            String searchKo = "[웹 검색 미확인 · 일반 지식 참고]\n\n";
            String searchEn = "[Web search unavailable · Unverified general answer]\n\n";
            if (text.startsWith(searchKo)) return searchKo;
            if (text.startsWith(searchEn)) return searchEn;
        }
        String ko = "> ⚠️ 주의: 외부 검색 근거가 충분하지 않아 모델의 사전학습 지식(Parametric Knowledge)을 바탕으로 작성된 답변입니다. 최신 사실이나 공식 발표는 반드시 1차 출처를 직접 확인해 주세요.\n\n";
        String en = "> ⚠️ Note: This explanation is based on general model knowledge. Check current facts against primary sources.\n\n";
        String currentKo = com.example.lms.service.ChatWorkflow.GENERAL_KNOWLEDGE_NOTICE_KO + "\n\n";
        if (text.startsWith(currentKo)) return currentKo;
        if (text.startsWith(ko)) return ko;
        if (text.startsWith(en)) return en;
        return "";
    }

    private static int requestedSentenceCount(String query) {
        String lower = VerbosityDetector.globalSentenceInstruction(query).toLowerCase(Locale.ROOT);
        if (lower.isBlank()) {
            return 0;
        }
        if (CONFLICTING_SENTENCE_LIMIT.matcher(lower).find()) {
            return 0;
        }
        if (explicitOneSentenceRequest(lower)) {
            return 1;
        }
        int english = englishSentenceLimit(lower);
        if (english > 0) {
            return english;
        }
        return koreanSentenceLimit(lower);
    }

    private static int englishSentenceLimit(String lower) {
        if (lower == null || lower.isBlank()) {
            return 0;
        }
        Matcher digit = Pattern.compile("\\b([2-5])\\s*(?:sentences?|lines?)\\s*(?:only|max|maximum|or less)?\\b")
                .matcher(lower);
        if (digit.find()) {
            return Integer.parseInt(digit.group(1));
        }
        Matcher word = Pattern.compile("\\b(two|three|four|five)\\s+(?:sentences?|lines?)\\s*(?:only|max|maximum|or less)?\\b")
                .matcher(lower);
        if (word.find()) {
            return switch (word.group(1)) {
                case "two" -> 2;
                case "three" -> 3;
                case "four" -> 4;
                case "five" -> 5;
                default -> 0;
            };
        }
        return 0;
    }

    private static int koreanSentenceLimit(String lower) {
        if (lower == null || lower.isBlank()) {
            return 0;
        }
        return firstPositiveSentenceLimit(
                koreanSentenceLimit(lower, "(?:\ub450|2)", 2),
                koreanSentenceLimit(lower, "(?:\uc138|3)", 3),
                koreanSentenceLimit(lower, "(?:\ub124|4)", 4),
                koreanSentenceLimit(lower, "(?:\ub2e4\uc12f|5)", 5));
    }

    private static int koreanSentenceLimit(String lower, String numberPattern, int value) {
        String pattern = numberPattern
                + "\\s*\ubb38\uc7a5\\s*(?:\ub9cc|\uc774\ub0b4|\uc548\uc73c\ub85c|\ub0b4\ub85c|\uc73c\ub85c|\ub85c)";
        return Pattern.compile(pattern).matcher(lower).find() ? value : 0;
    }

    private static int firstPositiveSentenceLimit(int... values) {
        if (values == null) {
            return 0;
        }
        for (int value : values) {
            if (value > 0) {
                return value;
            }
        }
        return 0;
    }

    private static int maxSatisfiedAnswerChars(int requestedSentenceCount) {
        return Math.max(220, Math.min(900, requestedSentenceCount * 240));
    }

    private static String sentenceShapeReason(int requestedSentenceCount, boolean alreadySatisfied) {
        if (requestedSentenceCount <= 1) {
            return alreadySatisfied ? "one_sentence_user_request_already_satisfied" : "one_sentence_user_request";
        }
        return alreadySatisfied ? "sentence_count_user_request_already_satisfied" : "sentence_count_user_request";
    }

    private static boolean exactRequestedOutputAlreadySatisfied(String query, String answer) {
        if (numericOnlyOutputAlreadySatisfied(query, answer)) {
            return true;
        }
        if (!explicitExactOutputRequest(query) || answer == null || answer.isBlank()) {
            return false;
        }
        String requested = requestedExactOutputValue(query);
        if (requested == null || requested.isBlank()) {
            return false;
        }
        return requested.equals(stripWrappingPunctuation(answer.trim()));
    }

    private static boolean numericOnlyOutputAlreadySatisfied(String query, String answer) {
        if (query == null || query.isBlank() || answer == null || answer.isBlank()) {
            return false;
        }
        String lower = query.toLowerCase(Locale.ROOT);
        boolean numericOnlyRequested = lower.contains("\uC22B\uC790\uB9CC")
                || lower.contains("only the number")
                || lower.contains("number only")
                || lower.contains("numeric only");
        if (!numericOnlyRequested) {
            return false;
        }
        return answer.trim().matches("[+-]?(?:\\d{1,3}(?:,\\d{3})+|\\d+)(?:\\.\\d+)?(?:[eE][+-]?\\d+)?");
    }

    private static String exactRequestedOutput(String query, String answer) {
        if (!explicitExactOutputRequest(query) || answer == null || answer.isBlank()) {
            return null;
        }
        String literal = requestedExactLiteral(query);
        String requested = (literal == null || literal.isBlank()) ? requestedExactToken(query) : literal;
        if (requested == null || requested.isBlank()) {
            return null;
        }
        String normalizedAnswer = stripWrappingPunctuation(answer.trim());
        if (requested.equals(normalizedAnswer)) {
            return null;
        }
        if (literal != null && !literal.isBlank()) {
            return requested;
        }
        if (!normalizedAnswer.startsWith(requested)) {
            return null;
        }
        String remainder = normalizedAnswer.substring(requested.length()).trim();
        if (!trailingExactInstructionEcho(remainder)) {
            return null;
        }
        return requested;
    }

    private static boolean evidenceNeededExactCandidate(String candidate) {
        if (candidate == null || candidate.isBlank()) {
            return false;
        }
        return candidate.trim().matches(
                "(?i)evidence_needed(?:\\s+(?:as\\s+)?(?:one|single)\\s+word)?");
    }

    private static boolean userQuestionEchoAnswer(String query, String answer) {
        if (query == null || query.isBlank() || answer == null || answer.isBlank()) {
            return false;
        }
        String normalizedQuery = normalizeEchoComparableText(query);
        String normalizedAnswer = normalizeEchoComparableText(answer);
        return !normalizedQuery.isBlank() && normalizedQuery.equals(normalizedAnswer);
    }

    private static String normalizeEchoComparableText(String value) {
        if (value == null || value.isBlank()) {
            return "";
        }
        return value.toLowerCase(Locale.ROOT)
                .replaceAll("[\\p{Punct}\\p{IsPunctuation}\\s]+", "")
                .trim();
    }

    private static boolean explicitExactOutputRequest(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String lower = query.toLowerCase(Locale.ROOT);
        boolean exactIntent = lower.contains("exactly")
                || lower.contains("return exact")
                || lower.contains("reply exact")
                || Pattern.compile("\\b(?:reply|respond|answer|return)\\s+with\\b").matcher(lower).find()
                || lower.contains("\uc815\ud655\ud788");
        boolean outputOnlyIntent = lower.contains("only")
                || lower.contains("no explanation")
                || lower.contains("without explanation")
                || lower.contains("\ub9cc")
                || lower.contains("\uc124\uba85 \uae08\uc9c0");
        return exactIntent && outputOnlyIntent;
    }

    private static String requestedExactOutputValue(String query) {
        String literal = requestedExactLiteral(query);
        if (literal != null && !literal.isBlank()) {
            return literal;
        }
        return requestedExactToken(query);
    }

    private static String requestedExactLiteral(String query) {
        if (query == null || query.isBlank()) {
            return null;
        }
        Pattern marker = Pattern.compile(
                "(?iu)\\b(?:reply|respond|answer|return)\\s+with\\s+(.+?)\\s+"
                        + "(?:only|no\\s+explanation|without\\s+explanation)\\b");
        Matcher matcher = marker.matcher(query);
        String requested = null;
        while (matcher.find()) {
            requested = normalizeExactLiteralCandidate(matcher.group(1));
        }
        return requested == null || requested.isBlank() ? null : requested;
    }

    private static String normalizeExactLiteralCandidate(String value) {
        if (value == null || value.isBlank()) {
            return "";
        }
        String normalized = stripWrappingPunctuation(value)
                .replaceAll("\\s+", " ")
                .trim()
                .replaceFirst("(?i)^(?:exactly|exact)\\s+", "")
                .trim();
        if (normalized.length() < 2 || normalized.length() > 120) {
            return "";
        }
        if (!Pattern.compile("[\\p{L}\\p{Nd}]").matcher(normalized).find()) {
            return "";
        }
        return normalized;
    }

    private static String requestedExactToken(String query) {
        if (query == null || query.isBlank()) {
            return null;
        }
        java.util.regex.Matcher matcher =
                java.util.regex.Pattern.compile("\\b[A-Za-z0-9][A-Za-z0-9_.:-]{2,80}\\b").matcher(query);
        String best = null;
        while (matcher.find()) {
            String token = matcher.group();
            if (exactRequestStopToken(token)) {
                continue;
            }
            if (best == null || token.length() > best.length()) {
                best = token;
            }
        }
        return best;
    }

    private static String exactOneWordRequestedOutput(String query, String answer) {
        if (!explicitOneWordOnlyRequest(query) || answer == null || answer.isBlank()) {
            return null;
        }
        String requested = requestedOneWordToken(query);
        if (requested == null || requested.isBlank()) {
            return null;
        }
        String normalizedAnswer = stripWrappingPunctuation(answer.trim());
        if (requested.equals(normalizedAnswer)) {
            return null;
        }
        return requested;
    }

    private static boolean explicitOneWordOnlyRequest(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String lower = query.toLowerCase(Locale.ROOT);
        boolean oneWordIntent = lower.contains("one word")
                || lower.contains("single word")
                || containsStandaloneKoreanPhrase(lower, "\uD55C \uB2E8\uC5B4")
                || containsStandaloneKoreanPhrase(lower, "\uD55C\uB2E8\uC5B4");
        boolean outputOnlyIntent = lower.contains("only")
                || lower.contains("\uB9CC")
                || lower.contains("no explanation")
                || lower.contains("without explanation")
                || lower.contains("\uC124\uBA85 \uAE08\uC9C0");
        return oneWordIntent && outputOnlyIntent;
    }

    private static String requestedOneWordToken(String query) {
        if (query == null || query.isBlank()) {
            return null;
        }
        Pattern quotedTokenBeforeMarker = Pattern.compile(
                "(?iu)[`\"'\u201C\u201D\u2018\u2019]"
                        + "([\\p{L}\\p{Nd}][\\p{L}\\p{Nd}_.:-]{0,80})"
                        + "[`\"'\u201C\u201D\u2018\u2019]\\s*"
                        + "(?:\uD55C\\s*\uB2E8\uC5B4(?:\uB85C)?\\s*\uB9CC|one\\s+word\\s+only|single\\s+word\\s+only)");
        Matcher quotedMatcher = quotedTokenBeforeMarker.matcher(query);
        String requested = null;
        while (quotedMatcher.find()) {
            requested = quotedMatcher.group(1);
        }
        if (requested != null) {
            return requested;
        }
        Pattern tokenBeforeMarker = Pattern.compile(
                "(?iu)\\b([A-Za-z0-9][A-Za-z0-9_.:-]{0,80})\\b\\s*"
                        + "(?:\uD55C\\s*\uB2E8\uC5B4(?:\uB85C)?\\s*\uB9CC|one\\s+word\\s+only|single\\s+word\\s+only)");
        Matcher matcher = tokenBeforeMarker.matcher(query);
        while (matcher.find()) {
            requested = matcher.group(1);
        }
        return requested;
    }

    private static boolean exactRequestStopToken(String token) {
        if (token == null || token.isBlank()) {
            return true;
        }
        String lower = token.toLowerCase(Locale.ROOT);
        return lower.equals("reply")
                || lower.equals("respond")
                || lower.equals("return")
                || lower.equals("answer")
                || lower.equals("with")
                || lower.equals("exactly")
                || lower.equals("exact")
                || lower.equals("only")
                || lower.equals("line")
                || lower.equals("one")
                || lower.equals("single")
                || lower.equals("sentence")
                || lower.equals("explanation")
                || lower.equals("without")
                || lower.equals("please");
    }

    private static String stripWrappingPunctuation(String value) {
        if (value == null) {
            return "";
        }
        String stripped = value.trim();
        stripped = stripped.replaceAll("^[`\"'\\u201C\\u201D\\u2018\\u2019]+", "");
        stripped = stripped.replaceAll("[`\"'\\u201C\\u201D\\u2018\\u2019.。!！?？]+$", "");
        return stripped.trim();
    }

    private static boolean trailingExactInstructionEcho(String remainder) {
        if (remainder == null) {
            return false;
        }
        String normalized = stripWrappingPunctuation(remainder)
                .replaceAll("\\s+", " ")
                .trim()
                .toLowerCase(Locale.ROOT);
        return normalized.matches("(?:one[- ]?line|single[- ]?line|one sentence|single sentence)")
                || normalized.matches("(?:\ud55c\\s*\uc904|\ud55c\uc904|\ud55c\\s*\ubb38\uc7a5|\ud55c\ubb38\uc7a5)(?:\ub9cc)?")
                || normalized.equals("only")
                || normalized.equals("\ub9cc");
    }

    private static boolean containsStandaloneKoreanPhrase(String text, String phrase) {
        if (text == null || text.isBlank() || phrase == null || phrase.isBlank()) {
            return false;
        }
        int index = -1;
        while ((index = text.indexOf(phrase, index + 1)) >= 0) {
            if (index == 0 || !isHangulSyllable(text.charAt(index - 1))) {
                return true;
            }
        }
        return false;
    }

    private static boolean isHangulSyllable(char ch) {
        return ch >= '\uAC00' && ch <= '\uD7A3';
    }

    private static String firstUserFacingSentence(String text) {
        return firstUserFacingSentences(text, 1);
    }

    private static String firstUserFacingSentences(String text, int maxSentences) {
        return firstUserFacingSentences(text, maxSentences, "", false, List.of());
    }

    private static String firstUserFacingSentences(String text, int maxSentences,
                                                   String userQuery,
                                                   boolean requireQueryRelevance,
                                                   List<RagEvidenceMetadata> evidence) {
        int limit = Math.max(1, Math.min(5, maxSentences));
        List<String> candidates = sentenceSegments(text, evidence);
        ArrayList<String> normalizedCandidates = new ArrayList<>();
        ArrayList<String> highSignal = new ArrayList<>();
        for (String candidate : candidates) {
            String normalized = normalizeCandidateSentence(candidate);
            if (!normalized.isBlank()) {
                normalizedCandidates.add(normalized);
                if (!lowSignalWrapperSentence(normalized)) {
                    highSignal.add(normalized);
                }
            }
        }
        List<String> source = highSignal.isEmpty() ? normalizedCandidates : highSignal;
        if (requireQueryRelevance && !source.isEmpty()) {
            List<String> keywords = userQueryKeywords(userQuery);
            if (!keywords.isEmpty()) {
                ArrayList<String> relevant = new ArrayList<>();
                String bestSingleSentence = null;
                int bestSingleSentenceScore = 0;
                for (String candidate : source) {
                    int score = queryRelevanceScore(candidate, keywords);
                    if (score > 0) {
                        relevant.add(candidate);
                        if (limit == 1 && score > bestSingleSentenceScore) {
                            bestSingleSentence = candidate;
                            bestSingleSentenceScore = score;
                        }
                    }
                }
                if (relevant.isEmpty()) {
                    return "";
                }
                source = limit == 1 && bestSingleSentence != null
                        ? List.of(bestSingleSentence)
                        : relevant;
            }
        }
        if (!source.isEmpty()) {
            return String.join(" ", source.subList(0, Math.min(limit, source.size())));
        }
        return text == null ? "" : text.trim();
    }

    private static boolean evidenceFallbackDiagnosticAnswer(String text) {
        if (text == null || text.isBlank()) {
            return false;
        }
        return text.contains("## 검색 결과 요약")
                || text.contains("### 참고 자료")
                || text.contains("[DEGRADED MODE]")
                || text.contains("검색 근거만")
                || text.contains("진단(Plan/Mode/Aux/Guard/WebFailSoft)")
                || text.contains("guard.degradedToEvidence");
    }

    private static boolean officialEvidenceInsufficientFallback(String text) {
        if (text == null || text.isBlank()) {
            return false;
        }
        return text.stripLeading()
                .toLowerCase(Locale.ROOT)
                .startsWith("evidence_needed: official/changelog evidence is missing");
    }

    private static boolean explicitConditionalHoldRequest(String userQuery) {
        if (userQuery == null || userQuery.isBlank()
                || CONDITIONAL_HOLD_META_REQUEST.matcher(userQuery).find()
                || CONDITIONAL_HOLD_NEGATION.matcher(userQuery).find()
                || CONDITIONAL_HOLD_ALTERNATIVE.matcher(userQuery).find()) {
            return false;
        }
        Matcher matcher = DIRECT_CONDITIONAL_HOLD_REQUEST.matcher(userQuery);
        while (matcher.find()) {
            if (!insidePairedQuote(userQuery, matcher.start())) {
                return true;
            }
        }
        return false;
    }

    private static boolean insidePairedQuote(String value, int offset) {
        return insideSameDelimiter(value, offset, '"')
                || insideSingleQuoteSpan(value, offset)
                || insideBacktickSpan(value, offset)
                || insideDelimitedRange(value, offset, '“', '”')
                || insideDelimitedRange(value, offset, '‘', '’');
    }

    private static boolean insideSingleQuoteSpan(String value, int offset) {
        int openIndex = -1;
        for (int i = 0; i < value.length(); i++) {
            if (value.charAt(i) != '\'' || apostropheWithinWord(value, i)) {
                continue;
            }
            if (openIndex < 0) {
                boolean canOpen = i + 1 < value.length()
                        && !Character.isWhitespace(value.charAt(i + 1))
                        && (i == 0 || !Character.isLetterOrDigit(value.charAt(i - 1)));
                if (canOpen) {
                    openIndex = i;
                }
                continue;
            }
            boolean canClose = i > 0
                    && !Character.isWhitespace(value.charAt(i - 1))
                    && (i + 1 == value.length() || !Character.isLetterOrDigit(value.charAt(i + 1)));
            if (canClose) {
                if (offset > openIndex && offset < i) {
                    return true;
                }
                openIndex = -1;
            }
        }
        return false;
    }

    private static boolean apostropheWithinWord(String value, int offset) {
        return offset > 0
                && offset + 1 < value.length()
                && Character.isLetterOrDigit(value.charAt(offset - 1))
                && Character.isLetterOrDigit(value.charAt(offset + 1));
    }

    private static boolean insideBacktickSpan(String value, int offset) {
        int openRunLength = 0;
        int contentStart = -1;
        for (int i = 0; i < value.length();) {
            if (value.charAt(i) != '`') {
                i++;
                continue;
            }
            int runStart = i;
            while (i < value.length() && value.charAt(i) == '`') {
                i++;
            }
            int runLength = i - runStart;
            if (openRunLength == 0) {
                openRunLength = runLength;
                contentStart = i;
            } else if (runLength == openRunLength) {
                if (offset >= contentStart && offset < runStart) {
                    return true;
                }
                openRunLength = 0;
                contentStart = -1;
            }
        }
        return false;
    }

    private static boolean insideSameDelimiter(String value, int offset, char delimiter) {
        int preceding = 0;
        for (int i = 0; i < offset; i++) {
            if (value.charAt(i) == delimiter) {
                preceding++;
            }
        }
        return (preceding & 1) == 1 && value.indexOf(delimiter, offset) >= 0;
    }

    private static boolean insideDelimitedRange(String value, int offset, char open, char close) {
        int openIndex = value.lastIndexOf(open, offset);
        if (openIndex < 0) {
            return false;
        }
        int firstCloseAfterOpen = value.indexOf(close, openIndex + 1);
        return firstCloseAfterOpen >= offset;
    }

    private static String stripInternalDiagnostics(String text) {
        List<String> visible = new ArrayList<>();
        String fence = "";
        boolean hiddenFence = false;
        boolean report = false;
        boolean reportCodeExpected = false;
        boolean fixHints = false;
        boolean reportHasFields = false;
        boolean removed = false;
        String[] lines = text.split("\\R", -1);
        for (int i = 0; i < lines.length; i++) {
            String line = lines[i];
            String trimmed = line.strip();
            if (!fence.isEmpty()) {
                if (!hiddenFence) visible.add(line);
                if (closesFence(trimmed, fence)) {
                    fence = "";
                    if (hiddenFence) {
                        report = false;
                        reportCodeExpected = false;
                    }
                }
                continue;
            }
            if (trimmed.startsWith("```") || trimmed.startsWith("~~~")) {
                int length = 3;
                while (length < trimmed.length() && trimmed.charAt(length) == trimmed.charAt(0)) length++;
                fence = trimmed.substring(0, length);
                hiddenFence = reportCodeExpected && !reportHasFields;
                if (!hiddenFence) visible.add(line);
                continue;
            }
            boolean genericDiagnosticHeading = trimmed.matches("^#{1,6}\\s+진단$");
            if (DIAGNOSTIC_HEADING.matcher(trimmed).matches()
                    && (!genericDiagnosticHeading || nextLineIsDiagnostic(lines, i))) {
                report = true;
                reportHasFields = false;
                String name = trimmed.toLowerCase(Locale.ROOT);
                fixHints = name.contains("fix hints");
                reportCodeExpected = name.contains("auto report") || name.contains("tracestore keys");
                removed = true;
                continue;
            }
            if (DIAGNOSTIC_FIELD.matcher(trimmed).matches()
                    || (report && REPORT_FIELD.matcher(trimmed).matches())
                    || (fixHints && (trimmed.startsWith("- ") || trimmed.startsWith("* ")))
                    || trimmed.equals("<!-- NOVA_TRACE_INJECTED -->")) {
                reportHasFields = true;
                removed = true;
                continue;
            }
            if (!trimmed.isBlank() || reportHasFields) {
                report = false;
                reportCodeExpected = false;
                fixHints = false;
            }
            visible.add(line);
        }
        return removed ? String.join("\n", visible).strip() : text;
    }

    private static boolean closesFence(String line, String fence) {
        if (!line.startsWith(fence)) return false;
        int end = fence.length();
        while (end < line.length() && line.charAt(end) == fence.charAt(0)) end++;
        return line.substring(end).isBlank();
    }

    private static boolean nextLineIsDiagnostic(String[] lines, int heading) {
        for (int i = heading + 1; i < lines.length; i++) {
            String line = lines[i].strip();
            if (!line.isEmpty()) {
                return DIAGNOSTIC_FIELD.matcher(line).matches() || REPORT_FIELD.matcher(line).matches();
            }
        }
        return false;
    }

    private static List<String> userQueryKeywords(String userQuery) {
        if (userQuery == null || userQuery.isBlank()) {
            return List.of();
        }
        ArrayList<String> out = new ArrayList<>();
        Matcher matcher = USER_TOKEN.matcher(userQuery.toLowerCase(Locale.ROOT));
        while (matcher.find()) {
            String token = normalizeUserQueryKeyword(matcher.group());
            if (token.length() < 2 || USER_QUERY_STOPWORDS.contains(token)) {
                continue;
            }
            if (!out.contains(token)) {
                out.add(token);
            }
        }
        return out;
    }

    private static String normalizeUserQueryKeyword(String token) {
        if (token == null) {
            return "";
        }
        String normalized = token.toLowerCase(Locale.ROOT).trim();
        if (normalized.length() > 2) {
            normalized = normalized.replaceFirst("(?:으로|에서|에게|부터|까지|처럼|만|은|는|이|가|을|를|에|로|와|과|도)$", "");
        }
        return normalized;
    }

    private static int queryRelevanceScore(String candidate, List<String> keywords) {
        if (candidate == null || candidate.isBlank() || keywords == null || keywords.isEmpty()) {
            return 0;
        }
        String lower = candidate.toLowerCase(Locale.ROOT);
        int score = 0;
        for (String keyword : keywords) {
            if (keyword == null || keyword.isBlank()) {
                continue;
            }
            if (keyword.matches("[a-z0-9]+")) {
                Pattern pattern = Pattern.compile("(?<![a-z0-9])" + Pattern.quote(keyword) + "(?![a-z0-9])");
                if (pattern.matcher(lower).find()) {
                    score++;
                }
                continue;
            }
            if (lower.contains(keyword)) {
                score++;
            }
        }
        return score;
    }

    private static List<String> sentenceSegments(String text, List<RagEvidenceMetadata> evidence) {
        if (text == null || text.isBlank()) {
            return List.of();
        }
        java.util.ArrayList<String> out = new java.util.ArrayList<>();
        StringBuilder current = new StringBuilder();
        Matcher citations = PUBLIC_CITATION_SUFFIX.matcher(text);
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            current.append(c);
            if (isSentenceBoundary(text, i)) {
                if (c != '\n') {
                    int end = sentenceSuffixEnd(text, i + 1, citations, evidence);
                    current.append(text, i + 1, end);
                    i = end - 1;
                }
                addSentenceSegment(out, current);
            }
        }
        addSentenceSegment(out, current);
        return out;
    }

    private static int sentenceSuffixEnd(String text, int end, Matcher citations,
                                         List<RagEvidenceMetadata> evidence) {
        while (end < text.length() && "\"'”’」』".indexOf(text.charAt(end)) >= 0) {
            end++;
        }
        int next = end;
        while (next < text.length()) {
            char c = text.charAt(next);
            if (c == ' ' || c == '\t') {
                next++;
            } else if (c == '(' && evidence != null && !evidence.isEmpty()) {
                int bound = attachmentSuffixEnd(text, next, evidence);
                if (bound == next) break;
                end = next = bound;
            } else if (citations.region(next, text.length()).lookingAt()) {
                end = next = citations.end();
            } else {
                break;
            }
        }
        return end;
    }

    // A filename annotation is part of the preceding sentence only for its own released marker.
    private static int attachmentSuffixEnd(String text, int start, List<RagEvidenceMetadata> evidence) {
        for (var item : evidence) {
            if (item == null || item.attachment() == null || !"LOCAL_DOC".equals(item.kind())
                    || item.marker() == null || !item.marker().matches("D[1-9][0-9]{0,2}")) continue;
            String name = item.attachment().filename();
            if (name.isBlank() || name.length() > 255 || name.chars().anyMatch(ch -> "[]()\r\n".indexOf(ch) >= 0)) continue;
            String marker = "[" + item.marker() + "]";
            for (var suffix : List.of("(" + name + " " + marker + ")", "(" + name + ", " + marker + ")",
                    "(" + marker + " " + name + ")", "(" + name + ") " + marker)) {
                if (!text.startsWith(suffix, start)) continue;
                if (evidence.stream().filter(e -> e != null && item.marker().equals(e.marker())).count() != 1)
                    return start;
                return start + suffix.length();
            }
        }
        return start;
    }

    private static void addSentenceSegment(List<String> out, StringBuilder current) {
        if (current == null || current.isEmpty()) {
            return;
        }
        String value = current.toString().trim();
        current.setLength(0);
        if (!value.isBlank()) {
            out.add(value);
        }
    }

    private static String normalizeCandidateSentence(String candidate) {
        if (candidate == null) {
            return "";
        }
        String normalized = candidate
                .replaceAll("(?m)^\\s{0,6}#{1,6}\\s*", "")
                .replaceAll("(?m)^\\s*(?:[-\\u2022]+|\\*+)\\s+", "")
                .replaceAll("\\s+", " ")
                .trim();
        normalized = stripMarkdownEmphasisArtifacts(normalized);
        if (standaloneMarkdownSectionHeading(normalized)) {
            return "";
        }
        normalized = stripLeadingMarkdownSectionLabel(normalized);
        normalized = normalized
                .replaceFirst("^(?:\\[(?:WEB|RAG|LOCAL)\\d{1,3}]|\\[(?:W|V|D)\\d{1,3}])\\s+", "")
                .trim();
        if (standaloneMarkdownSectionHeading(normalized)) {
            return "";
        }
        return SafeRedactor.safeMessage(normalized, 240);
    }

    private static boolean containsMarkdownHeading(String text) {
        return text != null && Pattern.compile("(?m)^\\s{0,6}#{1,6}\\s+\\S+").matcher(text).find();
    }

    private static String stripLeadingMarkdownSectionLabel(String value) {
        if (value == null || value.isBlank()) {
            return "";
        }
        return value.trim()
                .replaceFirst("^(?:요약|핵심\\s*포인트|핵심\\s*설명|핵심|근거(?:\\s*\\([^)]*\\))?|참고\\s*자료|검색\\s*결과\\s*요약)\\s*[:：-]?\\s+", "")
                .trim();
    }

    private static boolean standaloneMarkdownSectionHeading(String value) {
        if (value == null || value.isBlank()) {
            return true;
        }
        String trimmed = value.trim();
        String lower = trimmed.toLowerCase(Locale.ROOT);
        return lower.matches("(?:summary|key points?|details?|sources?|references?)\\s*[:：-]?")
                || trimmed.matches("(?:요약|핵심\\s*포인트|핵심\\s*설명|핵심|포인트|근거(?:\\s*\\([^)]*\\))?|참고\\s*자료|검색\\s*결과\\s*요약)\\s*[:：-]?");
    }

    private static boolean lowSignalWrapperSentence(String candidate) {
        if (candidate == null || candidate.isBlank()) {
            return true;
        }
        String lower = candidate.toLowerCase(Locale.ROOT).trim();
        return lower.startsWith("summary:")
                || lower.startsWith("tl;dr")
                || lower.startsWith("tldr")
                || lower.startsWith("\uc694\uc57d:")
                || lower.startsWith("\uc694\uc57d")
                || lower.startsWith("this answer")
                || lower.startsWith("the answer")
                || lower.startsWith("user requested")
                || lower.startsWith("the user asked")
                || lower.startsWith("※ [degraded mode]")
                || lower.startsWith("[degraded mode]")
                || lower.startsWith("modelused:")
                || lower.startsWith("- modelused:")
                || lower.startsWith("기본 모델 응답이 안정적으로 생성되지 않아")
                || lower.startsWith("상세한 답변을 만들 만큼")
                || lower.startsWith("아래 자료의")
                || lower.contains("진단(plan/mode/aux/guard/webfailsoft)")
                || lower.startsWith("\uc0ac\uc6a9\uc790\uc758 \uc694\uccad")
                || lower.startsWith("\uc774 \ub2f5\ubcc0")
                || lower.startsWith("\ud544\uc694\uc5d0 \ub530\ub77c")
                || lower.startsWith("\uc774\ub7ec\ud55c \ubc29\uc2dd")
                || lower.contains("debug traces")
                || lower.contains("diagnostic traces")
                || lower.contains("\ub514\ubc84\uadf8 \ud754\uc801")
                || lower.startsWith("fix hints")
                || lower.startsWith("guard.degrade.reason")
                || lower.startsWith("reason=weak_draft_high_evidence")
                || lower.contains("compression/answersynthesizer")
                || lower.contains("evidence injection/요약");
    }

    private static void traceShape(
            Map<String, Object> meta,
            boolean applied,
            String reason,
            int originalLength,
            int finalLength,
            int originalSentenceCount,
            int finalSentenceCount) {
        if (meta != null) {
            meta.put("chat.harmony.postprocess.shapeApplied", applied);
            meta.put("chat.harmony.postprocess.shapeReason", traceLabel(reason, "unknown"));
            meta.put("chat.harmony.postprocess.shapeOriginalLength", Math.max(0, originalLength));
            meta.put("chat.harmony.postprocess.shapeFinalLength", Math.max(0, finalLength));
            meta.put("chat.harmony.postprocess.shapeOriginalSentenceCount", Math.max(0, originalSentenceCount));
            meta.put("chat.harmony.postprocess.shapeFinalSentenceCount", Math.max(0, finalSentenceCount));
        }
        TraceStore.put("chat.harmony.postprocess.shapeApplied", applied);
        TraceStore.put("chat.harmony.postprocess.shapeReason", traceLabel(reason, "unknown"));
        TraceStore.put("chat.harmony.postprocess.shapeOriginalLength", Math.max(0, originalLength));
        TraceStore.put("chat.harmony.postprocess.shapeFinalLength", Math.max(0, finalLength));
        TraceStore.put("chat.harmony.postprocess.shapeOriginalSentenceCount", Math.max(0, originalSentenceCount));
        TraceStore.put("chat.harmony.postprocess.shapeFinalSentenceCount", Math.max(0, finalSentenceCount));
    }

    private static void traceHarmonyBreadcrumbs(
            boolean degraded,
            String decision,
            String reason,
            double weightedScore,
            int answerLength,
            int sentenceCount,
            int evidenceCount) {
        TraceStore.put("chat.harmony.postprocess.applied", Boolean.TRUE);
        TraceStore.put("chat.harmony.postprocess.agentVisible", Boolean.TRUE);
        TraceStore.put("chat.harmony.postprocess.degraded", degraded);
        TraceStore.put("chat.harmony.postprocess.decision", decision);
        TraceStore.put("chat.harmony.postprocess.reason", reason);
        TraceStore.put("chat.harmony.postprocess.weightedScore", weightedScore);
        TraceStore.put("chat.harmony.postprocess.answerLength", answerLength);
        TraceStore.put("chat.harmony.postprocess.sentenceCount", sentenceCount);
        TraceStore.put("chat.harmony.postprocess.evidenceCount", evidenceCount);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.applied", Boolean.TRUE);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.agentVisible", Boolean.TRUE);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.degraded", degraded);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.decision", decision);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.reason", reason);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.weightedScore", weightedScore);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.evidenceCount", evidenceCount);
    }

    private static void copyVirtualMatrixBreadcrumbs(Map<String, Object> meta) {
        copyIfPresent(meta, "debug.ai.metrics.virtualMatrix.count");
        copyIfPresent(meta, "debug.ai.metrics.virtualMatrix.chunkSize");
        copyIfPresent(meta, "debug.ai.metrics.virtualMatrix.chunkCount");
        copyIfPresent(meta, "debug.ai.metrics.virtualMatrix.weightedScore");
        copyIfPresent(meta, "debug.ai.metrics.virtualMatrix.decision");
        copyIfPresent(meta, "debug.ai.metrics.virtualMatrix.hotChunkIndex");
        copyIfPresent(meta, "debug.ai.metrics.virtualMatrix.hotChunkRiskScore");
        if (meta.containsKey("debug.ai.metrics.virtualMatrix.count")
                || meta.containsKey("debug.ai.metrics.virtualMatrix.decision")) {
            meta.put("debug.ai.metrics.virtualMatrix.agentVisible", Boolean.TRUE);
        }
    }

    private static void copyIfPresent(Map<String, Object> meta, String key) {
        if (meta == null || key == null || meta.containsKey(key)) {
            return;
        }
        Object value = TraceStore.get(key);
        if (value instanceof Number || value instanceof Boolean) {
            meta.put(key, value);
            return;
        }
        if (value != null) {
            String label = String.valueOf(value).trim();
            if (label.matches("[A-Za-z0-9_.:-]{1,80}")) {
                meta.put(key, label);
            }
        }
    }

    private static void promoteLlmStageBoundaryUpstream(Map<String, Object> meta) {
        if (meta == null) {
            return;
        }
        Object value = meta.get("mla.breadcrumb.step.llm");
        if (!(value instanceof Map<?, ?> step)) {
            return;
        }
        String failureClass = traceLabel(step.get("failureClass"), "");
        String reasonCode = traceLabel(step.get("reasonCode"), "");
        int status = upstreamStatusFromBoundary(failureClass, reasonCode);
        if (status <= 0) {
            return;
        }
        String upstreamFailure = upstreamFailureClass(status);
        String upstreamNext = upstreamNextAction(status);
        putLocalLlmOperatorAction(meta, "upstreamStatus", status);
        putLocalLlmOperatorAction(meta, "upstreamFailureClass", upstreamFailure);
        putLocalLlmOperatorAction(meta, "upstreamNextAction", upstreamNext);
        putLocalLlmOperatorActionIfWeak(meta, "nextAction", upstreamNext);
    }

    private static int upstreamStatusFromBoundary(String failureClass, String reasonCode) {
        String joined = ((failureClass == null ? "" : failureClass)
                + " " + (reasonCode == null ? "" : reasonCode)).toLowerCase(Locale.ROOT);
        if (joined.contains("internalservererror") || joined.contains("http_5xx") || joined.contains("5xx")
                || joined.contains("status500") || joined.contains("500")) {
            return 500;
        }
        if (joined.contains("ratelimit") || joined.contains("rate-limit") || joined.contains("429")) {
            return 429;
        }
        if (joined.contains("http_4xx") || joined.contains("4xx")) {
            return 400;
        }
        return 0;
    }

    private static String upstreamFailureClass(int status) {
        if (status >= 500) {
            return "ollama_upstream_5xx";
        }
        if (status == 429) {
            return "ollama_rate_limit";
        }
        if (status >= 400) {
            return "ollama_upstream_4xx";
        }
        return "ollama_upstream_http_error";
    }

    private static String upstreamNextAction(int status) {
        if (status >= 500) {
            return "inspect_ollama_runtime_capacity";
        }
        if (status == 429) {
            return "respect_ollama_retry_after";
        }
        if (status >= 400) {
            return "inspect_ollama_request_contract";
        }
        return "inspect_ollama_http_failure";
    }

    private static void putLocalLlmOperatorAction(Map<String, Object> meta, String suffix, Object value) {
        if (suffix == null || suffix.isBlank() || value == null) {
            return;
        }
        String rawKey = "llm.localSmoke.operatorAction." + suffix;
        String promptKey = "prompt.agentDebugEvidence.localLlm.operatorAction." + suffix;
        if (!meta.containsKey(rawKey)) {
            meta.put(rawKey, value);
        }
        Object currentPrompt = meta.get(promptKey);
        if (currentPrompt == null || isDiagnosticSummaryString(currentPrompt)) {
            meta.put(promptKey, value);
        }
        TraceStore.put(rawKey, value);
        TraceStore.put(promptKey, value);
    }

    private static void putLocalLlmOperatorActionIfWeak(Map<String, Object> meta, String suffix, Object value) {
        if (suffix == null || suffix.isBlank() || value == null) {
            return;
        }
        String rawKey = "llm.localSmoke.operatorAction." + suffix;
        String promptKey = "prompt.agentDebugEvidence.localLlm.operatorAction." + suffix;
        Object current = firstNonSummaryTraceValue(rawKey, promptKey);
        String label = traceLabel(current, "");
        if (label == null || label.isBlank()
                || "monitor_local_llm_route".equals(label)
                || isDiagnosticSummaryString(current)) {
            meta.put(rawKey, value);
            meta.put(promptKey, value);
            TraceStore.put(rawKey, value);
            TraceStore.put(promptKey, value);
        }
    }

    private static void copyAgentVisibleExternalBreadcrumbs(Map<String, Object> meta) {
        if (meta == null) {
            return;
        }
        for (String key : AGENT_VISIBLE_EXTERNAL_KEYS) {
            Object current = meta.get(key);
            if (current != null && !isDiagnosticSummaryString(current)) {
                continue;
            }
            Object value = firstNonSummaryTraceValue(key, mirrorExternalKey(key));
            if (value instanceof Number || value instanceof Boolean) {
                meta.put(key, value);
                continue;
            }
            String safe = SafeRedactor.traceLabel(value);
            if (safe != null && !safe.isBlank()) {
                meta.put(key, safe);
            }
        }
    }

    private static void copyAgentVisibleLocalLlmBreadcrumbs(Map<String, Object> meta) {
        if (meta == null) {
            return;
        }
        for (String key : AGENT_VISIBLE_LOCAL_LLM_KEYS) {
            Object current = meta.get(key);
            if (current != null && !isDiagnosticSummaryString(current)) {
                continue;
            }
            Object value = firstNonSummaryTraceValue(key, mirrorLocalLlmKey(key), rawLocalLlmKey(key));
            if (value instanceof Number || value instanceof Boolean) {
                meta.put(key, value);
                TraceStore.put(key, value);
                continue;
            }
            String safe = SafeRedactor.traceLabel(value);
            if (safe != null && !safe.isBlank()) {
                meta.put(key, safe);
                TraceStore.put(key, safe);
            }
        }
    }

    private static boolean isDiagnosticSummaryString(Object value) {
        if (value == null) {
            return false;
        }
        String text = String.valueOf(value);
        return text.contains("present=") && text.contains("hash12=");
    }

    private static Object firstNonSummaryTraceValue(String... keys) {
        if (keys == null || keys.length == 0) {
            return null;
        }
        Object fallback = null;
        for (String key : keys) {
            if (key == null || key.isBlank()) {
                continue;
            }
            Object value = TraceStore.get(key);
            if (value == null) {
                continue;
            }
            if (!isDiagnosticSummaryString(value)) {
                return value;
            }
            if (fallback == null) {
                fallback = value;
            }
        }
        return fallback;
    }

    private static String mirrorExternalKey(String promptKey) {
        if (promptKey == null) {
            return null;
        }
        String prefix = "prompt.agentDebugEvidence.external.";
        if (!promptKey.startsWith(prefix)) {
            return null;
        }
        return "debug.ai.agentDebugEvidence.external." + promptKey.substring(prefix.length());
    }

    private static String mirrorLocalLlmKey(String promptKey) {
        if (promptKey == null) {
            return null;
        }
        String prefix = "prompt.agentDebugEvidence.localLlm.";
        if (!promptKey.startsWith(prefix)) {
            return null;
        }
        return "debug.ai.agentDebugEvidence.localLlm." + promptKey.substring(prefix.length());
    }

    private static String rawLocalLlmKey(String promptKey) {
        if (promptKey == null) {
            return null;
        }
        String prefix = "prompt.agentDebugEvidence.localLlm.operatorAction.";
        if (!promptKey.startsWith(prefix)) {
            return null;
        }
        return "llm.localSmoke.operatorAction." + promptKey.substring(prefix.length());
    }

    private static void traceDebugAiNextAction(Map<String, Object> meta, String decision, String reason) {
        String safeDecision = traceLabel(decision, "observed");
        String safeReason = traceLabel(reason, safeDecision);
        String matrixDecision = traceLabel(meta == null ? null : meta.get("debug.ai.metrics.virtualMatrix.decision"), null);
        String nextAction;
        String nextReason;
        if (harmonyNeedsInspection(safeDecision)) {
            nextAction = "inspect_chat_harmony_trace";
            nextReason = "chat_harmony." + traceLabel(safeReason, "observed");
        } else {
            nextAction = matrixActionFromDecision(matrixDecision);
            nextReason = traceLabel(matrixDecision, safeDecision);
        }
        putNextAction(meta, nextAction, nextReason);
    }

    private static boolean harmonyNeedsInspection(String decision) {
        return decision != null && !"smooth_chat".equalsIgnoreCase(decision);
    }

    private static String matrixActionFromDecision(String matrixDecision) {
        String decision = traceLabel(matrixDecision, "observe");
        if ("mitigate_now".equals(decision)) {
            return "mitigate_debug_ai_hot_chunk";
        }
        if ("investigate_hot_chunk".equals(decision)) {
            return "investigate_debug_ai_hot_chunk";
        }
        return "continue_observing_chat_harmony";
    }

    private static void putNextAction(Map<String, Object> meta, String nextAction, String nextReason) {
        if (meta != null) {
            meta.put("debug.ai.metrics.nextAction", nextAction);
            meta.put("debug.ai.metrics.nextReason", nextReason);
            meta.put("prompt.agentDebugEvidence.chatHarmony.nextAction", nextAction);
            meta.put("prompt.agentDebugEvidence.chatHarmony.nextReason", nextReason);
        }
        TraceStore.put("debug.ai.metrics.nextAction", nextAction);
        TraceStore.put("debug.ai.metrics.nextReason", nextReason);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.nextAction", nextAction);
        TraceStore.put("prompt.agentDebugEvidence.chatHarmony.nextReason", nextReason);
    }

    private static String traceLabel(Object value, String fallback) {
        return SafeRedactor.traceLabelOrFallback(value, fallback);
    }

    private static int evidenceCount(Map<String, Object> meta) {
        int finalContext = firstPositive(
                countValue(meta.get("finalContextCount")),
                countValue(meta.get("final.context.count")),
                countValue(meta.get("prompt.context.count")));
        if (finalContext > 0) {
            return finalContext;
        }
        int web = firstPositive(
                countValue(meta.get("finalWebTopKCount")),
                countValue(meta.get("finalWebTopK")),
                countValue(meta.get("webCount")),
                countValue(meta.get("web.count")));
        int vector = firstPositive(
                countValue(meta.get("finalVectorTopKCount")),
                countValue(meta.get("finalVectorTopK")),
                countValue(meta.get("vectorCount")),
                countValue(meta.get("vector.count")));
        return Math.max(0, web) + Math.max(0, vector);
    }

    private static int firstPositive(int... values) {
        if (values == null) {
            return 0;
        }
        for (int value : values) {
            if (value > 0) {
                return value;
            }
        }
        return 0;
    }

    private static int countValue(Object value) {
        if (value instanceof Number n) {
            return Math.max(0, n.intValue());
        }
        if (value instanceof Collection<?> collection) {
            return collection.size();
        }
        if (value instanceof Map<?, ?> map) {
            return map.size();
        }
        if (value == null) {
            return 0;
        }
        try {
            return Math.max(0, Integer.parseInt(String.valueOf(value).trim()));
        } catch (NumberFormatException ignored) {
            TraceStore.put("chat.harmony.postprocess.suppressed.stage", "countValue.parse");
            TraceStore.put("chat.harmony.postprocess.suppressed.errorType", "invalid_number");
            TraceStore.put("chat.harmony.postprocess.suppressed.countValue.parse", Boolean.TRUE);
            TraceStore.put("chat.harmony.postprocess.suppressed.countValue.parse.errorType", "invalid_number");
            return 0;
        }
    }

    private static int sentenceCount(String text) {
        return sentenceSegments(text, List.of()).size();
    }

    // [WHY 2026-10-25] N-sentence output caps (Astra/Ollama post-shaping) truncate at the
    // first N real sentence boundaries. Dots inside domain names (python.org,
    // docs.python.org), URLs, decimals (3.14) and abbreviations (e.g., i.e., etc., vs., Dr.,
    // U.S.) are intra-token punctuation, never sentence ends: counting them as boundaries
    // would emit broken fragments such as "Official notes are at docs." and silently drop
    // the source domain, value or qualifier the user asked for. The guards below veto '.'
    // between digits (decimals) and between ASCII letters/digits (domain/URL label joins),
    // then keep the abbreviation family non-terminal — e.g./i.e./Mr./Mrs./Ms./Dr./Prof.
    // unconditionally, the ambiguous group (etc./vs./single-letter dotted tokens like u.s.)
    // only when a lowercase word follows, so a genuine clause end after them still counts.
    private static boolean isSentenceBoundary(String text, int index) {
        char c = text.charAt(index);
        // Quoted punctuation followed by a Korean reporting particle belongs to the outer sentence.
        if (".!?。！？".indexOf(c) >= 0 && index + 1 < text.length()
                && "\"'”’」』".indexOf(text.charAt(index + 1)) >= 0) {
            int next = index + 2;
            while (next < text.length() && (text.charAt(next) == ' ' || text.charAt(next) == '\t')) next++;
            if (text.startsWith("라고", next) || text.startsWith("라는", next) || text.startsWith("라며", next)) {
                return false;
            }
        }
        if (c == '.' && index > 0 && index + 1 < text.length()
                && Character.isDigit(text.charAt(index - 1)) && Character.isDigit(text.charAt(index + 1))) {
            return false;
        }
        if (c == '.') {
            if (index > 0 && index + 1 < text.length()) {
                char before = text.charAt(index - 1), after = text.charAt(index + 1);
                if (before < 128 && after < 128
                        && Character.isLetterOrDigit(before) && Character.isLetterOrDigit(after)) {
                    return false;
                }
            }
            int start = index;
            while (start > 0 && (Character.isLetter(text.charAt(start - 1)) || text.charAt(start - 1) == '.')) {
                start--;
            }
            String token = text.substring(start, index + 1);
            int following = index + 1;
            while (following < text.length() && Character.isWhitespace(text.charAt(following))) following++;
            if (following < text.length()
                    && (token.matches("(?i)(?:e\\.g\\.|i\\.e\\.|Mr\\.|Mrs\\.|Ms\\.|Dr\\.|Prof\\.)")
                    || (Character.isLowerCase(text.charAt(following))
                    && token.matches("(?i)(?:(?:[a-z]\\.){2,}|etc\\.|vs\\.)")))) {
                return false;
            }
        }
        return c == '.' || c == '!' || c == '?' || c == '\n'
                || c == '\u3002' || c == '\uff01' || c == '\uff1f';
    }

    private static double roundedScore(
            int answerLength,
            int sentenceCount,
            int evidenceCount,
            boolean fallbackMode,
            boolean blankGuarded) {
        if (blankGuarded) {
            return 0.0d;
        }
        double lengthScore = Math.min(1.0d, Math.max(0.0d, answerLength / 120.0d));
        double evidenceScore = Math.min(1.0d, Math.max(0.0d, evidenceCount / 3.0d));
        double flowScore = Math.min(1.0d, Math.max(0.0d, sentenceCount / 3.0d));
        double score = (lengthScore * 0.45d) + (evidenceScore * 0.35d) + (flowScore * 0.20d);
        if (fallbackMode) {
            score = Math.max(0.0d, score - 0.15d);
        }
        return Math.round(score * 1000.0d) / 1000.0d;
    }

    private static boolean containsIgnoreCase(String value, String needle) {
        return value != null
                && needle != null
                && value.toLowerCase(Locale.ROOT).contains(needle.toLowerCase(Locale.ROOT));
    }

    private static boolean truthy(Object value) {
        return value instanceof Boolean b ? b : "true".equalsIgnoreCase(String.valueOf(value));
    }
}
