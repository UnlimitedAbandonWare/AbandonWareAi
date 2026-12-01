package com.example.lms.nlp;

import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Deterministic signals shared by query consumers. Protected literals are opaque to intent matching. */
@Component
public final class QueryIntentSignals {

    private static final String WORD = "[\\p{L}\\p{N}_][\\p{L}\\p{N}_·+&#'’-]*";
    private static final String NAME = WORD + "(?:\\h+" + WORD + "){0,7}";
    private static final String PARTICLE = "(?:은|는|이|가|을|를|의)";
    private static final String END = "(?=$|[^\\p{L}\\p{N}_])";
    private static final String START = "(?<![\\p{L}\\p{N}_])";
    private static final String DEGREE = "(?:더|훨씬)\\h+";
    private static final String PREDICATE = "(?:세냐|셈|강한가|좋은가|나은가|우세한가|유리한가|"
            + "(?:강하|우세하|유리하|낫|좋|빠르|싸|높|낮|크|작|많|적|이기|뛰어나|효율적이)(?:냐|나요|니)|"
            + "(?:강한|좋은|나은|빠른|싼|높은|낮은|뛰어난|비싼)가요?|"
            + "(?:강해|좋아|우세해|유리해|빨라|싸|높아|낮아|이겨)요?)";
    private static final String AXIS_TERMS = "성능|강함|유리함|우세함|전투|설정|속도|가격|비용|정확도|안정성|"
            + "품질|호환성|효율|무게|배터리|performance|strength|combat|configuration|settings|speed|price|cost|accuracy|"
            + "reliability|quality|compatibility|efficiency|weight|battery";

