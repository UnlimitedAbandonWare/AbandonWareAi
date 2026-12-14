package com.example.lms.service.rag.guard;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import java.text.Normalizer;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Set;
import com.example.lms.rag.model.QueryDomain;
import java.util.Locale;
import java.util.stream.Collectors;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Autowired;
import com.example.lms.guard.GuardProfile;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.trace.SafeRedactor;




/**
 * 질문에 답변하기에 앞서 수집된 컨텍스트(증거)가 충분한지 양적으로 판단하는 게이트입니다.
 * <p>
 * 질문의 핵심 토큰들이 RAG, 메모리, KB 등 여러 출처에 얼마나 분포해 있는지 커버리지 점수를 계산합니다.
 * 이 클래스는 메모리 정규화 기능을 내장하여 외부 의존성 없이 단독으로 동작합니다.
 * 점수가 설정된 임계값 미만일 경우, 정보 부족으로 인한 환각을 방지하기 위해 답변 생성을 중단시킬 수 있습니다.
 * </p>
 */
@Component
public class EvidenceGate {
    @Autowired
    private GuardProfileProps guardProfileProps;


    private static final Logger log = LoggerFactory.getLogger(EvidenceGate.class);


    private final double defaultThreshold;
    private final double followupThreshold;
    private final double memoryWeight;
    private final double kbWeight;
    /** When true, totalEvidence==0 soft-allows (log + pass) instead of hard block. Prefer local profile override. */
    private final boolean allowEmptyEvidence;

    private static final Pattern STABLE_QUERY = Pattern.compile(
            "(?i)^([a-z]{3,32})\\s+최신\\s+안정\\s+버전(?:\\s+[가-힣]+)*$");
    private static final Map<String, Pattern> RELEASE_WORDS = Map.of(
            "최신", Pattern.compile("(?i)\\blatest\\b"),
            "안정", Pattern.compile("(?i)\\bstable\\b"),
            "버전", Pattern.compile("(?i)\\bversion\\b"));

    public EvidenceGate(
            @Value("${verifier.coverage.threshold.default:0.05}") double defaultThreshold,
            @Value("${verifier.coverage.threshold.followup:0.02}") double followupThreshold,
            @Value("${verifier.coverage.weight.memory:0.6}") double memoryWeight,
            @Value("${verifier.coverage.weight.kb:0.8}") double kbWeight,
            @Value("${gate.evidence.allow-empty:false}") boolean allowEmptyEvidence) {
        this.defaultThreshold = defaultThreshold;
        this.followupThreshold = followupThreshold;
        this.memoryWeight = memoryWeight;
        this.kbWeight = kbWeight;
        this.allowEmptyEvidence = allowEmptyEvidence;
    }

    /**
     * 수집된 증거들의 커버리지 점수를 계산하여 임계값을 넘는지 확인합니다. (핵심 구현)
     *
     * @param question      사용자 원본 질문
     * @param ragLines      RAG 검색 결과 스니펫 목록
     * @param memoryLines   정규화가 필요한 원본 대화 메모리 라인 목록
     * @param kbLines       내부 KB(KnowledgeBase) 조회 결과 목록
     * @param isFollowUp    후속 질문 여부 (임계값 완화용)
     * @return 증거가 충분하면 {@code true}, 아니면 {@code false}
     */
    
