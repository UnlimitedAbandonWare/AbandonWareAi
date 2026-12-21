package com.example.lms.service.postprocess;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import org.jsoup.parser.Parser;

import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic final-answer cleanup boundary.
 *
 * <p>The immutable request/result contract keeps orchestration metadata out of
 * the visible answer while allowing later pipeline stages to depend on one
 * stable post-processing entry point.</p>
 */
public final class FinalAnswerPostProcessor {

    private static final Pattern WEB_CITATION_MARKER = Pattern.compile("(?<!\\\\)\\[(W[1-9][0-9]{0,3})]");
    private static final Pattern SOURCE_APPENDIX = Pattern.compile(
            "(?m)^(?:---\\R)?" + RagEvidenceAttributionService.FINAL_EVIDENCE_HEADING.pattern() + "\\R");
    private static final Pattern NON_PROSE_SYNTAX =
            Pattern.compile("(?im)[`$\\t\\\\]|~{3,}|^ {0,3}>|^ {4}|<(?:pre|code)\\b");
    private static final String CITATION_VERIFICATION_NOTICE = "인용을 자동 검증하지 못했습니다.";

    private final OutputSanitizer outputSanitizer;
    private final S7AnswerContractPolicy s7AnswerContractPolicy = new S7AnswerContractPolicy();
    private final S8AnswerContractPolicy s8AnswerContractPolicy = new S8AnswerContractPolicy();

    public FinalAnswerPostProcessor(OutputSanitizer outputSanitizer) {
        this.outputSanitizer = Objects.requireNonNull(outputSanitizer, "outputSanitizer");
    }

    public boolean requiresWholeAnswer(String query) {
        return !"not_applicable".equals(s7AnswerContractPolicy.evaluate(query, "").reasonCode())
                || s8AnswerContractPolicy.inspect(query, "").applicable();
    }

    public Result process(Request request) {
        Objects.requireNonNull(request, "request");
        OutputSanitizer.Result sanitized = outputSanitizer.sanitize(request.candidate());
        boolean degradedToCandidates = request.fallbackApplied()
                || Boolean.TRUE.equals(TraceStore.get("guard.degradedToEvidence"));
        var runContext = ChatRunExecutionContext.current();
        boolean unverifiedComposerReport = !request.verificationOutcomeKnown()
                && Boolean.TRUE.equals(TraceStore.get("evidenceAnswerComposer.composed"))
                && !ChatRunExecutionContext.isProviderOriginalTextRequired()
                && (runContext == null || !runContext.foldHasPublished())
                && isOfficialComposerReport(sanitized.content())
                && !requiresWholeAnswer(request.query());
        if ((degradedToCandidates && isGuardEvidenceReport(sanitized.content())) || unverifiedComposerReport) {
            return new Result("관련 자료를 찾았지만 질문에 답할 만큼 확인된 근거는 확보하지 못했습니다.",
                    true, "search_candidates_without_verified_answer", sanitized.marker(),
                    sanitized.removedChars(), sanitized.removedHash(), false, null, "fallback_result");
        }
        OutputSanitizer.Result memorySanitized =
                outputSanitizer.sanitize(request.memoryCandidate());
        S7AnswerContractPolicy.Result answerContract =
                s7AnswerContractPolicy.evaluate(request.query(), sanitized.content());
        S8AnswerContractPolicy.Result s8AnswerContract =
                s8AnswerContractPolicy.evaluate(request.query(), answerContract.content());
        boolean answerContractHold = answerContract.changed() || s8AnswerContract.changed();
        String content = s8AnswerContract.content();
        CitationBindings bindings = request.finalEvidence() == null ? null : new CitationBindings(request.finalEvidence());
        CitationCheck checked = bindings == null ? new CitationCheck(content, false) : bindings.check(content, request.query());
        boolean citationChanged = !content.equals(checked.content());
        content = bindings != null && checked.content().isBlank() ? OutputSanitizer.MISSING_BODY_NOTICE : checked.content();
        boolean citationVerificationIncomplete = !answerContractHold && !request.verificationOutcomeKnown()
                && Boolean.TRUE.equals(TraceStore.get("factVerifier.judgeUnavailable"))
                && !content.startsWith(CITATION_VERIFICATION_NOTICE)
                && (bindings == null ? hasPromotedWebCitation(content) : checked.hasProseCitation());
        String memoryDenyReason = answerContractHold
                ? "answer_contract_hold"
                : memoryDenyReason(request, sanitized, memorySanitized);
        String memoryContent = memorySanitized.content();
        if (bindings != null && "none".equals(memoryDenyReason)) {
            memoryContent = bindings.check(memoryContent, request.query()).content();
            if (checked.content().isBlank() || memoryContent.isBlank()) memoryDenyReason = "sanitizer_fallback";
        }
        boolean memorySaveAllowed = "none".equals(memoryDenyReason);
        String reasonCode = s8AnswerContract.changed()
                ? s8AnswerContract.reasonCode()
                : answerContract.changed() ? answerContract.reasonCode() : sanitized.reasonCode();
        return new Result(
                citationVerificationIncomplete ? CITATION_VERIFICATION_NOTICE + "\n\n" + content : content,
                sanitized.changed() || answerContractHold || citationChanged || citationVerificationIncomplete,
                citationVerificationIncomplete ? "citation_verification_incomplete"
                        : citationChanged && !answerContractHold ? "unbound_citations_removed" : reasonCode,
                sanitized.marker(),
                sanitized.removedChars(),
                sanitized.removedHash(),
                memorySaveAllowed,
                memorySaveAllowed ? memoryContent : null,
                memoryDenyReason);
    }

