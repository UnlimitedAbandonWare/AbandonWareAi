package com.example.lms.gptsearch.decision;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DefinitionIntent;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.Freshness;
import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.gptsearch.web.ProviderId;
import com.example.lms.search.SearchQueryConstraints;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.detector.QueryRiskClassifier;
import com.example.lms.service.rag.detector.RiskBand;
import com.example.lms.service.rag.extract.RequestedSourceUrl;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.QueryTypeHeuristics;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;



/** Resolves request mode and provider selection before applying the AUTO intent policy. */
public class SearchDecisionService {

    private static final Set<String> FOUNDATIONAL_DIRECT_CONCEPTS = Set.of(
            "재귀", "재귀함수", "정렬", "버블정렬", "병합정렬", "퀵정렬", "이진탐색",
            "해시", "해시테이블", "스택", "큐", "연결리스트", "동적계획법", "시간복잡도", "공간복잡도",
            "다형성", "캡슐화", "상속", "추상화", "인터페이스", "트랜잭션", "데드락", "세마포어", "뮤텍스",
            "미분", "적분", "행렬", "고유값", "확률", "귀납법", "삼투압", "광합성", "엔트로피", "관성",
            "중력", "산화", "환원", "함수", "변수", "배열", "포인터", "클래스", "객체", "알고리즘",
            "사과", "바나나", "사전", "책", "국가", "국민", "주권", "영토",
            "recursion", "polymorphism", "encapsulation", "inheritance", "abstraction", "transaction",
            "deadlock", "derivative", "integral", "osmosis", "photosynthesis", "entropy", "gravity", "algorithm");
    private static final Pattern KOREAN_DEFINITION_NAME = Pattern.compile("[가-힣]{2,16}");
    private static final Pattern PRODUCT_DEFINITION_NAME = Pattern.compile(
            "[A-Z][A-Za-z0-9.+-]{1,23}|[A-Za-z][A-Za-z0-9]*[A-Z0-9][A-Za-z0-9.+-]*"
                    + "|[A-Z][a-z][A-Za-z0-9-]{2,}|[0-9]+[A-Za-z][A-Za-z0-9.+-]{0,22}");
    private static final Pattern EXTENDED_DEFINITION = Pattern.compile(
            "^(\\p{L}[\\p{L}\\p{N}·.+#_-]{0,31}?(?:\\h+[\\p{L}\\p{N}·.+#_-]{1,32}?){0,7})"
                    + "(?:이|가|은|는)?\\h+(?:뭐냐|뭐야|뭐지|뭐예요|뭐에요|뭔가요|뭐죠|누구냐|누구야|누구예요|누구인가요|누군가요)"
                    + "[?.!？！。]*$");
    private static final Pattern LOCAL_DEFINITION_PREFIX = Pattern.compile(
            "^(?:이|그|저|내|우리|저희|아까|방금|이전|앞서|해당|사내|내부|비공개|어떤|무슨)\\h+");
    private static final Pattern GENERAL_CONCEPT_REQUEST = Pattern.compile(
            "^([^.!?\\n]+(?:일반적인|일반)\\s*개념으로\\s*(?:[1-5]|한|두|세|네|다섯)\\s*"
                    + "문장(?:만|\\s*정도)?\\s*설명해(?:줘|주세요))\\s*[.!?]?\\s*"
                    + "(?:최신\\s*정보나\\s*)?외부\\s*검색이\\s*(?:꼭\\s*)?필요한\\s*"
                    + "(?:주제|질문)(?:는|은)\\s*아니(?:야|에요)\\s*[.!?]?$");
    private static final Pattern GENERAL_CONCEPT_EVIDENCE_CUE = Pattern.compile(
            "(?iu)(?:최신|오늘|현재|출처|공식|원문|인용|https?://|교수|소속|프로필|"
                    + "진료|처방|진단|의료|복용|병용|약물|투자|법률|찾아|알아내|확인해|검증해|알려줘|CEO)");
    private static final Pattern ACADEMIC_DEFINITION_SUBJECT = Pattern.compile(
            "(?iu)(?:원리|법칙|정리|이론|함수|자료구조|알고리즘|[가-힣]수학)$|"
                    + "\\b(?:principle|theorem|theory|function|algorithm|data structure|"
                    + "(?:prime|rational|real|complex|natural) number)$");
    private static final Pattern ENGLISH_SIMPLE_DEFINITION = Pattern.compile(
            "(?iu)^(?:what\\h+(?:is|are)|define)\\h+(?:(?:an?|the)\\h+)?([^?!.]+)[?!.]*$");
    private static final Pattern BASIC_NATURAL_CAUSE = Pattern.compile(
            "(?iu)^(?:왜\\h+)?(?:하늘|햇빛|구름|무지개|얼음|별|지구|달|바닷물|눈송이)"
                    + "(?:이|가|은|는)?\\h+(?:왜\\h+)?(?:파랗|파래|파란|푸르|푸른|빨갛|붉|하얗|"
                    + "하얀|생기|생겨|형성되|만들어지|반짝|뜨|떠|녹|얼)[가-힣]{0,12}(?:\\h+거야)?[?!.]*$"
                    + "|^why\\h+(?:is|are|does|do)\\h+(?:the\\h+)?"
                    + "(?:sky|sunlight|clouds?|rainbows?|ice|stars?|earth|moon|seawater|snowflakes?)\\h+"
                    + "(?:(?:look|appear|turn)\\h+)?(?:blue|red|white|bright|form|appear|twinkle|melt|freeze)[?!.]*$");
    // A temperature in a standalone phase-change explanation is a premise, not a source selector.
    private static final Pattern WATER_PHASE_CHANGE = Pattern.compile(
            "(?iu)^(?:(?:왜\\h+물(?:이|은)?|물(?:이|은)?\\h+왜)\\h+"
                    + "(?:(?:(?:섭씨\\h*)?100\\h*(?:도|°C|℃)에서\\h+)?끓"
                    + "|(?:(?:섭씨\\h*)?0\\h*(?:도|°C|℃)에서\\h+)?(?:얼|어))"
                    + "|(?:왜\\h+얼음(?:이|은)?|얼음(?:이|은)?\\h+왜)\\h+"
                    + "(?:(?:섭씨\\h*)?0\\h*(?:도|°C|℃)에서\\h+)?녹)"
                    + "(?:나요|아요|어요|죠|는\\h*건가요|는지\\h*설명해\\h*줘)[?!.？！。]*$");

    public static boolean isWaterPhaseChangeExplanation(String query) {
        return query != null && WATER_PHASE_CHANGE.matcher(query.strip()).matches();
    }

    private static final Pattern BASIC_POLYGON_COUNT = Pattern.compile(
            "^(?:정?(?:[삼사오육칠팔구]|십[일이삼사오육칠팔구]?|[1-9]\\d?)각형|직사각형|"
                    + "평행사변형|마름모|사다리꼴)(?:의|이|가|은|는|에(?:는)?)?\\h+"
                    + "(?:변|꼭짓점|모서리|각)(?:(?:이|가|은|는)?\\h+몇\\h*개(?:가)?"
                    + "(?:\\h*(?:있나요|있습니까|있어(?:요)?|인가요|입니까|야|예요|에요))?"
                    + "|(?:의\\h*|\\h+)?개수(?:는|가|를)?(?:\\h*(?:알려|말해)\\h*(?:줘|주세요))?)"
                    + "\\h*[?!.？！。]*(?:\\h*(?:한|두|[12])\\h*문장으로\\h*(?:만\\h*)?"
                    + "(?:답해|알려|말해)\\h*(?:줘|주세요)[?!.？！。]*)?$");

    private static final Pattern COMPARISON_REQUEST = Pattern.compile(
            "(?iu)(?:차이(?:점)?|비교|\\b(?:difference|compare|versus)\\b)");
    private static final Pattern COMPARISON_MEASUREMENT = Pattern.compile(
            "(?iu)(?:벤치마크|실측|점수|순위|호환성|\\b(?:benchmarks?|scores?|rankings?|compatibility)\\b)");
    private static final Set<String> COUNTRY_DEFINITION_NAMES = countryDefinitionNames();

    private static final String ARITHMETIC_OPERAND = "[+-]?\\d{1,12}(?:\\.\\d{1,12})?";
    private static final Pattern SELF_CONTAINED_ARITHMETIC = Pattern.compile(
            "^(?:(?:안녕|안녕하세요)[,，?!.？！。]\\h*)?"
                    + ARITHMETIC_OPERAND + "\\s*(?:더하기|빼기|곱하기|나누기|[+*/x×÷−-])\\s*"
                    + ARITHMETIC_OPERAND + "\\s*(?:(?:가\\h*)?얼마인지\\h*"
                    + "(?:암산\\h+검산용으로\\h*)?(?:바로\\h*)?알려\\h*(?:줘|주세요)"
                    + "|(?:만\\h*)?(?:바로\\h*)?계산해\\h*(?:줘|주세요|줄래(?:요)?)"
                    + "|(?:은|는)?\\h*[?？]\\h*(?:숫자|결과|답)(?:로)?만"
                    + "|(?:은|는)?\\s*"
                    + "(?:(?:의\\s*)?(?:답|값|결과)(?:을|를|은|는|이)?\\s*)?"
                    + "(?:숫자\\s*(?:한\\s*개)?\\s*(?:로)?\\s*(?:만)?\\s*)?"
                    + "(?:(?:알려|답해|계산해)\\s*(?:줘|주세요)|(?:얼마|몇)(?:야|이야|인가요)?|=)?)"
                    + "\\s*[?!.]*(?:\\h*풀이\\h*없이[?!.]*)?$");

    private static final Pattern SELF_CONTAINED_KOREAN_ARITHMETIC = Pattern.compile(
            "^(?:(?:별개|다른|새(?:로운)?)\\h+(?:질문|주제)(?:이야|이에요|입니다)?[?!.]\\h*)?"
                    + ARITHMETIC_OPERAND + "\\s*(?:에서\\s*" + ARITHMETIC_OPERAND + "\\s*(?:을|를)\\s*빼면"
                    + "|에\\s*" + ARITHMETIC_OPERAND + "\\s*(?:을|를)\\s*(?:더하면|곱하면))"
                    + "\\s*(?:얼마|몇)(?:야|이야|인가요|입니까)?\\s*[?!.]*"
                    + "(?:\\s*(?:숫자|결과|답)\\s*만\\s*(?:답해|알려|써)\\s*(?:줘|주세요)\\s*[?!.]*)?$");

