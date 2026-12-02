package com.example.lms.service.verification;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import ai.abandonware.nova.orch.llm.ExpectedFailureChatModel;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.llm.TimedChatModelCaller;
import com.example.lms.llm.JudgeCallObservation;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.search.TraceStore;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.data.message.UserMessage;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import java.time.Duration;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import org.slf4j.LoggerFactory;
import org.slf4j.Logger;




/**
 * 초안 답변을 컨텍스트와 비교하여 PASS, CORRECTED, INSUFFICIENT 상태로 분류합니다.
 * <p>
 * 빠른 휴리스틱을 먼저 실행하고, 조건이 충족되면 LLM을 이용한 정교한 분류를 시도합니다.
 * LLM 호출이 실패하면 안전하게 휴리스틱 결과로 폴백(Fallback)합니다.
 * </p>
 */
@Service("factStatusClassifier")
public class FactStatusClassifier {
    private static final Logger log = LoggerFactory.getLogger(FactStatusClassifier.class);

    /** ChatModel은 선택적으로 주입됩니다. 없으면 휴리스틱 분류만 동작합니다. */
    private final ObjectProvider<ChatModel> chatModelProvider;

    /** Optional API-first lane for the bounded status-judge aux call; the local judgeChatModel remains the fallback. */
    @Autowired(required = false)
    private LlmRouterAspect llmRouterAspect;
    @Value("${nova.orch.fact-status.api-first.enabled:true}")
    private boolean factStatusApiFirstEnabled = true;
    @Value("${nova.orch.fact-status.api-first.route:chatgpt-oauth:auto}")
    private String factStatusApiRoute = "chatgpt-oauth:auto";
    @Value("${nova.orch.fact-status.api-first.timeout-ms:2500}")
    private int factStatusApiTimeoutMs = 2500;
    @Value("${nova.orch.fact-status.api-first.max-tokens:512}")
    private int factStatusApiMaxTokens = 512;

    public FactStatusClassifier(@Qualifier("judgeChatModel") ObjectProvider<ChatModel> chatModelProvider) {
        this.chatModelProvider = chatModelProvider;
    }

    private static final String CLASSIFICATION_TEMPLATE = """
        You are a classification model.
        Read the Question, Context, and Draft Answer. Return only a JSON object with one string field "status".
        Use PASS, CORRECTED, or INSUFFICIENT, for example {"status":"PASS"}.

        - PASS: The Draft is factually correct and fully supported by the Context.
        - CORRECTED: The Draft has factual errors, exaggerations, or omissions that need correction based on the Context.
        - INSUFFICIENT: The Context is not enough to verify the Draft, or the Draft is empty/meaningless.

        ## QUESTION
        %s

        ## CONTEXT
        %s

        ## DRAFT
        %s
        """;

