package com.example.lms.agent.roster;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.web.OwnerKeyBootstrapFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.Cookie;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.io.ClassPathResource;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.userdetails.User;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class MultiAgentControllerTest {
    @Test
    void rosterBindsEachExistingBrowserOwnerAcrossWorkersAndJudge() throws Exception {
        var chat = mock(ChatService.class);
        when(chat.continueChat(any(ChatRequestDto.class)))
                .thenReturn(ChatResult.of("Synthetic result", "chatgpt-oauth:synthetic", false));
        var definitions = ProductAgentsProperties.load(new ClassPathResource("agents/product-agents.yml"));
        var registry = new ProductAgentRegistry(definitions, List.of(), () -> chat);
        try (var runs = new MultiAgentRunService(registry)) {
            var mvc = MockMvcBuilders.standaloneSetup(new MultiAgentController(registry, runs)).build();
            String body = "{\"agents\":[\"fact-check\",\"summarizer\"],\"mode\":\"merge\",\"message\":\"Synthetic\"}";
            for (var ownerKey : List.of("b41fb0aa-37b7-4c5b-8863-fead6d4ae0dc", "8c10c907-c8c2-4443-a57c-e16afd2434f1")) {
                mvc.perform(post("/api/agents/run").contentType("application/json")
                        .cookie(new Cookie(OwnerKeyBootstrapFilter.OWNER_KEY, ownerKey))
                        .content(body))
                        .andExpect(status().isOk());
                assertOwnerCalls(chat, AttachmentOwnerIdentity.forAnonymous(ownerKey).hash());
            }
            var user = new User("synthetic-signed-in", "", List.of());
            var principal = UsernamePasswordAuthenticationToken.authenticated(user, null, user.getAuthorities());
            mvc.perform(post("/api/agents/run").contentType("application/json").principal(principal).content(body))
                    .andExpect(status().isOk());
            assertOwnerCalls(chat, AttachmentOwnerIdentity.forAdministrator(user.getUsername()).hash());
        }
    }

    private static void assertOwnerCalls(ChatService chat, String ownerHash) {
        var calls = ArgumentCaptor.forClass(ChatRequestDto.class);
        verify(chat, times(3)).continueChat(calls.capture());
        assertThat(calls.getAllValues()).extracting(ChatRequestDto::getVerifiedRequestOwnerHash)
                .containsOnly(ownerHash);
        clearInvocations(chat);
    }

    @Test
    void publicRosterAndRunResponsesFollowTheWireContract() throws Exception {
        try (var context = new AnnotationConfigApplicationContext(BeanAdapterAgents.class,
                MultiAgentRunService.class, MultiAgentController.class)) {
            var mvc = MockMvcBuilders.standaloneSetup(context.getBean(MultiAgentController.class)).build();
            var mapper = new ObjectMapper();
            var response = mvc.perform(get("/api/agents")).andExpect(status().isOk()).andReturn().getResponse();
            var catalog = mapper.readTree(response.getContentAsByteArray());
            assertThat(catalog.isArray()).isTrue();
            assertThat(catalog.size()).isEqualTo(16);
            assertThat(catalog.get(0).has("systemPrompt")).isFalse();
            var runResponse = mvc.perform(post("/api/agents/run").contentType("application/json")
                    .content("{\"agents\":[\"web-hybrid\",\"rag-local\"],\"message\":\"Synthetic\",\"budgetMs\":500}"))
                    .andExpect(status().isOk()).andReturn().getResponse();
            var run = mapper.readTree(runResponse.getContentAsByteArray());
            assertThat(run.get("runId").asText()).isNotBlank();
            assertThat(run.get("results").size()).isEqualTo(2);
            assertThat(run.get("results").get(0).get("status").asText()).isEqualTo("SKIPPED");
            assertThat(run.get("results").get(1).get("status").asText()).isEqualTo("SKIPPED");
        }
    }

    @Test
    void invalidSelectionAndOversizedBudgetReturn400() throws Exception {
        try (var context = new AnnotationConfigApplicationContext(BeanAdapterAgents.class,
                MultiAgentRunService.class, MultiAgentController.class)) {
            var mvc = MockMvcBuilders.standaloneSetup(context.getBean(MultiAgentController.class)).build();
            for (String selection : java.util.List.of("[\"unknown\"]", "[\"a\",\"b\",\"c\",\"d\"]")) {
                mvc.perform(post("/api/agents/run").contentType("application/json")
                        .content("{\"agents\":" + selection + ",\"message\":\"Synthetic\"}"))
                        .andExpect(status().isBadRequest());
            }
            mvc.perform(post("/api/agents/run").contentType("application/json")
                    .content("{\"agents\":[\"web-hybrid\"],\"message\":\"Synthetic\",\"budgetMs\":45001}"))
                    .andExpect(status().isBadRequest());
        }
    }
}