    /** A section may extend the exact approved URL only when the public URL policy accepts it. */
    public static boolean matchesWebCitationDestination(String source, String destination) {
        return source != null && destination != null && (source.equals(destination)
                || (destination.startsWith(source + "#")
                && source.equals(RagEvidenceAttributionService.sanitizePublicUrl(destination))));
    }

    /** Finds unambiguous web bindings in the answer body using the final citation rules. */
    public static Set<String> citedWebMarkers(String content, String query, List<RagEvidenceMetadata> evidence) {
        if (content == null || content.isBlank() || evidence == null || evidence.isEmpty()) return Set.of();
        Set<String> citedMarkers = new HashSet<>();
        new CitationBindings(evidence).check(content, query, citedMarkers);
        return Set.copyOf(citedMarkers);
    }

    private record CitationCheck(String content, boolean hasProseCitation) {}

    private static final class CitationBindings {
        private static final String MARKER = "W[1-9][0-9]{0,3}";
        private static final Pattern MARKER_WORD = Pattern.compile("(?<![\\p{L}\\p{N}_])" + MARKER + "(?![\\p{L}\\p{N}_])");
        private static final Pattern BRACKET = Pattern.compile("(!?)\\[((?:[^\\[\\]\\r\\n]|\\[" + MARKER + "])*+)]");
        private static final Pattern REFERENCE = Pattern.compile("\\[([^\\[\\]\\r\\n]*)]");
        private static final Pattern REFERENCE_DEFINITION =
                Pattern.compile("(?im)^[ \\t]{0,3}(?:> ?)*\\[W[1-9][0-9]{0,3}]:[^\\r\\n]*(?:\\R[ \\t]+[^\\r\\n]*)?");
        private static final Pattern APPENDIX_ROW = Pattern.compile("(?m)^[-*] \\[(" + MARKER + ")][ \\t]+([^\\r\\n]+)");
        private static final Pattern APPENDIX_URL = Pattern.compile("(?i)(^| - )(<?https?://[^\\s<>]+>?)");
        private static final Pattern LITERAL_REQUEST = Pattern.compile(
                "(?i)(?:literal|verbatim|syntax|example|문법|예시|그대로|리터럴)[^\\r\\n]{0,80}?\\[(" + MARKER + ")]"
                + "|\\[(" + MARKER + ")][^\\r\\n]{0,80}?(?:literal|verbatim|syntax|example|문법|예시|그대로|리터럴)");
        private static final Pattern LITERAL_CUE = Pattern.compile(
                "(?i)(?:\\b(?:literal|syntax|example|verbatim)\\b|문법|예시|리터럴)[^.!?。！？\\r\\n]{0,24}$");
        private static final Pattern PROTECTED = Pattern.compile(
                "(?s)(?i:<(pre|code)\\b[^>]*>.*?</\\1\\s*>)|<!--.*?(?:-->|\\z)"
                + "|(?<!`)(`+)(?!`).*?(?<!`)\\2(?!`)"
                + "|(?<!\\\\)\\\\\\[(?!W[1-9][0-9]{0,3}])[^\\r\\n]*?\\\\]|(?<!\\\\)\\\\\\(.*?\\\\\\)"
                + "|(?<![\\\\$])\\$\\$(?![\\s$])[^$\\r\\n]+?(?<![\\s$])\\$\\$(?!\\$)"
                + "|" + RagEvidenceAttributionService.INLINE_DOLLAR_MATH
                + "|\\\\\\[" + MARKER + "]");
        private static final Pattern DESTINATION_ESCAPE = Pattern.compile("\\\\(\\p{Punct})");

