package com.example.lms.rulebreaker;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextImpl;
import org.springframework.security.core.userdetails.User;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.test.util.ReflectionTestUtils;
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

    @Test
    void projectsMultiAxisReverseTierAndSummariesWithoutRawProviderContent() throws Exception {
        var record = mapper.readTree("""
                {"runId":"rb-fixture-123456","status":"escalated","finishedAt":"now",
                 "failureCategory":"provider_rate_limited","modelTier":"high","solVerified":"not_run",
                 "task":{"mode":"dry"},"iterations":[{"n":1,
                 "axes":["positive","negative","counterexample","reverse","causal"],"modelTier":"mid",
                 "positive":{"llm":{"provider":"ollama","model":"qwen3.5:9b","ok":true,"content":"private sentinel"},
                  "parsed":{"candidates":[{"id":"p1","idea":"Compare invariant edges"}]}},
                 "neutral":{"llm":{"provider":"ollama","model":"hermes4:14b-q5","ok":true},
                  "parsed":{"chosen":["p1"],"plan":"Check the input edge case"}},
                 "negative":{"llm":{"provider":"codex-oauth","model":"gpt-6.2-sol","ok":true},
                  "parsed":{"risks":[{"id":"n1","claim":"Signed input can overflow","severity":"high"}],"blocking":["n1"]}},
                 "counterexample":{"llm":{"provider":"ollama","model":"hermes4:14b-q5","ok":false,
                  "error":"ollama_no_retry:HTTP 429 private sentinel","content":"private sentinel"},
                  "parsed":{"risks":[{"id":"cx1","claim":"MAX_VALUE overflows the accumulator","severity":"critical",
                   "repro":"call add(MAX_VALUE, 1)","evidence":"private sentinel evidence","fix":"use long arithmetic"}],
                   "blocking":["cx1"]}},
                 "reverse":{"llm":{"provider":"ollama","model":"qwen3.6-27b-coding:q4_k_m","ok":true,"content":"private sentinel"},
                  "parsed":{"invertedAssumptions":["The input is not always small"],
                   "sequenceInversion":["Validate before accumulation"],
                   "causalChain":[{"cause":"wide input","effect":"int overflow","evidence":"addition contract"}],
                   "problemReframe":{"original":"add numbers","reframed":"define the numeric domain first"},
                   "alternativePaths":["use long arithmetic"]}},
                 "verdict":{"decision":"escalate","score":0.25,"evidence":[]}}]}
                """);
        var view = RuleBreakerRunView.from(record);
        var iteration = view.iterations().get(0);
        assertThat(view.modelTier()).isEqualTo("high");
        assertThat(view.problem()).isEqualTo("provider_rate_limited");
        assertThat(iteration.modelTier()).isEqualTo("mid");
        assertThat(iteration.axes()).containsExactly("positive", "negative", "counterexample", "reverse", "causal");
        assertThat(iteration.branches()).extracting(RuleBreakerRunView.Branch::role)
                .contains("positive", "neutral", "negative", "counterexample", "reverse");
        assertThat(iteration.branches().stream().filter(branch -> "counterexample".equals(branch.role()))
                .findFirst().orElseThrow().reason()).isEqualTo("provider_rate_limited");
        assertThat(iteration.counterexamples()).singleElement().satisfies(risk -> {
            assertThat(risk.id()).isEqualTo("cx1");
            assertThat(risk.claim()).isEqualTo("MAX_VALUE overflows the accumulator");
            assertThat(risk.repro()).isEqualTo("call add(MAX_VALUE, 1)");
            assertThat(risk.blocking()).isTrue();
        });
        assertThat(iteration.reverse().problemReframe().reframed()).isEqualTo("define the numeric domain first");
        assertThat(iteration.reverse().causalChain().get(0).effect()).isEqualTo("int overflow");
        assertThat(view.positiveSummary()).contains("Compare invariant edges");
        assertThat(view.counterexampleSummary()).contains("MAX_VALUE overflows the accumulator");
        assertThat(view.reverseSummary()).contains("define the numeric domain first");
        String serialized = mapper.writeValueAsString(view);
        assertThat(serialized).doesNotContain("private sentinel");
        assertThat(serialized).doesNotContain("ollama_no_retry:HTTP 429");
    }

    @Test
    void acceptsDirectAxisAliasesAndRejectsMalformedReverseSafely() throws Exception {
        var record = mapper.readTree("""
                {"runId":"rb-fixture-123456","status":"running","modelTier":"mid","task":{"mode":"dry"},
                 "iterations":[{"n":1,"modelTier":"local",
                 "counterexamples":[{"id":"cx2","claim":"empty input is ambiguous","severity":"med"}],
                 "reverseOut":{"invertedAssumptions":["ordering is fixed"],
                  "sequenceInversion":["compare before ordering"],
                  "causalChain":[{"cause":"unstable order","effect":"different totals"}],
                  "problemReframe":{"original":"sort total","reframed":"define ordering semantics"},
                  "alternativePaths":["stable sort"]}},
                 {"n":2,"reverse":{"llm":{"provider":"ollama","model":"qwen","ok":true},
                  "parsed":{"invertedAssumptions":["partial shape only"]}}}]}
                """);
        var view = RuleBreakerRunView.from(record);
        assertThat(view.modelTier()).isEqualTo("mid");
        assertThat(view.iterations().get(0).counterexamples().get(0).claim()).isEqualTo("empty input is ambiguous");
        assertThat(view.iterations().get(0).reverse().problemReframe().reframed()).isEqualTo("define ordering semantics");
        assertThat(view.iterations().get(1).reverse()).isNull();
        assertThat(view.iterations().get(1).branches().stream().filter(branch -> "reverse".equals(branch.role()))
                .findFirst().orElseThrow().parsed()).isFalse();
    }

    @Test
    void normalizesReceiptAndBranchUpstreamFailureReasons() throws Exception {
        var record = mapper.readTree("""
                {"runId":"rb-fixture-123456","status":"error","finishedAt":"now",
                 "error":"upstream private detail","reason":"provider_auth","iterations":[{"n":1,
                 "positive":{"llm":{"provider":"ollama","model":"qwen","ok":false,
                  "error":"ollama_no_retry:HTTP 401 private sentinel"}},
                 "neutral":{"llm":{"provider":"ollama","model":"qwen","ok":false,
                  "error":"socket timeout while reading private sentinel"}},
                 "negative":{"llm":{"provider":"codex-oauth","model":"gpt","ok":false,
                  "error":"codex_not_chatgpt_login private sentinel"}}}]}
                """);
        var view = RuleBreakerRunView.from(record);
        assertThat(view.problem()).isEqualTo("provider_auth_denied");
        assertThat(view.iterations().get(0).branches()).filteredOn(branch -> branch.reason().startsWith("provider_"))
                .extracting(RuleBreakerRunView.Branch::reason)
                .contains("provider_auth_denied");
        assertThat(view.iterations().get(0).branches().stream().filter(branch -> "neutral".equals(branch.role()))
                .findFirst().orElseThrow().reason()).isEqualTo("model_timeout");
        assertThat(mapper.writeValueAsString(view)).doesNotContain("private sentinel");
    }

    @Test
    void bindsDefaultRuleBreakerNeutralOllamaPort11438AndAllowsExplicitOverride() {
        var contextRunner = new ApplicationContextRunner()
                .withBean(ObjectMapper.class, ObjectMapper::new)
                .withUserConfiguration(RuleBreakerClient.class);

        contextRunner.withPropertyValues("awx.rule-breaker.console.enabled=true")
                .run(context -> {
                    assertThat(context).hasSingleBean(RuleBreakerClient.class);
                    var client = context.getBean(RuleBreakerClient.class);
                    assertThat(ReflectionTestUtils.getField(client, "enginePort")).isEqualTo(18290);
                    assertThat(ReflectionTestUtils.getField(client, "ollamaPort")).isEqualTo(11438);
                });

        contextRunner.withPropertyValues(
                        "awx.rule-breaker.console.enabled=true",
                        "awx.rule-breaker.console.ollama-port=11434")
                .run(context -> {
                    var client = context.getBean(RuleBreakerClient.class);
                    assertThat(ReflectionTestUtils.getField(client, "ollamaPort")).isEqualTo(11434);
                });
    }

    @Test
    void enforcesStrictSolProvenanceAndSanitizesUnexpectedVerificationStrings() throws Exception {
        var valid = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree("""
                {"runId":"rb-fixture-123456","status":"accepted","finishedAt":"2026-12-06T08:00:00Z","solVerified":true,
                 "answer":"결론: 공식 SDK 대안 사용",
                 "finalVerify":{"llm":{"provider":"codex-oauth","model":"gpt-6.2-sol@high","ok":true},
                 "parsed":{"risks":[]}}}
                """);
        var baseline = RuleBreakerRunView.from(valid);
        assertThat(baseline.solVerified()).isEqualTo(true);
        assertThat(baseline.answer()).isEqualTo("결론: 공식 SDK 대안 사용");

        var unfinished = valid.deepCopy();
        unfinished.remove("finishedAt");
        var unfinishedView = RuleBreakerRunView.from(unfinished);
        assertThat(unfinishedView.finished()).isFalse();
        assertThat(unfinishedView.status()).isEqualTo("verifying");
        assertThat(unfinishedView.solVerified()).isEqualTo(false);

        var coercedOk = valid.deepCopy();
        ((com.fasterxml.jackson.databind.node.ObjectNode) coercedOk.path("finalVerify").path("llm")).put("ok", "true");
        assertThat(RuleBreakerRunView.from(coercedOk).solVerified()).isEqualTo(false);

        var unexpectedMarker = valid.deepCopy();
        unexpectedMarker.put("solVerified", "private sentinel marker");
        var markerView = RuleBreakerRunView.from(unexpectedMarker);
        assertThat(markerView.solVerified()).isEqualTo("not_run");
        assertThat(mapper.writeValueAsString(markerView)).doesNotContain("private sentinel marker");

        var localFallback = valid.deepCopy();
        localFallback.put("solVerified", "local_fallback_only");
        assertThat(RuleBreakerRunView.from(localFallback).solVerified()).isEqualTo("local_fallback_only");
    }

    @Test
    void rejectsMalformedOrMismatchedRunIdentityBeforeProjection() throws Exception {
        var client = org.mockito.Mockito.mock(RuleBreakerClient.class);
        var controller = new RuleBreakerConsoleController(client, "owner", "127.0.0.1", "none", "", "");
        String validId = "rb-1234567890abcdef";
        org.mockito.Mockito.when(client.engine("/runs/" + validId))
                .thenReturn(mapper.readTree("{\"runId\":\"rb-foreign-999999\"}"));
        assertThatThrownBy(() -> ReflectionTestUtils.invokeMethod(controller, "readRun", validId))
                .hasRootCauseMessage("Mismatched Rule Breaker run ID");

        org.mockito.Mockito.when(client.engine("/runs/" + validId)).thenReturn(null);
        assertThatThrownBy(() -> ReflectionTestUtils.invokeMethod(controller, "readRun", validId))
                .hasRootCauseMessage("Mismatched Rule Breaker run ID");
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
