package com.example.lms.util;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;



/**
 * 모호하거나 일관성 없는 제품명, 검색어를 표준화된 형식으로 정규화하는 유틸리티 클래스.
 *
 * <p>이 클래스는 두 단계의 정규화 로직을 수행합니다:</p>
 * <ol>
 * <li><b>전체 질의 정규화 (Full Query Normalization):</b>
 * 사용자의 입력 전체가 알려진 별칭(예: "k8 plus")과 일치할 경우, 검색 정확도를 높이기 위해
 * 미리 정의된 구체적인 검색어(예: "\"K8 Plus\" 미니PC")로 완전히 대체합니다.
 * 이 방식은 특히 의미가 중복되는 검색어에 효과적입니다.</li>
 * <li><b>부분 문자열 정규화 (Substring Normalization):</b>
 * 내부적으로 보유한 규칙 맵을 이용해 특정 부분 문자열을 표준화합니다.
 * 예: "win11" → "Windows 11", "i9" → "Core i9" 등.</li>
 * </ol>
 */
public final class ProductAliasNormalizer {

    private static final System.Logger LOG = System.getLogger(ProductAliasNormalizer.class.getName());

    private static final Pattern VERSION_SPAN = Pattern.compile(
            "(?<![A-Za-z0-9_.])[vV]?\\d+\\.\\d+(?:\\.\\d+){0,2}"
                    + "(?:-[0-9A-Za-z-]+(?:\\.[0-9A-Za-z-]+)*)?"
                    + "(?:\\+[0-9A-Za-z-]+(?:\\.[0-9A-Za-z-]+)*)?(?![A-Za-z0-9])");
    private static final Pattern ASCII_IDENTIFIER = Pattern.compile(
            "[A-Za-z][A-Za-z0-9]*(?:[-_+/@:.][A-Za-z0-9]+)*");
    private static final List<String> HANGUL_PARTICLES = List.of(
            "에서는", "으로", "입니다", "이나", "이고", "이며", "인가", "이란", "이라",
            "부터", "까지", "보다", "처럼", "하고", "에서", "에게", "한테", "께서",
            "은", "는", "이", "가", "을", "를", "의", "에", "도", "만", "와", "과",
            "랑", "나", "로", "라", "임");

    private static final Map<String, String> FULL_QUERY_ALIASES;
    private static final Map<String, String> SUBSTRING_ALIASES;

    static {
        Map<String, String> fq = new LinkedHashMap<>();
        fq.put("k8 plus", "\"K8 Plus\" 미니PC");
        fq.put("win11 pro", "Windows 11 Pro");
        fq.put("win11", "Windows 11");
// [ADD] Galaxy Z Fold 7 관련
fq.put("fold 7", "Galaxy Z Fold 7");
fq.put("fold7", "Galaxy Z Fold 7");
fq.put("galaxy fold 7", "Galaxy Z Fold 7");
fq.put("갤럭시 z 폴드7", "갤럭시 Z 폴드7");
fq.put("갤럭시 z 폴드 7", "갤럭시 Z 폴드7");
fq.put("폴드7", "갤럭시 Z 폴드7");
fq.put("폴드 7", "갤럭시 Z 폴드7");
// [ADD] Galaxy Z Flip 7
fq.put("flip 7", "Galaxy Z Flip 7");
fq.put("플립7", "갤럭시 Z 플립7");
fq.put("플립 7", "갤럭시 Z 플립7");
// [ADD] Galaxy S25
fq.put("s25", "Galaxy S25");
fq.put("갤럭시 s25", "Galaxy S25");
// [ADD] iPhone 17+
fq.put("아이폰 17", "iPhone 17");
fq.put("아이폰17", "iPhone 17");

        // [EXT] classpath: /product-aliases-full.properties 로부터 추가/오버라이드 허용
        loadFromProperties("/product-aliases-full.properties", fq);

        FULL_QUERY_ALIASES = Collections.unmodifiableMap(fq);

        Map<String, String> sub = new LinkedHashMap<>();
        sub.put("(?i)\\bwin11(?![A-Za-z0-9_])", "Windows 11");
        sub.put("(?i)\\bwin10(?![A-Za-z0-9_])", "Windows 10");
        sub.put("(?i)\\bintel\\s*i9(?![A-Za-z0-9_])", "Intel Core i9");
        sub.put("(?i)\\bi9(?![A-Za-z0-9_])", "Core i9");
        sub.put("(?i)\\bi7(?![A-Za-z0-9_])", "Core i7");
        sub.put("(?i)\\bryzen(?![A-Za-z0-9_])", "Ryzen"); // 오타 보정
// [ADD] Fold/Flip 부분 문자열 정규화
sub.put("(?i)\\bfold\\s*7(?![A-Za-z0-9_])", "Galaxy Z Fold 7");
sub.put("폴드\\s*7", "갤럭시 Z 폴드7");
sub.put("(?i)\\bflip\\s*7(?![A-Za-z0-9_])", "Galaxy Z Flip 7");
sub.put("플립\\s*7", "갤럭시 Z 플립7");
// [ADD] S25
sub.put("(?i)\\bs\\s*25(?![A-Za-z0-9_])", "Galaxy S25");
// [ADD] iPhone 17+
sub.put("(?i)\\biphone\\s*(1[7-9])(?![A-Za-z0-9_])", "iPhone $1");
sub.put("아이폰\\s*(1[7-9])", "iPhone $1");
sub.put("(?i)\\bgpt\\s*-?\\s*6\\.2(?![A-Za-z0-9_])", "GPT-6.2");
sub.put("(?i)\\blangchain\\s*4j\\s*1\\.0\\.1(?![A-Za-z0-9_])", "LangChain4j 1.0.1");

                // [EXT] classpath: /product-aliases-substring.properties 로부터 추가/오버라이드 허용
        loadFromProperties("/product-aliases-substring.properties", sub);

        SUBSTRING_ALIASES = Collections.unmodifiableMap(sub);
    }

