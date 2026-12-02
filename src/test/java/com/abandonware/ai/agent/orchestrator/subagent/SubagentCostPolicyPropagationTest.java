package com.abandonware.ai.agent.orchestrator.subagent;

import ai.abandonware.subagent.SubagentV1Controller;
import com.abandonware.ai.agent.orchestrator.Orchestrator;
import com.abandonware.ai.agent.orchestrator.nodes.PlannerNode;
import com.abandonware.ai.agent.orchestrator.recovery.RecoveryPolicy;
import com.abandonware.ai.agent.tool.request.ToolContext;
import com.abandonware.ai.agent.tool.request.ToolContextFactory;
import com.example.lms.llm.gateway.LlmFailureClass;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SubagentCostPolicyPropagationTest {

    @Test
    void serverValidatedSubscriptionPolicyPropagatesToBothPlannerTasks() {
        CapturingOrchestrator orchestrator = new CapturingOrchestrator();
        SubagentV1Controller controller = new SubagentV1Controller(
                orchestrator, new ToolContextFactory(null), new MockEnvironment());
        Map<String, Object> request = new LinkedHashMap<>();
        request.put("question", "public fixture");
        request.put("costPolicy", "subscription_only");

        controller.run(request, "off");

        assertEquals("subscription_only", orchestrator.input.get("costPolicy"));
        assertNotNull(orchestrator.context);
        assertEquals("subscription_only", orchestrator.context.extras().get("costPolicy"));
        List<SubagentTask> tasks = new PlannerNode().subagentTasks("req-policy", orchestrator.input);
        assertEquals(2, tasks.size());
        assertEquals("analysis", tasks.get(0).role());
        assertEquals("verification", tasks.get(1).role());
        assertEquals("subscription_only", tasks.get(0).context().get("costPolicy"));
        assertEquals(tasks.get(0).context().get("costPolicy"), tasks.get(1).context().get("costPolicy"));
    }

    @Test
    void serverConfiguredPolicyPropagatesOnlyWhenServerAuthorizesIt() {
        CapturingOrchestrator orchestrator = new CapturingOrchestrator();
        MockEnvironment environment = new MockEnvironment()
                .withProperty("agent.subagent.cost-policy", "configured");
        SubagentV1Controller controller = new SubagentV1Controller(
                orchestrator, new ToolContextFactory(null), environment);

        controller.run(Map.of("question", "public fixture"), "off");

        assertEquals("configured", orchestrator.input.get("costPolicy"));
        List<SubagentTask> tasks = new PlannerNode().subagentTasks("req-configured", orchestrator.input);
        assertEquals("configured", tasks.get(0).context().get("costPolicy"));
        assertEquals(tasks.get(0).context().get("costPolicy"), tasks.get(1).context().get("costPolicy"));
    }

    @Test
    void untrustedConfiguredEscalationIsRejectedBeforeAnyProviderExecute() {
        CapturingOrchestrator orchestrator = new CapturingOrchestrator();
        SubagentV1Controller controller = new SubagentV1Controller(
                orchestrator, new ToolContextFactory(null), new MockEnvironment());
        Map<String, Object> request = new LinkedHashMap<>();
        request.put("question", "public fixture");
        request.put("costPolicy", "configured");

        controller.run(request, "off");

        assertEquals("rejected_cost_policy", orchestrator.input.get("costPolicy"));
        List<SubagentTask> tasks = new PlannerNode().subagentTasks("req-rejected", orchestrator.input);
        RecordingProvider paid = new RecordingProvider("paid", 10, false);
        RecordingProvider subscription = new RecordingProvider("subscription", 20, true);
        SubagentProviderChain chain = new SubagentProviderChain(List.of(paid, subscription), null);

        for (SubagentTask task : tasks) {
            SubagentResult result = execute(chain, task);
            assertEquals(SubagentResult.Status.FAILED, result.status());
            assertEquals(LlmFailureClass.DISABLED, result.failureClass());
            assertNoProviderCall(result);
            assertTrue(result.attempts().stream()
                    .anyMatch(attempt -> "invalid_cost_policy".equals(attempt.reasonCode())));
        }
        assertEquals(0, paid.executions.get());
        assertEquals(0, subscription.executions.get());
    }

    @Test
    void unknownPolicyFailsClosedWithoutProviderCall() {
        SubagentTask task = new SubagentTask("req-unknown", 0, "task-unknown", "analysis", "prompt",
                Map.of("costPolicy", "paid"));
        RecordingProvider subscription = new RecordingProvider("subscription", 10, true);
        SubagentProviderChain chain = new SubagentProviderChain(List.of(subscription), null);

        SubagentResult result = execute(chain, task);

        assertEquals(SubagentResult.Status.FAILED, result.status());
        assertEquals(LlmFailureClass.DISABLED, result.failureClass());
        assertNoProviderCall(result);
        assertTrue(result.attempts().stream()
                .anyMatch(attempt -> "invalid_cost_policy".equals(attempt.reasonCode())));
        assertEquals(0, subscription.executions.get());
    }

    @Test
    void costPolicyNoCallClassificationPrecedesDeadline() {
        RecordingProvider paid = new RecordingProvider("paid", 10, false);
        SubagentProviderChain chain = new SubagentProviderChain(List.of(paid), null);
        long expiredDeadline = System.nanoTime() - 1L;
        SubagentTask unknown = new SubagentTask("req-expired-unknown", 0, "task-unknown", "analysis", "prompt",
                Map.of("costPolicy", "paid"));
        SubagentTask subscriptionOnly = new SubagentTask("req-expired-subscription", 1, "task-subscription",
                "verification", "prompt", Map.of("costPolicy", "subscription_only"));

        SubagentResult unknownResult = chain.execute(unknown,
                new SubagentProviderChain.AttemptBudget(), expiredDeadline, ignored -> { });
        SubagentResult subscriptionResult = chain.execute(subscriptionOnly,
                new SubagentProviderChain.AttemptBudget(), expiredDeadline, ignored -> { });

        assertEquals(SubagentResult.Status.FAILED, unknownResult.status());
        assertEquals("invalid_cost_policy", unknownResult.attempts().get(0).reasonCode());
        assertEquals(SubagentResult.Status.FAILED, subscriptionResult.status());
        assertEquals("cost_policy_excluded", subscriptionResult.attempts().get(0).reasonCode());
        assertEquals(0, paid.executions.get());
    }

    @Test
    void subscriptionOnlyWithoutEligibleProviderDoesNotExecutePaidProvider() {
        SubagentTask task = new SubagentTask("req-subscription", 0, "task-subscription", "analysis", "prompt",
                Map.of("costPolicy", "subscription_only"));
        RecordingProvider paid = new RecordingProvider("paid", 10, false);
        SubagentProviderChain chain = new SubagentProviderChain(List.of(paid), null);

        SubagentResult result = execute(chain, task);

        assertEquals(SubagentResult.Status.FAILED, result.status());
        assertEquals(LlmFailureClass.DISABLED, result.failureClass());
        assertNoProviderCall(result);
        assertTrue(result.attempts().stream()
                .anyMatch(attempt -> "cost_policy_excluded".equals(attempt.reasonCode())));
        assertEquals(0, paid.executions.get());
    }

    private static SubagentResult execute(SubagentProviderChain chain, SubagentTask task) {
        return chain.execute(task,
                new SubagentProviderChain.AttemptBudget(),
                System.nanoTime() + TimeUnit.SECONDS.toNanos(5),
                ignored -> { });
    }

    private static void assertNoProviderCall(SubagentResult result) {
        assertTrue(result.attempts().stream().noneMatch(attempt ->
                attempt.outcome() == SubagentResult.AttemptOutcome.SELECTED
                        || attempt.outcome() == SubagentResult.AttemptOutcome.SUCCESS));
    }

    private static final class CapturingOrchestrator extends Orchestrator {
        private Map<String, Object> input = Map.of();
        private ToolContext context;

        private CapturingOrchestrator() {
            super((RecoveryPolicy) null);
        }

        @Override
        public Map<String, Object> execute(String flowId, Map<String, Object> input, ToolContext ctx) {
            this.input = input == null ? Map.of() : new LinkedHashMap<>(input);
            this.context = ctx;
            return Map.of("captured", true);
        }
    }

    private static final class RecordingProvider implements SubagentProvider {
        private final String id;
        private final int order;
        private final boolean subscriptionOnly;
        private final AtomicInteger executions = new AtomicInteger();

        private RecordingProvider(String id, int order, boolean subscriptionOnly) {
            this.id = id;
            this.order = order;
            this.subscriptionOnly = subscriptionOnly;
        }

        @Override
        public String id() {
            return id;
        }

        @Override
        public int order() {
            return order;
        }

        @Override
        public boolean supportsSubscriptionOnly() {
            return subscriptionOnly;
        }

        @Override
        public Availability availability() {
            return Availability.enabled();
        }

        @Override
        public String execute(SubagentTask task, long timeoutMs) {
            executions.incrementAndGet();
            return "ok";
        }
    }
}
