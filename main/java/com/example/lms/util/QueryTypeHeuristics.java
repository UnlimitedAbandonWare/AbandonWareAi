package com.example.lms.util;

import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/**
 * Lightweight query-type heuristics used by fail-soft guards.
 *
 * <p>Goal: keep logic deterministic and cheap so it can be used inside hot paths
 * (guards, retries, aux fallbacks) without depending on heavyweight NLP models.
 */
public final class QueryTypeHeuristics {

    private QueryTypeHeuristics() {
    }

    private static final Pattern TOKEN_SPLIT = Pattern.compile("\\s+|[\\u3000-\\u303F\\p{Punct}\\p{P}]");
    private static final Pattern HAS_HANGUL_OR_LETTER = Pattern.compile(".*[\\p{IsHangul}\\p{L}].*");
    private static final Pattern DIGITS_ONLY = Pattern.compile("\\d+");
    private static final Pattern SCOPED_LEADING_CONNECTIVE = Pattern.compile(
            "(?iu)^(?:(?:그럼|그러면|혹시|근데|그런데|그리고)[,，]?\\h+)+");
    private static final String TYPED_ENTITY = "(?:인물|캐릭터|기능|도구|장치|제품|서비스|모델|프로젝트|개념|기술|기체)";
    private static final String SCOPED_DETAIL_FACET = "(?:(?:기본|전투|작동|정확한|주요)\\h+)?"
            + "(?:등급|원소|무기|역할|동작|방식|제약|지원|비용|장단점|설정|사양|특징|사용법|출시)";
    private static final Pattern SCOPED_DETAIL_TAIL = Pattern.compile(
            "^" + SCOPED_DETAIL_FACET + "(?:(?:\\h*[,·]\\h*|(?:과|와|랑|하고)\\h+|\\h+및\\h+)"
                    + SCOPED_DETAIL_FACET + "){0,7}(?:이|가|은|는|을|를)?\\h+"
                    + "(?:궁금해(?:요)?|알려\\h*(?:줘|주세요)|설명해\\h*(?:줘|주세요))[?.!？！。]*$");
    private static final Pattern SCOPED_TYPED_PRIVATE_SCOPE = Pattern.compile(
            "(?:^|\\h)(?:사내|교내|내부|비공개|(?:우리|저희|내|당사)\\h*(?:회사|팀|학교|기관|조직|프로젝트)"
                    + "|(?:회사|팀|학교|기관|조직)\\h+내)");
    private static final Pattern SCOPED_ENTITY_QUESTION = Pattern.compile(
            "^([\\p{L}\\p{N}·+.#@/_-]{2,40}?(?:[ \\t]+[\\p{L}\\p{N}·+.#@/_-]{1,24}){0,3})"
                    + "(?:(?:에서의|에서|에)[ \\t]+|(?:에서의|에서)(?=[A-Za-z]))"
                    + "([\\p{L}\\p{N}·+.#@/_-]{2,40}?(?:[ \\t]+[\\p{L}\\p{N}·+.#@/_-]{1,24}?){0,3})(?:이|가|은|는)?[ \\t]+"
                    + "(?:(?:이?란[ \\t]+)?(?:뭐냐|뭐야|뭐예요|뭐에요|뭔가요|뭔지|뭐죠|누구냐|누구야|누구예요|누구인가요|누군가요|무엇인가요|무엇이야|무엇이냐|무엇입니까|누구입니까)"
                    + "|(?<typed>(?:어떤|무슨)[ \\t]+" + TYPED_ENTITY
                    + "(?:이야|야|이에요|예요|인가요|입니까)))(?:[?？][ \\t]+(?<facets>[^\\r\\n]{2,125})|[?.!？！]*)$");
    private static final Pattern SCOPED_ENTITY_QUESTION_EN = Pattern.compile(
            "(?iu)^(?:what(?:'s|\\s+is)|who(?:'s|\\s+is))\\s+(?:(?:the|a|an)\\s+)?"
                    + "([\\p{L}\\p{N}+.#@/_-]{2,40}(?:\\s+[\\p{L}\\p{N}+.#@/_-]{1,24}){0,3})\\s+in\\s+(?:the\\s+)?"
                    + "([\\p{L}\\p{N}+.#@/_-]{2,40}(?:\\s+[\\p{L}\\p{N}+.#@/_-]{1,24}){0,3})[?.!？！]*$");
    private static final Pattern UNQUALIFIED_NAME_DEFINITION = Pattern.compile(
            "^((?=[\\p{L}\\p{N}-]*\\p{L})[\\p{L}\\p{N}][\\p{L}\\p{N}-]{1,31}?)(?:이|가|은|는)?[ \\t]+"
                    + "(?:뭐냐|뭐야|뭐지|뭐예요|뭐에요|뭔가요|뭐죠|누구냐|누구야|누구예요|누구인가요|누군가요)"
                    + "[?.!？！。]*$");
    private static final Pattern MULTIWORD_NAME_DEFINITION = Pattern.compile(
            "^([\\p{L}][\\p{L}\\p{N}·-]{0,23}(?:\\h+[\\p{L}\\p{N}][\\p{L}\\p{N}·-]{0,23}){1,4})"
                    + "\\h+(?:뭐냐|뭐야|뭐지|뭐예요|뭐에요|뭔가요|뭐죠|무엇인가요)[?.!？！。]*$");
    private static final java.util.Set<String> TIMELESS_CONCEPT_NAMES = java.util.Map.ofEntries(
            java.util.Map.entry("heap", true), java.util.Map.entry("stack", true),
            java.util.Map.entry("queue", true), java.util.Map.entry("tree", true),
            java.util.Map.entry("graph", true), java.util.Map.entry("hash", true),
            java.util.Map.entry("array", true), java.util.Map.entry("list", true),
            java.util.Map.entry("map", true), java.util.Map.entry("set", true),
            java.util.Map.entry("vector", true), java.util.Map.entry("matrix", true),
            java.util.Map.entry("class", true), java.util.Map.entry("object", true),
            java.util.Map.entry("interface", true), java.util.Map.entry("method", true),
            java.util.Map.entry("function", true), java.util.Map.entry("variable", true),
            java.util.Map.entry("pointer", true), java.util.Map.entry("thread", true),
            java.util.Map.entry("process", true), java.util.Map.entry("mutex", true),
            java.util.Map.entry("semaphore", true), java.util.Map.entry("deadlock", true),
            java.util.Map.entry("socket", true), java.util.Map.entry("cache", true),
            java.util.Map.entry("index", true), java.util.Map.entry("transaction", true),
            java.util.Map.entry("recursion", true), java.util.Map.entry("iteration", true),
            java.util.Map.entry("induction", true), java.util.Map.entry("siphon", true),
            java.util.Map.entry("entropy", true), java.util.Map.entry("gravity", true),
            java.util.Map.entry("osmosis", true), java.util.Map.entry("photosynthesis", true),
            java.util.Map.entry("algorithm", true), java.util.Map.entry("compiler", true),
            java.util.Map.entry("kernel", true), java.util.Map.entry("sort", true),
            java.util.Map.entry("tcp", true), java.util.Map.entry("udp", true),
            java.util.Map.entry("ip", true), java.util.Map.entry("http", true),
            java.util.Map.entry("https", true), java.util.Map.entry("dns", true),
            java.util.Map.entry("tls", true), java.util.Map.entry("ssl", true),
            java.util.Map.entry("ssh", true), java.util.Map.entry("rest", true),
            java.util.Map.entry("grpc", true), java.util.Map.entry("graphql", true),
            java.util.Map.entry("sql", true), java.util.Map.entry("nosql", true),
            java.util.Map.entry("json", true), java.util.Map.entry("xml", true),
            java.util.Map.entry("yaml", true), java.util.Map.entry("html", true),
            java.util.Map.entry("css", true), java.util.Map.entry("dom", true),
            java.util.Map.entry("jwt", true), java.util.Map.entry("oauth", true),
            java.util.Map.entry("cors", true), java.util.Map.entry("csrf", true),
            java.util.Map.entry("xss", true), java.util.Map.entry("api", true),
            java.util.Map.entry("sdk", true), java.util.Map.entry("ide", true),
            java.util.Map.entry("cli", true), java.util.Map.entry("gui", true),
            java.util.Map.entry("orm", true), java.util.Map.entry("jvm", true),
            java.util.Map.entry("jdk", true), java.util.Map.entry("jre", true),
            java.util.Map.entry("cpu", true), java.util.Map.entry("gpu", true),
            java.util.Map.entry("npu", true), java.util.Map.entry("ram", true),
            java.util.Map.entry("rom", true), java.util.Map.entry("ssd", true),
            java.util.Map.entry("hdd", true), java.util.Map.entry("rag", true),
            java.util.Map.entry("llm", true), java.util.Map.entry("oop", true),
            java.util.Map.entry("mvc", true), java.util.Map.entry("crud", true),
            java.util.Map.entry("acid", true),
            java.util.Map.entry("재귀", true), java.util.Map.entry("재귀함수", true),
            java.util.Map.entry("정렬", true), java.util.Map.entry("탐색", true),
            java.util.Map.entry("이진탐색", true), java.util.Map.entry("배열", true),
            java.util.Map.entry("연결리스트", true), java.util.Map.entry("변수", true),
            java.util.Map.entry("상수", true), java.util.Map.entry("함수", true),
            java.util.Map.entry("메서드", true), java.util.Map.entry("클래스", true),
            java.util.Map.entry("객체", true), java.util.Map.entry("인터페이스", true),
            java.util.Map.entry("상속", true), java.util.Map.entry("다형성", true),
            java.util.Map.entry("캡슐화", true), java.util.Map.entry("추상화", true),
            java.util.Map.entry("트랜잭션", true), java.util.Map.entry("프로세스", true),
            java.util.Map.entry("스레드", true), java.util.Map.entry("코루틴", true),
            java.util.Map.entry("인덱스", true), java.util.Map.entry("포인터", true),
            java.util.Map.entry("스택", true), java.util.Map.entry("큐", true),
            java.util.Map.entry("덱", true), java.util.Map.entry("해시", true),
            java.util.Map.entry("트리", true), java.util.Map.entry("그래프", true),
            java.util.Map.entry("힙", true), java.util.Map.entry("알고리즘", true),
            java.util.Map.entry("자료구조", true), java.util.Map.entry("컴파일러", true),
            java.util.Map.entry("인터프리터", true), java.util.Map.entry("운영체제", true),
            java.util.Map.entry("네트워크", true), java.util.Map.entry("프로토콜", true),
            java.util.Map.entry("데이터베이스", true), java.util.Map.entry("메모리", true),
            java.util.Map.entry("캐시", true), java.util.Map.entry("동기화", true),
            java.util.Map.entry("비동기", true), java.util.Map.entry("데드락", true),
            java.util.Map.entry("교착상태", true), java.util.Map.entry("세마포어", true),
            java.util.Map.entry("뮤텍스", true), java.util.Map.entry("소켓", true),
            java.util.Map.entry("암호화", true), java.util.Map.entry("직렬화", true),
            java.util.Map.entry("정규식", true), java.util.Map.entry("미분", true),
            java.util.Map.entry("적분", true), java.util.Map.entry("행렬", true),
            java.util.Map.entry("벡터", true), java.util.Map.entry("확률", true),
            java.util.Map.entry("통계", true), java.util.Map.entry("광합성", true),
            java.util.Map.entry("삼투압", true), java.util.Map.entry("중력", true),
            java.util.Map.entry("엔트로피", true), java.util.Map.entry("인플레이션", true),
            java.util.Map.entry("금리", true), java.util.Map.entry("환율", true),
            java.util.Map.entry("시간", true), java.util.Map.entry("날씨", true),
            java.util.Map.entry("오늘", true), java.util.Map.entry("내일", true),
            java.util.Map.entry("가격", true), java.util.Map.entry("뜻", true),
            java.util.Map.entry("의미", true), java.util.Map.entry("개념", true),
            java.util.Map.entry("차이", true), java.util.Map.entry("이유", true),
            java.util.Map.entry("방법", true), java.util.Map.entry("예시", true),
            java.util.Map.entry("원리", true)
    ).keySet();
    private static final Pattern TIMELESS_CONCEPT_SUFFIX = Pattern.compile(
            "(?:원리|개념|정의|차이|알고리즘|자료구조|함수|법칙|공식|정리|이론|구조|방식|기법|패턴|메커니즘)$");
    private static final Pattern ORGANIZATION_NAME_DEFINITION = Pattern.compile(
            "^([\\p{L}][\\p{L}\\p{N}·.&_-]{1,31}"
                    + "[ \\t]+(?:엔터테인먼트|홀딩스|스튜디오|프로덕션|코퍼레이션|컴퍼니))"
                    + "(?:이|가|은|는)?[ \\t]+(?:뭐냐|뭐야|뭐지|뭐예요|뭐에요|뭔가요|뭐죠)[?.!？！。]*$");
    private static final String COMPANY_NAME_WORD = "[\\p{L}\\p{N}][\\p{L}\\p{N}·.&+_-]{0,31}?";
    private static final Pattern COMPANY_NAME_DEFINITION = Pattern.compile(
            "^(" + COMPANY_NAME_WORD + "(?:\\h+" + COMPANY_NAME_WORD + "){0,4})"
                    + "(?:이|가|은|는)?\\h+(?:무슨|어떤)\\h+회사(?:야|예요|에요|인가요|입니까|인가|냐|죠|인지)"
                    + "[?.!？！。]*$");
    private static final Pattern COMPANY_SUBJECT_SCOPE = Pattern.compile(
            "(?iu)(?:^|\\h)(?:[\\p{L}\\p{N}]{1,32}에서(?:의|만)?|회사|업체|기업|내가|네가|"
                    + "(?:문서|자료|보고서)에\\h+따르면|"
                    + "내|우리|저희|당사|사내|첨부|본|찾은|읽은|나온|나오는|말한|공유한|보여준|언급한|적힌|"
                    + "동명의|같은|채용|비교|및|또는|대)(?=\\h|$)");
    private static final Pattern COMPANY_SUBJECT_COORDINATION = Pattern.compile(
            "[\\p{L}\\p{N}]\\h*하고\\h+(?=[\\p{L}\\p{N}])");
    private static final java.util.Set<String> COMPANY_SUBJECT_LABELS = java.util.Set.of(
            "주식회사", "대표", "ceo", "협력사");
    private static final Pattern CONTEXTUAL_ORGANIZATION_NAME = Pattern.compile(
            "^(?:이|그|저|제가|네가|(?:내|우리|저희|너희|당사)(?:가|팀|회사|학교|기관|조직)?|"
                    + "방금|아까|어제|오늘|지난번|예전|이전|해당|현재|어떤|무슨|사내|내부|비공개|"
                    + "[\\p{IsHangul}]{0,12}(?:만든|준비한|추천받은))[ \\t]+");
    private static final Pattern LOCAL_LOOKUP_SCOPE = Pattern.compile(
            "(?iu)(?:(?:이|우리|지난|이전|앞선|현재|해당|그)?[ \\t]*(?:대화|채팅|문장|본문|문서|첨부(?:파일)?|파일|코드|질문|답변)(?:내용)?|여기|거기|위|아래|이곳|그곳"
                    + "|(?:this|the|current|previous|our)?\\s*(?:chat|conversation|text|document|attachment|file|code|context|message|here|there))");
    private static final Pattern MULTI_ENTITY_CONJUNCTION = Pattern.compile(
            "(?iu)(?:[\\p{L}\\p{N}](?:와|과|랑|이랑)[ \\t]+[\\p{L}\\p{N}]|\\b(?:vs\\.?|versus|and|or)\\b|,)");
    private static final Pattern TOPIC_SHIFT_SCOPE_PHRASE = Pattern.compile(
            "(?iu)(?:다른\\s*주제|주제\\s*바꿔|별개|상관없|무관)");
    private static final Pattern WEB_LOCATOR = Pattern.compile("(?iu)https?://[^\\s<>]+");
    private static final String NAME_TOKEN = "[\\p{L}\\p{N}·+.#_-]{2,40}?";
    private static final String TEAM_FACET = "(?:조합|시너지|파티|잘\\s*맞|같이\\s*(?:쓸|쓰|사용))";
    private static final Pattern TEAM_FACET_PATTERN = Pattern.compile(TEAM_FACET);
    private static final Pattern TEAM_REQUEST_START = Pattern.compile(
            "^(?:좋은|괜찮은|최적|추천|어느|어떤|무슨|잘\\s*맞|같이|함께|어울리|조합|시너지|파티)");
    private static final java.util.Set<String> LOCAL_CORRECTION_TERMS = java.util.Set.of(
            "원문", "요약", "번역", "답변", "설명", "문장", "텍스트", "생략", "제외", "자세히", "간단히",
            "표", "목록", "리스트", "불릿", "마크다운", "코드", "형식", "포맷", "한글", "한국어", "영어");
    private static final Pattern SEARCH_RESTRICTION_TAIL = Pattern.compile(
            "[,.;!?。？！\\s]+(?:(?:추가(?:로)?|웹|외부|새로운)\\s*)?검색(?:은|을)?\\s*하지\\s*"
                    + "(?:말(?:고|아|아줘|아주세요)|마(?:요|세요)?)(?=\\s|$|[,.!?。？！]).*$");
    private static final Pattern RECOMMENDATION_ENTITY = Pattern.compile(
            "^(?:(?<scope>[\\p{L}\\p{N}· .+#-]{2,40}?)(?:에서는|에서)\\s+)?"
                    + "(?<name>" + NAME_TOKEN + ")(?:(?:(?<partner>이랑|랑|와|과)|한테|에게|의|용|(?:을|를)\\s+넣어서)\\s+"
                    + "|\\s+하고\\s+|\\s+(?=(?:조합|시너지|파티)(?:\\s|[은는이가을를?？！]|$)))"
                    + "(?<facet>[^\\r\\n]{0,30}?(?:" + TEAM_FACET + "|무기|장비|호환|성능|가격|출시|"
                    + "사용법|운용|설정|구성|스킬)[^\\r\\n]{0,60})$");
    private static final String CORRECTION_ENTITY_TOKEN =
            "[\\p{L}\\p{N}·+.#_-]{2,40}?(?:\\s+[0-9][0-9.a-zA-Z_-]{0,15})?";
    private static final Pattern SUBJECT_CORRECTION = Pattern.compile(
            "^(?:(?:아니[,，]?|정정(?:합니다)?[:：,，]?)\\s+)?(?<excluded>" + CORRECTION_ENTITY_TOKEN + ")(?:은|는|이|가|을|를)?\\s*"
                    + "(?:아니라|아니고|말고|빼고)\\s+(?<subject>" + CORRECTION_ENTITY_TOKEN + ")"
                    + "(?:이야|야|이에요|예요|입니다|으로|로)?[,.!?，。？！]*"
                    + "(?:\\s+(?<facet>(?:기준(?:으로)?\\s*)?(?:(?:좋은\\s+)?(?:조합|시너지|파티)"
                    + "|설명|설정|구성|성능|가격|사용법|운용|차이|특징|장단점|예시|방법|호환|무기|장비|스킬)[^\\r\\n]{0,50}))?[?.!？！。]*$");
    private static final Pattern EXPLICIT_CREATIVE_REQUEST = Pattern.compile(
            "(?iu)(?:상상해서|상상해\\s*(?:줘|봐)|가상(?:의)?\\s*(?:대사|설정|이야기)|"
                    + "비공식\\s*(?:팀|컨셉)|창작해|\\b(?:fictional|invent|make up)\\b)");
    private static final java.util.Set<String> LOCAL_LOOKUP_REFERENTS = java.util.Set.of(
            "그게", "이게", "저게", "그거", "이거", "저거", "그것", "이것", "저것", "우리", "너희", "당신",
            "무엇", "뭐", "누구", "어떤", "어느", "무슨",
            "it", "this", "that", "these", "those", "they", "them", "what", "who", "which",
            "weather", "time", "date", "temperature", "price", "problem", "issue", "error");
    private static final java.util.Set<String> LOCAL_DEFINITION_REFERENTS = java.util.Set.of(
            "이름", "설정", "내역", "기록", "내용", "name", "settings");

