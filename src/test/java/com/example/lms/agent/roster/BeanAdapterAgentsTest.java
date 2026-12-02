package com.example.lms.agent.roster;

import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.service.rag.orchestrator.UnifiedRagOrchestrator;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.support.DefaultListableBeanFactory;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class BeanAdapterAgentsTest {
    @Test
    void webAdapterUsesTheExistingHybridProvider() {
        var provider = mock(HybridWebSearchProvider.class);
        when(provider.isEnabled()).thenReturn(true);
        when(provider.search("Synthetic", 4)).thenReturn(List.of("Supplied evidence"));
        var factory = new DefaultListableBeanFactory();
        factory.registerSingleton("web", provider);
        var agent = new BeanAdapterAgents().webHybridProductAgent(factory.getBeanProvider(HybridWebSearchProvider.class));
        var result = agent.run(request());
        assertThat(result.status()).isEqualTo("PARTIAL");
        assertThat(result.text()).isEqualTo("Supplied evidence");
        verify(provider).search("Synthetic", 4);
    }

    @Test
    void localRagAdapterDoesNotEnableWebOrAdditionalQueryAnalysis() {
        var provider = mock(UnifiedRagOrchestrator.class);
        when(provider.query(any())).thenReturn(new UnifiedRagOrchestrator.QueryResponse());
        var factory = new DefaultListableBeanFactory();
        factory.registerSingleton("rag", provider);
        var agent = new BeanAdapterAgents().ragLocalProductAgent(factory.getBeanProvider(UnifiedRagOrchestrator.class));
        agent.run(request());
        var captured = ArgumentCaptor.forClass(UnifiedRagOrchestrator.QueryRequest.class);
        verify(provider).query(captured.capture());
        assertThat(captured.getValue().useWeb).isFalse();
        assertThat(captured.getValue().enableQueryAnalysis).isFalse();
    }

    private static ProductAgent.AgentRequest request() {
        return new ProductAgent.AgentRequest("Synthetic", List.of(), null, "api", Duration.ofSeconds(1), Map.of());
    }
}
