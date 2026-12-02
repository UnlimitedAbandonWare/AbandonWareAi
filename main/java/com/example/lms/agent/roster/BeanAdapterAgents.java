package com.example.lms.agent.roster;

import com.example.lms.assist.NovaFocusAnswer;
import com.example.lms.assist.NovaFocusHistoryService;
import com.example.lms.g2.agent.G2AgentAnswerPipeline;
import com.example.lms.g2.agent.cli.G2CliBackend;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.service.ChatService;
import com.example.lms.service.rag.orchestrator.UnifiedRagOrchestrator;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.core.io.ClassPathResource;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.BiFunction;
import java.util.function.Supplier;
import static com.example.lms.agent.roster.ProductAgent.*;

/** Lazy adapters keep roster discovery independent of optional model and retrieval beans. */
@Configuration(proxyBeanMethods = false)
class BeanAdapterAgents {
    @Bean
    ProductAgentsProperties productAgentsProperties(Environment environment) {
        var loaded = ProductAgentsProperties.load(new ClassPathResource("agents/product-agents.yml"));
        return new ProductAgentsProperties(loaded.schema(),
                environment.getProperty("product-agents.enabled", Boolean.class, loaded.enabled()), loaded.agents());
    }

    @Bean
    ProductAgentRegistry productAgentRegistry(ProductAgentsProperties properties, List<ProductAgent> agents,
                                             ObjectProvider<ChatService> chatService) {
        return new ProductAgentRegistry(properties, agents, chatService::getIfAvailable);
    }

    @Bean
    ProductAgent webHybridProductAgent(ObjectProvider<HybridWebSearchProvider> provider) {
        return adapter("web-hybrid", provider::getIfAvailable, (web, request) -> {
            if (!web.isEnabled()) return AgentResult.failed("web-hybrid", "search_disabled", 0);
            var snippets = web.search(request.message(), 4);
            return new AgentResult("web-hybrid", snippets.isEmpty() ? "FAILED" : "PARTIAL",
                    String.join("\n\n", snippets), List.of(), "hybrid-search", null, 0,
                    snippets.isEmpty() ? "no_evidence" : "retrieval_only", Map.of("evidenceCount", snippets.size()));
        });
    }

    @Bean
    ProductAgent ragLocalProductAgent(ObjectProvider<UnifiedRagOrchestrator> provider) {
        return adapter("rag-local", provider::getIfAvailable, (rag, request) -> {
            var query = new UnifiedRagOrchestrator.QueryRequest();
            query.query = request.message();
            query.useWeb = false;
            query.enableQueryAnalysis = false;
            query.topK = 4;
            var response = rag.query(query);
            var documents = response == null || response.results == null
                    ? List.<UnifiedRagOrchestrator.Doc>of() : response.results;
            var citations = documents.stream().filter(d -> PromptAgent.isHttpUrl(d.source))
                    .map(d -> new Citation(d.title, d.source, "rag-local")).toList();
            var text = String.join("\n\n", documents.stream().map(d -> d.snippet == null ? "" : d.snippet)
                    .filter(s -> !s.isBlank()).toList());
            return new AgentResult("rag-local", text.isBlank() ? "FAILED" : "PARTIAL", text,
                    citations, "unified-rag", null, 0, text.isBlank() ? "no_evidence" : "retrieval_only",
                    Map.of("evidenceCount", documents.size()));
        });
    }

    @Bean
    ProductAgent focusLiveProductAgent(ObjectProvider<NovaFocusAnswer> provider) {
        return adapter("focus-live", provider::getIfAvailable, (focus, request) -> {
            // Public stateless runs use an empty context and never acquire another owner's memory.
            var context = new NovaFocusHistoryService.Context(List.of(), "", List.of());
            var answer = focus.answerResult(null, request.message(), null, null, context, null,
                    () -> !Thread.currentThread().isInterrupted());
            var outcome = answer.modelOutcome();
            return new AgentResult("focus-live", answer.text() == null || answer.text().isBlank() ? "FAILED" : "OK",
                    answer.text(), List.of(), outcome == null ? null : outcome.effectiveRoute(),
                    outcome == null ? null : outcome.effectiveModel(), 0,
                    answer.noticeReason() != null ? answer.noticeReason() : outcome == null ? null : outcome.reasonCode(), Map.of());
        });
    }

    @Bean
    ProductAgent g2AnswerProductAgent(ObjectProvider<G2AgentAnswerPipeline> provider) {
        return adapter("g2-answer", () -> {
            var pipeline = provider.getIfAvailable();
            return pipeline != null && pipeline.isEnabled() ? pipeline : null;
        }, (pipeline, request) -> {
            var answer = pipeline.answer(request.message(), request.history());
            boolean fallback = answer.fallbackReason() != null && !"none".equals(answer.fallbackReason());
            return new AgentResult("g2-answer", answer.content() == null || answer.content().isBlank()
                    ? "FAILED" : fallback ? "PARTIAL" : "OK", answer.content(), List.of(),
                    PromptAgent.provider(answer.modelUsed()), answer.modelUsed(), 0,
                    fallback ? answer.fallbackReason() : null, Map.of("evidenceCounts", answer.evidenceCounts()));
        });
    }

    @Bean
    ProductAgent cliToolsProductAgent(ObjectProvider<G2CliBackend> backends) {
        // This adapter's execution allowlist contains only the existing subscription-backed Codex backend.
        return adapter("cli-tools", () -> backends.orderedStream().filter(b -> "codex".equals(b.id()))
                .findFirst().orElse(null), (backend, request) -> {
            try {
                var turn = new G2CliBackend.Turn(UUID.randomUUID().toString(), request.message(),
                        List.of(), null, false);
                var answer = backend.answer(turn, request.budget());
                return new AgentResult("cli-tools", answer.content().isBlank() ? "FAILED" : "OK", answer.content(),
                        List.of(), answer.backendId(), answer.model(), answer.elapsedMs(), null, Map.of());
            } catch (com.example.lms.g2.agent.cli.BackendFailure failure) {
                return AgentResult.failed("cli-tools", PromptAgent.failureReason(failure), 0);
            }
        });
    }

    @Bean
    ProductAgent memoryPersonalProductAgent() {
        // No owner credential exists in the public run DTO. Keep the registered adapter unavailable.
        return adapter("memory-personal", () -> null,
                (ignored, request) -> AgentResult.failed("memory-personal", "owner_context_required", 0));
    }

    static <T> ProductAgent adapter(String id, Supplier<T> target, BiFunction<T, AgentRequest, AgentResult> run) {
        return new ProductAgent() {
            public String id() { return id; }
            public boolean available() { return target.get() != null; }
            public AgentResult run(AgentRequest request) {
                try {
                    var bean = target.get();
                    if (bean == null) return new AgentResult(id, "SKIPPED", "", List.of(), null, null,
                            0, "agent_unavailable", Map.of());
                    return run.apply(bean, request);
                } catch (RuntimeException failure) {
                    return AgentResult.failed(id, PromptAgent.failureReason(failure), 0);
                }
            }
        };
    }
}