    private static final Pattern PARTICLE_SUFFIX = Pattern.compile("(?<=[\\p{L}\\p{N}_])(?:까지|조차|[도만은는이가을를의])$");
    private static final Pattern NAME_PATTERN = Pattern.compile(NAME);
    private static final Pattern WORD_PATTERN = Pattern.compile(WORD);
    private static final Pattern PARALLEL_CLAUSE = Pattern.compile(
            "(?<name>" + NAME + "?)(?:\\h+|(?<=[이가은는도만])|(?<=까지|조차))"
                    + "(?<degree>" + DEGREE + ")?(?:좀\\h+|정말\\h+)*"
                    + "(?<predicate>" + PREDICATE + ")(?=$|[\\s,;.!?])");
    private static final Pattern SEPARATORS = Pattern.compile("[\\s,;.!?]+");
    private static final Pattern TOPIC_SHIFT = Pattern.compile("^(?:별도로|한편|그건 그렇고|다른 질문)\\h+");
    private static final Pattern PREDICATE_ENDING = Pattern.compile("(?:나요|가요?|냐|니|요)$");
    private static final Pattern ALIAS_CONTENT = Pattern.compile("[\\p{L}\\p{N}_][\\p{L}\\p{N}\\h_.,·+&#'’/():-]*");
    private static final Pattern KOREAN_CASE_SUFFIX = Pattern.compile("[은는이가을를의]$");
    private static final Pattern SENTENCE_SEPARATORS = Pattern.compile("\\s*[.!?;]+\\s*");
    private static final Pattern JOIN = Pattern.compile(
            "(?iu)(?:\\h*[,，·]\\h*|(?:이랑|랑|(?<!제외|고려|포함|무시)하고|와|과)\\h+"
                    + "|\\h+(?:및|또는|혹은|아니면|and|or)\\h+)");
    private static final Pattern ATTACHED_CHOICE_JOIN =
            Pattern.compile("(?<=[\\p{L}\\p{N}_·+&#'’-])(?:이나|거나|나|또는|혹은)\\h+");
    private static final Pattern LEADING_EXCEPTION = Pattern.compile(
            "^[^,;.!?]*?(?:제외하고|빼고|말고)(?:\\h*[,;]\\h*|\\h+)");
    private static final Pattern VERSUS = Pattern.compile("(?iu)\\h+(?:vs\\.?|versus|대|대비)\\h+");
    private static final Pattern VERSUS_DOT = Pattern.compile("(?iu)\\bvs\\.(?=\\h)");
    private static final Pattern EN_RELATION = Pattern.compile("(?iu)\\h+compared\\h+(?:to|with)\\h+");
    private static final Pattern KO_THAN = Pattern.compile("(?<baseline>" + NAME + "?)보다\\h*(?<rest>.+)");
    private static final Pattern KO_SUBJECT_THAN = Pattern.compile(
            "(?<subject>" + NAME + "?)(?:은|는|이|가)\\h+(?<baseline>" + NAME + "?)보다\\h*"
                    + "(?:더\\h+|훨씬\\h+)*" + PREDICATE);
    private static final Pattern EN_THAN = Pattern.compile(
            "(?iu)^(?:(?:is|are|was|were)\\h+)?(?<left>" + NAME + "?)\\h+"
                    + "(?:(?:is|are|was|were)\\h+)?(?:better|worse|stronger|faster|slower|cheaper|"
                    + "more\\h+" + WORD + "|less\\h+" + WORD + ")\\h+than\\h+(?<right>.+)$");
    private static final Pattern CHOICE = Pattern.compile(
            "(?iu)" + START + "(?:" + KoreanQueryNormalizer.CHOICE_MARKER
                    + "|누가|뭐가|무엇이|어느(?!\\h+정도)|어떤|which(?:\\h+one)?|who\\h+is|what\\h+is)" + END);
    private static final Pattern TRAILING_CHOICE_MARKER =
            Pattern.compile("(?:^|\\h+)(?:" + KoreanQueryNormalizer.CHOICE_MARKER + ")$");
    private static final Pattern COMPARATIVE_CHOICE = Pattern.compile(
            "(?iu)" + START + "(?:" + PREDICATE + "|추천[\\p{L}]*|선택[\\p{L}]*|골라[\\p{L}]*|"
                    + "더|최고|better|best|worse|stronger|faster|cheaper|prefer|choose)" + END);
    private static final Pattern COMPLETE_CHOICE_PREDICATE = Pattern.compile("(?:" + DEGREE + ")?" + PREDICATE);
    private static final Pattern ALTERNATIVES = Pattern.compile(
            START + "(?:(?:둘|두\\h*(?:개|가지|제품|모델|캐릭터))\\h*중(?:에서)?|두\\h*쪽|양쪽)" + END);
    private static final Pattern REQUEST = Pattern.compile(
            "(?iu)" + START + "(?:(?:비교(?:해\\h*(?:줘|주세요|봐)?|하(?:다|는|고|자|라|면|세요)|할|는|를)?|"
                    + "차이(?:점|가|는|를)?)(?:\\h*좀)?요?|compare|comparison|(?:the\\h+)?difference)" + END);
    private static final Pattern REQUEST_HEAD = Pattern.compile(
            "(?iu)^(?:(?:please\\h+)?compare|(?:what(?:['’]s|\\h+is)\\h+)?(?:the\\h+)?(?:difference|comparison)"
                    + "\\h+(?:between|of)|between)\\h+");
    private static final Pattern AXIS_TAIL = Pattern.compile(
            "(?iu)(?:\\h+(?:" + AXIS_TERMS + ")" + PARTICLE + "?)+$");
    private static final String DOMAIN_SUFFIX = "(?:에서의|에서는|에서)";
    private static final String QUALIFIER_MODIFIER = "(?!" + WORD + DOMAIN_SUFFIX + END + ")" + WORD + "\\h+";
    private static final Pattern KOREAN_CONDITIONAL = Pattern.compile(
            "^[^,;.!?]+?(?:(?<=[\\p{L}\\p{N}_])(?:라면|이면|다면|으면)|경우에는|조건에서)(?=\\h|[,;]|$)");
    private static final Pattern QUALIFIER = Pattern.compile(
            "(?iu)" + START + "(?:(?:" + QUALIFIER_MODIFIER + "){0,3}"
                    + "(?:조건|경우|상황|환경|모드|부하)(?:\\h*하)?(?:에서는|에서|라면|이면|에는|에|라면은)|"
                    + "(?:" + AXIS_TERMS + ")\\h*(?:면에서|기준으로|관점에서|기준에서는|에서는|에서)|"
                    + "(?:" + QUALIFIER_MODIFIER + "){0,3}" + WORD + "\\h*(?:일\\h*때|했을\\h*때|할\\h*때)|"
                    + "(?:if|assuming|in\\h+terms\\h+of)\\h+[^,;.!?]+(?=\\h*[,;]))" + END);
    private static final String CONDITION_WORD =
            "(?!(?i:compare|compared|versus|vs|than)" + END + ")[A-Za-z0-9_][A-Za-z0-9_+/'’-]*";
    private static final Pattern ENGLISH_QUALIFIER = Pattern.compile(
            START + "(?<!(?i:compared)\\h)(?!(?i:without\\h+compar(?:ing|ison))" + END + ")"
                    + "(?i:with|without|under|during|at|in|on|for|via|using|over|across)\\h+"
                    + "(?=[a-z0-9_]|[A-Z0-9_-]{2,}(?![A-Za-z0-9_]))"
                    + CONDITION_WORD + "(?:\\h+" + CONDITION_WORD + "){0,7}"
                    + "(?=\\h*(?:[,;.!?]|$)|\\h+(?:(?:" + AXIS_TERMS + ")" + PARTICLE + "?\\h+)*"
                    + "(?:(?:비교|차이)[\\p{L}]*|(?i:compare))" + END + ")");
    private static final Pattern DOMAIN = Pattern.compile(
            "^(?<domain>" + WORD + "?(?:\\h+" + WORD + "?){0,3}?)" + DOMAIN_SUFFIX + "(?=\\h|[,;]|$)");
    private static final String KOREAN_RECENCY =
            "(?:현재|오늘|최근|최신|요즘)(?:(?:에(?:서)?|부터|까지|으로|로)(?:는|도|만)?|[은는이가을를의도만])?";
    private static final String ENGLISH_RECENCY = "latest|current|currently|today";
    private static final Pattern LEADING_CONTEXT = Pattern.compile(
            "(?iu)^(?:(?:만약|만일|혹시|그럼|그러면|제발|please|now|" + KOREAN_RECENCY + "|"
                    + ENGLISH_RECENCY + ")\\h+)+");
    private static final Pattern NEGATION = cue(
            "없이|without|not|never|no|안|못|말고|빼고|제외(?:하고|하면)?|아니라|아닌|"
                    + "[\\p{L}]+지\\h+(?:않[\\p{L}]*|말[\\p{L}]*|마[\\p{L}]*)|(?:don|doesn|didn|can|won)['’]t");
    private static final String UNNECESSARY_COMPARISON = "(?:할|하실|하는)?\\h*(?:(?:건|것은|게)\\h+)?"
            + "(?:필요(?:성)?|이유)(?:가|는|도)?\\h*없[\\p{L}]*";
    private static final String OPTIONAL_ACTION = "(?:도)?(?:\\h*(?:돼|되|괜찮)[\\p{L}]*)?";
    private static final Pattern COMPARISON_NEGATION = Pattern.compile(
            "(?iu)" + START + "(?:비교\\h*(?:(?:는|를|도)\\h*)?(?:" + UNNECESSARY_COMPARISON + "|"
                    + "안\\h*해" + OPTIONAL_ACTION + "|"
                    + "(?:하지\\h*)?(?<redirect>말고|빼고)|하지\\h*(?:(?:말|마)[\\p{L}]*|않[\\p{L}]*"
                    + OPTIONAL_ACTION + ")|없이)|"
                    + "안\\h+비교해" + OPTIONAL_ACTION + "|"
                    + "(?:do\\h+not|don['’]t|never)\\h+compare|without\\h+compar(?:ing|ison)|no\\h+comparison)" + END);
    private static final Pattern CANCELLATION_LINK = Pattern.compile("(?:고|으며|지만|는데)$");
    private static final Pattern CONTRASTIVE_CONTINUATION = Pattern.compile(
            "(?iu)(?:(?:,\\h*)?" + START + "(?:그\\h+대신에?|대신에?|반면에?|차라리|오히려|instead)"
                    + "(?:\\h*,\\h*|\\h+|$)|,\\h*)");
    private static final Pattern COREFERENCE = cue(
            "그거|저거|이거|그것|저것|이것|그게|저게|이게|(?:아까|방금|앞서|전에)\\h*말한\\h*(?:것|거)|"
                    + "전자|후자|the\\h+(?:former|latter)|it|those|these|the\\h+one");
    private static final Pattern RECENCY =
            Pattern.compile("(?iu)" + START + "(?:" + KOREAN_RECENCY + "|(?:" + ENGLISH_RECENCY + ")"
                    + PARTICLE + "?)" + END);
    private static final Pattern HYPOTHETICAL = cue(
            "만약|만일|가령|가상|가정하면|가정하자|hypothetically|assuming|suppose|what\\h+if|if");
    private static final Pattern REMOVABLE_PREFIX = Pattern.compile("^[\\h,;]+");
    private static final Pattern COMPOUND_SEPARATOR = Pattern.compile(
            "(?iu)[.!?;,]+|\\h+(?:그리고|또한|별도로|and\\h+then|also)\\h+");
    private static final Pattern REQUEST_CLAUSE = Pattern.compile(
            "(?iu)(?:" + PREDICATE + "|어때(?:요)?|뭐야|뭐예요|알려\\h*(?:줘|주세요)|"
                    + "설명해\\h*(?:줘|주세요)|비교해\\h*(?:줘|주세요)?|추천해\\h*(?:줘|주세요)?|"
                    + "what\\h+is\\h+.+|how\\h+is\\h+.+|show\\h+.+|explain\\h+.+)$");
    private static final Pattern AXIS = cue(AXIS_TERMS + "|세냐|셈|강한가|강하냐|강해|"
            + "유리한가|유리하냐|유리해|우세한가|우세하냐|우세해|stronger|strongest|advantage|faster|cheaper");