    public boolean hasSufficientCoverage(
            String question,
            java.util.List<String> ragLines,
            java.util.List<String> memoryLines,
            java.util.List<String> kbLines,
            boolean isFollowUp,
            QueryDomain domain
    ) {
        if (hasSufficientCoverage(question, ragLines, memoryLines, kbLines, isFollowUp)) return true;
        if (domain != QueryDomain.GENERAL || isFollowUp || question == null || question.length() > 160
                || safeSize(ragLines) != 0 || safeSize(memoryLines) != 0 || safeSize(kbLines) == 0) return false;
        var query = STABLE_QUERY.matcher(question.strip());
        if (!query.matches()) return false;
        var guard = GuardContextHolder.getOrDefault();
        if (guard.isHighRiskQuery() || guard.isSensitiveTopic()) return false;

        // Only align literal translations when every passage names the same stable release.
        // Retain the original query denominator, KB weight, threshold and downstream claim checks.
        String product = Pattern.quote(query.group(1)) + "\\h+v?(\\d+\\.\\d+(?:\\.\\d+){0,2})";
        String label = "latest\\h+stable\\h+version";
        // coveragePassage can join words and following digits, including "on 9" and "March 2026".
        String date = "(?:,\\h+released\\h+on\\h*\\d{1,2}\\h+"
                + "(?:January|February|March|April|May|June|July|August|September|October|November|December)"
                + "\\h*\\d{4})?";
        var statement = Pattern.compile("(?i)(?:" + product + "\\h+is\\h+the\\h+" + label
                + "|" + label + "\\h*:\\h*" + product + ")" + date + "\\.?");
        String version = null;
        for (String passage : kbLines) {
            if (passage == null) return false;
            var match = statement.matcher(passage.strip());
            if (!match.matches()) return false;
            String release = match.group(1) != null ? match.group(1) : match.group(2);
            if (version != null && !version.equals(release)) return false;
            version = release;
        }
        return hasSufficientCoverage(question, ragLines, memoryLines, kbLines, false, RELEASE_WORDS);
    }

/**
 * Lexical retrieval eligibility, not verified answer support.
 * Callers must retain the existing structured fact/claim verification stages.
 */
public boolean hasSufficientCoverage(String question,
                                     List<String> ragLines,
                                     List<String> memoryLines,
                                     List<String> kbLines,
                                     boolean isFollowUp) {
    return hasSufficientCoverage(question, ragLines, memoryLines, kbLines, isFollowUp, Map.of());
}

/** Used by promotion after the caller has constrained the corpus to one explicit WEB source. */
public boolean hasSufficientExplicitWebCoverage(String anchors, List<String> passageLines,
                                                Map<String, Pattern> alternates) {
    return hasSufficientCoverage(anchors, List.of(), List.of(), passageLines, false, alternates);
}

private boolean hasSufficientCoverage(String question, List<String> ragLines, List<String> memoryLines,
                                      List<String> kbLines, boolean isFollowUp, Map<String, Pattern> webAlternates) {
    if (question == null || question.isBlank()) {
        return false;
    }
    String[] questionTokens = tokenize(question);
    if (questionTokens.length == 0) {
        return false;
    }
    if (!webAlternates.isEmpty() && Arrays.stream(questionTokens)
            .anyMatch(token -> webAlternates.values().stream().anyMatch(alias -> alias.matcher(token).matches()))) {
        return false;
    }
    double ragCoverage = calculateCoverage(questionTokens, ragLines, Map.of());
    double memoryCoverage = calculateCoverage(questionTokens, normalizeMemoryLines(memoryLines), Map.of()) * memoryWeight;
    double kbCoverage = calculateCoverage(questionTokens, kbLines, webAlternates) * kbWeight;
    // Do not treat repeated or split fragments across channels as independent support.
    double combinedCoverage = Math.max(ragCoverage, Math.max(memoryCoverage, kbCoverage));
    int ragCount = safeSize(ragLines);
    int memCount = safeSize(memoryLines);
    int kbCount = safeSize(kbLines);
    int totalEvidence = ragCount + memCount + kbCount;
    GuardProfile profile = guardProfileProps.currentProfile();
    // 1) 증거가 아예 없으면 기본은 실패. gate.evidence.allow-empty=true 이면 soft-allow (힌트/대화 유지).
    if (totalEvidence == 0) {
        com.example.lms.search.TraceStore.put("chat.evidence.count", 0);
        com.example.lms.search.TraceStore.put("guard.citation.hint", java.util.Map.of("status", "근거 없음"));
        if (allowEmptyEvidence) {
            log.info("[EVIDENCE_GATE] No evidence at all -> soft allow (gate.evidence.allow-empty=true) queryHash12={} queryLength={}",
                    SafeRedactor.hash12(question), question.length());
            return true;
        }
        log.info("[EVIDENCE_GATE] No evidence at all -> block queryHash12={} queryLength={}",
                SafeRedactor.hash12(question), question.length());
        return false;
    }
    // 2) PROFILE_FREE(무메모리 Pro 잼미니) → 증거 1개만 있어도 무조건 통과
    if (profile == GuardProfile.PROFILE_FREE && webAlternates.isEmpty()) {
        if (combinedCoverage == 0.0) {
            log.info("[EVIDENCE_GATE] FREE profile: coverage=0 but evidence exists → soft allow.");
        }
        return true;
    }
    // 3) PROFILE_MEMORY(기억저장 잼미니) → threshold 적용하되 soft-pass 관대하게
    double threshold = isFollowUp ? followupThreshold : defaultThreshold;
    return combinedCoverage > 0.0 && combinedCoverage >= threshold;
}