    private static final Pattern NUMERIC_RESULT_REQUEST = Pattern.compile(
            "^(?:" + ARITHMETIC_OPERAND + "(?:에서|에)\\h*" + ARITHMETIC_OPERAND
                    + "(?:을|를)\\h*(?:뺀|더한|곱한|나눈)\\h*(?:값|결과|답)(?:을|를)?"
                    + "|(?:방금|직전)\\h*(?:값|결과|답)(?:에서|에)\\h*" + ARITHMETIC_OPERAND
                    + "(?:을|를)\\h*(?:빼면|더하면|곱하면|나누면)[?？]?\\h*(?:이번에도)?)"
                    + "\\h*숫자(?:로)?만(?:\\h*(?:적어|알려|써|답해)\\h*(?:줘|주세요))?[.!?]*$");

    private static final Pattern FOLLOW_UP_ARITHMETIC_KO = Pattern.compile(
            "(?iu)^(?:(?:그럼|그러면|그리고|자|이제|그럼요)\\h+)?"
                    + "(?:거기에?|거기다(?:가)?|거기서|거기에서|여기에?|그\\h*(?:결과|값|답|숫자|수)(?:에|에서|로)?"
                    + "|(?:방금|직전)\\h+(?:(?:나온|구한|계산한)\\h*)?(?:결과|값|답|숫자|수)(?:에서|에|로))"
                    + "\\h*[^\\r\\n]{0,24}?" + ARITHMETIC_OPERAND + "[^\\r\\n]{0,20}?"
                    + "(?:더해(?:\\h*(?:줘|주세요|봐))?|더하(?:면|기)|빼(?:(?:\\h*(?:줘|주세요|봐))|면|기)|"
                    + "곱해(?:\\h*(?:줘|주세요|봐))?|곱하(?:면|기)|나눠(?:\\h*(?:줘|주세요|봐))?|나누(?:면|기))"
                    + "[^\\r\\n]{0,20}$");

    private static final Pattern FOLLOW_UP_ARITHMETIC_EN = Pattern.compile(
            "(?iu)^(?:(?:then|and|so|now)\\h+)?"
                    + "(?:(?:add|subtract|multiply|divide)\\h+" + ARITHMETIC_OPERAND + "\\h+"
                    + "(?:to|from|by)\\h+(?:that|it|the\\h+(?:result|answer|value|number))"
                    + "|(?:to|from|by)\\h+(?:that|it)\\h+(?:add|subtract|multiply|divide)\\h+" + ARITHMETIC_OPERAND + ")"
                    + "[\\s?!.]*$");

    private static final String SINO_DIGIT = "[일이삼사오육칠팔구]";
    private static final String AMOUNT_DIGIT = "[1-9일이삼사오육칠팔구]";
    // One nonempty group below 만, with descending unit positions.
    private static final String KOREAN_AMOUNT_GROUP = "(?=[1-9일이삼사오육칠팔구십백천])"
            + "(?:" + AMOUNT_DIGIT + "?\\h*천\\h*)?"
            + "(?:" + AMOUNT_DIGIT + "?\\h*백\\h*)?"
            + "(?:" + AMOUNT_DIGIT + "?\\h*십\\h*)?" + AMOUNT_DIGIT + "?";
    private static final String SUB_MAN_GROUP = "(?:[1-9][0-9]{0,3}|" + KOREAN_AMOUNT_GROUP + ")";
    private static final String WON_AMOUNT =
            "(?:0|영|[1-9][0-9]{0,11}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3}|"
                    + KOREAN_AMOUNT_GROUP + "|(?:" + SUB_MAN_GROUP + "\\h*)?만(?:\\h*" + SUB_MAN_GROUP
                    + ")?)\\h*원";
    private static final String NUMERIC_PAYMENT_COUNT = "(?:[1-9][0-9]{0,2}|"
            + SINO_DIGIT + "?십" + SINO_DIGIT + "?|" + SINO_DIGIT + ")";
    private static final String NATIVE_PAYMENT_COUNT =
            "(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열(?:\\h*(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉))?)";
    private static final String GENERAL_PAYMENT_COUNT =
            "(?:" + NUMERIC_PAYMENT_COUNT + "|" + NATIVE_PAYMENT_COUNT + ")";
    private static final String MONTH_COUNT =
            "(?:" + NUMERIC_PAYMENT_COUNT + "\\h*개월|" + GENERAL_PAYMENT_COUNT + "\\h*달)";
    private static final String PAYMENT_COUNT =
            "(?:" + NUMERIC_PAYMENT_COUNT + "\\h*회|" + GENERAL_PAYMENT_COUNT + "\\h*번)";
    private static final String WON_TOTAL_QUESTION =
            "(?:총(?:액은)?\\h*)?(?:얼마|몇\\h*원)(?:야|이야|인가요|입니까|예요|이에요)?";
    private static final String WON_ARITHMETIC_TAIL =
            "\\h*[?!.]*(?:\\h*숫자\\h*만\\h*(?:답해|알려)\\h*(?:줘|주세요)\\h*[?!.]*)?";
    private static final Pattern SELF_CONTAINED_WON_ARITHMETIC = Pattern.compile(
            "^" + WON_AMOUNT + "(?:"
                    + "\\h*(?:\\+|[-−]|더하기|빼기)\\h*" + WON_AMOUNT + "\\h*(?:은|는)?"
                    + "(?:\\h*" + WON_TOTAL_QUESTION + ")?"
                    + "|\\h*에서\\h*" + WON_AMOUNT + "\\h*(?:을|를)?\\h*(?:빼봐|빼 봐|빼\\h*줘|빼\\h*주세요|빼면(?:\\h*"
                    + WON_TOTAL_QUESTION + "|\\h*(?=\\?)))"
                    + "|\\h*에\\h*" + WON_AMOUNT + "\\h*(?:을|를)\\h*더하면\\h*" + WON_TOTAL_QUESTION
                    + ")" + WON_ARITHMETIC_TAIL + "$");
    private static final Pattern SELF_CONTAINED_REPEATED_WON_PAYMENT = Pattern.compile(
            "^(?:(?:(?:매월|매달|월)\\h*)?" + WON_AMOUNT + "\\h*씩\\h*" + MONTH_COUNT
                    + "(?:\\h*(?:동안|간))?|(?:(?:매회|회당)\\h*)?" + WON_AMOUNT + "\\h*씩\\h*" + PAYMENT_COUNT
                    + ")\\h*(?:(?:내|납부하|결제하|지불하)면\\h*)?"
                    + WON_TOTAL_QUESTION + WON_ARITHMETIC_TAIL + "$");

    private static final Pattern KOREAN_SEARCH_COMMAND = Pattern.compile(
            "(?:^|\\s)검색(?:해서(?=\\s)|해\\s*(?:줘|주세요)(?=\\s|[.!?]|$)|하라(?=\\s|[.!?]|$)|하여(?=\\s))");


    private static final Pattern SESSION_WEB_COMMAND = Pattern.compile(
            "(?:^|[;.!?。！？]\\s*|,\\s*and\\s+)(?:(?:then|now|please|(?:can|could|would) you)\\s+)*"
                    + "(?:search the web|browse the web|look up online|find online)\\b"
                    + "|(?:^|[;.!?。！？]\\s*)(?:(?:그럼|그러면|그리고)\\s+)?(?:웹(?:에서|으로)?\\s*)?"
                    + "검색(?:해서|해\\s*(?:줘|주세요)|하여)(?=\\s|[.!?。！？]|$)");

    private static final Pattern ENGLISH_UPDATE_RELEASE_NEWS_INTENT = Pattern.compile(
            "(?<![\\p{L}\\p{N}\\p{M}\\p{Pc}])"
                    + "(?:recent|update|release|news)"
                    + "(?![\\p{L}\\p{N}\\p{M}\\p{Pc}])");

    private static final Pattern LOCAL_UPDATE_COMMAND = Pattern.compile(
            "^\\s*(?:please\\s+)?update\\s+(?:"
                    + "(?:my|your)\\s+(?:profile|account|settings)\\b"
                    + "|(?:the\\s+)?(?:profile|account|settings)"
                    + "(?=\\s*(?:[.!?]|please|now)?\\s*$)"
                    + "|local\\s+(?:state|session|configuration|config|runtime)\\b)");

    private static final Pattern POSSESSIVE_UPDATE_CONTEXT = Pattern.compile(
            "(?<![\\p{L}\\p{N}\\p{M}\\p{Pc}])"
                    + "update[\\t ]+(?:my|your)[\\t ]+(?:profile|account|settings)"
                    + "(?![\\p{L}\\p{N}\\p{M}\\p{Pc}])");

    private static final Pattern NOUN_UPDATE_COMMAND = Pattern.compile(
            "^\\s*(?:profile|account|settings)[\\t ]+update\\s*[.!?]?\\s*$");

    private static final Pattern LOCAL_STATE_CONTEXT = Pattern.compile(
            "(?<![\\p{L}\\p{N}\\p{M}\\p{Pc}])"
                    + "local[\\t ]+(?:state|session|configuration|config|runtime)"
                    + "(?![\\p{L}\\p{N}\\p{M}\\p{Pc}])");

    private static final Pattern CURRENT_LOCAL_STATE_CONTEXT = Pattern.compile(
            "(?<![\\p{L}\\p{N}\\p{M}\\p{Pc}])"
                    + "current[\\t ]+(?:profile|account|settings|state|session|configuration|config|runtime)"
                    + "(?![\\p{L}\\p{N}\\p{M}\\p{Pc}])");

    private static final Pattern ENGLISH_LOCAL_INTENT = Pattern.compile(
            "(?<![\\p{L}\\p{N}\\p{M}\\p{Pc}])"
                    + "(?:near me|best|recommend\\w*|price|review|opening hours)"
                    + "(?![\\p{L}\\p{N}\\p{M}\\p{Pc}])");

