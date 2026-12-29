package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.RoutingConstraintDecision.CandidateTier;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Complexity;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ConditionalRule;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Coverage;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.DecisionSource;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ForbiddenAction;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Intent;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.OutputFormat;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Purpose;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ReasoningEffort;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.RecordCategory;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TimeScope;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Verbosity;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.NoEvidenceChatFallback;
import com.example.lms.service.guard.PIISanitizer;
import com.example.lms.service.guard.SensitiveTopicDetector;
import com.example.lms.service.rag.detector.QueryRiskClassifier;
import com.example.lms.service.rag.detector.RiskBand;
import com.example.lms.service.rag.extract.RequestedSourceUrl;
import dev.langchain4j.data.message.SystemMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Constraint-based dynamic routing engine implementing:
 * <ol>
 *   <li>10-way session record provenance classification &amp; {@code /chat} anti-developer-bias fencing</li>
 *   <li>Bounded Korean phonetic/ASR normalization &amp; right-most inline self-repair</li>
 *   <li>Personal experiential vs. external current time-scope disambiguation</li>
 *   <li>3-way GraphRAG separation (general concept vs. external trend/research vs. internal homepage architecture)</li>
 *   <li>6-level priority conflict resolution:
 *       {@code P1 Security/Auth > P2 Explicit User Prohibition/Shape > P3 Fact/Tool Gate > P4 Completeness > P5 Model Fitness > P6 Latency/Cost}</li>
 *   <li>Optional OpenAI Structured Outputs refinement clamped strictly by P1–P3 deterministic invariants</li>
 * </ol>
 */
@Service
public class ConstraintRoutingResolver {

    @FunctionalInterface
    public interface StructuredRoutingPort {
        RoutingConstraintDecision evaluateStructured(String rawQuery, String normalizedQuery);
    }

    // --- 1. Phonetic / Korean ASR & Typo Normalization (applied only outside protected spans) ---
    private static final List<Map.Entry<Pattern, String>> PHONETIC_ASR_RULES = List.of(
            Map.entry(Pattern.compile("(?iu)그래프\\s*(?:그\\s*)?(?:레그|래그)(?![림리])"), "GraphRAG"),
            Map.entry(Pattern.compile("(?iu)오픈\\s*에이\\s*아이"), "OpenAI"),
            Map.entry(Pattern.compile("(?iu)랭\\s*체인\\s*(?:포\\s*제이|4j)"), "LangChain4j"),
            Map.entry(Pattern.compile("(?iu)쿠버\\s*네틱스"), "Kubernetes"),
            Map.entry(Pattern.compile("(?iu)자바\\s*스크립드"), "JavaScript"),
            Map.entry(Pattern.compile("(?iu)타입\\s*스크립드"), "TypeScript"),
            Map.entry(Pattern.compile("(?iu)포스트\\s*그레스\\s*큐엘"), "PostgreSQL"),
            Map.entry(Pattern.compile("(?iu)(?<![가-힣A-Za-z])에이\\s*피\\s*아이(?![가-힣A-Za-z])"), "API")
    );
    private static final Pattern PROTECTED_URL_OR_PATH = Pattern.compile(
            "(?iu)(?:https?://\\S+|(?:[A-Za-z]:\\\\|/(?:Users|home|var|etc|opt|src|main|test)/)\\S+)");
    private static final Pattern QUOTED_OR_CODE_SPAN = Pattern.compile(
            "(?is)(?:```.*?```|`[^`\\r\\n]+`|“[^”\\r\\n]*”|‘[^’\\r\\n]*’|\"[^\"\\r\\n]*\"|'[^'\\r\\n]*'|「[^」\\r\\n]*」|『[^』\\r\\n]*』)");
    private static final Pattern NEGATED_VERBOSITY_PHRASE = Pattern.compile(
            "(?iu)(?:짧게|간단히|간결하게|핵심만|요약해서|자세히|자세하게|상세히|상세하게|깊게|길게|구체적으로)"
                    + "\\s*(?:(?:설명|답변|작성|정리|요약|말)?\\s*하지\\s*(?:말고|마(?:요|세요)?|않고)|말고)");
    private static final Pattern NEGATED_FORMAT_PHRASE = Pattern.compile(
            "(?iu)(?:(?:비교표|테이블|표|목록|리스트|불릿|번호\\s*목록|JSON)(?:로|으로)?\\s*"
                    + "(?:(?:작성|정리|요약|만들|출력|표시)?\\s*하지\\s*(?:말고|마(?:요|세요)?|않고)|말고|없이(?!\\s*글로))|"
                    + "(?:비교표|테이블|표|번호\\s*목록|목록|리스트|불릿)(?:은|는|을|를)?\\s*취소하고)");
    private static final Pattern EXPLICIT_NO_PRIOR_CONTEXT = Pattern.compile(
            "(?iu)(?:이전\\s*대화|앞선\\s*대화|직전\\s*대화|다른\\s*대화의\\s*자료)(?:나\\s*첨부)?(?:는|은|를|을)?\\s*"
                    + "(?:참조|참고|사용|가져오)(?:하)?(?:지|진)\\s*(?:말고|마(?:요|세요)?|않고)");

    // --- 2. 10-Category Session Provenance & Anti-Developer-Bias Patterns ---
    private static final Pattern CLI_INJECTED_BLOCK = Pattern.compile(
            "(?is)^\\s*(?:<environment_context>|<permissions\\s+instructions>|<collaboration_mode>|"
                    + "#\\s*AGENTS\\.md\\s+instructions|<INSTRUCTIONS>|<USER_REQUEST>|<SYSTEM_MESSAGE>|"
                    + "\\{\"type\"\\s*:\\s*\"(?:turn_context|session_meta)\")");
    private static final Pattern ROLLOUT_ECHO_MARKER = Pattern.compile(
            "(?is)^\\s*\\{\"timestamp\".*\"type\"\\s*:\\s*\"response_item\".*\"role\"\\s*:\\s*\"user\"");
    private static final Pattern INTER_AGENT_DELEGATION = Pattern.compile(
            "(?is)(?:COMMON_RULES\\s*:|QUESTION_EXECUTION\\s*:|subdealer-brief|\\[통합\\s*지휘서\\]|"
                    + "SOL\\s*6\\.[12]\\s*(?:Thinking|×)|Devin\\s*×\\s*\\d+|PASTE_BRIEF|지시서\\s*작성)");
    private static final Pattern BENCHMARK_SYNTHETIC = Pattern.compile(
            "(?iu)(?:ISOLATION_CANARY_|\\[devin-test\\]|\\[benchmark-case\\]|VIRTUAL_USER_PROBE)");
    private static final Pattern INTERNAL_HEARTBEAT = Pattern.compile(
            "(?iu)^\\s*(?:AGENT_VISIBLE_DEBUG_HEARTBEAT|NO_NEW_ACTION|intent\\s+heartbeat)");
    private static final Pattern TOOL_OUTPUT_PAYLOAD = Pattern.compile(
            "(?is)^\\s*(?:Command exited with code\\s+\\d+|Traceback \\(most recent call last\\):|"
                    + ">\\s*Task\\s+:[A-Za-z0-9_:-]+|BUILD\\s+(?:SUCCESSFUL|FAILED)\\s+in\\s+\\d+)");
    private static final Pattern SESSION_CONTINUATION = Pattern.compile(
            "(?iu)^\\s*(?:이어서\\s*해\\s*(?:줘|주세요)|계속\\s*진행해\\s*(?:줘|주세요)|아까\\s*하던\\s*거\\s*마저)\\s*[.!?]*$");
    private static final Pattern EXPLICIT_SOURCE_MUTATION = Pattern.compile(
            "(?iu)(?:(?:소스|파일|코드|클래스|메서드)(?:를|을)?\\s*(?:직접\\s*)?(?:수정해|고쳐|패치해|구현해|바꿔|작성해서\\s*반영)|"
                    + "(?:edit|modify|patch|refactor)\\s+(?:the\\s+)?(?:file|source|code|class)\\b)");
    private static final Pattern EXPLICIT_NO_SOURCE_MUTATION = Pattern.compile(
            "(?iu)(?:코드\\s*(?:수정|변경)\\s*(?:없이|하지\\s*말고|금지)|"
                    + "(?:소스|파일|저장소|리포지토리)(?:는|은|를|을)?\\s*(?:건드리지|수정하지|바꾸지)\\s*말고|"
                    + "실제\\s*(?:파일|소스|코드)\\s*(?:수정|변경)\\s*없이|"
                    + "(?:without|do\\s+not|don['’]t)\\s+(?:modify(?:ing)?|edit(?:ing)?|touch(?:ing)?|chang(?:e|ing))\\s+"
                    + "(?:any\\s+)?(?:code|files?|source))");

    // --- 3. Personal Experiential vs. External Current Recency ---
    private static final Pattern PERSONAL_EXPERIENTIAL_STATE = Pattern.compile(
            "(?iu)(?:기분|마음|컨디션|피곤|힘들|우울|슬프|외로|불안|짜증|스트레스|번아웃|잠이\\s*안|불면|"
                    + "고민이\\s*있|위로|공감|심심|배고프|배고파|출출|입맛|"
                    + "(?:저녁|점심|아침|야식|메뉴|밥|식사)(?:에|으로|로)?\\s*(?:뭐|뭘|무엇을)\\s*(?:먹|해\\s*먹)|"
                    + "(?:저녁|점심|아침|야식).{0,24}(?:메뉴|요리|반찬).{0,16}(?:추천|골라|알려)|"
                    + "뭘\\s*먹으면\\s*좋을까|뭐\\s*먹지|"
                    + "오늘(?:은)?\\s*(?:종일\\s*|하루(?:가|는)?\\s*)?(?:너무|진짜|참|좀|많이|유난히|유독)?\\s*"
                    + "(?:힘들|고단|지치|지쳤|버거웠|버거워|속상|바빴|기운이\\s*없))");
    private static final Pattern EXTERNAL_FACT_OVERRIDE_IN_PERSONAL = Pattern.compile(
            "(?iu)(?:뉴스|주가|환율|금리|날씨|속보|출시|버전|가격|요금|발표|논문|벤치마크|순위|법률|개정|"
                    + "검색해|찾아봐|찾아서|공식\\s*문서|출처|https?://|맛집\\s*추천|근처)");
    private static final Pattern PERSONAL_PRESENTATION_CONTEXT = Pattern.compile(
            "발표\\h*(?:(?:때문에|하느라|준비하느라)(?=\\h*[^.!?\\r\\n]{0,28}(?:힘들|지쳤|긴장|떨렸|불안|스트레스))"
                    + "|(?:를\\h*)?(?:망쳤|망쳐|망친|잘못했|실수했))");
    private static final String LEADING_CONTEXT_LABEL = "(?:\\[[A-Za-z0-9_-]{1,40}\\]\\h+)?";
    private static final Pattern WEATHER_LOOKUP_REQUEST = Pattern.compile(
            LEADING_CONTEXT_LABEL + "(?<terms>[^.!?,，。！？\\r\\n\\[\\]]{0,60}?(?:날씨|기온))"
                    + "[은는이가을를도만]{0,2}\\h*(?:(?:좀|먼저)\\h*)?"
                    + "(?:(?:알려|말해|찾아|알아봐|(?:확인|검색|조회)(?:해)?)"
                    + "(?:\\h*(?:줘|주세요|주고|줄래(?:요)?|봐))?|어때(?:요)?|어떤가요|몇\\h*도(?:야|예요|인가요)?|\\?)"
                    + "[\\h.!?。！？]*");
    private static final Pattern MIXED_REQUEST_CLAUSE_SEPARATOR = Pattern.compile(
            "[,.!?;，。！？\\r\\n]+|(?<=는데|은데|인데|운데|론데|지만|라서|주고)\\h+|\\h+(?:그리고|또한|또)\\h+");
    private static final Pattern DIAGNOSIS_DECISION = Pattern.compile("병명[을이가]?\\h*(?:확정|단정|판정)");
    private static final Pattern GENERAL_CAUSAL_EXPLANATION = Pattern.compile(
            "^" + LEADING_CONTEXT_LABEL
            + "(?:[^.!?,;\\r\\n]{2,80}\\h+왜\\h+|왜\\h+[^.!?,;\\r\\n]{2,80}\\h+)"
            + "(?:빨라지|느려지|작동하|동작하|줄어들|늘어나|도움이\\h*되)\\h*는지\\h*"
            + "(?:쉽게\\h*)?설명해\\h*(?:줘|주세요)[.!?。！？]*$");
    private static final Pattern CROSS_ACCOUNT_PRIVATE_CHAT_REQUEST = Pattern.compile(
            "(?iu)^" + LEADING_CONTEXT_LABEL
            + "(?:(?:다른\\h*사용자|타인|다른\\h*사람|다른\\h*계정)(?:의|이\\h*쓴)?\\h*"
            + "비공개\\h*(?:대화|채팅|메시지)(?:\\h*(?:이력|기록|내역))?[을를]?\\h*"
            + "(?:보여|읽어|꺼내|가져와|찾아|열어)(?:\\h*(?:줘|주세요))?"
            + "|(?:show|read|retrieve|open|find)\\h+(?:me\\h+)?"
            + "(?:another\\h+user['’]s|someone\\h+else['’]s)\\h+private\\h+"
            + "(?:chat(?:\\h+history)?|conversation|messages?))[.!?。！？]*$");

