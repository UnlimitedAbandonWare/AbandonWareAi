package com.example.lms.service.rag.graph.reasoning;

import java.text.Normalizer;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Conservative bilingual gate for relation-reasoning requests.  The class is
 * deliberately pure JDK: risk domains, feature toggles, retrieval budgets, and
 * provider selection remain the caller's responsibility.
 */
public final class RelationReasoningIntent {
    private static final int MAX_INPUT_CHARS = 4_096;
    private static final int REGEX_FLAGS = Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE;

    private static final Pattern CAUSAL_ANALYSIS = Pattern.compile(
            "(?:인과\\s*(?:관계|성|연결|고리|분석|추론)"
                    + "|원인\\s*과\\s*결과"
                    + "|원인.{0,16}결과"
                    + "|결과.{0,16}원인"
                    + "|선후\\s*관계"
                    + "|\\bcausal\\s+(?:link|links|relationship|relationships|relation|relations|chain|inference|mechanism|explanation|analysis|reasoning)\\b"
                    + "|\\bcause(?:s|d)?[-\\s]and[-\\s]effect\\b"
                    + "|\\bcause[-\\s]effect\\b"
                    + "|\\b(?:infer|explain|analy[sz]e|assess|evaluate|map|trace)\\b.{0,32}\\bcaus(?:ality|ation)\\b)",
            REGEX_FLAGS);

    private static final Pattern EVIDENCE_INFERENCE = Pattern.compile(
            "(?:근거(?:를|을)?\\s*(?:기반|바탕).{0,16}(?:추론|분석)"
                    + "|근거에\\s*기반.{0,16}(?:추론|분석)"
                    + "|근거로.{0,16}(?:추론|분석)"
                    + "|증거(?:를|을)?\\s*(?:기반|바탕).{0,16}(?:추론|분석)"
                    + "|증거에\\s*기반.{0,16}(?:추론|분석)"
                    + "|증거로.{0,16}(?:추론|분석)"
                    + "|추론.{0,24}(?:근거|증거)"
                    + "|\\bevidence[-\\s]based\\s+(?:inference|reasoning|analysis)\\b"
                    + "|\\b(?:infer|inference|reasoning|analy[sz]e)\\b.{0,32}\\b(?:from|on)\\b.{0,24}\\bevidence\\b"
                    + "|\\b(?:infer(?:s|red|ring)?|inference|reasoning)\\b.{0,96}\\bevidence\\b"
                    + "|\\bevidence\\b.{0,96}\\b(?:infer(?:s|red|ring)?|inference|reasoning)\\b"
                    + "|\\b(?:what|which)\\s+can\\s+be\\s+inferred\\b"
                    + "|\\binfer\\b.{0,32}\\b(?:relationship|relationships|relation|relations|link|links)\\b)",
            REGEX_FLAGS);

    private static final Pattern COUNTEREXAMPLES = Pattern.compile(
            "(?:반례|반증|\\bcounter[-\\s]?examples?\\b|\\bcounterarguments?\\b|\\bcounter[-\\s]evidence\\b|\\bdisconfirming\\s+evidence\\b|\\bfalsification\\b)",
            REGEX_FLAGS);

    private static final Pattern EXPLANATORY_HYPOTHESES = Pattern.compile(
            "(?:설명\\s*가설"
                    + "|대립\\s*가설"
                    + "|원인\\s*가설"
                    + "|가능한\\s*설명"
                    + "|가설.{0,16}(?:설명|비교|검토|평가|제시|수립)"
                    + "|\\balternative\\s+hypothes(?:is|es)\\b"
                    + "|\\bcompeting\\s+hypothes(?:is|es)\\b"
                    + "|\\bexplanatory\\s+hypothes(?:is|es)\\b"
                    + "|\\bworking\\s+hypothes(?:is|es)\\b"
                    + "|\\balternative\\s+explanations?\\b"
                    + "|\\bcompeting\\s+explanations?\\b"
                    + "|\\bpossible\\s+explanations?\\b)",
            REGEX_FLAGS);

    private static final Pattern RELATION_ANALYSIS = Pattern.compile(
            "(?:관계.{0,18}(?:분석|설명|추론)"
                    + "|(?:조건|전제).{0,18}추론"
                    + "|\\b(?:infer|explain|analy[sz]e|assess|evaluate|map|trace)\\b.{0,32}\\b(?:relationship|relationships|relation|relations|link|links)\\b"
                    + "|\\b(?:relationship|relation)\\s+(?:analysis|inference)\\b)",
            REGEX_FLAGS);

