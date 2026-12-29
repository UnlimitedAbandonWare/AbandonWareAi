package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Coverage;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.OutputFormat;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Verbosity;
import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.service.FollowUpTopicCarryoverHelper;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Clause-segmented Korean informal speech, ASR disfluency, mid-sentence slot repair,
 * and multi-turn constraint inheritance/decay analyzer (C11, §8).
 *
 * <p>Accurately parses real visitor utterances such as:
 * {@code "그 뭐냐, 아까 그 그래프 말고 일반적인 거랑 비교해 봐. 아니, 짧게 말해 주는데 최신 자료도 좀 찾아보고."}
 * preserving prior reference ({@code 아까 그 그래프}), contrastive comparison ({@code 일반적인 거랑 비교}),
 * inline length repair ({@code 아니, 짧게}), and additive fresh-search demand ({@code 최신 자료도 좀 찾아보고}) simultaneously.
 */
public final class KoreanDiscourseRepairAnalyzer {

    // Standalone clause-initial hesitation fillers ONLY (never strips interrogatives like "이 오류가 뭐냐?")
    private static final Pattern LEADING_DISFLUENCY = Pattern.compile(
            "(?iu)^(?:(?:음+|어+|아+|그게\\s*말이야|저기\\s*말이야|그러니까|잠깐만|그\\s*뭐냐|그\\s*뭐더라|뭐였더라)[,\\s.…]+)+");
    private static final Pattern INTRA_SENTENTIAL_RESUMPTIVE = Pattern.compile(
            "(?iu)(?<=[가-힣A-Za-z0-9])(?:인가|이란\\s*거|라는\\s*거)\\s+(?:그거|그것)(?=\\s*(?:좀\\s*)?(?:설명|알려|정리|말해|뭐야))");
    private static final Pattern STUTTERED_SYLLABLE = Pattern.compile(
            "(?iu)(?<![가-힣A-Za-z0-9])([가-힣]{1,2})\\s+\\1\\s+(?=[가-힣]{2,})");

    private static final Pattern EXPLICIT_NO_PRIOR_CONTEXT = Pattern.compile(
            "(?iu)(?:이전\\s*대화|앞선\\s*대화|직전\\s*대화|다른\\s*대화의\\s*자료)(?:나\\s*첨부)?(?:는|은|를|을)?\\s*"
                    + "(?:참조|참고|사용|가져오)(?:하)?(?:지|진)\\s*(?:말고|마(?:요|세요)?|않고)");
    private static final Pattern PRIOR_TURN_REFERENCE = Pattern.compile(
            "(?iu)(?<![가-힣A-Za-z0-9])(?:(?:아까|방금|직전(?:에)?|위에서|앞에서|이전에)(?![가-힣])\\s*(?:그|말한|설명한|정리한|보여준|비교한|다룬|남은)?\\s*"
                    + "[가-힣A-Za-z0-9_\\s]{0,24}|"
                    + "(?:첫|두|세|네|\\d+)\\s*번째\\s*(?:것|거|방법|항목|대안|단계|모델)|"
                    + "그\\s*(?:그래프|표|코드|방식|모델|내용|결과|도서관|목록)|"
                    + "이\\s*대화(?:에|의|에서)|(?:올린|첨부한|첨부된)\\s*(?:자료|파일|검수표|문서|표|이미지)|"
                    + "(?:거기에|그\\s*표에)\\s+.{1,24}(?:추가|넣어|반영)|같은\\s*형식으로)");