    public record ScopedEntity(String scope, String name) {
        public String searchTerms() {
            return (scope + " " + name).strip();
        }

        public boolean isMentionedIn(String text) {
            if (text == null || text.isBlank()) {
                return false;
            }
            String[] parts = name.trim().split("\\s+");
            StringBuilder quoted = new StringBuilder();
            for (int i = 0; i < parts.length; i++) {
                if (i > 0) {
                    quoted.append("\\s+");
                }
                quoted.append(Pattern.quote(parts[i]));
            }
            String exactName = "(?iu)(?<![\\p{L}\\p{N}])" + quoted
                    + "(?=(?:(?:은|는|이|가|을|를|의|도|와|과|로|으로|에게|한테|이랑|랑|용))?(?![\\p{L}\\p{N}]))";
            return Pattern.compile(exactName).matcher(WEB_LOCATOR.matcher(text).replaceAll(" ")).find();
        }
    }

    public record RecommendationQuestion(ScopedEntity subject, String facet) {
        public String searchTerms() {
            String label = facet.strip().replaceFirst("^(?:좋은|추천)\\s+", "")
                    .replaceFirst("\\s+(?:뭐냐|뭐야|무엇인가요|추천해\\s*줘|알려\\s*줘)[?.!？！。]*$", "")
                    .replaceFirst("[?.!？！。]+$", "");
            return subject.searchTerms() + " " + switch (label) {
                case "조합", "조합이", "조합은", "파티", "파티가", "파티는", "팀", "팀은" -> "추천 파티 조합";
                case "무기", "무기가", "무기는", "무기 추천" -> "추천 무기";
                default -> facet;
            };
        }
    }

