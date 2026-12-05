package com.abandonware.ai.agent.orchestrator.subagent;

import com.abandonware.ai.agent.orchestrator.nodes.PlannerNode;
import com.abandonware.ai.agent.orchestrator.nodes.SynthNode;
import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;

class SubagentFlowRunnerSaturationTest {

    @Test
    void saturatedExecutorProducesTypedDegradedResultWithoutThrowingOrOpeningCircuit() {
        CountDownLatch firstEntered = new CountDownLatch(1);
        SubagentProvider stubProvider = new SubagentProvider() {
            @Override
            public String id() {
                return "stub-local";
            }

            @Override
            public int order() {
                return 1;
            }

            @Override
            public Availability availability() {
                return Availability.enabled();
            }

            @Override
            public String execute(SubagentTask task, long timeoutMs) throws Exception {
                firstEntered.countDown();
                Thread.sleep(60L);
                return "verified-" + task.role();
            }
        };

        SubagentProviderChain chain = new SubagentProviderChain(
                List.of(stubProvider),
                new LlmGatewayFailureClassifier());
        ThreadPoolExecutor singleSlotZeroQueue = new ThreadPoolExecutor(
                1, 1, 0L, TimeUnit.MILLISECONDS,
                new SynchronousQueue<>(),
                new ThreadPoolExecutor.AbortPolicy());

        try (SubagentFlowRunner runner = new SubagentFlowRunner(
                new PlannerNode(),
                new SynthNode(),
                chain,
                5_000L,
                2_000L,
                singleSlotZeroQueue)) {
            Map<String, Object> result = runner.run("subagent.v1", Map.of("question", "test saturation"), null);
            assertEquals("DEGRADED", result.get("subagent.status"));
            assertEquals(2, result.get("subagent.taskCount"));
            assertEquals(1, result.get("subagent.successCount"));
            assertEquals(1, result.get("subagent.failureCount"));

            @SuppressWarnings("unchecked")
            List<Map<String, Object>> tasks = (List<Map<String, Object>>) result.get("subagent.tasks");
            assertEquals(2, tasks.size());
            Map<String, Object> second = tasks.get(1);
            assertEquals("FAILED", second.get("status"));
            assertEquals("RATE_LIMIT_COOLDOWN", second.get("failureClass"));
            assertEquals(Boolean.TRUE, second.get("retryable"));
            @SuppressWarnings("unchecked")
            List<String> warnings = (List<String>) second.get("warnings");
            assertTrue(warnings.contains("queue_saturated"));
        }
    }

    @Test
    void autowiredConstructorHonorsBoundedEnvironmentProperties() {
        SubagentProvider noopProvider = new SubagentProvider() {
            @Override public String id() { return "stub"; }
            @Override public int order() { return 1; }
            @Override public Availability availability() { return Availability.enabled(); }
            @Override public String execute(SubagentTask task, long timeoutMs) { return "ok"; }
        };
        SubagentProviderChain chain = new SubagentProviderChain(
                List.of(noopProvider),
                new LlmGatewayFailureClassifier());
        MockEnvironment env = new MockEnvironment()
                .withProperty("agent.subagent.pool-size", "2")
                .withProperty("agent.subagent.queue-capacity", "4");

        try (SubagentFlowRunner runner = new SubagentFlowRunner(new GlmAgentCore(chain), env)) {
            Map<String, Object> out = runner.run("subagent.v1", Map.of("question", "bounded default check"), null);
            assertEquals("COMPLETE", out.get("subagent.status"));
            assertEquals(2, out.get("subagent.successCount"));
        }
    }
}
