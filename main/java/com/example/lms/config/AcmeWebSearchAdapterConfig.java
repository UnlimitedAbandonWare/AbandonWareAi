package com.example.lms.config;

import com.acme.aicore.adapters.search.CachedWebSearch;
import com.acme.aicore.adapters.ranking.MpAwareWeightedRrfRanking;
import com.acme.aicore.adapters.ranking.WeightedRrfRanking;
import com.acme.aicore.domain.ports.RankingPort;
import com.acme.aicore.domain.ports.WebSearchProvider;
import com.abandonware.ai.agent.integrations.AcmeAICoreGateway;
import com.abandonware.ai.agent.integrations.WebSearchGateway;
import com.example.lms.service.rag.mp.LowRankWhiteningStats;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.context.annotation.Bean;
import java.util.List;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.FilterType;
import org.springframework.context.annotation.Primary;

/**
 * Bridges the "com.acme.aicore.adapters.search" web-search adapter components into the main Spring context.
 *
 * <p>Spring Boot's default component scan is rooted at {@code com.example.lms}, so beans under
 * {@code com.acme.aicore.adapters.search} will not be discovered unless explicitly scanned.</p>
 *
 * <p>Important: {@link CachedWebSearch} is excluded from scanning because {@link LangChainConfig}
 * registers it via a {@code @Bean} method. Scanning both would create duplicate bean definitions.</p>
 */
@Configuration
@ConditionalOnProperty(prefix = "adapter.acme-websearch", name = "enabled", havingValue = "true", matchIfMissing = false)
@ComponentScan(
        basePackages = {"com.acme.aicore.adapters.search"},
        excludeFilters = {
                @ComponentScan.Filter(type = FilterType.ASSIGNABLE_TYPE, classes = CachedWebSearch.class)
        }
)
public class AcmeWebSearchAdapterConfig {
    /**
     * Declared BEFORE {@link #acmeWebSearchRanking()} so Spring Boot's sequential
     * {@code @ConditionalOnMissingBean(RankingPort.class)} check sees the MP-aware
     * primary ranking bean when {@code rag.mp.fuser.enabled=true}, while keeping
     * {@link WeightedRrfRanking} as the default when unset or false.
     */
    @Bean
    @Primary
    @ConditionalOnProperty(prefix = "rag.mp.fuser", name = "enabled", havingValue = "true", matchIfMissing = false)
    public RankingPort mpAwareAcmeWebSearchRanking(
            ObjectProvider<LowRankWhiteningStats> statsProvider,
            @Value("${rag.mp.fuser.vector-boost:1.15}") double vectorBoostReady,
            @Value("${rag.mp.fuser.web-damp:1.00}") double webDampReady,
            @Value("${rag.mp.fuser.ready-seen:200}") long readySeenThreshold) {
        return new MpAwareWeightedRrfRanking(
                statsProvider == null ? null : statsProvider.getIfAvailable(),
                new WeightedRrfRanking(),
                vectorBoostReady,
                webDampReady,
                readySeenThreshold);
    }

    @Bean
    @ConditionalOnMissingBean(RankingPort.class)
    public RankingPort acmeWebSearchRanking() {
        return new WeightedRrfRanking();
    }

    @Bean
    @ConditionalOnMissingBean(WebSearchGateway.class)
    public WebSearchGateway agentWebSearchGateway(List<WebSearchProvider> providers, RankingPort ranking,
            com.example.lms.routing.ApiRoutingPolicySnapshot policy,
            com.example.lms.guard.ProviderCredentialResolver credentials) {
        return new AcmeAICoreGateway(providers, ranking, policy, credentials);
    }
}