    private static final Pattern CONTRASTIVE_COMPARISON = Pattern.compile(
            "(?iu)(?<excluded>[가-힣A-Za-z0-9_\\s]{1,30}?)\\s*말고\\s*(?<peer>[가-힣A-Za-z0-9_\\s]{1,30}?)(?:이랑|랑|와|과)\\s*비교");
    private static final Pattern TARGET_ONLY_SELECTION = Pattern.compile(
            "(?iu)(?:아니[,\\s]*)?(?:아까\\s*(?:말한\\s*)?|방금\\s*)?(?<selected>(?:첫|두|세|네|\\d+)\\s*번째\\s*(?:것|거|방법|항목|대안))만");
    private static final Pattern COUNT_REPAIR = Pattern.compile(
            "(?iu)(?:말고|아니(?:라|고)?[,\\s]*)\\s*(?<count>\\d+|한|두|세|네|다섯)\\s*(?:개|가지|줄|문장|단계)");
    private static final Pattern INTERNAL_ONLY_SCOPE = Pattern.compile(
            "(?iu)(?:내부\\s*(?:자료|문서|근거|데이터|지식)\\s*만\\s*(?:확인|사용|참고|검색)"
                    + "(?!\\s*(?:하?(?:지는?|진)\\s*(?:말|마|않)|할\\s*(?:게|것이)\\s*아니))|"
                    + "외부\\s*검색\\s*(?:말고|없이)\\s*내부\\s*(?:자료|문서|근거))");
    private static final Pattern BOTH_RAG_AND_GRAPHRAG = Pattern.compile(
            "(?iu)(?:일반\\s*RAG(?:와|과|랑)\\s*GraphRAG(?:를|을)?\\s*모두|"
                    + "벡터\\s*(?:검색|RAG)(?:과|와|랑)\\s*(?:지식\\s*그래프|GraphRAG)(?:를|을)?\\s*(?:둘\\s*다|모두|함께))");
    private static final Pattern ADDITIVE_FRESH_SEARCH = Pattern.compile(
            "(?iu)(?:최신\\s*(?:자료|정보|연구|논문|동향|사례|데이터|근거|뉴스|가격|버전)(?:도|를|을)?\\s*(?:좀\\s*)?(?:찾아보|찾아서|검색해|확인해|반영해)|"
                    + "(?:찾아보고|검색해\\s*보고|웹에서\\s*찾아보|최신\\s*정보를?\\s*알려))");
    private static final Pattern DEEP_ANALYSIS_CUE = Pattern.compile(
            "(?iu)(?:깊게\\s*분석|심층\\s*분석|원리까지\\s*분석|강하게\\s*추론|트레이드오프까지|중요한\\s*내용은?\\s*다\\s*(?:넣어|포함))");

    private static final Pattern CARRY_PRIOR_FORMAT = Pattern.compile(
            "(?iu)(?:같은\\s*형식으로|아까처럼\\s*표로|계속\\s*표로|동일한\\s*포맷으로)");
    private static final Pattern CARRY_PRIOR_NO_SEARCH = Pattern.compile(
            "(?iu)(?:계속\\s*(?:웹\\s*)?검색\\s*없이|이번에도\\s*(?:웹(?:은|을)?\\s*)?검색(?:하)?(?:지|진)\\s*말고|마찬가지로\\s*외부\\s*검색\\s*없이)");

    private KoreanDiscourseRepairAnalyzer() {
    }

    public record DiscourseAnalysis(
            String cleanedQuery,
            List<String> clauses,
            boolean disfluencyStripped,
            boolean hasPriorTurnReference,
            boolean contrastiveComparison,
            boolean targetNarrowedToOrdinal,
            String selectedTargetOrdinal,
            Integer repairedItemCount,
            boolean internalOnlyRequested,
            boolean bothRagAndGraphRagRequested,
            boolean additiveFreshSearchRequested,
            boolean deepAnalysisAlongsideBrief,
            boolean explicitTopicReset,
            Verbosity resolvedVerbosity,
            boolean verbosityExplicit,
            OutputFormat resolvedFormat,
            boolean formatExplicit,
            Coverage resolvedCoverage) {
    }

    /** Multi-turn state tracking turn-scoped vs task-scoped constraints so stale prohibitions never leak (§7, §8). */
    public record ConversationConstraintState(
            String activeTopic,
            TriConstraint stickySearchConstraint,
            OutputFormat lastTurnFormat,
            Verbosity lastTurnVerbosity,
            int turnIndex) {

        public static ConversationConstraintState empty() {
            return new ConversationConstraintState(null, TriConstraint.OPTIONAL, OutputFormat.PROSE, Verbosity.STANDARD, 0);
        }
    }

