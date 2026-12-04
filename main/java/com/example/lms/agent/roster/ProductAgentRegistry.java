package com.example.lms.agent.roster;

import com.example.lms.service.ChatService;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.function.Supplier;

/** Immutable configured roster. Missing implementations are visible as unavailable entries. */
public final class ProductAgentRegistry {
    private final ProductAgentsProperties properties;
    private final Map<String, ProductAgent> agents;
    private final Map<String, ProductAgentsProperties.Entry> definitions;

    /** Bind beans by their stable contract ID and construct configured prompt agents. */
    public ProductAgentRegistry(ProductAgentsProperties properties, Collection<ProductAgent> beans,
                                Supplier<ChatService> chatService) {
        this.properties = properties;
        if (!"awx.product-agents.v1".equals(properties.schema())) {
            throw new IllegalArgumentException("unsupported_roster_schema");
        }
        var implementations = new LinkedHashMap<String, ProductAgent>();
        for (var bean : beans) {
            if (implementations.putIfAbsent(bean.id(), bean) != null) {
                throw new IllegalArgumentException("duplicate_agent_bean_id");
            }
        }
        var configured = new LinkedHashMap<String, ProductAgentsProperties.Entry>();
        var resolved = new LinkedHashMap<String, ProductAgent>();
        for (var entry : properties.agents()) {
            validate(entry);
            if (configured.putIfAbsent(entry.id(), entry) != null) {
                throw new IllegalArgumentException("duplicate_agent_id");
            }
            ProductAgent agent = implementations.get(entry.id());
            if ("prompt".equals(entry.kind())) agent = new PromptAgent(entry, chatService);
            resolved.put(entry.id(), agent == null ? unavailable(entry.id()) : agent);
        }
        this.agents = java.util.Collections.unmodifiableMap(resolved);
        this.definitions = java.util.Collections.unmodifiableMap(configured);
    }

    /** Return all configured entries, including planned and disabled agents. */
    public List<RosterEntry> roster() {
        return definitions.values().stream().map(e -> new RosterEntry(e.id(), e.name(), e.role(),
                e.kind(), e.surfaces(), e.modelChain(), e.enabled(),
                properties.enabled() && e.enabled() && isAvailable(agents.get(e.id())), e.costTier())).toList();
    }

    /** Resolve an enabled entry. Missing beans resolve to a fail-soft unavailable adapter. */
    public Optional<ProductAgent> find(String id) {
        var definition = definitions.get(id);
        return properties.enabled() && definition != null && definition.enabled()
                ? Optional.of(agents.get(id)) : Optional.empty();
    }

    public boolean isInternalChatEligible(String id) {
        if (!"nova-core".equals(id)) return false;
        var definition = definitions.get(id);
        // Prompt agents call continueChat and must never be selected by the chat workflow.
        return properties.enabled() && definition != null && definition.enabled()
                && "bean".equals(definition.kind()) && definition.surfaces().contains("chat")
                && isAvailable(agents.get(id));
    }

    public boolean isPromptAgentInvocation(String systemPrompt) {
        return systemPrompt != null && definitions.values().stream()
                .anyMatch(entry -> "prompt".equals(entry.kind()) && systemPrompt.equals(entry.systemPrompt()));
    }

    boolean supports(String id, String surface) {
        return definitions.containsKey(id) && definitions.get(id).surfaces().contains(surface);
    }

    boolean enabled() { return properties.enabled(); }

    private static boolean isAvailable(ProductAgent agent) {
        try { return agent.available(); }
        catch (RuntimeException unavailable) { return false; }
    }

    private static void validate(ProductAgentsProperties.Entry entry) {
        if (entry.id() == null || !entry.id().matches("[a-z0-9]+(?:-[a-z0-9]+)*")
                || entry.name() == null || entry.role() == null
                || !List.of("bean", "prompt", "cli").contains(entry.kind())
                || entry.surfaces().isEmpty() || entry.modelChain().isEmpty()
                || !List.of("chat", "g2", "meta", "api").containsAll(entry.surfaces())) {
            throw new IllegalArgumentException("invalid_agent_configuration");
        }
        if (entry.modelChain().stream().anyMatch(model ->
                com.example.lms.llm.OpenAiCompatBaseUrl.isRetiredGroq(model, null, null))) {
            throw new IllegalArgumentException("provider_retired");
        }
        if ("prompt".equals(entry.kind()) && (entry.systemPrompt() == null || entry.systemPrompt().isBlank())) {
            throw new IllegalArgumentException("prompt_agent_requires_system_prompt");
        }
    }

    private static ProductAgent unavailable(String id) {
        return new ProductAgent() {
            public String id() { return id; }
            public boolean available() { return false; }
            public AgentResult run(AgentRequest request) {
                return new AgentResult(id, "SKIPPED", "", List.of(), null, null, 0,
                        "agent_unavailable", Map.of());
            }
        };
    }

    /** Public catalog view deliberately omits system instructions and implementation details. */
    public record RosterEntry(String id, String name, String role, String kind, List<String> surfaces,
                              List<String> modelChain, boolean enabled, boolean available, String costTier) { }
}
