package com.example.lms.g2.fast;

import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;

import java.time.Clock;
import java.time.Duration;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Locale;
import java.util.Optional;
import java.util.regex.Pattern;

/**
 * Bounded in-process cache plus deterministic precomputed answers for the G2 fast path.
 * <p>Cache hits and precomputed answers are the sub-100ms tier. Keys are the normalized
 * question text (trimmed, whitespace-collapsed, lowercased); long questions bypass
 * the cache. No user metadata,
 * owner identity, or history enters the key — entries are safe to share across turns
 * because they contain only generic canned/fast answers.</p>
 */
public final class FastPathCache {

    /** One cached answer. {@code model} is informational only. */
    public record Entry(String content, String model) {
        public Entry {
            content = content == null ? "" : content;
            model = model == null ? "unknown" : model;
        }
    }

    private static final int MAX_KEY_CODEPOINTS = 240;
    private static final int MAX_PRECOMPUTED_CODEPOINTS = 48;
    private static final Pattern WS = Pattern.compile("\\s+");
    private static final Pattern GREETING = Pattern.compile(
            "(?iu)^(안녕|안녕하세요|안녕히|하이|헬로|hello|hi|hey)[\\s!?.~]*$");
    private static final Pattern THANKS = Pattern.compile(
            "(?iu)^(고마워|고마워요|감사합니다?|땡큐|thanks?( you)?|thank you)[\\s!?.~]*$");
    private static final Pattern IDENTITY = Pattern.compile(
            "(?iu)^(너는?|당신은?)?\\s*(누구|뭐야|누구야|누구니|who are you|what are you)[\\s?!?.~]*$");
    private static final Pattern TIME = Pattern.compile(
            "(?iu)^(?:(지금|현재)?\\s*(몇\\s?시|시간|시각)\\s*(?:이?야|이?니|이?에요|예요|인가요|입니까|(?:인지\\s*)?알려\\s*(?:줘|주세요))?|what time( is it)?)[\\s!?.~]*$");
    private static final Pattern DATE = Pattern.compile(
            "(?iu)^(?:(오늘|지금)\\s*(며칠|날짜|무슨\\s?요일|몇\\s?일)\\s*(?:이?야|이?니|이?에요|예요|인가요|입니까|(?:인지\\s*)?알려\\s*(?:줘|주세요))?|what (day|date)( is it)?)[\\s!?.~]*$");

    private final Cache<String, Entry> cache;
    private final Clock clock;

    public FastPathCache(int maxEntries, Duration ttl) {
        this(maxEntries, ttl, Clock.systemUTC());
    }

    FastPathCache(int maxEntries, Duration ttl, Clock clock) {
        this.clock = clock == null ? Clock.systemUTC() : clock;
        int cap = Math.max(16, maxEntries);
        Duration ttlSafe = ttl == null || ttl.isNegative() || ttl.isZero()
                ? Duration.ofMinutes(5) : ttl;
        this.cache = Caffeine.newBuilder()
                .maximumSize(cap)
                .expireAfterWrite(ttlSafe)
                .build();
    }

    /** Normalized cache key; returns empty for blank or overlength input. */
    public static Optional<String> keyOf(String question) {
        if (question == null) return Optional.empty();
        String q = WS.matcher(question.strip()).replaceAll(" ")
                .toLowerCase(Locale.ROOT).strip();
        if (q.isEmpty()) return Optional.empty();
        if (q.codePointCount(0, q.length()) > MAX_KEY_CODEPOINTS)
            return Optional.empty();
        return Optional.of(q);
    }

    public Optional<Entry> get(String question) {
        return keyOf(question).map(cache::getIfPresent);
    }

    public void put(String question, Entry entry) {
        if (entry == null || entry.content().isBlank()) return;
        keyOf(question).ifPresent(k -> cache.put(k, entry));
    }

    /**
     * Deterministic near-instant answers for short, unambiguous small-talk intents.
     * Restricted to very short questions so real knowledge queries always pass through
     * to the model stages. Returns empty when nothing matches.
     */
    public Optional<Entry> precomputed(String question) {
        Optional<String> key = keyOf(question);
        if (key.isEmpty()
                || key.get().codePointCount(0, key.get().length()) > MAX_PRECOMPUTED_CODEPOINTS)
            return Optional.empty();
        String q = key.get();
        if (GREETING.matcher(q).matches())
            return Optional.of(new Entry("안녕하세요! 무엇을 도와드릴까요?", "precomputed:greeting"));
        if (THANKS.matcher(q).matches())
            return Optional.of(new Entry("천만에요. 또 궁금한 것이 있으면 말씀해 주세요.", "precomputed:thanks"));
        if (IDENTITY.matcher(q).matches())
            return Optional.of(new Entry(
                    "저는 AbandonWare AI 어시스턴트입니다. 안경으로 듣고 읽기 쉽게 짧게 답합니다.",
                    "precomputed:identity"));
        if (TIME.matcher(q).matches()) {
            String now = ZonedDateTime.now(clock.withZone(ZoneId.of("Asia/Seoul")))
                    .format(DateTimeFormatter.ofPattern("HH:mm"));
            return Optional.of(new Entry("지금 시각은 " + now + "입니다.", "precomputed:time"));
        }
        if (DATE.matcher(q).matches()) {
            String today = ZonedDateTime.now(clock.withZone(ZoneId.of("Asia/Seoul")))
                    .format(DateTimeFormatter.ofPattern("M월 d일 E요일", Locale.KOREAN));
            return Optional.of(new Entry("오늘은 " + today + "입니다.", "precomputed:date"));
        }
        return Optional.empty();
    }

    public long size() {
        return cache.estimatedSize();
    }
}