    public record MultiTurnResolution(
            RoutingConstraintDecision decision,
            ConversationConstraintState nextState,
            boolean priorTopicCleared,
            boolean priorTurnFormatInherited,
            boolean priorTurnNoSearchDropped) {
    }

    static boolean requestsInternalOnly(String instruction) {
        return INTERNAL_ONLY_SCOPE.matcher(instruction).find();
    }

    public static DiscourseAnalysis analyze(String rawQuery) {
        if (rawQuery == null || rawQuery.isBlank()) {
            return new DiscourseAnalysis("", List.of(), false, false, false, false, null, null,
                    false, false, false, false, false, Verbosity.STANDARD, false,
                    OutputFormat.PROSE, false, Coverage.NORMAL);
        }
        String asrFixed = ConstraintRoutingResolver.normalizePhoneticAsr(rawQuery.strip());
        String cleaned = stripProtectedDisfluencies(asrFixed);
        boolean disfluencyStripped = !cleaned.equals(asrFixed);

        KoreanQueryNormalizer.NormalizedQuery norm = KoreanQueryNormalizer.normalize(cleaned);
        List<String> clauses = new ArrayList<>();
        for (String c : norm.clauses()) {
            for (String sub : c.split("(?iu)(?<=해\\s*봐|말해\\s*주는데|설명해\\s*주는데|비교해\\s*주는데)\\s*[,，]?\\s*")) {
                if (!sub.isBlank()) {
                    clauses.add(sub.strip());
                }
            }
        }
        if (clauses.isEmpty()) {
            clauses.add(cleaned);
        }

        boolean explicitTopicReset = FollowUpTopicCarryoverHelper.startsNewTopic(cleaned);
        String withoutNegatedContext = EXPLICIT_NO_PRIOR_CONTEXT.matcher(cleaned).replaceAll(" ");
        boolean hasPriorRef = !explicitTopicReset && PRIOR_TURN_REFERENCE.matcher(withoutNegatedContext).find();
        boolean contrastiveComp = CONTRASTIVE_COMPARISON.matcher(cleaned).find();

        Matcher ordinalMatcher = TARGET_ONLY_SELECTION.matcher(cleaned);
        boolean targetNarrowed = ordinalMatcher.find();
        String selectedOrdinal = targetNarrowed ? ordinalMatcher.group("selected").strip() : null;

        Matcher countMatcher = COUNT_REPAIR.matcher(cleaned);
        Integer repairedCount = null;
        while (countMatcher.find()) {
            repairedCount = parseKoreanCount(countMatcher.group("count"));
        }

        boolean internalOnly = requestsInternalOnly(cleaned);
        boolean bothRagAndGraph = BOTH_RAG_AND_GRAPHRAG.matcher(cleaned).find();
        String withoutConditionalCue = cleaned
                .replaceAll("(?iu)(?:잘\\s*모르겠으면|확실하지\\s*않으면|근거(?:가)?\\s*부족하면)\\s*(?:그때만\\s*|필요할\\s*때만\\s*|모르면\\s*)?(?:찾아|검색|확인)\\s*(?:해\\s*)?(?:봐|줘|보|해)?", " ")
                .replaceAll("(?iu)(?:외부\\s*|웹\\s*|인터넷(?:에서)?\\s*|추가\\s*)?(?:검색|조회|탐색|찾아보|찾아)(?:은|을|도|이)?\\s*(?:(?:하)?(?:지|진)\\s*(?:말고|마(?:요|세요)?|않고)|없이|금지)", " ");
        boolean additiveFresh = ADDITIVE_FRESH_SEARCH.matcher(withoutConditionalCue).find();

        Verbosity verbosity = ConstraintRoutingResolver.resolveVerbosityWithInlineRepair(cleaned);
        boolean verbosityExplicit = isVerbosityExplicitlyStated(cleaned);
        boolean isComparison = contrastiveComp || cleaned.contains("비교") || cleaned.contains("차이");
        OutputFormat format = ConstraintRoutingResolver.resolveOutputFormatWithInlineRepair(cleaned, isComparison, false);
        boolean formatExplicit = isFormatExplicitlyStated(cleaned);

        boolean deepAlongsideBrief = verbosity == Verbosity.BRIEF && DEEP_ANALYSIS_CUE.matcher(cleaned).find();
        Coverage coverage = (deepAlongsideBrief || cleaned.matches("(?is).*(?:중요한\\s*(?:내용|건|것)(?:은|도)?\\s*다\\s*(?:넣어|포함)|빼먹지\\s*마|빠짐없이).*"))
                ? Coverage.ALL_REQUESTED_ESSENTIALS
                : (verbosity == Verbosity.BRIEF ? Coverage.KEY_POINTS_ONLY : Coverage.NORMAL);

        return new DiscourseAnalysis(
                cleaned,
                List.copyOf(clauses),
                disfluencyStripped,
                hasPriorRef,
                contrastiveComp,
                targetNarrowed,
                selectedOrdinal,
                repairedCount,
                internalOnly,
                bothRagAndGraph,
                additiveFresh,
                deepAlongsideBrief,
                explicitTopicReset,
                verbosity,
                verbosityExplicit,
                format,
                formatExplicit,
                coverage
        );
    }

