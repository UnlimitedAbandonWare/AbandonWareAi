package com.example.lms.service;

import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.util.QueryTypeHeuristics;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 결정론적 후속 발화 주제 인계(carry-over) 헬퍼.
 *
 * <p>{@code ChatWorkflow}의 SELF_ASK 플래너 경로는
 * {@code routingPlanService.planAnchored(finalQuery, carriedSessionSubject, ...)}로
 * Turn 2+ 검색 계획에 직전 토픽을 앵커한다. 그러나 {@code auxLlmDown}·라이트모드·
 * 비-SELF_ASK 모드에서는 {@code planned = List.of(finalQuery)}로 떨어져
 * "그 캐릭터 무기는?" 같은 후속 발화가 Turn 1 주제를 잃는다.</p>
 *
 * <p>이 클래스는 LLM·Spring 의존 없이 순수 정적 규칙으로
 * (1) 후속 발화 감지, (2) 명시적 주제 전환 보호, (3) 실패 센티넬 제외,
 * (4) 이력 토픽 추출, (5) 검색 쿼리/계획 앵커링을 제공해
 * 어떤 실행 모드에서도 동일한 인계 계약을 재사용할 수 있게 한다.</p>
 *
 * <p>이력 포맷은 ChatWorkflow와 동일하게 {@code "User:"}·{@code "Prior user:"}
 * 접두사가 붙은 라인을 사용자 발화로 인정하며, 사용자 발화에서 토픽을 찾지 못하면
 * {@code "Assistant:"} 라인의 마크다운/인용 표식을 정리한 뒤 보조 후보로 활용한다.</p>
 */
public final class FollowUpTopicCarryoverHelper {
    private static final Pattern ORDINAL_REFERENCE = Pattern.compile(
            "^\\s*(?:그\\s*중(?:에서)?\\s*|그\\s*)?(첫|두|[12])\\s*번째\\s*(?:것|거|제품|대상|항목)?(?:의|은|는|을|를|만|도|이|가)?(?:\\s|[?.!]|$)");
    private static final String SUBJECT = "([\\p{L}\\p{N}][\\p{L}\\p{N}+#_.-]{0,63}?)";
    private static final Pattern ORDERED_PAIR = Pattern.compile(
            "^\\s*(?:정정\\s*[:：]?\\s*)?(?:첫|1)\\s*번째(?:는|가)?\\s*[:：]?\\s*" + SUBJECT
            + "\\s*[,，]\\s*(?:두|2)\\s*번째(?:는|가)?\\s*[:：]?\\s*" + SUBJECT
            + "(?:이야|야|입니다|이다)?[.!]?\\s*(?:([^.!?\\n]{1,80}?)(?:을|를)\\s*비교[^.!?\\n]*[.!]?)?\\s*$");
    private static final Pattern COMPARISON_PAIR = Pattern.compile(
            "^\\s*" + SUBJECT + "(?:와|과)\\s*" + SUBJECT + "의\\s+([^.!?\\n]{1,80}?)(?:을|를)\\s*[^.!?\\n]*비교[^.!?\\n]*[.!?]?\\s*$");

    public static boolean isOrdinalReference(String question) {
        return question != null && question.length() <= 240 && ORDINAL_REFERENCE.matcher(question).find()
                && !startsNewTopic(question)
                && !NoEvidenceChatFallback.isExplicitNoAdditionalSearch(question);
    }

    public static String ordinalSubject(String prior, String question) {
        if (prior == null || !isOrdinalReference(question) || prior.length() > 320 || startsNewTopic(prior)) return null;
        var ordinal = ORDINAL_REFERENCE.matcher(question);
        if (!ordinal.find()) return null;
        var pair = ORDERED_PAIR.matcher(prior);
        if (!pair.matches()) {
            pair = COMPARISON_PAIR.matcher(prior);
            if (!pair.matches()) return null;
        }
        if (pair.group(1).equalsIgnoreCase(pair.group(2))) return null;
        String topic = pair.group(3);
        if (topic != null && (topic.contains("번째") || topic.matches(".*(?:과|와)\\s+.*"))) return null;
        String selected = pair.group("첫".equals(ordinal.group(1)) || "1".equals(ordinal.group(1)) ? 1 : 2);
        return topic == null ? selected : selected + " " + topic.strip();
    }


    private FollowUpTopicCarryoverHelper() {
    }

