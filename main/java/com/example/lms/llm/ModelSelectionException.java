package com.example.lms.llm;

import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import com.example.lms.llm.gateway.LlmGatewayException;
import com.example.lms.llm.gateway.LlmFailureClass;
import java.util.Set;

/** Public-safe categorical failure. Does not retain upstream text or credentials. */
public final class ModelSelectionException extends IllegalArgumentException {
    private static final Set<String> CODES = Set.of("model_unavailable", "provider_not_configured",
            "provider_unauthorized", "protocol_unsupported", "rate_limited", "quota_exceeded",
            "backend_timeout", "backend_unavailable", "local_model_store_unavailable",
            "local_capacity_exceeded", "gpu_device_lost", "model_circuit_open",
            "model_request_invalid", "request_cancelled",
            "paid_model_override_required", "model_auto_blocked_stale",
            "chat_oauth_required", "chat_oauth_only_transport_rejected", "chatgpt_oauth_not_configured");
    private static final LlmGatewayFailureClassifier CLASSIFIER = new LlmGatewayFailureClassifier();
    private final String code;
    private final boolean visionPreflight;
    private final boolean selectionExhausted;
    public ModelSelectionException(String code) { this(code,false); }
    private ModelSelectionException(String code,boolean visionPreflight) { this(code,visionPreflight,false); }
    private ModelSelectionException(String code,boolean visionPreflight,boolean selectionExhausted) {
        super(CODES.contains(code) ? code : "model_unavailable");
        this.code = CODES.contains(code) ? code : "model_unavailable";
        this.visionPreflight = visionPreflight;
        this.selectionExhausted = selectionExhausted;
    }
    /** Only the local vision admission gate may mark a rejection before any provider call. */
    public static ModelSelectionException visionPreflight() { return new ModelSelectionException("protocol_unsupported",true); }
    public boolean isVisionPreflight() { return visionPreflight; }
    /** The caller has exhausted its declared selection chain; preserve the code without replay. */
    public static ModelSelectionException selectionExhausted(Throwable failure) {
        var known=failure(failure);
        return known.selectionExhausted?known:new ModelSelectionException(known.code,known.visionPreflight,true);
    }
    public boolean isSelectionExhausted() { return selectionExhausted; }
    public String code() { return code; }
    /** Canonical 4-way failure category distinguishing auth, provider limit, model support, and local execution. */
    public String failureCategory() { return failureCategory(code); }
    public static String failureCategory(String code) {
        return switch (code == null ? "" : code) {
            case "provider_unauthorized", "chat_oauth_required", "chat_oauth_only_transport_rejected",
                    "chatgpt_oauth_not_configured", "paid_model_override_required" -> "AUTH_ERROR";
            case "rate_limited", "quota_exceeded", "model_circuit_open" -> "PROVIDER_RATE_LIMIT";
            case "model_unavailable", "protocol_unsupported", "provider_not_configured",
                    "model_request_invalid", "model_auto_blocked_stale" -> "MODEL_UNSUPPORTED";
            case "local_model_store_unavailable", "local_capacity_exceeded", "gpu_device_lost",
                    "backend_timeout", "backend_unavailable", "request_cancelled" -> "LOCAL_EXECUTION_ERROR";
            default -> (code != null && code.startsWith("chatgpt_oauth_")) ? "AUTH_ERROR" : "MODEL_UNSUPPORTED";
        };
    }
    public static String failureCategory(Throwable failure) {
        return failure(failure).failureCategory();
    }
    /** Short public-safe Korean line paired with the categorical code. */
    public String userMessage() { return userMessage(code); }
    public static String userMessage(String code) {
        return switch (code == null ? "" : code) {
            case "chat_oauth_required", "chat_oauth_only_transport_rejected", "chatgpt_oauth_not_configured" ->
                    "이 화면의 답변과 보조 LLM 생성에는 ChatGPT OAuth 연결이 필요합니다. 연결 상태를 확인해 주세요.";
            case "rate_limited", "quota_exceeded" -> "요청이 많아 답변을 받지 못했어요. 잠시 후 다시 시도해 주세요.";
            case "backend_timeout" -> "시간 안에 답변을 받지 못했어요. 잠시 후 다시 시도해 주세요.";
            case "request_cancelled" -> "요청이 취소됐어요.";
            case "protocol_unsupported" -> "선택한 모델이 이 요청을 지원하지 않습니다. 다른 모델을 선택하거나 서비스 상태를 확인해 주세요.";
            case "paid_model_override_required" -> "에이전트 지출 정책으로 유료 모델 사용이 제한되었습니다. 허용된 모델을 선택하거나 지출 정책 설정을 확인해 주세요.";
            case "model_auto_blocked_stale" -> "에이전트 지출 정책에서 이 모델의 사용을 제한했습니다. 허용된 모델을 선택해 주세요.";
            default -> "지금 모델 연결이 불안정해요. 잠시 후 다시 시도해 주세요.";
        };
    }
    /** Categorize both worker and pre-worker SSE failures without exposing upstream text. */
    public static String streamFailureCode(Throwable failure) {
        Throwable current = failure;
        for (int depth = 0; current != null && depth < 20; depth++) {
            if (current instanceof LinkageError) return "backend_unavailable";
            if (current instanceof ModelSelectionException known) return known.code();
            String policyReason = oauthOnlyPolicyReason(current);
            if (policyReason != null) return policyReason;
            if (current.getCause() == current) break;
            current = current.getCause();
        }
        return "stream_failed";
    }
    public static ModelSelectionException failure(Throwable failure) {
        Throwable current = failure;
        for (int depth = 0; current != null && depth < 20; depth++) {
            if (current instanceof ModelSelectionException known) return known;
            if (current instanceof java.util.concurrent.RejectedExecutionException) {
                return new ModelSelectionException("local_capacity_exceeded");
            }
            String policyReason = oauthOnlyPolicyReason(current);
            if (policyReason != null) {
                return new ModelSelectionException(CODES.contains(policyReason) ? policyReason : "chat_oauth_required");
            }
            if (current.getCause() == current) break;
            current = current.getCause();
        }
        if (LlmGatewayFailureClassifier.hasQuotaFailure(failure)) {
            return new ModelSelectionException("quota_exceeded");
        }
        String code = switch (CLASSIFIER.classify(failure)) {
            case MODEL_MISSING -> "model_unavailable";
            case AUTH_MISSING -> "provider_unauthorized";
            case DISABLED -> {
                String disabledCode = "provider_not_configured";
                Throwable disabled = failure;
                for (int depth = 0; disabled != null && depth < 20; depth++) {
                    if (disabled instanceof LlmGatewayException gateway
                            && gateway.failureClass() == LlmFailureClass.DISABLED) {
                        disabledCode = switch (gateway.reasonCode()) {
                            case "paid_model_override_required", "agent_spend_paid_model_override_required" -> "paid_model_override_required";
                            case "model_auto_blocked_stale", "agent_spend_model_auto_blocked_stale" -> "model_auto_blocked_stale";
                            default -> "provider_not_configured";
                        };
                        break;
                    }
                    if (disabled.getCause() == disabled) break;
                    disabled = disabled.getCause();
                }
                yield disabledCode;
            }
            case TIMEOUT_SOFT -> "backend_timeout";
            case CANCELLED_NEUTRAL -> "request_cancelled";
            case RATE_LIMIT_COOLDOWN -> "rate_limited";
            case MODEL_STORE_UNAVAILABLE -> "local_model_store_unavailable";
            case GPU_DEVICE_LOST -> "gpu_device_lost";
            case VRAM_OOM -> "local_capacity_exceeded";
            case SOFT_CIRCUIT_OPEN -> "model_circuit_open";
            case BAD_REQUEST, CONTEXT_TOO_SMALL -> "model_request_invalid";
            case LOCAL_UNSUPPORTED_MANAGED_RAG, EMBEDDING_DIM_MISMATCH -> "protocol_unsupported";
            default -> "backend_unavailable";
        };
        return new ModelSelectionException(code);
    }

    private static String oauthOnlyPolicyReason(Throwable failure) {
        if (failure instanceof com.example.lms.llm.gateway.LlmResponseTerminalException terminal) {
            String reason = terminal.reasonCode();
            if (reason != null && (reason.startsWith("chatgpt_oauth_")
                    || "chat_oauth_required".equals(reason)
                    || "chat_oauth_only_transport_rejected".equals(reason))) {
                return reason;
            }
        }
        if (failure instanceof LlmGatewayException gateway) {
            String reason = gateway.reasonCode();
            if ("chat_oauth_required".equals(reason) || "chat_oauth_only_transport_rejected".equals(reason)
                    || "chatgpt_oauth_not_configured".equals(reason)) {
                return reason;
            }
        }
        return null;
    }
}