    /**
     * 휴리스틱과 LLM(사용 가능 시)을 이용해 검증 상태를 분류합니다.
     */
    public FactVerificationStatus classify(String question, String context, String draft, String model) {
        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        JudgeCallObservation observation = JudgeCallObservation.start("fact_status_classifier");
        TraceStore.put("factStatusClassifier.judge.disabledReason", null);
        // 1. 강화된 휴리스틱 분류를 먼저 실행합니다.
        FactVerificationStatus heuristicStatus = heuristicClassify(question, context, draft);
        if (heuristicStatus == FactVerificationStatus.INSUFFICIENT) {
            // 정보 부족은 더 검사할 필요 없이 즉시 반환합니다.
            observation.skipped("heuristic_insufficient");
            observation.finish("heuristic", false, "heuristic_insufficient");
            return heuristicStatus;
        }

        // 2. LLM 사용이 가능하면, 정밀 분류를 시도합니다.
        ChatModel llm = chatModelProvider == null ? null : chatModelProvider.getIfAvailable();
        if (isNotBlank(context) && context.length() >= 80 && isNotBlank(model)) {
            try {
                String factStatusClassificationPrompt = String.format(CLASSIFICATION_TEMPLATE, toNn(question), toNn(context), toNn(draft));
                String rawResponse = callChatModel(llm, factStatusClassificationPrompt, observation);
                if (isBlank(rawResponse)) {
                    if (TraceStore.get("factStatusClassifier.judge.disabledReason") == null) {
                        traceJudgeFailSoft("judge_empty_response");
                    }
                    return heuristicStatus;
                }
                FactVerificationStatus llmStatus = parseLabel(rawResponse);
                if (llmStatus != FactVerificationStatus.UNKNOWN) {
                    // LLM이 성공적으로 분류했다면 그 결과를 최종적으로 신뢰합니다.
                    observation.finish("judge", true, null);
                    return llmStatus;
                }
                traceJudgeFailSoft("judge_malformed_response");
                observation.finish("heuristic", false, "judge_malformed_response");
            } catch (Exception e) {
                TimedChatModelCaller.rethrowIfCancelledOrTerminal(e);
                traceJudgeFailSoft("judge_call_failed");
                log.debug("FactStatusClassifier LLM classification failed. errorHash={} errorLength={}",
                        SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            }
        }

        // 3. LLM 분류에 실패했거나 조건이 안 되면, 휴리스틱 결과를 최종 결과로 사용합니다.
        observation.skipped("judge_conditions_not_met");
        observation.finish("heuristic", false, "judge_conditions_not_met");
        return heuristicStatus;
    }

    // --- Private Helper Methods ---

    /**
     * LLM 호출 없이, 간단한 규칙으로 상태를 빠르게 분류하는 휴리스틱 메서드입니다.
     * (V1의 질문-컨텍스트 관련성 로직 통합)
     */
    private FactVerificationStatus heuristicClassify(String question, String context, String draft) {
        if (isBlank(draft) || draft.trim().toLowerCase().contains("정보 없음")) {
            return FactVerificationStatus.INSUFFICIENT;
        }
        if (isBlank(context)) {
            return FactVerificationStatus.INSUFFICIENT;
        }

        // V1의 로직: 질문의 핵심 토큰이 컨텍스트에 없으면 관련 없는 내용일 가능성이 높음
        String[] qTokens = Arrays.stream(toNn(question).toLowerCase(Locale.ROOT).split("\\s+"))
                .filter(t -> t.length() >= 2)
                .toArray(String[]::new);

        if (qTokens.length > 0) {
            String cLower = context.toLowerCase(Locale.ROOT);
            long hits = Arrays.stream(qTokens).filter(cLower::contains).count();
            if (hits == 0) {
                // 컨텍스트가 질문과 전혀 관련 없어 보이면, 교정이 필요하다고 판단
                return FactVerificationStatus.CORRECTED;
            }
        }

        // 위 조건들에 걸리지 않으면 기본적으로 PASS로 간주
        return FactVerificationStatus.PASS;
    }

    /**
     * LLM의 텍스트 응답을 FactVerificationStatus enum으로 파싱합니다.
     */
    private FactVerificationStatus parseLabel(String rawResponse) {
        rawResponse = VerifierJsonReply.textOrLegacy(rawResponse, "status");
        if (rawResponse == null) return FactVerificationStatus.UNKNOWN;

        return switch (rawResponse.strip()) {
            case "PASS" -> FactVerificationStatus.PASS;
            case "CORRECTED" -> FactVerificationStatus.CORRECTED;
            case "INSUFFICIENT" -> FactVerificationStatus.INSUFFICIENT;
            default -> FactVerificationStatus.UNKNOWN;
        };
    }
    // 클래스 내부 private helpers 근처에 추가
    private boolean isBlank(String s) {
        return s == null || s.trim().isEmpty();
    }

    private boolean isNotBlank(String s) {
        return s != null && !s.trim().isEmpty();
    }

    private String toNn(String s) {
        return s == null ? "" : s;
    }

    /**
     * Execute a chat completion using the supplied ChatModel.  This method
     * sends the prompt as a single user message and returns the assistant's
     * text.  It swallows any exceptions and returns an empty string to
     * allow callers to safely fall back to heuristics.
     */
    private String callChatModel(ChatModel llm, String factStatusClassificationPrompt, JudgeCallObservation observation) {
        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        if (factStatusClassificationPrompt == null) return "";
        try {
            TimeBudget requestBudget = TimeBudgetContext.get();
            if (requestBudget != null && requestBudget.expired()) {
                traceJudgeFailSoft("request_budget_exhausted");
                observation.skipped("request_budget_exhausted");
                observation.finish("heuristic", false, "request_budget_exhausted");
                return "";
            }
            var userMessage = UserMessage.from(factStatusClassificationPrompt);
            dev.langchain4j.model.chat.response.ChatResponse response = null;
            boolean authOnly = com.example.lms.service.chat.ChatRunExecutionContext.requiresChatOAuth();
            if ((authOnly || factStatusApiFirstEnabled) && llmRouterAspect != null) {
                long apiWaitMs = authOnly ? Math.max(12_000L, factStatusApiTimeoutMs) : factStatusApiTimeoutMs;
                if (requestBudget != null) {
                    apiWaitMs = Math.min(apiWaitMs, Math.max(1L, requestBudget.remainingMillis()));
                }
                try {
                    var apiModel = llmRouterAspect
                            .apiAttempt(factStatusApiRoute, (int) apiWaitMs, factStatusApiMaxTokens);
                    if (requestBudget == null) {
                        response = apiModel.chat(List.of(userMessage));
                        observation.responseReceived(response);
                    } else {
                        response = TimedChatModelCaller.chatResponse(apiModel, List.of(userMessage),
                                Duration.ofMillis(apiWaitMs), "fact_status_classifier_api", factStatusApiRoute, observation);
                    }
                    try {
                        TraceStore.put("factStatusClassifier.apiLane.used", Boolean.TRUE);
                    } catch (RuntimeException traceFailure) {
                        log.debug("[FactStatusClassifier] fail-soft stage={}", "apiLane.trace");
                    }
                } catch (Exception apiFailure) {
                    TimedChatModelCaller.rethrowIfCancelledOrTerminal(apiFailure);
                    try {
                        TraceStore.put("factStatusClassifier.apiLane.failed", Boolean.TRUE);
                        TraceStore.put("factStatusClassifier.apiLane.failed.reason",
                                SafeRedactor.traceLabelOrFallback(apiFailure.getMessage(), "unknown"));
                    } catch (RuntimeException traceFailure) {
                        log.debug("[FactStatusClassifier] fail-soft stage={}", "apiLane.trace");
                    }
                    if (authOnly) {
                        traceJudgeFailSoft("chat_oauth_judge_unavailable");
                        observation.finish("heuristic", false, "chat_oauth_judge_unavailable");
                        return "";
                    }
                }
            }
            if (response == null) {
                if (llm == null || llm instanceof ExpectedFailureChatModel) {
                    traceJudgeFailSoft("judge_model_unavailable");
                    observation.skipped("judge_model_unavailable");
                    observation.finish("heuristic", false, "judge_model_unavailable");
                    return "";
                }
                if (requestBudget == null) {
                    try (var judgeBinding = observation.bind()) {
                        observation.invocationStarted();
                        response = llm.chat(userMessage);
                    }
                    observation.responseReceived(response);
                } else {
                    long remainingMs = requestBudget.remainingMillis();
                    if (remainingMs <= 0L) {
                        traceJudgeFailSoft("request_budget_exhausted");
                    observation.skipped("request_budget_exhausted");
                    observation.finish("heuristic", false, "request_budget_exhausted");
                        return "";
                    }
                    response = TimedChatModelCaller.chatResponse(
                            llm,
                            List.of(userMessage),
                            Duration.ofMillis(remainingMs),
                            "fact_status_classifier_judge",
                            llm.getClass().getName(), observation);
                }
            }
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            var ai = response == null ? null : response.aiMessage();
            if (ai == null || ai.text() == null || ai.text().isBlank()) {
                observation.finish("heuristic", false, "judge_empty_response");
                return "";
            }
            return ai.text();
        } catch (Exception e) {
            TimedChatModelCaller.rethrowIfCancelledOrTerminal(e);
            observation.failed(e);
            observation.finish("heuristic", false, "judge_call_failed");
            traceJudgeFailSoft("judge_call_failed");
            log.debug("[FactStatusClassifier] ChatModel call failed. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            return "";
        }
    }

    private static void traceJudgeFailSoft(String reason) {
        try {
            TraceStore.put("factStatusClassifier.judge.path", "judgeChatModel");
            TraceStore.put("factStatusClassifier.judge.disabledReason", SafeRedactor.traceLabelOrFallback(reason, "unknown"));
        } catch (RuntimeException ignore) {
            log.debug("[FactStatusClassifier] fail-soft stage={}", "judge.trace");
        }
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }
}
