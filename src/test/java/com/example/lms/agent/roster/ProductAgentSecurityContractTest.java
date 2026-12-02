package com.example.lms.agent.roster;

import com.example.lms.config.AppSecurityConfig;
import com.example.lms.repository.AdministratorRepository;
import com.example.lms.security.AdminTokenGuardInterceptor;
import com.example.lms.service.AdminDetailsServiceImpl;
import jakarta.servlet.Filter;
import jakarta.servlet.http.Cookie;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockServletContext;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.support.AnnotationConfigWebApplicationContext;
import org.springframework.web.servlet.config.annotation.EnableWebMvc;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;

class ProductAgentSecurityContractTest {
    private static final String BODY = "{\"agents\":[\"web-hybrid\",\"rag-local\"],\"message\":\"Synthetic security contract\",\"mode\":\"compare\",\"surface\":\"api\",\"budgetMs\":1000}";
    private AnnotationConfigWebApplicationContext context;
    private MockMvc mvc;

    @BeforeEach
    void startActualDefaultSecurityChain() {
        context = new AnnotationConfigWebApplicationContext();
        context.setServletContext(new MockServletContext());
        context.register(TestConfiguration.class);
        context.refresh();
        mvc = MockMvcBuilders.webAppContextSetup(context)
                .addFilters(context.getBean("springSecurityFilterChain", Filter.class)).build();
    }

    @AfterEach
    void closeContext() {
        if (context != null) context.close();
    }

    @Test
    void prototypeAccessStillRejectsPostWithoutCsrfBeforeController() throws Exception {
        MvcResult result = mvc.perform(post("/api/agents/run")
                .contentType(MediaType.APPLICATION_JSON).content(BODY)).andReturn();
        assertEquals(403, result.getResponse().getStatus());
        assertNull(result.getHandler());
    }

    @Test
    void existingCookieAndHeaderCsrfPathReachesControllerWithoutLogin() throws Exception {
        MvcResult get = mvc.perform(get("/api/agents")).andReturn();
        assertEquals(200, get.getResponse().getStatus());
        CsrfToken token = (CsrfToken) get.getRequest().getAttribute(CsrfToken.class.getName());
        assertNotNull(token);
        String tokenValue = token.getToken();
        Cookie cookie = get.getResponse().getCookie("XSRF-TOKEN");
        assertNotNull(cookie);
        MvcResult result = mvc.perform(post("/api/agents/run").cookie(cookie)
                .header(token.getHeaderName(), tokenValue)
                .contentType(MediaType.APPLICATION_JSON).content(BODY)).andReturn();
        assertEquals(200, result.getResponse().getStatus());
        assertNotNull(result.getHandler());
        var json = new com.fasterxml.jackson.databind.ObjectMapper()
                .readTree(result.getResponse().getContentAsString());
        assertEquals(2, json.get("results").size());
        assertFalse(json.get("runId").asText().isBlank());
        assertEquals("SKIPPED", json.get("results").get(0).get("status").asText());
        assertEquals("SKIPPED", json.get("results").get(1).get("status").asText());
    }

    @Test
    void mismatchedCsrfHeaderRemainsForbidden() throws Exception {
        MvcResult get = mvc.perform(get("/api/agents")).andReturn();
        CsrfToken token = (CsrfToken) get.getRequest().getAttribute(CsrfToken.class.getName());
        assertNotNull(token);
        token.getToken();
        Cookie cookie = get.getResponse().getCookie("XSRF-TOKEN");
        assertNotNull(cookie);
        MvcResult result = mvc.perform(post("/api/agents/run").cookie(cookie)
                .header(token.getHeaderName(), "invalid-synthetic-csrf")
                .contentType(MediaType.APPLICATION_JSON).content(BODY)).andReturn();
        assertEquals(403, result.getResponse().getStatus());
        assertNull(result.getHandler());
    }

    @Configuration(proxyBeanMethods = false)
    @EnableWebMvc
    @EnableWebSecurity
    @Import(AppSecurityConfig.class)
    static class TestConfiguration {
        @Bean AdministratorRepository administrators() { return mock(AdministratorRepository.class); }
        @Bean AdminDetailsServiceImpl details() { return mock(AdminDetailsServiceImpl.class); }
        @Bean AdminTokenGuardInterceptor guard() throws Exception {
            var guard = mock(AdminTokenGuardInterceptor.class);
            when(guard.isProtoOpen()).thenReturn(true);
            when(guard.preHandle(any(), any(), any())).thenReturn(true);
            return guard;
        }
        @Bean ProductAgentsProperties properties() {
            return ProductAgentsProperties.load(new ClassPathResource("agents/product-agents.yml"));
        }
        @Bean ProductAgentRegistry registry(ProductAgentsProperties properties) {
            return new ProductAgentRegistry(properties, List.of(), () -> null);
        }
        @Bean MultiAgentRunService runs(ProductAgentRegistry registry) { return new MultiAgentRunService(registry); }
        @Bean MultiAgentController controller(ProductAgentRegistry registry, MultiAgentRunService runs) {
            return new MultiAgentController(registry, runs);
        }
    }
}