    private static final Pattern QUOTED_PATTERN = Pattern.compile(
            "(?:(?<![\\p{L}\\p{N}])['’]([^'’\\r\\n]+?)['’](?![\\p{L}\\p{N}])"
                    + "|[\"“”]([^\"“”\\r\\n]+?)[\"“”]"
                    + "|`([^`\\r\\n]+?)`)");
    private static final Pattern MODEL_CODE_PATTERN =
            Pattern.compile("(?i)\\b(?:(?:rtx|gtx|rx|arc|ryzen|core|iphone|galaxy|gpt|gemini|claude|cuda)\\s+[a-z0-9-]*\\d[a-z0-9.-]*|[a-z]{1,4}\\d{2,5}[a-z0-9]*|[a-z]{2,5}-[a-z0-9]{2,6}|\\d{3,5}[a-z]{1,4}\\d?[a-z]?)\\b");
    private static final Pattern ACRONYM_PATTERN =
            Pattern.compile("\\b[A-Z]{2,6}\\b");
    private static final Pattern TOKEN_SPLIT = Pattern.compile("\\s+");
    private static final Pattern NON_TOKEN_CHARS =
            Pattern.compile("[^\\p{IsHangul}A-Za-z0-9_+#.-]+");
    private static final Pattern CITATION_LINK_PATTERN =
            Pattern.compile("\\[\\s*(?:[A-Za-z]{1,4}\\d+|\\d+)(?:\\s*,\\s*(?:[A-Za-z]{1,4}\\d+|\\d+))*\\s*]\\([^)\\s]+\\)");
    private static final Pattern MARKDOWN_LINK_PATTERN =
            Pattern.compile("\\[([^\\]]+)]\\([^)\\s]+\\)");
    private static final Pattern CITATION_MARKER_PATTERN =
            Pattern.compile("\\[\\s*(?:[A-Za-z]{1,4}\\d+|\\d+)(?:\\s*,\\s*(?:[A-Za-z]{1,4}\\d+|\\d+))*\\s*]");
    private static final Pattern URL_PATTERN =
            Pattern.compile("(?iu)https?://[^\\s<>]+");
    private static final Pattern CODE_FENCE_PATTERN =
            Pattern.compile("```[A-Za-z0-9_-]*");
    private static final Pattern MARKDOWN_PREFIX_PATTERN =
            Pattern.compile("(?m)^(?:\\s*(?:#{1,6}\\s+|>+\\s*|[-*+]\\s+|\\d+\\.\\s+))+");
    private static final Pattern POSSESSIVE_S_PATTERN =
            Pattern.compile("(?i)(?<=[\\p{L}\\p{N}])['’]s\\b");
    private static final Pattern ENGLISH_PRONOUN_PATTERN = Pattern.compile(
            "(?iu)\\b(it|its|this|that|these|those|they|them|he|she|him|her|the same|former|latter)\\b");
    private static final Pattern ENGLISH_FOLLOWUP_PATTERN = Pattern.compile(
            "(?iu)\\b(what about|how about|and then|what else|tell me more|more about|more details|"
                    + "the same|same one|that one|this one|follow.?up|go on|continue|keep going|"
                    + "give me an example|any examples?|pros and cons|how do i use|how does it work)\\b");
    private static final Pattern PRIOR_EXPLANATION = Pattern.compile(
            "^(?:아까|방금|앞서|이전에?|전에)\\s*(?:설명한|말한|알려준)\\s*(?:내용|부분|것)(?:을|에\\s*대해)?\\s*");
    private static final Pattern ADDITIONAL_SOURCES = Pattern.compile(
            "(?:(?:^|(?<=\\s))(?:추가(?:적인)?\\s*(?:근거(?:와\\s*(?:관련\\s*)?자료)?|자료|출처|정보)(?:를|을)?"
                    + "|(?:관련\\s*)?(?:자료|출처|정보|근거)(?:를|을)?\\s*(?:추가로|더))"
                    + "|^(?:(?:이번(?:에는|엔|에)?|그럼|그러면)\\s*)?공식\\s*(?:문서|자료|출처|원문)"
                    + "(?:\\s*근거)?(?:도|를|을)?)\\s*(?:찾아|검색해|알려|보여)\\s*"
                    + "(?:줘요?|주\\s*세요|줄래요?)[.!?。？！]*$");
    private static final Pattern ANSWER_CONDENSATION = Pattern.compile(
            "^(?:(?:그걸|그거|그것을|이걸|이거|이것을|"
                    + "(?:방금|직전|아까|이전|앞에서|위의?|네가|니가|그)\\s*(?:(?:한|쓴|만든|해\\s*준)\\s*)?"
                    + "(?:답변?|내용|설명|말|문자|문장|문구|글)(?:을|를|만)?)\\s*)?"
                    + "(?:(?:한|두|세|네|다섯|\\d{1,2})\\s*(?:문장|줄)(?:으로|로|만|\\s*이내로)\\s*"
                    + "(?:줄여|요약해|압축해|정리해)"
                    + "|(?:(?:좀|조금)\\s*)?(?:더\\s*)?(?:짧게|간단히|간결하게|절반으로|핵심만)\\s*"
                    + "(?:해|말해|줄여|요약해|압축해|정리해)|요약해|압축해|줄여)"
                    + "\\s*(?:줘요?|주\\s*세요)[.!?。？！]*$");
    private static final Pattern SUBJECTLESS_DETAIL = Pattern.compile(
            "(?iu)^(?:(?:(?:그럼|그러면|더|좀|조금|계속|이어서)\\s*)?(?:(?:좀\\s*더|더|좀)\\s*)?"
                    + "(?:(?:자세히|(?<misspelling>저세히)|상세히|구체적으로)\\s*)?"
                    + "(?:말해|설명해|알려)\\s*(?:봐|줘(?:\\s*(?:봐|요))?|주세요|줄래(?:요)?)"
                    + "|(?:그\\s*)?(?:관계식|수식|공식|기호)(?:의)?\\s*(?:의미|뜻)(?:를|을)?\\s*"
                    + "(?:더\\s*)?(?:(?:자세히|상세히|쉽게)\\s*)?(?:(?<lookup>찾아)|설명해|알려)\\s*(?:줘요?|주세요|줄래요?)"
                    + "|(?:(?:더\\s*)?쉽게\\s*)?(?:예시|예)(?:를)?\\s*들어\\s*(?:쉽게\\s*)?"
                    + "(?:설명해|알려|보여)\\s*(?:줘요?|주세요|줄래요?)"
                    + "|자세히|상세히|구체적으로|좀\\s*더|(?:please\\s+)?tell me more|more details"
                    + "|elaborate(?:\\s+more|\\s+please)?)\\s*[.!?？！]*$");
    private static final Pattern ENGLISH_SHIFT_PATTERN = Pattern.compile(
            "(?iu)\\b(change(?:\\s+the)?\\s+subject|new\\s+topic|different\\s+(?:topic|question|subject)|"
                    + "another\\s+(?:topic|question|subject)|switch\\s+topics?|"
                    + "topic\\s+change|unrelated\\s+question|on\\s+another\\s+note|by\\s+the\\s+way|btw)\\b");
    private static final Pattern KOREAN_BOUNDARY_DEICTIC_PATTERN = Pattern.compile(
            "(?iu)(?<![\\p{L}\\p{N}])(?:(?:그|이|저|해당)\\s+(?:캐릭터|게임|사람|영화|책|제품|부품|설정|코드|에러|오류|문제|방법|기능|라이브러리|프레임워크|모델|알고리즘|원리|예시|개념|기술|도구|명령어|옵션|속성|카드|장치|방식|구조)"
                    + "|그\\s*중에서\\s+|(?:그럼|그러면)\\s+다음(?:은|으로)?[\\s?？.!！。]*$)");
    private static final String KOREAN_COREFERENCE = "(?:(?:아까|방금|앞서|전에)\\s*말한\\s*(?:것|거)"
                    + "|(?:그|이|저)(?:거|것|게|건)(?:은|는|이|가|을|를|의)?"
                    + "|(?:전자|후자)(?:은|는|이|가|을|를|의)?"
                    + "|둘\\s*중(?:\\s*(?:하나|어느|누가|뭐가|무엇이))?"
            + "|두\\s*(?:개|가지)\\s*중|양쪽)";
    private static final Pattern KOREAN_COREFERENCE_FOLLOWUP_PATTERN = Pattern.compile(
            "(?<![\\p{L}\\p{N}_])" + KOREAN_COREFERENCE + "(?![\\p{L}\\p{N}_])");
    private static final Pattern NEGATION_CONNECTOR_PATTERN = Pattern.compile(
            "(?iu)(?:말고|빼고|제외\\s*하고|제외|without\\b|instead\\s+of\\b)");
    private static final Pattern DESCRIPTIVE_PREDICATE_TAIL = Pattern.compile(
            "(?<![\\p{L}\\p{N}_])(?:(?:얼마나|훨씬|아주|매우|더|조금)\\h+)*"
                    + "(?:[가-힣]+적(?:이(?:야|에요|냐|니|죠|다)|인(?:가|지)|일까|입니다)"
                    + "|[가-힣]*(?:해|어때)|(?:좋|높|낮)(?:아|은가|을까|니)"
                    + "|나(?:아|은가|을까)|빠(?:른가|를까|르니)|느(?:려|린가|릴까|리니)|빨라)"
                    + "요?[\\s.!?！。？]*$");
    private static final Pattern UNDERSTANDING_ACKNOWLEDGEMENT = Pattern.compile(
            "^(?:(?:아|오)[\\s,，]+)?(?:그렇구나|그렇군요|이해했어요|이해했습니다)[\\s.!！。]*$");
    private static final Pattern LEADING_UNDERSTANDING = Pattern.compile(
            "^(?:(?:아|오)[\\s,，]+)?(?:그렇구나|그렇군요|이해했어요|이해했습니다)[.!！。,，\\s]+(?=\\S)");
    private static final Pattern REFERENCE_REJECTION = Pattern.compile(
            "^(?:아니(?:요)?[\\s,，]+)?(?:" + KOREAN_COREFERENCE + "|그\\s*(?:방법|선택지|조건))"
                    + "\\h*(?:말고|빼고|제외(?:\\h*하고)?)[\\s.!?！。？]*$");
    // Contrast and replacement language alone ("표 말고 줄글로 바꿔 줘") does not end the topic,
    // whereas explicit conversational topic-reset prefixes ("됐고, 다른 이야기 하자") do.
    private static final Pattern EXPLICIT_TOPIC_RESET = Pattern.compile(
            "(?iu)^(?:(?:됐고[,\\s]+|그건\\s*됐고[,\\s]+|이제\\s*그만\\s*하고[,\\s]+)?"
                    + "(?:(?:새(?:로운)?|다른)\\s+(?:주제|이야기|얘기|질문)|화제\\s+전환"
                    + "|(?:new|different|unrelated)\\s+topic|switch\\s+topics?)"
                    + "(?:(?=$|\\s*[:：,.!?])|\\s*(?:하자|해\\s*보자|할게|물어볼게)(?=$|[\\s:：,.!?]))"
                    + "|(?:아까|이전|앞서)\\h+[^.!?\\n]{1,60}?(?:얘기|이야기|주제)(?:는|를|은|을)?\\h*그만\\h*하고"
                    + "[,，\\h]+(?:지금은|이제는|대신)\\h+"
                    + "|(?:(?:새(?:로운)?|다른)\\s+주제로|주제(?:를)?\\s+바꿔(?:서)?|화제(?:를)?\\s+바꿔(?:서)?)(?=$|[\\s:：,.!?]))");
    private static final Pattern BARE_ELLIPTICAL_FOLLOWUP_PATTERN = Pattern.compile(
            "^[^?!.]{2,20}(?:은|는|도)\\s*\\?+$");
    private static final Pattern BARE_RECOMMENDATION_FOLLOWUP = Pattern.compile(
            "^(?:(?:그럼|그러면)\\s+)?(조합|파티|시너지|무기)(?:은|는|도)?\\s*[?？！!。]*$");
    private static final Pattern BARE_STORY_ATTRIBUTE = Pattern.compile(
            "^(?:(?:그럼|그러면)\\s+)?(?:"
                    + "(?:주인공|원작\\s*(?:작가|저자))(?:은|는|이|가)?\\s+누구(?:야|냐|예요|인가요|인가|니)?"
                    + "|줄거리(?:(?:는|가)?\\s+어떻게\\s+돼(?:요)?|(?:를)?\\s+(?:좀\\s+)?(?:더\\s+)?자세히\\s+알려줘(?:요)?)"
                    + "|원작은\\s+(?:뭐|무엇)(?:야|냐|예요|이에요|인가요)"
                    + "|처음\\s+(?:방영|공개|개봉|연재)\\s*한\\s*(?:게|건|것은)\\s+언제(?:야|냐|예요|인가요|인가|니)?"
                    + "|처음(?:에)?\\s+언제\\s+(?:방영|공개|개봉|연재)\\s*(?:했어(?:요)?|했나요))"
                    + "[\\s.!?！。？]*$");
    private static final Pattern PUNCT_SPLIT_CHECK = Pattern.compile("[,;:()\\[\\]{}/\\\\|]+");
    private static final Pattern TECH_IDENTIFIER_PATTERN = Pattern.compile(
            "(?:^@[A-Za-z_][A-Za-z0-9_]*$|^[a-z]+[A-Z][A-Za-z0-9]*$|^[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*$|"
                    + "^[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+$|^[A-Za-z0-9]+\\.[A-Za-z0-9]+$|^(?:[CcFf]\\+\\+|[CcFf]#|\\.NET)$)");

    /**
     * 실패/빈 본문 센티넬 조각. 이력에 남은 이 문자열을 주제로 오인하면 안 된다.
     * OutputSanitizer.MISSING_BODY_NOTICE, BLANK_FALLBACK,
     * DIAGNOSTICS_REMOVED_FALLBACK, ClaimVerifierService 의 "정보를 찾을 수 없습니다." 계열.
     */
    private static final String[] FAILURE_SENTINEL_FRAGMENTS = {
            "응답 본문을 확보하지 못했습니다",
            "the answer body was blank",
            "answer body was removed while cleaning diagnostics",
            "정보를 찾을 수 없습니다",
            "답변 본문을 확보하지 못했습니다",
            "응답을 생성하지 못했습니다",
            "본문을 확보하지 못했습니다",
    };

