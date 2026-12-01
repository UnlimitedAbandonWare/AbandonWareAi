package com.example.lms.llm.gateway;

import ai.abandonware.nova.config.LlmRouterProperties;
import com.example.lms.agent.GroqFreeTierGuard;
import com.example.lms.guard.KeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.mock.env.MockEnvironment;

import java.lang.reflect.Field;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Locale;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.*;

/** All values are synthetic; no Spring context, real environment or network. */
class ProviderAliasProbeBoundaryTest {
    private static final String A = "a8-synthetic-account-alpha";
    private static final String B = "a8-synthetic-account-beta";
    private static final String MODEL = "openai/gpt-oss-20b";
    private static final long NOW = 1_790_000_000_000L;
    @TempDir Path syntheticRoot;

    private static class CountingEnvironment extends MockEnvironment {
        int proofReads;
        @Override public String getProperty(String key, String defaultValue) {
            if (key.equals("groq.free-tier.evidence")) proofReads++;
            return super.getProperty(key, defaultValue);
        }
    }

    static Stream<Arguments> boundaries() {
        return Stream.of("groq", "cerebras", "openrouter", "opencode").flatMap(provider ->
                Stream.of("property", "env", "same", "different", "missing", "placeholder", "custom",
                        "placeholder_env", "explicit_canonical", "foreign_provider", "foreign_account",
                        "custom_same", "trim_same", "generic_only").map(kind -> Arguments.of(provider, kind)));
    }

    @ParameterizedTest(name = "{0}/{1}")
    @MethodSource("boundaries")
    void resolverAndProbeAgreeWithoutCrossingNamespaces(String provider, String kind) throws Exception {
        CountingEnvironment env = new CountingEnvironment();
        String property = "llm." + provider + ".api-key";
        String key = provider.toUpperCase(Locale.ROOT) + "_API_KEY";
        String custom = null;
        String expected = A;
        boolean eligible = true;
        switch (kind) {
            case "property" -> env.setProperty(property, A);
            case "env" -> env.setProperty(key, A);
            case "same" -> { env.setProperty(property, A); env.setProperty(key, A); }
            case "different" -> { env.setProperty(property, A); env.setProperty(key, B); eligible = false; }
            case "missing" -> { expected = null; eligible = false; }
            case "placeholder" -> {
                env.setProperty(property, "dummy"); env.setProperty(key, "${A8_SYNTHETIC:}");
                expected = null; eligible = false;
            }
            case "placeholder_env" -> { env.setProperty(property, "dummy"); env.setProperty(key, A); }
            case "explicit_canonical" -> { env.setProperty(property, A); custom = key; }
            case "custom", "custom_same" -> {
                env.setProperty(property, A); custom = "CUSTOM_ACCOUNT_KEY";
                env.setProperty(custom, kind.equals("custom_same") ? A : B); eligible = false;
            }
            case "foreign_provider" -> {
                env.setProperty(property, A); custom = provider.equals("groq") ? "CEREBRAS_API_KEY" : "GROQ_API_KEY";
                env.setProperty(custom, B); eligible = false;
            }
            case "foreign_account" -> {
                env.setProperty(property, A); custom = key + "_ACCOUNT_B";
                env.setProperty(custom, B); eligible = false;
            }
            case "trim_same" -> { env.setProperty(property, "  " + A + "  "); env.setProperty(key, A); }
            case "generic_only" -> {
                env.setProperty("llm.api-key", A); env.setProperty("OPENAI_API_KEY", B);
                for (String other : new String[]{"groq", "cerebras", "openrouter", "opencode"}) {
                    if (!other.equals(provider)) {
                        env.setProperty("llm." + other + ".api-key", B);
                        env.setProperty(other.toUpperCase(Locale.ROOT) + "_API_KEY", B);
                    }
                }
                expected = null; eligible = false;
            }
            default -> fail("Unknown synthetic fixture");
        }
        KeyResolver resolver = new KeyResolver(env);
        if (kind.equals("different")) {
            IllegalStateException conflict = assertThrows(IllegalStateException.class,
                    () -> resolve(resolver, provider));
            assertFalse(conflict.toString().contains(A));
            assertFalse(conflict.toString().contains(B));
        } else {
            assertEquals(expected, resolve(resolver, provider));
        }
        GroqFreeTierGuard guard = provider.equals("groq") ? syntheticGuard(env, A) : null;
        RoutingEligibility result = probe(env, guard).evaluate("a8-route", route(provider, custom), "chat");
        assertEquals(eligible, result.eligible());
        String diagnostic = result.asBreadcrumb().toString();
        assertFalse(diagnostic.contains(A));
        assertFalse(diagnostic.contains(B));
        assertFalse(diagnostic.contains("${A8_SYNTHETIC:}"));
        if (kind.equals("different")) {
            assertEquals("credential_alias_conflict", result.safeMeta().get("disabledReason"));
        }
        if (custom != null && !custom.equals(key)) {
            assertEquals("credential_source_mismatch", result.safeMeta().get("disabledReason"));
        }
        assertEquals(provider.equals("groq") && eligible ? 1 : 0, env.proofReads);
        assertFalse(Files.exists(syntheticRoot.resolve("unused-ledger.jsonl")));
    }