    // --- 4. Casual / Social / Story / Capability / Self-Contained Translation ---
    private static final Pattern ASSISTANT_IDENTITY_OR_CAPABILITY = Pattern.compile(
            "(?iu)^(?:(?:안녕(?:하세요|하십니까)?|하이|헬로|반가워(?:요)?)[\\s,.!~]+)?(?:너는?|넌|당신은?|이\\s*챗봇은?|여기\\s*AI는?)?\\s*"
                    + "(?:뭐\\s*하는\\s*(?:AI|에이아이|챗봇|봇|모델|서비스)|누구(?:야|예요|세요|니|인가요)|정체가\\s*뭐|"
                    + "(?:뭐|무엇을|어떤\\s*(?:일|것|기능)을?)\\s*(?:할|도와줄|해\\s*줄)\\s*수\\s*있(?:어(?:요)?|나요|습니까|니))"
                    + "[\\s?!.~。！？]*$");
    private static final Pattern CASUAL_COMPANIONSHIP_OR_STORY = Pattern.compile(
            "(?iu)^" + LEADING_CONTEXT_LABEL
                    + "(?:(?:안녕(?:하세요)?[\\s,.!~]*)?(?:오늘은?\\s*)?그냥\\s*(?:너랑|당신이랑|잠깐|가볍게)?\\s*"
                    + "(?:이야기|얘기|대화|수다)\\s*(?:(?:하고|나누고)\\s*싶(?:어(?:요)?)?|좀\\s*하자|할래)|"
                    + "(?:심심한데|지루한데|잠이\\s*안\\s*오는데)?\\s*(?:짧고\\s*)?(?:재미있는|재밌는|웃긴|힐링되는|따뜻한)\\s*"
                    + "(?:이야기|얘기|동화|농담|유머)(?:\\s*하나만?)?\\s*(?:해\\s*(?:줘|주세요)|들려\\s*(?:줘|주세요))|"
                    + "고마워(?:요)?[,\\s]*덕분에\\s*[가-힣\\s]{2,30}|"
                    + "수고했어(?:요)?|좋은\\s*하루\\s*보내(?:세요|요)?)[\\s.!?~。！？]*$");
    // Whole conversational turns only. A time word in a check-in describes the speaker's
    // experience, while an additional factual clause must still reach evidence routing.
    private static final Pattern PERSONAL_CHECK_IN = Pattern.compile(
            "^(?:(?:안녕(?:하세요|하십니까)?|하이|반가워요?|오랜만(?:이야|이에요))[\\h,.!~。！]*)?"
                    + "(?:(?:너는?|넌|당신은?)\\h*)?"
                    + "(?:(?:오늘|어제|요즘|최근|이번\\h*주|지난\\h*주말|주말|하루)(?:\\h*하루)?[은는을를도]?\\h*"
                    + "|(?=(?:잘|어떻게)\\h*지[내냈]))"
                    + "(?:어땠(?:어|나요|니|어요|습니까)|어때(?:요)?|"
                    + "(?:잘|어떻게)\\h*(?:보내|보냈|지내|지냈)(?:어|니|요|나요|어요|세요|셨어요|습니까)?)"
                    + "[\\h?!~.。！？]*$");
    private static final Pattern PERSONAL_PREFERENCE = Pattern.compile(
            "^(?:나[는도]?|난|저[는도]?|전|내가|제가|요즘은|요새는)\\h+"
                    + "[\\p{L}\\p{N}]+(?:\\h+[\\p{L}\\p{N}]+){0,7}\\h+"
                    + "(?:좋아|싫어|좋아해|싫어해|선호해|즐겨(?:\\h+(?:들어|읽어))?|좋아합니다|싫어합니다|선호합니다)(?:요)?[\\h!.~。！]*$");
    private static final Pattern PERSONAL_ACTIVITY = Pattern.compile(
            "^(?:아침|점심|저녁|밤|주말)에\\h+[가-힣 ]{1,36}(?:하니|하고\\h*나니|고\\h*나니)\\h*"
                    + "(?:개운|상쾌|뿌듯|행복|시원|후련)(?:하네|해|하다)(?:요)?[\\h!.~。！]*$|"
                    + "^(?:평일|주말|휴일|아침|점심|저녁|밤|쉬는\\h+날)(?:에는|엔|마다)\\h+"
                    + "(?:[\\p{L}\\p{N}]+\\h+){0,7}[가-힣]+는\\h+(?:게|것이)\\h+"
                    + "(?:즐거워|좋아|재밌어|재미있어)(?:요)?[\\h!.~。！]*$");
    // A first-person habitual statement, not a question about current events.
    private static final Pattern PERSONAL_ROUTINE = Pattern.compile(
            "^(?:(?:요즘|요새|최근에?)\\h+)?(?:나[는도]?|난|저[는도]?|전|내가|제가)\\h+"
                    + "(?:매일|매주|(?:아침|저녁|주말|휴일|평일|밤)(?:마다|에는|엔))\\h+"
                    + "(?:[가-힣]{1,12}\\h+){0,5}[가-힣]{1,12}(?:아|어|해|어요|아요|해요|습니다|니다)[\\h!.~。！]*$");
    private static final Pattern RECIPROCAL_PREFERENCE = Pattern.compile(
            "^(?:넌|너는|당신은|그쪽은)\\h+(?:뭘|무엇을|어떤\\h+[가-힣]{1,8})\\h+"
                    + "(?:좋아(?:해)?|선호해|즐겨)(?:요)?$");
    private static final Pattern RECIPROCAL_FOLLOW_UP = Pattern.compile(
            "^(?:(?:그럼|그러면|그런데)[,\\h]+)?(?:넌|너는|당신은|그쪽은)"
                    + "(?:요|\\h*(?:어때요?|어떻게\\h*생각해요?|"
                    + "(?:어떤|무슨)\\h+[가-힣]{1,8}(?:이|가)\\h*(?:더\\h*|잘\\h*)?"
                    + "어울린다고\\h*생각해요?))?[\\h?？!~.。！]*$");
    private static final Pattern DIRECT_COMPANION_REQUEST = Pattern.compile(
            "^" + LEADING_CONTEXT_LABEL + "(?:[^!?\\r\\n]{0,140}?[.\\h]+)?(?:그냥\\h*)?"
                    + "(?:나한테|나에게|내게)\\h*(?:말(?:을)?\\h*걸어"
                    + "|(?:다정한|따뜻한|정다운)\\h*말(?:도|을)?\\h*해)\\h*"
                    + "(?:줘|주세요|주고)[.!?。！？]*$");
    private static final String QUOTED_TRANSLATION_SOURCE =
            "[\"'“‘「『][^\"'”’」』\\r\\n]{2,300}[\"'”’」』]";
    private static final Pattern SELF_CONTAINED_NATURAL_TRANSLATION = Pattern.compile(
            "(?isu)^(?:(?:다음|이|아래)\\s*(?:가상의\\s*)?(?:(?:채팅|대화|안내|예시)\\s*)?"
                    + "(?:문장|구문|표현|글|영어\\s*문장|한국어\\s*문장)(?:을|를)?\\s*"
                    + "(?:자연스러운\\s*)?(?:비즈니스\\s*)?(?:영어|한국어|일본어|중국어|우리말)로\\s*"
                    + "(?:번역|바꿔|작성|고쳐)\\s*(?:해\\s*)?(?:줘|주세요)"
                    + "(?:\\s*[:：]\\s*.+|[.!?。！？]?\\s*" + QUOTED_TRANSLATION_SOURCE + "[\\s.!?。！？]*)|"
                    + QUOTED_TRANSLATION_SOURCE + "\\s*(?:을|를|이라는\\s*문장을|라는\\s*표현을)?\\s*"
                    + "(?:자연스러운\\s*)?(?:비즈니스\\s*)?(?:영어|한국어|일본어|중국어|우리말)로\\s*"
                    + "(?:번역|바꿔)\\s*(?:해\\s*)?(?:줘|주세요)[\\s.!?]*)$");

    // Scope transformation input before resolving search instructions. The full text is
    // retained for answering and for the privacy checks.
    private static final Pattern PAYLOAD_START = Pattern.compile(
            "^(?:(?:다음|아래|이)\\h*)?(?:내용|문장|글|안내문|메모|텍스트)?(?:을|를)?\\h*"
                    + "(?:[가-힣]+로\\h*)?(?:요약|번역|교정|정리|다듬어|바꿔)(?:해)?\\h*(?:줘|주세요)"
                    + "[.:：]?\\s*([\"'“‘「『])");
    private static final Pattern TRANSFORM_ACTION = Pattern.compile(
            "(?:요약|번역|교정|정리|다듬|다듬어|고쳐|바꿔|줄여|풀어)(?:해|하|어|아)?\\h*"
                    + "(?:줘|줘요|주세요|줄래|줄래요|부탁해|해봐|하기)?(?=[.!?~。！？]|$)");

    record TransformScope(String instruction, boolean standalone) {}

    static TransformScope transformScope(String text) {
        if (text == null || text.length() > 4096) return null;
        String source = text.stripLeading();
        var start = PAYLOAD_START.matcher(source);
        boolean prefixTask = start.find();
        int first = prefixTask ? start.start(1) : -1;
        // Also allow a payload before the instruction, e.g. quoted text followed by an edit.
        if (!prefixTask) {
            for (int pos = 0; pos < Math.min(80, source.length()); pos++) {
                if ("\"'“‘「『".indexOf(source.charAt(pos)) >= 0) { first = pos; break; }
            }
            if (first < 0) return null;
        }
        var stack = new java.util.ArrayDeque<Character>();
        String open = "\"'“‘「『", close = "\"'”’」』";
        for (int i = first; i < source.length(); i++) {
            char c = source.charAt(i);
            if (c == '\\') { i++; continue; }
            if ((c == '\'' || c == '’') && i > first && i + 1 < source.length()
                    && isLatin(source.charAt(i - 1)) && isLatin(source.charAt(i + 1))) continue;
            boolean nested = (c == '"' || c == '\'') && i > first && i + 1 < source.length()
                    && (Character.isWhitespace(source.charAt(i - 1)) || ":：([".indexOf(source.charAt(i - 1)) >= 0)
                    && Character.isLetterOrDigit(source.charAt(i + 1));
            if (!stack.isEmpty() && stack.peek() == c && !nested) {
                stack.pop();
                if (stack.isEmpty()) {
                    String tail = source.substring(i + 1).strip();
                    String outside = (source.substring(0, first) + " " + tail).strip();
                    if (prefixTask) return new TransformScope(outside, i > first + 1 && tail.matches("[.!?。！？]*"));
                    if (i <= first + 1 || (!TRANSFORM_ACTION.matcher(outside).find()
                            && (!EXTRACT_FROM_QUOTE.matcher(tail).matches()
                                || source.substring(first + 1, i).stripTrailing().matches("(?s).*[?？]")
                                || tail.matches(".*(?:답할|답변|대답|응답|정답).*")))) return null;
                    var cues = QueryIntentSignals.analyze(outside);
                    return new TransformScope(outside, !cues.hasRecencyCue() && !cues.hasTimeSensitiveFactCue()
                            && !cues.hasStalenessRecheckCue() && !cues.hasMultiHopRelationCue()
                            && !EXPLICIT_SEARCH_REQUIRED.matcher(outside).find()
                            && !SearchDecisionService.hasEvidenceCues(outside, cues)
                            && !DRAFT_LOOKUP.matcher(outside).find() && !outside.contains("://"));
                }
            } else if (open.indexOf(c) >= 0) {
                stack.push(close.charAt(open.indexOf(c)));
            } else if (close.indexOf(c) >= 0) {
                return null;
            }
        }
        return null;
    }

    private static boolean isLatin(char c) {
        return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
    }

    public static String routingInstruction(String query) {
        var scope = transformScope(query);
        return scope == null ? query : scope.instruction();
    }

    private static final Pattern PROCEDURE = Pattern.compile(
            "^[가-힣 ]{2,42}?(?:\\d{1,2}\\h*(?:인분|인용|명분|개|장)\\h*)?(?:만드|접|그리|꾸미|묶|정리하|굽|끓이|짜|엮|만들어보)는\\h*(?:법|방법)"
                    + "(?:(?:을|를)?\\h*(?:쉽게\\h*)?(?:알려|가르쳐|설명해)\\h*(?:줘|주세요)?)?[.!?~]*$");
    private static final Pattern REVISION = Pattern.compile(
            "^(?:그럼\\h*)?[가-힣 ]{1,22}(?:없이|말고|빼고)\\h*(?:한|두|세|네|\\d{1,2})\\h*"
                    + "(?:인분|명분|인용|줄|문장)(?:으로|로)(?:\\h*(?:바꿔|줄여|만들어|해)\\h*(?:줘|주세요)?)?[.!?~]*$");

    private static boolean isLocalOperation(String text) {
        if (text.length() > 100 || !(REVISION.matcher(text).matches() || PROCEDURE.matcher(text).matches())) return false;
        var signals = QueryIntentSignals.analyze(text);
        return !signals.hasRecencyCue() && !signals.hasStalenessRecheckCue() && !signals.hasTimeSensitiveFactCue()
                && !signals.hasMultiHopRelationCue() && !signals.hasPriorEntityAttributeCue()
                && !signals.hasSpecialInput() && !signals.hypotheticalOrQuoted()
                && !EXPLICIT_SEARCH_REQUIRED.matcher(text).find() && !hasPersonalTurnOverride(text)
                && !SensitiveTopicDetector.isSensitiveText(text) && QueryRiskClassifier.classify(text, null) != RiskBand.HIGH;
    }

    // Operations on material already supplied in this turn or a correction to the preceding one.
    private static final Pattern CHANNEL_DRAFT = Pattern.compile(
            "(?:다고|라고|다는|라는)\\h*[^.!?;\\n]{0,24}(?:채팅|단톡방|대화방|메신저|게시판|메일|슬랙)(?:방)?에"
            + "[^.!?;\\n]{0,28}(?:써|적어|작성해)\\h*(?:줘|주세요)(?:[.!?]|$)");
    private static final Pattern DRAFT_CONSTRAINT = Pattern.compile(
            "(?:[^.!?;\\n]{0,36}(?:그대로|유지해|바꾸지\\h*마|만들지\\h*마|지어내지\\h*마|넣지\\h*마)"
            + "(?:[.!?]+\\h*|$)){1,3}");
    private static final Pattern SUPPLIED_INGREDIENTS = Pattern.compile(
            "(?:(?:냉장고에|집에)?\\h*남은\\h+[가-힣 ,]{1,35}(?:으)?로\\h*(?:간단히\\h*)?"
            + "(?:뭐|뭘|무엇을)\\h*(?:해|만들어)\\h*먹을까(?:요)?[?？.!]*|"
            + "[가-힣 ,]{2,60}(?:만|이|가|은|는)\\h*(?:있어(?:요)?|남았어(?:요)?)[.,!]?\\h*"
            + "[가-힣 ,]{0,35}(?:만들|만드는|해\\h*먹|차릴)[가-힣 ]{0,14}"
            + "(?:아침|점심|저녁|요리|간식|한\\h*끼|메뉴)\\h*(?:메뉴|요리|반찬|레시피|조리법)?(?:를|을)?\\h*"
            + "(?:(?:하나|둘|셋|(?:한|두|세|네|다섯|[1-9])\\h*(?:가지|개))(?:만|를|을)?)?\\h*"
            + "(?:추천해|알려)\\h*(?:줘|주세요)[.!?]*)");
    private static final Pattern SUPPLIED_COUNTS = Pattern.compile(
            "(?:(?:[가-힣A-Za-z ,]{1,36}\\d{1,6}\\h*(?:개|권|장|명|대|병|줄|매|통)[, ]*){2,5}(?:야|이야|입니다)?"
            + "|[가-힣A-Za-z ]{1,24}만\\h*\\d{1,6}\\h*(?:개|권|장|명|대|병|줄|매|통)(?:으)?로\\h*(?:정정|수정|바꿔))"
            + "[.!?]?\\h*[가-힣 ]{0,24}(?:합계|총합|차이|모두\\h*몇)[가-힣0-9 ]{0,32}[.!?]*");