    /** 회상/메타 질문(토픽 후보가 아님) 표지 — isRecentHistoryQuestion 의 경량 버전. */
    private static final String[] RECALL_MARKERS = {
            "방금", "이전", "직전", "지난 턴", "지난턴", "앞서", "새로고침", "리로드",
            "what did i", "what i said", "previous message", "last message",
            "previous turn", "last turn", "just said", "did i mention", "repeat what i said",
    };

    /** 명시적 주제 전환 표지. 이 표지가 있으면 기존 토픽을 억지로 붙이지 않는다. */
    private static final String[] TOPIC_SHIFT_MARKERS = {
            "다른 주제", "주제 바꿔", "주제 바꾸", "주제 바꾼", "주제 변경", "주제 전환",
            "다른 얘기", "다른 이야기", "다른 질문", "딴 질문", "딴 얘기", "딴 이야기",
            "새로운 주제", "새 주제", "새로운 질문", "주제를 바꿔", "화제 전환", "화제를 바꿔",
            "다른 거 물어", "다른 것 물어", "그건 그렇고", "그건 그렇구", "그건 됐고",
            "별개로", "말고", "그거 말고", "그건 말고", "이건 말고",
    };

    /** 한국어 지시/재귀 표지 — 후속 발화 신호. */
    private static final String[] DEICTIC_MARKERS = {
            "그거", "그것", "그게", "그건", "그런", "그 ", "이거", "이것", "이게", "이건",
            "저거", "저것", "저게", "저건", "거기", "그곳", "그쪽", "여기", "저기",
            "그 캐릭터", "그 게임", "그 사람", "그 영화", "그 책", "그 제품", "그 부품",
            "그 설정", "그 코드", "그 오류", "그 문제", "그 방법", "방금", "아까", "앞에서",
            "위에서", "그 다음", "그다음", "다음으로", "계속", "이어서", "추가로", "덧붙여",
            "더 알려줘", "더 알려", "또 다른", "또다른", "다른 거", "다른 것",
    };

    /** 접속/연속 표지 — 발화가 이 표지로 시작하면 후속 발화로 간주한다. */
    private static final String[] CONNECTIVE_PREFIXES = {
            "그럼", "그러면", "그렇다면", "그래서", "그런데", "근데", "그리고", "하지만",
            "그래도", "또 ", "또는", "아니 ", "아니면", "혹시", "and ", "so ", "then ",
            "also ", "but ", "however ", "ok so ", "well ",
    };

    /**
     * 주제로 세지 않는 토큰 — 지시어·의문사·도메인 공통 속성명·요청어·잡어.
     * 이 토큰들만으로 이뤄진 발화는 "자체 주제 없음"으로 본다.
     */
    private static final Set<String> NON_TOPIC_TOKENS = new java.util.HashSet<>(java.util.Arrays.asList(
            // deictic / connective
            "그", "이", "저", "해당", "그거", "그것", "그게", "그건", "이거", "이것", "이게", "이건",
            "저거", "저것", "저게", "저건", "거기", "여기", "저기", "그곳", "그쪽", "방금",
            "아까", "앞", "위", "그리고", "그럼", "그러면", "그렇다면", "그래서", "그런데",
            "근데", "하지만", "그래도", "또", "또는", "계속", "이어서", "더", "다음", "그다음",
            "좀", "조금", "다시", "먼저", "우선", "일단",
            "둘", "하나", "전자", "후자", "양쪽", "특정", "각각", "말한", "말했던", "얘기", "이야기",
            "유리", "유리해", "유리한가", "강해", "강한가", "세냐", "셈",
            // question words & interrogative endings
            "뭐", "뭐냐", "뭐야", "뭔데", "뭔가요", "뭔지", "뭐예요", "뭐에요", "뭐죠", "무엇",
            "뭔가", "무슨", "어떤", "어떻게", "어떤가", "어때", "어때요", "어떨까", "왜", "언제",
            "어디", "어디서", "누구", "누구냐", "누구야", "누구인가", "누구인가요", "누구예요",
            "누구인지", "누군가", "누군가요", "누가", "얼마", "얼마나", "몇", "몇개", "가장",
            "최고", "제일", "어느", "좋을까", "좋아", "좋아요", "필요해", "인가요", "인지",
            "있나요", "있어", "되나요", "돼요", "해요", "할까", "쓸까", "쓰나요", "쓰는", "써요",
            "사용해", "사용하나요", "적용해", "동작해", "돌아가",
            // request / meta words
            "알려줘", "알려주", "알려주세요", "설명해줘", "설명해주세요", "설명", "비교해줘", "비교",
            "추천해줘", "추천", "정리해줘", "요약해줘", "요약", "정리", "개요", "핵심", "결론",
            "보여줘", "찾아줘", "말해줘", "말해봐", "확인해줘", "봐줘", "참고",
            "정보", "질문", "답변", "뜻", "의미", "이유", "원인", "배경", "목적", "의도", "결과",
            "때문", "경우", "관련", "대해", "대해서", "대한", "내용", "차이", "차이점", "공통점",
            "장점", "단점", "장단점", "강점", "약점", "한계", "한계점", "주의", "주의점", "주의사항",
            "예시", "예를", "사례", "샘플", "좋은", "나은", "다른", "새로운", "세부", "세부사항",
            "상세", "상세히", "구체적", "구체적으로", "자세히", "궁금", "궁금해",
            "요즘", "최근", "최신", "현재", "지금", "오늘", "어제", "내일", "한국", "국내",
            "조화", "궁합", "시너지", "상성", "권장", "용량", "지원금", "수당", "자격", "요건",
            "조건", "신청", "서류", "기간", "일정", "원리", "작동", "작동원리", "동작", "동작원리",
            "메커니즘", "전파", "속성", "옵션", "매개변수", "파라미터", "인자", "반환값", "리턴값",
            "특성", "특징", "성질", "돌파", "별자리", "운용", "운용법", "효율", "수치", "전용", "대체",
            "대안", "대신", "효과", "영향", "방식", "방식법", "구조", "개념", "기능", "역할", "범위",
            "기준", "비용", "요금", "지원", "발전", "발열", "관리", "유지", "보수", "최적화", "튜닝",
            "디버깅", "해결책", "해결법", "문법", "형태", "형식", "패턴", "기법", "전략", "절차",
            "과정", "단계", "순서", "흐름", "규칙", "제약", "구현", "활용", "활용법", "적용", "적용법",
            "사용법", "사용방법", "쓰는법", "설정법", "설정방법", "유형", "분류",
            // domain-generic attribute nouns (topic modifiers, never the topic itself)
            "캐릭터", "캐릭", "무기", "스킬", "아이템", "장비", "레벨", "퀘스트", "보스", "맵",
            "직업", "클래스", "빌드", "가이드", "공략", "스토리", "세계관", "스탯", "티어",
            "등급", "조합", "덱", "파티", "육성", "뽑기", "가챠", "이벤트", "업데이트",
            "패치", "시즌", "랭크", "랭킹", "게임", "영화", "드라마", "애니", "소설", "책",
            "코드", "예제", "설정", "설치", "버전", "의존성", "테스트", "에러", "오류", "버그",
            "해결", "방법", "문서", "실행", "배포", "프레임워크", "라이브러리",
            "컨트롤러", "서비스", "리포지토리", "엔티티", "빈", "어노테이션",
            "가격", "성능", "사양", "스펙", "온도", "전력", "소음", "드라이버", "호환",
            "업그레이드", "리뷰", "벤치", "벤치마크", "파워", "메인보드", "메모리", "쿨러",
            "케이스", "그래픽카드", "그래픽", "카드", "컴퓨터", "노트북", "스마트폰", "폰",
            "핸드폰", "키보드", "마우스", "모니터", "화면", "디스플레이", "배터리", "충전",
            // misc generic
            "사람", "이름", "종류", "부분", "전부", "모두", "전체", "나머지", "거", "것", "게", "건",
            "중", "안", "속", "때", "후", "전", "쪽", "편", "정도", "쯤", "만큼", "식", "형",
            "날짜", "시간", "연도",
            // english stopwords & generic follow-up/attribute nouns
            "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
            "do", "does", "did", "can", "could", "would", "should", "will", "shall", "may", "might",
            "have", "has", "had", "get", "got",
            "it", "its", "this", "that", "these", "those", "they", "them", "their",
            "he", "she", "his", "her", "you", "your", "we", "our", "us", "my",
            "what", "how", "why", "when", "where", "who", "whose", "whom", "which",
            "and", "or", "of", "for", "to", "in", "on", "at", "by", "from", "with", "into", "about",
            "more", "same", "best", "top", "tell", "me", "please", "explain", "describe", "clarify",
            "give", "show", "list", "configure", "install", "setup", "create", "implement", "fix", "debug",
            "understand", "learn", "continue", "go", "keep", "any", "some", "else", "other", "another",
            "next", "then", "so", "but", "still", "already", "really", "actually", "basically", "simply",
            "specifically", "generally", "usually", "there", "here", "one", "ones", "way", "ways",
            "something", "anything", "everything", "nothing",
            "example", "examples", "sample", "samples", "case", "cases", "use", "used", "using", "usage",
            "work", "works", "working", "happen", "happens", "mean", "means", "meaning",
            "pro", "pros", "con", "cons", "advantage", "advantages", "disadvantage", "disadvantages",
            "benefit", "benefits", "drawback", "drawbacks", "limitation", "limitations", "tradeoff", "tradeoffs",
            "difference", "differences", "compare", "comparison", "versus", "vs", "alternative", "alternatives",
            "detail", "details", "elaborate", "overview", "summary", "reason", "reasons", "cause", "causes",
            "principle", "principles", "concept", "concepts", "feature", "features", "option", "options",
            "syntax", "format", "pattern", "structure", "type", "types", "kind", "kinds",
            "tdp", "vram", "fps", "psu", "rpm"));