    /**
     * Resolves a turn in multi-turn context:
     * <ul>
     *   <li>Turn-scoped prohibitions ({@code 검색하지 마}) and format overrides ({@code 표로}) decay after 1 turn
     *       unless the user explicitly requests carry-over ({@code 계속 검색 없이}, {@code 같은 형식으로}).</li>
     *   <li>Explicit topic reset ({@code 됐고, 다른 이야기 하자}) wipes active topic and all prior turn state.</li>
     * </ul>
     */
    public static MultiTurnResolution resolveMultiTurn(
            ConstraintRoutingResolver resolver,
            String rawQuery,
            com.example.lms.gptsearch.dto.SearchMode mode,
            ConversationConstraintState priorState) {
        Objects.requireNonNull(resolver, "resolver");
        ConversationConstraintState prev = priorState == null ? ConversationConstraintState.empty() : priorState;
        DiscourseAnalysis da = analyze(rawQuery);
        RoutingConstraintDecision current = resolver.resolveForPublicChat(rawQuery, mode);

        boolean topicCleared = da.explicitTopicReset();
        boolean priorNoSearchDropped = prev.stickySearchConstraint() == TriConstraint.FORBIDDEN
                && !CARRY_PRIOR_NO_SEARCH.matcher(da.cleanedQuery()).find()
                && current.webSearchConstraint() != TriConstraint.FORBIDDEN;

        OutputFormat effectiveFormat = current.outputFormat();
        boolean formatInherited = false;
        if (!topicCleared && !da.formatExplicit() && prev.lastTurnFormat() != OutputFormat.PROSE
                && CARRY_PRIOR_FORMAT.matcher(da.cleanedQuery()).find()) {
            effectiveFormat = prev.lastTurnFormat();
            formatInherited = true;
        }

        TriConstraint effectiveWeb = current.webSearchConstraint();
        if (!topicCleared && CARRY_PRIOR_NO_SEARCH.matcher(da.cleanedQuery()).find()) {
            effectiveWeb = TriConstraint.FORBIDDEN;
        }

        boolean effectiveContextReq = !topicCleared && (current.contextRequired() || da.hasPriorTurnReference() || da.targetNarrowedToOrdinal());
        RoutingConstraintDecision adjusted = new RoutingConstraintDecision(
                current.intent(),
                current.purpose(),
                current.complexity(),
                current.freshnessScope(),
                effectiveContextReq,
                current.multiIntent(),
                effectiveWeb == TriConstraint.REQUIRED || current.ragConstraint() == TriConstraint.REQUIRED || current.graphRagConstraint() == TriConstraint.REQUIRED,
                effectiveWeb,
                current.ragConstraint(),
                current.graphRagConstraint(),
                current.sourceMutationAllowed(),
                current.evidenceRequired(),
                current.uncertaintyDisclosureRequired(),
                current.verificationRequired(),
                current.verbosity(),
                effectiveFormat,
                current.coverage(),
                current.candidateTier(),
                current.reasoningEffort(),
                current.estimatedFailureRisk(),
                current.conditionalRules(),
                current.forbiddenActions(),
                current.decisionReasons(),
                current.priorityResolutions(),
                current.recordCategory(),
                current.normalizedAnalysisQuery(),
                current.decisionSource()
        );

        String extracted = extractSimpleTopic(da.cleanedQuery());
        String nextTopic = topicCleared
                ? extracted
                : (da.hasPriorTurnReference() && prev.activeTopic() != null
                        ? prev.activeTopic()
                        : Objects.requireNonNullElse(extracted, prev.activeTopic()));

        ConversationConstraintState next = new ConversationConstraintState(
                nextTopic,
                adjusted.webSearchConstraint() == TriConstraint.FORBIDDEN ? TriConstraint.FORBIDDEN : TriConstraint.OPTIONAL,
                adjusted.outputFormat(),
                adjusted.verbosity(),
                prev.turnIndex() + 1
        );
        return new MultiTurnResolution(adjusted, next, topicCleared, formatInherited, priorNoSearchDropped);
    }

