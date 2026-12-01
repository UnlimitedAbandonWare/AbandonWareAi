package com.example.lms.agent.roster;

import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import static org.assertj.core.api.Assertions.*;
import static com.example.lms.agent.roster.ProductAgentRegistryTest.*;

class MultiAgentRunServiceTest {
    @Test
    void compareRunsTwoAgentsInParallelAndMeasuresActualLatency() {
        try (var service = service(agent("first", 200, "OK"), agent("second", 200, "OK"))) {
            var response = service.run(request(List.of("first", "second"), "compare", 2000));
            long totalMs = response.timings().get("totalMs");
            long individualSumMs = response.results().stream().mapToLong(ProductAgent.AgentResult::latencyMs).sum();
            assertThat(response.results()).extracting(ProductAgent.AgentResult::status).containsExactly("OK", "OK");
            assertThat(totalMs).isLessThan(individualSumMs);
            System.out.printf("CONCURRENCY totalMs=%d individualSumMs=%d%n", totalMs, individualSumMs);
        }
    }

    @Test
    void rejectsUnknownDuplicateAndMoreThanThreeIdsWith400() {
        try (var service = service(agent("first", 0, "OK"))) {
            for (var ids : List.of(List.of("missing"), List.of("first", "first"),
                    List.of("first", "second", "third", "fourth"))) {
                assertThatThrownBy(() -> service.run(request(ids, "compare", 500)))
                        .isInstanceOfSatisfying(ResponseStatusException.class,
                                failure -> assertThat(failure.getStatusCode().value()).isEqualTo(400));
            }
        }
    }

    @Test
    void timeoutKeepsTheSuccessfulAgentAndCancelsTheSlowOne() throws Exception {
        var interrupted = new CountDownLatch(1);
        ProductAgent slow = new ProductAgent() {
            public String id() { return "slow"; }
            public AgentResult run(AgentRequest request) {
                try { Thread.sleep(2000); }
                catch (InterruptedException failure) { interrupted.countDown(); Thread.currentThread().interrupt(); }
                return AgentResult.failed(id(), "interrupted", 0);
            }
        };
        try (var service = service(slow, agent("fast", 0, "OK"))) {
            var response = service.run(request(List.of("slow", "fast"), "compare", 150));
            assertThat(response.results()).extracting(ProductAgent.AgentResult::status).containsExactly("FAILED", "OK");
            assertThat(response.results().get(0).reasonCode()).isEqualTo("agent_timeout");
            assertThat(interrupted.await(1, TimeUnit.SECONDS)).isTrue();
        }
    }

    @Test
    void raceWaitsForFirstOkAndCancelsRemainingWork() {
        try (var service = service(agent("partial", 0, "PARTIAL"), agent("winner", 50, "OK"),
                agent("slow", 1500, "OK"))) {
            var response = service.run(request(List.of("partial", "winner", "slow"), "race", 2000));
            assertThat(response.results()).extracting(ProductAgent.AgentResult::status)
                    .containsExactly("PARTIAL", "OK", "SKIPPED");
            assertThat(response.results().get(2).reasonCode()).isEqualTo("race_cancelled");
            assertThat(response.timings().get("totalMs")).isLessThan(1200);
        }
    }

    @Test
    void deterministicMergeRetainsCompletedResultsWhenJudgeIsMissing() {
        try (var service = service(agent("first", 0, "OK"), agent("second", 0, "PARTIAL"))) {
            var response = service.run(request(List.of("first", "second"), "merge", 1000));
            assertThat(response.results()).hasSize(2);
            assertThat(response.merged().judge()).isEqualTo("deterministic");
            assertThat(response.merged().text()).contains("first", "second");
        }
    }

    @Test
    void concurrentRequestsNeverExecuteMoreThanSixAgents() throws Exception {
        var active = new AtomicInteger();
        var maximum = new AtomicInteger();
        var entered = new CountDownLatch(6);
        var release = new CountDownLatch(1);
        ProductAgent bounded = new ProductAgent() {
            public String id() { return "bounded"; }
            public AgentResult run(AgentRequest request) {
                maximum.accumulateAndGet(active.incrementAndGet(), Math::max);
                entered.countDown();
                try { release.await(2, TimeUnit.SECONDS); }
                catch (InterruptedException failure) { Thread.currentThread().interrupt(); }
                finally { active.decrementAndGet(); }
                return new AgentResult(id(), "OK", "synthetic", List.of(), "test", "synthetic", 0, null, Map.of());
            }
        };
        var callers = Executors.newFixedThreadPool(8);
        try (var service = service(bounded)) {
            var futures = java.util.stream.IntStream.range(0, 8).mapToObj(index -> callers.submit(
                    () -> service.run(request(List.of("bounded"), "compare", 2000)))).toList();
            assertThat(entered.await(1, TimeUnit.SECONDS)).isTrue();
            release.countDown();
            for (var future : futures) assertThat(future.get(3, TimeUnit.SECONDS).results()).hasSize(1);
            assertThat(maximum.get()).isLessThanOrEqualTo(6);
        } finally { release.countDown(); callers.shutdownNow(); }
    }

    static MultiAgentRunService service(ProductAgent... agents) {
        var definitions = java.util.Arrays.stream(agents).map(agent -> entry(agent.id())).toList();
        return new MultiAgentRunService(new ProductAgentRegistry(configuration(definitions), List.of(agents), () -> null));
    }

    static MultiAgentRunService.RunRequest request(List<String> agents, String mode, long budgetMs) {
        return new MultiAgentRunService.RunRequest(agents, "Synthetic contract check", mode, "api", budgetMs);
    }

    static ProductAgent agent(String id, long delayMs, String status) {
        return new ProductAgent() {
            public String id() { return id; }
            public AgentResult run(AgentRequest request) {
                try { Thread.sleep(delayMs); }
                catch (InterruptedException failure) { Thread.currentThread().interrupt(); }
                return new AgentResult(id, status, id, List.of(), "test", "synthetic", 0, null, Map.of());
            }
        };
    }
}
