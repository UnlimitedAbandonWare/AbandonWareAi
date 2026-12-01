package com.example.lms.config.alias;

import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import com.example.lms.trace.SafeRedactor;
import org.springframework.stereotype.Component;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import com.acme.aicore.domain.ports.LightweightNlpPort;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import java.time.Duration;

/**
 * NineTileAliasCorrector - context-aware alias normalizer (9 tiles).
 * Overlay-safe: returns original text if confidence is low or no rule matches.
 */
@Component
public class NineTileAliasCorrector {
    public static final List<String> TILES = Arrays.asList("animals","games","finance","science","law","media","tech","health","misc");
    private final Map<String, Map<String,String>> tileDict = new ConcurrentHashMap<>();
    private static final Logger log = LoggerFactory.getLogger(NineTileAliasCorrector.class);

    private static final Pattern TECHNICAL_IDENTIFIER = Pattern.compile(
            "[A-Za-z][A-Za-z0-9]*(?:[-_+/@:.][A-Za-z0-9]+)*"
                    + "|(?<![A-Za-z0-9_.])[vV]?\\d+\\.\\d+(?:\\.\\d+){0,2}"
                    + "(?:-[0-9A-Za-z-]+(?:\\.[0-9A-Za-z-]+)*)?"
                    + "(?:\\+[0-9A-Za-z-]+(?:\\.[0-9A-Za-z-]+)*)?(?![A-Za-z0-9])");
    private static final Pattern TITLED_PROPER_NOUN = Pattern.compile(
            "(?:배우|성우|가수|작가|번역가|선수|감독|기자|교수|박사)(?:님)?\\s+[가-힣]{2,4}");
    private static final List<String> HANGUL_PARTICLES = List.of(
            "에서는", "으로", "입니다", "이나", "이고", "이며", "인가", "이란", "이라",
            "부터", "까지", "보다", "처럼", "하고", "에서", "에게", "한테", "께서",
            "은", "는", "이", "가", "을", "를", "의", "에", "도", "만", "와", "과",
            "랑", "나", "로", "라", "임");
    private static final List<String> GAME_CONTEXT_CUES = List.of(
            "원신", "genshin", "스커크", "캐릭터", "스킬", "파티", "성유물", "가챠", "마비카", "베스나");
    private static final List<String> ANIMAL_CONTEXT_CUES = List.of(
            "동물", "냄새", "펫", "skunk", "야생", "애완");
    private static final List<String> PROTECTED_ENTITY_TERMS = List.of(
            "스커크", "스컹크", "마비카", "마키바", "베스나",
            "Skirk", "skirk", "Mavuika", "mavuika", "Vesna", "vesna");

    @Autowired(required = false)
    private LightweightNlpPort lightweightNlp;

    @Value("${alias.thumbnail.enabled:true}")
    private boolean thumbnailEnabled;

    @Value("${alias.thumbnail.max-chars:256}")
    private int thumbnailMaxChars = 256;

    @Value("${alias.thumbnail.timeout-ms:1000}")
    private long thumbnailTimeoutMs = 1000L;


    @Autowired(required = false)
@Qualifier("virtualPointService")
private Object virtualPointService; // optional

    public NineTileAliasCorrector() {
	    Map<String,String> animals = new HashMap<>();
	    // Do NOT force "스커크" -> "스컹크" here. It is frequently a Genshin proper noun.
	    // Keep animal corrections strictly animal-related.

	    Map<String,String> games = new HashMap<>();
	    // Game tile reverse-corrections (prevent animal drift)
	    games.put("스컹크", "스커크");
	    games.put("마키바", "마비카");
	    tileDict.put("animals", animals);
	    tileDict.put("games", games);
    }

        public String correct(String text, Locale locale, Map<String, Object> context) {
        if (text == null || text.isBlank()) {
            return text;
        }
        String ruleBased = applyRuleBasedAlias(text, locale, context);
        return maybeRewriteWithMiniLlm(ruleBased, locale, context);
    }