    private static final Pattern STALENESS_RECHECK = Pattern.compile(
            "(?iu)(?:지금도|아직(?:도)?|여전히|현재도).{0,24}(?:맞|유효|그대로|같|정확)"
                    + "|(?:최신|현재|지금)\\s*(?:기준|정보)로.{0,24}(?:맞|유효|같|정확)"
                    + "|(?:업데이트|갱신|변경|바뀐).{0,24}(?:이후|뒤|있었|있는지|됐|됐나|인지)"
                    + "|\\bstill\\h+(?:true|accurate|correct|current|valid|the\\h+case)\\b"
                    + "|\\b(?:has|have)\\h+(?:that|it|this)\\h+changed\\b"
                    + "|\\b(?:updated|changed|revised)\\h+since\\b"
                    + "|\\b(?:any|anything)\\h+(?:new|changed|updated)\\h+since\\b"
                    + "|\\bup[- ]to[- ]date\\b");
    private static final Pattern RELATION_CHAIN = Pattern.compile(
            "(?iu)(?:다중\\s*홉|공급\\s*망|공급망|밸류\\s*체인|의존\\s*(?:관계|성|경로|구조|하는|하나)|"
                    + "인과\\s*(?:관계|연결|추론)|구조적\\s*관계|"
                    + "구성\\s*(?:요소|부품).{0,24}(?:연결|관계|어떻게|의존|상호작용)|"
                    + "공급망.{0,24}(?:구조|연결|관계|분석|흐름|의존|어떻게)|"
                    + "기술\\s*(?:발전|진화|변천)|어떤\\s*관계|어떻게\\s*(?:연결|영향)|모순|상충|선후\\s*관계|"
                    + "\\b(?:multi[-\\h]*hop|supply[-\\h]+chain|dependenc(?:y|ies)|depends?\\h+on|"
                    + "dependency\\h+(?:chains?|paths?|graphs?)|causal\\h+(?:chain|link|relationship|inference)|"
                    + "structural\\h+relationships?|component\\h+interactions?|"
                    + "technology\\h+evolution|technological\\h+evolution|evolution\\h+of|contradictions?|"
                    + "contradiction\\h+analysis|conflicting\\h+(?:claims|evidence)|"
                    + "(?:how|why|explain|trace|identify|analy[sz]e).{0,65}(?:connected|related|affect|influence|"
                    + "interact|depends?(?:\\h+on)?|supply[-\\h]+chain|contradictions?|conflicting\\h+(?:claims|evidence)))\\b)");
    private static final Pattern TIME_SENSITIVE_FACT = Pattern.compile(
            "(?iu)(?:출시(?:일|됐|했|예정|했나)?|발매|정책\\s*(?:변경|현황|시행)|현황|"
                    + "가격|얼마에|변경\\s*점|\\b(?:release(?:d| date)?|launch(?:ed| date)?|pricing|"
                    + "price|changelog|availability|current status|policy changes?)\\b)");
    private static final Pattern RELEASE_AVAILABILITY = Pattern.compile(
            "(?iu)(?:출시(?:일|일정|예정|됐|했|됐나|했나|되나|되는지)|발매(?:일|예정|됐|했|되나)|"
                    + "(?:정식|공식)\\s*출시|판매\\s*(?:시작|중|예정)|구매\\s*가능|예약\\s*판매|사전\\s*예약|출고일|"
                    + "\\b(?:release(?:d| date| day| timing)?|launch(?:ed| date| timing)?|availability|available|"
                    + "in stock|stock status|preorder|pre-order|coming out|shipping date|on sale)\\b)");
    private static final Pattern TIMELESS_DEFINITION = Pattern.compile(
            "(?iu)(?:\\bwhat\\h+(?:is|are)\\h+.+|\\bdefine\\b|\\bdefinition\\h+of\\b|\\bmeaning\\h+of\\b|"
                    + "\\bexplain\\h+how\\h+.{0,100}\\bworks?\\b|\\bhow\\h+(?:does|do)\\h+.{0,100}\\bwork\\b|"
                    + "\\b(?:explain|describe)\\h+(?:the\\h+)?(?:principle|concept|mechanism)\\h+of\\b|"
                    + "개념|정의|뜻|의미|원리|작동\\s*원리|동작\\s*원리|뭐야|뭐냐|뭔가요|무엇)");
    private static final Pattern PRIOR_ENTITY = Pattern.compile(
            "(?iu)^(?:(?:아까|방금|앞서|앞에서|이전에)\\s*(?:검색한|찾(?:아본|은)|비교한|본|확인한)|"
                    + "그(?:럼|러면|\\s+(?:모델|제품|기기|대상|항목))|해당\\s+|(?:what|how)\\h+about\\b|(?:its|their|the one)\\b|"
                    + "(?:earlier|previously)\\h+(?:searched|found|compared)\\b)");
    private static final Pattern NAMED_PRIOR_ATTRIBUTE = Pattern.compile(
            "(?iu)^(?:아까|방금|앞서|앞에서|이전에)\\s*(?:검색한|찾(?:아본|은)|비교한|본|확인한)"
                    + "\\s+(.{1,60}?)의\\s*");
    private static final Pattern GENERIC_PRIOR_SUBJECT = Pattern.compile(
            "(?iu)^(?:(?:그|해당|이)\\s*)?(?:모델|제품|기기|대상|항목|정보|장치|버전|이름|것|자료)$");
    private static final Pattern ENTITY_ATTRIBUTE = Pattern.compile(
            "(?iu)(?:배터리|용량|가격|변경\\s*점|사양|스펙|무게|크기|치수|출시\\s*일|버전|구성|성능|"
                    + "\\b(?:battery|capacity|price|pricing|changes|specs?|specifications?|weight|dimensions?|"
                    + "release date|version|performance)\\b)");
    private static final Pattern FACT_LOOKUP = Pattern.compile(
            "(?iu)(?:누구(?:야|인가|인지)|언제(?:야|인가|였)|어디(?:야|인가|에서)|"
                    + "(?:제조사|창립자|인구|매출|사양|스펙|무게|용량|배터리|버전|성능)(?:은|는|이|가|을|를|\\s|[?]|$)|"
                    + "\\b(?:who|when|where)\\h+(?:is|are|was|were|did|does)\\b|"
                    + "\\b(?:population|founded|manufacturer|specifications?|capacity|battery|weighs?)\\b)");
    private static final Pattern NAMED_COMPARISON_OPERAND = Pattern.compile(
            "(?:\\p{Lu}[\\p{Ll}]+\\p{Lu}\\p{L}*|[A-Z]{2,}|\\p{L}\\p{N}|\\p{N}\\p{L})");

