package com.example.lms.agent.nova;

import com.example.lms.agent.roster.ProductAgent;
import com.example.lms.agent.roster.ProductAgentsProperties;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.llm.DynamicChatModelFactory;
import com.example.lms.llm.RequestedModelSelection;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.service.ChatModelCatalogService;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.rag.content.Content;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.stream.IntStream;

/**
 * Runs the roster's correction, retrieval, composition and verification pipeline.
 * <p>Collaborating Spring beans own provider policy. Invocation state stays local to run().
 */
@Component
public class NovaCoreAgent implements ProductAgent {
    private final NovaCorePlanner planner;
    private final NovaCoreVerifier verifier;
    private final ObjectProvider<DynamicChatModelFactory> factories;
    private final ObjectProvider<PromptBuilder> prompts;
    private final ObjectProvider<ChatModelCatalogService> catalogs;
    private final ObjectProvider<ProductAgentsProperties> properties;

    /** Injects existing provider and prompt owners without creating another provider route. */
    public NovaCoreAgent(NovaCorePlanner planner, NovaCoreVerifier verifier,
                         ObjectProvider<DynamicChatModelFactory> factories, ObjectProvider<PromptBuilder> prompts,
                         ObjectProvider<ChatModelCatalogService> catalogs, ObjectProvider<ProductAgentsProperties> properties) {
        this.planner = planner;
        this.verifier = verifier;
        this.factories = factories;
        this.prompts = prompts;
        this.catalogs = catalogs;
        this.properties = properties;
    }

    /** Returns the stable roster id. */
    @Override
    public String id() {
        return "nova-core";
    }

    /** Checks dependency presence without calling a provider. */
    @Override
    public boolean available() {
        return planner.available() && factories.getIfAvailable() != null && prompts.getIfAvailable() != null
                && catalogs.getIfAvailable() != null && properties.getIfAvailable() != null;
    }

    /** Returns a bounded, fail-soft result, including for null input and provider failure. */
    @Override
    public AgentResult run(AgentRequest request) {
        long began = System.nanoTime();
        if (request == null || request.message().isBlank()) return AgentResult.failed(id(), "empty_request", 0);
        var budget = new NovaCorePlanner.Budget(request.budget());
        var trace = new LinkedHashMap<String, Object>();
        // The original is retained only in the explicitly requested result trace, never in logs/TraceStore.
        trace.put("nova.core.original", request.message());
        trace.put("nova.core.stages", List.of("correct", "decide", "retrieve", "compose", "verify"));
        trace.put("nova.core.budget.totalMs", budget.totalMs());
        try {
            var chain = modelChain(request);
            if (chain.stream().anyMatch(model -> com.example.lms.llm.OpenAiCompatBaseUrl.isRetiredGroq(model, null, null))) {
                return new AgentResult(id(), "FAILED", "", List.of(), null, null, 0,
                        "provider_retired", trace);
            }
            var plan = planner.prepare(request, budget, trace);
            var evidence = plan.evidence();
            var context = promptContext(request, plan);
            var composed = planner.stage("compose", budget, 35,
                    () -> compose(request, chain, context, budget.share(35)), null, trace);
            String draft = composed == null ? fallback(evidence) : composed.text();
            var verified = planner.stage("verify", budget, 10,
                    () -> verifier.verify(draft, evidence, context), null, trace);
            String text = draft;
            trace.put("nova.core.verify.mode", verifier.mode());
            if (verified != null) {
                text = verified.text();
                trace.put("nova.core.verify.unsupported", verified.unsupported());
                trace.put("nova.core.verify.invalidCitations", verified.invalidCitations());
                trace.put("nova.core.verify.judgeCalls", verified.judgeCalls());
            }
            if ("on".equals(verifier.mode()) && (verified == null || verified.unsupported() > 0
                    || verified.invalidCitations() > 0)) text = "확인 필요. " + text;
            if ("g2".equalsIgnoreCase(request.surface())) text = shortAnswer(text);
            trace.put("nova.core.model.requested", composed == null ? null : composed.requestedModel());
            trace.put("nova.core.model.actual", composed == null ? null : composed.actualModel());
            boolean partial = plan.partial() || composed == null || verified == null;
            return new AgentResult(id(), partial ? "PARTIAL" : "OK", text,
                    evidence.stream().map(NovaCorePlanner.Evidence::citation).toList(),
                    composed == null ? null : composed.provider(), composed == null ? null : composed.actualModel(),
                    (System.nanoTime() - began) / 1_000_000, partial ? "nova_core_partial" : null, trace);
        } catch (RuntimeException failure) {
            // fail-soft: construction/configuration failures retain redacted diagnostics and a typed result.
            trace.put("nova.core.failure.type", failure.getClass().getSimpleName());
            return new AgentResult(id(), "FAILED", "확인 필요", List.of(), null, null,
                    (System.nanoTime() - began) / 1_000_000, "nova_core_unavailable", trace);
        }
    }