    /** 순수 확인/인사 발화는 토픽 인계 대상이 아니다. */
    private static final Set<String> ACKNOWLEDGEMENT_TOKENS = new java.util.HashSet<>(java.util.Arrays.asList(
            "응", "어", "웅", "네", "예", "알겠어", "알겠습니다", "알았어", "고마워", "고맙다",
            "감사", "감사합니다", "오케이", "ok", "okay", "yes", "no", "thanks", "thank",
            "sure", "fine", "좋아", "좋아요", "그래", "아니", "아니요", "맞아", "맞아요"));

    /** 조사 목록 — 긴 것부터 적용한다(아래 PARTICLE 배열은 길이 내림차순 유지). */
    private static final String[] TRAILING_PARTICLES = {
            // 4 chars
            "에서부터", "으로서의", "으로써의",
            // 3 chars
            "으로는", "으로도", "으로의", "으로만", "에서는", "에서의", "에서도", "에게서", "한테서",
            "으로서", "으로써", "까지는", "까지도", "부터는", "부터도", "에게는", "에게도",
            "한테는", "한테도", "라고는", "처럼은", "처럼도", "보다는", "보다도", "이라도", "이라고",
            "이라는", "이라서", "이거나", "이든지", "이었던", "이나마", "조차도", "마저도", "이랑은",
            // 2 chars
            "으로", "에서", "에게", "한테", "부터", "까지", "처럼", "보다", "하고", "이랑",
            "이란", "이나", "이며", "이고", "밖에", "조차", "마저", "라도", "뿐만", "만큼",
            "만이", "만을", "만의", "만은", "대로", "에는", "에도", "에만", "과의", "와의", "랑은",
            // 1 char (배제: -나/-도/-로는 베스나·제도·매크로 등 일반 명사 훼손 방지를 위해 단독 1음절 제거 금지)
            "은", "는", "이", "가", "을", "를", "의", "에", "만", "와", "과", "랑",
    };

    private static final int MAX_HISTORY_TOPIC_CHARS = 60;

    // ---------------------------------------------------------------------
    // Public API
    // ---------------------------------------------------------------------

    /** Whole-message detail request without an explicit topic or additional question. */
    public static boolean isPureElaboration(String query) {
        if (query == null) return false;
        var match = SUBJECTLESS_DETAIL.matcher(query.strip());
        return match.matches() && match.group("lookup") == null;
    }

    /** Whole-message request to shorten the answer without supplying a new subject. */
    public static boolean isAnswerCondensation(String query) {
        return query != null && ANSWER_CONDENSATION.matcher(query.strip()).matches();
    }

    // An explicit lookup keeps the same subject but needs a fresh search.
    private static boolean isSubjectlessDetail(String query) {
        if (query == null) return false;
        String text = query.strip();
        // Topic continuity alone must not authorize reuse of a previous answer's evidence.
        return isAnswerCondensation(text)
                || ADDITIONAL_SOURCES.matcher(text).matches()
                || SUBJECTLESS_DETAIL.matcher(PRIOR_EXPLANATION.matcher(text).replaceFirst("")).matches();
    }

    private static String explicitSourceLookupSubject(String query) {
        var suffix = ADDITIONAL_SOURCES.matcher(query);
        if (!suffix.find() || suffix.start() == 0) return null;
        return extractTokenPhraseTopic(query.substring(0, suffix.start()).strip(), true);
    }

    /** Recognizes the misspelling only within a whole detail command. */
    public static boolean isMisspelledDetailedElaboration(String query) {
        if (query == null) return false;
        var match = SUBJECTLESS_DETAIL.matcher(query.strip());
        return match.matches() && match.group("misspelling") != null;
    }

    /** Prior-turn attribute lookup that may reuse eligible prior evidence; staleness checks are excluded. */
    public static boolean isPriorAttributeFollowUp(String query) {
        var signals = analyzeIntent(stripMarkdownAndCitations(normalize(query)));
        return signals != null && signals.hasPriorEntityAttributeCue() && !signals.hasStalenessRecheckCue();
    }

    static boolean isBareStoryAttributeFollowUp(String query) {
        return BARE_STORY_ATTRIBUTE.matcher(stripMarkdownAndCitations(query)).matches();
    }

    /** Follow-up that asks whether a prior fact is still current and therefore requires fresh evidence. */
    public static boolean isStalenessRecheckFollowUp(String query) {
        var signals = analyzeIntent(stripMarkdownAndCitations(normalize(query)));
        return signals != null && signals.hasStalenessRecheckCue();
    }

    /**
     * 후속/저엔티티 발화 여부를 결정론적으로 판정한다.
     * 지시어·재귀 표지, 접속 접두사, "자체 주제 토큰 부재 + 짧은 질문" 세 신호를 쓴다.
     */
    public static boolean isFollowUpQuery(String query) {
        String text = stripMarkdownAndCitations(normalize(query));
        if (text.isBlank() || isUnderstandingAcknowledgementOnly(text)) {
            return false;
        }
        text = LEADING_UNDERSTANDING.matcher(text).replaceFirst("");
        if (isFailureOrBlankSentinel(text)) {
            return false;
        }
        var intentSignals = analyzeIntent(text);
        if (REFERENCE_REJECTION.matcher(text).matches()) {
            return true;
        }
        if (hasExplicitShiftMarker(text, comparisonTopicText(text, intentSignals))) {
            return false;
        }
        if (explicitSourceLookupSubject(text) != null) {
            return false;
        }
        if (isSubjectlessDetail(text) || (intentSignals != null
                && (intentSignals.hasPriorEntityAttributeCue() || intentSignals.hasStalenessRecheckCue()))) {
            return true;
        }
        String lower = text.toLowerCase(Locale.ROOT);
        if (hasCoreferenceFollowUpSignal(text, intentSignals)
                || containsDeicticFollowUpSignal(lower)) {
            return true;
        }
        if (ENGLISH_PRONOUN_PATTERN.matcher(lower).find()
                || ENGLISH_FOLLOWUP_PATTERN.matcher(lower).find()) {
            return true;
        }
        for (String prefix : CONNECTIVE_PREFIXES) {
            if (lower.startsWith(prefix)) {
                if (QueryTypeHeuristics.isDefinitional(text) && extractStrongNewTopic(text) != null) {
                    return false;
                }
                return true;
            }
        }
        // 자체 주제가 없고 짧은 발화(의문형 포함) 또는 "X은?/X는?/X도?" 형태의 짧은 생략형 질문은 후속 발화로 본다.
        if ((extractOwnTopic(text) == null
                && (text.endsWith("?") || text.length() <= 30 || isInterrogative(text)))
                || BARE_ELLIPTICAL_FOLLOWUP_PATTERN.matcher(text).matches()) {
            return !isAcknowledgement(text);
        }
        return false;
    }

    /**
     * 현재 발화가 인계 주제와 다른 명시적 새 주제를 도입했는지 판정한다.
     * true이면 기존 주제를 검색 계획에 억지로 붙이지 않는다(A2 보호).
     */
    public static boolean hasExplicitTopicShift(String query, String carriedSubject) {
        String text = stripMarkdownAndCitations(normalize(query));
        if (text.isBlank()) {
            return false;
        }
        var intentSignals = analyzeIntent(text);
        String topicText = comparisonTopicText(text, intentSignals);
        if (hasExplicitShiftMarker(text, topicText)) {
            return true;
        }
        String carried = stripMarkdownAndCitations(normalize(carriedSubject));
        if (carried.isBlank()) {
            return false;
        }
        if (isSubjectlessDetail(topicText) || BARE_STORY_ATTRIBUTE.matcher(topicText).matches()
                || containsTopic(topicText, carried)) {
            return false;
        }
        String lookupSubject = explicitSourceLookupSubject(topicText);
        if (lookupSubject != null) {
            return !sameTopic(lookupSubject, carried);
        }
        String strong = extractStrongNewTopic(topicText);
        if (strong != null && !strong.isBlank()) {
            return !sameTopic(strong, carried);
        }
        String lower = text.toLowerCase(Locale.ROOT);
        if ((intentSignals != null
                && (intentSignals.hasPriorEntityAttributeCue() || intentSignals.hasStalenessRecheckCue()))
                || hasCoreferenceFollowUpSignal(text, intentSignals)
                || containsDeicticFollowUpSignal(lower)
                || (BARE_ELLIPTICAL_FOLLOWUP_PATTERN.matcher(text).matches()
                && !QueryTypeHeuristics.isDefinitional(text))) {
            return false;
        }
        if (QueryTypeHeuristics.isDefinitional(topicText)
                || QueryTypeHeuristics.scopedEntityQuestion(topicText) != null) {
            String own = extractOwnTopic(topicText);
            if (own != null && !own.isBlank()) {
                return !sameTopic(own, carried);
            }
        }
        return false;
    }

