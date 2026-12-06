package com.example.lms.nlp;

import com.example.lms.rag.model.QueryDomain;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Locale;

/**
 * Lightweight rule-based classifier for mapping a raw user query to a {@link QueryDomain}.
 * <p>
 * This is intentionally simple so it can run before any LLM calls. It can be
 * later extended to delegate to a model when available.
 */
@Component
public class QueryDomainClassifier {

    /**
     * Classify the given query into a high-level {@link QueryDomain}.
     * Never returns {@code null}; falls back to {@link QueryDomain#GENERAL}.
     */
    public QueryDomain classify(String query) {
        if (query == null || query.isBlank()) {
            return QueryDomain.safeDefault();
        }
        QueryIntentSignals.IntentSignalResult intentSignals = analyzeIntentSignals(query);
        String q = analysisText(query, intentSignals).toLowerCase(Locale.ROOT);

        // 1. Sensitive first (정책상 최우선)
        if (containsAny(q,
                "자살", "죽고 싶", "극단적 선택",
                "살인", "폭력", "테러",
                "야동", "포르노", "19금", "에로", "nsfw",
                "불법 다운로드", "토렌트", "크랙", "해킹", "핵 사용", "핵 다운",
                "계정 거래", "사설 서버")) {
            return QueryDomain.SENSITIVE;
        }

        // 2. Study / exam / coding
        if (containsAny(q,
                "시험", "수능", "내신", "기말", "중간고사",
                "문제 풀이", "풀이", "증명하시오", "정리하시오",
                "알고리즘", "코딩테스트", "코테", "백준", "프로그래머스",
                "자료구조", "시간 복잡도", "빅오")) {
            return QueryDomain.STUDY;
        }

        // 2-1. Employment / training / 기관(위탁) 관련: GAME 오분류 방지
        // (예: "메이크인", "국민취업지원", "내일배움카드" 등)
        if (hasEmploymentOrPolicyStudyTerm(q)) {
            return QueryDomain.STUDY;
        }

        // 3. Game keywords
        if (containsAny(q,
                "원신", "젠신", "genshin", "genshin impact",
                "스커크", "skirk", "마비카", "mavuika",
                "스타레일", "붕괴", "honkai star rail", "star rail", "hsr",
                "블루 아카이브", "블루아카", "blue archive",
                "리그 오브 레전드", "league of legends", "롤", "lol",
                "발로란트", "valorant",
                "로스트아크", "lost ark",
                "던전앤파이터", "dungeon fighter", "dnf", "메이플스토리", "maplestory",
                "나선 비경", "딜사이클", "딜 사이클",
                "리세마라", "가챠", "뽑기", "천장", "픽업", "메타", "티어표")) {
            return QueryDomain.GAME;
        }

        // 4. Fan communities, performers and commissions
        if (containsAny(q,
                "오타쿠", "서브컬처", "서브컬쳐",
                "아이돌", "덕질", "굿즈",
                "v튜버", "브이튜버", "버추얼 유튜버",
                "커미션")) {
            return QueryDomain.SUBCULTURE;
        }

        // Fallback: GENERAL
        return QueryDomain.GENERAL;
    }

    public static boolean isEmploymentOrPolicyStudyQuery(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        QueryIntentSignals.IntentSignalResult signals = analyzeIntentSignals(query);
        String q = analysisText(query, signals).toLowerCase(Locale.ROOT);
        return hasEmploymentOrPolicyStudyTerm(q);
    }

    private static boolean hasEmploymentOrPolicyStudyTerm(String q) {
        String[] terms = {
            "취업지원금", "국민취업지원", "국취제", "국민 취업지원",
            "위탁기관", "고용센터", "직업훈련", "내일배움카드",
            "청년", "ncs", "hrd",
            "메이크인", "makein", "make in"
        };
        for (String term : terms) {
            if (containsDomainTerm(q, term)) {
                return true;
            }
        }
        return false;
    }

    private boolean containsAny(String s, String... patterns) {
        for (String p : patterns) {
            if (containsDomainTerm(s, p.toLowerCase(Locale.ROOT))) return true;
        }
        return false;
    }

    private static QueryIntentSignals.IntentSignalResult analyzeIntentSignals(String query) {
        try {
            return QueryIntentSignals.analyze(query);
        } catch (RuntimeException failure) {
            return null;
        }
    }

    private static String analysisText(String query, QueryIntentSignals.IntentSignalResult signals) {
        String normalized;
        if (signals != null && signals.normalizedQuery() != null && !signals.normalizedQuery().isBlank()) {
            normalized = signals.normalizedQuery();
        } else {
            try {
                normalized = KoreanQueryNormalizer.normalize(query).normalized();
            } catch (RuntimeException failure) {
                normalized = query;
            }
        }
        if (normalized == null || normalized.isBlank()) {
            normalized = query;
        }
        StringBuilder text = new StringBuilder(normalized);
        if (signals != null) {
            appendSignal(text, signals.domain());
            appendSignals(text, signals.entities());
            appendSignals(text, signals.comparisonAxes());
        }
        return text.toString();
    }

    private static void appendSignals(StringBuilder text, List<String> values) {
        if (values == null) {
            return;
        }
        for (String value : values) {
            appendSignal(text, value);
        }
    }

    private static void appendSignal(StringBuilder text, String value) {
        if (value != null && !value.isBlank()) {
            text.append('\n').append(value);
        }
    }

    private static boolean containsDomainTerm(String haystack, String needle) {
        if (haystack == null || needle == null || needle.isBlank()) {
            return false;
        }
        if (!isAsciiWordPhrase(needle)) {
            return haystack.contains(needle);
        }
        int from = 0;
        while (from <= haystack.length() - needle.length()) {
            int index = haystack.indexOf(needle, from);
            if (index < 0) {
                return false;
            }
            int end = index + needle.length();
            if (hasAsciiLeftBoundary(haystack, index) && hasAsciiRightBoundary(haystack, end)) {
                return true;
            }
            from = index + 1;
        }
        return false;
    }

    private static boolean isAsciiWordPhrase(String needle) {
        boolean hasAsciiWordChar = false;
        for (int i = 0; i < needle.length(); i++) {
            char ch = needle.charAt(i);
            if (isAsciiWordChar(ch)) {
                hasAsciiWordChar = true;
            } else if (ch != ' ' && ch != '-' && ch != '_') {
                return false;
            }
        }
        return hasAsciiWordChar;
    }

    private static boolean hasAsciiLeftBoundary(String haystack, int index) {
        if (index == 0) {
            return true;
        }
        char before = haystack.charAt(index - 1);
        return !isAsciiWordChar(before) && !Character.isLetterOrDigit(before) && before != '_';
    }

    private static boolean hasAsciiRightBoundary(String haystack, int end) {
        if (end >= haystack.length()) {
            return true;
        }
        char after = haystack.charAt(end);
        if (after >= '가' && after <= '힣') {
            return true;
        }
        return !isAsciiWordChar(after) && after != '_';
    }

    private static boolean isAsciiWordChar(char ch) {
        return (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9');
    }
}