    private static final Pattern VOLATILE_ATTRIBUTE = Pattern.compile(
            "(?iu)영업\\s*시간|운영\\s*시간|개장\\s*시간|폐점\\s*시간|휴무(?:일)?|"
                    + "가격|요금|수수료|정책|약관|처리\\s*방침|(?:현재|실시간|운영)\\s*상태|"
                    + "영업\\s*(?:중|하나|해요)|뉴스|출시|발매|"
                    + "\\b(?:opening|business|operating|store|office|holiday|service)\\h+hours\\b|"
                    + "\\b(?:open|closed)\\h+(?:now|today|currently)\\b|"
                    + "\\bwhat\\h+time\\b.{0,50}\\b(?:open|close)s?\\b|"
                    + "\\b(?:prices?|pricing|fees?|polic(?:y|ies)|terms(?:\\h+of\\h+(?:service|use))?"
                    + "|(?:current|live|operational|service|system)\\h+status|how\\h+much\\b.{0,45}\\bcosts?"
                    + "|(?:subscription|shipping|admission|ticket)\\h+(?:costs?|rates?)"
                    + "|news|headlines?|releases?)\\b");
    private static final Pattern STABLE_ATTRIBUTE_DEFINITION = Pattern.compile(
            "(?iu)^(?:(?:what\\h+(?:is|are)|define|explain)\\h+(?:an?\\h+|the\\h+)?"
                    + "(?:price elasticity|dynamic pricing|pricing strategies|public policy|privacy policy|terms of service)"
                    + "|(?:가격\\s*탄력성|동적\\s*가격\\s*책정|공공\\s*정책|이용\\s*약관|개인정보\\s*처리\\s*방침)"
                    + "(?:이|가|은|는)?\\s*(?:의\\s*(?:개념|뜻|의미)|뭐야|뭐예요|무엇인가요|설명해\\s*(?:줘|주세요)))"
                    + "[\\s?!.？！。]*$");
    private static final Pattern TECHNICAL_ARTIFACT_TOKEN = Pattern.compile(
            "(?:\\b[A-Z][A-Za-z0-9.+-]{1,23}\\b|\\b[a-z][a-z0-9_-]*[._][a-z0-9_.-]+\\b)");
    private static final Pattern TECHNICAL_CONFIG_OR_SPEC_CUE = Pattern.compile(
            "(?iu)(?:설정|옵션|파라미터|플래그|매개변수|속성|프로퍼티|레퍼런스|구문|설정값|"
                    + "\\b(?:config|configuration|options?|settings?|flags?|parameters?|propert(?:y|ies)|cli|sdk)\\b)");
    private static final Pattern SELF_CONTAINED_GREETING = Pattern.compile(
            "(?iu)^(?:hi|hello|hey|greetings|how\\h+are\\h+you|good\\h+(?:morning|afternoon|evening|night)"
                    + "|(?:hi|hello|hey)\\h+(?:there|everyone)|안녕(?:하세요|하십니까)?|반갑습니다)[\\s?!.？！。]*$");

    /**
     * Resolves an explicit mode or infers the retrieval route for an AUTO request.
     *
     * @param query The user’s natural language request (may be null)
     * @param mode The requested search mode
     * @param providerIds String identifiers of preferred providers
     * @param topK Desired number of results per provider (fallback to 5 when null)
     * @return A search decision record
     */
    public SearchDecision decide(String query, SearchMode mode, List<String> providerIds, Integer topK) {
        return decide(query, mode, providerIds, topK, true);
    }

    // In an elementary math definition, 공식 denotes a formula, not a request for an official source.
    private static final Pattern MATH_FORMULA_DEFINITION = Pattern.compile(
            "^(?:(?:이차|삼차|사차|일차)\\h*방정식(?:의)?\\h*(?:근의)?|피타고라스(?:의)?(?:\\h*정리)?"
                    + "|(?:등비|등차)\\h*수열(?:의)?\\h*(?:합|일반항)?|(?:원|삼각형|사각형)(?:의)?\\h*(?:넓이|둘레))"
                    + "\\h*공식(?:이|은)?\\h*(?:뭐야|뭐예요|무엇인가요|알려\\h*(?:줘|주세요))[\\h?!.？]*$");
    private static final Pattern SELF_CONTAINED_CHAT_TASK = Pattern.compile(
            "(?iu)^\\s*((?:translate|rewrite|proofread|summari[sz]e)\\b[^:\\r\\n]{0,100}"
                    + "|(?:이|다음|아래)\\s*(?:문장|문단|텍스트|글)(?:을|를|만)?\\s*"
                    + "(?:(?:[\\p{L}]{1,14}(?:어|말|문|글)(?:으)?로\\s+)?번역|교정|요약|고쳐\\s*쓰기)"
                    + "[^:\\r\\n]{0,70})[:\\n]\\s*\\S");
    private static final Pattern PUBLIC_EVIDENCE_INTENT = Pattern.compile(
            "(?iu)(?:공식\\s*(?:문서|자료|출처|사양|기록|발표|웹사이트)|"
                    + "신규\\s*(?:인물|캐릭터)|공개된\\s*(?:자료|연구)|"
                    + "(?:근거|출처)\\s*(?:도\\s*(?:찾|알려)|를\\s*(?:제시|표시|인용)|와\\s*함께)|"
                    + "\\b(?:cite|show|include)\\h+(?:the\\h+)?sources?\\b|"
                    + "(?:누구(?:야|냐|니|예요|에요|인가요|인지|입니까)|누군가요)|(?:캐릭터|버튜버|버추얼\\s*(?:아티스트|유튜버|가수|스트리머)|스트리머|유튜버|아티스트|가수|인물).{0,24}(?:소개|알려|설명|등장)|"
                    + "\\b(?:official (?:docs?|documentation|sources?|release notes)|peer.reviewed|who is)\\b)");
    private static final Pattern OFFICIAL_PAGE_CITATION = Pattern.compile(
            "(?:^|[.!?]\\h*|\\band\\h+)(?:please\\h+)?(?:cite|show|include)\\h+(?:the\\h+)?official\\h+"
                    + "(?:[\\p{L}\\p{N}][\\p{L}\\p{N}'’&.-]{0,30}\\h+){0,4}"
                    + "(?:web\\h+page|website|page|link)\\b");
    private static final Pattern KOREAN_OFFICIAL_PAGE_CITATION = Pattern.compile(
            "(?:^|[.!?。！？]\\s*)(?:그리고\\h+)?"
                    + "(?:(?:https?://)?(?:[a-z0-9][a-z0-9-]{0,62}\\.)+[a-z]{2,24}(?:/\\S*)?\\h+(?:공식\\h*)?원문"
                    + "|공식\\h*(?:원문|문서|자료|출처|페이지|웹사이트))(?:을|를)?\\h*"
                    + "(?:본문(?:에|에서)\\h+)?인용(?:해\\h*(?:줘|주세요)|하세요)(?=$|[\\s.!?。！？])");
    private static final String BARE_ENTITY_WORD = "[A-Z][a-z]{1,23}(?:[A-Z][a-z]{1,23})?";
    private static final Pattern BARE_ENGLISH_ENTITY = Pattern.compile(BARE_ENTITY_WORD
            + "(?:[ \\t]+" + BARE_ENTITY_WORD + "){1,3}[ \\t]+(?:" + BARE_ENTITY_WORD + "|[A-Z]{2,8})");
    private static final Pattern BARE_ENTITY_NON_LOOKUP_CUE = Pattern.compile(
            "(?i)\\b(?:my|your|our|previous|earlier|last|session|chat|conversation|message|please|translate|rewrite|"
                    + "summarize|proofread|show|tell|explain|define|create|write|help|calculate|compare|save|remember|continue)\\b");
    private static final Pattern BARE_ENTITY_SOCIAL_CUE = Pattern.compile(
            "(?i)^(?:(?:hi|hello|hey|hiya|howdy|greetings|good\\h+(?:morning|afternoon|evening|night))"
                    + "\\h+(?:(?:there|to|dear)\\h+)?"
                    + "(?:all|anyone|everyone|everybody|folks|friends|guys|team|there|you(?:\\h+all)?)$"
                    + "|see\\h+you\\h+(?:later|soon|tomorrow|tonight|around|guys|all|everyone"
                    + "|next\\h+(?:time|week|weekend|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday))"
                    + "(?:\\h+(?:all|everyone|folks|friends|guys|team))?$"
                    + "|(?:good\\h+night\\h+(?:sleep\\h+tight|sweet\\h+dreams)|happy\\h+(?:birthday|new\\h+year)"
                    + "|thank\\h+you|thanks\\h+(?:a\\h+lot|so\\h+much)|nice\\h+to\\h+meet\\h+you"
                    + "|how\\h+are\\h+you|have\\h+a\\h+(?:good|great|nice)|congratulations\\h+(?:on|to)|well\\h+done)\\b)");

    public static boolean isSelfContainedPublicTask(String query) {
        return isSelfContainedPublicTask(query, null);
    }

    private static boolean isSelfContainedPublicTask(String query, String normalizedQuery) {
        return isSelfContainedPublicTask(query, normalizedQuery, ConstraintRoutingResolver.transformScope(query));
    }

    private static boolean isSelfContainedPublicTask(String query, String normalizedQuery,
                                                     ConstraintRoutingResolver.TransformScope scope) {
        if (query == null) return false;
        if (scope != null) return scope.standalone();
        String trimmed = query.strip();
        String lower = trimmed.toLowerCase(Locale.ROOT);
        if (lower.contains("http://") || lower.contains("https://")) {
            return false;
        }
        return SELF_CONTAINED_ARITHMETIC.matcher(trimmed).matches()
                || SELF_CONTAINED_KOREAN_ARITHMETIC.matcher(trimmed).matches()
                || MATH_FORMULA_DEFINITION.matcher(trimmed).matches()
                || NUMERIC_RESULT_REQUEST.matcher(trimmed).matches()
                || isSelfContainedWonTask(trimmed, normalizedQuery)
                || SELF_CONTAINED_GREETING.matcher(trimmed).matches()
                || SearchVolatilityClassifier.isSocialGreetingOrWellWish(trimmed)
                || SearchVolatilityClassifier.isSelfContainedInlineTask(trimmed)
                || isSelfContainedTextTransform(query)
                || ConstraintRoutingResolver.isSelfContainedVisitorTurn(trimmed)
                || (trimmed.startsWith("비공식 ") && (trimmed.contains("이름") || trimmed.contains("별명"))
                    && ConstraintRoutingResolver.isSelfContainedVisitorTurn(trimmed.substring("비공식 ".length()).strip()));
    }

    private static boolean isSelfContainedWonTask(String query, String normalizedQuery) {
        if (query.length() > 180 || query.indexOf('원') < 0) return false;
        String normalized = normalizedQuery == null
                ? KoreanQueryNormalizer.normalize(query).normalized()
                : normalizedQuery;
        return SELF_CONTAINED_WON_ARITHMETIC.matcher(normalized).matches()
                || SELF_CONTAINED_REPEATED_WON_PAYMENT.matcher(normalized).matches();
    }

    private static boolean isSelfContainedTextTransform(String query) {
        var transform = SELF_CONTAINED_CHAT_TASK.matcher(query);
        if (!transform.find()) return false;
        String instruction = transform.group(1).toLowerCase(Locale.ROOT);
        String payload = query.substring(transform.end(1) + 1).strip();
        return !payload.startsWith("https://") && !payload.startsWith("http://")
                && !hasExplicitWebLookupIntent(instruction) && !hasFactVerificationIntent(instruction)
                && !hasRecencyIntent(QueryIntentSignals.analyze(instruction));
    }

