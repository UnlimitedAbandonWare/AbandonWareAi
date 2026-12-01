package com.example.lms.agent.roster;

import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import java.util.List;
import static org.assertj.core.api.Assertions.*;

class ProductAgentRegistryTest {
    @Test
    void loadsSixteenEntriesAndKeepsDisabledEntriesOutOfExecution() {
        var configuration = ProductAgentsProperties.load(new ClassPathResource("agents/product-agents.yml"));
        var registry = new ProductAgentRegistry(configuration, List.of(), () -> null);
        assertThat(configuration.agents()).hasSize(16);
        assertThat(registry.roster()).hasSize(16);
        assertThat(registry.find("cli-tools")).isEmpty();
        assertThat(registry.find("meta-display")).isEmpty();
        assertThat(registry.find("image-plugin")).isEmpty();
        assertThat(registry.find("web-hybrid")).isPresent();
        assertThat(registry.find("web-hybrid").orElseThrow().available()).isFalse();
    }

    @Test
    void rejectsDuplicateIdsAndGroqFirstModels() {
        var entry = entry("test-agent");
        assertThatIllegalArgumentException().isThrownBy(() -> new ProductAgentRegistry(
                configuration(List.of(entry, entry)), List.of(), () -> null));
        var groqFirst = new ProductAgentsProperties.Entry("test-agent", "Test", "Synthetic", "prompt",
                List.of("api"), List.of("groq/model", "chatgpt-oauth:gpt-5.6-luna"), true,
                "subscription", "Use supplied evidence.");
        assertThatIllegalArgumentException().isThrownBy(() -> new ProductAgentRegistry(
                configuration(List.of(groqFirst)), List.of(), () -> null));
    }

    static ProductAgentsProperties.Entry entry(String id) {
        return new ProductAgentsProperties.Entry(id, id, "Synthetic", "bean", List.of("api"),
                List.of("chatgpt-oauth:gpt-5.6-luna"), true, "subscription", null);
    }

    static ProductAgentsProperties configuration(List<ProductAgentsProperties.Entry> entries) {
        return new ProductAgentsProperties("awx.product-agents.v1", true, entries);
    }
}