    private static final Set<String> NEGATION_LITERALS = Set.of(
            "without", "not", "제외하고", "제외", "말고", "아니라", "못", "안");

    QueryIntentSignals() {
    }

    public static IntentSignalResult analyze(String rawQuery) {
        var normalized = KoreanQueryNormalizer.normalize(rawQuery);
        String visible = cueVisibleText(normalized);
        boolean quoted = false;
        boolean special = false;
        for (var span : normalized.protectedSpans().entrySet()) {
            String value = span.getValue();
            if (NEGATION_LITERALS.contains(value.toLowerCase(Locale.ROOT))) {
                continue;
            }
            boolean code = value.startsWith("\u0060") || value.startsWith("~~~");
            boolean quote = "\"'“‘「『".indexOf(value.charAt(0)) >= 0;
            quoted |= quote || (code && !value.startsWith("\u0060\u0060\u0060") && !value.startsWith("~~~"));
            special |= !quote;
        }

        String comparisonText = withoutAliases(visible);
        Scope scope = scope(comparisonText);
        boolean comparisonNegated = COMPARISON_NEGATION.matcher(comparisonText).find();
        String active = comparisonNegated ? affirmativeComparisonText(scope.body()) : scope.body().strip();
        List<String> operands = findPair(active);
        boolean comparison = !operands.isEmpty() || followsChoice(active);
        boolean comparisonCue = comparison || REQUEST.matcher(active).find()
                || (CHOICE.matcher(active).find() && COMPARATIVE_CHOICE.matcher(active).find());
        boolean comparisonOnly = comparison && comparisonConsumesActiveBody(active, operands);
        var spans = normalized.protectedSpans();
        List<String> entities = operands.stream().map(name -> restoreSpans(name, spans)).toList();
        return new IntentSignalResult(rawQuery, normalized.normalized(), scope.domain(), comparison, entities,
                restoreSpans(scope.qualifier(), spans), isCompound(visible, active),
                comparisonNegated || NEGATION.matcher(visible).find(),
                quoted || scope.hypothetical() || HYPOTHETICAL.matcher(visible).find(),
                ALTERNATIVES.matcher(visible).find() || COREFERENCE.matcher(visible).find(),
                RECENCY.matcher(visible).find(), special, axes(visible), comparisonCue, comparisonOnly);
    }