    private static final Pattern SESSION_MEMORY_RETENTION = Pattern.compile(
            "(?iu)(?:(?:기억|메모|유지|보관)\\s*(?:하고|해\\s*두|해\\s*줘|해\\s*주세요)|\\b(?:remember|memorize|keep)\\b.{0,40}\\b(?:confirm|acknowledge|reply|key|value|token|code)\\b)");
    private static final Pattern SESSION_MEMORY_FACTUAL_BLOCK = Pattern.compile(
            "(?iu)(?:뭐|무엇|누구|언제|어디|왜|어떻게|알려|알아봐|찾아|검색|설명|비교|방법|원인|차이|몇\\s*(?:년|월|일|시|분|명|개)|\\b(?:what|who|when|where|why|how|explain|compare|search|find)\\b)");

    private static boolean isSessionMemoryRetentionInstruction(String query, String normalizedQuery) {
        if (query == null || query.isBlank() || query.length() > 240) {
            return false;
        }
        String trimmed = query.strip();
        String lower = trimmed.toLowerCase(Locale.ROOT);
        if (lower.contains("http://") || lower.contains("https://")
                || hasExplicitWebLookupIntent(lower) || hasFactVerificationIntent(lower)
                || hasOfficialPageCitationIntent(trimmed, lower) || hasExplicitDocumentLookupIntent(trimmed)
                || PUBLIC_EVIDENCE_INTENT.matcher(lower).find()
                || VOLATILE_ATTRIBUTE.matcher(lower).find()
                || hasRecencyIntent(QueryIntentSignals.analyze(trimmed))
                || SESSION_MEMORY_FACTUAL_BLOCK.matcher(trimmed).find()) {
            return false;
        }
        String norm = normalizedQuery == null ? trimmed : normalizedQuery.strip();
        return SESSION_MEMORY_RETENTION.matcher(trimmed).find()
                || SESSION_MEMORY_RETENTION.matcher(norm).find();
    }

    static boolean isFollowUpArithmeticTask(String query, String normalizedQuery) {
        if (query == null || query.isBlank() || query.length() > 120) {
            return false;
        }
        String trimmed = query.strip();
        String lower = trimmed.toLowerCase(Locale.ROOT);
        if (lower.contains("http://") || lower.contains("https://")
                || hasExplicitWebLookupIntent(lower) || hasFactVerificationIntent(lower)
                || hasOfficialPageCitationIntent(trimmed, lower) || hasExplicitDocumentLookupIntent(trimmed)
                || PUBLIC_EVIDENCE_INTENT.matcher(lower).find()
                || VOLATILE_ATTRIBUTE.matcher(lower).find()
                || hasRecencyIntent(QueryIntentSignals.analyze(trimmed))) {
            return false;
        }
        String norm = normalizedQuery == null ? trimmed : normalizedQuery.strip();
        return FOLLOW_UP_ARITHMETIC_KO.matcher(trimmed).matches()
                || FOLLOW_UP_ARITHMETIC_EN.matcher(trimmed).matches()
                || FOLLOW_UP_ARITHMETIC_KO.matcher(norm).matches()
                || FOLLOW_UP_ARITHMETIC_EN.matcher(norm).matches();
    }

    public static boolean hasExplicitEvidenceSearchIntent(String query) {
        if (ConstraintRoutingResolver.isPersonalExperientialTurn(query)) {
            return false;
        }
        String asrNormalized = ConstraintRoutingResolver.normalizePhoneticAsr(query);
        var intent = QueryIntentSignals.analyze(ConstraintRoutingResolver.routingInstruction(asrNormalized));
        String text = intent.normalizedQuery().toLowerCase(Locale.ROOT);
        if (isSelfContainedPublicTask(asrNormalized, intent.normalizedQuery())
                || STABLE_ATTRIBUTE_DEFINITION.matcher(text).matches()) return false;
        return hasEvidenceCues(asrNormalized, intent);
    }

    // Scope analysis must never re-enter transformScope for each remaining quote.
    static boolean hasEvidenceCues(String asrNormalized, QueryIntentSignals.IntentSignalResult intent) {
        String text = intent.normalizedQuery().toLowerCase(Locale.ROOT);
        return hasExplicitWebLookupIntent(text) || hasFactVerificationIntent(text)
                || hasVolatileFactIntent(intent, text) || PUBLIC_EVIDENCE_INTENT.matcher(text).find()
                || hasOfficialPageCitationIntent(asrNormalized, text) || hasExplicitDocumentLookupIntent(asrNormalized);
    }

    public SearchDecision decideForPublicChat(String query, Integer topK) {
        return decide(query, SearchMode.AUTO, null, topK, true, false);
    }

    /**
     * Pure constraint-based dynamic routing entry returning both {@link SearchDecision}
     * and the structured {@link RoutingConstraintDecision} without surface light-insurance overrides.
     */
    public SearchDecision decideWithConstraints(String query, SearchMode mode, Integer topK) {
        ConstraintRoutingResolver resolver = new ConstraintRoutingResolver();
        RoutingConstraintDecision constraint = resolver.resolveForPublicChat(query, mode == null ? SearchMode.AUTO : mode);
        recordConstraintTrace(constraint);
        SearchDecision base = decide(query, mode, null, topK, false, false, true);
        if (constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.FORBIDDEN
                && constraint.ragConstraint() != RoutingConstraintDecision.TriConstraint.REQUIRED) {
            recordSkippedWebSearchTrace();
            String reason = isExplicitAutoSearchOptOut(query)
                    ? "explicit_no_search_opt_out"
                    : constraint.contextRequired() ? "session_context" : "self_contained_task";
            traceDynamicRouteMetadata(DynamicRagRoute.DIRECT_ANSWER);
            return new SearchDecision(false, SearchDecision.Depth.LIGHT, base.providers(), base.topK(),
                    reason, DynamicRagRoute.DIRECT_ANSWER, constraint);
        }
        if ((constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED
                || constraint.ragConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED)
                && !base.shouldSearch() && !base.providers().isEmpty()) {
            DynamicRagRoute forcedRoute = constraint.graphRagConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED
                    ? DynamicRagRoute.GRAPH_RAG
                    : constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED
                            ? DynamicRagRoute.WEB_SEARCH_RAG : DynamicRagRoute.LITE_RAG;
            SearchDecision.Depth forcedDepth = forcedRoute == DynamicRagRoute.GRAPH_RAG ? SearchDecision.Depth.DEEP : SearchDecision.Depth.LIGHT;
            String forcedReason = forcedRoute == DynamicRagRoute.GRAPH_RAG ? "multi_hop_relation"
                    : forcedRoute == DynamicRagRoute.WEB_SEARCH_RAG ? "current_or_verified_fact" : "bounded_factual_lookup";
            traceDynamicRouteMetadata(forcedRoute);
            return new SearchDecision(true, forcedDepth, base.providers(),
                    forcedRoute.limitTopK(base.topK()), forcedReason, forcedRoute, constraint);
        }
        return new SearchDecision(base.shouldSearch(), base.depth(), base.providers(), base.topK(),
                base.reason(), base.route(), constraint);
    }

    /** Short public hints can require evidence intent instead of treating every question as a lookup. */
    public SearchDecision decide(String query, SearchMode mode, List<String> providerIds, Integer topK,
                                 boolean inferSearchFromGeneralQuestion) {
        return decide(query, mode, providerIds, topK, inferSearchFromGeneralQuestion, true);
    }

    private SearchDecision decide(String query, SearchMode mode, List<String> providerIds, Integer topK,
                                  boolean inferSearchFromGeneralQuestion, boolean admitBareEntity) {
        return decide(query, mode, providerIds, topK, inferSearchFromGeneralQuestion, admitBareEntity, true);
    }

