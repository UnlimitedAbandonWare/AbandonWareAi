package com.example.lms.agent.roster;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.HttpClientErrorException;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class PromptAgentTest {
    @Test
    void routesSystemPromptAndModelThroughTheExistingChatService() {
        var service = mock(ChatService.class);
        when(service.continueChat(any(ChatRequestDto.class)))
                .thenReturn(ChatResult.of("Synthetic", "chatgpt-oauth:gpt-5.6-luna", false));
        var result = new PromptAgent(definition(), () -> service).run(request());
        var captured = ArgumentCaptor.forClass(ChatRequestDto.class);
        verify(service).continueChat(captured.capture());
        assertThat(captured.getValue().getSystemPrompt()).isEqualTo("Use supplied evidence.");
        assertThat(captured.getValue().getModel()).isEqualTo("chatgpt-oauth:gpt-5.6-luna");
        assertThat(captured.getValue().isStrictModelSelection()).isTrue();
        assertThat(captured.getValue().getMemoryMode()).isEqualTo("ephemeral");
        assertThat(result.status()).isEqualTo("OK");
        assertThat(result.model()).isEqualTo("chatgpt-oauth:gpt-5.6-luna");
    }

    @Test
    void authorizationAndRateLimitErrorsStopTheModelChain() {
        for (var status : List.of(HttpStatus.UNAUTHORIZED, HttpStatus.FORBIDDEN, HttpStatus.TOO_MANY_REQUESTS)) {
            var service = mock(ChatService.class);
            when(service.continueChat(any(ChatRequestDto.class)))
                    .thenThrow(HttpClientErrorException.create(status, "redacted", null, null, null));
            var result = new PromptAgent(definition(), () -> service).run(request());
            assertThat(result.status()).isEqualTo("FAILED");
            assertThat(result.reasonCode()).isEqualTo("provider_http_" + status.value());
            verify(service, times(1)).continueChat(any(ChatRequestDto.class));
        }
    }

    private static ProductAgentsProperties.Entry definition() {
        return new ProductAgentsProperties.Entry("synthetic", "Synthetic", "Test", "prompt", List.of("api"),
                List.of("chatgpt-oauth:gpt-5.6-luna", "chatgpt-oauth:gpt-6.1-terra"), true,
                "subscription", "Use supplied evidence.");
    }

    private static ProductAgent.AgentRequest request() {
        return new ProductAgent.AgentRequest("Synthetic", List.of(), null, "api", Duration.ofSeconds(2), Map.of());
    }
}