    /** Recover the name from the user's grammar without rewriting it to a catalog candidate. */
    private static boolean hasExcludedScopeOrTopicShift(
            String text, QueryIntentSignals.IntentSignalResult intent) {
        String safeText = text == null ? "" : text;
        return intent.hasNegationOrException() || TOPIC_SHIFT_SCOPE_PHRASE.matcher(safeText).find();
    }

    private static String normalizedExtractionQuery(String query) {
        var normalized = KoreanQueryNormalizer.normalize(query);
        String text = normalized.normalized();
        // Trailing punctuation inferred for intent matching is not part of an extracted facet.
        return normalized.punctuationProfile().terminalPunctuationAdded()
                ? text.substring(0, text.length() - 1) : text;
    }

    public static RecommendationQuestion recommendationEntityQuestion(String query) {
        if (query == null || query.isBlank()) return null;
        var normalized = SCOPED_LEADING_CONNECTIVE.matcher(normalizedExtractionQuery(query)).replaceFirst("");
        normalized = SEARCH_RESTRICTION_TAIL.matcher(normalized).replaceFirst("").strip();
        var intent = QueryIntentSignals.analyze(normalized);
        var match = RECOMMENDATION_ENTITY.matcher(normalized);
        if (!match.matches() || hasExcludedScopeOrTopicShift(normalized, intent)
                || intent.comparisonCue()) return null;
        String scope = match.group("scope") == null ? "" : match.group("scope").strip();
        String name = match.group("name");
        String facet = match.group("facet");
        if (match.group("partner") != null && TEAM_FACET_PATTERN.matcher(facet).find()
                && !TEAM_REQUEST_START.matcher(facet).find()) return null;
        if (MULTI_ENTITY_CONJUNCTION.matcher(facet).find() || LOCAL_LOOKUP_SCOPE.matcher(name).matches()
                || LOCAL_LOOKUP_REFERENTS.contains(name.toLowerCase(Locale.ROOT)) || isStopToken(name)
                || (!scope.isEmpty() && !isValidScopedPair(scope, name))) return null;
        return new RecommendationQuestion(new ScopedEntity(scope, name), facet);
    }