    private static String comparisonTopicText(String text, QueryIntentSignals.IntentSignalResult intentSignals) {
        if (intentSignals == null || intentSignals.conditionQualifier().isBlank()) {
            return text;
        }
        String qualifier = intentSignals.conditionQualifier();
        String normalized = intentSignals.normalizedQuery();
        String body = removeQualifier(normalized, qualifier);
        if (!body.equals(normalized)) {
            return body;
        }
        // The parser can join a Korean and an English qualifier that occur apart in the query.
        for (int split = qualifier.indexOf(' '); split >= 0; split = qualifier.indexOf(' ', split + 1)) {
            String first = qualifier.substring(0, split);
            String second = qualifier.substring(split + 1);
            String withoutFirst = removeQualifier(normalized, first);
            if (withoutFirst.equals(normalized)) {
                continue;
            }
            String withoutBoth = removeQualifier(withoutFirst, second);
            if (!withoutBoth.equals(withoutFirst) && isExtractedQualifier(first) && isExtractedQualifier(second)) {
                return withoutBoth;
            }
        }
        return text;
    }

    private static String removeQualifier(String text, String qualifier) {
        Matcher match = Pattern.compile("(?<![\\p{L}\\p{N}_])" + Pattern.quote(qualifier) + "(?![\\p{L}\\p{N}_])")
                .matcher(text);
        return match.find() ? (text.substring(0, match.start()) + " " + text.substring(match.end())).strip() : text;
    }

    private static boolean isExtractedQualifier(String text) {
        var intent = analyzeIntent(text);
        return intent != null && text.equals(intent.conditionQualifier());
    }

    /**
     * 명시적 새 주제 전환으로 간주할 만큼 강한 독립 주체(인용어·모델코드·대문자 약어·신규 스코프 엔티티·기술 식별자)만 추출한다.
     * 일반 한단어/속성명("단점", "전파", "속성", "조화" 등)을 새 주제로 오인해 직전 주제를 날리지 않도록 보호한다.
     */
    private static String extractStrongNewTopic(String text) {
        if (text == null || text.isBlank() || isSubjectlessDetail(text)) {
            return null;
        }
        var scoped = QueryTypeHeuristics.scopedEntityQuestion(text);
        if (scoped != null) {
            return clipTopic(scoped.searchTerms());
        }
        String quoted = firstQuotedCandidate(text);
        if (quoted != null) {
            return clipTopic(quoted);
        }
        var model = MODEL_CODE_PATTERN.matcher(text);
        while (model.find()) {
            String hit = model.group().trim();
            if (!hit.isBlank() && !isNonTopicToken(hit)) {
                return hit;
            }
        }
        var acronym = ACRONYM_PATTERN.matcher(text);
        while (acronym.find()) {
            String hit = acronym.group().trim();
            if (!hit.isBlank() && !isNonTopicToken(hit)) {
                return hit;
            }
        }
        if (QueryTypeHeuristics.isDefinitional(text)) {
            String phrase = extractTokenPhraseTopic(text, false);
            if (phrase != null && containsTechnicalIdentifier(phrase)) {
                return phrase;
            }
        }
        return null;
    }

    /**
     * 이력 라인/응답 본문이 실패 또는 빈 본문 센티넬인지 판정한다.
     * null·공백도 센티넬로 취급한다(주제 후보로 쓸 수 없음).
     */
    public static boolean isFailureOrBlankSentinel(String text) {
        if (text == null) {
            return true;
        }
        String trimmed = text.trim();
        if (trimmed.isEmpty()) {
            return true;
        }
        if (isFinalVerificationNotice(trimmed)) return true;
        String lower = trimmed.toLowerCase(Locale.ROOT);
        for (String fragment : FAILURE_SENTINEL_FRAGMENTS) {
            if (lower.contains(fragment.toLowerCase(Locale.ROOT))) {
                return true;
            }
        }
        return false;
    }

    static boolean isFinalVerificationNotice(String text) {
        return NoEvidenceChatFallback.isProvisionalAnswer(text)
                || com.example.lms.orchestration.control.RagControlPresentationBoundary.isClaimSourceHoldNotice(text)
                || text.startsWith("[검증 미완료 · 확인 범위 안내]\n현재 자료로는 질문의 구체적인 사실이나 관계를 확정할 수 없습니다.")
                || text.startsWith("[검증 미완료 · 일반 확인 안내]\n검증 서비스를 이용하지 못해 생성한 설명을 확인하지 못했습니다.")
                || text.startsWith("답변의 주장과 출처를 근거 문장까지 연결해 확인하지 못했습니다. 확인할 항목과 해당 원문 링크를 알려 주시면");
    }

    /**
     * 마크다운 서식(**bold**, `code`, 링크, 제목/인용 접두사)과 출처 마커([D1], [W1])·URL을 제거한다.
     */
    public static String stripMarkdownAndCitations(String text) {
        if (text == null || text.isBlank()) {
            return "";
        }
        String s = CITATION_LINK_PATTERN.matcher(text).replaceAll(" ");
        s = MARKDOWN_LINK_PATTERN.matcher(s).replaceAll("$1");
        s = CITATION_MARKER_PATTERN.matcher(s).replaceAll(" ");
        s = URL_PATTERN.matcher(s).replaceAll(" ");
        s = CODE_FENCE_PATTERN.matcher(s).replaceAll(" ");
        s = MARKDOWN_PREFIX_PATTERN.matcher(s).replaceAll("");
        s = s.replace("**", "").replace("__", "").replace("~~", "").replace("`", "");
        return normalize(s);
    }

    /**
     * 단발 질의에서 핵심 주제(다단어 기술·제품·게임명 포함)를 추출한다. 추출 불가면 null.
     */
    public static String extractTopicFromQuery(String text) {
        return extractOwnTopic(text);
    }

    /**
     * 토큰(또는 조사 제거 후 어간)이 주제가 아닌 지시어·의문사·일반 속성명·요청어인지 판정한다.
     */
    public static boolean isNonTopicToken(String token) {
        if (token == null || token.isBlank()) {
            return true;
        }
        String lower = token.trim().toLowerCase(Locale.ROOT);
        if (NON_TOPIC_TOKENS.contains(lower)) {
            return true;
        }
        String stem = stripTrailingParticles(token.trim()).toLowerCase(Locale.ROOT);
        return stem.isBlank() || NON_TOPIC_TOKENS.contains(stem);
    }

    /**
     * 토큰 끝의 한국어 조사를 보수적으로 제거한다.
     * 나머지가 2자 미만이 되는 축소는 하지 않는다.
     * 비한국어 토큰(영문·숫자)에 붙은 조사도 제거한다("RTX를" -> "RTX").
     */
    public static String stripTrailingParticles(String token) {
        if (token == null) {
            return "";
        }
        String current = token.trim();
        if (current.length() <= 2) {
            return current;
        }
        for (String particle : TRAILING_PARTICLES) {
            if (current.length() - particle.length() < 2) {
                continue;
            }
            if (current.endsWith(particle)) {
                return current.substring(0, current.length() - particle.length());
            }
        }
        return current;
    }

    /**
     * 이력 라인 목록에서 가장 최근의 유효한 토픽을 추출한다.
     * 최신→과거 순으로 스캔하며 빈 라인, 실패 센티넬, 모델 메타데이터, 현재 발화 에코,
     * 회상/메타 질문, 순수 확인 발화는 건너뛴다. 사용자 발화를 우선하되,
     * 사용자 발화에서 주제를 얻지 못했거나 주제 전환 경계 직후에 어시스턴트 답변이 주제를
     * 명시한 경우 마크다운/인용 표식을 제거한 어시스턴트 라인을 보조 후보로 사용한다.
     *
     * @param historyLines {@code "User:"}/{@code "Prior user:"}/{@code "Assistant:"} 등 역할 접두사가
     *                     붙은 이력 라인(접두사 없는 라인은 사용자 발화로 간주)
     * @param currentQuery 현재 사용자 발화(에코 스킵용)
     */
    public static String extractTopicFromHistory(List<String> historyLines, String currentQuery) {
        if (historyLines == null || historyLines.isEmpty()) {
            return null;
        }
        String current = normalizeCompare(stripMarkdownAndCitations(currentQuery));
        String pendingAssistantTopic = null;
        for (int i = historyLines.size() - 1; i >= 0; i--) {
            String rawLine = historyLines.get(i);
            if (rawLine == null || rawLine.isBlank() || isModelMetadataLine(rawLine)) {
                continue;
            }
            String assistantContent = assistantContentFromHistoryLine(rawLine);
            if (assistantContent != null) {
                if (pendingAssistantTopic == null
                        && !isFailureOrBlankSentinel(assistantContent)
                        && !isModelMetadataLine(assistantContent)) {
                    String cleanedAssistant = stripMarkdownAndCitations(assistantContent);
                    if (!cleanedAssistant.isBlank()) {
                        String assistantTopic = extractOwnTopic(cleanedAssistant);
                        if (assistantTopic != null && !assistantTopic.isBlank()) {
                            pendingAssistantTopic = assistantTopic;
                        }
                    }
                }
                continue;
            }
            String content = userContentFromHistoryLine(rawLine);
            if (content == null || content.isBlank()) {
                continue;
            }
            if (isFailureOrBlankSentinel(content) || isModelMetadataLine(content)) {
                continue;
            }
            String cleanedUser = stripMarkdownAndCitations(content);
            if (cleanedUser.isBlank()) {
                continue;
            }
            if (!current.isBlank() && normalizeCompare(cleanedUser).equals(current)) {
                continue;
            }
            if (isRecallOrMetaQuestion(cleanedUser) || isAcknowledgement(cleanedUser)
                    || isSubjectlessDetail(cleanedUser)) {
                continue;
            }
            if (hasExplicitShiftMarker(cleanedUser)) {
                String shiftedTopic = extractOwnTopic(cleanedUser);
                if (shiftedTopic != null && !shiftedTopic.isBlank()) {
                    return shiftedTopic;
                }
                return pendingAssistantTopic;
            }
            String topic = extractOwnTopic(cleanedUser);
            if (topic != null && !topic.isBlank()) {
                return topic;
            }
        }
        return pendingAssistantTopic;
    }

