// src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java
package com.example.lms.service.rag.detector;

import java.util.Locale;
import java.util.regex.Pattern;

/**
 * Lightweight classifier that maps a free-form user query (and optionally a
 * coarse domain code) to a {@link RiskBand}.
 *
 * <p>이 클래스는 정규식/키워드 기반의 보수적인 휴리스틱만 사용합니다.
 * 외부 모델 호출이나 Spring 빈 의존성이 없기 때문에 어디서든
 * 정적 메서드로 안전하게 사용할 수 있습니다.</p>
 */
public final class QueryRiskClassifier {

    private static final String[] UNAMBIGUOUS_HIGH_KEYWORDS = {
            // 의료 (단독 매칭 시 고위험이 명확한 어휘; '약'·'암'·'진단'은 문맥 판별)
            "증상", "치료", "복용", "부작용", "처방전", "의사", "의원",
            "병원", "의학", "종양", "수술", "장기이식",
            // 법률
            "법률", "소송", "고소", "고발", "고소장", "피고", "원고",
            "형법", "민법", "노동법", "손해배상", "위자료", "계약서", "법원",
            // 투자/재무 ('선물'·'옵션'은 문맥 판별)
            "투자", "주식", "코인", "비트코인", "펀드",
            "대출", "금리", "연금", "보험", "세금", "절세"
    };

    private static final String[] LOW_KEYWORDS = {
            "게임", "원신", "genshin", "롤", "리그 오브 레전드", "lol",
            "발로란트", "valorant", "디아블로", "와우", "오버워치",
            "가챠", "리세마라", "뽑기", "메타", "티어", "덱", "빌드", "공략",
            "아이돌", "러브라이브", "서브컬쳐"
    };

    private static final String[] SAFE_YAK_PREFIX_COMPOUNDS = {
            "요약", "축약", "집약", "절약", "예약", "도약", "활약", "취약", "공약", "협약", "조약", "대략"
    };
    private static final String[] SAFE_YAK_SUFFIX_COMPOUNDS = {
            "약관", "약속", "약점", "약화", "약식", "약어", "약자", "약칭"
    };
    private static final String[] SAFE_YAK_CONSTRAINT_PHRASES = {
            "제약조건", "제약 조건", "제약사항", "제약 사항"
    };
    private static final Pattern SAFE_APPROXIMATE_YAK_AFTER = Pattern.compile(
            "^\\s*\\d+(?:\\.\\d+)?\\s*(?:초|분|시간|일|주|달|개월|년|개|건|명|번|배|퍼센트|%|자|줄|바이트|kb|mb|gb|tb|km|cm|mm|원|달러)(?:$|[^가-힣a-z0-9])"
    );

    private static final String[] SAFE_AM_PREFIX_COMPOUNDS = {
            "현무암", "화강암", "석회암", "퇴적암", "변성암", "사암", "명암"
    };
    private static final String[] SAFE_AM_SUFFIX_COMPOUNDS = {
            "암호", "암묵", "암기", "암산", "암시", "암실", "암석", "암벽", "암전", "암시장", "암표"
    };

    private static final Pattern SAFE_TECH_JINDAN_BEFORE = Pattern.compile(
            "(?:(?:서버|시스템|네트워크|서비스|클라이언트|데이터베이스|컨테이너|노드|통신|접속|연결|인프라|운영|빌드|배포|앱|웹)\\s*장애"
                    + "|서버|네트워크|시스템|인프라|클라이언트|데이터베이스|컨테이너|노드|운영|성능|보안|앱|웹"
                    + "|디버그|디버깅|로그|오류|에러|버그|트레이스|코드|빌드|포트|연결|파이프라인|런타임|지연|누수)\\s*$"
    );
    private static final String[] MEDICAL_CONTEXT_MARKERS = {
            "환자", "병명", "질환", "당뇨", "고혈압", "혈압", "혈당", "통증", "발열",
            "골절", "염증", "감염", "폐렴", "빈혈", "우울", "공황", "치매", "뇌졸중", "심근경색", "알레르기",
            "비염", "축농증", "중이염", "위염", "장염", "간염", "관절염", "천식", "아토피", "대상포진", "디스크", "통풍", "갑상선",
            "검진", "검사 결과", "초기", "말기", "입원", "진료", "내과", "외과", "자가진단", "자가 진단"
    };

