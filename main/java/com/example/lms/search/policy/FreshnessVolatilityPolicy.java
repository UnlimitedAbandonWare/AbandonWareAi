package com.example.lms.search.policy;

import com.example.lms.nlp.QueryIntentSignals;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class FreshnessVolatilityPolicy {

    public enum VolatilityClass {
        STABLE_KNOWLEDGE(false),
        VOLATILE_FACT(true),
        SEMI_STABLE(false);

        private final boolean cacheBypassRecommended;

        VolatilityClass(boolean cacheBypassRecommended) {
            this.cacheBypassRecommended = cacheBypassRecommended;
        }

        public boolean cacheBypassRecommended() {
            return cacheBypassRecommended;
        }
    }

    private static final String VOLATILE_CONCEPT_EN =
            "(?:dynamic\\s+)?pricing|price\\s+discrimination|opening\\s+hours|business\\s+hours|"
                    + "hours\\s+of\\s+operation|refund\\s+policy|return\\s+policy|privacy\\s+policy|"
                    + "cancellation\\s+policy|terms\\s+of\\s+(?:service|use)|policy|live\\s+status|service\\s+status|"
                    + "software\\s+versioning|version\\s+control|release\\s+management|weather\\s+forecasting";
    private static final String VOLATILE_CONCEPT_KO =
            "(?:동적\\s*)?가격\\s*책정|가격|요금|수수료|영업\\s*시간|운영\\s*시간|환불\\s*정책|반품\\s*정책|"
                    + "개인정보\\s*처리방침|정책|약관|실시간\\s*상태|버전\\s*관리|릴리스\\s*관리|기상\\s*예보";

    private static final Pattern GENERIC_VOLATILE_CONCEPT_DEFINITION = Pattern.compile(
            "(?iu)^\\s*(?:what\\s+(?:is|are)\\s+(?:a|an|the)?\\s*(?:" + VOLATILE_CONCEPT_EN + ")\\s*\\??"
                    + "|define\\s+(?:a|an|the)?\\s*(?:" + VOLATILE_CONCEPT_EN + ")\\s*\\??"
                    + "|explain\\s+(?:the\\s+(?:concept|meaning)\\s+of\\s+)?(?:"
                    + VOLATILE_CONCEPT_EN + ")\\s*\\??"
                    + "|how\\s+(?:does\\s+)?(?:" + VOLATILE_CONCEPT_EN + ")\\s+work\\s*\\??"
                    + "|(?:" + VOLATILE_CONCEPT_KO + ")(?:이란|란|의\\s*(?:정의|개념|뜻|의미)|"
                    + "이\\s*뭐야|가\\s*뭐야|작동\\s*원리|동작\\s*원리)\\s*\\??)\\s*$");

    private static final Pattern VOLATILE_ATTRIBUTE = Pattern.compile(
            "(?iu)(?:영업\\s*시간|운영\\s*시간|개장\\s*시간|폐점\\s*시간|오픈\\s*시간|휴무(?:일)?|"
                    + "가격|요금|수수료|비용|금리|환불\\s*정책|반품\\s*정책|정책|약관|규정|처리\\s*방침|"
                    + "현재\\s*상태|실시간\\s*상태|운영\\s*상태|장애|점검|뉴스|속보|출시|발매|재고|"
                    + "구매\\s*가능|예약\\s*판매|주가|시세|환율|날씨|기온|미세먼지|"
                    + "\\b(?:open(?:ing)?\\s+hours?|business\\s+hours?|hours?\\s+of\\s+operation|"
                    + "closing\\s+time|open\\s+now|price|pricing|cost|fee|fare|rate|policy|policies|"
                    + "terms(?:\\s+of\\s+(?:service|use))?|refund|return\\s+policy|current\\s+status|"
                    + "live\\s+status|service\\s+status|server\\s+status|system\\s+status|status|outage|"
                    + "incident|downtime|availability|in\\s+stock|stock\\s+status|news|breaking|"
                    + "release(?:\\s+date)?|launch|version|weather|forecast|stock\\s+price|exchange\\s+rate)\\b)");

    private static final Pattern RECENCY_CUE = Pattern.compile(
            "(?iu)(?:현재|지금|오늘|최신|최근|실시간|\\b(?:latest|currently|today|now|recent(?:ly)?|"
                    + "up[-\\s]?to[-\\s]?date|as\\s+of)\\b)");

    private static final Pattern SOCIAL_GREETING = Pattern.compile(
            "(?iu)^\\s*(?:안녕하세요|안녕|반갑습니다|감사합니다|고맙습니다|hi|hello|hey|"
                    + "good\\s+(?:morning|afternoon|evening)|thank\\s+you|thanks)[\\s!?.~]*$");

    private static final Pattern INLINE_TEXT_TASK = Pattern.compile(
            "(?iu)(?:번역\\s*해\\s*(?:줘|주세요)|요약\\s*해\\s*(?:줘|주세요)|다듬어\\s*(?:줘|주세요)|"
                    + "교정\\s*해\\s*(?:줘|주세요)|translate\\s+(?:this|the\\s+following)|"
                    + "summari[sz]e\\s+(?:this|the\\s+following)|proofread\\s+(?:this|the\\s+following))");

    private static final Pattern ARITHMETIC_TASK = Pattern.compile(
            "(?iu)^\\s*(?:what\\s+is\\s+|calculate\\s+)?\\d+(?:\\.\\d+)?"
                    + "(?:\\s*(?:[-+*/×÷^%]|plus|minus|times|divided\\s+by|더하기|빼기|곱하기|나누기)\\s*"
                    + "\\d+(?:\\.\\d+)?)+\\s*[=?]?\\s*$");

    private static final Pattern POSITIVE_STATUS = Pattern.compile(
            "(?iu)(?:\\b(?:open|available|active|enabled|supported|operating|operational|in\\s+stock|"
                    + "in\\s+service|online)\\b|영업\\s*중|운영\\s*중|가능|지원|정상(?:\\s*운영)?)");

    private static final Pattern NEGATIVE_STATUS = Pattern.compile(
            "(?iu)(?:\\b(?:closed|unavailable|inactive|disabled|unsupported|discontinued|out\\s+of\\s+stock|"
                    + "outage|offline|retired|not\\s+open|not\\s+available|not\\s+supported|not\\s+operational|"
                    + "not\\s+in\\s+stock|isn['’]t\\s+open|isn['’]t\\s+available|aren't\\s+open|"
                    + "no\\s+longer\\s+available)\\b|"
                    + "영업\\s*종료|운영\\s*중단|휴무|불가|미지원|중단|종료|폐점)");

    private static final Pattern MONEY_AMOUNT = Pattern.compile(
            "(?iu)(?<prefix>₩|\\$|€|£|krw|usd|eur|gbp)\\s*(?<prefixAmount>\\d+(?:,\\d{3})*(?:\\.\\d+)?)"
                    + "|(?<suffixAmount>\\d+(?:,\\d{3})*(?:\\.\\d+)?)\\s*"
                    + "(?<suffix>원|달러|엔|유로|krw|usd|eur|gbp|dollars?|euros?|yen|won)");

    private static final Pattern HOURS_CONTEXT = Pattern.compile(
            "(?iu)(?:영업\\s*시간|운영\\s*시간|개장|폐점|오픈|휴무|\\bhours?\\b|"
                    + "\\b(?:open|opening|close|closed|closing|business)\\s+(?:hours?|time)\\b|"
                    + "\\bhours?\\s+of\\s+operation\\b|\\bopen\\s+(?:at|from|now)\\b|\\bclose[sd]?\\s+at\\b)");

    private static final Pattern TIME_VALUE = Pattern.compile(
            "(?iu)(?<![\\d])(?:[01]?\\d|2[0-3])\\s*시(?:\\s*[0-5]?\\d\\s*분)?"
                    + "|(?<![\\d:.])(?:[01]?\\d|2[0-3])(?::[0-5]\\d)?\\s*(?:a\\.?m\\.?|p\\.?m\\.?)?(?!\\d)(?![.:]\\d)");

    private static final Pattern DAY_TOKEN = Pattern.compile(
            "(?iu)\\b(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|"
                    + "sun(?:day)?|weekdays?|weekends?|daily|everyday)\\b|월요일|화요일|수요일|목요일|금요일|토요일|일요일|평일|주말|매일");

    private static final Pattern VERSION_CONTEXT = Pattern.compile(
            "(?iu)(?:최신\\s*버전|버전|출시|릴리스|릴리즈|\\b(?:latest|current)\\s+(?:version|release)\\b|"
                    + "\\bversion\\b|\\brelease\\b)");

    private static final Pattern VERSION_VALUE = Pattern.compile(
            "(?iu)(?<![\\d.])v?(\\d+\\.\\d+(?:\\.\\d+){0,2})(?![\\d.])");

    private static final Pattern POLICY_CONTEXT = Pattern.compile(
            "(?iu)(?:환불|반품|취소|정책|약관|규정|\\b(?:refund|return|cancellation|policy|policies|terms)\\b)");

    private static final Pattern DURATION_VALUE = Pattern.compile(
            "(?iu)(?<!\\d)(\\d+)\\s*(days?|weeks?|months?|years?|일|주|개월|년)(?![\\p{L}\\p{N}])");

    private FreshnessVolatilityPolicy() {
    }

    public static VolatilityClass classify(String query) {
        String q = Objects.toString(query, "").trim();
        if (q.isEmpty()) {
            return VolatilityClass.STABLE_KNOWLEDGE;
        }
        if (GENERIC_VOLATILE_CONCEPT_DEFINITION.matcher(q).find()) {
            return VolatilityClass.STABLE_KNOWLEDGE;
        }

        QueryIntentSignals.IntentSignalResult intent = QueryIntentSignals.analyze(q);
        boolean volatileFact = VOLATILE_ATTRIBUTE.matcher(q).find()
                || intent.hasTimeSensitiveFactCue()
                || intent.hasReleaseAvailabilityCue()
                || intent.hasStalenessRecheckCue();
        if (volatileFact) {
            return VolatilityClass.VOLATILE_FACT;
        }
        if (isSelfContained(q) || intent.hasTimelessDefinitionCue()) {
            return VolatilityClass.STABLE_KNOWLEDGE;
        }
        if (RECENCY_CUE.matcher(q).find()) {
            return VolatilityClass.VOLATILE_FACT;
        }
        return VolatilityClass.SEMI_STABLE;
    }

    public static boolean cacheBypassRecommended(VolatilityClass volatilityClass) {
        return volatilityClass != null && volatilityClass.cacheBypassRecommended();
    }

    public static boolean sourceConflictDetected(List<String> snippets) {
        if (snippets == null || snippets.size() < 2) {
            return false;
        }
        List<String> clean = new ArrayList<>();
        for (String snippet : snippets) {
            if (snippet != null && !snippet.isBlank()) {
                clean.add(snippet.trim());
            }
        }
        if (clean.size() < 2) {
            return false;
        }

        boolean positiveOnly = false;
        boolean negativeOnly = false;
        for (String snippet : clean) {
            int polarity = statusPolarity(snippet);
            positiveOnly |= polarity > 0;
            negativeOnly |= polarity < 0;
        }
        if (positiveOnly && negativeOnly) {
            return true;
        }

        List<Map<String, Set<String>>> money = clean.stream()
                .map(FreshnessVolatilityPolicy::moneyAmounts)
                .toList();
        if (conflictingMoney(money)) {
            return true;
        }
        if (conflictingHours(clean)) {
            return true;
        }
        if (conflictingVersions(clean)) {
            return true;
        }
        return conflictingPolicyDurations(clean);
    }

    private static boolean isSelfContained(String query) {
        return SOCIAL_GREETING.matcher(query).find()
                || INLINE_TEXT_TASK.matcher(query).find()
                || ARITHMETIC_TASK.matcher(query).matches();
    }

    private static int statusPolarity(String snippet) {
        boolean negative = NEGATIVE_STATUS.matcher(snippet).find();
        String positiveText = NEGATIVE_STATUS.matcher(snippet).replaceAll(" ");
        boolean positive = POSITIVE_STATUS.matcher(positiveText).find();
        if (positive == negative) {
            return 0;
        }
        return positive ? 1 : -1;
    }

    private static Map<String, Set<String>> moneyAmounts(String snippet) {
        Map<String, Set<String>> amounts = new LinkedHashMap<>();
        Matcher matcher = MONEY_AMOUNT.matcher(snippet);
        while (matcher.find()) {
            String currency = matcher.group("prefix") != null ? matcher.group("prefix") : matcher.group("suffix");
            String amount = matcher.group("prefixAmount") != null
                    ? matcher.group("prefixAmount") : matcher.group("suffixAmount");
            String normalizedCurrency = normalizeCurrency(currency);
            String normalizedAmount = normalizeAmount(amount);
            if (!normalizedCurrency.isEmpty() && !normalizedAmount.isEmpty()) {
                amounts.computeIfAbsent(normalizedCurrency, key -> new LinkedHashSet<>()).add(normalizedAmount);
            }
        }
        return amounts;
    }

    private static String normalizeCurrency(String currency) {
        String c = Objects.toString(currency, "").toLowerCase(Locale.ROOT).trim();
        return switch (c) {
            case "₩", "원", "krw" -> "krw";
            case "$", "달러", "usd", "dollar", "dollars" -> "usd";
            case "€", "유로", "eur", "euro", "euros" -> "eur";
            case "£", "gbp" -> "gbp";
            case "엔", "yen" -> "jpy";
            case "won" -> "krw";
            default -> c;
        };
    }

    private static String normalizeAmount(String amount) {
        try {
            return new BigDecimal(Objects.toString(amount, "").replace(",", ""))
                    .stripTrailingZeros()
                    .toPlainString();
        } catch (NumberFormatException | ArithmeticException failure) {
            return "";
        }
    }

    private static boolean conflictingMoney(List<Map<String, Set<String>>> observations) {
        for (int i = 0; i < observations.size(); i++) {
            for (int j = i + 1; j < observations.size(); j++) {
                Map<String, Set<String>> left = observations.get(i);
                Map<String, Set<String>> right = observations.get(j);
                for (String currency : left.keySet()) {
                    Set<String> leftAmounts = left.get(currency);
                    Set<String> rightAmounts = right.get(currency);
                    if (leftAmounts != null && rightAmounts != null
                            && !leftAmounts.isEmpty() && !rightAmounts.isEmpty()
                            && Collections.disjoint(leftAmounts, rightAmounts)) {
                        return true;
                    }
                }
            }
        }
        return false;
    }

    private static boolean conflictingHours(List<String> snippets) {
        for (int i = 0; i < snippets.size(); i++) {
            for (int j = i + 1; j < snippets.size(); j++) {
                String left = snippets.get(i);
                String right = snippets.get(j);
                Set<Integer> leftTimes = timeValues(left);
                Set<Integer> rightTimes = timeValues(right);
                if (!leftTimes.isEmpty() && !rightTimes.isEmpty()
                        && Collections.disjoint(leftTimes, rightTimes)
                        && compatibleDayScopes(left, right)) {
                    return true;
                }
            }
        }
        return false;
    }

    private static Set<Integer> timeValues(String snippet) {
        if (!HOURS_CONTEXT.matcher(snippet).find()) {
            return Set.of();
        }
        Set<Integer> values = new LinkedHashSet<>();
        Matcher matcher = TIME_VALUE.matcher(snippet);
        while (matcher.find()) {
            int minutes = parseTimeToMinutes(matcher.group());
            if (minutes >= 0) {
                values.add(minutes);
            }
        }
        return values;
    }

    private static int parseTimeToMinutes(String raw) {
        String value = Objects.toString(raw, "").toLowerCase(Locale.ROOT)
                .replace(".", "")
                .replace(" ", "");
        boolean pm = value.endsWith("pm");
        boolean am = value.endsWith("am");
        if (pm || am) {
            value = value.substring(0, value.length() - 2);
        }
        int hour;
        int minute = 0;
        if (value.contains("시")) {
            Matcher matcher = Pattern.compile("(\\d{1,2})시(?:(\\d{1,2})분?)?").matcher(value);
            if (!matcher.matches()) {
                return -1;
            }
            hour = Integer.parseInt(matcher.group(1));
            minute = matcher.group(2) == null ? 0 : Integer.parseInt(matcher.group(2));
        } else {
            String[] parts = value.split(":", 2);
            try {
                hour = Integer.parseInt(parts[0]);
                if (parts.length == 2) {
                    minute = Integer.parseInt(parts[1]);
                }
            } catch (NumberFormatException failure) {
                return -1;
            }
        }
        if (pm && hour < 12) {
            hour += 12;
        }
        if (am && hour == 12) {
            hour = 0;
        }
        if (hour < 0 || hour > 23 || minute < 0 || minute > 59) {
            return -1;
        }
        return hour * 60 + minute;
    }

    private static boolean compatibleDayScopes(String left, String right) {
        Set<String> leftDays = dayScope(left);
        Set<String> rightDays = dayScope(right);
        return leftDays.isEmpty() || rightDays.isEmpty() || !Collections.disjoint(leftDays, rightDays);
    }

    private static Set<String> dayScope(String snippet) {
        Set<String> days = new LinkedHashSet<>();
        Matcher matcher = DAY_TOKEN.matcher(snippet);
        while (matcher.find()) {
            addDayScope(days, matcher.group().toLowerCase(Locale.ROOT));
        }
        return days;
    }

    private static void addDayScope(Set<String> days, String token) {
        switch (token) {
            case "mon", "monday", "월요일" -> days.add("mon");
            case "tue", "tuesday", "화요일" -> days.add("tue");
            case "wed", "wednesday", "수요일" -> days.add("wed");
            case "thu", "thursday", "목요일" -> days.add("thu");
            case "fri", "friday", "금요일" -> days.add("fri");
            case "sat", "saturday", "토요일" -> days.add("sat");
            case "sun", "sunday", "일요일" -> days.add("sun");
            case "weekday", "weekdays", "평일" -> days.addAll(Set.of("mon", "tue", "wed", "thu", "fri"));
            case "weekend", "weekends", "주말" -> days.addAll(Set.of("sat", "sun"));
            case "daily", "everyday", "매일" -> days.addAll(Set.of("mon", "tue", "wed", "thu", "fri", "sat", "sun"));
            default -> {
            }
        }
    }

    private static boolean conflictingVersions(List<String> snippets) {
        List<Set<String>> versions = snippets.stream()
                .map(FreshnessVolatilityPolicy::versionValues)
                .toList();
        for (int i = 0; i < versions.size(); i++) {
            for (int j = i + 1; j < versions.size(); j++) {
                if (!versions.get(i).isEmpty() && !versions.get(j).isEmpty()
                        && Collections.disjoint(versions.get(i), versions.get(j))) {
                    return true;
                }
            }
        }
        return false;
    }

    private static Set<String> versionValues(String snippet) {
        if (!VERSION_CONTEXT.matcher(snippet).find()) {
            return Set.of();
        }
        Set<String> versions = new LinkedHashSet<>();
        Matcher matcher = VERSION_VALUE.matcher(snippet);
        while (matcher.find()) {
            versions.add(matcher.group(1));
        }
        return versions;
    }

    private static boolean conflictingPolicyDurations(List<String> snippets) {
        List<Set<Integer>> durations = snippets.stream()
                .map(FreshnessVolatilityPolicy::policyDurationDays)
                .toList();
        for (int i = 0; i < durations.size(); i++) {
            for (int j = i + 1; j < durations.size(); j++) {
                if (!durations.get(i).isEmpty() && !durations.get(j).isEmpty()
                        && Collections.disjoint(durations.get(i), durations.get(j))) {
                    return true;
                }
            }
        }
        return false;
    }

    private static Set<Integer> policyDurationDays(String snippet) {
        if (!POLICY_CONTEXT.matcher(snippet).find()) {
            return Set.of();
        }
        Set<Integer> durations = new LinkedHashSet<>();
        Matcher matcher = DURATION_VALUE.matcher(snippet);
        while (matcher.find()) {
            int amount;
            try {
                amount = Integer.parseInt(matcher.group(1));
            } catch (NumberFormatException failure) {
                continue;
            }
            int multiplier = switch (matcher.group(2).toLowerCase(Locale.ROOT)) {
                case "day", "days", "일" -> 1;
                case "week", "weeks", "주" -> 7;
                case "month", "months", "개월" -> 30;
                case "year", "years", "년" -> 365;
                default -> 0;
            };
            if (multiplier > 0) {
                durations.add(amount * multiplier);
            }
        }
        return durations;
    }
}