    /** A literal correction provides a positive subject and an excluded name for this turn. */
    public record SubjectCorrection(String subject, String excluded, String facet) {
        public String searchTerms() {
            return facet == null ? subject : subject + " " + facet;
        }
    }

    public static boolean isExplicitCreativeRequest(String query) {
        return query != null && !query.matches("(?s).*(?:답하지|쓰지|작성하지)\\s*(?:말|마).*")
                && EXPLICIT_CREATIVE_REQUEST.matcher(query).find();
    }

    public static SubjectCorrection explicitSubjectCorrection(String query) {
        if (query == null || query.isBlank()) return null;
        var normalized = SCOPED_LEADING_CONNECTIVE.matcher(normalizedExtractionQuery(query)).replaceFirst("");
        var match = SUBJECT_CORRECTION.matcher(normalized);
        if (!match.matches()) return null;
        String subject = match.group("subject");
        String excluded = match.group("excluded");
        if (subject.equalsIgnoreCase(excluded) || isStopToken(subject)
                || LOCAL_CORRECTION_TERMS.contains(subject) || LOCAL_CORRECTION_TERMS.contains(excluded)
                || LOCAL_LOOKUP_REFERENTS.contains(subject.toLowerCase(Locale.ROOT))) return null;
        return new SubjectCorrection(subject, excluded, match.group("facet"));
    }