    private ProductAliasNormalizer() {}

    /** 주어진 입력을 정규화하여 반환합니다. */
    public static String normalize(String input) {
        if (input == null) return "";
        // 1단계: 전체 질의 정규화 시도
        String trimmedLower = input.trim().toLowerCase(Locale.ROOT);
        String fullMatch = FULL_QUERY_ALIASES.get(trimmedLower);
        if (fullMatch != null) {
            return fullMatch; // 특정 검색어로 완전히 대체
        }

        // 2단계: 부분 문자열 정규화 수행
        String output = input;
        for (Map.Entry<String, String> entry : SUBSTRING_ALIASES.entrySet()) {
            output = applySubstringRule(output, entry.getKey(), entry.getValue());
        }
        return output;
    }

    private static String applySubstringRule(String input, String regex, String replacement) {
        Matcher matcher;
        try {
            matcher = Pattern.compile(regex).matcher(input);
        } catch (RuntimeException invalidRule) {
            return input;
        }

        StringBuffer output = new StringBuffer(input.length());
        while (matcher.find()) {
            String original = matcher.group();
            String expanded;
            try {
                expanded = expandReplacement(matcher, replacement);
            } catch (RuntimeException invalidReplacement) {
                expanded = original;
            }
            String next = isSafeReplacement(input, matcher.start(), matcher.end(), expanded)
                    ? expanded
                    : original;
            matcher.appendReplacement(output, Matcher.quoteReplacement(next));
        }
        matcher.appendTail(output);
        return output.toString();
    }

    private static String expandReplacement(Matcher matcher, String replacement) {
        StringBuilder expanded = new StringBuilder(replacement.length());
        for (int i = 0; i < replacement.length(); i++) {
            char ch = replacement.charAt(i);
            if (ch == '$' && i + 1 < replacement.length()
                    && Character.isDigit(replacement.charAt(i + 1))) {
                int groupIndex = replacement.charAt(i + 1) - '0';
                String group = matcher.group(groupIndex);
                if (group != null) {
                    expanded.append(group);
                }
                i++;
            } else {
                expanded.append(ch);
            }
        }
        return expanded.toString();
    }

    private static boolean isSafeReplacement(String input, int start, int end, String replacement) {
        if (!hasSafeLeftBoundary(input, start) || !hasSafeRightBoundary(input, end)) {
            return false;
        }
        for (ProtectedSpan span : collectProtectedSpans(input)) {
            if (span.end() <= start || span.start() >= end) {
                continue;
            }
            boolean containedInMatch = span.start() >= start && span.end() <= end;
            if (span.hard()) {
                if (!containedInMatch || !replacement.contains(span.text())) {
                    return false;
                }
            } else if (!containedInMatch) {
                return false;
            }
        }
        return true;
    }