        private final Map<String, RagEvidenceMetadata> sources = new HashMap<>();

        private CitationBindings(List<RagEvidenceMetadata> evidence) {
            var markerCounts = new HashMap<String, Integer>();
            for (RagEvidenceMetadata row : evidence) {
                if (row != null && row.marker() != null) markerCounts.merge(row.marker(), 1, Integer::sum);
            }
            Set<String> locators = new HashSet<>();
            for (RagEvidenceMetadata row : evidence) {
                if (row == null) continue;
                String marker = row.marker();
                if (!"WEB".equals(row.kind()) || row.attachment() != null || marker == null
                        || !MARKER_WORD.matcher(marker).matches() || markerCounts.get(marker) != 1) continue;
                String position = RagEvidenceAttributionService.webCitationPositionKey(
                        row.source(), row.lineStart(), row.lineEnd());
                if (position != null && locators.add(position)) sources.put(marker, row);
            }
        }

        private CitationCheck check(String content, String query) {
            return check(content, query, new HashSet<>());
        }

        private CitationCheck check(String content, String query, Set<String> citedMarkers) {
            Set<String> literalMarkers = new HashSet<>();
            if (query != null) {
                var literals = LITERAL_REQUEST.matcher(query);
                while (literals.find()) literalMarkers.add(literals.group(1) != null ? literals.group(1) : literals.group(2));
            }
            var blocks = RagEvidenceAttributionService.markdownCodeSpans(content);
            var inline = PROTECTED.matcher(content);
            StringBuilder result = new StringBuilder(content.length());
            boolean cited = false;
            boolean appendix = false;
            int from = 0;
            boolean hasInline = inline.find();
            for (int i = 0; hasInline || i < blocks.size();) {
                int start;
                int end;
                boolean codeBlock = i < blocks.size() && (!hasInline || blocks.get(i).start() <= inline.start());
                if (codeBlock) {
                    var block = blocks.get(i++);
                    start = block.start();
                    end = block.end();
                } else {
                    start = inline.start();
                    end = inline.end();
                    hasInline = inline.find();
                }
                if (end <= from) continue;
                int boundary = Math.max(from, start);
                var prose = checkProse(content.substring(from, boundary), literalMarkers, appendix, cited, citedMarkers);
                result.append(prose.content()).append(content, boundary, end);
                cited |= prose.hasProseCitation();
                appendix |= SOURCE_APPENDIX.matcher(prose.content()).find();
                from = end;
                if (codeBlock && hasInline && inline.start() < from) hasInline = inline.find(from);
            }
            var prose = checkProse(content.substring(from), literalMarkers, appendix, cited, citedMarkers);
            return new CitationCheck(result.append(prose.content()).toString(), cited || prose.hasProseCitation());
        }