    private static final Pattern JAVA_JEP = Pattern.compile("(?iu)\\bjep[\\s-]*([0-9]{1,5})(?![0-9])");
    private static final Pattern JAVA_SE = Pattern.compile("(?iu)(?:java|자바)\\s*se\\s*([0-9]{1,3})(?![0-9])");
    private static final Pattern JAVA_SPEC = Pattern.compile("(?iu)\\bjls\\b|language\\s+spec(?:ification)?|언어\\s*(?:명세|규격|사양)");
    private static final Pattern JEP_CITATION_QUOTE = Pattern.compile(
            "\"[^\"\\r\\n]*\"|“[^”]*”|‘[^’]*’|`[^`\\r\\n]+`|(?<![\\p{L}\\p{N}])'[^'\\r\\n]+'(?![\\p{L}\\p{N}])");
    private static final Pattern NAMED_JEP_PAIR_CITATION = Pattern.compile(
            "(?iu)(?:^|[.!?]\\s*)(?:please\\s+)?cite\\s+(?:(?:the|both)\\s+)?"
                    + "(?:official\\s+)?(?:documents?|jeps?|sources?)\\s*(?=[.!?]|$)"
                    + "|인용해\\s*(?:줘|주세요|주십시오)"
                    + "|(?:근거|출처|원문|링크)(?:를|을|도)?\\s*(?:(?:각각|함께|같이|본문에)\\s*){0,2}"
                    + "(?:붙여|달아|제시해|남겨|포함해)\\s*(?:줘|주세요|주십시오)");
    private static final Pattern NAMED_JEP_PAIR_EXCLUSION = Pattern.compile(
            "(?iu)\\b(?:two|2)\\s+(?:(?:independent|distinct|different|separate)\\s+)?official\\s+(?:sources?|pages?|documents?)\\b"
                    + "|\\b(?:independent|distinct|different|separate)\\s+(?:official\\s+)?(?:sources?|publishers?|authorities|organizations?)\\b"
                    + "|\\b(?:second|third|another|additional)\\s+(?:publishers?|authorities|organizations?)\\b"
                    + "|\\b(?:sources?|publishers?|authorities)\\s+(?:(?:must|should)\\s+be|are)\\s+(?:independent|distinct|different|separate)\\b"
                    + "|공식\\s*(?:원문|출처|자료)\\s*(?:두|2)\\s*(?:곳|개|건)"
                    + "|(?:서로\\s*다른|독립(?:적(?:인)?)?)\\s*(?:공식\\s*)?(?:출처|발행처|기관)"
                    + "|\\b(?:without|no)\\s+(?:any\\s+)?(?:citing|citations?|references?|links?)\\b"
                    + "|\\b(?:do not|don't|never|avoid)\\s+(?:cite|(?:include|give|provide|add|attach)\\s+"
                    + "(?:(?:the|any|official)\\s+){0,2}(?:citations?|links?|sources?|references?))\\b"
                    + "|인용\\s*(?:하지\\s*(?:마|말|않)|없이)|(?:출처|링크|근거)\\s*(?:를|는|은)?\\s*"
                    + "(?:빼|생략|없이|(?:제시|포함|제공|추가|첨부)하지\\s*(?:마|말|않))");
    private static final Pattern JAVA_COMPACT_CONSTRUCTOR = Pattern.compile(
            "(?iu)\\bcompact\\s+(?:canonical\\s+)?constructors?\\b|컴팩트\\s*(?:정규\\s*)?생성자");

    public static boolean compactRecordConstructorQuestion(String query) {
        return query != null && JAVA_COMPACT_CONSTRUCTOR.matcher(query).find();
    }

    private static final Pattern API_EDITION = Pattern.compile(
            "(?iu)(?<![a-z0-9])(?:java(?:\\s*se)?|자바|jdk)\\s*([1-9][0-9]?(?:\\.[0-9]+)?)(?![0-9])");
    private static final Pattern COLLECTION_TYPE = Pattern.compile(
            "(?<![A-Za-z0-9_$.])(?:java\\.util\\.)?"
                    + "(ArrayList|LinkedList|HashSet|LinkedHashSet|TreeSet|HashMap|LinkedHashMap|TreeMap"
                    + "|ArrayDeque|Collection|List|Set|Map|Queue|Deque)(?![A-Za-z0-9_$])");

    private static final Pattern STREAM_TYPE = Pattern.compile(
            "(?<![A-Za-z0-9_$.])(?:java\\.util\\.stream\\.)?"
                    + "((?:Base|Int|Long|Double)?Stream|Collectors?)(?![A-Za-z0-9_$])");
    private static final Pattern METHOD_CALL = Pattern.compile("\\.[a-zA-Z_$][\\w$]*\\h*\\(");
    private static final Pattern JAVA_API_CONTEXT = Pattern.compile("(?iu)(?<![a-z0-9])(?:java|jdk|자바)(?![a-z0-9])");
    private static final Pattern API_SCOPE_OVERRIDE = Pattern.compile(
            "(?iu)\\d|://|최신|현행|현재|최초|부터|이후|버전|비교|두\\s*(?:개|곳|건|문서|출처)|"
                    + "여러|각각|다른|제외|빼고|말고|빼줘|아닌|금지|"
                    + "\\b(?:latest|current|version|since|compare|multiple|two|both|except|excluding|exclude|without|not)\\b");
    private static final Pattern RETURN_TYPE_LINK = Pattern.compile(
            "(?i)\\.[a-z_$][\\w$]*\\h*\\(\\h*\\)\\h*(?:(?:이|가)?\\h*반환하는|returns?\\h+(?:an?\\h+|the\\h+)?)\\h*");

