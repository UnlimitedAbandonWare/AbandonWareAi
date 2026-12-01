package com.example.lms.security;

import com.example.lms.config.AppSecurityConfig;
import com.example.lms.repository.AdministratorRepository;
import com.example.lms.service.AdminDetailsServiceImpl;
import jakarta.servlet.Filter;
import jakarta.servlet.http.Cookie;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.mock.web.MockServletContext;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.userdetails.User;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.context.support.AnnotationConfigWebApplicationContext;
import org.springframework.web.servlet.config.annotation.EnableWebMvc;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.cookie;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.redirectedUrl;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class ChatRememberMeContinuityTest {
    private static final String USER = "fixture-operator";
    private static final String PASSWORD = "fixture-password";
    private static final String PASSWORD_HASH = new BCryptPasswordEncoder().encode(PASSWORD);
    private static final String SIGNING_KEY = "fixture-stable-signer";

    @Test
    void restoresLoginAndCurrentRoleOnDirectChatAfterApplicationRestart() throws Exception {
        Cookie remembered;
        try (var original = new Site(SIGNING_KEY, "ADMIN")) {
            remembered = original.signIn();
        }
        try (var restarted = new Site(SIGNING_KEY, "ADMIN")) {
            var session = restarted.mvc.perform(read("/chat").cookie(remembered))
                    .andExpect(content().string("fixture-operator:ROLE_ADMIN"))
                    .andReturn().getRequest().getSession(false);
            assertNotNull(session);
            restarted.mvc.perform(read("/api/chat/state").session((MockHttpSession) session))
                    .andExpect(content().string("fixture-operator:ROLE_ADMIN"));
            restarted.mvc.perform(restarted.csrfPost("/logout")
                            .session((MockHttpSession) session).cookie(remembered))
                    .andExpect(status().is3xxRedirection())
                    .andExpect(cookie().maxAge("remember-me", 0));
            restarted.mvc.perform(read("/chat")).andExpect(content().string("guest"));
        }
        try (var demoted = new Site(SIGNING_KEY, "USER")) {
            demoted.mvc.perform(read("/chat").cookie(remembered))
                    .andExpect(content().string("fixture-operator:ROLE_USER"));
        }
        try (var rotated = new Site("fixture-rotated-signer", "ADMIN")) {
            rotated.mvc.perform(read("/chat").cookie(remembered))
                    .andExpect(content().string("guest"));
        }
    }

    @Test
    void doesNotRestoreOnPublicChatMutationOrAssetRequest() throws Exception {
        try (var site = new Site(SIGNING_KEY, "ADMIN")) {
            Cookie remembered = site.signIn();
            site.mvc.perform(post("/api/chat/state").servletPath("/api/chat/state").secure(true).cookie(remembered))
                    .andExpect(content().string("guest"));
            site.mvc.perform(read("/js/fixture.js").cookie(remembered))
                    .andExpect(content().string("guest"));
        }
    }

    private static MockHttpServletRequestBuilder read(String path) {
        return get(path).servletPath(path).secure(true);
    }

    private static final class Site implements AutoCloseable {
        private final AnnotationConfigWebApplicationContext context = new AnnotationConfigWebApplicationContext();
        private final MockMvc mvc;

        private Site(String key, String role) {
            context.setServletContext(new MockServletContext());
            org.springframework.test.context.support.TestPropertySourceUtils.addInlinedPropertiesToEnvironment(
                    context, "security.remember-me-key=" + key, "demo.auth.proto-open=false");
            context.register(Fixture.class);
            context.refresh();
            when(context.getBean(AdminDetailsServiceImpl.class).loadUserByUsername(USER))
                    .thenAnswer(call -> User.withUsername(USER).password(PASSWORD_HASH).roles(role).build());
            mvc = MockMvcBuilders.webAppContextSetup(context)
                    .addFilters(context.getBean("springSecurityFilterChain", Filter.class)).build();
        }

        private Cookie signIn() throws Exception {
            Cookie issued = mvc.perform(csrfPost("/login")
                            .param("username", USER).param("password", PASSWORD))
                    .andExpect(redirectedUrl("/index"))
                    .andExpect(cookie().maxAge("remember-me", 365 * 24 * 60 * 60))
                    .andReturn().getResponse().getCookie("remember-me");
            assertNotNull(issued);
            assertTrue(issued.isHttpOnly());
            assertTrue(issued.getSecure());
            return issued;
        }

        private MockHttpServletRequestBuilder csrfPost(String path) throws Exception {
            Cookie csrf = mvc.perform(read("/login")).andReturn().getResponse().getCookie("XSRF-TOKEN");
            assertNotNull(csrf);
            return post(path).servletPath(path).secure(true).cookie(csrf).header("X-XSRF-TOKEN", csrf.getValue());
        }

        @Override
        public void close() {
            context.close();
        }
    }

    @Configuration
    @EnableWebMvc
    @Import({AppSecurityConfig.class, ChatOpenSecurityConfig.class})
    static class Fixture {
        @Bean AdministratorRepository admins() { return mock(AdministratorRepository.class); }
        @Bean AdminDetailsServiceImpl details() { return mock(AdminDetailsServiceImpl.class); }
        @Bean AdminTokenGuardInterceptor guard() { return new AdminTokenGuardInterceptor(); }
        @Bean Probe probe() { return new Probe(); }
    }

    @RestController
    static class Probe {
        @GetMapping("/login")
        String login(CsrfToken csrf) {
            csrf.getToken();
            return "fixture-login";
        }

        @GetMapping({"/chat", "/api/chat/state", "/js/fixture.js"})
        String principal(Authentication auth) {
            return auth == null ? "guest" : auth.getName() + ":" + auth.getAuthorities().iterator().next().getAuthority();
        }

        @PostMapping("/api/chat/state")
        String mutationPrincipal(Authentication auth) {
            return principal(auth);
        }
    }
}