    private String applyRuleBasedAlias(String text, Locale locale, Map<String, Object> context) {
        if (text == null || text.isBlank()) return text;
        double[] w = new double[TILES.size()];
        Arrays.fill(w, 1.0 / TILES.size());

	    String rawHint = context != null ? Objects.toString(context.getOrDefault("vp.topTile", context.get("intent.domain")), "") : "";
	    String hint = normalizeHintToTile(rawHint, text);
	    int hi = TILES.indexOf(hint);
        if (hi >= 0) {
            Arrays.fill(w, 0.05);
            w[hi] = 0.6;
        }

        String bestTile = null;
        double bestScore = 0.0;
        for (int i=0;i<TILES.size();i++) {
            String tile = TILES.get(i);
            Map<String,String> dict = tileDict.get(tile);
            if (dict == null) continue;
            boolean tileMatches = false;
            for (String from : dict.keySet()) {
                if (!findEligibleOccurrences(text, from, tile).isEmpty()) {
                    tileMatches = true;
                    break;
                }
            }
            if (tileMatches && w[i] > bestScore) {
                bestTile = tile;
                bestScore = w[i];
            }
        }
        if (bestTile == null || bestScore < 0.2) return text;

        Map<String, String> dict = tileDict.get(bestTile);
        if (dict == null || dict.isEmpty()) return text;
        List<Map.Entry<String, String>> entries = new ArrayList<>(dict.entrySet());
        entries.sort((left, right) -> {
            int lengthOrder = Integer.compare(right.getKey().length(), left.getKey().length());
            return lengthOrder != 0 ? lengthOrder : left.getKey().compareTo(right.getKey());
        });
        String out = text;
        for (Map.Entry<String, String> entry : entries) {
            out = replaceEligibleOccurrences(out, entry.getKey(), entry.getValue(), bestTile);
        }
        return out;
    }

    private static List<int[]> findEligibleOccurrences(String text, String needle, String tile) {
        List<int[]> occurrences = new ArrayList<>();
        if (text == null || needle == null || needle.isEmpty()) {
            return occurrences;
        }
        int cursor = 0;
        while (cursor <= text.length()) {
            int index = text.indexOf(needle, cursor);
            if (index < 0) {
                break;
            }
            int end = index + needle.length();
            if (hasSafeAliasBoundaries(text, index, end)
                    && contextAllowsAlias(text, index, tile, needle)) {
                occurrences.add(new int[]{index, end});
            }
            cursor = Math.max(end, index + 1);
        }
        return occurrences;
    }

    private static String replaceEligibleOccurrences(String text, String needle, String replacement, String tile) {
        List<int[]> occurrences = findEligibleOccurrences(text, needle, tile);
        if (occurrences.isEmpty()) {
            return text;
        }
        StringBuilder out = new StringBuilder(text.length());
        int cursor = 0;
        for (int[] occurrence : occurrences) {
            out.append(text, cursor, occurrence[0]).append(replacement);
            cursor = occurrence[1];
        }
        out.append(text, cursor, text.length());
        return out.toString();
    }

    private static boolean hasSafeAliasBoundaries(String text, int start, int end) {
        if (start > 0) {
            char previous = text.charAt(start - 1);
            if (isAsciiWordOrJoiner(previous) || isHangul(previous)) {
                return false;
            }
        }
        if (end >= text.length()) {
            return true;
        }
        char next = text.charAt(end);
        if (isAsciiWordOrJoiner(next)) {
            return false;
        }
        if (isHangul(next)) {
            return startsWithHangulParticle(text, end);
        }
        return true;
    }

    private static boolean startsWithHangulParticle(String text, int index) {
        for (String particle : HANGUL_PARTICLES) {
            if (text.startsWith(particle, index)) {
                return true;
            }
        }
        return false;
    }

    private static boolean contextAllowsAlias(String text, int occurrenceStart, String tile, String needle) {
        if (!"games".equals(tile) || !"스컹크".equals(needle)) {
            return true;
        }
        int animalDistance = nearestCueDistance(text, occurrenceStart, ANIMAL_CONTEXT_CUES);
        int gameDistance = nearestCueDistance(text, occurrenceStart, GAME_CONTEXT_CUES);
        return animalDistance < 0 || (gameDistance >= 0 && gameDistance <= animalDistance);
    }