    private static JavaOfficialSource officialUtilApi(String query, String lower) {
        if (!(lower.contains("oracle") || lower.contains("오라클")
                || lower.contains("공식") || lower.contains("official"))) return null;
        var edition = API_EDITION.matcher(query);
        var type = COLLECTION_TYPE.matcher(query);
        var stream = STREAM_TYPE.matcher(query);
        boolean collectionType = type.find();
        boolean streamType = stream.find();
        if (!collectionType && !streamType) return null;
        boolean explicitEdition = edition.find();
        if (!explicitEdition) {
            // Use the project's Java SE baseline only for one unqualified method lookup.
            // The fetched publisher page and its member must still pass verification.
            if (!JAVA_API_CONTEXT.matcher(query).find() || API_SCOPE_OVERRIDE.matcher(query).find()
                    || JAVA_SPEC.matcher(query).find()
                    || QueryIntentSignals.analyze(query).hasRecencyCue()) return null;
        }
        if (collectionType && streamType) {
            // A method's explicitly described return type is not a second documentation target.
            var owner = stream.start() < type.start() ? stream : type;
            var result = owner == stream ? type : stream;
            if (!RETURN_TYPE_LINK.matcher(query).region(owner.end(), result.start()).matches()
                    || METHOD_CALL.matcher(query).region(result.end(), query.length()).lookingAt()
                    || result.find() || QueryIntentSignals.analyze(query).comparisonCue()) return null;
            streamType = owner == stream;
        }
        if (streamType) type = stream;
        if (!explicitEdition || !lower.contains("api")) {
            var call = METHOD_CALL.matcher(query);
            if (!call.find() || call.start() != type.end() || call.find()) return null;
        }
        String version = explicitEdition ? edition.group(1) : "17";
        String name = type.group(1);
        if (version.contains(".") || Integer.parseInt(version) < 9 || hasDifferentVersion(edition, version)
                || hasDifferentVersion(type, name)) return null;
        return new JavaOfficialSource("docs.oracle.com",
                "/en/java/javase/" + version + "/docs/api/java.base/java/util/"
                        + (streamType ? "stream/" : "") + name + ".html", false);
    }

    /** Identifies a normative document family selected by the current question. */
    public record JavaOfficialSource(String host, String path, boolean sections) {
        public String searchScope() {
            return host + ("openjdk.org".equals(host) ? "/jeps/" : path);
        }

        public boolean matches(String source) {
            if (source == null) return false;
            try {
                var uri = java.net.URI.create(source).normalize();
                var actualHost = uri.getHost();
                boolean recognizedHost = host.equalsIgnoreCase(actualHost)
                        || ("openjdk.org".equals(host) && "openjdk.java.net".equalsIgnoreCase(actualHost));
                String actualPath = uri.getRawPath();
                return recognizedHost && "https".equalsIgnoreCase(uri.getScheme()) && uri.getRawUserInfo() == null
                        && (uri.getPort() == -1 || uri.getPort() == 443) && actualPath != null
                        && (sections ? actualPath.startsWith(path)
                                : path.equals(actualPath) || (path + "/").equals(actualPath));
            } catch (IllegalArgumentException invalidSource) {
                return false;
            }
        }
    }

    public static JavaOfficialSource javaOfficialSource(String query) {
        if (query == null || query.isBlank()) return null;
        String lower = query.toLowerCase(Locale.ROOT);
        var jep = JAVA_JEP.matcher(query);
        String jepNumber = jep.find() ? jep.group(1) : null;
        var version = JAVA_SE.matcher(query);
        String javaVersion = version.find() ? version.group(1) : null;
        boolean javaSpec = javaVersion != null && JAVA_SPEC.matcher(query).find();
        if ((jepNumber != null && (hasDifferentVersion(jep, jepNumber) || javaSpec))
                || (javaSpec && hasDifferentVersion(version, javaVersion))) return null;
        if (javaSpec) {
            String editionPath = "/javase/specs/jls/se" + javaVersion + "/";
            boolean compactConstructor = compactRecordConstructorQuestion(query);
            return new JavaOfficialSource("docs.oracle.com",
                    compactConstructor ? editionPath + "html/jls-8.html" : editionPath, !compactConstructor);
        }
        if (jepNumber != null && namesJepAuthority(lower)) {
            return new JavaOfficialSource("openjdk.org", "/jeps/" + jepNumber, false);
        }
        return jepNumber == null ? officialUtilApi(query, lower) : null;
    }

    /** Two explicitly named documents from one publisher do not establish independent sources. */
    public static List<JavaOfficialSource> javaOfficialJepPair(String query) {
        if (query == null || !namesJepAuthority(query.toLowerCase(Locale.ROOT))
                || (JAVA_SE.matcher(query).find() && JAVA_SPEC.matcher(query).find())) {
            return List.of();
        }
        String directives = JEP_CITATION_QUOTE.matcher(query).replaceAll(" ");
        if (!NAMED_JEP_PAIR_CITATION.matcher(directives).find()
                || NAMED_JEP_PAIR_EXCLUSION.matcher(directives).find()) return List.of();
        var jepNumbers = new java.util.LinkedHashSet<String>();
        var matcher = JAVA_JEP.matcher(query);
        while (matcher.find()) {
            jepNumbers.add(matcher.group(1));
            if (jepNumbers.size() > 2) return List.of();
        }
        return jepNumbers.size() == 2 ? jepNumbers.stream()
                .map(number -> new JavaOfficialSource("openjdk.org", "/jeps/" + number, false)).toList() : List.of();
    }

    private static boolean namesJepAuthority(String lower) {
        return lower.contains("openjdk") || lower.contains("official") || lower.contains("공식")
                || lower.contains("citation") || lower.contains("출처") || lower.contains("인용");
    }

    private static boolean hasDifferentVersion(java.util.regex.Matcher references, String expected) {
        while (references.find()) {
            if (!expected.equals(references.group(1))) return true;
        }
        return false;
    }

