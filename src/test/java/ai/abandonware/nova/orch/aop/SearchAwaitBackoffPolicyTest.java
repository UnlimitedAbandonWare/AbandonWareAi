package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.orch.web.RateLimitBackoffCoordinator;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.core.env.StandardEnvironment;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;

class SearchAwaitBackoffPolicyTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void publishesAndReconcilesOnlyNewAwaitTimeouts() {
        TraceStore.put("web.await.events", List.of(event("Naver", "await_timeout", 20)));
        var provider = backoffProvider();

        SearchAwaitBackoffPolicy.publish(provider);
        assertEquals(1, TraceStore.get("web.failsoft.rateLimitBackoff.naver.awaitTimeoutReconciledApplyTimes"));

        SearchAwaitBackoffPolicy.publish(provider);
        assertEquals(0, TraceStore.get("web.failsoft.rateLimitBackoff.naver.awaitTimeoutReconciledApplyTimes"));
    }

    @Test
    void immediateCancellationAndBudgetExhaustionDoNotCountAsProviderTimeouts() {
        var cancelled = event("Brave", "interrupted", 0);
        var budget = event("Naver", "budget_exhausted", 0);
        TraceStore.put("web.await.events", List.of(cancelled, budget));

        SearchAwaitBackoffPolicy.publish(backoffProvider());

        assertEquals("soft", cancelled.get("stage"));
        assertEquals("intentional_cancel", cancelled.get("cause"));
        assertEquals("soft", budget.get("stage"));
        assertEquals(0, TraceStore.get("web.failsoft.rateLimitBackoff.brave.awaitTimeoutReconciledApplyTimes"));
        assertEquals(0, TraceStore.get("web.failsoft.rateLimitBackoff.naver.awaitTimeoutReconciledApplyTimes"));
    }

    private static org.springframework.beans.factory.ObjectProvider<RateLimitBackoffCoordinator> backoffProvider() {
        var beans = new StaticListableBeanFactory();
        beans.addBean("backoff", new RateLimitBackoffCoordinator(new StandardEnvironment()));
        return beans.getBeanProvider(RateLimitBackoffCoordinator.class);
    }

    private static Map<String, Object> event(String provider, String cause, int waitedMs) {
        return new HashMap<>(Map.of("engine", provider, "stage", "hard", "cause", cause, "waitedMs", waitedMs));
    }
}
