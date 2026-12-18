package com.example.lms.service.verbosity;

import com.example.lms.service.FollowUpTopicCarryoverHelper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import java.util.List;
import java.util.regex.Pattern;




@Component
public class VerbosityDetector {

    private static final Pattern ULTRA = Pattern.compile("(아주\\s*자세|극도로\\s*(?:자세|상세|깊)|논문급|^\\s*ultra\\s*$|\\bultra[-\\s]+detailed\\b)", Pattern.CASE_INSENSITIVE);
    private static final Pattern DEEP  = Pattern.compile("(상세히|상세하게|자세히|자세하게|구체적으로|깊게|원리부터|사례까지|\\bin\\s+(?:detail|depth)\\b|\\bdeep\\s+dive\\b|^\\s*deep\\s*$)", Pattern.CASE_INSENSITIVE);
	private static final Pattern ONE_OR_TWO_SENTENCES = Pattern.compile("((?:한|두)\\s*문장|(?:one|two)\\s+sentences?|single\\s+sentence)", Pattern.CASE_INSENSITIVE);
	private static final Pattern EXACT_COMPACT_OUTPUT = Pattern.compile(
			"((?:숫자|수치|값)\\s*만|(?:결과|정답)\\s*만\\s*(?:말해|답해|알려|출력해)(?:\\s*(?:줘|주세요))?\\s*(?:[.!?]\\s*)?$|only\\s+the\\s+(?:number|value)|(?:number|value)\\s+only|한\\s*줄|one[-\\s]+line|single[-\\s]+line)",
			Pattern.CASE_INSENSITIVE);
	private static final Pattern NAME_OR_SINGLE_WORD_OUTPUT = Pattern.compile(
			"(?:(?:이름|명칭|(?:한|1)\\s*(?:단어|낱말)(?:로)?)\\s*만\\s*(?:대답해|말해|답해|알려|출력해)(?:\\s*(?:줘|주세요))?"
					+ "|\\b(?:answer|reply|respond)\\s+(?:(?:in|with)\\s+)?(?:one|single|a\\s+single)[-\\s]+word(?:\\s+only)?)\\s*[.!?]*\\s*$",
			Pattern.CASE_INSENSITIVE);
	private static final Pattern CONFLICTING_COMPACT_INSTRUCTION = Pattern.compile(
			"(\\b(?:do\\s+not|don't)\\b.{0,48}\\b(?:one|two|single)[-\\s]+(?:sentences?|lines?)\\b"
					+ "|\\bnot\\s+only\\s+the\\s+(?:number|value)\\b"
					+ "|\\bonly\\s+the\\s+(?:number|value)\\s+is\\s+(?:insufficient|not\\s+enough)\\b"
					+ "|\\b(?:one|single)[-\\s]+sentence\\s+(?:is\\s+(?:insufficient|not\\s+enough)|isn't\\s+enough)\\b"
					+ "|\\b(?:one|single)[-\\s]+line\\s+per\\s+(?:item|result)\\b"
					+ "|(?:한|두)\\s*문장(?:으로|만)?\\s*(?:답하지|말하지)\\s*말)"
			,
			Pattern.CASE_INSENSITIVE);
	private static final Pattern BRIEF = Pattern.compile("(간단히|간단하게|간결하게|간결히|짧게|한\\s*줄|(?:한|두)\\s*문장|요약만|(?:one|two)\\s+sentences?|single\\s+sentence|tldr|tl;dr|\\bbrief(?:ly)?\\b|\\bconcise(?:ly)?\\b)", Pattern.CASE_INSENSITIVE);
    private static final String SENTENCE_OR_LINE_COUNT =
            "(?:(?:한|두|세|네|다섯|[1-5])\\s*(?:문장|줄)"
                    + "|\\b(?:one|single|two|three|four|five|[1-5])[-\\s]+(?:sentences?|lines?)\\b)";
    private static final Pattern WHOLE_RESPONSE_LIMIT = Pattern.compile(
            "(?:(?:전체|최종|종합)\\s*(?:답변|응답)|\\b(?:whole|entire|full)\\s+(?:answer|response)\\b)"
                    + "[^.?!\\r\\n]{0,28}?" + SENTENCE_OR_LINE_COUNT
                    + "(?:\\s*(?:으로|안으로|이내|내로|로|만))?", Pattern.CASE_INSENSITIVE);
    private static final Pattern LOCAL_SUMMARY_LIMIT = Pattern.compile(
            "(?=[^.!?\\r\\n]{0,80}(?:핵심|요약|결론|\\b(?:summary|takeaway|bottom line)\\b))"
                    + "(?=[^.!?\\r\\n]{0,80}" + SENTENCE_OR_LINE_COUNT + ")"
                    + "[^.!?\\r\\n]{1,120}(?:[.!?]\\s*|\\R\\s*)?(?:뒤에|이어서|그\\s*다음|이후|\\bthen\\b|\\bfollowed by\\b)"
                    + "[^.!?\\r\\n]{0,144}(?:설명|예시|예제|사례|근거|자세|상세"
                    + "|\\b(?:explain|expand|elaborate|describe|details?|examples?|include|provide|list)\\b)",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern NON_GLOBAL_SENTENCE_LIMIT = Pattern.compile(
            "(?:항목|결과|사례|오해)(?:마다|별로)[^,，;；.!?\\r\\n]{0,36}" + SENTENCE_OR_LINE_COUNT
                    + "|각각\\s*" + SENTENCE_OR_LINE_COUNT
                    + "|(?<![가-힣])각\\s+[가-힣A-Za-z0-9]{1,16}(?:을|를|은|는|마다|별로)\\s+" + SENTENCE_OR_LINE_COUNT
                    + "|(?:각각|각\\s*(?:항목|결과|사례|오해)(?:에(?:는)?)?)"
                    + "[^,，;；.!?\\r\\n]{0,36}" + SENTENCE_OR_LINE_COUNT + "\\s*씩"
                    + "|\\b(?:for\\s+)?each\\s+[a-z][a-z-]{0,31},?\\s+"
                    + "(?:(?:write|give|provide|use|in)\\s+)?" + SENTENCE_OR_LINE_COUNT
                    + "|" + SENTENCE_OR_LINE_COUNT + "\\s+(?:per|for each)\\s+(?:item|result|example|approach|method)(?:es|s)?\\b"
                    + "|\\b(?:do\\s+not|don't)\\b[^.!?\\r\\n]{0,48}" + SENTENCE_OR_LINE_COUNT
                    + "|" + SENTENCE_OR_LINE_COUNT + "(?:으로|로|만)?\\s*(?:답하지|말하지|제한하지)\\s*말",
            Pattern.CASE_INSENSITIVE);
    // Require a reader cue. Topic words alone do not identify the intended audience.
    private static final Pattern AUDIENCE = Pattern.compile(
            "(?<![\\p{L}\\p{N}_])(?:(?<plain>비\\s*개발자|일반인|초보자|입문자)|(?<pm>기획자|PM)|개발자)"
                    + "(?:\\s*면접관)?(?:용(?:으로)?|\\s*(?:입장|관점|눈높이|대상|수준)"
                    + "|(?:에게|한테|를?\\s*위한)(?!\\s*(?:보낼|보내|전달할))"
                    + "|(?:이|가|도)\\s*(?:이해|알아들을|들을))"
                    + "(?!\\s*(?:말고|아니라|아닌|이\\s*아닌))", Pattern.CASE_INSENSITIVE);
    private static final Pattern STANDARD_LENGTH = Pattern.compile(
            "(?:표준|스탠다드)\\s*(?:길이|분량)|standard\\s+(?:length|detail|response)|^\\s*standard\\s*$",
            Pattern.CASE_INSENSITIVE);

    @Value("${abandonware.answer.detail.min-words.brief:120}")   private int minBrief;
    @Value("${abandonware.answer.detail.min-words.standard:250}")private int minStd;
    @Value("${abandonware.answer.detail.min-words.deep:600}")    private int minDeep;
    @Value("${abandonware.answer.detail.min-words.ultra:1000}")  private int minUltra;

    @Value("${abandonware.answer.token-out.brief:800}")   private int tokBrief;
    @Value("${abandonware.answer.token-out.standard:1000}")private int tokStd;
    @Value("${abandonware.answer.token-out.deep:1500}")    private int tokDeep;
    @Value("${abandonware.answer.token-out.ultra:2200}")   private int tokUltra;

    public VerbosityProfile detect(String query, String preferredLength) {
        VerbosityProfile detected = detect(query);
        boolean currentLengthInstruction = query != null && (STANDARD_LENGTH.matcher(query).find()
                || BRIEF.matcher(query).find() || DEEP.matcher(query).find() || ULTRA.matcher(query).find()
                || EXACT_COMPACT_OUTPUT.matcher(query).find() || NAME_OR_SINGLE_WORD_OUTPUT.matcher(query).find()
                || conflictingCompactInstruction(query));
        if (!"standard".equals(detected.hint()) || currentLengthInstruction
                || !("brief".equals(preferredLength) || "deep".equals(preferredLength))) return detected;
        VerbosityProfile preferred = detect(preferredLength);
        return new VerbosityProfile(preferred.hint(), preferred.minWordCount(), preferred.targetTokenBudgetOut(),
                detected.audience(), detected.citationStyle(), detected.sections());
    }

    public VerbosityProfile detect(String query) {
        String hint = "standard";
        boolean boundedOutputRequest = false;
        if (query != null) {
            boolean conflictingCompactInstruction = conflictingCompactInstruction(query);
            String countInstruction = globalSentenceInstruction(query);
            boolean localSentenceLimit = countInstruction.isEmpty();
            boundedOutputRequest = !conflictingCompactInstruction && !localSentenceLimit
                    && (ONE_OR_TWO_SENTENCES.matcher(countInstruction).find()
                    || EXACT_COMPACT_OUTPUT.matcher(query).find()
                    || NAME_OR_SINGLE_WORD_OUTPUT.matcher(query).find());
            if (boundedOutputRequest) hint = "brief";
            else if (ULTRA.matcher(query).find()) hint = "ultra";
            else if (!conflictingCompactInstruction && !localSentenceLimit
                    && DEEP.matcher(query).find() && BRIEF.matcher(countInstruction).find()) {
                // Honor right-most inline self-repair ("자세히 설명해 줘, 아니 짧게 요약해 줘" -> brief; quoted/negated -> standard)
                var repaired = com.example.lms.gptsearch.decision.ConstraintRoutingResolver.resolveVerbosityWithInlineRepair(query);
                hint = switch (repaired) {
                    case BRIEF -> "brief";
                    case DETAILED -> "deep";
                    case STANDARD -> "standard";
                };
            }
            else if (DEEP.matcher(query).find()
                    || FollowUpTopicCarryoverHelper.isMisspelledDetailedElaboration(query)) hint = "deep";
            else if (!conflictingCompactInstruction && !localSentenceLimit && BRIEF.matcher(countInstruction).find()) hint = "brief";
        }
        int minWords = switch (hint) {
            case "brief" -> minBrief;
            case "deep"  -> minDeep;
            case "ultra" -> minUltra;
            default      -> minStd;
        };
        int tokOut = switch (hint) {
            case "brief" -> tokBrief;
            case "deep"  -> tokDeep;
            case "ultra" -> tokUltra;
            default      -> tokStd;
        };
        if (boundedOutputRequest && "brief".equals(hint)) {
            minWords = 0;
            tokOut = tokBrief > 0 ? Math.min(tokBrief, 160) : 160;
        }
        return new VerbosityProfile(hint, minWords, tokOut, audienceFor(query), "inline", List.of());
    }

    private static String audienceFor(String query) {
        var matches = AUDIENCE.matcher(
                com.example.lms.gptsearch.decision.ConstraintRoutingResolver.stripQuotedAndCodeSpans(query));
        String audience = null;
        while (matches.find()) {
            audience = matches.group("plain") != null ? "enduser" : matches.group("pm") != null ? "pm" : "dev";
        }
        return audience;
    }

    public static boolean suppressesGlobalSentenceLimit(String query) {
        return query != null && !query.isEmpty() && globalSentenceInstruction(query).isEmpty();
    }

    /** Isolate an explicit whole-answer count when the same request also limits individual items. */
    public static String globalSentenceInstruction(String query) {
        if (query == null) return "";
        if (!NON_GLOBAL_SENTENCE_LIMIT.matcher(query).find() && !LOCAL_SUMMARY_LIMIT.matcher(query).find()) {
            return query;
        }
        var whole = WHOLE_RESPONSE_LIMIT.matcher(query);
        var local = NON_GLOBAL_SENTENCE_LIMIT.matcher(query);
        while (whole.find()) {
            // A whole-answer heading can introduce a per-item or negated instruction.
            if (!local.find(whole.start()) || local.start() >= whole.end()) {
                return whole.group();
            }
        }
        return "";
    }

    private static boolean conflictingCompactInstruction(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String lower = query.toLowerCase(java.util.Locale.ROOT);
        boolean explicitlyNegatedCompactRequest = (lower.contains("do not") || lower.contains("don't"))
                && (lower.contains("one sentence")
                || lower.contains("two sentences")
                || lower.contains("single sentence")
                || lower.contains("one line")
                || lower.contains("single line")
                || lower.contains("one word")
                || lower.contains("single word")
                || lower.contains("only the number")
                || lower.contains("only the value")
                || lower.contains("number only")
                || lower.contains("value only"));
        return explicitlyNegatedCompactRequest
                || CONFLICTING_COMPACT_INSTRUCTION.matcher(lower).find();
    }
}