    /**
     * (호환용 오버로드) 레거시 시그니처를 지원하기 위한 브릿지 메서드입니다.
     * LangChainRAGService 등에서 호출합니다.
     */
    public boolean hasSufficientCoverage(String question,
                                         List<String> ragLines,
                                         String externalContext,
                                         int minEv) {
        // externalContext를 KB 라인처럼 취급하여 핵심 로직에 위임합니다.
        return hasSufficientCoverage(
                question,
                ragLines,
                List.of(),                // memoryLines 없음
                toLines(externalContext), // KB 라인으로 사용
                false                     // isFollowUp 정보가 없으므로 false
        );
    }


    // --- Private Helper Methods ---
    private static String normalizeText(String text) {
        if (text == null || text.isBlank()) {
            return "";
        }
        // Unicode NFC 정규화 (NFD/NFC 혼재 방지)
        return Normalizer.normalize(text, Normalizer.Form.NFC).trim();
    }


    /**
     * 문자열을 분석에 사용할 의미 있는 토큰 배열로 변환합니다. (알파벳, 한글, 숫자만 유지)
     */
    private String[] tokenize(String text) {
        String normalized = normalizeText(text);
        String cleanedText = normalized.toLowerCase(Locale.ROOT)
                .replaceAll("[^가-힣ㄱ-ㅎㅏ-ㅣa-z0-9]+", " ")
                .trim();
        if (cleanedText.isEmpty()) {
            return new String[0];
        }
        String[] raw = Arrays.stream(cleanedText.split("\\s+"))
                .filter(word -> word.length() >= 2)
                .distinct()
                .toArray(String[]::new);
        String[] substantive = Arrays.stream(raw)
                .filter(word -> !QUESTION_STOPWORDS.contains(stripKoreanParticles(word)))
                .toArray(String[]::new);
        return substantive.length > 0 ? substantive : raw;
    }

    private static final java.util.Set<String> QUESTION_STOPWORDS = java.util.Set.of(
            "누구", "누구냐", "누구야", "누구인가", "누구인가요", "누가", "무엇", "뭐야", "뭐냐",
            "어디", "언제", "어떻게", "어떤", "얼마", "얼마나", "알려줘", "설명해줘",
            "추천해줘", "비교해줘", "말해줘", "알려", "설명", "추천", "비교", "좋은", "괜찮은"
    );

    /**
     * 질문 토큰이 증거 라인들에서 얼마나 커버되는지 비율(0.0 ~ 1.0)을 계산합니다.
     */
    private static boolean tokenMatch(String qToken, String docToken) {
        if (qToken == null || docToken == null) {
            return false;
        }

        // 정규화 적용
        qToken = normalizeText(qToken);
        docToken = normalizeText(docToken);

        if (qToken.isEmpty() || docToken.isEmpty()) {
            return false;
        }

        // 1. 완전 일치 (대소문자 무시)
        if (qToken.equalsIgnoreCase(docToken)) {
            return true;
        }

        // 2. 한글 토큰인 경우 특수 처리
        if (isKorean(qToken) && isKorean(docToken)) {
            String qStripped = stripKoreanParticles(qToken);
            String dStripped = stripKoreanParticles(docToken);

            // 2-1. 조사 제거 후 완전 일치
            if (!qStripped.isEmpty() && qStripped.equals(dStripped)) {
                return true;
            }

            // 2-2. 조사 제거 후 포함 관계 (2글자 이상으로 완화)
            int minLen = Math.min(qStripped.length(), dStripped.length());
            if (minLen >= 2) {
                if (qStripped.contains(dStripped) || dStripped.contains(qStripped)) {
                    return true;
                }
            }

            return false;
        }


        // 3. 비한글 (영어/숫자) - 기존 로직 유지
        if (qToken.length() >= 2 && docToken.length() >= 2) {
            if (qToken.contains(docToken) || docToken.contains(qToken)) {
                return true;
            }
            return matchesHangulLatinTransliteration(qToken, docToken);
        }

        return matchesHangulLatinTransliteration(qToken, docToken);
    }

    /**
     * Phonetic Hangul-to-Latin whole-token transliteration match for loanwords and
     * entities (e.g., 카프카/kafka, 리액트/react, 코덱스/codex, 스텔라이브/stellive, 헤비/hebi).
     */
    public static boolean matchesHangulLatinTransliteration(String left, String right) {
        if (left == null || right == null) {
            return false;
        }
        String a = normalizeText(left).toLowerCase(Locale.ROOT);
        String b = normalizeText(right).toLowerCase(Locale.ROOT);
        String hangul;
        String latin;
        if (isHangulOnly(stripKoreanParticles(a)) && b.matches("[a-z][a-z0-9-]{2,24}")) {
            hangul = stripKoreanParticles(a);
            latin = b.replace("-", "");
        } else if (isHangulOnly(stripKoreanParticles(b)) && a.matches("[a-z][a-z0-9-]{2,24}")) {
            hangul = stripKoreanParticles(b);
            latin = a.replace("-", "");
        } else {
            return false;
        }
        if (hangul.length() < 2 || hangul.length() > 8) {
            return false;
        }
        String regex = buildHangulLatinRegex(hangul);
        return regex != null && latin.matches(regex);
    }

