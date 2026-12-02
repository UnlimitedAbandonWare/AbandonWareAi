package com.example.lms.search;

import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.trace.SafeRedactor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.context.properties.bind.Bindable;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import java.text.Normalizer;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;


import org.springframework.context.annotation.Primary; // + @Primary import 추가

@Primary // + 모호성 있을 때 기본 선택

@Component
public class TypoNormalizer {

    private static final Logger log = LoggerFactory.getLogger(TypoNormalizer.class);

    private static final Pattern PROPER_NOUN_TITLE = Pattern.compile(
            "(?<![\\p{L}\\p{N}])(?:배우|성우|가수|작가|번역가|선수|감독|기자|교수|박사|대표|회장|연구원|위원|의사|교사|강사|변호사|아나운서|팀장|사장|장관)(?:님)?\\h+[\\p{L}\\p{N}·]{2,30}(?:씨|님)?",
            Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern HANGUL_REPEATED_CHAR = Pattern.compile("([가-힣])\\1{2,}");
    private static final Pattern LATIN_REPEATED_CHAR = Pattern.compile("([A-Za-z])\\1{2,}");
    private static final Pattern COMPAT_JAMO_REPEATED_CHAR = Pattern.compile("([ㄱ-ㅎㅏ-ㅣ])\\1{1,}");
    private static final Pattern COMPAT_JAMO_SPACE = Pattern.compile("(?<=[ㄱ-ㅎㅏ-ㅣ])\\h+(?=[ㄱ-ㅎㅏ-ㅣ])");
    private static final Pattern PROTECTED_PLACEHOLDER = Pattern.compile("kqnp[0-9a-f]+x");
    private static final String COMPAT_INITIALS = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ";
    private static final String COMPAT_VOWELS = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ";
    private static final String COMPAT_FINALS = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ";
    private static final Pattern ZERO_WIDTH = Pattern.compile("[\u200B\u200C\u200D\uFEFF]");
    private static final Pattern UNICODE_DASHES = Pattern.compile("[\u2010\u2011\u2012\u2013\u2014\u2212]");
    private static final Map<String, String> DEFAULT_REPLACEMENTS = defaultReplacements();

    private final Map<String, String> map;

    public TypoNormalizer(Environment env) {
        Map<String, String> m = new HashMap<>();

        // 1) YAML/Properties 트리 바인딩 (가장 표준)
        try {
            Map<String, String> bound = Binder.get(env)
                    .bind("query-hygiene.typo-map", Bindable.mapOf(String.class, String.class))
                    .orElseGet(Collections::emptyMap);
            m.putAll(bound);
        } catch (Exception ex) {
            log.warn("Typo map bind failed (tree). Proceeding with fallbacks. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(ex)), messageLength(ex));
        }

        // 2) 평탄키(단일 문자열)로 들어온 경우 대비: JSON 또는 'a:b,b:c' 포맷도 허용
        if (m.isEmpty()) {
            String raw = env.getProperty("query-hygiene.typo-map");
            if (raw != null && !raw.isBlank()) {
                String s = raw.trim();
                try {
                    if (s.startsWith("{") && s.endsWith("}")) {
                        // JSON 오브젝트 문자열
                        // Jackson이 클래스패스에 있으므로 사용 가능 (spring-boot-starter-web/actuator 등)
                        com.fasterxml.jackson.databind.ObjectMapper om = new com.fasterxml.jackson.databind.ObjectMapper();
                        @SuppressWarnings("unchecked")
                        Map<String, String> json = om.readValue(s, new com.fasterxml.jackson.core.type.TypeReference<Map<String, String>>() {});
                        m.putAll(json);
                    } else {
                        // 콤마 구분 '키:값,키:값' 형식
                        for (String pair : s.split(",")) {
                            String[] kv = pair.split(":", 2);
                            if (kv.length == 2) {
                                String k = kv[0].trim();
                                String v = kv[1].trim();
                                if (!k.isEmpty() && !v.isEmpty()) m.put(k, v);
                            }
                        }
                    }
                } catch (Exception ex) {
                    log.warn("Typo map parse failed (rawHash={} rawLength={}). errorHash={} errorLength={}",
                            SafeRedactor.hashValue(raw),
                            raw.length(),
                            SafeRedactor.hashValue(messageOf(ex)), messageLength(ex));
                }
            }
        }

        // 불변 + NPE 방지
        this.map = Collections.unmodifiableMap(m);
        log.info("TypoNormalizer loaded {} entries", this.map.size());
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }

    public String normalize(String q) {
        return normalizeWithConfiguredMap(q, map);
    }

    public static String normalizeDeterministically(String q) {
        return normalizeWithConfiguredMap(q, Map.of());
    }

    private static String normalizeWithConfiguredMap(String q, Map<String, String> configuredMap) {
        if (q == null || q.isBlank()) return q;

        KoreanQueryNormalizer.NormalizedQuery protectionProbe = KoreanQueryNormalizer.normalize(q);
        QueryHygieneFilter.MaskedText masked = maskProtectedAndProperNounSpans(q, protectionProbe);
        String work = masked.text();
        work = COMPAT_JAMO_SPACE.matcher(work).replaceAll("");
        work = composeCompatibilityJamo(work);
        work = Normalizer.normalize(work, Normalizer.Form.NFC);
        work = ZERO_WIDTH.matcher(work).replaceAll("");
        work = UNICODE_DASHES.matcher(work).replaceAll("-");
        // Composition can expose standalone tokens that were absent from the first probe.
        var composedProtection = KoreanQueryNormalizer.normalize(work).protectedSpans();
        var composedMask = QueryHygieneFilter.maskProtectedSpans(work, composedProtection);
        work = composedMask.text();
        work = applyReplacementMap(work, configuredMap, false);
        work = collapseRepeatedCharacters(work);
        work = applyReplacementMap(work, DEFAULT_REPLACEMENTS, true);
        work = collapseRepeatedCharacters(work);

        work = QueryHygieneFilter.restoreProtectedSpans(work, composedMask.tokensByPlaceholder());
        String prenormalized = QueryHygieneFilter.restoreProtectedSpans(work, masked.tokensByPlaceholder());
        return KoreanQueryNormalizer.normalize(prenormalized).normalized();
    }

    private static QueryHygieneFilter.MaskedText maskProtectedAndProperNounSpans(
            String raw,
            KoreanQueryNormalizer.NormalizedQuery protectionProbe) {
        List<Span> protectedSpans = new ArrayList<>();
        int cursor = 0;
        for (String spanText : protectionProbe.protectedSpans().values()) {
            if (spanText == null || spanText.isEmpty()) {
                continue;
            }
            Matcher match = QueryHygieneFilter.protectedSpanMatcher(raw, spanText);
            if (match.find(cursor)) {
                protectedSpans.add(new Span(match.start(), match.end(), spanText));
                cursor = match.end();
            }
        }

        List<Span> all = new ArrayList<>(protectedSpans);
        Matcher properNouns = PROPER_NOUN_TITLE.matcher(raw);
        while (properNouns.find()) {
            Span candidate = new Span(properNouns.start(), properNouns.end(), properNouns.group());
            if (!overlapsAny(protectedSpans, candidate)) {
                all.add(candidate);
            }
        }
        all.sort(Comparator.comparingInt(Span::start).thenComparingInt(Span::end));

        LinkedHashMap<String, String> ordered = new LinkedHashMap<>();
        int lastEnd = -1;
        int index = 0;
        for (Span span : all) {
            if (span.start() < lastEnd) {
                continue;
            }
            ordered.put("span" + index++, span.text());
            lastEnd = span.end();
        }
        return QueryHygieneFilter.maskProtectedSpans(raw, ordered);
    }

    private static boolean overlapsAny(List<Span> spans, Span candidate) {
        for (Span span : spans) {
            if (span.start() < candidate.end() && candidate.start() < span.end()) {
                return true;
            }
        }
        return false;
    }

    private static int finalClusterIndex(char first, char second) {
        char cluster = switch ("" + first + second) {
            case "ㄱㅅ" -> 'ㄳ';
            case "ㄴㅈ" -> 'ㄵ';
            case "ㄴㅎ" -> 'ㄶ';
            case "ㄹㄱ" -> 'ㄺ';
            case "ㄹㅁ" -> 'ㄻ';
            case "ㄹㅂ" -> 'ㄼ';
            case "ㄹㅅ" -> 'ㄽ';
            case "ㄹㅌ" -> 'ㄾ';
            case "ㄹㅍ" -> 'ㄿ';
            case "ㄹㅎ" -> 'ㅀ';
            case "ㅂㅅ" -> 'ㅄ';
            default -> '\0';
        };
        return cluster == '\0' ? 0 : COMPAT_FINALS.indexOf(cluster);
    }

    private static String composeCompatibilityJamo(String input) {
        StringBuilder out = new StringBuilder(input.length());
        int i = 0;
        while (i < input.length()) {
            int lead = COMPAT_INITIALS.indexOf(input.charAt(i));
            if (lead >= 0 && i + 1 < input.length()) {
                int vowel = COMPAT_VOWELS.indexOf(input.charAt(i + 1));
                if (vowel >= 0) {
                    int tail = 0;
                    int consumed = 2;
                    if (i + 2 < input.length()) {
                        int tailIndex = COMPAT_FINALS.indexOf(input.charAt(i + 2));
                        int clusterIndex = i + 3 < input.length()
                                ? finalClusterIndex(input.charAt(i + 2), input.charAt(i + 3))
                                : 0;
                        boolean nextIsVowel = i + 3 < input.length()
                                && COMPAT_VOWELS.indexOf(input.charAt(i + 3)) >= 0;
                        boolean vowelAfterCluster = i + 4 < input.length()
                                && COMPAT_VOWELS.indexOf(input.charAt(i + 4)) >= 0;
                        if (clusterIndex > 0 && !vowelAfterCluster) {
                            tail = clusterIndex;
                            consumed = 4;
                        } else if (tailIndex > 0 && !nextIsVowel) {
                            tail = tailIndex;
                            consumed = 3;
                        }
                    }
                    out.append((char) (0xAC00 + ((lead * 21) + vowel) * 28 + tail));
                    i += consumed;
                    continue;
                }
            }
            out.append(input.charAt(i));
            i++;
        }
        return out.toString();
    }

    private static String collapseRepeatedCharacters(String input) {
        Matcher placeholders = PROTECTED_PLACEHOLDER.matcher(input);
        StringBuilder out = new StringBuilder(input.length());
        int cursor = 0;
        while (placeholders.find()) {
            out.append(collapseRepeatedCharacterSegment(input, cursor, placeholders.start()));
            out.append(placeholders.group());
            cursor = placeholders.end();
        }
        out.append(collapseRepeatedCharacterSegment(input, cursor, input.length()));
        return out.toString();
    }

    private static String collapseRepeatedCharacterSegment(String input, int start, int end) {
        String segment = input.substring(start, end);
        String collapsed = HANGUL_REPEATED_CHAR.matcher(segment).replaceAll("$1");
        collapsed = LATIN_REPEATED_CHAR.matcher(collapsed).replaceAll("$1$1");
        return COMPAT_JAMO_REPEATED_CHAR.matcher(collapsed).replaceAll("$1");
    }

    private static String applyReplacementMap(String input, Map<String, String> replacements, boolean ignoreCase) {
        if (input == null || input.isEmpty() || replacements == null || replacements.isEmpty()) {
            return input;
        }
        List<Map.Entry<String, String>> entries = new ArrayList<>(replacements.entrySet());
        entries.sort((a, b) -> {
            int byLength = Integer.compare(b.getKey().length(), a.getKey().length());
            return byLength != 0 ? byLength : a.getKey().compareTo(b.getKey());
        });

        String result = input;
        for (Map.Entry<String, String> entry : entries) {
            String key = entry.getKey();
            String value = entry.getValue();
            if (key == null || key.isBlank() || value == null) {
                continue;
            }
            Pattern pattern = replacementPattern(key, ignoreCase);
            result = pattern.matcher(result).replaceAll(Matcher.quoteReplacement(value));
        }
        return result;
    }

    private static Pattern replacementPattern(String key, boolean ignoreCase) {
        int first = key.codePointAt(0);
        int last = key.codePointBefore(key.length());
        boolean leftWordEdge = Character.isLetterOrDigit(first) || first == '_';
        boolean rightWordEdge = Character.isLetterOrDigit(last) || last == '_';
        String regex = (leftWordEdge ? "(?<![\\p{L}\\p{N}_])" : "")
                + Pattern.quote(key)
                + (rightWordEdge ? "(?![\\p{L}\\p{N}_])" : "");
        int flags = Pattern.UNICODE_CHARACTER_CLASS;
        if (ignoreCase) {
            flags |= Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE;
        }
        return Pattern.compile(regex, flags);
    }

    private static Map<String, String> defaultReplacements() {
        LinkedHashMap<String, String> replacements = new LinkedHashMap<>();
        replacements.put("데이타 베이스", "데이터베이스");
        replacements.put("데이터 베이스", "데이터베이스");
        replacements.put("머신 러닝", "머신러닝");
        replacements.put("딥 러닝", "딥러닝");
        replacements.put("인공 지능", "인공지능");
        replacements.put("챗 지피티", "챗GPT");
        replacements.put("chat gpt", "ChatGPT");
        replacements.put("open ai", "OpenAI");
        replacements.put("무엇임", "무엇인가");
        replacements.put("뭐임", "무엇인가");
        replacements.put("머임", "무엇인가");
        replacements.put("어떰", "어떤가");
        replacements.put("어디임", "어디인가");
        replacements.put("언제임", "언제인가");
        replacements.put("누구임", "누구인가");
        replacements.put("얼마임", "얼마인가");
        replacements.put("머가", "뭐가");
        replacements.put("조음", "좋음");
        replacements.put("조아", "좋아");
        replacements.put("쎄요", "세요");
        replacements.put("쎄다", "세다");
        replacements.put("쌔요", "세요");
        replacements.put("강햐", "강해");
        replacements.put("쫌", "좀");
        replacements.put("진짜루", "진짜로");
        replacements.put("정말루", "정말로");
        replacements.put("데이타", "데이터");
        replacements.put("알고리듬", "알고리즘");
        replacements.put("프로그램밍", "프로그래밍");
        replacements.put("컴퓨타", "컴퓨터");
        replacements.put("네트워끄", "네트워크");
        replacements.put("챗지피티", "챗GPT");
        replacements.put("오픈에이아이", "OpenAI");
        return Collections.unmodifiableMap(replacements);
    }

    private record Span(int start, int end, String text) {
    }
}