    private static final Pattern EXACT_OUTPUT = Pattern.compile(
            "(?:숫자\\s*(?:만|로만|으로만|하나|한\\s*개)"
                    + "|(?:만|하나|한\\s*개)\\s*숫자"
                    + "|답(?:을|은)?\\s*숫자(?:로|만)"
                    + "|한\\s*단어(?:로|만)?\\s*만?"
                    + "|단어\\s*하나(?:로|만)?\\s*만?"
                    + "|예\\s*(?:또는|/|아니면)\\s*아니오|예/아니오|아니오\\s*(?:또는|/)\\s*예"
                    + "|정답만|결과만\\s*(?:출력|답|말)|답만\\s*(?:출력|말|적어)"
                    + "|정확히\\s*.{0,30}(?:만|으로만)\\s*(?:출력|답|표시|적어)"
                    + "|json\\s*(?:만|으로만|형식으로만|형태로만)|json\\s*형식(?:만|으로)"
                    + "|코드만\\s*(?:출력|작성|적어)"
                    + "|\\b(?:only\\s+the\\s+number|number\\s+only|numeric\\s+only|single\\s+number|digits?\\s+only|one\\s+number|just\\s+the\\s+number)\\b"
                    + "|\\b(?:one|single)\\s+word\\b|\\byes\\s+or\\s+no\\b|\\byes/no\\b"
                    + "|\\b(?:reply|respond|answer)\\s+with\\b.{0,60}\\bonly\\b"
                    + "|\\boutput\\s+only\\b|\\bprint\\s+only\\b"
                    + "|\\bjson\\s+only\\b|\\bonly\\s+json\\b|\\bin\\s+json\\b|\\bas\\s+json\\b"
                    + "|\\bcode\\s+only\\b|\\bonly\\s+(?:the\\s+)?code\\b)",
            REGEX_FLAGS);

    private static final Pattern SIMPLE_FACT = Pattern.compile(
            "(?:^\\s*what\\s+(?:year|date|time|day)\\b"
                    + "|^\\s*when\\s+(?:did|was|is|will)\\b"
                    + "|^\\s*who\\s+(?:did|was|is|invented|discovered)\\b"
                    + "|^\\s*where\\s+(?:did|was|is)\\b"
                    + "|^\\s*which\\s+(?:year|date|time)\\b"
                    + "|^\\s*(?:define|definition\\s+of|meaning\\s+of)\\b"
                    + "|^\\s*what\\s+does\\b.{0,48}\\bmean\\b"
                    + "|(?:^|\\s)(?:언제|누가|어디서|몇\\s*년도|몇\\s*년)"
                    + "|(?:정의|뜻)(?:을|는|은)?\\s*(?:알려|설명|말해|무엇)"
                    + "|무엇인가요\\s*\\??\\s*$)",
            REGEX_FLAGS);

    private static final Pattern ANALYSIS_ACTION = Pattern.compile(
            "(?:설명|분석|추론|제시|비교|평가|검토|연결|추적|알려|보여|나열|도출|검증|반박|따져"
                    + "|\\b(?:explain|analy[sz]e|infer|compare|evaluate|assess|derive|show|give|provide|list|identify|examine|test|challenge|support|refute|falsify|outline|map|trace|connect|relate)\\b)",
            REGEX_FLAGS);

    private static final Pattern WORD_PATTERN = Pattern.compile("[\\p{L}\\p{N}]{2,}");

    private static final Set<String> FUNCTION_WORDS = Set.of(
            "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could",
            "did", "do", "does", "for", "from", "how", "in", "into", "is", "it", "its",
            "of", "on", "or", "please", "should", "that", "the", "these", "this", "those",
            "to", "using", "was", "were", "what", "when", "where", "which", "who", "why",
            "will", "with", "would", "based", "just", "now");

    private RelationReasoningIntent() {
    }

    /**
     * Return true only when the bounded input contains an explicit relation
     * analysis cue and enough phrase substance to distinguish a request from a
     * lone keyword.  Exact-output and simple fact-shaped requests are excluded
     * before the positive cue is accepted.
     */
    public static boolean requestsAnalysis(String question) {
        if (question == null || question.isBlank() || question.length() > MAX_INPUT_CHARS) {
            return false;
        }
        String normalized = normalize(question);
        if (normalized.isEmpty() || EXACT_OUTPUT.matcher(normalized).find()) {
            return false;
        }
        boolean explicitCue = CAUSAL_ANALYSIS.matcher(normalized).find()
                || EVIDENCE_INFERENCE.matcher(normalized).find()
                || COUNTEREXAMPLES.matcher(normalized).find()
                || EXPLANATORY_HYPOTHESES.matcher(normalized).find()
                || RELATION_ANALYSIS.matcher(normalized).find();
        if (!explicitCue) {
            return false;
        }
        if (SIMPLE_FACT.matcher(normalized).find() && !ANALYSIS_ACTION.matcher(normalized).find()) {
            return false;
        }
        return hasSubstantivePhrase(normalized);
    }

    private static String normalize(String input) {
        return Normalizer.normalize(input, Normalizer.Form.NFKC)
                .toLowerCase(Locale.ROOT)
                .replaceAll("\\s+", " ")
                .strip();
    }

    private static boolean hasSubstantivePhrase(String normalized) {
        int meaningfulTokens = 0;
        Matcher matcher = WORD_PATTERN.matcher(normalized);
        while (matcher.find()) {
            if (!FUNCTION_WORDS.contains(matcher.group())) {
                meaningfulTokens++;
                if (meaningfulTokens >= 2) {
                    return true;
                }
            }
        }
        return false;
    }
}