    /** The subject of a bare Korean identity question, with any attached particle removed. */
    public static String unqualifiedDefinitionName(String query) {
        if (query == null) {
            return null;
        }
        var intent = QueryIntentSignals.analyze(query);
        String question = SCOPED_LEADING_CONNECTIVE.matcher(intent.normalizedQuery().strip()).replaceFirst("");
        String company = companyDefinitionSubject(question, intent);
        if (company != null) return company;
        var match = UNQUALIFIED_NAME_DEFINITION.matcher(question);
        if (!match.matches()) {
            match = ORGANIZATION_NAME_DEFINITION.matcher(question);
            if (!match.matches() || CONTEXTUAL_ORGANIZATION_NAME.matcher(question).find()
                    || hasExcludedScopeOrTopicShift(question, intent)) {
                return null;
            }
        }
        if (scopedEntityQuestion(question) != null) {
            return null;
        }
        String name = match.group(1).replaceAll("[ \\t]+", " ");
        String normalized = name.toLowerCase(Locale.ROOT);
        return LOCAL_LOOKUP_SCOPE.matcher(normalized).matches()
                || LOCAL_LOOKUP_REFERENTS.contains(normalized)
                || LOCAL_DEFINITION_REFERENTS.contains(normalized)
                || isStopToken(normalized) ? null : name;
    }

    /** Recognize an explicit company identity request without rewriting the user question. */
    public static String companyDefinitionSubject(String query) {
        if (query == null) return null;
        var intent = QueryIntentSignals.analyze(query);
        String question = SCOPED_LEADING_CONNECTIVE.matcher(intent.normalizedQuery().strip()).replaceFirst("");
        return companyDefinitionSubject(question, intent);
    }

    private static String companyDefinitionSubject(String question, QueryIntentSignals.IntentSignalResult intent) {
        var match = COMPANY_NAME_DEFINITION.matcher(question);
        if (!match.matches() || intent.hasRecencyCue() || intent.hasTimeSensitiveFactCue()
                || hasExcludedScopeOrTopicShift(question, intent)
                || CONTEXTUAL_ORGANIZATION_NAME.matcher(question).find()
                || SCOPED_TYPED_PRIVATE_SCOPE.matcher(question).find()) return null;
        String name = match.group(1).replaceAll("\\h+", " ");
        String normalized = name.toLowerCase(Locale.ROOT);
        return COMPANY_SUBJECT_SCOPE.matcher(name).find() || MULTI_ENTITY_CONJUNCTION.matcher(name).find()
                || COMPANY_SUBJECT_COORDINATION.matcher(name).find() || COMPANY_SUBJECT_LABELS.contains(normalized)
                || LOCAL_LOOKUP_SCOPE.matcher(name).matches() || LOCAL_LOOKUP_REFERENTS.contains(normalized)
                ? null : name;
    }

    /** Extract a standalone title for the final verifier, which must also resolve it from current sources. */
    public static String currentDefinitionSubject(String query) {
        String singleName = unqualifiedDefinitionName(query);
        if (singleName != null || query == null) return singleName;
        var intent = QueryIntentSignals.analyze(query);
        String question = intent.normalizedQuery().strip();
        var match = MULTIWORD_NAME_DEFINITION.matcher(question);
        if (!match.matches() || intent.hasRecencyCue() || intent.hasTimeSensitiveFactCue()
                || hasExcludedScopeOrTopicShift(question, intent) || scopedEntityQuestion(question) != null
                || CONTEXTUAL_ORGANIZATION_NAME.matcher(question).find()
                || SCOPED_TYPED_PRIVATE_SCOPE.matcher(question).find()
                || MULTI_ENTITY_CONJUNCTION.matcher(question).find()) return null;
        String name = match.group(1).replaceAll("\\h+", " ");
        String withoutParticle = name.replaceFirst("[이가은는]$", "");
        return LOCAL_LOOKUP_SCOPE.matcher(name).matches() || LOCAL_LOOKUP_SCOPE.matcher(withoutParticle).matches()
                || TIMELESS_CONCEPT_SUFFIX.matcher(name).find()
                || TIMELESS_CONCEPT_SUFFIX.matcher(withoutParticle).find() ? null : name;
    }

    /** True when a bare definition question names a non-concept entity/brand/person/acronym. */
    public static boolean isAmbiguousOrNamedEntityDefinition(String query) {
        String name = unqualifiedDefinitionName(query);
        if (name == null) {
            return false;
        }
        String lower = name.toLowerCase(Locale.ROOT).trim();
        String compact = lower.replaceAll("\\s+", "");
        if (TIMELESS_CONCEPT_NAMES.contains(lower)
                || TIMELESS_CONCEPT_NAMES.contains(compact)
                || TIMELESS_CONCEPT_SUFFIX.matcher(lower).find()) {
            return false;
        }
        return true;
    }

    /** Short questions that name both an external context and a specific subject. */
    public static ScopedEntity scopedEntityQuestion(String query) {
        if (query == null || query.isBlank()) {
            return null;
        }
        String normalized = SCOPED_LEADING_CONNECTIVE.matcher(
                QueryIntentSignals.analyze(query).normalizedQuery().strip()).replaceFirst("").strip();
        if (normalized.isEmpty()) {
            return null;
        }
        var match = SCOPED_ENTITY_QUESTION.matcher(normalized);
        if (match.matches()) {
            String scope = match.group(1).strip();
            String name = match.group(2).strip();
            boolean typed = match.group("typed") != null;
            String facets = match.group("facets");
            if ((typed && SCOPED_TYPED_PRIVATE_SCOPE.matcher(scope).find())
                    || (facets != null && (!typed || !SCOPED_DETAIL_TAIL.matcher(facets).matches()))) return null;
            return isValidScopedPair(scope, name) ? new ScopedEntity(scope, name) : null;
        }
        var enMatch = SCOPED_ENTITY_QUESTION_EN.matcher(normalized);
        if (enMatch.matches()) {
            String name = enMatch.group(1).strip();
            String scope = enMatch.group(2).strip();
            return isValidScopedPair(scope, name) ? new ScopedEntity(scope, name) : null;
        }
        return null;
    }

    private static boolean isValidScopedPair(String scope, String name) {
        if (scope == null || name == null || scope.length() < 2 || scope.length() > 50
                || name.length() < 2 || name.length() > 50) {
            return false;
        }
        if (LOCAL_LOOKUP_SCOPE.matcher(scope).matches()
                || hasExcludedScopeOrTopicShift(scope, QueryIntentSignals.analyze(scope))
                || hasExcludedScopeOrTopicShift(name, QueryIntentSignals.analyze(name))
                || MULTI_ENTITY_CONJUNCTION.matcher(name).find()) {
            return false;
        }
        String lowerName = name.toLowerCase(Locale.ROOT);
        if (LOCAL_LOOKUP_REFERENTS.contains(lowerName) || isStopToken(lowerName)) {
            return false;
        }
        return true;
    }

