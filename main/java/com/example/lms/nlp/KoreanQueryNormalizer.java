package com.example.lms.nlp;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic Korean query normalizer. The returned record always keeps the
 * original input verbatim; normalization is applied only to the analysis view.
 */
public final class KoreanQueryNormalizer {

    private static final String TOKEN_PREFIX = "__KQN_PROTECTED_";

    private static final Pattern FENCED_CODE = Pattern.compile("(?s)(?:```.*?(?:```|\\z)|~~~.*?(?:~~~|\\z))");
    private static final Pattern INLINE_CODE = Pattern.compile("`[^`]*`");
    private static final Pattern QUOTED_SPAN = Pattern.compile(
            "\"(?:[^\"\\\\]|\\\\[\\s\\S])*\""
                    + "|(?<![A-Za-z0-9])'(?:[^'\\\\]|\\\\[\\s\\S]|'(?=[A-Za-z]))*'"
                    + "|“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』");
    private static final Pattern URL_SPAN = Pattern.compile(
            "https?://[^\\s<>\"'`]+", Pattern.CASE_INSENSITIVE);
    private static final Pattern FILE_SPAN = Pattern.compile(
            "(?<![\\p{L}\\p{N}_.-])(?:"
                    + "[A-Za-z]:\\\\[^\\s<>\"'|?*]+"
                    + "|(?:\\.{1,2}[\\/]|[\\/]|~[\\/])?[\\p{L}\\p{N}_.-]+(?:[\\/][\\p{L}\\p{N}_.-]+)+"
                    + "|[\\p{L}\\p{N}_.-]+\\.(?:java|kt|kts|py|js|jsx|ts|tsx|json|xml|yaml|yml|md|gradle|properties|txt|csv|html|css|sql|bat|cmd|ps1|cjs|mjs))"
                    + "(?![A-Za-z0-9])",
            Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern DIMENSION_SPAN = Pattern.compile(
            "(?<![\\p{L}\\p{N}])\\d+(?:\\.\\d+)?x\\d+(?:\\.\\d+)?(?![A-Za-z0-9])",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern UNIT_SPAN = Pattern.compile(
            "(?<![\\p{L}\\p{N}])\\d+(?:\\.\\d+)?(?:ms|px|pt|rem|em|cm|mm|kb|mb|gb|kg|s|g|m|%)(?![A-Za-z0-9])",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern GROUPED_NUMBER_SPAN = Pattern.compile(
            "(?<![\\p{L}\\p{N}_.])[+-]?\\d{1,3}(?:,\\d{3})+(?:\\.\\d+)?(?![\\d_])",
            Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern VERSION_SPAN = Pattern.compile(
            "(?<![\\p{L}\\p{N}.])[vV]?\\d+\\.\\d+(?:\\.\\d+){0,2}"
                    + "(?:-[0-9A-Za-z-]+(?:\\.[0-9A-Za-z-]+)*)?"
                    + "(?:\\+[0-9A-Za-z-]+(?:\\.[0-9A-Za-z-]+)*)?(?![A-Za-z0-9])",
            Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern NEGATION_SPAN = Pattern.compile(
            "(?<![\\p{L}\\p{N}])(?:without|not|제외하고|제외|말고|아니라|못|안)(?![\\p{L}\\p{N}])",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CHARACTER_CLASS);

    private static final List<ProtectionRule> PROTECTION_RULES = List.of(
            new ProtectionRule(FENCED_CODE, false, true),
            new ProtectionRule(INLINE_CODE, false, true),
            new ProtectionRule(QUOTED_SPAN, false, false),
            new ProtectionRule(URL_SPAN, true, true),
            new ProtectionRule(FILE_SPAN, true, true),
            new ProtectionRule(GROUPED_NUMBER_SPAN, false, true),
            new ProtectionRule(DIMENSION_SPAN, false, true),
            new ProtectionRule(UNIT_SPAN, false, true),
            new ProtectionRule(VERSION_SPAN, false, true),
            new ProtectionRule(NEGATION_SPAN, false, false));
    private static final Pattern TERMINAL_INTEGER = Pattern.compile("(?<!\\S)[+-]?\\p{Nd}+\\z");

    static final String CHOICE_MARKER = "중(?:에서|에)?|사이에서|가운데";
    private static final String CASUAL_PREDICATES =
            "쎄냐|쌤|강하냐|강해|강함|좋냐|좋아|좋음|낫냐|나아|나음|우세하냐|우세해|우세함|유리하냐|유리해|유리함";
    private static final Pattern CASUAL_ENDING = Pattern.compile(
            "(?<![\\p{L}\\p{N}])(" + CASUAL_PREDICATES + ")(?=$|[\\s,.?!])",
            Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern PARTICLE_ATTACHED_ENDING = Pattern.compile(
            "(?<![\\p{L}\\p{N}_])(?<subject>[\\p{L}\\p{N}_]+)(?<particle>[이가은는])"
                    + "(?<ending>" + CASUAL_PREDICATES + ")"
                    + "(?=$|[\\s,.?!])",
            Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern COLLOQUIAL_CHOICE = Pattern.compile(
            "\\h*(" + CHOICE_MARKER + ")\\h*([뭐머]가|누가|무엇이)\\h*더\\h*"
                    + "(" + CASUAL_PREDICATES + "|셈|쎔|조음|조아)(?=$|[\\s,.?!;])");
    private static final Pattern NAME_TITLE = Pattern.compile(
            "(?:^|[\\s,.?!])(?:배우|성우|가수|작가|번역가|선수|감독|기자|교수|박사|대표|회장|"
                    + "연구원|위원|의사|교사|강사|변호사|아나운서|팀장|사장|장관)(?:님)?\\h+$");
    private static final Pattern NAME_HONORIFIC = Pattern.compile("\\h*(?:씨|님|선생|선생님)(?=$|[\\s,.?!])");
    private static final Pattern COMPARATIVE_CONTEXT = Pattern.compile(
            "(?:^|[\\s,.?!])(?:[\\p{L}\\p{N}]+(?:[이가은는도만]|보다|까지|조차)|더|훨씬|누가|뭐가|무엇이)\\h+$");

    private static final Map<String, String> CASUAL_REPLACEMENTS = casualReplacements();
    private static final List<String> QUESTION_SUFFIXES = List.of(
            "세냐", "셈",
            "강한가", "좋은가", "나은가", "우세한가", "유리한가",
            "뭐냐", "뭐야", "어때", "인가요", "인가",
            "할까", "될까", "있나요", "있나", "없나요", "없나");
    private static final Pattern REPEATED_WHITESPACE = Pattern.compile("\\s{2,}");

    public KoreanQueryNormalizer() {
    }

    public static NormalizedQuery normalize(String raw) {
        if (raw == null) {
            return new NormalizedQuery(null, "", List.of(), Map.of(),
                    new PunctuationProfile(0, 0, 0, 0, false, false));
        }

        Protection protection = protectSpans(raw);
        String masked = normalizePunctuationAndWhitespace(protection.maskedText());
        masked = COLLOQUIAL_CHOICE.matcher(masked).replaceAll(match ->
                (match.start() == 0 ? "" : " ") + match.group(1) + " "
                        + match.group(2).replace("머가", "뭐가") + " 더 "
                        + CASUAL_REPLACEMENTS.getOrDefault(match.group(3), match.group(3)));
        masked = normalizeColloquialEndings(masked);
        masked = canonicalizeSeparators(masked, protection.terminalLiteralToken());
        masked = normalizeTerminalSpacing(masked);

        boolean missingTerminal = !masked.isBlank() && !endsWithTerminalPunctuation(masked);
        TerminalResult terminal = ensureTerminalPunctuation(masked, protection.terminalLiteralToken());
        String normalizedMasked = terminal.text();
        String normalized = restoreProtectedSpans(normalizedMasked, protection.spans());

        List<String> clauses = new ArrayList<>();
        for (String clause : splitMaskedClauses(normalizedMasked)) {
            String restored = restoreProtectedSpans(clause, protection.spans()).trim();
            if (!restored.isEmpty()) {
                clauses.add(restored);
            }
        }

        PunctuationProfile profile = buildPunctuationProfile(raw, missingTerminal, terminal.added());
        return new NormalizedQuery(raw, normalized, clauses, protection.spans(), profile);
    }

    private static Protection protectSpans(String raw) {
        StringBuilder masked = new StringBuilder(raw.length());
        LinkedHashMap<String, String> spans = new LinkedHashMap<>();
        String terminalLiteralToken = null;
        int cursor = 0;
        int nextId = 0;
        while (cursor < raw.length()) {
            Candidate best = null;
            for (int ruleIndex = 0; ruleIndex < PROTECTION_RULES.size(); ruleIndex++) {
                Matcher matcher = PROTECTION_RULES.get(ruleIndex).pattern().matcher(raw);
                if (!matcher.find(cursor)) {
                    continue;
                }
                if (best == null
                        || matcher.start() < best.start()
                        || (matcher.start() == best.start() && ruleIndex < best.ruleIndex())) {
                    best = new Candidate(matcher.start(), matcher.end(), ruleIndex);
                }
            }
            if (best == null) {
                break;
            }

            int end = best.end();
            ProtectionRule rule = PROTECTION_RULES.get(best.ruleIndex());
            if (rule.stripTrailingPunctuation()) {
                while (end > best.start() && isTrailingUrlOrPathPunctuation(raw.charAt(end - 1))) {
                    end--;
                }
            }

            String token;
            do {
                token = TOKEN_PREFIX + nextId + "__";
                nextId++;
            } while (raw.contains(token) || spans.containsKey(token));

            masked.append(raw, cursor, best.start()).append(token);
            spans.put(token, raw.substring(best.start(), end));
            terminalLiteralToken = rule.preserveUnpunctuatedTail() ? token : null;
            cursor = end;
        }
        masked.append(raw, cursor, raw.length());
        return new Protection(masked.toString(), spans, terminalLiteralToken);
    }

    private static boolean isTrailingUrlOrPathPunctuation(char ch) {
        return ch == '.' || ch == ',' || ch == '!' || ch == '?' || ch == ';' || ch == ':'
                || ch == '。' || ch == '，' || ch == '！' || ch == '？';
    }

    private static String normalizePunctuationAndWhitespace(String input) {
        String s = input
                .replace('，', ',')
                .replace('？', '?')
                .replace('！', '!')
                .replace('。', '.')
                .replace("\r\n", "\n")
                .replace('\r', '\n');

        StringBuilder whitespaceNormalized = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); i++) {
            char ch = s.charAt(i);
            if (ch == '\n') {
                whitespaceNormalized.append('\n');
            } else if (Character.isWhitespace(ch)) {
                whitespaceNormalized.append(' ');
            } else {
                whitespaceNormalized.append(ch);
            }
        }

        s = whitespaceNormalized.toString()
                .replaceAll(" +", " ")
                .replaceAll(" *\\n+ *", "\n")
                .replaceAll(" +([,.?!])", "$1")
                .trim();
        return s;
    }

    private static String normalizeColloquialEndings(String input) {
        Matcher matcher = CASUAL_ENDING.matcher(input);
        StringBuffer out = new StringBuffer(input.length());
        while (matcher.find()) {
            String ending = matcher.group(1);
            boolean explicitQuestion = matcher.end() < input.length() && input.charAt(matcher.end()) == '?';
            if (!hasNameContext(input, matcher.start(), matcher.end())
                    && (ending.endsWith("냐") || explicitQuestion
                    || COMPARATIVE_CONTEXT.matcher(input).region(0, matcher.start()).find())) {
                matcher.appendReplacement(out, Matcher.quoteReplacement(CASUAL_REPLACEMENTS.get(ending)));
            }
        }
        matcher.appendTail(out);

        Matcher attached = PARTICLE_ATTACHED_ENDING.matcher(out);
        StringBuffer attachedOut = new StringBuffer(out.length());
        while (attached.find()) {
            String subject = attached.group("subject");
            String particle = attached.group("particle");
            String ending = attached.group("ending");
            boolean clearPredicate = ending.endsWith("냐")
                    || Character.UnicodeScript.of(subject.codePointBefore(subject.length()))
                            != Character.UnicodeScript.HANGUL
                    || hasAttachedTopic(subject, particle, out, attached.start());
            if (clearPredicate && !hasNameContext(out, attached.start(), attached.end())) {
                String replacement = subject + particle + CASUAL_REPLACEMENTS.get(ending);
                attached.appendReplacement(attachedOut, Matcher.quoteReplacement(replacement));
            }
        }
        attached.appendTail(attachedOut);
        return attachedOut.toString();
    }

    private static boolean hasNameContext(CharSequence text, int start, int end) {
        return NAME_TITLE.matcher(text).region(0, start).find()
                || NAME_HONORIFIC.matcher(text).region(end, text.length()).lookingAt();
    }

    private static boolean hasAttachedTopic(String subject, String particle, CharSequence text, int start) {
        char last = subject.charAt(subject.length() - 1);
        if (last < '가' || last > '힣' || !(particle.equals("은") || particle.equals("는"))) {
            return false;
        }
        boolean hasFinalConsonant = (last - '가') % 28 != 0;
        // A single Hangul syllable followed by a topic-like syllable can be a surname and given name.
        return hasFinalConsonant == particle.equals("은")
                && (subject.length() > 1 || COMPARATIVE_CONTEXT.matcher(text).region(0, start).find());
    }

    private static String canonicalizeSeparators(String input, String terminalLiteralToken) {
        StringBuilder out = new StringBuilder(input.length() + 8);
        for (int i = 0; i < input.length(); i++) {
            char ch = input.charAt(i);
            if (ch != '\n' && ch != ',') {
                out.append(ch);
                continue;
            }

            while (i + 1 < input.length()
                    && (input.charAt(i + 1) == '\n' || input.charAt(i + 1) == ',' || input.charAt(i + 1) == ' ')) {
                i++;
            }
            trimTrailingSpaces(out);
            if (out.length() > 0) {
                if (!endsWithTerminalPunctuation(out)) {
                    if (isQuestionLike(out)) {
                        out.append('?');
                    } else if (ch == '\n') {
                        if (i + 1 < input.length() || !endsWithTerminalLiteral(out, terminalLiteralToken)) {
                            out.append('.');
                        }
                    } else {
                        out.append(',');
                    }
                }
                out.append(' ');
            }
        }

        return out.toString()
                .replaceAll(" {2,}", " ")
                .replaceAll(" +([,.?!])", "$1")
                .trim();
    }

    private static String normalizeTerminalSpacing(String input) {
        return input
                .replaceAll("([.?!])(?=[\\p{L}\\p{N}_])", "$1 ")
                .replaceAll(" {2,}", " ")
                .trim();
    }

    private static TerminalResult ensureTerminalPunctuation(String input, String terminalLiteralToken) {
        String s = input.trim();
        if (s.isEmpty()) {
            return new TerminalResult("", false);
        }
        while (s.endsWith(",")) {
            s = s.substring(0, s.length() - 1).trim();
        }
        if (endsWithTerminalPunctuation(s) || endsWithTerminalLiteral(s, terminalLiteralToken)) {
            return new TerminalResult(s, false);
        }
        return new TerminalResult(s + (isQuestionLike(s) ? '?' : '.'), true);
    }

    private static boolean endsWithTerminalLiteral(CharSequence text, String terminalLiteralToken) {
        return (terminalLiteralToken != null && text.toString().endsWith(terminalLiteralToken))
                || TERMINAL_INTEGER.matcher(text).find();
    }

    private static boolean endsWithTerminalPunctuation(CharSequence text) {
        int end = text.length() - 1;
        while (end >= 0 && Character.isWhitespace(text.charAt(end))) {
            end--;
        }
        if (end < 0) {
            return false;
        }
        char ch = text.charAt(end);
        return ch == '.' || ch == '?' || ch == '!';
    }

    private static boolean isQuestionLike(CharSequence text) {
        String tail = text.toString().replaceAll("[\\s,]+$", "");
        if (tail.endsWith("?") || tail.matches(".*[가-힣]냐")) {
            return true;
        }
        for (String suffix : QUESTION_SUFFIXES) {
            if (tail.endsWith(suffix)) {
                return true;
            }
        }
        return false;
    }

    private static String restoreProtectedSpans(String text, Map<String, String> protectedSpans) {
        String restored = text;
        for (Map.Entry<String, String> entry : protectedSpans.entrySet()) {
            restored = restored.replace(entry.getKey(), entry.getValue());
        }
        return restored;
    }

    private static List<String> splitMaskedClauses(String masked) {
        if (masked.isBlank()) {
            return List.of();
        }
        List<String> clauses = new ArrayList<>();
        StringBuilder current = new StringBuilder(masked.length());
        for (int i = 0; i < masked.length(); i++) {
            char ch = masked.charAt(i);
            current.append(ch);
            if (ch == '.' || ch == '?' || ch == '!') {
                while (i + 1 < masked.length()) {
                    char next = masked.charAt(i + 1);
                    if (next != '.' && next != '?' && next != '!') {
                        break;
                    }
                    current.append(next);
                    i++;
                }
                String clause = current.toString().trim();
                if (!clause.isEmpty()) {
                    clauses.add(clause);
                }
                current.setLength(0);
            }
        }
        String remainder = current.toString().trim();
        if (!remainder.isEmpty()) {
            clauses.add(remainder);
        }
        return clauses;
    }

    private static PunctuationProfile buildPunctuationProfile(
            String raw, boolean missingTerminal, boolean terminalPunctuationAdded) {
        int fullwidth = 0;
        int commas = 0;
        int newlines = 0;
        for (int i = 0; i < raw.length(); i++) {
            char ch = raw.charAt(i);
            if (ch == '，' || ch == '？' || ch == '！' || ch == '。') {
                fullwidth++;
            }
            if (ch == ',' || ch == '，') {
                commas++;
            }
            if (ch == '\n') {
                newlines++;
            } else if (ch == '\r' && (i + 1 >= raw.length() || raw.charAt(i + 1) != '\n')) {
                newlines++;
            }
        }
        int repeatedRuns = 0;
        Matcher repeated = REPEATED_WHITESPACE.matcher(raw);
        while (repeated.find()) {
            repeatedRuns++;
        }
        return new PunctuationProfile(fullwidth, commas, newlines, repeatedRuns,
                missingTerminal, terminalPunctuationAdded);
    }

    private static void trimTrailingSpaces(StringBuilder out) {
        while (out.length() > 0 && out.charAt(out.length() - 1) == ' ') {
            out.setLength(out.length() - 1);
        }
    }

    private static Map<String, String> casualReplacements() {
        LinkedHashMap<String, String> replacements = new LinkedHashMap<>();
        replacements.put("쎄냐", "세냐");
        replacements.put("쌤", "셈");
        replacements.put("쎔", "셈");
        replacements.put("강하냐", "강한가");
        replacements.put("강해", "강한가");
        replacements.put("강함", "강한가");
        replacements.put("좋냐", "좋은가");
        replacements.put("좋아", "좋은가");
        replacements.put("좋음", "좋은가");
        replacements.put("조음", "좋은가");
        replacements.put("조아", "좋은가");
        replacements.put("낫냐", "나은가");
        replacements.put("나아", "나은가");
        replacements.put("나음", "나은가");
        replacements.put("우세하냐", "우세한가");
        replacements.put("우세해", "우세한가");
        replacements.put("우세함", "우세한가");
        replacements.put("유리하냐", "유리한가");
        replacements.put("유리해", "유리한가");
        replacements.put("유리함", "유리한가");
        return Collections.unmodifiableMap(replacements);
    }

    public record NormalizedQuery(
            String raw,
            String normalized,
            List<String> clauses,
            Map<String, String> protectedSpans,
            PunctuationProfile punctuationProfile) {
        public NormalizedQuery {
            normalized = normalized == null ? "" : normalized;
            clauses = clauses == null ? List.of() : List.copyOf(clauses);
            protectedSpans = protectedSpans == null
                    ? Map.of()
                    : Collections.unmodifiableMap(new LinkedHashMap<>(protectedSpans));
        }
    }

    public record PunctuationProfile(
            int fullwidthPunctuationCount,
            int commaCount,
            int newlineCount,
            int repeatedWhitespaceRunCount,
            boolean missingTerminalPunctuation,
            boolean terminalPunctuationAdded) {
    }

    private record ProtectionRule(Pattern pattern, boolean stripTrailingPunctuation, boolean preserveUnpunctuatedTail) {
    }

    private record Candidate(int start, int end, int ruleIndex) {
    }

    private record Protection(String maskedText, LinkedHashMap<String, String> spans, String terminalLiteralToken) {
    }

    private record TerminalResult(String text, boolean added) {
    }
}