        private CitationCheck checkProse(String prose, Set<String> literalMarkers, boolean inAppendix,
                boolean priorCited, Set<String> citedMarkers) {
            prose = REFERENCE_DEFINITION.matcher(prose).replaceAll("");
            var heading = SOURCE_APPENDIX.matcher(prose);
            int appendixStart = inAppendix ? 0 : heading.find() ? heading.start() : prose.length();
            int appendix = inAppendix ? 0 : appendixStart < prose.length() ? heading.end() : prose.length();
            String body = prose.substring(0, appendix);
            CitationCheck checked = checkLinks(body, literalMarkers, null, citedMarkers);
            if (appendix == prose.length()) return checked;
            boolean bodyCited = priorCited || checked.hasProseCitation();
            String appendixText = prose.substring(appendix);
            var rows = APPENDIX_ROW.matcher(appendixText);
            StringBuilder keptRows = new StringBuilder();
            StringBuilder result = new StringBuilder(checkLinks(
                    prose.substring(0, bodyCited ? appendix : appendixStart), literalMarkers, null, null).content());
            int end = 0;
            boolean hasRemainingAppendixContent = false;
            while (rows.find()) {
                String gap = checkLinks(appendixText.substring(end, rows.start()), Set.of(), null, null).content();
                keptRows.append(gap);
                if (!gap.isBlank()) hasRemainingAppendixContent = true;
                String marker = rows.group(1);
                boolean markerCitedInBody = !citedMarkers.isEmpty() ? citedMarkers.contains(marker) : bodyCited;
                RagEvidenceMetadata approved = bodyCited && markerCitedInBody ? sources.get(marker) : null;
                if (approved != null) {
                    String passage = RagEvidenceAttributionService.formatWebAppendixPassage(approved);
                    String row = checkLinks(passage == null ? rows.group(2) : passage, Set.of(), marker, null).content();
                    row = APPENDIX_URL.matcher(row).replaceAll(match -> {
                        String url = match.group(2);
                        String destination = url.startsWith("<") && url.endsWith(">") ? url.substring(1, url.length() - 1) : url;
                        return approved.source().equals(destination) ? Matcher.quoteReplacement(match.group()) : "";
                    });
                    keptRows.append("- [").append(marker).append("] ");
                    if (!row.isBlank()) keptRows.append(row.stripTrailing());
                    hasRemainingAppendixContent = true;
                }
                end = rows.end();
            }
            String tail = checkLinks(appendixText.substring(end), Set.of(), null, null).content();
            if (!tail.isBlank()) hasRemainingAppendixContent = true;
            keptRows.append(tail);
            if (!bodyCited && !hasRemainingAppendixContent) {
                return new CitationCheck(result.toString().stripTrailing(), checked.hasProseCitation());
            }
            if (!bodyCited && !keptRows.toString().isBlank()) {
                result.append(prose, appendixStart, appendix);
            }
            result.append(keptRows);
            return new CitationCheck(result.toString(), checked.hasProseCitation());
        }

        private CitationCheck checkLinks(String text, Set<String> literals, String appendixMarker,
                Set<String> citedMarkers) {
            StringBuilder result = new StringBuilder(text.length());
            var brackets = BRACKET.matcher(text);
            int end = 0;
            boolean cited = false;
            while (brackets.find(end)) {
                int start = brackets.start();
                String label = brackets.group(2);
                int suffix = brackets.end();
                var link = parseLink(text, suffix);
                var reference = REFERENCE.matcher(text).region(suffix, text.length());
                result.append(text, end, start);
                if (!brackets.group(1).isEmpty()) {
                    end = link != null ? link.end() : reference.lookingAt() ? reference.end() : suffix;
                    result.append(text, start, end);
                    continue;
                }
                String marker = explicitMarker(label);
                boolean direct = MARKER_WORD.matcher(label).matches();
                boolean explicit = marker != null || MARKER_WORD.matcher(label).find();
                String boundMarker = explicit ? marker : appendixMarker;
                RagEvidenceMetadata bound = sources.get(boundMarker);
                String source = bound == null ? null : bound.source();
                end = suffix;
                if (link != null && (explicit || appendixMarker != null)) {
                    if (matchesWebCitationDestination(source, link.destination())) {
                        result.append(text, start, link.end());
                        cited = true;
                        if (citedMarkers != null && boundMarker != null) citedMarkers.add(boundMarker);
                    } else result.append(inertLabel(label));
                    end = link.end();
                } else if (link == null && reference.lookingAt()
                        && (explicit || MARKER_WORD.matcher(reference.group(1)).find())) {
                    result.append(inertLabel(label));
                    end = reference.end();
                } else if (direct && !isLiteralExample(text, start, suffix, label, literals)) {
                    if (source != null) {
                        result.append(text, start, suffix);
                        cited = true;
                        if (citedMarkers != null && boundMarker != null) citedMarkers.add(boundMarker);
                    }
                } else {
                    result.append(text, start, link == null ? suffix : link.end());
                    if (link != null) end = link.end();
                }
            }
            return new CitationCheck(result.append(text, end, text.length()).toString(), cited);
        }