    private static boolean isHangulOnly(String token) {
        if (token == null || token.isEmpty()) {
            return false;
        }
        for (int i = 0; i < token.length(); i++) {
            char c = token.charAt(i);
            if (c < 0xAC00 || c > 0xD7A3) {
                return false;
            }
        }
        return true;
    }

    private static final String[] HANGUL_ONSET_LATIN = {
        "(?:g|k|c)", "(?:kk|k|c)", "n", "(?:d|t)", "(?:tt|t)", "(?:r|l)", "m", "(?:b|p|v)", "(?:pp|p)",
        "(?:s|sh|th|c)", "(?:ss|s)", "", "(?:j|z|g)", "(?:jj|j)", "(?:ch|j)", "(?:k|c|q|kh)",
        "(?:t|th)", "(?:p|f|ph)", "h"
    };
    private static final String[] HANGUL_VOWEL_LATIN = {
        "a", "(?:e|ae|a)", "(?:ya|ia)", "(?:ye|yae)", "(?:eo|o|u|a)", "(?:e|ea|ei|a)", "(?:yeo|eo|yo)", "(?:ye)",
        "o", "(?:wa|oa)", "(?:wae|oe)", "(?:oe|we|oi)", "yo", "(?:u|oo|ou)", "(?:wo|uo)", "(?:we|ue)",
        "(?:wi|ui|we|vi)", "(?:yu|u|iu)", "(?:eu|u|e|i)?", "(?:ui|eui|i|e)", "(?:i|y|ee|ea|e)"
    };
    private static final String[] HANGUL_CODA_LATIN = {
        "", "(?:k|g|c|ck|x)?", "(?:k|kk)", "(?:k|ks|x)", "n", "(?:nj|n)", "(?:nh|n)", "(?:d|t)",
        "(?:l|r|ll)?", "(?:lk|lg)", "(?:lm)", "(?:lb|lp)", "(?:ls)", "(?:lt)", "(?:lp)", "(?:lh)",
        "(?:m|mb)", "(?:b|p|f)", "(?:bs|ps)", "(?:s|t|ss|sh)?", "(?:ss|s)", "ng", "(?:j|t)", "(?:ch|t)",
        "(?:k|c)", "(?:t|th)", "(?:p|f)", ""
    };