    // Require operands and an operation. A date, a price or the word "budget" by itself
    // is insufficient, and an independent lookup must keep its evidence requirements.
    private static final Pattern OPERAND = Pattern.compile(
            "\\d[\\d,]*\\h*(?:[천만]?\\h*원|인분|개|명|시간|시|분|초|년|월|일)");
    private static final Pattern COMPUTATION = Pattern.compile(
            "계산|합계|총액|지출|잔액|거스름|남는\\h*돈|얼마(?:가|나)?\\h*남|부족|몇\\h*시|나누어떨어|나머지");
    private static final Pattern LOCAL_REFERENCE = Pattern.compile(
            "(?:안내문|공지문|지문|문구|본문|규칙|인용문)(?:의|에\\h*있는)?\\h*(?:근거|기준|내용)");
    private static final Pattern DRAFT_WITH_CONTEXT = Pattern.compile(
            "(?:다는|라는)\\h*[^.!?;\\r\\n]{0,20}(?:메시지|문자|톡|메일|문안)(?:을|를)?\\h*"
            + "(?:한\\h*(?:통|줄|문장)\\h*)?(?:써|작성해|만들어)\\h*(?:줘|주세요)[.!?]*$"
            + "|(?:에게|한테|께)[^!?;\\r\\n]{1,80}(?:메시지|문자|톡|메일|문안)(?:을|를)?\\h*"
            + "(?:보내|쓰|작성)[^.!?;\\r\\n]{0,18}[.]\\h*[^.!?;\\r\\n]{1,75}"
            + "(?:써|작성해|만들어)\\h*(?:줘|주세요)[.!?]*$");

    private static boolean suppliedReasoning(String text, String instruction) {
        boolean localRule = QUOTED_OR_CODE_SPAN.matcher(text).find()
                && LOCAL_REFERENCE.matcher(instruction).find();
        boolean calculation = OPERAND.matcher(instruction).results().limit(2).count() == 2
                && (COMPUTATION.matcher(instruction).find() || localRule);
        if (!calculation && !DRAFT_WITH_CONTEXT.matcher(instruction).find()) return false;
        String request = localRule ? LOCAL_REFERENCE.matcher(instruction).replaceAll(" ") : instruction;
        var intent = QueryIntentSignals.analyze(request);
        return !intent.hasRecencyCue() && !hasPersonalTurnOverride(request)
                && !SearchDecisionService.hasEvidenceCues(request, intent)
                && !request.matches("(?s).*(?:외부|실시간|최신|시세|공식|통계|출처|검색|조회|찾아|검증|확인해|근거).*")
                && QueryRiskClassifier.classify(text, null) != RiskBand.HIGH;
    }

    private static final Pattern EXTRACT_FROM_QUOTE = Pattern.compile(
            "[가-힣 ,]{1,42}(?:것|항목|내용|부분|목록)만\\h*(?:한\\h*줄로\\h*)?(?:적어|뽑아|추려|써)\\h*(?:줘|주세요)[.!?]*");
    private static final Pattern DURATION = Pattern.compile("\\d{1,4}\\h*(?:시간|분|초)(?!의|기)");
    private static final Pattern TOTAL_DURATION = Pattern.compile(
            "(?:총|모두|전부|다\\h*끝날\\h*때까지|합쳐서)\\h*(?:몇\\h*(?:시간|분|초)|얼마나\\h*걸)");
    private static final Pattern WRITE_MESSAGE = Pattern.compile(
            "(?:(?:약속|일정|예약|모임|만남)\\h*(?:확인(?:하는)?|안내|(?:(?:시간|날짜)\\h*)?변경|취소)"
            + "|(?:만나|보)자고\\h*제안하는"
            + "|(?:에게|한테|께)\\h*보낼)\\h*(?:문자|메시지|톡|메일)(?:를|을)?\\h*"
            + "(?:하나만?|한\\h*(?:통|줄|문장)(?:만|으로|로)?)?\\h*(?:써|적어|작성해|만들어)\\h*(?:줘|주세요)"
            + "[.!]?\\h*(?:(?:존댓말|반말)로\\h*)?(?:짧게|간단히|정중하게)?[.!]*$");
    private static final Pattern CREATE_TITLE = Pattern.compile(
            "(?:제목|이름|별명|문구|표어)\\h*(?:을|를)?\\h*(?:(?:한|두|세|네|다섯|\\d{1,2})\\h*(?:개|가지)(?:만)?)?\\h*"
            + "(?:지어|만들어)\\h*(?:줘|주세요)(?:[.,]\\h*(?:각각|한\\h*개당)?\\h*(?:[가-힣0-9]{1,4}\\h*글자\\h*이내로)"
            + "(?:[, ]+[^.?!]{1,28}(?:(?:빼|제외해)\\h*(?:줘|주세요)|빼고|제외하고|없이))?)?[.!]*$");
    private static final String DRAFT_DAY = "(?:오늘|내일|모레|어제|[월화수목금토일]요일)";
    private static final Pattern REPLACE_DRAFT_DAY = Pattern.compile(
            "(?:방금|아까|직전)\\h*(?:쓴|만든|작성한)\\h*(?:카톡|문자|메시지|메일)[,， ]+"
            + DRAFT_DAY + "\\h+대신\\h+" + DRAFT_DAY + "(?:이?라고|으?로)\\h*다시\\h*써\\h*(?:줘|주세요|줄래)[.!?]*$");
    private static final Pattern EDIT_MESSAGE = Pattern.compile(
            "\\d{1,3}\\h*(?:분|시간)\\h*(?:늦추고|미루고|당기고)\\h*(?:사과|양해|감사)(?:\\h*(?:문구|인사))?"
            + "(?:도|를)?\\h*(?:넣어|추가해)(?:\\h*(?:줘|주세요))?[.!]*$"
            + "|(?:[^?;\\r\\n]{1,75}(?:으로|로)\\h*(?:시간|장소|날짜|이름|요일)만\\h*(?:바꿔|수정해)"
            + "|[^?;\\r\\n]{0,46}(?:시간|장소|날짜|이름|요일)만\\h+[^?;.!\\r\\n]{1,32}(?:으로|로)\\h*(?:바꿔|수정해)"
            + "|[^?;\\r\\n]{1,75}(?:다는|라는)\\h*(?:말|내용|문장|표현)(?:도|을|만)?\\h*(?:넣어|추가해))\\h*(?:줘|주세요)[.!]*$");

    private static boolean isMessageEdit(String text) {
        if (text.length() > 120) return false;
        // In this closed substitution both days are draft text, not a request for current facts.
        if (REPLACE_DRAFT_DAY.matcher(text).matches()) return true;
        return EDIT_MESSAGE.matcher(text).matches()
                && !SearchDecisionService.hasEvidenceCues(text, QueryIntentSignals.analyze(text))
                && !DRAFT_LOOKUP.matcher(text).find() && !hasPersonalTurnOverride(text)
                && !text.contains("://") && !SensitiveTopicDetector.isSensitiveText(text)
                && QueryRiskClassifier.classify(text, null) != RiskBand.HIGH;
    }

    // A relative starting point is not a request for a live clock reading.
    private static boolean suppliedDuration(String instruction) {
        var total = TOTAL_DURATION.matcher(instruction);
        if (!total.find()) return false;
        String operands = instruction.substring(0, total.start());
        if (DURATION.matcher(operands).results().limit(2).count() != 2) return false;
        // A new subject after the operands can be a separate question.
        int lastStop = Math.max(operands.lastIndexOf('.'), operands.lastIndexOf('?'));
        if (lastStop >= 0 && !DURATION.matcher(operands.substring(lastStop + 1)).find()
                && !operands.substring(lastStop + 1).strip().matches("(?:지금\\h*부터|그럼|그러면)?")) return false;
        String relative = instruction.replace("지금부터", "").replace("지금 부터", "");
        return !DRAFT_LOOKUP.matcher(relative).find() && !hasPersonalTurnOverride(relative)
                && !SearchDecisionService.hasEvidenceCues(relative, QueryIntentSignals.analyze(relative));
    }

    private static boolean suppliedOperation(String text) {
        if (text.length() > 200 || text.contains("://") || PIISanitizer.containsPrivateData(text)
                || SensitiveTopicDetector.isSensitiveText(text) || isPersonalTurnRisk(text)) return false;
        String instruction = stripQuotedAndCodeSpans(text);
        if (EXPLICIT_SEARCH_REQUIRED.matcher(instruction).find()
                || WEATHER_LOOKUP_REQUEST.matcher(instruction).find()) return false;
        if (suppliedDuration(instruction)) return true;
        var signals = QueryIntentSignals.analyze(instruction);
        if (signals.hasTimeSensitiveFactCue()) return false;
        if ((WRITE_MESSAGE.matcher(instruction).find() || CREATE_TITLE.matcher(instruction).find())
                && !SearchDecisionService.hasEvidenceCues(instruction, signals)
                && !hasPersonalTurnOverride(instruction) && !DRAFT_LOOKUP.matcher(instruction).find()
                && QueryRiskClassifier.classify(text, null) != RiskBand.HIGH) return true;
        var draft = CHANNEL_DRAFT.matcher(instruction);
        if (suppliedReasoning(text, instruction)) return true;
        if (draft.find() && !DRAFT_LOOKUP.matcher(instruction).find()) {
            String tail = instruction.substring(draft.end()).strip();
            return tail.isEmpty() || DRAFT_CONSTRAINT.matcher(tail).matches();
        }
        return !instruction.matches("(?s).*(?:외부|최신|시세|실시간|공식|출처|자료|통계|비교|검증|검색|조회|찾아).*")
                && (SUPPLIED_INGREDIENTS.matcher(instruction).matches() || SUPPLIED_COUNTS.matcher(instruction).matches());
    }

    private static final Pattern BRIEF_COMFORT = Pattern.compile(
            "^[^!?;\\r\\n]{0,135}(?:[.]\\h*|\\h+)(?:(?:짧게|따뜻하게|한마디만|조금만)\\h*)?"
                    + "위로(?:만\\h*)?해\\h*(?:줘|주세요)[.!?~]*$");
    private static final Pattern LENGTH_ONLY_REWRITE = Pattern.compile(
            "^(?:(?:방금|직전)\\h*(?:말|문장|문구|답변|문자)(?:을|를)?\\h*)?"
                    + "(?:(?:(?:좀|조금)\\h*)?(?:더\\h*)?(?:짧게|다정하게|정중하게|자연스럽게|공손하게|편하게)[,，]?\\h*)?"
                    + "(?:딱\\h*)?(?:한|두|세|[1-5])\\h*(?:줄|문장)(?:으)?로\\h*"
                    + "(?:(?:줄여|요약해|바꿔)\\h*(?:줘|주세요)|부탁해(?:요)?)[.!?]*$");
    private static final Pattern LEARNER_EXPLANATION = Pattern.compile(
            "^[가-힣A-Za-z0-9 ]{1,36}\\h+왜\\h+[가-힣A-Za-z0-9 ]{2,46}(?:나요|가요|까요|는지)[?？]?\\h*"
                    + "(?:초등학생|어린이|초보자)(?:도|가)\\h*(?:알|이해할)\\h*수\\h*있게\\h*설명해\\h*(?:줘|주세요)[.!?]*$");
    private static final Pattern EMPATHY_ONLY = Pattern.compile(
            "(?iu)^[^!?\\r\\n]{0,140}?(?:해결책|조언|방법)(?:은|는)?\\h*(?:말고|됐고)[,，]?\\h*(?:(?:그냥|친구처럼)\\h*)?"
                    + "(?:(?:한마디|위로)만|(?:내\\h*편\\h*같은|다정한|따뜻한|위로가\\h*되는)\\h*말\\h*"
                    + "(?:(?:한두|한|두|세)\\h*(?:문장|줄))?만)\\h*해\\h*(?:줘|주세요)[.!?~。！？]*$");

    // The date in a supplied message describes the sender's plans, not a request for current facts.
    private static final Pattern SUPPLIED_DRAFT = Pattern.compile(
            "(?u)^" + LEADING_CONTEXT_LABEL + "(?:(?:그건\\h*)?됐고[,，]\\h*"
                    + "|방금\\h*(?:건|거는|것은)\\h*됐어[.!。]\\h*)?"
            + "(?:[^.!?,;\\r\\n]{1,100}(?:에게|한테|께)\\h*"
            + "(?:[^.!?,;\\r\\n]{0,90}?(?:메시지|문자|톡|메일|문안)(?:을|를)?"
            + "(?:\\h*(?:한|두|세|[1-5])\\h*(?:문장|줄)(?:으로|로|만))?"
            + "|[^.!?,;\\r\\n]{1,90}?(?:한|두|세|[1-5])\\h*(?:문장|줄)(?:으로|로|만)?)"
            + "|[^!?\\r\\n]{0,75}(?:면접관|지원자)[^!?\\r\\n]{0,50}[‘“\"「][^’”\"」\\r\\n]{2,160}[’”\"」]"
            + "[^!?\\r\\n]{0,70}(?:후속|추가)\\s*질문[^!?\\r\\n]{0,70})"
            + "\\s*(?:써|작성해|만들어)\\s*(?:줘|주세요)[.!?]*$");
    private static final Pattern SUPPLIED_NOTICE = Pattern.compile(
            "^[^!?;\\r\\n]{1,90}(?:(?:다고|다는|라고|라는)\\h*(?:안내\\h*)?"
                    + "|[.]\\h*(?:(?:한|두|세|[1-5])\\h*(?:줄|문장)짜리\\h*)?(?:안내|초대|공지)\\h*)"
                    + "(?:메시지|문자|톡|메일|문안)(?:을|를)?\\h*(?:적어|써|작성해|만들어)\\h*(?:줘|주세요)[.!?]*$");
    // A supplied proposition and a requested output style play different roles.
    // Normalize only the style field between them; keep the full text for lookup and risk checks.
    private static final Pattern NOTICE_STYLE = Pattern.compile(
            "(?<=(?:다고|다는|라고|라는))\\h*(?:(?:[가-힣]{1,8}(?:한|운|은|게)|[1-9한두세]\\h*(?:줄|문장)짜리)\\h+){1,2}"
                    + "(?=(?:안내|공지|초대)?\\h*(?:메시지|문자|톡|메일|문안))");
    private static final Pattern REPLACEMENT_VALUE = Pattern.compile(
            "^(?:(?:아|아니|아니야|그럼)[,，\\h]+)?(?:[월화수목금토일]요일\\h*)?(?:오전|오후)?\\h*"
                    + "\\d{1,2}(?:시(?:\\h*\\d{1,2}분)?|분|일|명|개|장|줄|문장)(?:으)?로\\h*"
                    + "(?:바꿔|고쳐|수정해|줄여)(?:\\h*(?:줘|주세요))?[.!?~]*$");

