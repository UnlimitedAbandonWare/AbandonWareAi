package com.example.lms.agent.roster;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import static org.assertj.core.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class MultiAgentControllerTest {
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