    private SearchDecision decide(String query, SearchMode mode, List<String> providerIds, Integer topK,
                                  boolean inferSearchFromGeneralQuestion, boolean admitBareEntity,
                                  boolean recordTrace) {
        if (mode == null) mode = SearchMode.AUTO;
        String effectiveQuery = ConstraintRoutingResolver.normalizePhoneticAsr(query);
        var scope = ConstraintRoutingResolver.transformScope(effectiveQuery);
        String instruction = scope == null ? effectiveQuery : scope.instruction();
        var intent = QueryIntentSignals.analyze(instruction);
        String q = intent.normalizedQuery().toLowerCase(Locale.ROOT);
        boolean personalExperiential = ConstraintRoutingResolver.isPersonalExperientialTurn(effectiveQuery);
        boolean selfContained = isSelfContainedPublicTask(effectiveQuery, intent.normalizedQuery(), scope);
        boolean stableConcept = STABLE_ATTRIBUTE_DEFINITION.matcher(q).matches()
                || isExplicitGeneralConceptOnly(effectiveQuery);
        boolean volatileFact = !personalExperiential && !selfContained && !stableConcept
                && hasVolatileFactIntent(intent, q);
        SearchVolatilityClassifier.VolatilityClass volatility =
                SearchVolatilityClassifier.classify(query, selfContained, stableConcept, volatileFact);
        TraceStore.put("search.freshness.volatile", volatileFact ? true : null);
        TraceStore.put("chat.search.volatilityClass", volatility.name());
        int k = (topK == null || topK <= 0) ? 5 : topK;
        // Resolve providers
        List<ProviderId> providers = new ArrayList<>();
        boolean hasProviderSelection = providerIds != null && !providerIds.isEmpty();
        if (hasProviderSelection) {
            for (String id : providerIds) {
                try {
                    providers.add(ProviderId.valueOf(id.trim().toUpperCase(Locale.ROOT)));
                } catch (Exception ignore) {
                    traceSuppressed("searchDecision.providerId", ignore);
                    // skip unknown providers
                }
            }
        }
        if (!hasProviderSelection) {
            // Default provider order when none specified
            boolean english = looksEnglish(query);
            if (english) {
                providers.add(ProviderId.TAVILY);
                providers.add(ProviderId.NAVER);
            } else {
                providers.add(ProviderId.NAVER);
                providers.add(ProviderId.TAVILY);
            }
        }
        if (mode != SearchMode.OFF && ConstraintRoutingResolver.instructionProhibitsWeb(instruction)) {
            if (recordTrace) {
                recordSkippedWebSearchTrace();
            }
            return new SearchDecision(false, SearchDecision.Depth.LIGHT, providers, k,
                    "explicit_no_search_opt_out", DynamicRagRoute.DIRECT_ANSWER);
        }
        if (mode != SearchMode.OFF && providers.isEmpty()) {
            return new SearchDecision(false, SearchDecision.Depth.LIGHT, providers, k,
                    "No recognized provider in explicit selection");
        }
        switch (mode) {
            case OFF:
                if (recordTrace) {
                    recordSkippedWebSearchTrace();
                }
                return new SearchDecision(false, SearchDecision.Depth.LIGHT, providers, k, "Search disabled by user");
            case FORCE_LIGHT:
                return new SearchDecision(true, SearchDecision.Depth.LIGHT, providers, k, "Forced light search");
            case FORCE_DEEP:
                return new SearchDecision(true, SearchDecision.Depth.DEEP, providers, k, "Forced deep search",
                        DynamicRagRoute.HYBRID_AGENTIC_RAG);
            case AUTO:
            default:
                if (ConstraintRoutingResolver.isInternalHomepageArchitectureQuery(effectiveQuery)
                        && !isExplicitAutoSearchOptOut(effectiveQuery)) {
                    boolean graphNeeded = effectiveQuery.toLowerCase(Locale.ROOT).contains("graphrag")
                            || effectiveQuery.contains("지식 그래프")
                            || effectiveQuery.contains("관계")
                            || effectiveQuery.contains("연결")
                            || effectiveQuery.contains("파이프라인");
                    DynamicRagRoute internalRoute = graphNeeded ? DynamicRagRoute.GRAPH_RAG : DynamicRagRoute.LITE_RAG;
                    SearchDecision.Depth internalDepth = graphNeeded ? SearchDecision.Depth.DEEP : SearchDecision.Depth.LIGHT;
                    String internalReason = graphNeeded ? "multi_hop_relation" : "bounded_factual_lookup";
                    if (recordTrace) {
                        traceDynamicRouteMetadata(internalRoute);
                    }
                    return new SearchDecision(true, internalDepth, providers,
                            internalRoute.limitTopK(k), internalReason, internalRoute);
                }
                boolean priorAttribute = intent.hasPriorEntityAttributeCue();
                boolean sessionContext = ((looksLikeSessionContextQuestion(q)
                        || isFollowUpArithmeticTask(effectiveQuery, intent.normalizedQuery())
                        || isSessionMemoryRetentionInstruction(effectiveQuery, intent.normalizedQuery())
                        || ConstraintRoutingResolver.isSessionLocalFollowUpOrRepair(effectiveQuery))
                        && !priorAttribute && !intent.hasStalenessRecheckCue());
                DefinitionIntent definition = selfContained || volatileFact ? DefinitionIntent.NONE
                        : classifyDefinition(effectiveQuery, intent.normalizedQuery(), inferSearchFromGeneralQuestion);
                boolean officialPageCitation = !selfContained && hasOfficialPageCitationIntent(effectiveQuery, q);
                Freshness freshness = volatileFact ? Freshness.VOLATILE_FACT
                        : selfContained || (definition == DefinitionIntent.GENERAL_CONCEPT && !officialPageCitation)
                                ? Freshness.STABLE_KNOWLEDGE : Freshness.UNSPECIFIED;
                boolean namedSubject = QueryTypeHeuristics.recommendationEntityQuestion(effectiveQuery) != null
                        || QueryTypeHeuristics.scopedEntityQuestion(effectiveQuery) != null
                        || (admitBareEntity && isBareEnglishEntity(effectiveQuery))
                        || (!selfContained && !stableConcept && hasExternalTechnicalDocIntent(effectiveQuery, q));
                boolean publicEvidence = PUBLIC_EVIDENCE_INTENT.matcher(q).find();
                boolean explicitLookup = officialPageCitation || hasExplicitDocumentLookupIntent(effectiveQuery) || (sessionContext
                        ? hasSessionWebCommand(effectiveQuery)
                        : hasExplicitWebLookupIntent(q));
                var selection = DynamicRagRoutePolicy.select(intent, freshness, definition,
                        explicitLookup, hasFactVerificationIntent(q) || publicEvidence,
                        namedSubject, hasLocalOrRecommendationIntent(q), sessionContext,
                        inferSearchFromGeneralQuestion);
                if (recordTrace) {
                    traceDynamicRouteMetadata(selection.route());
                }
                boolean shouldSearch = selection.route() != DynamicRagRoute.DIRECT_ANSWER;
                if (!shouldSearch && recordTrace) {
                    recordSkippedWebSearchTrace();
                }
                if (sessionContext && !shouldSearch) TraceStore.put("search.decision.sessionContextSuppressed", true);
                return new SearchDecision(shouldSearch, selection.depth(), providers,
                        shouldSearch ? selection.route().limitTopK(k) : k, selection.reason(), selection.route());
        }
    }

    private static void recordSkippedWebSearchTrace() {
        TraceStore.putIfAbsent("chat.subsystem.legacyWebState", "SKIPPED_BY_POLICY");
        TraceStore.putIfAbsent("chat.subsystem.codexWebState", "SKIPPED_BY_POLICY");
        TraceStore.putIfAbsent("chat.search.freshnessState", "NOT_APPLICABLE");
    }

    public record PublicChatDecision(SearchDecision effective, DynamicRagRoute baseRoute) {}

    /**
     * Public {@code /chat} {@link SearchMode#AUTO} entry with default 1-query light web search insurance
     * for non-trivial concepts, unfamiliar terms, and open questions while skipping greetings, arithmetic,
     * pure text transformations, private/session-local turns, and explicit search opt-outs.
     */
    public SearchDecision decideForPublicChatSurface(String query, SearchMode mode, Integer topK) {
        return decideForPublicChatSurfaceWithBase(query, mode, topK).effective();
    }

    public SearchDecision decideForPublicChatSurface(String query, SearchMode mode, Integer topK,
            ExecutionMode executionMode) {
        return decideForPublicChatSurfaceWithBase(query, mode, topK, executionMode).effective();
    }

    public PublicChatDecision decideForPublicChatSurfaceWithBase(String query, SearchMode mode, Integer topK) {
        return decideForPublicChatSurfaceWithBase(query, mode, topK, ExecutionMode.AUTO);
    }

    private PublicChatDecision decideForPublicChatSurfaceWithBase(String query, SearchMode mode, Integer topK,
            ExecutionMode executionMode) {
        ConstraintRoutingResolver resolver = new ConstraintRoutingResolver();
        RoutingConstraintDecision constraint = resolver.resolveForPublicChat(query, mode == null ? SearchMode.AUTO : mode);
        recordConstraintTrace(constraint);
        SearchDecision base = decide(query, mode, null, topK, false, false, false);
        DynamicRagRoute baseRoute = base.route() == null ? DynamicRagRoute.DIRECT_ANSWER : base.route();
        TraceStore.put("chat.search.baseRoute", baseRoute.name());
        // Priority Level 1 (PII/Sensitive) and Priority Level 2 (explicit turn-level no-search text)
        // override even FORCE_LIGHT / FORCE_DEEP so FORBIDDEN never returns shouldSearch=true.
        boolean privacyBlocked = query != null && (com.example.lms.service.guard.PIISanitizer.containsPrivateData(query)
                || com.example.lms.service.guard.SensitiveTopicDetector.isSensitiveText(query)
                || ConstraintRoutingResolver.isCrossAccountPrivateChatRequest(query));
        boolean explicitTextOptOut = isExplicitAutoSearchOptOut(query);
        boolean internalOnlyRagRequired = !privacyBlocked
                && constraint != null
                && constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.FORBIDDEN
                && constraint.ragConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED;
        if (internalOnlyRagRequired) {
            DynamicRagRoute internalRoute = constraint.graphRagConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED
                    ? DynamicRagRoute.GRAPH_RAG : DynamicRagRoute.LITE_RAG;
            SearchDecision.Depth internalDepth = internalRoute == DynamicRagRoute.GRAPH_RAG
                    ? SearchDecision.Depth.DEEP : SearchDecision.Depth.LIGHT;
            traceDynamicRouteMetadata(internalRoute);
            recordSkippedWebSearchTrace();
            return new PublicChatDecision(new SearchDecision(false, internalDepth, base.providers(),
                    internalRoute.limitTopK(base.topK()), "internal_only_rag_scope", internalRoute, constraint),
                    internalRoute);
        }
        boolean explicitConstraintNoWeb = (mode == null || mode == SearchMode.AUTO)
                && constraint != null
                && constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.FORBIDDEN
                && constraint.ragConstraint() != RoutingConstraintDecision.TriConstraint.REQUIRED;
        if (privacyBlocked || explicitTextOptOut || explicitConstraintNoWeb) {
            traceDynamicRouteMetadata(DynamicRagRoute.DIRECT_ANSWER);
            recordSkippedWebSearchTrace();
            String blockReason = (!privacyBlocked && (explicitTextOptOut
                    || (explicitConstraintNoWeb && constraint.decisionReasons().contains("USER_EXPLICIT_NO_SEARCH"))))
                    ? "explicit_no_search_opt_out"
                    : (explicitConstraintNoWeb && constraint.contextRequired() ? "session_context" : "self_contained_task");
            return new PublicChatDecision(new SearchDecision(false, SearchDecision.Depth.LIGHT, base.providers(),
                    base.topK(), blockReason, DynamicRagRoute.DIRECT_ANSWER, constraint), DynamicRagRoute.DIRECT_ANSWER);
        }
        if ((mode == null || mode == SearchMode.AUTO)
                && (isSelfContainedStandardCodeExample(query) || isSelfContainedCreativeOrQuotedOrResetTurn(query))) {
            traceDynamicRouteMetadata(DynamicRagRoute.DIRECT_ANSWER);
            recordSkippedWebSearchTrace();
            String directReason = isSelfContainedStandardCodeExample(query)
                    ? "self_contained_coding_example" : "self_contained_task";
            return new PublicChatDecision(new SearchDecision(false, base.depth(), base.providers(),
                    base.topK(), directReason, DynamicRagRoute.DIRECT_ANSWER, constraint),
                    DynamicRagRoute.DIRECT_ANSWER);
        }
        if (mode != null && mode != SearchMode.AUTO) {
            if (!base.shouldSearch()) {
                recordSkippedWebSearchTrace();
            } else {
                traceDynamicRouteMetadata(base.route());
            }
            return new PublicChatDecision(new SearchDecision(base.shouldSearch(), base.depth(), base.providers(),
                    base.topK(), base.reason(), base.route(), constraint), baseRoute);
        }
        if (constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.OPTIONAL
                && constraint.ragConstraint() != RoutingConstraintDecision.TriConstraint.REQUIRED
                && constraint.graphRagConstraint() != RoutingConstraintDecision.TriConstraint.REQUIRED
                && !constraint.evidenceRequired()
                && isStableRequest(query, QueryIntentSignals.analyze(query), executionMode)) {
            traceDynamicRouteMetadata(DynamicRagRoute.DIRECT_ANSWER);
            recordSkippedWebSearchTrace();
            return new PublicChatDecision(new SearchDecision(false, SearchDecision.Depth.LIGHT, base.providers(),
                    base.topK(), "stable_general_knowledge", DynamicRagRoute.DIRECT_ANSWER, constraint), baseRoute);
        }
        if (base.shouldSearch()) {
            traceDynamicRouteMetadata(base.route());
            return new PublicChatDecision(new SearchDecision(true, base.depth(), base.providers(),
                    base.topK(), base.reason(), base.route(), constraint), baseRoute);
        }
        if ((constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED
                || constraint.ragConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED)
                && !base.providers().isEmpty()) {
            DynamicRagRoute forcedRoute = constraint.graphRagConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED
                    ? DynamicRagRoute.GRAPH_RAG
                    : constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.REQUIRED
                            ? DynamicRagRoute.WEB_SEARCH_RAG : DynamicRagRoute.LITE_RAG;
            SearchDecision.Depth forcedDepth = forcedRoute == DynamicRagRoute.GRAPH_RAG ? SearchDecision.Depth.DEEP : SearchDecision.Depth.LIGHT;
            String forcedReason = forcedRoute == DynamicRagRoute.GRAPH_RAG ? "multi_hop_relation"
                    : forcedRoute == DynamicRagRoute.WEB_SEARCH_RAG ? "current_or_verified_fact" : "bounded_factual_lookup";
            traceDynamicRouteMetadata(forcedRoute);
            return new PublicChatDecision(new SearchDecision(true, forcedDepth, base.providers(),
                    forcedRoute.limitTopK(base.topK()), forcedReason, forcedRoute, constraint), baseRoute);
        }
        if (!shouldAdmitDefaultPublicAutoLightWebSearch(query, mode, base, executionMode)) {
            traceDynamicRouteMetadata(base.route());
            recordSkippedWebSearchTrace();
            return new PublicChatDecision(new SearchDecision(false, base.depth(), base.providers(),
                    base.topK(), base.reason(), base.route(), constraint), baseRoute);
        }
        int cappedTopK = Math.max(1, Math.min(DynamicRagRoute.LITE_RAG.limitTopK(base.topK()), 4));
        traceDynamicRouteMetadata(DynamicRagRoute.LITE_RAG);
        TraceStore.put("chat.search.defaultLightAdmitted", true);
        TraceStore.put("chat.search.freshnessState", "LIGHT_INSURANCE");
        return new PublicChatDecision(new SearchDecision(true, SearchDecision.Depth.LIGHT, base.providers(),
                cappedTopK, "default_public_auto_light_search", DynamicRagRoute.LITE_RAG, constraint), baseRoute);
    }

