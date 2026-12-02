package com.example.lms.service;

import java.util.List;
import java.util.stream.Collectors;
import org.slf4j.LoggerFactory;
import org.slf4j.Logger;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;

import lombok.extern.slf4j.Slf4j; // 추가
@Slf4j  // 로그 기능을 제공하기 위해 추가
public class EnhancedSearchService {
/* Removed duplicate manual Logger 'log'; using Lombok @Slf4j provided 'log'. */
    private static final String NO_RESULT_SENTINEL = "[검색 결과 없음]";

    private final NaverSearchService searchService;

    public EnhancedSearchService(NaverSearchService searchService) {
        this.searchService = searchService;
    }

    /**
     * Fail-soft Naver snippet search. Zero-result and provider failures are
     * classified through request-scoped trace keys so callers can distinguish
     * "empty" from "starved"/"disabled"/provider faults instead of treating an
     * outage as a genuine no-hit. Never fabricates snippets: any failure
     * returns an honest empty list.
     */
    public List<String> safeSearch(String query, int topK) {
        if (searchService == null) {
            traceSearchOutcome(0, 0, "provider_disabled");
            return List.of();
        }
        try {
            List<String> snippets = searchService.searchSnippets(query, topK);
            List<String> raw = snippets == null ? List.<String>of() : snippets;
            List<String> out = raw.stream()
                    .filter(s -> s != null && !s.isBlank())
                    .filter(s -> !s.contains(NO_RESULT_SENTINEL))
                    .collect(Collectors.toList());
            traceSearchOutcome(raw.size(), out.size(), null);
            return out;
        } catch (Exception e) {
            String failureClass = classifyFailure(e);
            traceSearchOutcome(0, 0, failureClass);
            log.warn("[EnhancedSearch] safeSearch failed failureClass={} errorType={} queryHash12={} topK={}",
                    failureClass,
                    SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"),
                    SafeRedactor.hash12(query),
                    topK);
            return List.of(); // 실패 시 빈 리스트 반환
        }
    }

    private static void traceSearchOutcome(int returned, int after, String failureClass) {
        try {
            TraceStore.put("enhancedSearch.returnedCount", returned);
            TraceStore.put("enhancedSearch.afterFilterCount", after);
            TraceStore.put("enhancedSearch.zeroResults", returned == 0);
            TraceStore.put("enhancedSearch.afterFilterStarved", returned > 0 && after == 0);
            String resultState;
            if (after > 0) {
                resultState = "ok";
            } else if (failureClass != null && !failureClass.isBlank()) {
                resultState = failureClass;
            } else if (returned > 0) {
                resultState = "starved";
            } else {
                resultState = "empty";
            }
            TraceStore.put("enhancedSearch.resultState", resultState);
        } catch (Throwable ignore) {
            // fail-soft telemetry only
        }
    }

    private static String classifyFailure(Throwable failure) {
        Throwable current = failure;
        for (int depth = 0; current != null && depth < 20; depth++) {
            if (current instanceof java.util.concurrent.TimeoutException
                    || current instanceof java.net.SocketTimeoutException) {
                return "timeout_or_budget";
            }
            if (current instanceof java.util.concurrent.CancellationException
                    || current instanceof InterruptedException) {
                return "cancelled";
            }
            if (current instanceof org.springframework.web.reactive.function.client.WebClientResponseException http) {
                int status = http.getStatusCode().value();
                if (status == 401 || status == 403) {
                    return "auth_or_config";
                }
                if (status == 429) {
                    return "rate_limit";
                }
                if (status == 408 || status == 504) {
                    return "timeout_or_budget";
                }
                if (status >= 400) {
                    return "provider_error";
                }
            }
            Throwable next = current.getCause();
            if (next == current) {
                break;
            }
            current = next;
        }
        return "provider_error";
    }
}