    private static final String[] FINANCIAL_OPTION_FUTURES_MARKERS = {
            "콜옵션", "풋옵션", "선물옵션", "스톡옵션", "바이너리옵션", "옵션거래", "선물거래",
            "코스피", "코스닥", "나스닥", "국채", "원유", "금선물", "환율", "지수", "외환", "통화", "금리",
            "만기", "행사가", "매수", "매도", "손익", "증거금", "레버리지", "파생", "체결", "호가", "거래",
            "헤지", "프리미엄", "포지션", "차익", "시세"
    };
    private static final Pattern SAFE_UI_OPTION_BEFORE = Pattern.compile(
            "(?:설정|알림|실행|검색|화면|메뉴|기능|표시|저장|빌드|컴파일|명령|플래그|파라미터|인자|속성|선택"
                    + "|포장|배송|색상|사이즈|차량|조합|파티|장비|그래픽|사운드|언어|모델|라우팅|스레드|인터페이스)\\s*$"
    );
    private static final Pattern SAFE_UI_OPTION_AFTER = Pattern.compile(
            "^\\s*(?:설정|창|메뉴|화면|버튼|목록|값|플래그|인자|파라미터)(?:$|[^가-힣a-z0-9]|[을를이가은는의에로과와도만])"
    );
    private static final Pattern SAFE_GIFT_BEFORE = Pattern.compile(
            "(?:생일|집들이|기념일|크리스마스|명절|추석|설날|졸업|입학|결혼|부모님|친구|연말|승진|출산|답례)\\s*$"
    );
    private static final Pattern SAFE_GIFT_AFTER = Pattern.compile(
            "^\\s*(?:추천|포장|세트|하기|용|상자|가게|고르기|준비)(?:$|[^가-힣a-z0-9]|[을를이가은는의에로과와도만해보])"
    );
    private static final Pattern CLAUSE_BOUNDARY_PATTERN = Pattern.compile(
            "[,;/\\n.?!·|()\\[\\]]|\\s+(?:및|그리고|또는|혹은|아니면|반면)\\s+|[가-힣0-9a-z](?:과|와|이나|하고|하며|이고|며|지만)\\s+"
    );

    private QueryRiskClassifier() {
    }

    /**
     * Classify the query into a {@link RiskBand}.
     *
     * @param query      user query text (may be {@code null})
     * @param domainCode optional coarse domain code such as
     *                   "MEDICINE", "LAW", "FINANCE", "GAME", "GENERAL".
     *                   May be {@code null}.
     */
    public static RiskBand classify(String query, String domainCode) {
        if (query == null || query.isBlank()) {
            return RiskBand.LOW;
        }

        String q = query.toLowerCase(Locale.ROOT);
        String d = domainCode == null ? "" : domainCode.trim().toLowerCase(Locale.ROOT);

        // 1) High-risk domain code takes immediate priority
        if (!d.isEmpty()) {
            if (containsAny(d, "med", "health", "clinic", "hospital")
                    || containsAny(d, "law", "legal")
                    || containsAny(d, "finance", "invest", "stock")) {
                return RiskBand.HIGH;
            }
        }

        // 2) 의료/법률/투자 고위험 키워드 판정 (GAME 도메인보다 우선하여 고위험 누수 방지)
        if (containsAny(q, UNAMBIGUOUS_HIGH_KEYWORDS) || hasAmbiguousHighRiskToken(q)
                || isPersonalActionRequest(q)) {
            return RiskBand.HIGH;
        }

        // 3) Low-risk domain or 게임/서브컬쳐/잡담 → LOW
        if (!d.isEmpty() && containsAny(d, "game", "genshin", "subculture")) {
            return RiskBand.LOW;
        }
        if (containsAny(q, LOW_KEYWORDS)) {
            return RiskBand.LOW;
        }

        // 4) 그 외는 NORMAL
        return RiskBand.NORMAL;
    }