        private static boolean isLiteralExample(String text, int start, int end, String marker, Set<String> literals) {
            if (!literals.contains(marker)) return false;
            if (text.substring(0, start).isBlank() && text.substring(end).isBlank()) return true;
            return LITERAL_CUE.matcher(text.substring(Math.max(0, start - 48), start)).find();
        }

        private static String explicitMarker(String label) {
            var words = MARKER_WORD.matcher(label);
            if (!words.find()) return null;
            String marker = words.group();
            return words.find() ? null : marker;
        }

        private static String inertLabel(String label) {
            return MARKER_WORD.matcher(label).replaceAll("").replace("[", "\\[").replace("]", "\\]").strip();
        }

        private record LinkDestination(String destination, int end) {}

        private static LinkDestination parseLink(String text, int at) {
            if (at == text.length() || text.charAt(at) != '(') return null;
            int start = at + 1;
            while (start < text.length() && Character.isWhitespace(text.charAt(start))) start++;
            if (start == text.length()) return null;
            boolean angle = text.charAt(start) == '<';
            if (angle) start++;
            int end = start;
            int depth = 0;
            for (; end < text.length(); end++) {
                char ch = text.charAt(end);
                if (ch == '\\' && end + 1 < text.length()) {
                    end++;
                    continue;
                }
                if (Character.isWhitespace(ch) || (angle && ch == '>')) break;
                if (!angle && ch == ')') {
                    if (depth == 0) break;
                    depth--;
                }
                if (!angle && ch == '(') depth++;
            }
            if (end == text.length() || depth != 0 || (angle && text.charAt(end) != '>')) return null;
            int close = end + (angle ? 1 : 0);
            while (close < text.length() && Character.isWhitespace(text.charAt(close))) close++;
            if (close < text.length() && close > end + (angle ? 1 : 0)
                    && "\"'(".indexOf(text.charAt(close)) >= 0) {
                char quote = text.charAt(close++);
                if (quote == '(') quote = ')';
                while (close < text.length() && text.charAt(close) != quote) {
                    close += text.charAt(close) == '\\' && close + 1 < text.length() ? 2 : 1;
                }
                if (close < text.length()) close++;
                while (close < text.length() && Character.isWhitespace(text.charAt(close))) close++;
            }
            if (close == text.length() || text.charAt(close) != ')') return null;
            String url = DESTINATION_ESCAPE.matcher(text.substring(start, end)).replaceAll("$1");
            return new LinkDestination(Parser.unescapeEntities(url, false), close + 1);
        }
    }

    private static boolean hasPromotedWebCitation(String content) {
        if (!(TraceStore.get("rag.evidence.public") instanceof List<?> evidence) || evidence.isEmpty()) {
            return false;
        }
        var appendix = SOURCE_APPENDIX.matcher(content);
        String prose = appendix.find() ? content.substring(0, appendix.start()) : content;
        // Only label straightforward prose here. The browser owns Markdown citation rendering.
        if (NON_PROSE_SYNTAX.matcher(prose).find()) {
            return false;
        }
        var markers = WEB_CITATION_MARKER.matcher(prose);
        while (markers.find()) {
            String marker = markers.group(1);
            if (evidence.stream().anyMatch(item -> item instanceof Map<?, ?> source
                    && "WEB".equals(source.get("kind")) && marker.equals(source.get("marker")))) {
                return true;
            }
        }
        return false;
    }

    public static boolean isGuardEvidenceReport(String content) {
        if (content == null) return false;
        String text = content.stripLeading();
        String heading = "## 검색 결과 요약\n";
        boolean standaloneReport = text.startsWith(heading);
        boolean citationDetour = text.startsWith("⚠️ 근거 출처가 부족하여, 확정 답변 대신")
                && text.contains("\n" + heading);
        return (standaloneReport || citationDetour) && text.contains("아래 자료의 **스니펫/근거**");
    }

    public static boolean isOfficialComposerReport(String content) {
        if (content == null) return false;
        String text = content.stripLeading();
        return (text.startsWith("공식/changelog 성격의 근거를 우선해서 검색 결과를 추출형으로 정리했습니다.")
                || text.startsWith("공식/changelog 근거를 요청했지만 현재 검색 결과에서는"))
                && text.contains("\n### 근거(검색 결과)\n");
    }

