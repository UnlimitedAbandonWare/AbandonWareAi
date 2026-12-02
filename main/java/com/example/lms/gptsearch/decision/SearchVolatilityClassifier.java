package com.example.lms.gptsearch.decision;

import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.search.provider.SameUrlEvidenceReconciler;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Separates timeless/self-contained queries from volatile real-world facts and detects
 * source conflicts across retrieved web snippets.
 */
public final class SearchVolatilityClassifier {

    public enum VolatilityClass {
        STABLE_KNOWLEDGE,
        PERIODIC_UPDATE,
        VOLATILE_FACT
    }

    private static final Pattern SOCIAL_GREETING_BASE = Pattern.compile(
            "(?iu)(?:안녕하세요|안녕하십니까|안녕|반갑습니다|반가워요|반가워|감사합니다|고맙습니다|고마워요|"
                    + "\\b(?:hi|hello|hey|greetings|good\\h+(?:morning|afternoon|evening|night)|thank\\h+you|thanks)\\b)");

    private static final Pattern SOCIAL_WELL_WISH_FILLER = Pattern.compile(
            "(?iu)(?:(?:오늘(?:\\s*하루)?|하루)(?:도)?\\s*(?:잘|좋은|행복한|행복하게|즐거운|즐겁게|평안한|평안하게)?\\s*"
                    + "(?:하루\\s*)?(?:보내세요|보내|지내세요|지내|되세요|되시길|보내시길)?|"
                    + "좋은\\s*하루(?:\\s*(?:보내세요|되세요|되시길))?|"
                    + "잘\\s*지내(?:셨어요|세요|요|니)?|건강하세요|건강하시길|수고하세요|"
                    + "(?:아주\\s*)?(?:짧게|간단히|간단하게)\\s*(?:한\\s*(?:문장|줄)(?:로|으로)?만?)?\\s*"
                    + "(?:인사해\\s*(?:줘|주세요)|답해\\s*(?:줘|주세요))|"
                    + "have\\h+a\\h+(?:good|great|nice)\\h+(?:day|evening|weekend)|"
                    + "how\\h+are\\h+you(?:\\h+doing)?)");

    private static final Pattern EXTERNAL_LOOKUP_OVERRIDE = Pattern.compile(
            "(?iu)(?:주가|시세|환율|날씨|기온|미세먼지|뉴스|속보|가격|요금|수수료|영업\\s*시간|운영\\s*시간|"
                    + "휴무|일정|정책|규정|약관|출시|발매|버전|릴리스|릴리즈|장애|현재\\s*상태|누구|언제|어디|"
                    + "검색|찾아|알아(?:봐|보|내)|확인해|출처|근거|공식|"
                    + "\\b(?:stock|price|pricing|weather|forecast|news|rate|hours|policy|policies|"
                    + "release|version|status|outage|search|look\\h+up|source|official|who|when|where)\\b)");

    private static final Pattern VOLATILE_YEAR_OR_DATE = Pattern.compile(
            "(?:202[4-9]|203\\d)\\s*(?:년|\\.|-|/)?\\s*(?:\\d{1,2}\\s*월)?");

    private static final Pattern INLINE_TEXT_TRANSFORM = Pattern.compile(
            "(?iu)(?:['\"“‘「『][^'\"”’」』]{4,}['\"”’」』]|\\S+\\s+\\S+\\s+\\S+).{0,24}"
                    + "(?:문장\\s*(?:을|를)?\\s*(?:자연스럽게\\s*)?(?:다듬|교정|고쳐)|"
                    + "(?:영어로|한국어로|일본어로|중국어로)\\s*번역\\s*해\\s*(?:줘|주세요)|"
                    + "(?:한\\s*줄|세\\s*줄|핵심만)\\s*요약\\s*해\\s*(?:줘|주세요))");

    private static final Pattern URL_EXTRACT = Pattern.compile("https?://[^\\s)\\]>\"']+");
    private static final Pattern POSITIVE_STATUS = Pattern.compile(
            "(?iu)(?:\\b(?:open|available|active|enabled|supported|operating|in stock)\\b|영업\\s*중|운영\\s*중|가능|지원|정상\\s*운영)");
    private static final Pattern NEGATIVE_STATUS = Pattern.compile(
            "(?iu)(?:\\b(?:closed|unavailable|inactive|disabled|unsupported|discontinued|out of stock|retired)\\b|영업\\s*종료|휴무|불가|중단|미지원|종료)");
    private static final Pattern MONEY_AMOUNT = Pattern.compile(
            "(?iu)(?:₩|\\$|€|£|usd|krw)\\s*\\d+(?:[.,]\\d+)?|\\d+(?:,\\d{3})*(?:\\.\\d+)?\\s*(?:원|달러|엔|유로)");

    private SearchVolatilityClassifier() {}