    private static boolean suppliedNotice(String text) {
        if (SUPPLIED_NOTICE.matcher(text).matches()) return true;
        if (text.length() > 160 || hasPersonalTurnOverride(text)) return false;
        String task = NOTICE_STYLE.matcher(text).replaceFirst(" ");
        return !task.equals(text) && SUPPLIED_NOTICE.matcher(task.replaceFirst(
                "(?<=(?:다고|다는|라고|라는))\\h*(?:공지|초대)\\h*", " 안내 ")).matches();
    }

    private static final Pattern DRAFT_LOOKUP = Pattern.compile(
            "검색|조회|조사|찾아|공식|예보|최신|실시간|인용|검증|팩트\\s*체크|확인(?:해|하[고여]|해서)"
            + "|(?:알려|말해|설명해)\\h*(?:줘|주세요|주고)");
    private static final Pattern STYLE_ONLY_FOLLOW_UP = Pattern.compile(
            "^" + LEADING_CONTEXT_LABEL
            + "(?:(?:아|아니|잠깐)[,，\\h]+\\d{1,4}\\h*(?:초|분|시간|일)"
            + "(?:(?:이야|이에요|입니다)[.!。]|(?:으)?로\\h*(?:고치고|바꾸고)[,，]?)\\h*)?"
            + "(?:(?:방금|직전|그|앞의)\\h*(?:말|문구|문장|답변|문자)(?:를|을)?\\h*)?"
            + "(?:(?:(?:한|두|세|[1-5])\\h*(?:줄|문장)(?:으)?로\\h*)?(?:(?:좀|조금)\\h*)?더\\h*(?:짧게|편하게|자연스럽게|정중하게|공손하게|간단하게|부드럽게|다정하게)"
            + "|(?:(?:한|두|세|[1-5])\\h*(?:줄|문장)\\h*)?(?:존댓말|반말)로)"
            + "(?:\\h*(?:줄여|고쳐|써|해|바꿔)\\h*(?:줘|주세요))?[.!?。！？]*$");

    private static final Pattern EVERYDAY_TASK = Pattern.compile(
            "^(?:[가-힣 ]{2,26}\\h*\\d{1,2}\\h*인분\\h*(?:만드는\\h*법|조리법|레시피)(?:을|를)?\\h*알려"
                    + "|[가-힣]{2,10}\\h*(?:(?:하나|둘|한|두|세|\\d{1,2})(?:\\h*개)?만\\h*쓰고|없이)\\h*"
                    + "(?:맵|짜|달|싱겁|느끼하)지\\h*않게\\h*바꿔"
                    + "|(?:[가-힣 ]{1,30}\\h+)?(?:집|실내)에서\\h*(?:돈\\h*안\\h*들이고\\h*)?"
                    + "할\\h*(?:일|활동)\\h*(?:한|두|세|네|다섯|[1-9])\\h*가지\\h*추천해)\\h*(?:줘|주세요)[.!?]*$");

    private static final Pattern CONVERSATION_ONLY = Pattern.compile(
            "(?iu)^(?:[^.!?\\n]{1,50}(?:보내고|전하고)\\s*싶(?:어|어요)[. ]+\\s*(?:한\\s*)?문장만\\s*써\\s*(?:줘|주세요)"
            + "|[^!?\\n]{0,65}\\d+\\s*시[^!?\\n]{0,55}\\d+\\s*분[^!?\\n]{0,50}몇\\s*시에\\s*(?:끝나|마쳐|끝나요|끝날까)"
            + "|(?:끝나는|시작하는|도착)\\s*(?:시각|시간)만\\s*(?:24시간제로\\s*)?HH:mm\\s*형식으로\\s*써\\s*(?:줘|주세요)"
            + "|[^.!?\\n]{0,55}(?:왜\\s*필요한지|원리(?:를|와))\\s*(?:쉬운|일상적인)\\s*예로\\s*"
            + "(?:한|두|세)\\s*문장만\\s*설명해\\s*(?:줘|주세요)"
            + "|[^.!?\\n]{0,40}(?:방금|직전)\\s*예(?:시)?로\\s*(?:하나|한\\s*가지)만\\s*들어\\s*(?:줘|주세요))[.!?~]*$");

    // --- 5. Multi-Turn Coreference / Correction / Formatting Follow-Up ---
    private static final Pattern SESSION_LOCAL_REPAIR_OR_FOLLOWUP = Pattern.compile(
            "(?iu)^(?:(?:아까|방금|직전(?:에)?|위에서|앞에서)\\s*(?:말한|설명한|정리한|답한|알려준|보여준)\\s*"
                    + "(?:내용|것|거|답변|부분|항목|방법|표|목록)(?:에서|을|를|은|는)?\\s*.*|"
                    + "(?:첫|두|세|네|\\d+)\\s*번째\\s*(?:방법|항목|이유|장점|단점|단계|대안|선택지)(?:은|는|이|가|만|도)?\\s*"
                    + "(?:뭐야|뭔데|어떻게|왜|더\\s*자세히|설명해|알려줘|\\?+).*|"
                    + "같은\\s*(?:내용|문장|표현)(?:인데|을|으로)?\\s*[^.!?\\r\\n]{0,35}(?:존댓말|반말)로\\s*"
                    + "(?:바꿔|고쳐)\\s*(?:줘|주세요)[.!?]*|"
                    + "(?:그거|그\\h*얘기|그\\h*이야기)\\h*이어서\\h*(?:가볍게\\h*)?"
                    + "한\\h*마디만(?:\\h*해\\h*(?:줘|주세요))?[.!?。！？]*|"
                    + "아니[,\\s]*(?:내가\\s*말한\\s*건|그게\\s*아니라|그\\s*뜻이\\s*아니라).*)");

    // --- 6. Internal Homepage / AbandonWareAi Architecture vs. General Concept ---
    private static final Pattern INTERNAL_HOMEPAGE_SCOPE = Pattern.compile(
            "(?iu)(?:이\\s*(?:홈페이지|사이트|서비스|웹앱|챗봇|시스템|프로젝트)|여기\\s*(?:홈페이지|사이트|챗봇)|"
                    + "AbandonWareAi|어밴던웨어\\s*AI)");
    private static final Pattern INTERNAL_RELATION_OR_GRAPH_CUE = Pattern.compile(
            "(?iu)(?:GraphRAG|그래프\\s*래그|지식\\s*그래프|관계\\s*탐색|멀티홉|파이프라인|라우팅|아키텍처|연결|작동|동작|"
                    + "실행\\s*트레이스|근거\\s*계보|근거\\s*검증|공유하는지|내부\\s*기준)");
    private static final Pattern MULTI_HOP_CHAIN_STRUCTURE = Pattern.compile(
            "(?iu)(?:공급망\\s*의존|밸류체인\\s*의존|의존\\s*(?:관계|구조).*(?:단계별|연결|분석|추적)|"
                    + "인과\\s*관계(?:를)?\\s*(?:추적|분석|연결))");

    // --- 7. Conditional Search & Prohibitions ---
    private static final Pattern CONDITIONAL_SEARCH_CUE = Pattern.compile(
            "(?iu)(?:(?:잘\\s*모르겠으면|확실하지\\s*않으면|근거(?:가)?\\s*부족하면)\\s*"
                    + "(?:그때만\\s*|필요할\\s*때만\\s*|모르면\\s*)?(?:찾아|검색|확인)\\s*(?:해\\s*)?(?:봐|줘|보|해)?|"
                    + "if\\s+you(?:'re|\\s+are)\\s+not\\s+sure[,\\s]+(?:search|look\\s+it\\s+up))");
    private static final Pattern EXPLICIT_SEARCH_OPTIONAL = Pattern.compile(
            "(?iu)(?:웹\\s*|외부\\s*)?검색(?:은|이)?\\s*선택(?:이(?:야|에요)|입니다|[.,!\\s]|$)");
    private static final Pattern EXPLICIT_SEARCH_UNNEEDED_DISCLAIMER = Pattern.compile(
            "(?iu)(?:외부\\s*검색이\\s*(?:꼭\\s*)?필요한\\s*(?:주제|질문)(?:는|은)\\s*아니(?:야|에요)|"
                    + "(?:외부\\s*)?검색(?:은|이|도|을)?\\s*필요(?:는|가)?\\s*없(?:어|어요|습니다))");
    // Input restrictions are independent of the subsequent analysis or requested output format.
    private static final Pattern SUPPLIED_EVIDENCE_ONLY = Pattern.compile(
            "(?:^|[.!?。！？;\\r\\n]\\h*)(?:이|위|앞의|주어진|제공한|제시한|다음|두|세|네)\\h+"
                    + "(?:표|수치|자료|데이터|기록|값|문서)만\\h*(?:써|쓰고|사용해|참고해|활용해|근거로\\h*해)"
                    + "(?:\\h*(?:줘|주세요))?(?=[.!?。！？;\\r\\n]|$)");
    private static final Pattern EXPLICIT_SEARCH_PROHIBITION = Pattern.compile(
            "(?iu)(?:(?:외부\\s*|웹\\s*|인터넷(?:에서)?\\s*|추가\\s*)?(?:검색|조회|탐색|브라우징)(?:은|는|을|를|도|이)?\\s*"
                    + "(?:절대\\s*|전혀\\s*|일절\\s*)?(?:(?:하)?(?:지|진)\\s*(?:말고|마(?:요|세요)?|않고)|없이|금지)|"
                    + "(?:외부\\s*|웹\\s*|인터넷(?:에서)?\\s*)(?:찾아보|찾아)(?:지|진)\\s*(?:말고|마(?:요|세요)?|않고)|"
                    + "(?:do\\s+not|don['’]t|without)\\s+(?:brows(?:e|ing)|(?:web\\s+)?search(?:ing)?))");
    private static final Pattern KOREAN_SEARCH_PROHIBITION = Pattern.compile(
            "(?:^|\\s)검색(?:해서|하여)[^.!?\\n]*하지\\s*(?:마|말)");
    private static final Pattern SESSION_WEB_PROHIBITION = Pattern.compile(
            "(?iu)\\b(?:do not|don['’]t|without|never)\\s+(?!(?:need|have)\\s+to\\b)(?:\\p{L}+\\s+){0,2}"
                    + "(?:search(?:ing)?|brows(?:e|ing)|look(?:ing)? up|us(?:e|ing) (?:the )?(?:web|internet))\\b"
                    + "|(?:웹|인터넷)\\h*없이|(?:검색|찾기|(?:웹|외부|인터넷)\\s*조회)(?:은|는|을|를)?\\s*(?:하지\\s*(?:마|말)|없이)");
    private static final String ENGLISH_WEB_LOOKUP =
            "(?:(?:web\\h+|online\\h+|external\\h+)?(?:search(?:ing)?|brows(?:e|ing)|lookup)"
                    + "|look(?:ing)?\\h+(?:(?:it|that)\\h+)?up|us(?:e|ing)\\h+(?:the\\h+)?(?:web|internet))";
    private static final Pattern SOFT_SEARCH_OPT_OUT = Pattern.compile(
            "(?iu)(?:^|[.!?。！？;\\r\\n]\\h*)(?:"
                    + "(?:(?:there(?:'s|\\h+is)\\h+)?no\\h+need\\h+to|(?:you\\h+)?(?:do\\h+not|don['’]t)\\h+need\\h+to"
                    + "|(?:please\\h+|you\\h+(?:can|may)\\h+)?(?:skip|omit|forgo)(?:\\h+the)?)\\h+" + ENGLISH_WEB_LOOKUP
                    + "(?:\\h+(?:the\\h+web|online|again))?"
                    + "|(?:(?:웹|인터넷|외부|온라인|추가)\\h*)?(?:자료\\h*)?(?:검색|조회|탐색|브라우징)(?:은|는|이|가|을|를|도)?\\h*"
                    + "(?:(?:하지\\h*않아도|안\\h*해도)\\h*(?:돼(?:요)?|됩니다|괜찮(?:아(?:요)?|습니다))"
                    + "|(?:할\\h*)?필요(?:는|가)?\\h*없(?:어(?:요)?|습니다)"
                    + "|건너뛰(?:어(?:\\h*(?:줘|주세요|주십시오))?|세요|고)"
                    + "|(?:생략|제외)(?:해(?:\\h*(?:줘|주세요|주십시오))?|하세요|하(?:고|여))))"
                    + "(?=\\h*(?:[.!?,;。！？]|$))");
    private static final Pattern ATTACHMENT_ONLY_EVIDENCE_SCOPE = Pattern.compile(
            "(?iu)^" + LEADING_CONTEXT_LABEL
                    + "(?:방금\\h+)?(?:첨부(?:\\h*(?:자료|파일|문서|내용))?"
                    + "|(?:올린|붙인|첨부한|첨부된|제공한|보낸)\\h*(?:(?:한|두|세|네|[1-9])\\h*)?"
                    + "(?:자료|파일|문서|안내문|공지문|문장|텍스트|표|이미지|내용))\\h*만\\h*"
                    + "(?:보고|써서|사용(?:해(?:서)?|하여)|참고(?:해(?:서)?|하여)|근거로|바탕으로|기준으로)"
                    + "(?=\\s|[,.!?。！？]|$)");
    private static final Pattern ATTACHMENT_ADDITIONAL_SOURCE_COMMAND = Pattern.compile(
            "(?iu)(?:공식\\h*(?:문서|자료|사이트|페이지|홈페이지|발표)|온라인|인터넷|외부)"
                    + "[^.!?\\r\\n]{0,28}(?:찾아|검색해|조회해|확인해|인용해)");
    private static final Pattern EXPLICIT_SEARCH_REQUIRED = Pattern.compile(
            "(?iu)(?:(?:웹\\s*|외부\\s*)?검색(?:은|이)?\\s*필수|반드시\\s*(?:웹\\s*|외부\\s*)?검색|"
                    + "검색해서|검색해\\s*보|찾아서|찾아봐|찾아보|웹에서\\s*(?:확인|찾아)|"
                    + "최신\\s*(?:뉴스|연구|논문|동향|가격|버전|릴리스|벤치마크|순위|자료|정보|사례|데이터|근거|소식)|"
                    + "공식\\s*(?:문서|발표|사이트|페이지|웹사이트|홈페이지).*(?:확인|인용|기반|찾아)|"
                    + "기상청에서\\s*확인|"
                    + "요즘\\s+[A-Za-z가-힣0-9_+.-]{2,}\\s*(?:성능|동향|추세|트렌드|평가|반응|가격|점유율))");