    public S8Integrity inspectS8Integrity(String query, String candidate) {
        S8AnswerContractPolicy.Integrity integrity = s8AnswerContractPolicy.inspect(query, candidate);
        return new S8Integrity(
                integrity.applicable(),
                integrity.requiredObservationCount(),
                integrity.preservedObservationCount(),
                integrity.requiredInferenceCount(),
                integrity.preservedInferenceCount(),
                integrity.orderedTwoLineContract(),
                integrity.complete());
    }

    private static String memoryDenyReason(
            Request request,
            OutputSanitizer.Result sanitized,
            OutputSanitizer.Result memorySanitized) {
        if (!request.memoryWriteEnabled()) {
            return "write_disabled";
        }
        if (!request.verificationOutcomeKnown()) {
            return "verification_outcome_unknown";
        }
        if (!request.verificationAcceptedForMemory()) {
            return "verification_not_accepted";
        }
        if (request.memoryDeniedByPolicy()) {
            return "memory_policy_denied";
        }
        if (request.creativeApplied()) {
            return "creative_result";
        }
        if (request.fallbackApplied()) {
            return "fallback_result";
        }
        if (request.weakResult()) {
            return "weak_result";
        }
        if ("blank_content".equals(sanitized.reasonCode())
                || "diagnostics_removed_empty".equals(sanitized.reasonCode())
                || "blank_content".equals(memorySanitized.reasonCode())
                || "diagnostics_removed_empty".equals(memorySanitized.reasonCode())) {
            return "sanitizer_fallback";
        }
        return "none";
    }

    public record Request(
            String candidate,
            String memoryCandidate,
            boolean verificationOutcomeKnown,
            boolean verificationAcceptedForMemory,
            boolean memoryWriteEnabled,
            boolean memoryDeniedByPolicy,
            boolean creativeApplied,
            boolean fallbackApplied,
            boolean weakResult,
            String query,
            List<RagEvidenceMetadata> finalEvidence) {

        public Request {
            finalEvidence = finalEvidence == null ? null : List.copyOf(finalEvidence);
        }

        public Request(String candidate) {
            this(candidate, candidate, false, false, false, false, false, false, false, null);
        }

        public Request(
                String candidate,
                boolean memoryWriteEnabled,
                boolean creativeApplied,
                boolean fallbackApplied,
                boolean weakResult) {
            this(candidate, candidate, false, false, memoryWriteEnabled, false,
                    creativeApplied, fallbackApplied, weakResult, null);
        }

        public Request(
                String candidate,
                boolean memoryWriteEnabled,
                boolean memoryDeniedByPolicy,
                boolean creativeApplied,
                boolean fallbackApplied,
                boolean weakResult) {
            this(candidate, candidate, false, false, memoryWriteEnabled, memoryDeniedByPolicy,
                    creativeApplied, fallbackApplied, weakResult, null);
        }

        public Request(
                String candidate,
                String memoryCandidate,
                boolean verificationOutcomeKnown,
                boolean verificationAcceptedForMemory,
                boolean memoryWriteEnabled,
                boolean memoryDeniedByPolicy,
                boolean creativeApplied,
                boolean fallbackApplied,
                boolean weakResult) {
            this(candidate, memoryCandidate, verificationOutcomeKnown, verificationAcceptedForMemory,
                    memoryWriteEnabled, memoryDeniedByPolicy, creativeApplied, fallbackApplied, weakResult, null);
        }

        public Request(
                String candidate,
                String memoryCandidate,
                boolean verificationOutcomeKnown,
                boolean verificationAcceptedForMemory,
                boolean memoryWriteEnabled,
                boolean memoryDeniedByPolicy,
                boolean creativeApplied,
                boolean fallbackApplied,
                boolean weakResult,
                String query) {
            this(candidate, memoryCandidate, verificationOutcomeKnown, verificationAcceptedForMemory,
                    memoryWriteEnabled, memoryDeniedByPolicy, creativeApplied, fallbackApplied, weakResult, query, null);
        }
    }

    public record Result(
            String content,
            boolean changed,
            String reasonCode,
            String marker,
            long removedChars,
            String removedHash,
            boolean memorySaveAllowed,
            String memoryContent,
            String memoryDenyReason) {
    }

    public record S8Integrity(
            boolean applicable,
            int requiredObservationCount,
            int preservedObservationCount,
            int requiredInferenceCount,
            int preservedInferenceCount,
            boolean orderedTwoLineContract,
            boolean complete) {
    }
}