    private static String restoreSpans(String text, Map<String, String> spans) {
        for (var span : spans.entrySet()) {
            text = text.replace(span.getKey(), span.getValue());
        }
        return text;
    }

    private static String cueVisibleText(KoreanQueryNormalizer.NormalizedQuery normalized) {
        String visible = normalized.normalized();
        int cursor = 0;
        for (var span : normalized.protectedSpans().entrySet()) {
            String value = span.getValue();
            if (NEGATION_LITERALS.contains(value.toLowerCase(Locale.ROOT))) {
                continue;
            }
            int start = visible.indexOf(value, cursor);
            if (start >= 0) {
                visible = visible.substring(0, start) + span.getKey() + visible.substring(start + value.length());
                cursor = start + span.getKey().length();
            }
        }
        return visible;
    }

    private static String withoutAliases(String text) {
        StringBuilder result = new StringBuilder(text.length());
        Matcher content = ALIAS_CONTENT.matcher(text);
        int copied = 0;
        int depth = 0;
        int open = 0;
        for (int i = 0; i < text.length(); i++) {
            char ch = text.charAt(i);
            if (ch == '(' && depth++ == 0) {
                open = i;
            } else if (ch == ')' && depth > 0 && --depth == 0) {
                int baseEnd = open;
                while (baseEnd > copied && text.charAt(baseEnd - 1) == ' ') {
                    baseEnd--;
                }
                // Adjacent aliases share the name already copied to the result.
                boolean afterName = baseEnd > copied ? isNameEnd(text.codePointBefore(baseEnd))
                        : !result.isEmpty() && isNameEnd(result.codePointBefore(result.length()));
                if (afterName && content.region(open + 1, i).matches()) {
                    result.append(text, copied, baseEnd);
                    copied = i + 1;
                }
            }
        }
        return result.append(text, copied, text.length()).toString();
    }

    private static boolean isNameEnd(int ch) {
        return Character.isLetterOrDigit(ch) || ch == '_' || ch == '+' || ch == '#';
    }

    private static Scope scope(String text) {
        Matcher conditional = KOREAN_CONDITIONAL.matcher(text);
        boolean hypothetical = hasKoreanCondition(text, conditional);
        String body = hypothetical ? text : LEADING_CONTEXT.matcher(text).replaceFirst("");
        Matcher qualifier = hypothetical ? conditional : QUALIFIER.matcher(body);
        String condition = "";
        if (qualifier.lookingAt()) {
            condition = qualifier.group();
            body = REMOVABLE_PREFIX.matcher(body.substring(qualifier.end())).replaceFirst("");
        }
        Matcher domain = DOMAIN.matcher(body);
        String name = null;
        if (domain.find() && !endsAtChoiceMarker(body, domain.end())) {
            name = domain.group("domain");
            body = REMOVABLE_PREFIX.matcher(body.substring(domain.end())).replaceFirst("");
        }
        if (condition.isEmpty()) {
            qualifier = QUALIFIER.matcher(body);
            if (qualifier.find()) {
                condition = qualifier.group();
                body = (body.substring(0, qualifier.start()) + " " + body.substring(qualifier.end())).strip();
                body = REMOVABLE_PREFIX.matcher(body).replaceFirst("");
            }
        }
        qualifier = ENGLISH_QUALIFIER.matcher(body);
        if (qualifier.find()) {
            condition = (condition + " " + qualifier.group()).strip();
            body = (body.substring(0, qualifier.start()) + body.substring(qualifier.end())).strip();
            body = REMOVABLE_PREFIX.matcher(body).replaceFirst("");
        }
        return new Scope(name, condition, body, hypothetical);
    }

    private static boolean endsAtChoiceMarker(String body, int end) {
        Matcher marker = CHOICE.matcher(body);
        return marker.find() && marker.end() == end && hasComparativeChoiceTail(body, end);
    }

    private static boolean hasKoreanCondition(String text, Matcher conditional) {
        if (!conditional.lookingAt()) {
            return false;
        }
        String prefix = conditional.group();
        if (!prefix.endsWith("라면") || HYPOTHETICAL.matcher(prefix).find()) {
            return true;
        }
        // 라면 can be part of a noun. Keep the full text if only it supplies a pair.
        String remainder = REMOVABLE_PREFIX.matcher(text.substring(conditional.end())).replaceFirst("");
        return !findPair(remainder).isEmpty() || followsChoice(remainder) || findPair(text).isEmpty();
    }

    private static String affirmativeComparisonText(String text) {
        List<String> requests = new ArrayList<>();
        boolean previousRequested = false;
        for (String clause : SENTENCE_SEPARATORS.split(VERSUS_DOT.matcher(text).replaceAll("vs"))) {
            String candidate = clause.strip();
            Matcher discourse = CONTRASTIVE_CONTINUATION.matcher(candidate);
            if (discourse.lookingAt()) {
                candidate = candidate.substring(discourse.end());
            }
            Matcher cancelled = COMPARISON_NEGATION.matcher(candidate);
            while (cancelled.find()) {
                String tail = candidate.substring(cancelled.end()).stripLeading();
                if (previousRequested && cancelled.start() == 0 && tail.isBlank()) {
                    requests.remove(requests.size() - 1);
                    previousRequested = false;
                }
                Matcher continuation = CONTRASTIVE_CONTINUATION.matcher(tail);
                if (continuation.find()) {
                    candidate = tail.substring(continuation.end()).strip();
                } else if (cancelled.group("redirect") != null || CANCELLATION_LINK.matcher(cancelled.group()).find()) {
                    candidate = tail.strip();
                } else {
                    candidate = "";
                }
                cancelled.reset(candidate);
            }
            previousRequested = requestsComparison(candidate);
            if (previousRequested) {
                requests.add(candidate);
            }
        }
        return String.join(". ", requests);
    }