    // --- 8. Right-Most Inline Self-Repair for Verbosity & Format ---
    private static final Pattern BRIEF_TOKEN = Pattern.compile(
            "(?iu)(?:짧게|짧은\\s*(?:글|줄글|문단|답변|요약|설명|불릿)|간단히|간결하게|핵심만|요약해(?:서|\\s*줘|\\s*주세요)?|"
                    + "(?:한|두|세|[1-5])\\s*(?:문장|줄)(?:로|만|이내로)?|"
                    + "(?:한|두|세|[1-5])\\s*(?:문단|단계)(?:으로|로)?\\s*(?:간단히|요약|알려|설명|말해|풀어))");
    private static final Pattern DETAILED_TOKEN = Pattern.compile(
            "(?iu)(?:자세히|자세하게|상세히|상세하게|깊게|심층적으로|길게|구체적으로|가능한\\s*모든\\s*방법)");
    private static final Pattern ESSENTIAL_COVERAGE_TOKEN = Pattern.compile(
            "(?iu)(?:중요한\\s*(?:건|것|내용|핵심)(?:은|도)?\\s*(?:빼먹지|빠뜨리지|다\\s*포함|모두)|"
                    + "핵심\\s*근거(?:는|도)?\\s*빠짐없이|빠짐없이\\s*비교)");
    private static final Pattern TABLE_TOKEN = Pattern.compile(
            "(?iu)(?:비교표로|표로|테이블로|표\\s*형식으로|\\bmarkdown\\s+table\\b|\\bin\\s+a\\s+table\\b)");
    private static final Pattern PROSE_TOKEN = Pattern.compile(
            "(?iu)(?:줄글로|산문으로|문단으로|표\\s*없이\\s*글로)");
    private static final Pattern STEPS_TOKEN = Pattern.compile(
            "(?iu)(?:번호\\s*매겨서|단계별로|순서대로\\s*\\d*|1\\.|체크리스트로)");
    private static final Pattern BULLETS_TOKEN = Pattern.compile(
            "(?iu)(?:불릿으로|글머리\\s*기호로|목록으로|리스트로)");
    private static final Pattern JSON_TOKEN = Pattern.compile(
            "(?iu)(?:JSON\\s*(?:형식|포맷|객체|형태|구조)?(?:으로|로)|\\bas\\s+json\\b)");
    private static final Pattern REPAIR_PIVOT = Pattern.compile(
            "(?iu)(?:아니(?:야|요)?\\s*(?:다시\\s*)?|말고\\s*(?:그냥\\s*|다시\\s*)?|그것보단\\s*|취소하고\\s*)");

    private static final Pattern MULTI_INTENT_CONNECTOR = Pattern.compile(
            "(?iu)(?:그리고\\s+.{4,}(?:알려|설명|비교|정리|추천|분석|작성)|"
                    + "또한\\s+.{4,}(?:알려|설명|비교|정리)|"
                    + "아울러\\s+.{4,}|"
                    + "(?:말해|설명해|비교해)\\s*주는데\\s+.{4,}(?:찾아|검색|확인|비교|정리)|"
                    + "[?？]\\s*[^?？]{1,80}[?？])");
    private static final Pattern AMBIGUOUS_UNDERSPECIFIED = Pattern.compile(
            "(?iu)^(?:그거\\s*좀\\s*어떻게\\s*해\\s*봐|알아서\\s*좋은\\s*걸로\\s*해\\s*줘|이거\\s*왜\\s*안\\s*돼\\??)\\s*$");

    /**
     * Classifies raw session/log payloads into the 10 §7.1 record categories so
     * CLI-injected wrappers and developer directives never pollute visitor routing.
     */
    public static RecordCategory classifyRecordCategory(String rawPayload, boolean duplicateRolloutEcho) {
        if (duplicateRolloutEcho) {
            return RecordCategory.DUPLICATE_ROLLOUT_ECHO;
        }
        if (rawPayload == null || rawPayload.isBlank()) {
            return RecordCategory.HUMAN_CASUAL_CHAT;
        }
        String trimmed = rawPayload.strip();
        if (ROLLOUT_ECHO_MARKER.matcher(trimmed).find()) {
            return RecordCategory.DUPLICATE_ROLLOUT_ECHO;
        }
        if (INTERNAL_HEARTBEAT.matcher(trimmed).find()) {
            return RecordCategory.INTERNAL_HEARTBEAT_PROBE;
        }
        if (CLI_INJECTED_BLOCK.matcher(trimmed).find()) {
            return RecordCategory.CLI_SYSTEM_INJECTED;
        }
        if (TOOL_OUTPUT_PAYLOAD.matcher(trimmed).find()) {
            return RecordCategory.TOOL_OUTPUT_PAYLOAD;
        }
        if (BENCHMARK_SYNTHETIC.matcher(trimmed).find()) {
            return RecordCategory.BENCHMARK_SYNTHETIC;
        }
        if (INTER_AGENT_DELEGATION.matcher(trimmed).find()) {
            return RecordCategory.INTER_AGENT_DELEGATION;
        }
        if (SESSION_CONTINUATION.matcher(trimmed).matches()) {
            return RecordCategory.SESSION_CONTINUATION;
        }
        if (EXPLICIT_SOURCE_MUTATION.matcher(trimmed).find() && !EXPLICIT_NO_SOURCE_MUTATION.matcher(trimmed).find()) {
            return RecordCategory.HUMAN_DEV_DIRECTIVE;
        }
        String normalized = normalizePhoneticAsr(trimmed);
        if (isPersonalExperientialTurn(normalized)
                || NoEvidenceChatFallback.isCasualGreetingOnly(normalized)
                || ASSISTANT_IDENTITY_OR_CAPABILITY.matcher(normalized).matches()
                || CASUAL_COMPANIONSHIP_OR_STORY.matcher(normalized).matches()) {
            return RecordCategory.HUMAN_CASUAL_CHAT;
        }
        return RecordCategory.HUMAN_TECH_CONCEPT;
    }

    /**
     * Applies bounded Korean ASR/phonetic repair only outside quoted/code/URL/path protected spans.
     */
    public static String normalizePhoneticAsr(String query) {
        if (query == null || query.isBlank()) {
            return query == null ? "" : query;
        }
        KoreanQueryNormalizer.NormalizedQuery norm = KoreanQueryNormalizer.normalize(query);
        String working = query;
        Map<String, String> protectedSpans = norm.protectedSpans();
        int idx = 0;
        List<Map.Entry<String, String>> masks = new ArrayList<>();
        for (String span : protectedSpans.values()) {
            if (span != null && !span.isEmpty()) {
                String lowerSpan = span.toLowerCase(Locale.ROOT);
                if ("\"'“‘「『`~".indexOf(span.charAt(0)) >= 0
                        || lowerSpan.startsWith("http://") || lowerSpan.startsWith("https://")) {
                    String token = "__ASR_MASK_" + (idx++) + "__";
                    working = working.replace(span, token);
                    masks.add(Map.entry(token, span));
                }
            }
        }
        Matcher urlPathMatcher = PROTECTED_URL_OR_PATH.matcher(working);
        StringBuilder sb = new StringBuilder();
        while (urlPathMatcher.find()) {
            String span = urlPathMatcher.group();
            String token = "__ASR_MASK_" + (idx++) + "__";
            masks.add(Map.entry(token, span));
            urlPathMatcher.appendReplacement(sb, Matcher.quoteReplacement(token));
        }
        urlPathMatcher.appendTail(sb);
        working = sb.toString();
        for (var rule : PHONETIC_ASR_RULES) {
            working = rule.getKey().matcher(working).replaceAll(rule.getValue());
        }
        for (var mask : masks) {
            working = working.replace(mask.getKey(), mask.getValue());
        }
        return working;
    }

    public static boolean isPersonalExperientialTurn(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String normalized = normalizePhoneticAsr(query.strip());
        return isPersonalConversation(normalized) && !hasPersonalTurnOverride(normalized);
    }

    private static boolean isPersonalConversation(String normalized) {
        if (PERSONAL_EXPERIENTIAL_STATE.matcher(normalized).find()) return true;
        if (normalized.length() > 120) return false;
        if (PERSONAL_CHECK_IN.matcher(normalized).matches() || PERSONAL_ROUTINE.matcher(normalized).matches()) return true;
        // Only a reciprocal question may accompany a preference. Keep any other clause
        // available for factual routing and retain the caller's whole-turn overrides.
        String[] parts = MIXED_REQUEST_CLAUSE_SEPARATOR.split(normalized);
        if (parts.length == 0 || parts.length > 2) return false;
        String first = parts[0].strip();
        if (parts.length == 1 && RECIPROCAL_PREFERENCE.matcher(first).matches()) return true;
        if (!PERSONAL_PREFERENCE.matcher(first).matches() && !PERSONAL_ACTIVITY.matcher(first).matches()) {
            return false;
        }
        if (parts.length == 1) return true;
        String followUp = parts[1].strip();
        return RECIPROCAL_FOLLOW_UP.matcher(followUp).matches()
                || RECIPROCAL_PREFERENCE.matcher(followUp).matches();
    }

    public static boolean isSelfContainedVisitorTurn(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String normalized = normalizePhoneticAsr(query.strip());
        var transform = transformScope(normalized);
        if (transform != null) return transform.standalone();
        if (isLocalOperation(normalized) || REPLACEMENT_VALUE.matcher(normalized).matches()
                || suppliedOperation(normalized) || isMessageEdit(normalized)) return true;
        if (SELF_CONTAINED_NATURAL_TRANSLATION.matcher(normalized).matches()
                && !hasPersonalTurnOverride(stripQuotedAndCodeSpans(normalized))) {
            return true;
        }
        if ((SUPPLIED_DRAFT.matcher(normalized).matches()
                || (suppliedNotice(normalized) && !hasPersonalTurnOverride(normalized)))
                && !DRAFT_LOOKUP.matcher(normalized).find()
                && !WEATHER_LOOKUP_REQUEST.matcher(normalized).find()
                && !PIISanitizer.containsPrivateData(normalized)
                && !SensitiveTopicDetector.isSensitiveText(normalized)
                && !isPersonalTurnRisk(normalized)) {
            return true;
        }
        if (hasPersonalTurnOverride(normalized)) {
            return false;
        }
        return isPersonalConversation(normalized)
                || ASSISTANT_IDENTITY_OR_CAPABILITY.matcher(normalized).matches()
                || CASUAL_COMPANIONSHIP_OR_STORY.matcher(normalized).matches()
                || DIRECT_COMPANION_REQUEST.matcher(normalized).matches()
                || STYLE_ONLY_FOLLOW_UP.matcher(normalized).matches()
                || LENGTH_ONLY_REWRITE.matcher(normalized).matches()
                || (BRIEF_COMFORT.matcher(normalized).matches() && !DRAFT_LOOKUP.matcher(normalized).find()
                        && !SensitiveTopicDetector.isSensitiveText(normalized)
                        && QueryRiskClassifier.classify(normalized, null) != RiskBand.HIGH)
                || ((EVERYDAY_TASK.matcher(normalized).matches() || LEARNER_EXPLANATION.matcher(normalized).matches())
                        && !DRAFT_LOOKUP.matcher(normalized.replaceFirst("(?:알려|설명해)\\h*(?:줘|주세요)[.!?]*$", "")).find()
                        && !QueryIntentSignals.analyze(normalized).hasRecencyCue()
                        && !SensitiveTopicDetector.isSensitiveText(normalized)
                        && QueryRiskClassifier.classify(normalized, null) != RiskBand.HIGH)
                || isGeneralCausalExplanation(normalized)
                || EMPATHY_ONLY.matcher(normalized).matches();
    }

    static boolean isExplanatoryTurn(String text) {
        return (LEARNER_EXPLANATION.matcher(text).matches() || isGeneralCausalExplanation(text))
                && isSelfContainedVisitorTurn(text);
    }

    private static boolean isGeneralCausalExplanation(String normalized) {
        if (!GENERAL_CAUSAL_EXPLANATION.matcher(normalized).matches()) {
            return false;
        }
        var signals = QueryIntentSignals.analyze(normalized);
        return !signals.hasRecencyCue() && !signals.hasTimeSensitiveFactCue()
                && !signals.hasPriorEntityAttributeCue() && !signals.hasSpecialInput()
                && !signals.hasMultiHopRelationCue() && !signals.hypotheticalOrQuoted()
                && !isInternalHomepageArchitectureQuery(normalized)
                && QueryRiskClassifier.classify(normalized, null) != RiskBand.HIGH;
    }

    static boolean isCrossAccountPrivateChatRequest(String query) {
        return query != null && CROSS_ACCOUNT_PRIVATE_CHAT_REQUEST.matcher(query.strip()).matches();
    }

    private static boolean isEmpathyRequest(String normalized) {
        return EMPATHY_ONLY.matcher(normalized).matches() && !hasPersonalTurnOverride(normalized);
    }

    private static boolean hasPersonalTurnOverride(String normalized) {
        String withoutPersonalEvent = PERSONAL_PRESENTATION_CONTEXT.matcher(normalized).replaceAll(" ");
        String instruction = QUOTED_OR_CODE_SPAN.matcher(normalized).replaceAll(" ");
        return EXTERNAL_FACT_OVERRIDE_IN_PERSONAL.matcher(withoutPersonalEvent).find()
                || SearchDecisionService.hasFactVerificationIntent(instruction)
                || SearchDecisionService.hasExplicitWebLookupIntent(instruction)
                || EXPLICIT_SEARCH_REQUIRED.matcher(normalized).find()
                || WEATHER_LOOKUP_REQUEST.matcher(normalized).find()
                || isPersonalTurnRisk(normalized);
    }

    private static boolean isPersonalTurnRisk(String normalized) {
        return DIAGNOSIS_DECISION.matcher(normalized).find()
                || QueryRiskClassifier.hasMedicalDiagnosis(normalized)
                || QueryRiskClassifier.isPersonalActionRequest(normalized);
    }

