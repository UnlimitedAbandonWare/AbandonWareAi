package com.example.lms.api;

import com.example.lms.service.rag.langgraph.RagOrchestratorFacade;
import java.util.concurrent.ExecutorService;
import jakarta.servlet.FilterChain;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.junit.jupiter.api.Assertions.assertThrows;

class RagRuntimeIsolationFocusedTest {
    private final ApplicationContextRunner contexts = new ApplicationContextRunner()
            .withUserConfiguration(RagOrchestratorController.class)
            .withBean(RagOrchestratorFacade.class, () -> mock(RagOrchestratorFacade.class))
            .withBean("ragEndpointExecutor", ExecutorService.class, () -> mock(ExecutorService.class));

    @Test
    void llmServingKeepsTheInternalRagFacadeButDoesNotHostStandaloneEndpoints() {
        contexts.withInitializer(context -> context.getEnvironment().setActiveProfiles("llm-serving"))
                .run(context -> {
                    assertThat(context).hasSingleBean(RagOrchestratorFacade.class);
                    assertThat(context).doesNotHaveBean(RagOrchestratorController.class);
                });
    }

    @Test
    void standaloneRagStillUsesTheCanonicalController() {
        contexts.withInitializer(context -> context.getEnvironment().setActiveProfiles("standalone-rag"))
                .run(context -> assertThat(context).hasSingleBean(RagOrchestratorController.class));
    }

    @Test
    void ragProcessOnlyAdmitsItsOwnEndpointsAndHealth() throws Exception {
        var boundary = new RagStandaloneHttpBoundary(new MockEnvironment().withProperty("server.address", "127.0.0.1"));
        var allowed = new MockHttpServletRequest("POST", "/api/rag/query");
        var response = new MockHttpServletResponse();
        var chain = mock(FilterChain.class);
        boundary.doFilter(allowed, response, chain);
        verify(chain).doFilter(allowed, response);

        for (String wrongPath : new String[]{"/chat", "/api/chat/stream", "/api/chat/sync", "/assets/dabark/", "/display/meta/"}) {
            var denied = new MockHttpServletResponse();
            var untouched = mock(FilterChain.class);
            boundary.doFilter(new MockHttpServletRequest("POST", wrongPath), denied, untouched);
            assertThat(denied.getStatus()).isEqualTo(404);
            verifyNoInteractions(untouched);
        }
    }

    @Test
    void rejectsOverlappingRolesOrPublicBinding() {
        var nonLoopback = new MockEnvironment().withProperty("server.address", "0.0.0.0");
        assertThrows(IllegalStateException.class, () -> new RagStandaloneHttpBoundary(nonLoopback));
        var combined = new MockEnvironment().withProperty("server.address", "127.0.0.1");
        combined.setActiveProfiles("standalone-rag", "llm-serving");
        assertThrows(IllegalStateException.class, () -> new RagStandaloneHttpBoundary(combined));
    }
}