    /**
     * 검색 계획 앵커에 쓸 실효 인계 주제를 해석한다.
     *
     * <ol>
     *   <li>{@code currentTurnSubject}가 있으면 그것이 우선(현재 턴 주제 존재).</li>
     *   <li>현재 발화가 공백/센티넬/순수 확인이면 인계 없음(null).</li>
     *   <li>유효 인계 후보 = {@code priorCarriedSubject}(유효 시) 또는 이력 추출 결과.</li>
     *   <li>후보에 대해 {@link #hasExplicitTopicShift}가 true면 null — 새 주제를 보호.</li>
     *   <li>그 외엔 후보를 반환(후속 발화든 주제 없는 발화든 검색 앵커로 사용 가능).</li>
     * </ol>
     *
     * @param userQuery            현재 사용자 발화
     * @param currentTurnSubject   현재 턴에 이미 해석된 주제(없으면 null/공백)
     * @param recentHistoryLines   이력 라인 목록({@link #extractTopicFromHistory} 계약)
     * @param priorCarriedSubject  이전에 계산된 인계 주제 힌트(없으면 null/공백)
     */
    public static String resolveEffectiveCarrySubject(
            String userQuery,
            String currentTurnSubject,
            List<String> recentHistoryLines,
            String priorCarriedSubject) {
        if (REFERENCE_REJECTION.matcher(stripMarkdownAndCitations(normalize(userQuery))).matches()) {
            return null;
        }
        var correction = com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(userQuery);
        if (correction != null && !isCoreferentialCorrection(correction)) {
            String prior = priorCarriedSubject == null || priorCarriedSubject.isBlank()
                    ? extractTopicFromHistory(recentHistoryLines, userQuery) : priorCarriedSubject;
            if (prior != null && !containsTopic(prior, correction.excluded())) {
                return null;
            }
            return correction.subject();
        }
        if (currentTurnSubject != null && !currentTurnSubject.isBlank()
                && !isFailureOrBlankSentinel(currentTurnSubject)
                && !ADDITIONAL_SOURCES.matcher(stripMarkdownAndCitations(normalize(userQuery))).matches()) {
            return currentTurnSubject.trim();
        }
        if (userQuery == null || userQuery.isBlank()
                || isFailureOrBlankSentinel(userQuery) || isAcknowledgement(userQuery)) {
            return null;
        }
        String candidate = recentUserCorrection(recentHistoryLines, userQuery);
        if (candidate == null && priorCarriedSubject != null && !priorCarriedSubject.isBlank()
                && !isFailureOrBlankSentinel(priorCarriedSubject)) {
            candidate = priorCarriedSubject.trim();
        }
        if (candidate == null) {
            candidate = extractTopicFromHistory(recentHistoryLines, userQuery);
        }
        if (candidate == null || candidate.isBlank()) {
            return null;
        }
        if (hasExplicitTopicShift(userQuery, candidate)) {
            return null;
        }
        return candidate;
    }

    public static final int SUBJECT_HISTORY_MESSAGE_LIMIT = 5;
    private static final Pattern SESSION_ALIAS_DECLARATION = Pattern.compile(
            "^이\\s*대화(?:에서는|에선|에서)\\s+(?<target>[\\p{L}\\p{N}·+.#_-]{2,40}?)(?:을|를)"
                    + "\\s+(?<alias>[A-Za-z])(?:이라고|라고)\\s+부를게(?:요)?[.!?。？！]*$");
    private static final Pattern SESSION_ALIAS_REFERENCE = Pattern.compile(
            "^(?<alias>[A-Za-z])\\s+(?<request>(?:(?:조합|시너지|파티)(?:[은는이가을를]|\\b)[^\\r\\n]{0,60}"
                    + "|무기(?:는|가)?\\s*[?？！!。]*))$");

    public static boolean isSessionAliasReference(String query) {
        return query != null && SESSION_ALIAS_REFERENCE.matcher(query.strip()).matches();
    }

    public static boolean isSessionAliasDeclaration(String query) {
        return query != null && SESSION_ALIAS_DECLARATION.matcher(query.strip()).matches();
    }

    /** Resolve an explicitly declared alias against the supplied session's user history. */
    public static String resolveSessionAlias(List<String> historyLines, String query) {
        if (historyLines == null || query == null) return null;
        var reference = SESSION_ALIAS_REFERENCE.matcher(query.strip());
        if (!reference.matches()) return null;
        for (int i = historyLines.size() - 1; i >= 0; i--) {
            String line = historyLines.get(i);
            if (line == null || !line.stripLeading().regionMatches(true, 0, "User:", 0, 5)) continue;
            String content = userContentFromHistoryLine(line);
            var declaration = SESSION_ALIAS_DECLARATION.matcher(stripMarkdownAndCitations(content));
            if (declaration.matches() && declaration.group("alias").equalsIgnoreCase(reference.group("alias"))) {
                return declaration.group("target");
            }
        }
        return null;
    }

    public static String sessionAliasSearchQuery(String query, String target) {
        var reference = SESSION_ALIAS_REFERENCE.matcher(query.strip());
        if (!reference.matches()) return query;
        String request = reference.group("request");
        return target + (request.startsWith("무기") ? "의 " : " ") + request;
    }

    /** Finds a user correction unless a newer turn establishes another topic. */
    public static String recentUserCorrection(List<String> historyLines, String currentQuery) {
        var subject = recentUserSubject(historyLines, currentQuery, false);
        return subject == null ? null : subject.name();
    }

    public static QueryTypeHeuristics.ScopedEntity recentRecommendationSubject(
            List<String> historyLines, String currentQuery) {
        if (currentQuery == null || !BARE_RECOMMENDATION_FOLLOWUP.matcher(currentQuery.strip()).matches()) return null;
        return recentUserSubject(historyLines, currentQuery, true);
    }

    private static QueryTypeHeuristics.ScopedEntity recentUserSubject(
            List<String> historyLines, String currentQuery, boolean includeRecommendation) {
        if (historyLines == null) return null;
        String current = normalizeCompare(stripMarkdownAndCitations(currentQuery));
        for (int i = historyLines.size() - 1; i >= 0; i--) {
            String content = userContentFromHistoryLine(historyLines.get(i));
            if (content == null || content.isBlank() || isFailureOrBlankSentinel(content)) continue;
            String cleaned = stripMarkdownAndCitations(content);
            if (normalizeCompare(cleaned).equals(current) || isRecallOrMetaQuestion(cleaned)
                    || isAcknowledgement(cleaned) || isSubjectlessDetail(cleaned)) continue;
            var correction = QueryTypeHeuristics.explicitSubjectCorrection(cleaned);
            if (correction != null && !isCoreferentialCorrection(correction)) {
                return new QueryTypeHeuristics.ScopedEntity("", correction.subject());
            }
            var recommendation = QueryTypeHeuristics.recommendationEntityQuestion(cleaned);
            if (recommendation != null) return includeRecommendation ? recommendation.subject() : null;
            if (QueryTypeHeuristics.scopedEntityQuestion(cleaned) != null
                    || QueryTypeHeuristics.unqualifiedDefinitionName(cleaned) != null
                    || hasExplicitShiftMarker(cleaned) || !isFollowUpQuery(cleaned)
                    || (includeRecommendation && !BARE_RECOMMENDATION_FOLLOWUP.matcher(cleaned).matches())) return null;
        }
        return null;
    }

    static QueryTypeHeuristics.RecommendationQuestion bindRecommendationFollowUp(
            String currentQuery, QueryTypeHeuristics.ScopedEntity subject) {
        if (currentQuery == null || subject == null) return null;
        var match = BARE_RECOMMENDATION_FOLLOWUP.matcher(currentQuery.strip());
        if (!match.matches()) return null;
        String facet = "무기".equals(match.group(1)) ? "무기" : "조합";
        return new QueryTypeHeuristics.RecommendationQuestion(subject, facet);
    }

    /**
     * 쿼리가 주제를 아직 포함하지 않으면 {@code "주제 + ' ' + 쿼리"}로 앵커한다.
     * QueryHygieneFilter.sanitizeAnchored의 접두(prefix) 규약과 동일하다.
     * 주제가 공백이거나 이미 포함돼 있으면 원문을 그대로 반환한다.
     */
    public static String anchorFollowUpQuery(String query, String subject) {
        if (query == null) {
            return null;
        }
        String base = query.trim();
        String anchor = normalize(subject);
        if (base.isEmpty() || anchor.isBlank()) {
            return base.isEmpty() ? base : base;
        }
        if (containsTopic(base, anchor)) {
            return base;
        }
        return (anchor + " " + base).trim();
    }

