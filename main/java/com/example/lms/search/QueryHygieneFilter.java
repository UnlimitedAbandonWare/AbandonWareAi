package com.example.lms.search;

import com.example.lms.nlp.KoreanQueryNormalizer;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

public final class QueryHygieneFilter {
    private static final Pattern NON_WORD = Pattern.compile("[^\\p{IsHangul}\\p{L}\\p{Nd}]+");
    private static final Pattern WORD_SPAN = Pattern.compile("[\\p{L}\\h]+");
    private static final int MAX_QUERY_LENGTH = 128;

    private QueryHygieneFilter() {
    }

    public static List<String> sanitize(List<String> input, int max, double jaccardThreshold) {
        if (input == null) {
            return List.of();
        }
        List<String> kept = new ArrayList<>();
        List<Set<String>> keptTokens = new ArrayList<>();
        int limit = Math.max(1, max);
        for (String value : input) {
            if (value == null) {
                continue;
            }
            KoreanQueryNormalizer.NormalizedQuery normalized = KoreanQueryNormalizer.normalize(value);
            String query = shortenPreservingProtectedSpans(normalized.normalized(), normalized.protectedSpans());
            if (query.isEmpty()) {
                continue;
            }
            Set<String> current = tokens(query, normalized.protectedSpans());
            boolean duplicate = keptTokens.stream().anyMatch(existing -> jaccard(existing, current) >= jaccardThreshold);
            if (!duplicate) {
                kept.add(query);
                keptTokens.add(current);
            }
            if (kept.size() >= limit) {
                break;
            }
        }
        return kept;
    }

    public static List<String> sanitizeForDomain(List<String> input, String domain) {
        boolean general = domain != null && "GENERAL".equalsIgnoreCase(domain);
        return sanitize(input, general ? 6 : 4, general ? 0.60d : 0.80d);
    }

    public static List<String> sanitizeAnchored(
            List<String> input,
            int max,
            double jaccardThreshold,
            String subjectPrimary,
            String subjectAlias
    ) {
        List<String> base = sanitize(input, max, jaccardThreshold);
        if (base.isEmpty()) {
            return base;
        }
        String primary = Objects.toString(subjectPrimary, "").trim();
        String alias = Objects.toString(subjectAlias, "").trim();
        List<String> anchored = base.stream().map(query -> {
            String lowered = query.toLowerCase(Locale.ROOT);
            boolean hasPrimary = !primary.isBlank() && lowered.contains(primary.toLowerCase(Locale.ROOT));
            boolean hasAlias = !alias.isBlank() && lowered.contains(alias.toLowerCase(Locale.ROOT));
            if (hasPrimary || hasAlias) {
                return query;
            }
            String prefix = "";
            if (!primary.isBlank()) {
                prefix += primary + " ";
            }
            if (!alias.isBlank()) {
                prefix += "\"" + alias + "\" ";
            }
            return (prefix + query).trim();
        }).distinct().collect(Collectors.toList());
        return sanitize(anchored, max, jaccardThreshold);
    }

    private static String shortenPreservingProtectedSpans(String value, Map<String, String> protectedSpans) {
        if (value.length() <= MAX_QUERY_LENGTH) {
            return value;
        }
        int end = MAX_QUERY_LENGTH;
        boolean expanded;
        do {
            expanded = false;
            for (String span : new LinkedHashSet<>(protectedSpans.values())) {
                if (span == null || span.isEmpty()) {
                    continue;
                }
                Matcher matches = protectedSpanMatcher(value, span);
                while (matches.find()) {
                    if (matches.start() < end && matches.end() > end) {
                        end = matches.end();
                        expanded = true;
                    }
                }
            }
        } while (expanded && end < value.length());
        return value.substring(0, Math.min(end, value.length()));
    }

    private static Set<String> tokens(String value, Map<String, String> protectedSpans) {
        MaskedText masked = maskProtectedSpans(value, protectedSpans);
        String cleaned = NON_WORD.matcher(masked.text().toLowerCase(Locale.ROOT)).replaceAll(" ").trim();
        if (cleaned.isEmpty()) {
            return Set.of();
        }
        return Arrays.stream(cleaned.split("\\s+"))
                .filter(token -> !token.isBlank())
                .collect(Collectors.toCollection(LinkedHashSet::new));
    }

    static MaskedText maskProtectedSpans(String text, Map<String, String> protectedSpans) {
        if (text == null || text.isEmpty() || protectedSpans == null || protectedSpans.isEmpty()) {
            return new MaskedText(text, Map.of());
        }
        StringBuilder masked = new StringBuilder(text.length());
        LinkedHashMap<String, String> tokensBySpan = new LinkedHashMap<>();
        LinkedHashMap<String, String> tokensByPlaceholder = new LinkedHashMap<>();
        int cursor = 0;
        for (String span : protectedSpans.values()) {
            if (span == null || span.isEmpty()) {
                continue;
            }
            Matcher match = protectedSpanMatcher(text, span);
            if (!match.find(cursor)) {
                continue;
            }
            masked.append(text, cursor, match.start());
            String token = tokensBySpan.computeIfAbsent(span, QueryHygieneFilter::stableProtectedToken);
            masked.append(token);
            tokensByPlaceholder.putIfAbsent(token, span);
            cursor = match.end();
        }
        masked.append(text, cursor, text.length());
        return new MaskedText(masked.toString(), tokensByPlaceholder);
    }

    static Matcher protectedSpanMatcher(String text, String span) {
        String literal = Pattern.quote(span);
        // Structured literals can be followed immediately by Korean particles.
        if (WORD_SPAN.matcher(span).matches()) {
            literal = "(?<![\\p{L}\\p{N}])" + literal + "(?![\\p{L}\\p{N}])";
        }
        return Pattern.compile(literal).matcher(text);
    }

    static String restoreProtectedSpans(String text, Map<String, String> tokensByPlaceholder) {
        if (text == null || text.isEmpty() || tokensByPlaceholder == null || tokensByPlaceholder.isEmpty()) {
            return text;
        }
        String restored = text;
        for (Map.Entry<String, String> entry : tokensByPlaceholder.entrySet()) {
            restored = restored.replace(entry.getKey(), entry.getValue());
        }
        return restored;
    }

    private static String stableProtectedToken(String value) {
        long hash = 0xcbf29ce484222325L;
        for (byte b : value.getBytes(StandardCharsets.UTF_8)) {
            hash ^= b & 0xff;
            hash *= 0x100000001b3L;
        }
        return "kqnp" + Long.toHexString(hash) + "x";
    }

    private static double jaccard(Set<String> left, Set<String> right) {
        if (left.isEmpty() && right.isEmpty()) {
            return 1.0d;
        }
        if (left.isEmpty() || right.isEmpty()) {
            return 0.0d;
        }
        Set<String> intersection = new HashSet<>(left);
        intersection.retainAll(right);
        Set<String> union = new HashSet<>(left);
        union.addAll(right);
        return union.isEmpty() ? 0.0d : (double) intersection.size() / union.size();
    }

    static final class MaskedText {
        private final String text;
        private final Map<String, String> tokensByPlaceholder;

        MaskedText(String text, Map<String, String> tokensByPlaceholder) {
            this.text = text;
            this.tokensByPlaceholder = tokensByPlaceholder == null
                    ? Map.of()
                    : java.util.Collections.unmodifiableMap(new LinkedHashMap<>(tokensByPlaceholder));
        }

        String text() {
            return text;
        }

        Map<String, String> tokensByPlaceholder() {
            return tokensByPlaceholder;
        }
    }
}