    @Test
    void groqAdmissionDenialUsesTheSamePropertyCredential() throws Exception {
        CountingEnvironment env = new CountingEnvironment();
        env.setProperty("llm.groq.api-key", A);
        GroqFreeTierGuard guard = syntheticGuard(env, B);
        RoutingEligibility result = probe(env, guard).evaluate("a8", route("groq", null), "chat");
        assertFalse(result.eligible());
        assertEquals("groq_free_account_evidence_needed", result.safeMeta().get("disabledReason"));
        assertEquals(1, env.proofReads);
        assertFalse(Files.exists(syntheticRoot.resolve("unused-ledger.jsonl")));
    }

    @Test
    void groqGuardAbsenceStillBlocks() throws Exception {
        RoutingEligibility result = probe(new MockEnvironment().withProperty("llm.groq.api-key", A), null)
                .evaluate("a8", route("groq", null), "chat");
        assertFalse(result.eligible());
        assertEquals("groq_free_guard_unavailable", result.safeMeta().get("disabledReason"));
    }

    private static String resolve(KeyResolver resolver, String provider) {
        return switch (provider) {
            case "groq" -> resolver.resolveGroqApiKeyStrict();
            case "cerebras" -> resolver.resolveCerebrasApiKeyStrict();
            case "openrouter" -> resolver.resolveOpenRouterApiKeyStrict();
            case "opencode" -> resolver.resolveOpenCodeApiKeyStrict();
            default -> throw new IllegalArgumentException("Unknown synthetic provider");
        };
    }

    private GroqFreeTierGuard syntheticGuard(CountingEnvironment env, String proofKey) throws Exception {
        ObjectMapper json = new ObjectMapper();
        Path proof = syntheticRoot.resolve("synthetic-proof.json");
        Path ledger = syntheticRoot.resolve("unused-ledger.jsonl");
        env.setProperty("groq.free-tier.evidence", proof.toString());
        env.setProperty("groq.free-tier.ledger", ledger.toString());
        var body = json.createObjectNode().put("plan", "free")
                .put("verifiedAtMs", NOW).put("expiresAtMs", NOW + 86_400_000L)
                .put("keySha256", GroqFreeTierGuard.keyHash(proofKey))
                .put("organizationHash", "a".repeat(64)).put("coordination", "shared_ledger")
                .put("ledgerPathSha256", GroqFreeTierGuard.ledgerPathHash(ledger.toString()));
        body.putObject("limits").putObject(MODEL)
                .put("rpm", 30).put("rpd", 1000).put("tpm", 8000).put("tpd", 200000);
        Files.writeString(proof, json.writeValueAsString(body));
        return new GroqFreeTierGuard(env, json, Clock.fixed(Instant.ofEpochMilli(NOW), ZoneOffset.UTC));
    }

    private static LlmRouterProperties.ModelConfig route(String provider, String credentialEnv) {
        LlmRouterProperties.ModelConfig cfg = new LlmRouterProperties.ModelConfig();
        cfg.setProvider(provider); cfg.setName(MODEL); cfg.setBaseUrl("https://example.invalid/v1");
        cfg.setCredentialEnv(credentialEnv);
        return cfg;
    }

    private static HybridLlmGatewayProbeService probe(MockEnvironment env, GroqFreeTierGuard guard) throws Exception {
        HybridLlmGatewayProbeService probe = new HybridLlmGatewayProbeService(
                new LlmGatewayProperties(), null, null, new LlmRouteScorer(), env);
        Field field = HybridLlmGatewayProbeService.class.getDeclaredField("groqFreeTierGuard");
        field.setAccessible(true); field.set(probe, guard);
        return probe;
    }
}
