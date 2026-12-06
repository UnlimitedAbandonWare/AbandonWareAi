package com.example.lms.config;

import com.acme.aicore.adapters.ranking.MpAwareWeightedRrfRanking;
import com.acme.aicore.adapters.ranking.WeightedRrfRanking;
import com.acme.aicore.domain.model.RankedDoc;
import com.acme.aicore.domain.model.RankingParams;
import com.acme.aicore.domain.model.SearchBundle;
import com.acme.aicore.domain.ports.RankingPort;
import com.example.lms.guard.ProviderCredentialResolver;
import com.example.lms.infra.upstash.UpstashBackedWebCache;
import com.example.lms.infra.upstash.UpstashRateLimiter;
import com.example.lms.routing.ApiRoutingPolicySnapshot;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.rag.mp.LowRankWhiteningStats;
import dev.langchain4j.data.embedding.Embedding;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.web.reactive.function.client.WebClient;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Verifies Spring Boot {@code @ConditionalOnMissingBean} declaration-order wiring in
 * {@link AcmeWebSearchAdapterConfig}: default {@code WeightedRrfRanking} when
 * {@code rag.mp.fuser.enabled} is unset/false, and {@code MpAwareWeightedRrfRanking}
 * when {@code rag.mp.fuser.enabled=true}.
 */
class AcmeWebSearchMpRankingWiringTest {

    private ApplicationContextRunner baseRunner() {
        return new ApplicationContextRunner()
                .withInitializer(ctx -> {
                    var bf = ctx.getBeanFactory();
                    bf.registerSingleton("webClientBuilder", Mockito.mock(WebClient.Builder.class));
                    bf.registerSingleton("upstashBackedWebCache", Mockito.mock(UpstashBackedWebCache.class));
                    bf.registerSingleton("upstashRateLimiter", Mockito.mock(UpstashRateLimiter.class));
                    bf.registerSingleton("naverSearchService", Mockito.mock(NaverSearchService.class));
                    bf.registerSingleton("apiRoutingPolicySnapshot", Mockito.mock(ApiRoutingPolicySnapshot.class));
                    bf.registerSingleton("providerCredentialResolver", Mockito.mock(ProviderCredentialResolver.class));
                })
                .withUserConfiguration(AcmeWebSearchAdapterConfig.class)
                .withPropertyValues("adapter.acme-websearch.enabled=true");
    }

    @Test
    void defaultPropertyRegistersWeightedRrfRankingOnly() {
        baseRunner().run(ctx -> {
            assertNull(ctx.getStartupFailure());
            assertEquals(1, ctx.getBeansOfType(RankingPort.class).size());
            RankingPort port = ctx.getBean(RankingPort.class);
            assertInstanceOf(WeightedRrfRanking.class, port);
        });
    }

    @Test
    void explicitFalsePropertyRegistersWeightedRrfRankingOnly() {
        baseRunner()
                .withPropertyValues("rag.mp.fuser.enabled=false")
                .run(ctx -> {
                    assertNull(ctx.getStartupFailure());
                    assertEquals(1, ctx.getBeansOfType(RankingPort.class).size());
                    RankingPort port = ctx.getBean(RankingPort.class);
                    assertInstanceOf(WeightedRrfRanking.class, port);
                });
    }

    @Test
    void enabledPropertyActivatesMpAwareWeightedRrfRankingAndBoostsVectorWhenReady() {
        LowRankWhiteningStats stats = new LowRankWhiteningStats(8, 16, 64, 1e-6);
        float[] vec = new float[16];
        for (int i = 0; i < 70; i++) {
            vec[i % 16] = 0.25f + (i * 0.01f);
            stats.observe(Embedding.from(vec.clone()));
        }

        baseRunner()
                .withBean(LowRankWhiteningStats.class, () -> stats)
                .withPropertyValues(
                        "rag.mp.fuser.enabled=true",
                        "rag.mp.fuser.ready-seen=64",
                        "rag.mp.fuser.vector-boost=1.40",
                        "rag.mp.fuser.web-damp=0.90")
                .run(ctx -> {
                    assertNull(ctx.getStartupFailure());
                    assertEquals(1, ctx.getBeansOfType(RankingPort.class).size(),
                            "Declaration order must allow @ConditionalOnMissingBean to skip duplicate fallback");
                    RankingPort port = ctx.getBean(RankingPort.class);
                    assertInstanceOf(MpAwareWeightedRrfRanking.class, port);

                    SearchBundle webBundle = new SearchBundle("web", List.of(
                            new SearchBundle.Doc("doc-web", "Web Top", "snippet", "https://example.com/w", "2026-12-01")));
                    SearchBundle vecBundle = new SearchBundle("vector", List.of(
                            new SearchBundle.Doc("doc-vec", "Vec Top", "snippet", "https://docs.spring.io/v", "2026-12-01")));

                    List<RankedDoc> ranked = port.fuseAndRank(
                            List.of(webBundle, vecBundle),
                            RankingParams.defaults()).block();
                    assertNotNull(ranked);
                    assertEquals(2, ranked.size());
                    assertEquals("doc-vec", ranked.get(0).id(),
                            "MP-ready vector boost (1.40 > 0.90 web damp) must promote tie-rank vector document");
                });
    }
}