    private static boolean requestsComparison(String clause) {
        // A bare pair after a redirect can be the subject of an explanation request.
        return REQUEST.matcher(clause).find() || !choicePair(clause).isEmpty() || followsChoice(clause)
                || (!explicitPair(clause).isEmpty()
                        && (!VERSUS.matcher(clause).find() || !REQUEST_CLAUSE.matcher(clause).find()));
    }

    private static List<String> findPair(String text) {
        String sentences = VERSUS_DOT.matcher(text).replaceAll("vs");
        for (String clause : SENTENCE_SEPARATORS.split(sentences)) {
            List<String> pair = explicitPair(clause.strip());
            if (!pair.isEmpty()) {
                return pair;
            }
        }
        List<String> parallel = parallelSubjects(text);
        return parallel.size() >= 2 ? parallel : choicePair(sentences);
    }

    private static boolean comparisonConsumesActiveBody(String active, List<String> operands) {
        if (operands.size() != 2) {
            return false;
        }
        if (parallelSubjects(active, 2).equals(operands)) {
            return true;
        }
        String[] sentences = SENTENCE_SEPARATORS.split(VERSUS_DOT.matcher(active).replaceAll("vs"));
        if (sentences.length != 1) {
            return false;
        }
        String clause = sentences[0].strip();
        // A standalone operator leaves no boundary between a multiword name and trailing prose.
        if (operands.stream().anyMatch(name -> !WORD_PATTERN.matcher(name).matches())) {
            return false;
        }
        Matcher choice = CHOICE.matcher(clause);
        if (choice.find()) {
            String tail = clause.substring(choice.end()).strip();
            Matcher subject = CHOICE.matcher(tail);
            if (subject.lookingAt()) {
                tail = tail.substring(subject.end()).strip();
            }
            return choicePair(clause).equals(operands)
                    && !REQUEST.matcher(clause).region(0, choice.start()).find()
                    && (COMPLETE_CHOICE_PREDICATE.matcher(tail).matches()
                    || (!tail.equals("더") && COMPARATIVE_CHOICE.matcher(tail).matches()));
        }
        if (!explicitPair(clause).equals(operands)) {
            return false;
        }
        Matcher baseline = KO_THAN.matcher(clause);
        if (baseline.matches() && !KO_SUBJECT_THAN.matcher(clause).matches()
                && !VERSUS.matcher(clause).find() && !EN_RELATION.matcher(clause).find()) {
            return parallelSubjects(baseline.group("rest"), 1).equals(List.of(operands.get(1)));
        }
        Matcher head = REQUEST_HEAD.matcher(clause);
        Matcher request = REQUEST.matcher(clause).region(head.lookingAt() ? head.end() : 0, clause.length());
        return !request.find() || request.end() == clause.length();
    }

    private static List<String> choicePair(String text) {
        Matcher choice = CHOICE.matcher(text);
        while (choice.find()) {
            if (!hasComparativeChoiceTail(text, choice.end())) {
                continue;
            }
            int boundary = previousSentenceBoundary(text, choice.start());
            String before = text.substring(boundary + 1, choice.start()).strip().replaceFirst("[,;]+$", "").strip();
            before = ALTERNATIVES.matcher(before).replaceFirst("").strip();
            before = LEADING_EXCEPTION.matcher(before).replaceFirst("");
            before = TRAILING_CHOICE_MARKER.matcher(before).replaceFirst("");
            if (choice.group().startsWith("중")) {
                before = before.replaceFirst("(?:^|\\h+)둘$", "").strip();
            }
            List<String> pair = explicitPair(before);
            if (pair.isEmpty()) {
                pair = splitPair(before, true);
            }
            if (!pair.isEmpty()) {
                return pair;
            }
            if (boundary >= 0 && text.charAt(boundary) == '.' && NAME_PATTERN.matcher(before).matches()
                    && before.equals(entityStem(before))) {
                // The normalizer can turn a newline between bare operands into a period.
                int start = previousSentenceBoundary(text, boundary) + 1;
                String prior = text.substring(start, boundary).strip();
                if (NAME_PATTERN.matcher(prior).matches() && prior.equals(entityStem(prior))) {
                    pair = pair(prior, before);
                    if (!pair.isEmpty()) {
                        return pair;
                    }
                }
            }
            if (before.isEmpty() && choice.group().toLowerCase(Locale.ROOT).startsWith("which")) {
                Matcher end = SENTENCE_SEPARATORS.matcher(text).region(choice.end(), text.length());
                String after = text.substring(choice.end(), end.find() ? end.start() : text.length()).strip();
                pair = splitPair(after.replaceFirst("(?iu)^(?:is|are)\\h+[^,;]+[,;]\\h*", ""), false);
                if (!pair.isEmpty()) {
                    return pair;
                }
            }
        }
        return List.of();
    }

    private static int previousSentenceBoundary(String text, int from) {
        for (int i = from - 1; i >= 0; i--) {
            if (".!?;".indexOf(text.charAt(i)) >= 0) {
                return i;
            }
        }
        return -1;
    }

