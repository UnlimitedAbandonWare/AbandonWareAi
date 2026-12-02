package com.example.lms.config;

import com.example.lms.llm.gateway.LlmGatewayException;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.web.reactive.function.client.ClientRequest;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.ExchangeFunction;
import reactor.core.publisher.Mono;

import java.net.URI;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class WebClientConfigRetiredProviderTest {

    @Test
    void rejectsAbsoluteRetiredHostBeforeExchangeAndAllowsOtherHosts() {
        var calls = new AtomicInteger();
        ExchangeFunction exchange = ignored -> {
            calls.incrementAndGet();
            return Mono.just(ClientResponse.create(HttpStatus.OK).build());
        };
        var retired = ClientRequest.create(HttpMethod.POST, URI.create("https://api.groq.com/openai/v1/chat/completions"))
                .build();
        var failure = assertThrows(LlmGatewayException.class,
                () -> WebClientConfig.denyRetiredProvider(retired, exchange).block());
        assertEquals("provider_retired", failure.reasonCode());
        assertEquals(0, calls.get());

        var allowed = ClientRequest.create(HttpMethod.POST, URI.create("https://api.x.ai/v1/chat/completions")).build();
        assertEquals(HttpStatus.OK, WebClientConfig.denyRetiredProvider(allowed, exchange).block().statusCode());
        assertEquals(1, calls.get());
    }
}