    private static String buildHangulLatinRegex(String hangul) {
        StringBuilder sb = new StringBuilder("^");
        int prevCoda = -1;
        for (int i = 0; i < hangul.length(); i++) {
            int code = hangul.charAt(i) - 0xAC00;
            int onset = code / (21 * 28);
            int vowel = (code % (21 * 28)) / 28;
            int coda = code % 28;
            String onsetPattern = HANGUL_ONSET_LATIN[onset];
            // After a ㄱ/ㅋ coda (e.g. 코덱스 -> codex), a trailing ㅅ/ㅆ onset can merge into 'x'.
            if ((prevCoda == 1 || prevCoda == 2 || prevCoda == 24) && (onset == 9 || onset == 10)) {
                onsetPattern = "(?:" + onsetPattern + ")?";
            }
            sb.append(onsetPattern);
            String vowelPattern = HANGUL_VOWEL_LATIN[vowel];
            // Loanword ㅏ + 이 represents the English diphthong /aɪ/ often spelled 'i' or 'y' (e.g. 스텔라이브 -> stellive).
            if (vowel == 0 && coda == 0 && i + 1 < hangul.length()) {
                int nextCode = hangul.charAt(i + 1) - 0xAC00;
                int nextOnset = nextCode / (21 * 28);
                int nextVowel = (nextCode % (21 * 28)) / 28;
                if (nextOnset == 11 && nextVowel == 20) {
                    vowelPattern = "a?";
                }
            }
            sb.append(vowelPattern);
            sb.append(HANGUL_CODA_LATIN[coda]);
            prevCoda = coda;
        }
        // Optional silent English trailing 'e' or consonant doubling at end (e.g. stellive, react).
        sb.append("e?$");
        return sb.toString();
    }

private static boolean isKorean(String s) {
    if (s == null || s.isEmpty()) {
        return false;
    }
    for (int i = 0; i < s.length(); i++) {
        char c = s.charAt(i);
        Character.UnicodeBlock block = Character.UnicodeBlock.of(c);
        if (block == Character.UnicodeBlock.HANGUL_SYLLABLES
                || block == Character.UnicodeBlock.HANGUL_JAMO
                || block == Character.UnicodeBlock.HANGUL_COMPATIBILITY_JAMO) {
            return true;
        }
    }
    return false;
}

// 1글자 조사 목록 (보수적 접근)
private static final String[] KOREAN_PARTICLES_1 = {
        "은", "는", "이", "가", "을", "를", "에", "의", "도", "만", "와", "과", "로"
};

// 2글자 조사 목록
private static final String[] KOREAN_PARTICLES_2 = {
        "에서", "에게", "으로", "부터", "까지", "라고", "처럼"
};

/**
 * 한글 토큰에서 조사를 제거하여 어근 반환 (2글자 이하는 보존)
 */
private static String stripKoreanParticles(String token) {
    if (token == null || token.length() <= 2) {
        return token; // 너무 짧은 토큰은 노이즈 방지를 위해 그대로
    }

    // 2글자 조사 우선 제거
    for (String p : KOREAN_PARTICLES_2) {
        if (token.endsWith(p) && token.length() > p.length()) {
            return token.substring(0, token.length() - p.length());
        }
    }

    // 1글자 조사 제거
    for (String p : KOREAN_PARTICLES_1) {
        if (token.endsWith(p) && token.length() > 1) {
            return token.substring(0, token.length() - 1);
        }
    }

    return token;
}

private double calculateCoverage(String[] questionTokens, List<String> evidenceLines, Map<String, Pattern> alternates) {
    if (evidenceLines == null || evidenceLines.isEmpty() || questionTokens.length == 0) {
        return 0.0;
    }

    // A line is the smallest source span available in this List<String> contract.
    // Require question anchors to co-occur there instead of pooling unrelated lines.
    int requiredHits = Math.min(2, questionTokens.length);
    Set<String> groupAnchors = alternates.isEmpty() ? Set.of() : Set.of(questionTokens);
    int bestHits = 0;
    for (String line : evidenceLines) {
        if (line == null || line.isBlank()) {
            continue;
        }
        // A locator identifies a source; its path/query is not source content.
        String content = line.replaceAll("(?i)https?://\\S+", " ");
        String lowerLine = content.toLowerCase(Locale.ROOT);
        String[] docTokens = tokenize(content);
        int hits = 0;
        for (String qToken : questionTokens) {
            if (!groupAnchors.isEmpty()) {
                Pattern alternate = alternates.get(qToken);
                if ((alternate != null && alternate.matcher(content).find())
                        || Arrays.stream(docTokens).anyMatch(token -> qToken.equals(token)
                                || (isKorean(qToken) && !groupAnchors.contains(token)
                                        && qToken.equals(stripKoreanParticles(token))))) {
                    hits++;
                }
                continue;
            }
            boolean matched = lowerLine.contains(qToken);
            if (!matched) {
                for (String docToken : docTokens) {
                    if (tokenMatch(qToken, docToken)) {
                        matched = true;
                        break;
                    }
                }
            }
            if (matched) {
                hits++;
            }
        }
        if (hits >= requiredHits) {
            bestHits = Math.max(bestHits, hits);
        }
    }
    return (double) bestHits / questionTokens.length;
}

    /**
     * (내장된 기능) 원본 메모리 라인 목록을 받아 정규화된 증거 목록으로 변환합니다.
     * 빈 줄, 주석, 중복을 제거합니다.
     */
    private List<String> normalizeMemoryLines(List<String> rawLines) {
        if (rawLines == null || rawLines.isEmpty()) {
            return List.of();
        }

        return rawLines.stream()
                .map(String::trim)
                .filter(line -> !line.isEmpty() && !line.startsWith("#") && line.length() > 1)
                .distinct()
                .collect(Collectors.toList());
    }

    /**
     * (호환용 헬퍼) 단일 문자열을 줄바꿈 기준으로 분리하여 라인 목록으로 만듭니다.
     */
    private static List<String> toLines(String s) {
        if (s == null || s.isBlank()) return List.of();
        return Arrays.stream(s.split("\\R+"))
                .map(String::trim)
                .filter(t -> !t.isEmpty())
                .collect(Collectors.toList());
    }

    private static int safeSize(java.util.List<?> list) {
        return list == null ? 0 : list.size();
    }


    /**
     * 로그 출력을 위해 문자열을 적절한 길이(예: 50자)로 자릅니다.
     */
    private String trimForLog(String text) {
        if (text == null) {
            return "null";
        }
        if (text.length() <= 50) {
            return text;
        }
        return text.substring(0, 50) + "...";
    }

}