    private static List<String> explicitPair(String clause) {
        clause = LEADING_EXCEPTION.matcher(clause).replaceFirst("");
        for (Pattern operator : List.of(VERSUS, EN_RELATION)) {
            Matcher split = operator.matcher(clause);
            if (split.find()) {
                return pair(clause.substring(0, split.start()), beforeRequest(clause.substring(split.end())));
            }
        }
        Matcher subjectThan = KO_SUBJECT_THAN.matcher(clause);
        if (subjectThan.matches()) {
            return pair(subjectThan.group("subject"), subjectThan.group("baseline"));
        }
        Matcher koThan = KO_THAN.matcher(clause);
        if (koThan.matches()) {
            List<String> subjects = parallelSubjects(koThan.group("rest"));
            if (subjects.size() == 1) {
                return pair(koThan.group("baseline"), subjects.get(0));
            }
        }
        Matcher enThan = EN_THAN.matcher(clause);
        if (enThan.matches()) {
            return pair(enThan.group("left"), enThan.group("right"));
        }
        Matcher head = REQUEST_HEAD.matcher(clause);
        if (head.find()) {
            return splitPair(beforeRequest(clause.substring(head.end())), false);
        }
        Matcher request = REQUEST.matcher(clause);
        if (request.find()) {
            return splitPair(beforeRequest(clause), false);
        }
        return List.of();
    }

    private static String beforeRequest(String text) {
        Matcher tail = REQUEST.matcher(text);
        if (tail.find()) {
            text = text.substring(0, tail.start()).strip();
            if ((tail.group().startsWith("비교") || tail.group().startsWith("차이"))
                    && KOREAN_CASE_SUFFIX.matcher(text).find()) {
                text = entityStem(text);
            }
        }
        Matcher choice = CHOICE.matcher(text);
        if (choice.find()) {
            text = text.substring(0, choice.start());
        }
        return AXIS_TAIL.matcher(text.strip()).replaceFirst("").replaceFirst("[,;]+$", "").strip();
    }

    private static List<String> splitPair(String text, boolean allowUnjoined) {
        Matcher joined = JOIN.matcher(text);
        if (joined.find()) {
            return pair(text.substring(0, joined.start()), text.substring(joined.end()));
        }
        if (allowUnjoined) {
            // Attached particles are ambiguous outside a comparative choice.
            Matcher alternative = ATTACHED_CHOICE_JOIN.matcher(text);
            if (alternative.find()) {
                return pair(text.substring(0, alternative.start()), text.substring(alternative.end()));
            }
            String[] names = text.split("\\h*\\.\\h*|\\h+");
            if (names.length == 2) {
                return pair(names[0], names[1]);
            }
        }
        return List.of();
    }

    private static List<String> pair(String left, String right) {
        left = left.strip();
        right = right.strip();
        // Explicit operands can be bare names whose final syllable resembles a particle.
        if (left.equalsIgnoreCase(right) || !NAME_PATTERN.matcher(left).matches()
                || !NAME_PATTERN.matcher(right).matches()
                || entityStem(left).equalsIgnoreCase(entityStem(right))) {
            return List.of();
        }
        return List.of(left, right);
    }

    private static String entityStem(String name) {
        String entity = name.strip();
        Matcher suffix = PARTICLE_SUFFIX.matcher(entity);
        if (!suffix.find()) {
            return entity;
        }
        String stem = entity.substring(0, suffix.start());
        char last = stem.charAt(stem.length() - 1);
        if (last >= '가' && last <= '힣') {
            boolean hasFinalConsonant = (last - '가') % 28 != 0;
            return switch (suffix.group()) {
                case "은", "이", "을" -> hasFinalConsonant ? stem : entity;
                case "는", "가", "를" -> hasFinalConsonant ? entity : stem;
                default -> stem;
            };
        }
        return stem;
    }

    private static List<String> parallelSubjects(String text) {
        return parallelSubjects(text, 0);
    }

    private static List<String> parallelSubjects(String text, int requiredClauses) {
        var subjects = new LinkedHashMap<String, String>();
        Matcher clause = PARALLEL_CLAUSE.matcher(text);
        Matcher separator = SEPARATORS.matcher(text);
        int start = 0;
        String firstFrame = null;
        boolean firstHasDegree = false;
        boolean firstHasParticle = false;
        boolean separated = false;
        int clauses = 0;
        int consumed = 0;
        while (clause.region(start, text.length()).lookingAt()) {
            String name = clause.group("name");
            String subject = entityStem(name);
            String frame = predicateFrame(clause.group("predicate"));
            boolean hasDegree = clause.group("degree") != null;
            boolean hasParticle = !name.equals(subject);
            if (!NAME_PATTERN.matcher(subject).matches() || TOPIC_SHIFT.matcher(name).find()) {
                break;
            }
            if (firstFrame == null) {
                firstFrame = frame;
                firstHasDegree = hasDegree;
                firstHasParticle = hasParticle;
            } else if (!firstFrame.equals(frame) && !(firstHasDegree && hasDegree)
                    && !(!separated && firstHasParticle && hasParticle)) {
                break;
            }
            subjects.putIfAbsent(subject.toLowerCase(Locale.ROOT), subject);
            clauses++;
            consumed = clause.end();
            if (!separator.region(consumed, text.length()).lookingAt()) {
                break;
            }
            separated |= !separator.group().isBlank();
            start = separator.end();
            consumed = start;
        }
        if (requiredClauses > 0 && (clauses != requiredClauses || consumed != text.length())) {
            return List.of();
        }
        return List.copyOf(subjects.values());
    }

    private static String predicateFrame(String predicate) {
        String stem = PREDICATE_ENDING.matcher(predicate).replaceFirst("");
        return switch (stem) {
            case "세", "셈", "강한", "강하", "강해" -> "강함";
            case "좋", "좋은", "좋아" -> "선호";
            case "낫", "나은" -> "우위";
            case "우세하", "우세한", "우세해" -> "우세";
            case "유리하", "유리한", "유리해" -> "유리";
            case "빠르", "빠른", "빨라" -> "속도";
            case "싸", "싼", "비싼" -> "가격";
            case "높", "높은", "높아", "낮", "낮은", "낮아" -> "높이";
            default -> stem;
        };
    }

    private static boolean followsChoice(String text) {
        Matcher alternatives = ALTERNATIVES.matcher(text);
        return alternatives.find() && hasComparativeChoiceTail(text, alternatives.end());
    }