    private static String stripProtectedDisfluencies(String input) {
        KoreanQueryNormalizer.NormalizedQuery norm = KoreanQueryNormalizer.normalize(input);
        String working = input;
        int idx = 0;
        List<Map.Entry<String, String>> masks = new ArrayList<>();
        for (String span : norm.protectedSpans().values()) {
            if (span != null && !span.isEmpty() && "\"'“‘「『`~".indexOf(span.charAt(0)) >= 0) {
                String token = "__DISC_MASK_" + (idx++) + "__";
                working = working.replace(span, token);
                masks.add(Map.entry(token, span));
            }
        }
        working = LEADING_DISFLUENCY.matcher(working).replaceFirst("");
        working = INTRA_SENTENTIAL_RESUMPTIVE.matcher(working).replaceAll("인가");
        working = STUTTERED_SYLLABLE.matcher(working).replaceAll("$1 ");
        for (var mask : masks) {
            working = working.replace(mask.getKey(), mask.getValue());
        }
        return working.strip();
    }

    private static boolean isVerbosityExplicitlyStated(String q) {
        String unquoted = ConstraintRoutingResolver.stripQuotedAndCodeSpans(q);
        return unquoted.matches("(?is).*(?:짧게|간단히|간결하게|핵심만|요약해서|자세히|자세하게|상세히|깊게|길게|구체적으로|(?:한|두|세|[1-5])\\s*(?:문장|줄)|표준\\s*분량).*");
    }

    private static boolean isFormatExplicitlyStated(String q) {
        String unquoted = ConstraintRoutingResolver.stripQuotedAndCodeSpans(q);
        return unquoted.matches("(?is).*(?:표로|비교표로|테이블로|줄글로|산문으로|번호\\s*매겨서|단계별로|목록으로|리스트로|JSON).*");
    }

    private static String extractSimpleTopic(String cleaned) {
        if (cleaned == null || cleaned.isBlank()) return null;
        String afterReset = cleaned.replaceFirst(
                "(?iu)^(?:됐고[,\\s]*|그건\\s*됐고[,\\s]*|이제\\s*그만\\s*하고[,\\s]*)?"
                        + "(?:(?:새(?:로운)?|다른)\\s+(?:주제|이야기|얘기|질문)(?:로)?\\s*(?:하자|해\\s*보자|바꾸자)?[.,!:\\s]*)", "").strip();
        if (afterReset.isEmpty()) return null;
        for (String tok : afterReset.split("\\s+")) {
            String bare = tok.replaceAll("[^가-힣A-Za-z0-9_-]", "");
            if (bare.length() >= 2 && !bare.matches("(?iu)^(그럼|그러면|아니|아까|방금|설명해|알려줘|정리해|비교해|추천해|오늘)$")) {
                return bare;
            }
        }
        return null;
    }

    private static Integer parseKoreanCount(String raw) {
        if (raw == null) return null;
        return switch (raw.strip()) {
            case "한", "1" -> 1;
            case "두", "2" -> 2;
            case "세", "3" -> 3;
            case "네", "4" -> 4;
            case "다섯", "5" -> 5;
            default -> {
                try { yield Integer.parseInt(raw.strip()); } catch (NumberFormatException e) { yield null; }
            }
        };
    }
}