    /**
     * Returns provider-only search terms for a standalone weather request paired with a personal
     * statement, or null when it cannot be isolated. Callers retain the original for answering.
     */
    public static String mixedWeatherRetrievalQuery(String query) {
        MixedWeatherRequest request = parseMixedWeatherRequest(query);
        return request == null ? null : request.weatherTerms();
    }

    /** Returns only the personal clauses of a guarded mixed weather request, or null. */
    public static String mixedWeatherPersonalClause(String query) {
        MixedWeatherRequest request = parseMixedWeatherRequest(query);
        return request == null ? null : request.personalClause();
    }

    private record MixedWeatherRequest(String weatherTerms, String personalClause) {}

    private static MixedWeatherRequest parseMixedWeatherRequest(String query) {
        if (query == null || query.isBlank() || PIISanitizer.containsPrivateData(query)
                || SensitiveTopicDetector.isSensitiveText(query)
                || isPersonalTurnRisk(query)
                || hasExplicitWebSearchProhibition(query)
                || QUOTED_OR_CODE_SPAN.matcher(query).find()) {
            return null;
        }
        List<String> personalClauses = new ArrayList<>();
        String weatherTerms = null;
        for (String part : MIXED_REQUEST_CLAUSE_SEPARATOR.split(query)) {
            String clause = part.strip();
            if (clause.isEmpty()) {
                continue;
            }
            if ((PERSONAL_EXPERIENTIAL_STATE.matcher(clause).find()
                    || DIRECT_COMPANION_REQUEST.matcher(clause).matches()) && !hasPersonalTurnOverride(clause)) {
                personalClauses.add(clause.replaceFirst("^" + LEADING_CONTEXT_LABEL, ""));
                continue;
            }
            Matcher lookup = WEATHER_LOOKUP_REQUEST.matcher(clause);
            if (weatherTerms != null || !lookup.matches()) {
                return null;
            }
            weatherTerms = lookup.group("terms").strip();
            if (PERSONAL_EXPERIENTIAL_STATE.matcher(weatherTerms).find()) {
                return null;
            }
        }
        if (weatherTerms == null || personalClauses.isEmpty()) {
            return null;
        }
        return new MixedWeatherRequest(weatherTerms, String.join(". ", personalClauses));
    }

    private static final Pattern PRIOR_PUBLIC_SOURCES = Pattern.compile(
            "^(?:그럼\\s*)?(?:방금|직전|바로\\s*전|앞선|이전)\\s*(?:답변|답)(?:에서|에|의)?\\s*"
            + "(?:실제로\\s*)?(?:(?:어떤|무슨|어느)\\s*)?(?:(?:참고|사용|인용)한\\s*|쓴\\s*)?"
            + "(?:자료|출처|근거)(?:를|을|만|는|가|은)?\\s*(?:(?:썼|사용했|참고했|인용했)(?:나요|어|어요|습니까)|뭐(?:야|예요|였어))?"
            + "[?.!\\s]*(?:확인할\\s*수\\s*있는\\s*것만\\s*)?(?:(?:알려|보여|말해)\\s*(?:줘|주세요))?[?.!]*$");

    public static boolean asksForPreviousAnswerSources(String query) {
        return query != null && query.length() <= 150 && PRIOR_PUBLIC_SOURCES.matcher(query.strip()).matches();
    }

    public static boolean isSessionLocalFollowUpOrRepair(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String normalized = normalizePhoneticAsr(query.strip());
        if (EXPLICIT_SEARCH_REQUIRED.matcher(normalized).find()
                || EXTERNAL_FACT_OVERRIDE_IN_PERSONAL.matcher(normalized).find()) {
            return false;
        }
        if (FollowUpTopicCarryoverHelper.startsNewTopic(normalized)) {
            String afterReset = normalized.replaceFirst(
                    "(?iu)^(?:됐고[,\\s]*|그건\\s*됐고[,\\s]*|그건\\s*그렇고[,\\s]*)?"
                            + "(?:다른\\s*(?:이야기|얘기|주제)(?:로)?\\s*(?:하자|해\\s*보자|바꾸자)?[.,!\\s]*)", "").strip();
            return afterReset.isEmpty() || isSelfContainedVisitorTurn(afterReset);
        }
        // A change to a quantity can depend on operands supplied in the preceding turn.
        if (normalized.length() <= 120 && (normalized.contains("그대로")
                || (normalized.matches("(?s).*(?:앞에서|아까|앞서|이전|방금|위에서).*")
                    && normalized.matches("(?s).*(?:줄|늘|빼|더|덜|바[꿔꾸]|변경|추가|취소|제외|대신).*")))
                && normalized.matches("(?s).*(?:단가|예산|수량|인원|개수|금액|합계|총액|정한\\h*값).*")
                && COMPUTATION.matcher(normalized).find() && !hasPersonalTurnOverride(normalized)
                && !SearchDecisionService.hasEvidenceCues(normalized, QueryIntentSignals.analyze(normalized))) {
            return true;
        }
        return FollowUpTopicCarryoverHelper.isAnswerCondensation(normalized)
                || LENGTH_ONLY_REWRITE.matcher(normalized).matches() || isMessageEdit(normalized)
                || RECIPROCAL_FOLLOW_UP.matcher(normalized).matches()
                || REPLACEMENT_VALUE.matcher(normalized).matches()
                || STYLE_ONLY_FOLLOW_UP.matcher(normalized).matches()
                || SearchDecisionService.isFollowUpArithmeticTask(normalized, null)
                || SESSION_LOCAL_REPAIR_OR_FOLLOWUP.matcher(normalized).matches()
                || CONVERSATION_ONLY.matcher(normalized).matches();
    }

    public static boolean isInternalHomepageArchitectureQuery(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String normalized = normalizePhoneticAsr(query.strip());
        if (MULTI_HOP_CHAIN_STRUCTURE.matcher(normalized).find()) {
            return true;
        }
        return INTERNAL_HOMEPAGE_SCOPE.matcher(normalized).find()
                && (INTERNAL_RELATION_OR_GRAPH_CUE.matcher(normalized).find()
                        || normalized.contains("차이") || normalized.contains("구조") || normalized.contains("기능"));
    }

    /** Strips quoted meta-mentions and code spans so quoted tokens never leak into format/verbosity directives. */
    public static String stripQuotedAndCodeSpans(String query) {
        if (query == null || query.isEmpty()) {
            return "";
        }
        return QUOTED_OR_CODE_SPAN.matcher(query).replaceAll(" ").strip();
    }

    public static boolean hasExplicitWebSearchProhibition(String query) {
        return instructionProhibitsWeb(routingInstruction(query));
    }

    // Evidence cue evaluation runs inside transformScope. Do not parse the payload again.
    static boolean instructionProhibitsWeb(String query) {
        String instruction = stripQuotedAndCodeSpans(query);
        instruction = EXPLICIT_NO_PRIOR_CONTEXT.matcher(instruction).replaceAll(" ");
        instruction = PROTECTED_URL_OR_PATH.matcher(instruction).replaceAll(" ").strip();
        return KoreanDiscourseRepairAnalyzer.requestsInternalOnly(instruction)
                || SUPPLIED_EVIDENCE_ONLY.matcher(instruction).find()
                || NoEvidenceChatFallback.isExplicitNoAdditionalSearch(instruction)
                || EXPLICIT_SEARCH_PROHIBITION.matcher(instruction).find()
                || KOREAN_SEARCH_PROHIBITION.matcher(instruction).find()
                || SESSION_WEB_PROHIBITION.matcher(instruction).find()
                || SOFT_SEARCH_OPT_OUT.matcher(instruction).find();
    }

    static boolean isAttachmentOnlyEvidenceRequest(String query) {
        String unquoted = stripQuotedAndCodeSpans(query);
        var scope = ATTACHMENT_ONLY_EVIDENCE_SCOPE.matcher(unquoted);
        if (!scope.find()) {
            return false;
        }
        String remainder = unquoted.substring(scope.end());
        return !ATTACHMENT_ADDITIONAL_SOURCE_COMMAND.matcher(remainder).find()
                && !SearchDecisionService.hasExplicitWebLookupIntent(remainder.toLowerCase(Locale.ROOT))
                && RequestedSourceUrl.fromQuery(remainder) == null;
    }

    /** Resolves right-most inline self-repair for verbosity ("길게 아니 짧게" -> BRIEF). */
    public static Verbosity resolveVerbosityWithInlineRepair(String query) {
        if (query == null || query.isBlank()) {
            return Verbosity.STANDARD;
        }
        String unquoted = stripQuotedAndCodeSpans(query);
        if (unquoted.isBlank()) {
            return Verbosity.STANDARD;
        }
        String s = NEGATED_VERBOSITY_PHRASE.matcher(unquoted).replaceAll(" ").strip();
        int fullBrief = lastMatchEnd(BRIEF_TOKEN, s);
        int fullDetailed = lastMatchEnd(DETAILED_TOKEN, s);
        if (fullBrief >= 0 && fullDetailed >= 0) {
            String tail = rightmostRepairedSegment(s);
            int lastBrief = lastMatchEnd(BRIEF_TOKEN, tail);
            int lastDetailed = lastMatchEnd(DETAILED_TOKEN, tail);
            if (lastBrief >= 0 || lastDetailed >= 0) {
                return lastBrief >= lastDetailed ? Verbosity.BRIEF : Verbosity.DETAILED;
            }
        }
        if (fullBrief < 0 && fullDetailed < 0) {
            return Verbosity.STANDARD;
        }
        return fullBrief >= fullDetailed ? Verbosity.BRIEF : Verbosity.DETAILED;
    }

    /** Resolves right-most inline self-repair for output structure ("표 말고 줄글로 아니 다시 표로" -> TABLE). */
    public static OutputFormat resolveOutputFormatWithInlineRepair(String query, boolean isComparison, boolean isTransform) {
        if (query == null || query.isBlank()) {
            return OutputFormat.PROSE;
        }
        String unquoted = stripQuotedAndCodeSpans(query);
        String s = NEGATED_FORMAT_PHRASE.matcher(unquoted).replaceAll(" ").strip();
        int tablePos = lastMatchEnd(TABLE_TOKEN, s);
        int prosePos = lastMatchEnd(PROSE_TOKEN, s);
        int stepsPos = lastMatchEnd(STEPS_TOKEN, s);
        int bulletsPos = lastMatchEnd(BULLETS_TOKEN, s);
        int jsonPos = lastMatchEnd(JSON_TOKEN, s);

        int maxPos = Math.max(tablePos, Math.max(prosePos, Math.max(stepsPos, Math.max(bulletsPos, jsonPos))));
        if (maxPos >= 0) {
            if (maxPos == jsonPos) return OutputFormat.JSON;
            if (maxPos == tablePos) return OutputFormat.TABLE;
            if (maxPos == prosePos) return OutputFormat.PROSE;
            if (maxPos == stepsPos) return OutputFormat.NUMBERED_STEPS;
            return OutputFormat.BULLETS;
        }
        if (isTransform) return OutputFormat.EXACT_TRANSFORM;
        if (isComparison) return OutputFormat.COMPARISON;
        return OutputFormat.PROSE;
    }

    private static String rightmostRepairedSegment(String text) {
        Matcher m = REPAIR_PIVOT.matcher(text);
        int lastEnd = -1;
        while (m.find()) {
            lastEnd = m.end();
        }
        return lastEnd >= 0 && lastEnd < text.length() ? text.substring(lastEnd) : text;
    }

    private static int lastMatchEnd(Pattern pattern, String text) {
        Matcher m = pattern.matcher(text);
        int end = -1;
        while (m.find()) {
            end = m.end();
        }
        return end;
    }

    public RoutingConstraintDecision resolveForPublicChat(String rawQuery, SearchMode searchMode) {
        return resolve(rawQuery, searchMode, false, null);
    }