    private static void recordConstraintTrace(RoutingConstraintDecision c) {
        ConstraintLifecycleTracker.clearTurnTraceScope();
        if (c == null) return;
        TraceStore.put("chat.routing.constraint.intent", c.intent().name());
        TraceStore.put("chat.routing.constraint.complexity", c.complexity().name());
        TraceStore.put("chat.routing.constraint.freshnessScope", c.freshnessScope().name());
        TraceStore.put("chat.routing.constraint.webSearch", c.webSearchConstraint().name());
        TraceStore.put("chat.routing.constraint.rag", c.ragConstraint().name());
        TraceStore.put("chat.routing.constraint.graphRag", c.graphRagConstraint().name());
        TraceStore.put("chat.routing.constraint.verbosity", c.verbosity().name());
        TraceStore.put("chat.routing.constraint.outputFormat", c.outputFormat().name());
        TraceStore.put("chat.routing.constraint.coverage", c.coverage().name());
        TraceStore.put("chat.routing.constraint.reasoningEffort", c.reasoningEffort().name());
        TraceStore.put("chat.routing.constraint.candidateTier", c.candidateTier().name());
        TraceStore.put("chat.routing.constraint.uncertaintyDisclosure", c.uncertaintyDisclosureRequired());
        TraceStore.put("chat.routing.constraint.noSourceMutation", !c.sourceMutationAllowed());
    }

    private static final Pattern STANDARD_LANGUAGE_CUE = Pattern.compile(
            "(?iu)(?:(?<![A-Za-z0-9_])(?:java(?:\\s*(?:8|11|17|21))?|python(?:\\s*3)?|javascript|typescript|c\\+\\+(?:11|14|17|20)?|c#|golang|rust|kotlin|sql)(?![A-Za-z0-9_])"
                    + "|자바(?:\\s*(?:8|11|17|21))?|파이썬|자바스크립트|타입스크립트|코틀린)");
    private static final Pattern SELF_CONTAINED_CODE_ACTION_CUE = Pattern.compile(
            "(?iu)(?:(?:예시\\s*)?(?:코드|쿼리|예시|예제)(?:\\s*예시)?(?:를|만|로)?\\s*(?:보여|작성해|짜|만들어|알려|설명해|들어)\\s*(?:줘|주세요)"
                    + "|\\b(?:show|write|give|explain)\\b[^.!?\\n]{0,40}\\b(?:code|snippet|query|example)\\b)");
    private static final Pattern QUOTED_SENTENCE_MEANING = Pattern.compile(
            "(?is)^(?:다음|이|아래)?\\s*문장(?:이|은|의)?\\s*(?:무슨\\s*뜻|어떤\\s*의미)[^\"“‘「『]*[\"“‘「『].+[\"”’」』]\\s*[.!?]?$");
    private static final Pattern SELF_CONTAINED_CREATIVE_STORY = Pattern.compile(
            "(?iu)(?:창작\\s*(?:이야기|소설|시|글)|짧은\\s*(?:이야기|소설|동화|시)).*(?:써\\s*줘|작성해\\s*줘|만들어\\s*줘)");
    private static final Pattern TOPIC_RESET_SOCIAL_CLOSING = Pattern.compile(
            "(?iu)^(?:그건\\s*됐고|됐고).*다른\\s*(?:주제|이야기|얘기).*(?:인사|응원|위로|격려).*(?:건네|해)\\s*(?:줘|주세요)\\s*[.!?]?$");

    private static boolean isSelfContainedCreativeOrQuotedOrResetTurn(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String trimmed = query.strip();
        if (QUOTED_SENTENCE_MEANING.matcher(trimmed).matches()
                || TOPIC_RESET_SOCIAL_CLOSING.matcher(trimmed).matches()) {
            return true;
        }
        return !EXTERNAL_FRAMEWORK_OR_SEMVER_CUE.matcher(trimmed).find()
                && (QueryTypeHeuristics.isExplicitCreativeRequest(trimmed)
                        || SELF_CONTAINED_CREATIVE_STORY.matcher(trimmed).find());
    }
    private static final Pattern EXTERNAL_FRAMEWORK_OR_SEMVER_CUE = Pattern.compile(
            "(?iu)(?:\\b\\d+\\.\\d+(?:\\.\\d+)?\\b|\\b(?:langchain4j|spring\\s*boot|spring\\s*ai|react|next\\.?js|vue|angular|"
                    + "jackson|junit|hibernate|netty|kafka|kubernetes|docker|openai|anthropic|claude|gemini|cve-|pep\\s*\\d+)\\b"
                    + "|공식|문서|릴리스|변경점|패치|최신|오늘|현재|가격|출처|원문|인용|검증|검색|찾아|https?://)");

    static boolean isSelfContainedStandardCodeExample(String query) {
        if (query == null || query.isBlank() || query.length() > 220) {
            return false;
        }
        String effective = ConstraintRoutingResolver.normalizePhoneticAsr(query.strip());
        if (EXTERNAL_FRAMEWORK_OR_SEMVER_CUE.matcher(effective).find()
                || ConstraintRoutingResolver.isInternalHomepageArchitectureQuery(effective)
                || hasExplicitEvidenceSearchIntent(effective)) {
            return false;
        }
        return STANDARD_LANGUAGE_CUE.matcher(effective).find()
                && SELF_CONTAINED_CODE_ACTION_CUE.matcher(effective).find();
    }

    public static boolean isExplicitAutoSearchOptOut(String query) {
        return ConstraintRoutingResolver.hasExplicitWebSearchProhibition(query)
                || ConstraintRoutingResolver.isAttachmentOnlyEvidenceRequest(query);
    }

    /** True when a public {@code SearchMode.AUTO} DIRECT_ANSWER query should trigger 1 light search. */
    public static boolean shouldAdmitDefaultPublicAutoLightWebSearch(
            String query, SearchMode mode, SearchDecision baseDecision) {
        return shouldAdmitDefaultPublicAutoLightWebSearch(query, mode, baseDecision, ExecutionMode.AUTO);
    }

    private static boolean shouldAdmitDefaultPublicAutoLightWebSearch(
            String query, SearchMode mode, SearchDecision baseDecision, ExecutionMode executionMode) {
        if (mode != null && mode != SearchMode.AUTO) {
            return false;
        }
        if (query == null || query.isBlank()) {
            return false;
        }
        if (baseDecision != null && baseDecision.shouldSearch()) {
            return false;
        }
        return allowsPublicLookup(query, executionMode, false);
    }

    public static boolean mayRefinePublicPrefetch(String query, boolean registeredBase) {
        return query != null && !query.isBlank() && allowsPublicLookup(query, ExecutionMode.AUTO, registeredBase);
    }