    private static boolean hasComparativeChoiceTail(String text, int start) {
        Matcher separator = SENTENCE_SEPARATORS.matcher(text).region(start, text.length());
        int end = separator.find() ? separator.start() : text.length();
        return COMPARATIVE_CHOICE.matcher(text).region(start, end).find();
    }

    private static boolean isCompound(String visible, String active) {
        if (parallelSubjects(active).size() > 1) {
            return true;
        }
        int requests = 0;
        for (String clause : COMPOUND_SEPARATOR.split(visible)) {
            if (REQUEST_CLAUSE.matcher(clause.strip()).find() && ++requests > 1) {
                return true;
            }
        }
        return false;
    }

    private static List<String> axes(String text) {
        Set<String> axes = new LinkedHashSet<>();
        Matcher matcher = AXIS.matcher(text);
        while (matcher.find()) {
            String axis = matcher.group(1).toLowerCase(Locale.ROOT);
            axes.add(switch (axis) {
                case "performance" -> "성능";
                case "strength", "세냐", "셈", "강한가", "강하냐", "강해", "stronger", "strongest" -> "강함";
                case "유리함", "유리한가", "유리하냐", "유리해", "우세함", "우세한가", "우세하냐", "우세해",
                        "advantage" -> "유리";
                case "combat" -> "전투";
                case "configuration", "settings" -> "설정";
                case "speed", "faster" -> "속도";
                case "price", "cheaper" -> "가격";
                case "cost" -> "비용";
                case "accuracy" -> "정확도";
                case "reliability" -> "안정성";
                case "quality" -> "품질";
                case "compatibility" -> "호환성";
                case "efficiency" -> "효율";
                case "weight" -> "무게";
                case "battery" -> "배터리";
                default -> axis;
            });
        }
        return List.copyOf(axes);
    }

    private static Pattern cue(String words) {
        return Pattern.compile("(?iu)" + START + "(" + words + ")" + PARTICLE + "?" + END);
    }

    private record Scope(String domain, String qualifier, String body, boolean hypothetical) {
    }

    public record IntentSignalResult(
            String rawQuery, String normalizedQuery, String domain, boolean comparisonDetected,
            List<String> entities, String conditionQualifier, boolean compound, boolean hasNegationOrException,
            boolean hypotheticalOrQuoted, boolean hasCoreference, boolean hasRecencyCue, boolean hasSpecialInput,
            List<String> comparisonAxes, boolean comparisonCue, boolean comparisonOnly) {
        public IntentSignalResult {
            entities = List.copyOf(entities);
            comparisonAxes = List.copyOf(comparisonAxes);
        }

        public boolean hasStalenessRecheckCue() { return STALENESS_RECHECK.matcher(cueText()).find(); }

        public boolean hasMultiHopRelationCue() { return RELATION_CHAIN.matcher(cueText()).find(); }

        public boolean hasReleaseAvailabilityCue() { return RELEASE_AVAILABILITY.matcher(cueText()).find(); }

        public boolean hasTimeSensitiveFactCue() {
            return TIME_SENSITIVE_FACT.matcher(cueText()).find() || hasReleaseAvailabilityCue();
        }

        public boolean hasTimelessDefinitionCue() {
            return TIMELESS_DEFINITION.matcher(cueText()).find()
                    && !hasRecencyCue && !hasStalenessRecheckCue() && !hasTimeSensitiveFactCue()
                    && !hasMultiHopRelationCue() && !hasPriorEntityAttributeCue();
        }

        public boolean hasFactualLookupCue() { return FACT_LOOKUP.matcher(cueText()).find(); }

        public boolean hasPriorEntityAttributeCue() {
            return PRIOR_ENTITY.matcher(cueText()).find() && ENTITY_ATTRIBUTE.matcher(cueText()).find();
        }

        private String cueText() {
            return cueVisibleText(KoreanQueryNormalizer.normalize(rawQuery));
        }

        public boolean hasExternalComparisonCue() {
            return comparisonCue && (hasFactualLookupCue() || hasRecencyCue || hasTimeSensitiveFactCue()
                    || entities.stream().anyMatch(operand -> NAMED_COMPARISON_OPERAND.matcher(operand).find()));
        }

        /** Whether an attributed passage mentions the attribute asked for in a prior-entity turn. */
        public boolean matchesRequestedAttribute(String passage) {
            if (passage == null || !hasPriorEntityAttributeCue()) return false;
            String normalizedPassage = passage.toLowerCase(Locale.ROOT);
            String query = cueText();
            var subject = NAMED_PRIOR_ATTRIBUTE.matcher(query);
            if (subject.find() && !GENERIC_PRIOR_SUBJECT.matcher(subject.group(1).strip()).matches()
                    && !normalizedPassage.contains(subject.group(1).strip().toLowerCase(Locale.ROOT))) return false;
            var attribute = ENTITY_ATTRIBUTE.matcher(query);
            while (attribute.find()) {
                String term = attribute.group().toLowerCase(Locale.ROOT).replaceAll("\\s+", "");
                if (normalizedPassage.contains(term)) return true;
                if (term.matches("배터리|battery") && Pattern.compile("(?iu)(?:배터리|battery|mAh)").matcher(passage).find()) {
                    return true;
                }
                if (term.matches("용량|capacity") && Pattern.compile("(?iu)(?:용량|capacity|mAh|\\d+\\h*GB\\b)")
                        .matcher(passage).find()) return true;
                if (term.matches("가격|price|pricing") && Pattern.compile("(?iu)(?:가격|pricing|price|\\d+\\s*원|[$€£]\\s*\\d)")
                        .matcher(passage).find()) return true;
            }
            return false;
        }

        public List<String> comparisonOperands() {
            return entities;
        }
    }
}