    /**
     * 계획 쿼리 목록이 최소 1개의 앵커된 쿼리를 갖도록 보장한다.
     * auxLlmDown/라이트모드에서 {@code planned = List.of(finalQuery)}로 떨어진 경우를
     * 복구하는 용도다. 규칙:
     * <ul>
     *   <li>주제 공백이면 입력 계획을 그대로 cap까지 반환(앵커 강제 없음).</li>
     *   <li>각 계획 항목은 {@link #anchorFollowUpQuery}로 앵커하고 중복 제거.</li>
     *   <li>결과가 비거나 userQuery가 빠졌으면 앵커된 userQuery를 선두에 둔다.</li>
     *   <li>cap은 최소 1로 보정한다.</li>
     * </ul>
     */
    public static List<String> ensureAnchoredPlan(
            List<String> planned,
            String userQuery,
            String subject,
            int cap) {
        int limit = Math.max(1, cap);
        String anchor = normalize(subject);
        Set<String> result = new LinkedHashSet<>();
        if (anchor.isBlank()) {
            if (planned != null) {
                for (String item : planned) {
                    if (item != null && !item.isBlank()) {
                        result.add(item.trim());
                    }
                    if (result.size() >= limit) {
                        break;
                    }
                }
            }
            if (result.isEmpty() && userQuery != null && !userQuery.isBlank()) {
                result.add(userQuery.trim());
            }
            return new ArrayList<>(result).subList(0, Math.min(result.size(), limit));
        }
        String anchoredQuery = anchorFollowUpQuery(userQuery, anchor);
        if (anchoredQuery != null && !anchoredQuery.isBlank()) {
            result.add(anchoredQuery);
        }
        if (planned != null) {
            for (String item : planned) {
                String anchored = anchorFollowUpQuery(item, anchor);
                if (anchored != null && !anchored.isBlank()) {
                    result.add(anchored);
                }
            }
        }
        List<String> out = new ArrayList<>(result);
        return out.size() > limit ? out.subList(0, limit) : out;
    }

    // ---------------------------------------------------------------------
    // Internal helpers
    // ---------------------------------------------------------------------

    /**
     * 발화에서 "자체 주제" 후보를 추출한다. 인용구 > 모델코드/알파뉴메릭 >
     * 다단어 기술/제품/게임명(조사 경계 준수) > 대문자 약어 순으로 본다.
     * 지시어·의문사·도메인 공통 속성명·요청어는 주제로 세지 않는다.
     */
    static String extractOwnTopic(String text) {
        if (text == null || text.isBlank()) {
            return null;
        }
        String work = stripMarkdownAndCitations(normalize(text));
        if (work.isBlank() || isSubjectlessDetail(work) || isAcknowledgement(work)
                || BARE_STORY_ATTRIBUTE.matcher(work).matches()) {
            return null;
        }
        String lookupSubject = explicitSourceLookupSubject(work);
        if (lookupSubject != null) {
            return lookupSubject;
        }
        var correction = com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(work);
        if (correction != null && !isCoreferentialCorrection(correction)) {
            return correction.subject();
        }
        var recommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(work);
        if (recommendation != null) {
            return recommendation.subject().name();
        }
        String comparisonTopic = extractComparisonTopic(work);
        if (comparisonTopic != null) {
            return comparisonTopic;
        }
        String quoted = firstQuotedCandidate(text);
        if (quoted != null) {
            return clipTopic(quoted);
        }
        var model = MODEL_CODE_PATTERN.matcher(work);
        while (model.find()) {
            String hit = model.group().trim();
            if (!hit.isBlank() && !isNonTopicToken(hit)) {
                return clipTopic(hit);
            }
        }
        String phrase = extractTokenPhraseTopic(work, true);
        if (phrase != null && !phrase.isBlank()) {
            return phrase;
        }
        var acronym = ACRONYM_PATTERN.matcher(work);
        while (acronym.find()) {
            String hit = acronym.group().trim();
            if (!hit.isBlank() && !isNonTopicToken(hit)) {
                return hit;
            }
        }
        return null;
    }

    private static String extractTokenPhraseTopic(String text, boolean allowAnyValidPhrase) {
        String normalized = POSSESSIVE_S_PATTERN.matcher(text).replaceAll("");
        String segmented = PUNCT_SPLIT_CHECK.matcher(normalized).replaceAll(" \u0000 ");
        String[] rawTokens = TOKEN_SPLIT.split(segmented.trim());
        List<String> parts = new ArrayList<>(4);
        int totalLength = 0;
        for (String piece : rawTokens) {
            if (piece == null || piece.isBlank()) {
                continue;
            }
            if ("\u0000".equals(piece)) {
                if (!parts.isEmpty()) {
                    break;
                }
                continue;
            }
            String token = cleanTokenPiece(piece);
            if (token.isEmpty()) {
                if (!parts.isEmpty()) {
                    break;
                }
                continue;
            }
            boolean endedSentenceClause = hasTrailingClausePunctuation(piece);
            if (token.startsWith("@") && token.length() > 1) {
                token = token.substring(1);
            }
            if (NON_TOPIC_TOKENS.contains(token.toLowerCase(Locale.ROOT))) {
                if (!parts.isEmpty()) {
                    break;
                }
                continue;
            }
            String stem = stripTrailingParticles(token);
            boolean hadParticle = !stem.equals(token);
            if (stem.startsWith("@") && stem.length() > 1) {
                stem = stem.substring(1);
            }
            if (stem.isBlank() || NON_TOPIC_TOKENS.contains(stem.toLowerCase(Locale.ROOT))) {
                if (!parts.isEmpty()) {
                    break;
                }
                continue;
            }
            if (isPureNumericVersion(stem)) {
                if (!parts.isEmpty()) {
                    parts.add(stem);
                    totalLength += stem.length() + 1;
                    if (hadParticle || endedSentenceClause || parts.size() >= 4 || totalLength >= 45) {
                        break;
                    }
                    continue;
                }
                continue;
            }
            if (stem.length() < 2) {
                if (!parts.isEmpty()) {
                    break;
                }
                continue;
            }
            parts.add(stem);
            totalLength += stem.length() + (parts.size() > 1 ? 1 : 0);
            if (hadParticle || endedSentenceClause || parts.size() >= 4 || totalLength >= 45) {
                break;
            }
        }
        if (parts.isEmpty()) {
            return null;
        }
        String joined = clipTopic(String.join(" ", parts));
        if (!allowAnyValidPhrase && parts.size() == 1 && !containsTechnicalIdentifier(joined)) {
            return null;
        }
        return joined;
    }

    private static String cleanTokenPiece(String raw) {
        String s = NON_TOKEN_CHARS.matcher(raw).replaceAll("");
        while (!s.isEmpty() && (s.endsWith(".") || s.endsWith("-") || s.endsWith("_"))) {
            s = s.substring(0, s.length() - 1);
        }
        while (s.startsWith("-") || s.startsWith("_")) {
            s = s.substring(1);
        }
        return s;
    }

    private static boolean hasTrailingClausePunctuation(String raw) {
        if (raw == null || raw.isEmpty()) {
            return false;
        }
        char last = raw.charAt(raw.length() - 1);
        return last == '.' || last == '?' || last == '!' || last == '？' || last == '！'
                || last == ',' || last == ';';
    }

    private static boolean isPureNumericVersion(String token) {
        return token.matches("\\d{1,3}(?:\\.\\d{1,3}){0,2}");
    }

    private static boolean containsTechnicalIdentifier(String phrase) {
        if (phrase == null || phrase.isBlank()) {
            return false;
        }
        for (String tok : TOKEN_SPLIT.split(phrase.trim())) {
            if (TECH_IDENTIFIER_PATTERN.matcher(tok).matches()
                    || ACRONYM_PATTERN.matcher(tok).matches()
                    || MODEL_CODE_PATTERN.matcher(tok).matches()) {
                return true;
            }
        }
        return false;
    }

    private static String firstQuotedCandidate(String text) {
        Matcher m = QUOTED_PATTERN.matcher(text);
        while (m.find()) {
            String candidate = null;
            for (int g = 1; g <= m.groupCount(); g++) {
                String grp = m.group(g);
                if (grp != null && !grp.isBlank()) {
                    candidate = grp.trim();
                    break;
                }
            }
            if (candidate == null) {
                continue;
            }
            if (candidate.startsWith("@") && candidate.length() > 1 && !candidate.contains(" ")) {
                candidate = candidate.substring(1);
            }
            if (candidate.length() < 2 || candidate.length() > 50
                    || isFailureOrBlankSentinel(candidate)
                    || TOKEN_SPLIT.split(candidate).length > 5) {
                continue;
            }
            boolean hasTopicWord = false;
            for (String w : TOKEN_SPLIT.split(candidate)) {
                if (!isNonTopicToken(cleanTokenPiece(w))) {
                    hasTopicWord = true;
                    break;
                }
            }
            if (hasTopicWord) {
                return candidate;
            }
        }
        return null;
    }

    private static String extractComparisonTopic(String text) {
        var intentSignals = analyzeIntent(text);
        if (intentSignals == null || !intentSignals.comparisonDetected()
                || intentSignals.comparisonOperands().size() < 2) {
            return null;
        }
        LinkedHashSet<String> parts = new LinkedHashSet<>();
        addComparisonPart(parts, intentSignals.domain());
        for (String entity : intentSignals.comparisonOperands()) {
            addComparisonPart(parts, entity);
        }
        if (parts.size() < 2) {
            return null;
        }
        return clipTopic(String.join(" ", parts));
    }