    private static boolean allowsPublicLookup(String query, ExecutionMode executionMode, boolean registeredBase) {
        String effectiveQuery = ConstraintRoutingResolver.normalizePhoneticAsr(query);
        var intent = QueryIntentSignals.analyze(ConstraintRoutingResolver.routingInstruction(effectiveQuery));
        String q = intent.normalizedQuery().toLowerCase(Locale.ROOT);
        if (com.example.lms.service.NoEvidenceChatFallback.isCasualGreetingOnly(effectiveQuery)
                || isSelfContainedPublicTask(effectiveQuery, intent.normalizedQuery())
                // A stable definition needs no initial lookup. Only refine an existing, uncovered base.
                || (isStableRequest(effectiveQuery, intent, executionMode)
                        && !(registeredBase && intent.hasTimelessDefinitionCue()))
                || isSelfContainedStandardCodeExample(effectiveQuery)
                || QUOTED_SENTENCE_MEANING.matcher(effectiveQuery.strip()).matches()
                || isExplicitGeneralConceptOnly(effectiveQuery)
                || isExplicitAutoSearchOptOut(effectiveQuery)
                || ConstraintRoutingResolver.isAttachmentOnlyEvidenceRequest(effectiveQuery)
                || com.example.lms.service.FollowUpTopicCarryoverHelper.isSessionAliasDeclaration(effectiveQuery)
                || com.example.lms.service.NoEvidenceChatFallback.isSessionMemoryOnly(effectiveQuery)
                || ((looksLikeSessionContextQuestion(q)
                        || isFollowUpArithmeticTask(effectiveQuery, intent.normalizedQuery())
                        || isSessionMemoryRetentionInstruction(effectiveQuery, intent.normalizedQuery())
                        || ConstraintRoutingResolver.isSessionLocalFollowUpOrRepair(effectiveQuery))
                        && !intent.hasPriorEntityAttributeCue()
                        && !intent.hasStalenessRecheckCue())
                || com.example.lms.service.guard.PIISanitizer.containsPrivateData(effectiveQuery)
                || com.example.lms.service.guard.SensitiveTopicDetector.isSensitiveText(effectiveQuery)
                || ConstraintRoutingResolver.isCrossAccountPrivateChatRequest(effectiveQuery)) {
            return false;
        }
        return true;
    }

    private static final Pattern CLAUSE_BREAK = Pattern.compile(
            "(?iu)(?<=[.!?。！？])\\s+(?:(?:그리고|또한|and)\\s+)?|[;；]\\s*|\\R+|\\s+(?:그리고|또한|and also)\\s+");
    private static final Pattern EXPLAIN_OPERATION = Pattern.compile(
            "(?:개념|원리|동작\\s*방식|역할)(?:을|를)?\\s*(?:아주\\s*)?(?:쉽게|간단히|짧게)?\\s*"
                    + "(?:설명해|풀어|알려)\\s*(?:줘|주세요)[.!?~]*$");
    private static final Pattern DEFINITION_WITH_CAUSE = Pattern.compile(
            "^[가-힣A-Za-z ]{2,45}(?:이|가|은|는)\\h*(?:뭐|무엇|어떤\\h*것)(?:고|이고|인지)\\h*"
                    + "왜\\h+[가-힣 ]{1,36}지\\h*(?:쉽게|간단히)?\\h*설명해\\h*(?:줘|주세요)[.!?~]*$");
    private static final Pattern QUALIFIED_CONCEPT = Pattern.compile(
            "^[A-Z]{2,10}\\s+[가-힣]{2,10}(?:\\s+[가-힣]{2,10}){0,2}(?:가|이|란|은|는)\\s*"
                    + "(?:뭐야|뭔가요|무엇인가요|무엇이야)[?？.]*$");

    /** A mixed turn can skip retrieval only if every independent request can. */
    private static boolean isStableRequest(String query, QueryIntentSignals.IntentSignalResult whole,
            ExecutionMode mode) {
        if (isStablePublicExplanation(whole, mode)) return true;
        if (mode != null && mode != ExecutionMode.AUTO || query == null || query.length() > 320
                || whole.hasSpecialInput() || whole.hypotheticalOrQuoted() || whole.hasCoreference()
                || whole.hasPriorEntityAttributeCue() || whole.hasMultiHopRelationCue()
                || whole.hasTimeSensitiveFactCue() || whole.hasRecencyCue() || whole.hasStalenessRecheckCue()
                || hasExplicitEvidenceSearchIntent(query) || SearchQueryConstraints.hasConstraints(query)
                || QueryRiskClassifier.classify(query, null) == RiskBand.HIGH
                || EXTERNAL_FRAMEWORK_OR_SEMVER_CUE.matcher(query).find()) return false;
        String[] clauses = CLAUSE_BREAK.split(query.strip(), 4);
        if (clauses.length > 3) return false;
        for (String part : clauses) {
            String clause = part.strip();
            var intent = clauses.length == 1 ? whole : QueryIntentSignals.analyze(clause);
            if (clause.isEmpty() || intent.hasCoreference() || intent.hasExternalComparisonCue()) return false;
            if (clauses.length > 1 && (isSelfContainedPublicTask(clause, intent.normalizedQuery())
                    || isStablePublicExplanation(intent, mode))) continue;
            if (DEFINITION_WITH_CAUSE.matcher(clause).matches()) continue;
            if (intent.compound() || !(EXPLAIN_OPERATION.matcher(clause).find()
                    || QUALIFIED_CONCEPT.matcher(clause).matches())) return false;
        }
        return true;
    }

    public static boolean isStableExplanationSeed(String text) {
        return text != null && text.length() <= 180 && !isExplicitAutoSearchOptOut(text)
                && !hasExplicitEvidenceSearchIntent(text)
                && !text.contains("://") && ConstraintRoutingResolver.transformScope(text) == null
                && (ConstraintRoutingResolver.isExplanatoryTurn(text.strip())
                        || isStableRequest(text, QueryIntentSignals.analyze(text), ExecutionMode.AUTO));
    }

    private static final Pattern SUPPLIED_INGREDIENTS = Pattern.compile(
            "(?:집|냉장고|주방)에.{1,60}만\\s*(?:있|남).{0,32}(?:간식|요리|반찬|메뉴).{0,16}(?:추천|골라|알려)");

    private static boolean isStablePublicExplanation(QueryIntentSignals.IntentSignalResult intent,
            ExecutionMode executionMode) {
        String query = intent.normalizedQuery().strip();
        boolean phaseChange = (executionMode == null || executionMode == ExecutionMode.AUTO)
                && isWaterPhaseChangeExplanation(query);
        if (query.isEmpty() || intent.compound() || intent.hasSpecialInput() || intent.hypotheticalOrQuoted()
                || intent.hasMultiHopRelationCue() || intent.hasPriorEntityAttributeCue()
                || intent.hasRecencyCue() || intent.hasStalenessRecheckCue() || intent.hasTimeSensitiveFactCue()
                || (!phaseChange && SearchQueryConstraints.hasConstraints(query)) || hasExplicitEvidenceSearchIntent(query)
                || ConstraintRoutingResolver.isInternalHomepageArchitectureQuery(query)
                || QueryRiskClassifier.classify(query, null) == RiskBand.HIGH) {
            return false;
        }
        if (SUPPLIED_INGREDIENTS.matcher(query).find()
                && !EXTERNAL_FRAMEWORK_OR_SEMVER_CUE.matcher(query).find()) return true;
        if (COMPARISON_REQUEST.matcher(query).find()) {
            if (EXTERNAL_FRAMEWORK_OR_SEMVER_CUE.matcher(query).find()
                    || COMPARISON_MEASUREMENT.matcher(query).find()
                    || intent.hasCoreference() || intent.hasFactualLookupCue()) {
                return false;
            }
            return (intent.comparisonCue() && !intent.hasExternalComparisonCue() && intent.entities().size() >= 2)
                    || STANDARD_LANGUAGE_CUE.matcher(query).results()
                            .map(match -> match.group().toLowerCase(Locale.ROOT)).distinct().limit(2).count() == 2;
        }
        if (phaseChange || BASIC_NATURAL_CAUSE.matcher(query).matches()
                || ((executionMode == null || executionMode == ExecutionMode.AUTO)
                        && BASIC_POLYGON_COUNT.matcher(query).matches())) {
            return true;
        }
        if (classifyDefinition(query, query, false) == DefinitionIntent.GENERAL_CONCEPT) {
            return true;
        }
        String subject = QueryTypeHeuristics.unqualifiedDefinitionName(query);
        if (subject == null) subject = extendedDefinitionName(query, query);
        if (subject == null) {
            var english = ENGLISH_SIMPLE_DEFINITION.matcher(query);
            if (english.matches()) subject = english.group(1);
        }
        return subject != null && (ACADEMIC_DEFINITION_SUBJECT.matcher(subject).find()
                || COUNTRY_DEFINITION_NAMES.contains(subject.toLowerCase(Locale.ROOT)));
    }

    private static Set<String> countryDefinitionNames() {
        Set<String> names = new HashSet<>();
        for (String region : Locale.getISOCountries()) {
            Locale country = new Locale.Builder().setRegion(region).build();
            names.add(country.getDisplayCountry(Locale.ENGLISH).toLowerCase(Locale.ROOT));
            names.add(country.getDisplayCountry(Locale.KOREAN));
        }
        return Set.copyOf(names);
    }

    private static void traceDynamicRouteMetadata(DynamicRagRoute route) {
        if (route == null) return;
        TraceStore.put("rag.dynamic.agentRoles", route.agentRoles());
        TraceStore.put("rag.dynamic.requiresIndependentVerify", route.requiresIndependentVerify());
        TraceStore.put("rag.dynamic.earlyStopOnSufficientEvidence", route.earlyStopOnSufficientEvidence());
        TraceStore.put("rag.dynamic.cooldownNonRetryable", route.cooldownNonRetryable());
    }

    private static DefinitionIntent classifyDefinition(String query, String normalizedQuery, boolean inferFacts) {
        if (isExplicitGeneralConceptOnly(query) || STABLE_ATTRIBUTE_DEFINITION.matcher(normalizedQuery).matches()) {
            return DefinitionIntent.GENERAL_CONCEPT;
        }
        String sharedName = QueryTypeHeuristics.unqualifiedDefinitionName(query);
        String name = sharedName == null ? extendedDefinitionName(query, normalizedQuery) : sharedName;
        if (name == null || name.isBlank()) return DefinitionIntent.NONE;

        String norm = name.strip().replaceAll("\\s+", "").toLowerCase(Locale.ROOT);
        if (FOUNDATIONAL_DIRECT_CONCEPTS.contains(norm)
                || (sharedName != null && !QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(query))) {
            return DefinitionIntent.GENERAL_CONCEPT;
        }
        return inferFacts && !looksLikeSessionContextQuestion(norm) && isNamedDefinition(name)
                ? DefinitionIntent.NAMED_SUBJECT : DefinitionIntent.NONE;
    }

    private static boolean isNamedDefinition(String name) {
        return name.contains(" ") || KOREAN_DEFINITION_NAME.matcher(name).matches()
                || PRODUCT_DEFINITION_NAME.matcher(name).matches();
    }

    private static String extendedDefinitionName(String query, String normalizedQuery) {
        // Extend the shared extractor only for spaced names and punctuated product tokens.
        var match = EXTENDED_DEFINITION.matcher(normalizedQuery.strip());
        if (!match.matches()) return null;
        String candidate = match.group(1).replaceAll("\\h+", " ");
        boolean extended = candidate.contains(" ") || candidate.contains(".") || candidate.contains("+")
                || candidate.contains("#") || candidate.contains("_");
        return extended && !LOCAL_DEFINITION_PREFIX.matcher(candidate).find()
                && !BARE_ENTITY_NON_LOOKUP_CUE.matcher(candidate).find()
                && !com.example.lms.service.guard.PIISanitizer.containsPrivateData(query) ? candidate : null;
    }

