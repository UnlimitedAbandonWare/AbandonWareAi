package com.example.lms.api;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Wire-contract test for GET /api/public/g2/even-agent-connection.
 * SSOT: docs/kb/2026-11-09-even-g2-byoa-agent-url-spec.md — endpointPath follows the
 * /v1/chat/completions spec while /api/chat/sync remains the accepted compatibility value.
 */
class EvenAgentConnectionControllerTest {

    private final MockMvc mvc = MockMvcBuilders.standaloneSetup(new EvenAgentConnectionController()).build();
    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void evenAgentConnectionMetadataFollowsTheWireContract() throws Exception {
        var response = mvc.perform(get("/api/public/g2/even-agent-connection")
                        .accept(MediaType.APPLICATION_JSON))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_JSON))
                .andReturn().getResponse();
        JsonNode meta = mapper.readTree(response.getContentAsByteArray());
        assertThat(meta.get("schemaVersion").asText()).isEqualTo("awx.g2.even-agent-connection.v1");
        assertThat(meta.get("endpointPath").asText())
                .as("endpointPath must be the BYOA spec path or the accepted compatibility path")
                .isIn("/v1/chat/completions", "/api/chat/sync");
        assertThat(meta.get("settingsPath").asText()).isEqualTo("/assets/g2-agent/index.html");
        assertThat(meta.get("suggestedName").asText()).isEqualTo("AbandonWare AI");
        assertThat(meta.get("answerBudgetMs").asInt()).isPositive();
        assertThat(meta.get("primaryChatPath").asText()).isEqualTo("/chat");
        assertThat(meta.get("surfaceCatalogPath").asText()).isEqualTo("/api/public/devices/surfaces");
    }

    @Test
    void groundingSourcesAndSupportedSurfacesStayPublicAndNonEmpty() throws Exception {
        var response = mvc.perform(get("/api/public/g2/even-agent-connection"))
                .andExpect(status().isOk()).andReturn().getResponse();
        JsonNode meta = mapper.readTree(response.getContentAsByteArray());
        List<String> sources = new ArrayList<>();
        meta.get("groundingSources").forEach(node -> sources.add(node.asText()));
        assertThat(sources).contains("brave", "graph-rag");
        List<String> surfaces = new ArrayList<>();
        meta.get("supportedSurfaces").forEach(node -> surfaces.add(node.asText()));
        assertThat(surfaces).contains("web-chat", "even-g2");
    }
}