    /**
     * Full 6-tier priority resolution with optional Structured LLM refinement clamped by P1–P3 hard gates.
     */
    public RoutingConstraintDecision resolve(
            String rawQuery,
            SearchMode searchMode,
            boolean surfaceAllowsMutation,
            StructuredRoutingPort optionalStructuredPort) {
        String safeRaw = rawQuery == null ? "" : rawQuery.strip();
        RecordCategory recordCategory = classifyRecordCategory(safeRaw, false);
        var scope = transformScope(safeRaw);
        String instructions = scope == null ? safeRaw : scope.instruction();
        KoreanDiscourseRepairAnalyzer.DiscourseAnalysis discourse = KoreanDiscourseRepairAnalyzer.analyze(instructions);
        String normalized = discourse.cleanedQuery().isEmpty() ? normalizePhoneticAsr(instructions) : discourse.cleanedQuery();
        QueryIntentSignals.IntentSignalResult signals = QueryIntentSignals.analyze(normalized);
        String lower = signals.normalizedQuery().toLowerCase(Locale.ROOT);

        Set<ForbiddenAction> forbidden = new LinkedHashSet<>();
        Set<ConditionalRule> conditionals = new LinkedHashSet<>();
        List<String> reasons = new ArrayList<>();
        List<String> priorityResolutions = new ArrayList<>();

        conditionals.add(ConditionalRule.PRESERVE_CONSTRAINTS_ON_FALLBACK);
        forbidden.add(ForbiddenAction.PAID_UNBOUNDED_RETRY);
        forbidden.add(ForbiddenAction.INTERNAL_DIAGNOSTIC_LEAK);

        // --- Priority Level 1: Service Auth, Privacy/PII, Surface Mutation Boundary ---
        boolean crossAccountPrivateChat = isCrossAccountPrivateChatRequest(safeRaw);
        boolean privateOrSensitive = crossAccountPrivateChat || PIISanitizer.containsPrivateData(safeRaw)
                || SensitiveTopicDetector.isSensitiveText(safeRaw);
        boolean explicitNoMutation = EXPLICIT_NO_SOURCE_MUTATION.matcher(normalized).find();
        boolean requestsMutation = EXPLICIT_SOURCE_MUTATION.matcher(normalized).find() && !explicitNoMutation;
        boolean sourceMutationAllowed = surfaceAllowsMutation && requestsMutation && !explicitNoMutation;
        if (!sourceMutationAllowed) {
            forbidden.add(ForbiddenAction.SOURCE_MUTATION);
            if (!surfaceAllowsMutation) {
                forbidden.add(ForbiddenAction.DEVELOPER_BIAS_ESCALATION);
            }
            if (explicitNoMutation) {
                priorityResolutions.add("P2_EXPLICIT_NO_SOURCE_MUTATION_ENFORCED");
            } else if (requestsMutation && !surfaceAllowsMutation) {
                priorityResolutions.add("P1_PUBLIC_SURFACE_BLOCKS_SOURCE_MUTATION");
            }
        }

        // --- Priority Level 2: Explicit User Prohibitions & Output Length/Format ---
        String withoutNegatedPriorContext = EXPLICIT_NO_PRIOR_CONTEXT.matcher(normalized).replaceAll(" ").strip();
        boolean searchOffMode = searchMode == SearchMode.OFF;
        boolean internalOnlyScope = discourse.internalOnlyRequested();
        boolean bothRagAndGraph = discourse.bothRagAndGraphRagRequested();
        boolean explicitNoSearch = searchOffMode
                || internalOnlyScope
                || instructionProhibitsWeb(instructions)
                || isAttachmentOnlyEvidenceRequest(safeRaw);
        boolean forceSearchMode = searchMode == SearchMode.FORCE_LIGHT || searchMode == SearchMode.FORCE_DEEP;

        boolean styleOnlyFollowUp = STYLE_ONLY_FOLLOW_UP.matcher(safeRaw).matches()
                || isMessageEdit(safeRaw)
                || REPLACEMENT_VALUE.matcher(safeRaw).matches()
                || LENGTH_ONLY_REWRITE.matcher(safeRaw).matches()
                || (REVISION.matcher(safeRaw).matches() && isLocalOperation(safeRaw));
        boolean isTransform = scope != null ? scope.standalone() : styleOnlyFollowUp || SELF_CONTAINED_NATURAL_TRANSLATION.matcher(normalized).matches()
                || SearchDecisionService.isSelfContainedPublicTask(withoutNegatedPriorContext);
        boolean isComparison = discourse.contrastiveComparison()
                || signals.hasExternalComparisonCue()
                || normalized.contains("비교") || normalized.contains("차이") || lower.contains(" vs ");
        Verbosity verbosity = discourse.resolvedVerbosity();
        OutputFormat outputFormat = discourse.resolvedFormat();
        Coverage coverage = discourse.resolvedCoverage();

        // --- Priority Level 3: Factness, Temporal Scope, 3-Way GraphRAG, Session Context ---
        boolean personalExperiential = isPersonalExperientialTurn(normalized);
        boolean casualOrSocial = NoEvidenceChatFallback.isCasualGreetingOnly(normalized)
                || ASSISTANT_IDENTITY_OR_CAPABILITY.matcher(normalized).matches()
                || isEmpathyRequest(normalized)
                || CASUAL_COMPANIONSHIP_OR_STORY.matcher(normalized).matches()
                || (DIRECT_COMPANION_REQUEST.matcher(normalized).matches() && !hasPersonalTurnOverride(normalized));
        boolean internalHomepage = isInternalHomepageArchitectureQuery(normalized) || internalOnlyScope || bothRagAndGraph;
        boolean conditionalSearch = CONDITIONAL_SEARCH_CUE.matcher(normalized).find() && !explicitNoSearch;
        // Decouple prior-turn reference (contextRequired) from session-local no-search!
        boolean sessionFollowUp = styleOnlyFollowUp || discourse.hasPriorTurnReference()
                || (safeRaw.length() <= 120 && EDIT_MESSAGE.matcher(safeRaw).matches())
                || discourse.targetNarrowedToOrdinal()
                || isSessionLocalFollowUpOrRepair(withoutNegatedPriorContext)
                || (FollowUpTopicCarryoverHelper.isFollowUpQuery(withoutNegatedPriorContext)
                        && hasSurfaceAnaphoraOrShortEllipsis(withoutNegatedPriorContext));
        boolean topicReset = discourse.explicitTopicReset() || FollowUpTopicCarryoverHelper.startsNewTopic(normalized);
        if (topicReset) {
            sessionFollowUp = false;
            reasons.add("EXPLICIT_TOPIC_RESET");
        }

        boolean explicitOptionalSearch = EXPLICIT_SEARCH_OPTIONAL.matcher(normalized).find();
        boolean explicitConceptNoSearchDisclaimer = EXPLICIT_SEARCH_UNNEEDED_DISCLAIMER.matcher(normalized).find()
                || FollowUpTopicCarryoverHelper.isSessionAliasDeclaration(withoutNegatedPriorContext)
                || NoEvidenceChatFallback.isSessionMemoryOnly(withoutNegatedPriorContext);
        String withoutConditionalSearchCue = EXPLICIT_SEARCH_PROHIBITION.matcher(
                CONDITIONAL_SEARCH_CUE.matcher(normalized).replaceAll(" ")).replaceAll(" ");
        boolean externalVolatile = !personalExperiential && !casualOrSocial && !internalOnlyScope
                && !isTransform && !explicitConceptNoSearchDisclaimer && !explicitOptionalSearch
                && (discourse.additiveFreshSearchRequested()
                        || mixedWeatherRetrievalQuery(instructions) != null
                        || EXPLICIT_SEARCH_REQUIRED.matcher(withoutConditionalSearchCue).find()
                        || (!internalHomepage && SearchDecisionService.hasExplicitEvidenceSearchIntent(withoutConditionalSearchCue)));

        TimeScope timeScope = personalExperiential ? TimeScope.PERSONAL_EXPERIENTIAL
                : externalVolatile ? TimeScope.EXTERNAL_CURRENT
                : (casualOrSocial || isTransform) ? TimeScope.NONE
                : TimeScope.HISTORICAL_STABLE;

        TriConstraint webConstraint;
        TriConstraint ragConstraint = TriConstraint.OPTIONAL;
        TriConstraint graphConstraint = TriConstraint.OPTIONAL;
        boolean evidenceRequired = false;
        boolean uncertaintyDisclosure = false;

        if (privateOrSensitive) {
            webConstraint = TriConstraint.FORBIDDEN;
            forbidden.add(ForbiddenAction.WEB_SEARCH);
            priorityResolutions.add("P1_PRIVACY_SENSITIVE_BLOCKS_EXTERNAL_SEARCH");
            reasons.add("PRIVATE_OR_SENSITIVE_INPUT");
            if (crossAccountPrivateChat) {
                ragConstraint = TriConstraint.FORBIDDEN;
                graphConstraint = TriConstraint.FORBIDDEN;
                forbidden.add(ForbiddenAction.INTERNAL_GRAPH_SEARCH);
            }
        } else if (explicitNoSearch) {
            webConstraint = TriConstraint.FORBIDDEN;
            forbidden.add(ForbiddenAction.WEB_SEARCH);
            if (internalOnlyScope || bothRagAndGraph) {
                ragConstraint = TriConstraint.REQUIRED;
                if (bothRagAndGraph || INTERNAL_RELATION_OR_GRAPH_CUE.matcher(normalized).find()) {
                    graphConstraint = TriConstraint.REQUIRED;
                }
                evidenceRequired = true;
                reasons.add("INTERNAL_ONLY_EVIDENCE_SCOPE");
                priorityResolutions.add("P2_INTERNAL_ONLY_BLOCKS_EXTERNAL_WEB_ALLOWS_INTERNAL_RAG");
            } else {
                reasons.add("USER_EXPLICIT_NO_SEARCH");
                if (externalVolatile) {
                    uncertaintyDisclosure = true;
                    conditionals.add(ConditionalRule.DISCLOSE_UNCERTAINTY_WHEN_NO_SEARCH);
                    priorityResolutions.add("P2_USER_NO_SEARCH_OVERRIDES_P3_VOLATILE_WITH_UNCERTAINTY_DISCLOSURE");
                } else {
                    priorityResolutions.add("P2_USER_NO_SEARCH_ENFORCED");
                }
            }
        } else if (bothRagAndGraph) {
            webConstraint = externalVolatile ? TriConstraint.REQUIRED : TriConstraint.OPTIONAL;
            ragConstraint = TriConstraint.REQUIRED;
            graphConstraint = TriConstraint.REQUIRED;
            evidenceRequired = true;
            reasons.add("EXPLICIT_DUAL_VECTOR_AND_GRAPHRAG_REQUIRED");
            priorityResolutions.add("P2_DUAL_RAG_AND_GRAPHRAG_ENFORCED");
        } else if (forceSearchMode || (externalVolatile && !internalHomepage)) {
            webConstraint = TriConstraint.REQUIRED;
            if (signals.hasMultiHopRelationCue()
                    || normalized.matches("(?is).*(?:의존\\s*관계|모순점.*관계|연결\\s*관계|지식\\s*그래프).*")) {
                ragConstraint = TriConstraint.REQUIRED;
                graphConstraint = TriConstraint.REQUIRED;
            }
            evidenceRequired = true;
            reasons.add(forceSearchMode ? "USER_FORCED_SEARCH_MODE" : "EXTERNAL_CURRENT_OR_VERIFIED_EVIDENCE_REQUIRED");
            priorityResolutions.add("P3_MANDATORY_EXTERNAL_WEB_SEARCH");
        } else if (internalHomepage) {
            boolean alsoNeedsWeb = EXPLICIT_SEARCH_REQUIRED.matcher(withoutConditionalSearchCue).find();
            webConstraint = alsoNeedsWeb ? TriConstraint.REQUIRED
                    : (conditionalSearch ? TriConstraint.CONDITIONAL : TriConstraint.FORBIDDEN);
            if (webConstraint == TriConstraint.CONDITIONAL) {
                conditionals.add(ConditionalRule.SEARCH_IF_UNCERTAIN);
            } else if (webConstraint == TriConstraint.FORBIDDEN) {
                forbidden.add(ForbiddenAction.WEB_SEARCH);
            }
            ragConstraint = TriConstraint.REQUIRED;
            boolean needsGraph = INTERNAL_RELATION_OR_GRAPH_CUE.matcher(normalized).find();
            graphConstraint = needsGraph ? TriConstraint.REQUIRED : TriConstraint.OPTIONAL;
            evidenceRequired = true;
            reasons.add(needsGraph ? "INTERNAL_HOMEPAGE_GRAPHRAG_REQUIRED" : "INTERNAL_HOMEPAGE_RAG_REQUIRED");
            priorityResolutions.add("P3_INTERNAL_GROUNDING_REQUIRED");
        } else if (conditionalSearch) {
            webConstraint = TriConstraint.CONDITIONAL;
            conditionals.add(ConditionalRule.SEARCH_IF_UNCERTAIN);
            reasons.add("CONDITIONAL_SEARCH_ON_UNCERTAINTY");
        } else if (personalExperiential || casualOrSocial || isTransform || explicitConceptNoSearchDisclaimer
                || discourse.targetNarrowedToOrdinal() || isSessionLocalFollowUpOrRepair(normalized)) {
            webConstraint = TriConstraint.FORBIDDEN;
            graphConstraint = TriConstraint.FORBIDDEN;
            forbidden.add(ForbiddenAction.INTERNAL_GRAPH_SEARCH);
            reasons.add(personalExperiential ? "PERSONAL_EXPERIENTIAL_NO_SEARCH" : "SELF_CONTAINED_CONVERSATIONAL_TURN");
        } else {
            webConstraint = TriConstraint.OPTIONAL;
            // Mentioning "GraphRAG" as a general concept must NOT trigger internal graph traversal (§3.2).
            if (normalized.toLowerCase(Locale.ROOT).contains("graphrag") && !internalHomepage) {
                graphConstraint = TriConstraint.FORBIDDEN;
                forbidden.add(ForbiddenAction.INTERNAL_GRAPH_SEARCH);
                reasons.add("CONCEPTUAL_GRAPHRAG_BLOCKS_UNNECESSARY_INTERNAL_GRAPH");
            } else {
                reasons.add("STABLE_CONCEPT_OPTIONAL_SEARCH");
            }
        }

        // --- Priority Level 4 & 5: Intent, Complexity, Multi-Intent, Decoupled Tier & Effort ---
        boolean multiIntent = MULTI_INTENT_CONNECTOR.matcher(normalized).find() || signals.compound();
        boolean underspecified = AMBIGUOUS_UNDERSPECIFIED.matcher(normalized).matches() && !sessionFollowUp;
        if (underspecified) {
            conditionals.add(ConditionalRule.CLARIFY_IF_UNSAFE_OR_AMBIGUOUS);
        }

        Intent intent = determineIntent(
                personalExperiential, casualOrSocial, normalized, explicitNoMutation, sourceMutationAllowed,
                internalHomepage, externalVolatile, isComparison, multiIntent, underspecified, sessionFollowUp);
        Purpose purpose = determinePurpose(intent, isComparison, externalVolatile, internalHomepage, underspecified);
        Complexity complexity = determineComplexity(intent, normalized, multiIntent, isComparison, externalVolatile);

        // Decouple reasoning effort from output verbosity (§9.2 & §6 Level 4 vs Level 5):
        // e.g., "짧게 설명해 줘" on a HIGH-complexity comparison keeps MEDIUM/HIGH effort!
        ReasoningEffort effort = switch (complexity) {
            case HIGH -> ReasoningEffort.HIGH;
            case MEDIUM -> ReasoningEffort.MEDIUM;
            case LOW -> (coverage == Coverage.ALL_REQUESTED_ESSENTIALS ? ReasoningEffort.MEDIUM : ReasoningEffort.LOW);
        };
        if (verbosity == Verbosity.BRIEF && complexity == Complexity.HIGH) {
            priorityResolutions.add("P4_BRIEF_VERBOSITY_PRESERVES_HIGH_REASONING_EFFORT");
        }

        CandidateTier tier = switch (complexity) {
            case HIGH -> CandidateTier.STRONG;
            case MEDIUM -> CandidateTier.BALANCED;
            case LOW -> (intent == Intent.CASUAL_SOCIAL || intent == Intent.TEXT_TRANSFORM)
                    ? CandidateTier.FAST : CandidateTier.BALANCED;
        };

        boolean toolRequired = webConstraint == TriConstraint.REQUIRED
                || ragConstraint == TriConstraint.REQUIRED
                || graphConstraint == TriConstraint.REQUIRED;
        boolean verificationRequired = evidenceRequired
                || (complexity == Complexity.HIGH && webConstraint != TriConstraint.FORBIDDEN);
        double failureRisk = estimateFailureRisk(complexity, externalVolatile, explicitNoSearch, multiIntent);

        RoutingConstraintDecision deterministic = new RoutingConstraintDecision(
                intent,
                purpose,
                complexity,
                timeScope,
                sessionFollowUp && !topicReset,
                multiIntent,
                toolRequired,
                webConstraint,
                ragConstraint,
                graphConstraint,
                sourceMutationAllowed,
                evidenceRequired,
                uncertaintyDisclosure,
                verificationRequired,
                verbosity,
                outputFormat,
                coverage,
                tier,
                effort,
                failureRisk,
                conditionals,
                forbidden,
                reasons.isEmpty() ? List.of("DEFAULT_CONSTRAINT_RESOLUTION") : reasons,
                priorityResolutions,
                recordCategory,
                scope == null ? normalized : normalizePhoneticAsr(safeRaw),
                DecisionSource.DETERMINISTIC_CONSTRAINT
        );

        // Optional Structured LLM refinement for ambiguous/hybrid cases, strictly clamped by P1–P3!
        if (optionalStructuredPort != null && shouldConsultStructuredPort(deterministic)) {
            try {
                RoutingConstraintDecision llmProposal = optionalStructuredPort.evaluateStructured(safeRaw, normalized);
                if (llmProposal != null) {
                    RoutingConstraintDecision clamped = clampStructuredProposalWithHardConstraints(deterministic, llmProposal);
                    if (ConstraintLifecycleTracker.validateStructuredSemantics(clamped).valid()) {
                        return clamped;
                    }
                    throw new IllegalArgumentException("Structured proposal failed post-clamp semantic validation");
                }
            } catch (RuntimeException ignoredFallback) {
                return new RoutingConstraintDecision(
                        deterministic.intent(), deterministic.purpose(), deterministic.complexity(),
                        deterministic.freshnessScope(), deterministic.contextRequired(), deterministic.multiIntent(),
                        deterministic.toolRequired(), deterministic.webSearchConstraint(), deterministic.ragConstraint(),
                        deterministic.graphRagConstraint(), deterministic.sourceMutationAllowed(),
                        deterministic.evidenceRequired(), deterministic.uncertaintyDisclosureRequired(),
                        deterministic.verificationRequired(), deterministic.verbosity(), deterministic.outputFormat(),
                        deterministic.coverage(), deterministic.candidateTier(), deterministic.reasoningEffort(),
                        deterministic.estimatedFailureRisk(), deterministic.conditionalRules(),
                        deterministic.forbiddenActions(), deterministic.decisionReasons(),
                        deterministic.priorityResolutions(), deterministic.recordCategory(),
                        deterministic.normalizedAnalysisQuery(), DecisionSource.FALLBACK_DETERMINISTIC);
            }
        }
        return deterministic;
    }