    private static boolean isExplicitGeneralConceptOnly(String query) {
        if (query == null) return false;
        // The fallback's package-private classifier is outside this routing package.
        var request = GENERAL_CONCEPT_REQUEST.matcher(query.strip());
        return request.matches() && QueryTypeHeuristics.isDefinitional(request.group(1))
                && !GENERAL_CONCEPT_EVIDENCE_CUE.matcher(request.group(1)).find();
    }

    private static boolean isBareEnglishEntity(String query) {
        if (query == null) return false;
        String candidate = query.strip();
        return BARE_ENGLISH_ENTITY.matcher(candidate).matches()
                && !BARE_ENTITY_NON_LOOKUP_CUE.matcher(candidate).find()
                && !BARE_ENTITY_SOCIAL_CUE.matcher(candidate).find()
                && !com.example.lms.service.guard.PIISanitizer.containsPrivateData(query);
    }

    static boolean hasExplicitWebLookupIntent(String query) {
        String q = query == null ? "" : query;
        if (ConstraintRoutingResolver.instructionProhibitsWeb(query)) {
            return false;
        }
        boolean koreanWebLookup = q.contains("웹") && containsAny(q,
                "찾아", "찾아보", "검색해", "검색하", "가져오", "확인해", "확인하");
        boolean koreanSearchCommand = KOREAN_SEARCH_COMMAND.matcher(q).find();
        return koreanWebLookup || koreanSearchCommand || containsAny(q,
                "search the web", "browse the web", "look up online", "lookup online",
                "find online", "web lookup");
    }

    private static boolean hasOfficialPageCitationIntent(String query, String lowerCase) {
        // Analyze the Korean source command before sentence normalization can split a bare host at its dots.
        boolean korean = query != null && KOREAN_OFFICIAL_PAGE_CITATION.matcher(query.toLowerCase(Locale.ROOT)).find();
        if (!korean && !OFFICIAL_PAGE_CITATION.matcher(lowerCase).find()) return false;
        String command = unquotedSearchCommand(query, korean);
        return !ConstraintRoutingResolver.instructionProhibitsWeb(query)
                && (OFFICIAL_PAGE_CITATION.matcher(command).find() || KOREAN_OFFICIAL_PAGE_CITATION.matcher(command).find());
    }

    private static boolean hasExplicitDocumentLookupIntent(String query) {
        return (RequestedSourceUrl.fromQuery(query) != null || WebSearchRetriever.requestsOfficialDocument(query))
                && !ConstraintRoutingResolver.instructionProhibitsWeb(query);
    }

    private static boolean hasSessionWebCommand(String query) {
        String command = unquotedSearchCommand(query, false);
        return SESSION_WEB_COMMAND.matcher(command).find()
                && !ConstraintRoutingResolver.hasExplicitWebSearchProhibition(query);
    }

    private static String unquotedSearchCommand(String query, boolean preservePunctuation) {
        var normalized = com.example.lms.nlp.KoreanQueryNormalizer.normalize(query);
        String command = preservePunctuation ? normalized.raw() : normalized.normalized();
        for (String span : normalized.protectedSpans().values()) {
            if ("\"'“‘「『`~".indexOf(span.charAt(0)) >= 0) command = command.replace(span, " ");
        }
        return command.strip().toLowerCase(Locale.ROOT);
    }

    static boolean hasFactVerificationIntent(String query) {
        String q = query == null ? "" : query;
        return containsAny(q,
                "사실관계", "팩트체크", "팩트 체크", "교차 검증", "교차검증",
                "fact check", "fact-check", "cross-check", "cross check",
                "verify the facts", "verify facts");
    }

    public static boolean hasRecencyIntent(String query) {
        if (ConstraintRoutingResolver.isPersonalExperientialTurn(query)) {
            return false;
        }
        // Provider callers may receive a rewritten query whose original intent is carried by the request.
        return Boolean.TRUE.equals(TraceStore.get("search.freshness.volatile"))
                || hasRecencyIntent(QueryIntentSignals.analyze(query));
    }

    private static boolean hasVolatileFactIntent(QueryIntentSignals.IntentSignalResult intent, String text) {
        return VOLATILE_ATTRIBUTE.matcher(text).find() || intent.hasStalenessRecheckCue()
                || (intent.hasTimeSensitiveFactCue() && !intent.hasPriorEntityAttributeCue())
                || (hasRecencyIntent(intent)
                        && (!intent.hasPriorEntityAttributeCue() || intent.hasRecencyCue() || text.contains("지금")));
    }

    private static boolean hasRecencyIntent(QueryIntentSignals.IntentSignalResult intent) {
        String q = intent.normalizedQuery().toLowerCase(Locale.ROOT);
        boolean localUpdateContext = LOCAL_UPDATE_COMMAND.matcher(q).find()
                || POSSESSIVE_UPDATE_CONTEXT.matcher(q).find()
                || NOUN_UPDATE_COMMAND.matcher(q).find();
        if (localUpdateContext
                && !containsAny(q, "latest", "recent", "release", "news")) {
            return false;
        }
        if ((LOCAL_STATE_CONTEXT.matcher(q).find() || CURRENT_LOCAL_STATE_CONTEXT.matcher(q).find())
                && !containsAny(q, "latest", "recent", "release", "news", "today")) {
            return false;
        }
        return intent.hasRecencyCue()
                || containsAny(q, "업데이트", "패치", "출시", "발표", "뉴스", "근황", "지금")
                || ENGLISH_UPDATE_RELEASE_NEWS_INTENT.matcher(q).find();
    }

    private static boolean hasLocalOrRecommendationIntent(String query) {
        String q = query == null ? "" : query;
        return containsAny(q,
                "맛집", "추천", "근처", "가격", "얼마", "영업시간", "영업 시간",
                "위치", "가는 법", "가는법", "후기", "리뷰", "예약")
                || ENGLISH_LOCAL_INTENT.matcher(q).find();
    }

    /**
     * 세션/대화 자체에 대한 후속 질문인지 결정론적으로 판별한다.
     * 대화 맥락 지시어(기억/세션/방금/직전/you said 등)와 함께 접속 후속 표지
     * (그럼/이제/계속/then 등) 또는 회상 패턴(뭐라고/말했/what did i 등)이
     * 나타나면 세션 맥락 질문으로 본다. 맥락 지시어만 있는 단독 질문
     * (예: "기억력 좋아지는 방법이 뭐야?")은 억제하지 않는다.
     */
    private static boolean looksLikeSessionContextQuestion(String q) {
        if (q == null || q.isBlank()) {
            return false;
        }
        boolean metaRef = containsAny(q,
                "기억", "세션", "대화", "맥락", "방금", "아까", "직전", "이전", "앞서",
                "저장", "earlier", "previous message", "last message",
                "this session", "the session", "our conversation", "conversation",
                "you said", "i said", "we talked", "remember when", "chat history");
        if (!metaRef) {
            return false;
        }
        boolean followUp = containsAny(q,
                "그럼", "그러면", "그래서", "그런데", "이제", "계속", "그거", "그것",
                "다음", "다시", "then", "now what", "what now", "continue",
                "and then", "so what", "what should");
        boolean recall = containsAny(q,
                "뭐라고", "뭐라 했", "말했", "물어봤", "질문", "얘기", "말한",
                "did i say", "did i ask", "what i said", "what did i");
        return followUp || recall;
    }

    private static boolean hasExternalTechnicalDocIntent(String query, String normalizedLower) {
        if (query == null || query.isBlank() || normalizedLower == null
                || ConstraintRoutingResolver.hasExplicitWebSearchProhibition(query)
                || LOCAL_DEFINITION_PREFIX.matcher(query.strip()).find()
                || normalizedLower.contains("로컬에서")
                || LOCAL_UPDATE_COMMAND.matcher(normalizedLower).find()
                || POSSESSIVE_UPDATE_CONTEXT.matcher(normalizedLower).find()
                || NOUN_UPDATE_COMMAND.matcher(normalizedLower).find()
                || LOCAL_STATE_CONTEXT.matcher(normalizedLower).find()
                || CURRENT_LOCAL_STATE_CONTEXT.matcher(normalizedLower).find()
                || com.example.lms.service.guard.PIISanitizer.containsPrivateData(query)) {
            return false;
        }
        return TECHNICAL_ARTIFACT_TOKEN.matcher(query).find()
                && TECHNICAL_CONFIG_OR_SPEC_CUE.matcher(normalizedLower).find();
    }

    private static boolean containsAny(String query, String... markers) {
        if (query == null || query.isBlank() || markers == null) {
            return false;
        }
        for (String marker : markers) {
            if (marker != null && !marker.isBlank() && query.contains(marker)) {
                return true;
            }
        }
        return false;
    }

    /**
     * Heuristic to determine if a query appears to be English.  Counts Latin
     * letters versus Hangul syllables; if at least one Latin letter is present
     * and no Hangul is detected we consider it English.
     *
     * @param s the input query
     * @return true if the query appears to be English, false otherwise
     */
    private static boolean looksEnglish(String s) {
        if (s == null) return false;
        int latin = 0, hangul = 0;
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')) {
                latin++;
            }
            Character.UnicodeBlock b = Character.UnicodeBlock.of(c);
            if (b == Character.UnicodeBlock.HANGUL_SYLLABLES
                    || b == Character.UnicodeBlock.HANGUL_JAMO
                    || b == Character.UnicodeBlock.HANGUL_COMPATIBILITY_JAMO) {
                hangul++;
            }
        }
        return latin > 0 && hangul == 0;
    }

    private static void traceSuppressed(String stage, Throwable ignored) {
        String safeStage = SafeRedactor.traceLabelOrFallback(stage, "unknown");
        String errorType = SafeRedactor.traceLabelOrFallback(
                ignored == null ? null : ignored.getClass().getSimpleName(), "unknown");
        TraceStore.inc("search.decision.suppressed.count");
        TraceStore.inc("search.decision.suppressed." + safeStage + ".count");
        TraceStore.put("search.decision.suppressed.stage", safeStage);
        TraceStore.put("search.decision.suppressed.errorType", errorType);
        TraceStore.put("search.decision.suppressed." + safeStage, true);
        TraceStore.put("search.decision.suppressed." + safeStage + ".errorType", errorType);
    }
}
