package ai.abandonware.nova.orch.failpattern;

import java.util.Locale;

/**
 * Canonical 13-type failure classification for API, MCP, plugin, budget,
 * transport, and evidence quality failures across AbandonWareAi.
 */
public enum FailureCategory {
    AUTH_FAILURE("인증 실패"),
    PERMISSION_DENIED("권한 차단"),
    BILLING_QUOTA_EXHAUSTED("크레딧·쿼터 소진"),
    PROVIDER_RATE_LIMIT("공급자 요청 한도 초과"),
    PROVIDER_TOKEN_LIMIT("공급자 토큰 한도 초과"),
    LOCAL_BUDGET_BLOCKED("로컬 예산 차단"),
    LOCAL_WAIT_TIMEOUT("로컬 대기 시간 만료"),
    DNS_OR_CONNECTION_FAILURE("DNS·연결 실패"),
    RESPONSE_SCHEMA_MISMATCH("응답 형식 불일치"),
    EXECUTION_CANCELLED("작업 취소"),
    SSE_TRANSPORT_CLOSED("SSE 전송 종료"),
    CONTENT_OR_EVIDENCE_QUALITY_FAILURE("내용·근거 품질 실패"),
    PLUGIN_OR_MCP_INIT_FAILURE("플러그인·MCP 초기화 실패");

    private final String koreanLabel;

    FailureCategory(String koreanLabel) {
        this.koreanLabel = koreanLabel;
    }

    public String koreanLabel() {
        return koreanLabel;
    }

    public boolean immediateCriticalAlert() {
        return this == AUTH_FAILURE || this == PERMISSION_DENIED || this == BILLING_QUOTA_EXHAUSTED;
    }

    public boolean benignClientLifecycle() {
        return this == EXECUTION_CANCELLED || this == SSE_TRANSPORT_CLOSED;
    }

    public static FailureCategory classify(FailurePatternKind kind,
                                           String source,
                                           String key,
                                           String statusOrReason) {
        String combined = (safeLower(source) + " " + safeLower(key) + " " + safeLower(statusOrReason)).trim();

        if (containsAny(combined, "mcp", "plugin_init", "plugin-init", "stdio_broken", "tool_registry")) {
            return PLUGIN_OR_MCP_INIT_FAILURE;
        }
        if (containsAny(combined, "sse_closed", "sse_transport", "transport_disconnected",
                "broken_pipe", "client_abort", "emitter_complete")) {
            return SSE_TRANSPORT_CLOSED;
        }
        if (containsAny(combined, "user_cancelled", "task_cancelled", "execution_cancelled",
                "cancellation", "cancelled", "interrupted")) {
            return EXECUTION_CANCELLED;
        }
        if (containsAny(combined, "http_401", "status=401", "status: 401", " 401",
                "invalid_api_key", "auth_invalid", "unauthorized", "missing_api_key", "missing_key")) {
            return AUTH_FAILURE;
        }
        if (containsAny(combined, "http_402", "status=402", "status: 402", " 402",
                "insufficient_quota", "billing_blocked", "quota_exhausted", "zero_balance", "credit_exhausted")) {
            return BILLING_QUOTA_EXHAUSTED;
        }
        if (containsAny(combined, "http_403", "status=403", "status: 403", " 403",
                "permission_denied", "plan_gate", "forbidden", "developer_tool_forbidden", "developer-tool-forbidden")) {
            return PERMISSION_DENIED;
        }
        if (containsAny(combined, "tpm", "token_limit", "tokens_per_min", "context_length_exceeded",
                "max_tokens_exceeded", "prompt_too_long")) {
            return PROVIDER_TOKEN_LIMIT;
        }
        if (containsAny(combined, "http_429", "status=429", "status: 429", " 429",
                "rate_limit", "rate-limit", "rate_limited", "too_many_requests")) {
            return PROVIDER_RATE_LIMIT;
        }
        if (containsAny(combined, "budget_skip", "budget_exhausted", "local_budget",
                "period-cap", "period_cap", "day-cap", "day_cap", "session-cap", "cap-exceeded")) {
            return LOCAL_BUDGET_BLOCKED;
        }
        if (containsAny(combined, "unknownhost", "dns_", "dns ", "connection_refused",
                "connection_reset", "connect_failed", "socket_exception", "network_error", "unreachable")) {
            return DNS_OR_CONNECTION_FAILURE;
        }
        if (containsAny(combined, "invalid_response", "invalid_json", "schema_mismatch",
                "wrong_model", "choice_outside_criteria", "invalid_prob", "parse_error")) {
            return RESPONSE_SCHEMA_MISMATCH;
        }
        if (kind == FailurePatternKind.NAVER_TRACE_TIMEOUT
                || containsAny(combined, "hard timeout", "local_wait_expired", "wait_expired",
                        "deadline_exceeded", "timed_out", "timeout")) {
            return LOCAL_WAIT_TIMEOUT;
        }
        if (kind == FailurePatternKind.SEARCH_ZERO_RESULT
                || kind == FailurePatternKind.SEARCH_AFTER_FILTER_STARVATION
                || kind == FailurePatternKind.EVIDENCE_INSUFFICIENT
                || kind == FailurePatternKind.WEB_STARVATION
                || kind == FailurePatternKind.DISAMBIG_FALLBACK
                || containsAny(combined, "zero_result", "starvation", "evidence_insufficient")) {
            return CONTENT_OR_EVIDENCE_QUALITY_FAILURE;
        }
        if (kind == FailurePatternKind.CIRCUIT_OPEN) {
            return DNS_OR_CONNECTION_FAILURE;
        }
        return CONTENT_OR_EVIDENCE_QUALITY_FAILURE;
    }

    private static boolean containsAny(String haystack, String... needles) {
        for (String needle : needles) {
            if (haystack.contains(needle)) {
                return true;
            }
        }
        return false;
    }

    private static String safeLower(String value) {
        return value == null ? "" : value.trim().toLowerCase(Locale.ROOT);
    }
}