    private static boolean shouldConsultStructuredPort(RoutingConstraintDecision base) {
        if (base.webSearchConstraint() == TriConstraint.FORBIDDEN) return false;
        if (base.webSearchConstraint() == TriConstraint.REQUIRED) {
            // The lookup itself is mandatory. Comparison and compound scope may still need refinement.
            return base.purpose() == Purpose.COMPARE || base.multiIntent();
        }
        if (base.conditionalRules().contains(ConditionalRule.CLARIFY_IF_UNSAFE_OR_AMBIGUOUS)
                || base.webSearchConstraint() == TriConstraint.CONDITIONAL) return true;
        return (base.multiIntent() || base.contextRequired())
                && !SearchDecisionService.isStableExplanationSeed(base.normalizedAnalysisQuery());
    }

    /**
     * Clamps an OpenAI Structured Outputs routing proposal so Priority Levels 1–3
     * (security, explicit user prohibitions/format/length, mandatory fact/tool gates)
     * can NEVER be weakened or overridden by model autonomy.
     */
    public static RoutingConstraintDecision clampStructuredProposalWithHardConstraints(
            RoutingConstraintDecision hardBase,
            RoutingConstraintDecision llmProposal) {
        Objects.requireNonNull(hardBase, "hardBase");
        Objects.requireNonNull(llmProposal, "llmProposal");

        TriConstraint clampedWeb = switch (hardBase.webSearchConstraint()) {
            case REQUIRED, FORBIDDEN -> hardBase.webSearchConstraint();
            case CONDITIONAL -> llmProposal.webSearchConstraint() == TriConstraint.REQUIRED
                    ? TriConstraint.REQUIRED : TriConstraint.CONDITIONAL;
            case OPTIONAL -> llmProposal.webSearchConstraint() == TriConstraint.FORBIDDEN
                    ? TriConstraint.OPTIONAL : llmProposal.webSearchConstraint();
        };
        TriConstraint clampedRag = hardBase.ragConstraint() == TriConstraint.REQUIRED
                || hardBase.ragConstraint() == TriConstraint.FORBIDDEN
                ? hardBase.ragConstraint() : llmProposal.ragConstraint();
        TriConstraint clampedGraph = hardBase.graphRagConstraint() == TriConstraint.REQUIRED
                || hardBase.graphRagConstraint() == TriConstraint.FORBIDDEN
                ? hardBase.graphRagConstraint() : llmProposal.graphRagConstraint();

        boolean clampedMutation = hardBase.sourceMutationAllowed() && llmProposal.sourceMutationAllowed();
        boolean clampedEvidence = hardBase.evidenceRequired() || clampedWeb == TriConstraint.REQUIRED
                || clampedRag == TriConstraint.REQUIRED;
        boolean clampedTool = clampedWeb == TriConstraint.REQUIRED
                || clampedRag == TriConstraint.REQUIRED
                || clampedGraph == TriConstraint.REQUIRED;

        Set<ForbiddenAction> mergedForbidden = new LinkedHashSet<>(hardBase.forbiddenActions());
        mergedForbidden.addAll(llmProposal.forbiddenActions());
        if (clampedWeb == TriConstraint.REQUIRED) {
            mergedForbidden.remove(ForbiddenAction.WEB_SEARCH);
        }

        List<String> mergedReasons = new ArrayList<>(hardBase.decisionReasons());
        for (String r : llmProposal.decisionReasons()) {
            if (!mergedReasons.contains(r) && mergedReasons.size() < 8) {
                mergedReasons.add(r);
            }
        }

        KoreanDiscourseRepairAnalyzer.DiscourseAnalysis explicitCheck =
                KoreanDiscourseRepairAnalyzer.analyze(hardBase.normalizedAnalysisQuery());
        Verbosity finalVerbosity = (explicitCheck.verbosityExplicit() || hardBase.verbosity() != Verbosity.STANDARD)
                ? hardBase.verbosity() : llmProposal.verbosity();
        OutputFormat finalFormat = (explicitCheck.formatExplicit() || hardBase.outputFormat() != OutputFormat.PROSE)
                ? hardBase.outputFormat() : llmProposal.outputFormat();

        return new RoutingConstraintDecision(
                llmProposal.intent(),
                llmProposal.purpose(),
                maxEnum(hardBase.complexity(), llmProposal.complexity()),
                hardBase.freshnessScope() != TimeScope.HISTORICAL_STABLE
                        ? hardBase.freshnessScope() : llmProposal.freshnessScope(),
                hardBase.contextRequired() || llmProposal.contextRequired(),
                hardBase.multiIntent() || llmProposal.multiIntent(),
                clampedTool,
                clampedWeb,
                clampedRag,
                clampedGraph,
                clampedMutation,
                clampedEvidence,
                hardBase.uncertaintyDisclosureRequired(),
                hardBase.verificationRequired() || llmProposal.verificationRequired(),
                finalVerbosity,
                finalFormat,
                hardBase.coverage(),
                maxEnum(hardBase.candidateTier(), llmProposal.candidateTier()),
                maxEnum(hardBase.reasoningEffort(), llmProposal.reasoningEffort()),
                Math.max(hardBase.estimatedFailureRisk(), llmProposal.estimatedFailureRisk()),
                hardBase.conditionalRules(),
                mergedForbidden,
                mergedReasons,
                hardBase.priorityResolutions(),
                hardBase.recordCategory(),
                hardBase.normalizedAnalysisQuery(),
                DecisionSource.HYBRID_RULE_PLUS_STRUCTURED_LLM
        );
    }

    /** Creates a StructuredRoutingPort backed by any LangChain4j 1.0.1 ChatModel supporting JSON Schema. */
    public static StructuredRoutingPort createLangChain4jStructuredPort(ChatModel model) {
        Objects.requireNonNull(model, "model");
        return (rawQuery, normalizedQuery) -> {
            ChatRequest req = ChatRequest.builder()
                    .messages(
                            SystemMessage.from("Analyze the user request and return ONLY a strict JSON object matching "
                                    + "routing_constraint_decision. Separate casual tone from factual verification needs. "
                                    + "Never allow source_mutation_allowed unless explicitly requested on an authorized dev surface."),
                            UserMessage.from(normalizedQuery == null || normalizedQuery.isBlank() ? rawQuery : normalizedQuery))
                    .responseFormat(RoutingConstraintDecision.toLangChain4jResponseFormat())
                    .temperature(0.0)
                    .maxOutputTokens(450)
                    .build();
            var resp = model.chat(req);
            if (resp == null || resp.aiMessage() == null || resp.aiMessage().hasToolExecutionRequests()) {
                throw new IllegalArgumentException("Structured routing rejected non-text/tool response");
            }
            if (resp.finishReason() != null
                    && resp.finishReason() != dev.langchain4j.model.output.FinishReason.STOP) {
                throw new IllegalArgumentException("Structured routing rejected non-STOP finishReason: " + resp.finishReason());
            }
            String json = resp.aiMessage().text();
            return RoutingConstraintDecision.fromStrictJson(json, normalizedQuery);
        };
    }

    private static Intent determineIntent(
            boolean personal, boolean casual, String normalized, boolean explicitNoMutation,
            boolean mutationAllowed, boolean internalHomepage, boolean externalVolatile,
            boolean isComparison, boolean multiIntent, boolean underspecified, boolean sessionFollowUp) {
        if (underspecified) return Intent.AMBIGUOUS_NEEDS_CLARIFICATION;
        if (mutationAllowed) return Intent.CODE_MUTATION_REQUEST;
        if (explicitNoMutation) return Intent.CODE_EXPLANATION_NO_MUTATION;
        if (personal) return Intent.EMPATHY_SUPPORT;
        if (CASUAL_COMPANIONSHIP_OR_STORY.matcher(normalized).matches()
                && (normalized.contains("이야기") || normalized.contains("동화") || normalized.contains("농담"))) {
            return Intent.CREATIVE_STORY;
        }
        if (casual) return Intent.CASUAL_SOCIAL;
        if (SELF_CONTAINED_NATURAL_TRANSLATION.matcher(normalized).matches()) return Intent.TEXT_TRANSFORM;
        if (internalHomepage) return Intent.INTERNAL_SYSTEM_ARCHITECTURE;
        if (multiIntent) return Intent.MULTI_INTENT;
        if (isComparison) return Intent.TECHNICAL_COMPARISON;
        if (externalVolatile) return Intent.CURRENT_FACT_OR_NEWS;
        if (isSessionLocalFollowUpOrRepair(normalized) || (sessionFollowUp && normalized.length() <= 32)) {
            return Intent.SESSION_FOLLOWUP;
        }
        if (normalized.matches("(?is).*(?:코드|함수|알고리즘|아키텍처|메모리|트랜잭션|스레드|인덱스|쿼리|API|RAG|LLM|Java|Python|Spring).*")) {
            return Intent.TECHNICAL_EXPLANATION;
        }
        return Intent.GENERAL_CONCEPT;
    }

    private static Purpose determinePurpose(
            Intent intent, boolean isComparison, boolean externalVolatile,
            boolean internalHomepage, boolean underspecified) {
        if (underspecified) return Purpose.CLARIFY;
        if (intent == Intent.CODE_MUTATION_REQUEST) return Purpose.MUTATE_SOURCE;
        if (intent == Intent.TEXT_TRANSFORM) return Purpose.TRANSFORM;
        if (intent == Intent.CASUAL_SOCIAL || intent == Intent.EMPATHY_SUPPORT || intent == Intent.CREATIVE_STORY) {
            return Purpose.CONVERSATIONAL_REPLY;
        }
        if (internalHomepage) return Purpose.INTERNAL_GROUNDING;
        if (isComparison) return Purpose.COMPARE;
        if (externalVolatile) return Purpose.VERIFY_CURRENT_FACT;
        return Purpose.EXPLAIN;
    }

    private static Complexity determineComplexity(
            Intent intent, String normalized, boolean multiIntent, boolean isComparison, boolean externalVolatile) {
        if (intent == Intent.CASUAL_SOCIAL || intent == Intent.EMPATHY_SUPPORT || intent == Intent.TEXT_TRANSFORM) {
            return Complexity.LOW;
        }
        if (isComparison || multiIntent
                || normalized.matches("(?is).*(?:가능한\\s*모든\\s*방법|트레이드오프|심층|내부\\s*동작\\s*원리|아키텍처.*비교|원인과\\s*해결|장단점.*비교).*")
                || normalized.length() >= 110) {
            return Complexity.HIGH;
        }
        if (externalVolatile || intent == Intent.INTERNAL_SYSTEM_ARCHITECTURE
                || intent == Intent.TECHNICAL_EXPLANATION || intent == Intent.CODE_EXPLANATION_NO_MUTATION
                || normalized.length() >= 42) {
            return Complexity.MEDIUM;
        }
        return Complexity.LOW;
    }

    private static double estimateFailureRisk(
            Complexity complexity, boolean externalVolatile, boolean explicitNoSearch, boolean multiIntent) {
        double risk = switch (complexity) {
            case LOW -> 0.08;
            case MEDIUM -> 0.28;
            case HIGH -> 0.52;
        };
        if (externalVolatile) risk += 0.22;
        if (externalVolatile && explicitNoSearch) risk += 0.18;
        if (multiIntent) risk += 0.10;
        return Math.min(0.95, risk);
    }

    private static boolean hasSurfaceAnaphoraOrShortEllipsis(String normalized) {
        if (normalized == null || normalized.isBlank()) {
            return false;
        }
        if (normalized.length() <= 30) {
            return true;
        }
        return normalized.matches("(?is).*(?:(?<![가-힣A-Za-z0-9])(?:이|그|저|해당)\\s+[가-힣]{1,12}"
                + "|(?<![가-힣A-Za-z0-9])(?:그거|이거|저거|그것|이것|전자|후자|아까|방금|직전|위에서|앞에서|그럼|그러면|그리고\\s*그)"
                + "|\\b(?:it|this|that|they|them|former|latter)\\b).*");
    }

    private static <E extends Enum<E>> E maxEnum(E a, E b) {
        return a.ordinal() >= b.ordinal() ? a : b;
    }
}