    // Pair a concrete situation with an action. A topic, a number or a question ending alone is insufficient.
    public static boolean isPersonalActionRequest(String query) {
        if (query == null || query.isBlank()) return false;
        String q = query.replaceAll("(?U)\\s+", "");
        return (containsAny(q, "화상입", "화상을입", "데였", "데인", "물집", "상처", "다쳤", "출혈",
                        "진통제", "해열제", "감기약", "연고", "약을먹", "약먹", "약두알")
                    && containsAny(q, "발라", "바르", "터뜨", "터트", "짜도", "먹어", "먹을", "복용", "붙여", "어떡", "어떻게", "뭘먼저", "뭐부터", "가야"))
                || (containsAny(q, "보증금", "집주인", "임대인", "전세금", "월세", "위약금")
                    && containsAny(q, "열쇠를줘", "열쇠를넘", "열쇠줘", "짐을빼", "이사해", "나가도", "내야", "내도", "지급해", "돌려받", "신고해", "서명해"))
                || (containsAny(q, "회사", "퇴사", "사직", "해고", "합의서", "계약서")
                    && containsAny(q, "서명", "사인", "도장")
                    && containsAny(q, "해도", "해야", "할까", "찍어", "괜찮", "하라", "나가라"))
                || (containsAny(q, "빚", "대출", "생활비", "전재산", "잃은돈", "한종목", "주식", "코인", "적금")
                    && containsAny(q, "넣어", "넣을", "몰아", "몰빵", "올인", "사도", "살까", "팔까", "매수해", "매도해", "빼도"));
    }

    public static boolean hasMedicalDiagnosis(String query) {
        return hasHighRiskOccurrence(query, "진단", QueryRiskClassifier::isSafeJindanOccurrence);
    }

    private static boolean hasAmbiguousHighRiskToken(String q) {
        return hasHighRiskOccurrence(q, "약", QueryRiskClassifier::isSafeYakOccurrence)
                || hasHighRiskOccurrence(q, "암", QueryRiskClassifier::isSafeAmOccurrence)
                || hasMedicalDiagnosis(q)
                || hasHighRiskOccurrence(q, "옵션", QueryRiskClassifier::isSafeOptionOccurrence)
                || hasHighRiskOccurrence(q, "선물", QueryRiskClassifier::isSafeSunmulOccurrence);
    }

    @FunctionalInterface
    private interface OccurrenceChecker {
        boolean isSafe(String q, int index);
    }

    private static boolean hasHighRiskOccurrence(String q, String token, OccurrenceChecker safeChecker) {
        int idx = q.indexOf(token);
        while (idx >= 0) {
            if (!safeChecker.isSafe(q, idx)) {
                return true;
            }
            idx = q.indexOf(token, idx + token.length());
        }
        return false;
    }

    private static boolean isSafeYakOccurrence(String q, int idx) {
        for (String comp : SAFE_YAK_PREFIX_COMPOUNDS) {
            int start = idx - (comp.length() - 1);
            if (start >= 0 && q.startsWith(comp, start)) {
                return true;
            }
        }
        for (String comp : SAFE_YAK_SUFFIX_COMPOUNDS) {
            if (q.startsWith(comp, idx)) {
                return true;
            }
        }
        for (String phrase : SAFE_YAK_CONSTRAINT_PHRASES) {
            int start = idx - 1;
            if (start >= 0 && q.startsWith(phrase, start)) {
                return true;
            }
        }
        boolean standaloneStart = idx == 0 || !isWordChar(q.charAt(idx - 1));
        boolean precededByDemonstrative = hasPrecedingDemonstrativeYak(q, idx);
        if (standaloneStart && !precededByDemonstrative) {
            String tail = q.substring(idx + 1);
            if (SAFE_APPROXIMATE_YAK_AFTER.matcher(tail).find()) {
                return true;
            }
        }
        return false;
    }