    public static boolean isSocialGreetingOrWellWish(String query) {
        if (query == null || query.isBlank()) return false;
        String trimmed = query.strip();
        if (trimmed.length() > 160 || EXTERNAL_LOOKUP_OVERRIDE.matcher(trimmed).find()) {
            return false;
        }
        if (!SOCIAL_GREETING_BASE.matcher(trimmed).find()) {
            return false;
        }
        String stripped = trimmed;
        stripped = SOCIAL_WELL_WISH_FILLER.matcher(stripped).replaceAll(" ");
        stripped = SOCIAL_GREETING_BASE.matcher(stripped).replaceAll(" ");
        stripped = stripped.replaceAll("(?iu)(?:그럼|네|오늘|지금|정말|매우|너무|많이|좀|만|잘|부탁해요|부탁합니다|주세요|줘)", " ");
        stripped = stripped.replaceAll("[\\s\\p{Punct}~_！？。，]+", "");
        return stripped.isEmpty();
    }

    public static boolean isSelfContainedInlineTask(String query) {
        if (query == null || query.isBlank()) return false;
        String trimmed = query.strip();
        return !trimmed.contains("http://") && !trimmed.contains("https://")
                && !EXTERNAL_LOOKUP_OVERRIDE.matcher(trimmed).find()
                && INLINE_TEXT_TRANSFORM.matcher(trimmed).find();
    }

    public static VolatilityClass classify(String query) {
        if (query == null || query.isBlank()) return VolatilityClass.STABLE_KNOWLEDGE;
        if (isSocialGreetingOrWellWish(query)
                || isSelfContainedInlineTask(query)
                || SearchDecisionService.isSelfContainedPublicTask(query)) {
            return VolatilityClass.STABLE_KNOWLEDGE;
        }
        var intent = QueryIntentSignals.analyze(query);
        if (intent.hasTimelessDefinitionCue() && !EXTERNAL_LOOKUP_OVERRIDE.matcher(query).find()) {
            return VolatilityClass.STABLE_KNOWLEDGE;
        }
        if (EXTERNAL_LOOKUP_OVERRIDE.matcher(query).find()
                || intent.hasStalenessRecheckCue()
                || intent.hasTimeSensitiveFactCue()
                || intent.hasRecencyCue()
                || VOLATILE_YEAR_OR_DATE.matcher(query).find()) {
            return VolatilityClass.VOLATILE_FACT;
        }
        return VolatilityClass.PERIODIC_UPDATE;
    }

    public static VolatilityClass classify(String query, boolean selfContained, boolean stableConcept, boolean volatileFact) {
        if (selfContained || stableConcept) return VolatilityClass.STABLE_KNOWLEDGE;
        if (volatileFact || (query != null && VOLATILE_YEAR_OR_DATE.matcher(query).find())) {
            return VolatilityClass.VOLATILE_FACT;
        }
        return classify(query);
    }

    public static boolean detectSnippetConflict(List<String> snippets) {
        if (snippets == null || snippets.size() < 2) return false;
        Set<String> positiveHosts = new LinkedHashSet<>();
        Set<String> negativeHosts = new LinkedHashSet<>();
        Set<String> moneyTokens = new LinkedHashSet<>();
        Set<String> moneyHosts = new LinkedHashSet<>();
        for (String snippet : snippets) {
            if (snippet == null || snippet.isBlank()) continue;
            Matcher urlMatcher = URL_EXTRACT.matcher(snippet);
            String host = urlMatcher.find() ? extractNormalizedHost(urlMatcher.group()) : "";
            if (host.isEmpty()) continue;
            boolean pos = POSITIVE_STATUS.matcher(snippet).find();
            boolean neg = NEGATIVE_STATUS.matcher(snippet).find();
            if (pos && !neg) positiveHosts.add(host);
            if (neg && !pos) negativeHosts.add(host);
            Matcher moneyMatcher = MONEY_AMOUNT.matcher(snippet);
            while (moneyMatcher.find()) {
                moneyHosts.add(host);
                moneyTokens.add(moneyMatcher.group().replaceAll("\\s+", "").toLowerCase(Locale.ROOT));
            }
        }
        for (String posHost : positiveHosts) {
            for (String negHost : negativeHosts) {
                if (!posHost.equals(negHost)) {
                    return true;
                }
            }
        }
        return (moneyHosts.size() >= 2 && moneyTokens.size() >= 3)
                || SameUrlEvidenceReconciler.hasSameUrlConflict(snippets);
    }

    private static String extractNormalizedHost(String rawUrl) {
        if (rawUrl == null || rawUrl.isBlank()) return "";
        try {
            String host = java.net.URI.create(rawUrl.strip()).getHost();
            if (host == null || host.isBlank()) return "";
            String lower = host.toLowerCase(Locale.ROOT);
            return lower.startsWith("www.") ? lower.substring(4) : lower;
        } catch (IllegalArgumentException ex) {
            return "";
        }
    }
}