    // Definitional queries often benefit from forcing regeneration rather than returning "sources-only".
    private static final Pattern DEFINITONAL = Pattern.compile(
            "(?i).*(뭐야|뭐냐|뭐지|뭔지|뭔데|뭐예요|뭐에요|뭔가요|누구야|누구냐|누구지|누구예요|누구인가요|누군가요|무엇|정의|뜻|의미|설명|소개|개념|란\\b|이란\\b|"
                    + "what\\s+is|what's|who\\s+is|who's|meaning\\s+of|define\\b|definition\\s+of|explain\\b|overview\\s+of|tell\\s+me\\s+about).*");

    // Phrases that commonly indicate an entity-focused query.
    private static final Pattern ENTITY_HINT = Pattern.compile(
            "(?i).*(프로필|약력|경력|이력|소속|나이|키|위키|wiki|bio|profile|"
                    + "공식\\s*홈페이지|홈페이지|official\\s*(site|website)|website|homepage).*");

    // Avoid misclassifying long "how-to/recommendation" prompts as entity queries.
    private static final Pattern TASKY = Pattern.compile(
            "(?i).*(추천|비교|방법|하는법|어떻게|how\\s+to|guide|tutorial).*");

    /**
     * TraceStore key {@code web.failsoft.starvationFallback.trigger} is stringly-typed; make comparison robust.
     */
    public static boolean isBelowMinCitationsTrigger(Object trigger) {
        if (trigger == null) {
            return false;
        }
        String s = String.valueOf(trigger).trim();
        if (s.isEmpty() || "null".equalsIgnoreCase(s)) {
            return false;
        }
        String u = s.toUpperCase(Locale.ROOT);
        return "BELOW_MIN_CITATIONS".equalsIgnoreCase(s) || u.contains("BELOW_MIN_CITATIONS");
    }

    public static boolean isDefinitional(String query) {
        if (query == null) {
            return false;
        }
        String s = query.trim();
        if (s.isEmpty()) {
            return false;
        }
        return DEFINITONAL.matcher(s).matches() || companyDefinitionSubject(s) != null;
    }

    /**
     * Heuristic: determine whether a prompt is likely "entity-like" (person/org/title/product name).
     * This is used only for fail-soft decisions, not as a security boundary.
     */
    public static boolean looksLikeEntityQuery(String query) {
        if (query == null) {
            return false;
        }
        String s = query.trim();
        if (s.isEmpty()) {
            return false;
        }

        // definitional forms are treated as entity-like for our purposes.
        if (isDefinitional(s)) {
            return true;
        }

        // explicit keywords => almost certainly entity-focused
        if (ENTITY_HINT.matcher(s).matches()) {
            return true;
        }

        String lower = s.toLowerCase(Locale.ROOT);

        // long + tasky => likely not a simple entity lookup
        if (s.length() >= 80 && TASKY.matcher(lower).matches()) {
            return false;
        }

        List<String> tokens = tokenize(s);
        if (tokens.isEmpty()) {
            return false;
        }

        // single token and not numeric => likely a named entity
        if (tokens.size() == 1) {
            String t = tokens.get(0);
            return looksLikeNameToken(t);
        }

        // short prompt with few tokens => often an entity/name query
        if (tokens.size() <= 3 && s.length() <= 40) {
            int good = 0;
            for (String t : tokens) {
                if (looksLikeNameToken(t)) {
                    good++;
                }
            }
            return good >= 1;
        }

        // "Name + descriptor" (e.g., "<name> 공식 홈페이지", "<name> 프로필")
        if (tokens.size() <= 8) {
            String t0 = tokens.get(0);
            String t1 = tokens.get(1);

            if (looksLikeNameToken(t0) && looksLikeNameToken(t1)) {
                // avoid obvious generic question prefixes
                if (!(lower.startsWith("어떻게") || lower.startsWith("방법") || lower.startsWith("추천"))) {
                    return true;
                }
            }
        }

        return false;
    }

    private static List<String> tokenize(String query) {
        String cleaned = TOKEN_SPLIT.matcher(KoreanQueryNormalizer.normalize(query).normalized()).replaceAll(" ").trim();
        if (cleaned.isEmpty()) {
            return List.of();
        }
        String[] raw = cleaned.split("\\s+");
        List<String> out = new ArrayList<>(raw.length);
        for (String t : raw) {
            if (t == null) {
                continue;
            }
            String tt = t.trim();
            if (tt.isEmpty()) {
                continue;
            }
            out.add(tt);
        }
        return out;
    }

    private static boolean looksLikeNameToken(String raw) {
        if (raw == null) {
            return false;
        }
        String t = raw.trim();
        if (t.isEmpty()) {
            return false;
        }
        if (t.length() < 2 || t.length() > 32) {
            return false;
        }
        if (DIGITS_ONLY.matcher(t).matches()) {
            return false;
        }

        String lower = t.toLowerCase(Locale.ROOT);
        if (isStopToken(lower)) {
            return false;
        }

        // year-ish / number-ish tokens like "2026년에" should not count as a name token
        if (t.matches(".*\\d.*") && !t.matches(".*[a-zA-Z].*")) {
            // contains digits but no latin letters => likely a year/number token
            return false;
        }

        return containsHangulOrLetter(t);
    }

    private static boolean isStopToken(String tokenLower) {
        if (tokenLower == null) {
            return true;
        }
        // minimal stop list: we only use this to avoid selecting obvious non-entity tokens
        return tokenLower.equals("추천")
                || tokenLower.equals("후기")
                || tokenLower.equals("리뷰")
                || tokenLower.equals("정리")
                || tokenLower.equals("방법")
                || tokenLower.equals("하는법")
                || tokenLower.equals("가격")
                || tokenLower.equals("정보")
                || tokenLower.equals("공식")
                || tokenLower.equals("홈페이지")
                || tokenLower.equals("사이트")
                || tokenLower.equals("official")
                || tokenLower.equals("site")
                || tokenLower.equals("website")
                || tokenLower.equals("homepage");
    }

    private static boolean containsHangulOrLetter(String token) {
        if (token == null) {
            return false;
        }
        return HAS_HANGUL_OR_LETTER.matcher(token).matches();
    }
}
