package com.example.lms.service.fallback;

import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.response.ChatResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.lang.Nullable;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;
import java.util.List;
import com.example.lms.agent.KnowledgeGapLogger;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.subject.SubjectResolver;
import com.example.lms.trace.SafeRedactor;
import org.slf4j.LoggerFactory;
import org.slf4j.Logger;




// Knowledge gap logging and domain/subject resolution
@Service
@RequiredArgsConstructor
public class SmartFallbackService {
    private static final Logger log = LoggerFactory.getLogger(SmartFallbackService.class);

    /**
     * Lazily provide a ChatModel for fallback generation.  We use an
     * ObjectProvider so that the fallback service does not eagerly
     * initialize an expensive LLM client on startup.  When no ChatModel
     * is available, the service falls back to a template-based response.
     */
    private final ObjectProvider<ChatModel> chatModelProvider;

    // Knowledge gap logging dependencies.  These are optional and will be null if the corresponding
    // beans are not defined in the Spring context.  They allow the fallback service to record
    // failed queries for autonomous exploration.
    private final com.example.lms.agent.KnowledgeGapLogger gapLogger;
    private final com.example.lms.service.knowledge.KnowledgeBaseService knowledgeBase;
    private final com.example.lms.service.subject.SubjectResolver subjectResolver;
    private final PromptBuilder promptBuilder;

    @Value("${fallback.enabled:true}")
    private boolean enabled;
    @Value("${fallback.model:${llm.chat-model:gemma4:26b}}")
    private String model;
    @Value("${fallback.temperature:0.2}")
    private double temperature;
    @Value("${fallback.top-p:0.7}")
    private double topP;
    @Value("${fallback.max-tokens:280}")
    private Integer maxTokens;

    /**
     * ?뚢뫂???쎈뱜揶쎛 ?봔鈺곌퉲釉?쳞怨뺢돌 筌ㅼ뮇伊??????'?類ｋ궖 ??곸벉'????
     * ????????/??쎈퉸???類ㅼ㉦???대Ŋ???랁?????됱뱽 ??뽯뻻??롫뮉 ??媛????????밴쉐??뺣뼄.
     *
     * @return null ??????媛?沃섎챷???     */
    public @Nullable String maybeSuggest(String userQuery, @Nullable String joinedContext, @Nullable String verified) {
        if (!enabled) return null;

        boolean insufficient = !StringUtils.hasText(joinedContext);
        boolean noInfo = StringUtils.hasText(verified) && "정보 없음".equals(verified.trim());
        if (!insufficient && !noInfo) return null;

        FallbackHeuristics.Detection det = FallbackHeuristics.detect(userQuery);
        if (det == null) return null; // 도메인/문제어가 명확하지 않은 경우 패스

        List<String> candidates = FallbackHeuristics.suggestAlternatives(det.domain(), det.wrongTerm());

        ChatModel llm = chatModelProvider.getIfAvailable();
        if (llm == null) return templateFallback(det, candidates, userQuery); // 안전 템플릿
        String system = """
                너는 컨텍스트가 부족한 상황에서 사용자 의도를 정중히 바로잡는 한국어 어시스턴트다.
                - 단정하지 말고, 최대 6줄 이내로 답하라.
                - 새로운 사실을 '단정'하지 마라. 제안은 "가능한 후보"로 표현하라.
                - 톤: 친절/간결/실용.
                형식:
                1) 문제어가 무엇인지 1문장(일반적 의미) + 해당 게임과 무관함
                2) "가능한 후보:" 목록으로 2~3개 제시(짧은 이유)
                3) 마지막 줄: "정확한 이름이나 의도를 알려주시면 다시 찾아볼게요."
                """;

        String user = """
                [게임/도메인] %s
                [문제어] %s
                [원문 질의] %s
                [컨텍스트] %s
                [후보 리스트(있으면 반영, 없으면 생략적으로 표현)] %s
                """.formatted(
                det.domain(),
                det.wrongTerm(),
                userQuery == null ? "" : userQuery,
                (insufficient ? "context_missing" : "evidence_present"),
                (candidates == null || candidates.isEmpty() ? "(없음)" : String.join(", ", candidates))
        );

        try {
            PromptContext ctx = PromptContext.builder()
                    .systemInstruction(system)
                    .userQuery(user)
                    .build();
            String fallbackSuggestionPrompt = promptBuilder.build(ctx);
            var res = llm.chat(UserMessage.from(fallbackSuggestionPrompt));
            String out = (res == null || res.aiMessage() == null) ? null : res.aiMessage().text();
            return (out == null || out.isBlank()) ? templateFallback(det, candidates, userQuery) : out.trim();
        } catch (Exception e) {
            log.debug("[SmartFallback] ChatModel fallback failed. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            return templateFallback(det, candidates, userQuery);
        }
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }

    /**
     * ?怨멸쉭 野껉퀗?든몴????젻雅뚯눖???醫됲뇣 API.
     * 疫꿸퀣??maybeSuggest(/* ... *&#47;) 嚥≪뮆?????뽯툧 ??용뮞?紐? ??고?
     * ?뚢뫂???쎈뱜 ?봔鈺???뽯툧 鈺곕똻???????獄쏅?源??곗쨮 isFallback???怨쀭뀱.
     */
    public FallbackResult maybeSuggestDetailed(String query,
                                               String joinedContext,
                                               String answerDraft) {
        final String safeAnswer = (answerDraft == null) ? "" : answerDraft.trim();
        final boolean ctxEmpty  = !StringUtils.hasText(joinedContext)
                || "정보 없음".equalsIgnoreCase(safeAnswer);
        final String suggestion = maybeSuggest(query, joinedContext, safeAnswer);
        final boolean isFallback = ctxEmpty || StringUtils.hasText(suggestion);
        // When a fallback has occurred, log the knowledge gap for later autonomous exploration.
        if (isFallback && gapLogger != null && knowledgeBase != null && subjectResolver != null) {
            try {
                String domain = knowledgeBase.inferDomain(query);
                String subj   = subjectResolver.resolve(query, domain).orElse(null);
                gapLogger.logEvent(query, domain, subj, null);
            } catch (Exception e) {
                log.debug("[SmartFallback] fail-soft stage={}", "knowledgeGap.logEvent");
            }
        }
        return new FallbackResult(suggestion, isFallback);
    }

    /** OpenAI 비가용 시 최소한의 예의바른 안내 텍스트 */
    private String templateFallback(FallbackHeuristics.Detection det, List<String> cand, String q) {
        StringBuilder sb = new StringBuilder();
        sb.append(det.wrongTerm())
                .append(" appears mismatched for domain ").append(det.domain()).append(". ")
                .append("Check the requested subject and available evidence. queryHash12=")
                .append(SafeRedactor.hash12(q)).append("\n");
        if (cand != null && !cand.isEmpty()) {
            sb.append("가능한 후보: ").append(String.join(", ", cand)).append("\n");
        }
        sb.append("정확한 이름이나 의도를 알려주시면 다시 찾아볼게요.");
        return sb.toString();
    }
}
