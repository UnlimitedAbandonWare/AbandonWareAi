package com.example.lms.agent.roster;

import org.springframework.beans.factory.config.YamlPropertiesFactoryBean;
import org.springframework.boot.context.properties.bind.Bindable;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.context.properties.source.MapConfigurationPropertySource;
import org.springframework.core.io.Resource;
import java.util.List;
import java.util.Objects;

/** Immutable roster configuration, loaded without changing global application properties. */
public record ProductAgentsProperties(String schema, boolean enabled, List<Entry> agents) {
    public ProductAgentsProperties {
        agents = agents == null ? List.of() : List.copyOf(agents);
    }

    /** Load the versioned product-agents YAML through Spring's existing YAML binder. */
    public static ProductAgentsProperties load(Resource resource) {
        var yaml = new YamlPropertiesFactoryBean();
        yaml.setResources(resource);
        var properties = Objects.requireNonNull(yaml.getObject(), "roster_configuration_missing");
        return new Binder(new MapConfigurationPropertySource(properties))
                .bind("product-agents", Bindable.of(ProductAgentsProperties.class))
                .orElseThrow(() -> new IllegalArgumentException("roster_configuration_missing"));
    }

    /** One configured agent. Disabled entries remain visible and cannot be executed. */
    public record Entry(String id, String name, String role, String kind, List<String> surfaces,
                        List<String> modelChain, boolean enabled, String costTier, String systemPrompt) {
        public Entry {
            surfaces = surfaces == null ? List.of() : List.copyOf(surfaces);
            modelChain = modelChain == null ? List.of() : List.copyOf(modelChain);
        }
    }
}