    private static int nearestCueDistance(String text, int pivot, List<String> cues) {
        if (text == null || cues == null) {
            return -1;
        }
        String lower = text.toLowerCase(Locale.ROOT);
        int best = -1;
        for (String cue : cues) {
            String needle = cue.toLowerCase(Locale.ROOT);
            int cursor = 0;
            while (cursor <= lower.length()) {
                int index = lower.indexOf(needle, cursor);
                if (index < 0) {
                    break;
                }
                int distance = Math.abs(index - pivot);
                if (best < 0 || distance < best) {
                    best = distance;
                }
                cursor = index + Math.max(1, needle.length());
            }
        }
        return best;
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

    /**
     * Normalize domain/tile hints to a valid tile id.
     * The metadata may include domain labels (e.g., GENSHIN/GAME/IT_KNOWLEDGE) rather than exact tile ids.
     */
    private static String normalizeHintToTile(String rawHint, String text) {
        String h = rawHint == null ? "" : rawHint.strip();
        if (!h.isEmpty()) {
            String lower = h.toLowerCase(Locale.ROOT);
            if (TILES.contains(lower)) return lower;

            String u = h.toUpperCase(Locale.ROOT);
            if (u.contains("GENSHIN") || u.contains("GAME") || u.contains("SUBCULTURE")) return "games";
            if (u.contains("LIVING") || u.contains("ANIMAL") || u.contains("PET")) return "animals";
            if (u.contains("FINANCE") || u.contains("STOCK") || u.contains("ECON")) return "finance";
            if (u.contains("SCI") || u.contains("MATH")) return "science";
            if (u.contains("LAW") || u.contains("REGULATION")) return "law";
            if (u.contains("MEDIA") || u.contains("ENT") || u.contains("NEWS") || u.contains("CULTURE")) return "media";
            if (u.contains("TECH") || u.contains("IT") || u.contains("DEV") || u.contains("CODE") || u.contains("DEVICE")) return "tech";
            if (u.contains("HEALTH") || u.contains("MED")) return "health";
        }

        // Very light text-based fallback (avoid aggressive remapping)
        String t = text == null ? "" : text;
        String tl = t.toLowerCase(Locale.ROOT);
        if (tl.contains("원신") || tl.contains("genshin") || tl.contains("가챠") || tl.contains("성유물") || tl.contains("파티")) return "games";
        if (tl.contains("강아지") || tl.contains("고양이") || tl.contains("동물") || tl.contains("펫")) return "animals";
        if (tl.contains("주식") || tl.contains("코인") || tl.contains("환율") || tl.contains("금리")) return "finance";
        if (tl.contains("법") || tl.contains("판례") || tl.contains("계약")) return "law";
        if (tl.contains("병원") || tl.contains("증상") || tl.contains("약")) return "health";
        if (tl.contains("코드") || tl.contains("버그") || tl.contains("에러") || tl.contains("api") || tl.contains("서버")) return "tech";
        return "misc";
    }

    private String maybeRewriteWithMiniLlm(String input, java.util.Locale locale, Map<String, Object> context) {
        if (!thumbnailEnabled) {
            return input;
        }
        if (lightweightNlp == null) {
            return input;
        }
        if (input == null) {
            return null;
        }
        String trimmed = input.trim();
        if (trimmed.isEmpty()) {
            return input;
        }
        if (trimmed.length() > thumbnailMaxChars) {
            return input;
        }
        if (!containsHangul(trimmed)) {
            return input;
        }

        String thumbnailRewritePrompt = buildThumbnailPrompt(trimmed, locale, context);
        try {
            String out = lightweightNlp
                    .rewrite(thumbnailRewritePrompt)
                    .block(Duration.ofMillis(thumbnailTimeoutMs));
            if (out == null) {
                return input;
            }
            String cleaned = postProcessMiniLlmOutput(out);
            if (cleaned == null || cleaned.isBlank()) {
                return input;
            }
            if (!isSafeMiniLlmRewrite(trimmed, cleaned)) {
                return input;
            }
            return cleaned;
        } catch (Exception e) {
            log.debug("NineTileAliasCorrector: mini LLM thumbnail rewrite failed, fallback to rule-based only. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            return input;
        }
    }

    private boolean isSafeMiniLlmRewrite(String input, String output) {
        if (input == null || output == null || output.isBlank()) {
            return false;
        }
        if (!technicalIdentifierCounts(input).equals(technicalIdentifierCounts(output))) {
            return false;
        }
        if (!protectedEntityCounts(input).equals(protectedEntityCounts(output))) {
            return false;
        }
        if (!titledProperNounCounts(input).equals(titledProperNounCounts(output))) {
            return false;
        }
        if (output.length() > Math.max(24, input.length() * 2 + 8)) {
            return false;
        }
        return input.length() < 24 || output.length() >= Math.max(8, input.length() / 3);
    }

    private static Map<String, Integer> technicalIdentifierCounts(String text) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        if (text == null || text.isBlank()) {
            return counts;
        }
        Matcher matcher = TECHNICAL_IDENTIFIER.matcher(text);
        while (matcher.find()) {
            String token = matcher.group();
            if (isHighIntegrityIdentifier(token)) {
                counts.merge(token, 1, Integer::sum);
            }
        }
        return counts;
    }

    private static boolean isHighIntegrityIdentifier(String token) {
        if (token == null || token.isBlank()) {
            return false;
        }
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
        boolean versionLike = token.matches("[vV]?\\d+\\.\\d+.*");
        return versionLike || (letter && digit) || (separator && (letter || digit)) || lowerToUpper || acronym;
    }

    private Map<String, Integer> protectedEntityCounts(String text) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        if (text == null || text.isBlank()) {
            return counts;
        }
        String lower = text.toLowerCase(Locale.ROOT);
        for (String term : protectedEntityTerms()) {
            String key = term.toLowerCase(Locale.ROOT);
            int count = countOccurrences(lower, key);
            if (count > 0) {
                counts.merge(key, count, Integer::sum);
            }
        }
        return counts;
    }

