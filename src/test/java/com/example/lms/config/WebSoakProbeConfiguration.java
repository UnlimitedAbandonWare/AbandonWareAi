package com.example.lms.config;

import ai.abandonware.nova.orch.probe.WebSoakKpiProbeController;
import ai.abandonware.nova.orch.probe.WebSoakKpiProbeService;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(name = "nova.orch.enabled", havingValue = "true", matchIfMissing = true)
class WebSoakProbeConfiguration {

    @Bean
    @ConditionalOnProperty(prefix = "probe.websoak-kpi", name = "enabled", havingValue = "true")
    WebSoakKpiProbeService webSoakKpiProbeService(
            HybridWebSearchProvider provider, Environment environment, ObjectMapper objectMapper) {
        return new WebSoakKpiProbeService(provider, environment, objectMapper);
    }

    @Bean
    @ConditionalOnProperty(prefix = "probe.websoak-kpi", name = "enabled", havingValue = "true")
    WebSoakKpiProbeController webSoakKpiProbeController(
            WebSoakKpiProbeService service, Environment environment) {
        return new WebSoakKpiProbeController(service, environment);
    }
}
