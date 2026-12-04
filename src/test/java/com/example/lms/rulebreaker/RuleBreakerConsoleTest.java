package com.example.lms.rulebreaker;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextImpl;
import org.springframework.security.core.userdetails.User;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.web.server.ResponseStatusException;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class RuleBreakerConsoleTest {
    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void requiresAnUnproxiedLoopbackRequestAndAnOwnerLoginSession() {
        var request = request();
        assertThatThrownBy(() -> RuleBreakerConsoleController.requireOwner(request, "owner", true))
                .isInstanceOf(ResponseStatusException.class);
        login(request, "viewer");
        assertThatThrownBy(() -> RuleBreakerConsoleController.requireOwner(request, "owner", true))
                .isInstanceOf(ResponseStatusException.class);
        login(request, "owner");
        assertThat(RuleBreakerConsoleController.requireOwner(request, "owner", true)).isSameAs(request.getSession());
        request.addHeader("X-Forwarded-For", "127.0.0.1");
        assertThatThrownBy(() -> RuleBreakerConsoleController.requireOwner(request, "owner", true))
                .isInstanceOf(ResponseStatusException.class);
    }

    @Test
    void refusesCrossOriginWritesAndSharedBinding() {
        var request = request();
        request.setMethod("POST");
        request.addHeader("Origin", "https://other.example");
        login(request, "owner");
        assertThatThrownBy(() -> RuleBreakerConsoleController.requireOwner(request, "owner", true))
                .isInstanceOf(ResponseStatusException.class);
        assertThatThrownBy(() -> RuleBreakerConsoleController.requireOwner(request(), "owner", false))
                .isInstanceOf(ResponseStatusException.class);
    }

    @Test
    void projectsEngineEvidenceAndExcludesRawPromptsAndProviderErrors() throws Exception {
        var record = mapper.readTree("""
                {"runId":"rb-fixture-123456","status":"escalated","finishedAt":"now",
                 "error":"provider detail private sentinel", "task":{"goal":"private sentinel"},
                 "failureCategory":"provider_auth_denied","solVerified":"not_run",
                 "iterations":[{"n":1,"neutral":{"parsed":{"plan":"Check the input edge case"},
                 "llm":{"provider":"ollama","model":"hermes4:14b-q5","ok":true,"content":"private sentinel"}},
                 "verdict":{"decision":"escalate","evidence":[{"kind":"test","ok":false,
                 "summary":"private sentinel","exitCode":1}]}}]}
                """);
        var view = RuleBreakerRunView.from(record);
        assertThat(view.finished()).isTrue();
        assertThat(view.answer()).isEqualTo("Check the input edge case");
        assertThat(view.problem()).isEqualTo("provider_auth_denied");
        assertThat(view.iterations().get(0).evidence().get(0).exitCode()).isEqualTo(1);
        assertThat(mapper.writeValueAsString(view)).doesNotContain("private sentinel");
    }

    @Test
    void waitsForEngineFinalVerificationBeforeMarkingRunFinished() throws Exception {
        var record = mapper.readTree("""
                {"runId":"rb-fixture-123456","status":"accepted","iterations":[{"n":1,
                 "positive":{"llm":{"provider":"ollama","model":"qwen3.5:9b","ok":true}}}]}
                """);
        var view = RuleBreakerRunView.from(record);
        assertThat(view.finished()).isFalse();
        assertThat(view.iterations().get(0).branches()).hasSize(1);
        assertThat(view.iterations().get(0).branches().get(0).parsed()).isFalse();
    }

    @Test
    void projectsOnlySafeAppliedPathsAndSameRunFinalVerification() throws Exception {
        var record = mapper.readTree("""
                {"runId":"rb-fixture-123456","status":"accepted","finishedAt":"now","solVerified":true,
                 "iterations":[{"n":1,"positive":{"llm":{"ok":false,"error":"gpu_resource_block:windows_commit_headroom; private sentinel"}},
                 "verdict":{"evidence":[{"kind":"static","ok":true,
                 "appliedPaths":["src/add.js","/private/look.txt","../look.txt",".env.local","auth.json"]}]}}],
                 "finalVerify":{"llm":{"provider":"codex-oauth","model":"gpt-6.2-sol@ultra","ok":true,
                 "content":"private sentinel"},"parsed":{"risks":[]}}}
                """);
        var view = RuleBreakerRunView.from(record);
        assertThat(view.iterations().get(0).branches().get(0).reason()).isEqualTo("windows_commit_headroom");
        assertThat(view.iterations().get(0).evidence().get(0).appliedPaths()).containsExactly("src/add.js");
        assertThat(view.finalVerification().provider()).isEqualTo("codex-oauth");
        assertThat(view.finalVerification().model()).isEqualTo("gpt-6.2-sol@ultra");
        assertThat(view.finalVerification().parsed()).isTrue();
        assertThat(view.solVerified()).isEqualTo(true);
        ((com.fasterxml.jackson.databind.node.ObjectNode) record.path("finalVerify").path("llm")).put("provider", "mock");
        assertThat(RuleBreakerRunView.from(record).solVerified()).isEqualTo(false);
        assertThat(mapper.writeValueAsString(view)).doesNotContain("private sentinel");
    }

    private static MockHttpServletRequest request() {
        var request = new MockHttpServletRequest("GET", "/admin/rule-breaker");
        request.setLocalPort(18321);
        request.setRemoteAddr("127.0.0.1");
        request.addHeader("Host", "127.0.0.1:18321");
        return request;
    }

    private static void login(MockHttpServletRequest request, String name) {
        var principal = User.withUsername(name).password("unused").roles("ADMIN").build();
        var auth = UsernamePasswordAuthenticationToken.authenticated(principal, null, principal.getAuthorities());
        request.getSession().setAttribute(HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY,
                new SecurityContextImpl(auth));
    }
}