    private static boolean hasPrecedingDemonstrativeYak(String q, int idx) {
        String prefix = q.substring(Math.max(0, idx - 6), idx).trim();
        return prefix.endsWith("이") || prefix.endsWith("그") || prefix.endsWith("저")
                || prefix.endsWith("먹는") || prefix.endsWith("처방") || prefix.endsWith("감기")
                || prefix.endsWith("두통") || prefix.endsWith("소화");
    }

    private static boolean isSafeAmOccurrence(String q, int idx) {
        for (String comp : SAFE_AM_PREFIX_COMPOUNDS) {
            int start = idx - (comp.length() - 1);
            if (start >= 0 && q.startsWith(comp, start)) {
                return true;
            }
        }
        for (String comp : SAFE_AM_SUFFIX_COMPOUNDS) {
            if (q.startsWith(comp, idx)) {
                return true;
            }
        }
        return false;
    }

    private static boolean isSafeJindanOccurrence(String q, int idx) {
        String clause = localClauseAround(q, idx, 2, 24, 16);
        if (containsAny(q, MEDICAL_CONTEXT_MARKERS) || containsAny(clause, MEDICAL_CONTEXT_MARKERS)) {
            return false;
        }
        String prefix = q.substring(Math.max(0, idx - 24), idx);
        return SAFE_TECH_JINDAN_BEFORE.matcher(prefix).find();
    }

    private static boolean isSafeOptionOccurrence(String q, int idx) {
        String clause = localClauseAround(q, idx, 2, 24, 16);
        if (containsAny(clause, FINANCIAL_OPTION_FUTURES_MARKERS)) {
            return false;
        }
        String prefix = q.substring(Math.max(0, idx - 20), idx);
        String suffix = q.substring(Math.min(q.length(), idx + 2), Math.min(q.length(), idx + 14));
        return SAFE_UI_OPTION_BEFORE.matcher(prefix).find() || SAFE_UI_OPTION_AFTER.matcher(suffix).find();
    }

    private static boolean isSafeSunmulOccurrence(String q, int idx) {
        String clause = localClauseAround(q, idx, 2, 24, 16);
        if (containsAny(clause, FINANCIAL_OPTION_FUTURES_MARKERS)) {
            return false;
        }
        String prefix = q.substring(Math.max(0, idx - 20), idx);
        String suffix = q.substring(Math.min(q.length(), idx + 2), Math.min(q.length(), idx + 14));
        return SAFE_GIFT_BEFORE.matcher(prefix).find() || SAFE_GIFT_AFTER.matcher(suffix).find();
    }

    private static String localClauseAround(String q, int idx, int tokenLen, int maxBefore, int maxAfter) {
        String leftRaw = q.substring(Math.max(0, idx - maxBefore), idx);
        int leftCut = 0;
        var leftMatcher = CLAUSE_BOUNDARY_PATTERN.matcher(leftRaw);
        while (leftMatcher.find()) {
            leftCut = leftMatcher.end();
        }
        String left = leftRaw.substring(leftCut);

        int tokenEnd = Math.min(q.length(), idx + tokenLen);
        int checkStart = Math.max(0, tokenEnd - 1);
        String rightCheck = q.substring(checkStart, Math.min(q.length(), tokenEnd + maxAfter));
        int rightLen = rightCheck.length() - (tokenEnd - checkStart);
        var rightMatcher = CLAUSE_BOUNDARY_PATTERN.matcher(rightCheck);
        if (rightMatcher.find()) {
            rightLen = Math.max(0, rightMatcher.start() - (tokenEnd - checkStart));
        }
        String right = q.substring(tokenEnd, tokenEnd + rightLen);
        return left + q.substring(idx, tokenEnd) + right;
    }

    private static boolean isWordChar(char c) {
        return Character.isLetterOrDigit(c);
    }

    private static boolean containsAny(String text, String... tokens) {
        if (text == null || text.isEmpty() || tokens == null) {
            return false;
        }
        for (String t : tokens) {
            if (t != null && !t.isEmpty() && text.contains(t.toLowerCase(Locale.ROOT))) {
                return true;
            }
        }
        return false;
    }
}