    private List<String> modelChain(AgentRequest request) {
        String override = request.options().get("modelChain");
        if (override != null) return Arrays.stream(override.split(",")).map(String::strip).filter(s -> !s.isEmpty()).toList();
        var config = properties.getIfAvailable();
        if (config == null) return List.of();
        return config.agents().stream().filter(entry -> id().equals(entry.id()))
                .findFirst().map(ProductAgentsProperties.Entry::modelChain).orElse(List.of());
    }

    private Composition compose(AgentRequest request, List<String> chain, PromptContext context, long timeoutMs) {
        var catalog = catalogs.getIfAvailable();
        var factory = factories.getIfAvailable();
        var builder = prompts.getIfAvailable();
        if (catalog == null || factory == null || builder == null) return null;
        var choice = chain.stream().map(id -> catalog.resolve(id, request.ownerHash()).orElse(null))
                .filter(Objects::nonNull).filter(ChatModelCatalogService.Choice::selectable)
                .filter(row -> !row.provider().toLowerCase(Locale.ROOT).startsWith("groq")).findFirst().orElse(null);
        if (choice == null) return null;
        RequestedModelSelection.begin(choice.id(), request.ownerHash());
        // Zero provider retries is mandatory. The planner also bounds queueing and the complete call.
        int timeoutSeconds = (int) Math.max(1, Math.min(15, timeoutMs / 1000));
        var model = factory.lcWithTimeout(choice.id(), 0.2, null, null, null,
                "g2".equalsIgnoreCase(request.surface()) ? 256 : 1024, timeoutSeconds, 0);
        ChatResponse response = model == null ? null : model.chat(List.of(UserMessage.from(builder.build(context))));
        if (response == null || response.aiMessage() == null || response.aiMessage().text() == null
                || response.aiMessage().text().isBlank()) return null;
        String actual = response.metadata() == null ? null : response.metadata().modelName();
        return new Composition(response.aiMessage().text(), choice.provider(), choice.id(), actual);
    }

    private PromptContext promptContext(AgentRequest request, NovaCorePlanner.Plan plan) {
        var evidence = plan.evidence();
        var items = IntStream.range(0, evidence.size()).mapToObj(index -> {
            var item = evidence.get(index);
            return Content.from(TextSegment.from("[" + (index + 1) + "] " + item.text()));
        }).toList();
        var metadata = IntStream.range(0, evidence.size()).mapToObj(index -> {
            var citation = evidence.get(index).citation();
            return new RagEvidenceMetadata("[" + (index + 1) + "]", citation.source(), citation.title(),
                    citation.url(), null, null, null, index + 1, null, null);
        }).toList();
        var builder = PromptContext.builder().userQuery(plan.query()).rag(items).evidence(metadata)
                .sourceUrls(evidence.stream().map(item -> item.citation().url()).filter(Objects::nonNull).toList())
                .history(request.history().stream().map(turn -> turn.getOrDefault("content", ""))
                        .filter(Objects::nonNull).limit(6).collect(java.util.stream.Collectors.joining("\n")))
                .citationStyle("inline").targetTokenBudgetOut(1024);
        if ("g2".equalsIgnoreCase(request.surface())) builder.focusAnswerLengthChars(240).targetTokenBudgetOut(256);
        return builder.build();
    }

    private static String fallback(List<NovaCorePlanner.Evidence> evidence) {
        String text = evidence.stream().map(NovaCorePlanner.Evidence::text).limit(3)
                .collect(java.util.stream.Collectors.joining("\n"));
        return text.isBlank() ? "근거를 찾지 못했습니다. 확인 필요." : text;
    }

    private static String shortAnswer(String text) {
        String clean = text.replaceAll("https?://[^\\s)]+", "").strip();
        return clean.substring(0, clean.offsetByCodePoints(0, Math.min(240, clean.codePointCount(0, clean.length()))));
    }

    private record Composition(String text, String provider, String requestedModel, String actualModel) { }
}