    private Set<String> protectedEntityTerms() {
        Set<String> terms = new LinkedHashSet<>(PROTECTED_ENTITY_TERMS);
        for (Map<String, String> dict : tileDict.values()) {
            terms.addAll(dict.keySet());
            terms.addAll(dict.values());
        }
        return terms;
    }

    private static Map<String, Integer> titledProperNounCounts(String text) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        if (text == null || text.isBlank()) {
            return counts;
        }
        Matcher matcher = TITLED_PROPER_NOUN.matcher(text);
        while (matcher.find()) {
            counts.merge(matcher.group(), 1, Integer::sum);
        }
        return counts;
    }

    private static int countOccurrences(String text, String needle) {
        if (text == null || needle == null || needle.isEmpty()) {
            return 0;
        }
        int count = 0;
        int cursor = 0;
        while (cursor <= text.length()) {
            int index = text.indexOf(needle, cursor);
            if (index < 0) {
                break;
            }
            count++;
            cursor = index + needle.length();
        }
        return count;
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }


    private boolean containsHangul(String text) {
        if (text == null || text.isEmpty()) {
            return false;
        }
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c >= '\uAC00' && c <= '\uD7AF') {
                return true;
            }
        }
        return false;
    }

    private boolean isKoreanLikely(String text) {
        if (text == null || text.isEmpty()) {
            return false;
        }
        for (int i = 0; i < text.length(); i++) {
            char ch = text.charAt(i);
            // Hangul syllables, Jamo, compatibility Jamo
            if ((ch >= '\uAC00' && ch <= '\uD7A3')
                    || (ch >= '\u1100' && ch <= '\u11FF')
                    || (ch >= '\u3130' && ch <= '\u318F')) {
                return true;
            }
        }
        return false;
    }

    private String buildThumbnailPrompt(String sentence, java.util.Locale locale, Map<String, Object> context) {
        return "너는 한국어 문장을 '최소한으로' 교정하는 도우미야.\n"
                + "규칙:\n"
                + "- 문장 앞뒤 맥락이 어색하거나, 같은 말을 두 번 반복한 부분만 고쳐.\n"
                + "- 고유명사(게임 제목, 캐릭터명, 기기 모델명 등)는 그대로 두고 오타만 바로잡아.\n"
                + "- 영문·숫자·하이픈·버전 식별자(GPT-6.2, LangChain4j 1.0.1 등)는 조사가 붙어 있어도 그대로 둬.\n"
                + "- 서로 다른 인물, 캐릭터, 제품명을 하나로 합치거나 다른 이름으로 바꾸지 마.\n"
                + "- 의미, 사실, 숫자, 수치는 절대 바꾸지 마.\n"
                + "- 요약하지 말고, 입력과 거의 비슷한 길이의 한 문장만 돌려줘.\n"
                + "- 설명, 해설, 따옴표 없이 교정된 문장만 출력해.\n\n"
                + "입력 문장: " + sentence;
    }

    private String postProcessMiniLlmOutput(String out) {
        if (out == null) {
            return "";
        }
        String trimmed = out.trim();
        if (trimmed.isEmpty()) {
            return trimmed;
        }
        if ((trimmed.startsWith("\"") && trimmed.endsWith("\""))
                || (trimmed.startsWith("“") && trimmed.endsWith("”"))) {
            trimmed = trimmed.substring(1, trimmed.length() - 1).trim();
        }
        return trimmed;
    }

}