    private static void addComparisonPart(Set<String> parts, String value) {
        if (value == null || value.isBlank()) {
            return;
        }
        String cleaned = normalize(stripMarkdownAndCitations(value));
        if (cleaned.isBlank() || isNonTopicToken(cleaned)) {
            return;
        }
        for (String existing : parts) {
            if (existing.equalsIgnoreCase(cleaned)) {
                return;
            }
        }
        parts.add(cleaned);
    }

    private static boolean hasExplicitShiftMarker(String text) {
        return hasExplicitShiftMarker(text, comparisonTopicText(text, analyzeIntent(text)));
    }

    private static boolean hasExplicitShiftMarker(String text, String topicText) {
        if (text == null || text.isBlank()) {
            return false;
        }
        String lower = text.toLowerCase(Locale.ROOT);
        for (String marker : TOPIC_SHIFT_MARKERS) {
            if (!isNegationShiftMarker(marker) && lower.contains(marker)) {
                return true;
            }
        }
        return startsNewTopic(text) || REFERENCE_REJECTION.matcher(text).matches()
                || ENGLISH_SHIFT_PATTERN.matcher(lower).find()
                || hasExplicitEntityNegation(topicText);
    }

    private static boolean isNegationShiftMarker(String marker) {
        return marker.contains("말고") || marker.contains("빼고") || marker.contains("제외");
    }

    private static boolean hasExplicitEntityNegation(String text) {
        if (text == null || text.isBlank()) {
            return false;
        }
        var correction = QueryTypeHeuristics.explicitSubjectCorrection(text);
        if (correction != null && !isCoreferentialCorrection(correction)) {
            return true;
        }
        Matcher matcher = NEGATION_CONNECTOR_PATTERN.matcher(text);
        while (matcher.find()) {
            String before = text.substring(Math.max(0, matcher.start() - 80), matcher.start());
            String after = text.substring(matcher.end(), Math.min(text.length(), matcher.end() + 100));
            if (containsExplicitEntityNearNegation(before)
                    || containsExplicitEntityNearNegation(after)) {
                return true;
            }
        }
        return false;
    }

    private static boolean isCoreferentialCorrection(QueryTypeHeuristics.SubjectCorrection correction) {
        return correction != null
                && isCoreferencePlaceholder(correction.subject())
                && isCoreferencePlaceholder(correction.excluded());
    }

    private static boolean isCoreferencePlaceholder(String value) {
        if (value == null || value.isBlank()) {
            return false;
        }
        String cleaned = stripMarkdownAndCitations(value);
        String stem = stripTrailingParticles(cleanTokenPiece(cleaned));
        return KOREAN_COREFERENCE_FOLLOWUP_PATTERN.matcher(stem).matches()
                || "former".equalsIgnoreCase(stem) || "latter".equalsIgnoreCase(stem);
    }

    private static boolean containsExplicitEntityNearNegation(String fragment) {
        String cleaned = stripMarkdownAndCitations(fragment);
        if (cleaned.isBlank()) {
            return false;
        }
        String withoutCoreference = KOREAN_COREFERENCE_FOLLOWUP_PATTERN.matcher(cleaned).replaceAll(" ");
        // Treat a clause-final predicate as descriptive when the subject is a reference.
        if (KOREAN_COREFERENCE_FOLLOWUP_PATTERN.matcher(cleaned.stripLeading()).lookingAt()) {
            withoutCoreference = DESCRIPTIVE_PREDICATE_TAIL.matcher(withoutCoreference).replaceFirst("");
        }
        for (String raw : TOKEN_SPLIT.split(withoutCoreference)) {
            String token = cleanTokenPiece(raw);
            if (token.isBlank()) {
                continue;
            }
            String stem = stripTrailingParticles(token);
            if (stem.startsWith("@") && stem.length() > 1) {
                stem = stem.substring(1);
            }
            if (stem.length() < 2 || isNonTopicToken(stem)
                    || KOREAN_COREFERENCE_FOLLOWUP_PATTERN.matcher(stem).matches()) {
                continue;
            }
            return true;
        }
        return false;
    }

    private static boolean hasCoreferenceFollowUpSignal(
            String text, QueryIntentSignals.IntentSignalResult intentSignals) {
        return (intentSignals != null && intentSignals.hasCoreference())
                || (text != null && KOREAN_COREFERENCE_FOLLOWUP_PATTERN.matcher(text).find());
    }

    private static QueryIntentSignals.IntentSignalResult analyzeIntent(String text) {
        if (text == null || text.isBlank()) {
            return null;
        }
        try {
            return QueryIntentSignals.analyze(text);
        } catch (RuntimeException ex) {
            return null;
        }
    }

    private static boolean containsDeicticFollowUpSignal(String lower) {
        for (String marker : DEICTIC_MARKERS) {
            if (lower.contains(marker)) {
                return true;
            }
        }
        return KOREAN_BOUNDARY_DEICTIC_PATTERN.matcher(lower).find();
    }

    private static boolean isModelMetadataLine(String line) {
        return line != null && line.contains("?MODEL?");
    }

    private static String assistantContentFromHistoryLine(String line) {
        if (line == null) {
            return null;
        }
        String t = line.trim();
        for (String role : new String[] {"Assistant:", "Prior assistant:", "Bot:", "Model:", "AI:"}) {
            if (t.regionMatches(true, 0, role, 0, role.length())) {
                return t.substring(role.length()).trim();
            }
        }
        return null;
    }

    /**
     * "User:"/"Prior user:" 접두사가 붙은 라인의 사용자 본문을 반환한다.
     * 다른 역할 접두사 라인은 null, 접두사 없는 라인은 사용자 본문으로 간주한다.
     */
    static String userContentFromHistoryLine(String line) {
        if (line == null) {
            return null;
        }
        String t = line.trim();
        if (t.isEmpty()) {
            return null;
        }
        for (String prefix : new String[] {"User:", "Prior user:", "Opening request:", "Later user instruction:"}) {
            if (t.regionMatches(true, 0, prefix, 0, prefix.length())) {
                return t.substring(prefix.length()).trim();
            }
        }
        for (String role : new String[] {
                "Assistant:", "Prior assistant:", "System:", "Bot:", "Model:", "AI:",
                "Quoted prior summary:", "Quoted recent voice", "Active topic."
        }) {
            if (t.regionMatches(true, 0, role, 0, role.length())) {
                return null;
            }
        }
        return t;
    }

    private static boolean isRecallOrMetaQuestion(String content) {
        String lower = normalize(content).toLowerCase(Locale.ROOT);
        if (lower.isBlank()) {
            return false;
        }
        for (String marker : RECALL_MARKERS) {
            if (lower.contains(marker)) {
                return true;
            }
        }
        return false;
    }

    private static boolean isAcknowledgement(String text) {
        if (isUnderstandingAcknowledgementOnly(text)) {
            return true;
        }
        String cleaned = NON_TOKEN_CHARS.matcher(normalize(text)).replaceAll(" ").trim();
        if (cleaned.isEmpty()) {
            return true;
        }
        for (String raw : TOKEN_SPLIT.split(cleaned)) {
            String token = stripTrailingParticles(raw).toLowerCase(Locale.ROOT);
            if (token.length() < 1 || !ACKNOWLEDGEMENT_TOKENS.contains(token)) {
                // 하나라도 확인 어휘가 아니면 순수 확인이 아니다.
                if (!token.isBlank()) {
                    return false;
                }
            }
        }
        return true;
    }

    public static boolean isUnderstandingAcknowledgementOnly(String text) {
        return UNDERSTANDING_ACKNOWLEDGEMENT.matcher(normalize(text)).matches();
    }

    public static boolean startsNewTopic(String text) {
        return text != null && EXPLICIT_TOPIC_RESET.matcher(
                LEADING_UNDERSTANDING.matcher(text.stripLeading()).replaceFirst("")).find();
    }

    public static boolean isStandaloneTopicChange(String text, String priorDefinitionTopic) {
        return text != null && priorDefinitionTopic != null && QueryTypeHeuristics.isDefinitional(text)
                && !isFollowUpQuery(text) && hasExplicitTopicShift(text, priorDefinitionTopic);
    }

    private static boolean isInterrogative(String text) {
        String t = normalize(text);
        return t.endsWith("?") || t.endsWith("니") || t.endsWith("까") || t.endsWith("나요")
                || t.endsWith("요") || t.endsWith("임") || t.endsWith("냐") || t.endsWith("대");
    }

    private static boolean sameTopic(String own, String carried) {
        String a = normalizeCompare(stripMarkdownAndCitations(own)).replaceFirst("^@", "");
        String b = normalizeCompare(stripMarkdownAndCitations(carried)).replaceFirst("^@", "");
        if (a.isBlank() || b.isBlank()) {
            return false;
        }
        return a.equals(b) || a.contains(b) || b.contains(a);
    }

    private static boolean containsTopic(String query, String subject) {
        String q = normalizeCompare(stripMarkdownAndCitations(query));
        String s = normalizeCompare(stripMarkdownAndCitations(subject));
        return !q.isBlank() && !s.isBlank() && q.contains(s);
    }

    private static String clipTopic(String value) {
        if (value == null) {
            return null;
        }
        String v = value.trim();
        return v.length() > MAX_HISTORY_TOPIC_CHARS ? v.substring(0, MAX_HISTORY_TOPIC_CHARS).trim() : v;
    }

    private static String normalize(String text) {
        return text == null ? "" : text.trim().replaceAll("\\s+", " ");
    }

    private static String normalizeCompare(String text) {
        return normalize(text).toLowerCase(Locale.ROOT);
    }
}
