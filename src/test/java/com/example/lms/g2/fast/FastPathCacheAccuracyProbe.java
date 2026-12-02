package com.example.lms.g2.fast;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;

/** Offline contract probe: compile alongside the actual FastPathCache and Caffeine jar. */
public final class FastPathCacheAccuracyProbe {
    private static final List<String> failures = new ArrayList<>();
    private static int checks;

    private static FastPathCache cache() {
        return new FastPathCache(16, Duration.ofMinutes(5),
                Clock.fixed(Instant.parse("2026-01-02T03:04:00Z"), ZoneOffset.UTC));
    }

    private static void check(String name, boolean passed) {
        checks++;
        if (!passed) failures.add(name);
        System.out.println(name + "=" + (passed ? "PASS" : "FAIL"));
    }

    private static void clockIntents() {
        FastPathCache cache = cache();
        String[] ordinary = {"시간 많아?", "몇시간 걸려?", "오늘 날짜 형식 바꾸는 방법은?",
                "오늘 무슨 요일에 쉬는 가게가 있나요?", "지금 몇 시인지 알고 일정을 정리해 줘"};
        for (int i = 0; i < ordinary.length; i++) {
            check("ordinary-question-" + i + "-reaches-generation", cache.precomputed(ordinary[i]).isEmpty());
        }
        String[] clocks = {"지금 몇 시야?", "현재 시간 알려줘", "what time is it?", "몇 시예요?"};
        for (int i = 0; i < clocks.length; i++) {
            var answer = cache.precomputed(clocks[i]);
            check("direct-clock-" + i, answer.isPresent()
                    && answer.get().model().equals("precomputed:time")
                    && answer.get().content().equals("지금 시각은 12:04입니다."));
        }
        String[] dates = {"오늘 날짜 알려줘", "오늘 무슨 요일이야?", "what date is it?"};
        for (int i = 0; i < dates.length; i++) {
            var answer = cache.precomputed(dates[i]);
            check("direct-date-" + i, answer.isPresent() && answer.get().model().equals("precomputed:date"));
        }
        check("greeting-stays-precomputed", cache.precomputed("안녕하세요!").isPresent());
        check("ambiguous-long-clock-not-shortcut", cache.precomputed("지금 몇 시야? ".repeat(9)).isEmpty());
    }

    private static void cacheKeys() {
        FastPathCache cache = cache();
        FastPathCache.Entry answer = new FastPathCache.Entry("synthetic answer", "synthetic-model");
        String prefix = "가".repeat(240);
        cache.put(prefix + " question one", answer);
        check("different-long-question-never-shares-answer", cache.get(prefix + " question two").isEmpty());
        check("long-questions-bypass-cache", FastPathCache.keyOf(prefix + "x").isEmpty());
        cache.put("  Same   Question  ", answer);
        check("short-normalized-query-remains-hit", cache.get("same question").orElseThrow().equals(answer));
        cache.put(prefix, answer);
        check("exactly-240-codepoints-remain-cacheable", cache.get(prefix).orElseThrow().equals(answer));
        String astral = "\uD83D\uDE80".repeat(240);
        cache.put(astral, answer);
        check("unicode-boundary-counts-codepoints", cache.get(astral).orElseThrow().equals(answer)
                && FastPathCache.keyOf(astral + "x").isEmpty());
        check("blank-null-stay-uncacheable", FastPathCache.keyOf("  ").isEmpty() && FastPathCache.keyOf(null).isEmpty());
        check("no-clock-answer-for-long-key", cache.precomputed(prefix + " question two").isEmpty());
    }

    public static void main(String[] args) {
        String lane = args.length == 0 ? "all" : args[0];
        if (lane.equals("all") || lane.equals("clock")) clockIntents();
        if (lane.equals("all") || lane.equals("keys")) cacheKeys();
        if (checks == 0) throw new IllegalArgumentException("unknown probe lane");
        System.out.println("checks=" + (checks - failures.size()) + "/" + checks + ";lane=" + lane);
        if (!failures.isEmpty()) throw new AssertionError("failed-check-count=" + failures.size());
    }
}