    private static boolean hasSafeLeftBoundary(String input, int start) {
        if (start <= 0) {
            return true;
        }
        return !isAsciiWordOrJoiner(input.charAt(start - 1));
    }

    private static boolean hasSafeRightBoundary(String input, int end) {
        if (end >= input.length()) {
            return true;
        }
        char next = input.charAt(end);
        if (isAsciiWordOrJoiner(next)) {
            return false;
        }
        if (isHangul(next)) {
            return startsWithHangulParticle(input, end);
        }
        return true;
    }

    private static boolean startsWithHangulParticle(String input, int index) {
        for (String particle : HANGUL_PARTICLES) {
            if (input.startsWith(particle, index)) {
                return true;
            }
        }
        return false;
    }

    private static boolean isAsciiWordOrJoiner(char ch) {
        return (ch >= 'A' && ch <= 'Z')
                || (ch >= 'a' && ch <= 'z')
                || (ch >= '0' && ch <= '9')
                || ch == '_' || ch == '-' || ch == '.' || ch == '+' || ch == '/' || ch == '@' || ch == ':';
    }

    private static boolean isHangul(char ch) {
        return (ch >= '\uAC00' && ch <= '\uD7A3')
                || (ch >= '\u1100' && ch <= '\u11FF')
                || (ch >= '\u3130' && ch <= '\u318F');
    }

    private static List<ProtectedSpan> collectProtectedSpans(String input) {
        List<ProtectedSpan> spans = new ArrayList<>();
        Matcher versions = VERSION_SPAN.matcher(input);
        while (versions.find()) {
            spans.add(new ProtectedSpan(versions.start(), versions.end(), true, versions.group()));
        }
        Matcher identifiers = ASCII_IDENTIFIER.matcher(input);
        while (identifiers.find()) {
            String token = identifiers.group();
            if (isHighIntegrityAsciiToken(token)) {
                spans.add(new ProtectedSpan(identifiers.start(), identifiers.end(), false, token));
            }
        }
        return spans;
    }

    private static boolean isHighIntegrityAsciiToken(String token) {
        boolean letter = false;
        boolean digit = false;
        boolean separator = false;
        boolean lowerToUpper = false;
        int upper = 0;
        int lower = 0;
        char previous = 0;
        for (int i = 0; i < token.length(); i++) {
            char ch = token.charAt(i);
            if (Character.isLetter(ch)) {
                letter = true;
                if (Character.isUpperCase(ch)) {
                    upper++;
                    if (i > 0 && Character.isLowerCase(previous)) {
                        lowerToUpper = true;
                    }
                } else if (Character.isLowerCase(ch)) {
                    lower++;
                }
            } else if (Character.isDigit(ch)) {
                digit = true;
            } else {
                separator = true;
            }
            previous = ch;
        }
        boolean acronym = upper >= 2 && lower == 0;
        return (letter && digit) || (separator && letter) || lowerToUpper || acronym;
    }

    private record ProtectedSpan(int start, int end, boolean hard, String text) {
    }


    /**
     * classpath 상의 properties 파일에서 alias를 읽어 target 맵에 병합한다.
     *
     * - key=value 형식
     * - 동일 key가 이미 있으면 덮어쓰지 않고 유지
     */
    private static void loadFromProperties(String resourcePath, Map<String, String> target) {
        java.io.InputStream in = null;
        try {
            in = ProductAliasNormalizer.class.getResourceAsStream(resourcePath);
            if (in == null) {
                return;
            }
            java.util.Properties props = new java.util.Properties();
            props.load(in);
            for (String name : props.stringPropertyNames()) {
                String key = name == null ? null : name.trim();
                String value = props.getProperty(name);
                if (key == null || key.isEmpty() || value == null) {
                    continue;
                }
                String v = value.trim();
                if (v.isEmpty()) {
                    continue;
                }
                // 기존 값 보존
                target.putIfAbsent(key, v);
            }
        } catch (Exception ignore) {
            LOG.log(System.Logger.Level.DEBUG,
                    "Product alias properties load skipped resource=" + resourcePath);
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (Exception ex) {
                    LOG.log(System.Logger.Level.DEBUG,
                            "Product alias properties cleanup skipped stage=close_stream errorType="
                                    + ex.getClass().getSimpleName());
                }
            }
        }
    }

}
