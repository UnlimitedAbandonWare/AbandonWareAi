package com.example.lms.service.rag;

import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Config-surface contract for the API-first rerank option.
 *
 * BiEncoderReranker already prefers the provider /v2/rerank endpoint when
 * rerank.api.enabled=true and a non-dummy key + model are configured, then
 * falls back to the local bi-encoder embedding path. This test pins the
 * operator-visible switch in application.yml so the option is discoverable
 * and stays env-sourced with secrets never committed.
 */
class RerankApiConfigSurfaceTest {

    private static String yaml() throws Exception {
        return Files.readString(Path.of("main/resources/application.yml"));
    }

    @Test
    void rerankApiBlockIsDeclared() throws Exception {
        String y = yaml();
        assertTrue(y.lines().anyMatch(l -> l.equals("rerank:")),
                "top-level rerank: block missing from application.yml");
        assertTrue(y.lines().anyMatch(l -> l.equals("  api:")),
                "rerank.api block missing");
    }

    @Test
    void rerankApiIsEnabledByDefault() throws Exception {
        String y = yaml();
        assertTrue(y.contains("enabled: ${RERANK_API_ENABLED:true}"),
                "rerank.api.enabled must default to API-first (env can still opt out)");
    }

    @Test
    void rerankApiKeysAreEnvPlaceholdersOnly() throws Exception {
        String y = yaml();
        assertTrue(y.contains("key: ${COHERE_API_KEY:}"),
                "rerank.api.key must reference the COHERE_API_KEY env name");
        assertTrue(y.contains("gateway-key: ${AI_GATEWAY_API_KEY:}"),
                "rerank.api.gateway-key must reference the AI_GATEWAY_API_KEY env name");
        assertTrue(y.contains("model: ${RERANK_API_MODEL:"),
                "rerank.api.model must be an env placeholder (default is spec, env-overridable)");
    }

    @Test
    void rerankApiDefaultsMatchRerankerCode() throws Exception {
        String y = yaml();
        assertTrue(y.contains("endpoint: ${RERANK_API_ENDPOINT:https://api.cohere.com/v2/rerank}"),
                "endpoint default must match BiEncoderReranker @Value default");
        assertTrue(y.contains("timeout-ms: ${RERANK_API_TIMEOUT_MS:1200}"),
                "timeout-ms default must match BiEncoderReranker @Value default");
    }

    @Test
    void rerankApiBlockContainsNoLiteralSecrets() throws Exception {
        String y = yaml();
        int start = y.indexOf("\nrerank:");
        assertTrue(start >= 0, "rerank block absent");
        int end = y.indexOf("\nirregularity:", start);
        String block = end > start ? y.substring(start, end) : y.substring(start);
        assertFalse(block.contains("Bearer"), "literal credential material must not be committed");
        assertTrue(block.contains("${"), "rerank.api values must be env placeholders");
        for (String line : block.lines().toList()) {
            String t = line.trim();
            if (t.isEmpty() || t.startsWith("#") || t.endsWith(":") || !t.contains(":")) {
                continue;
            }
            String value = t.substring(t.indexOf(':') + 1).trim();
            assertTrue(value.startsWith("${") && value.endsWith("}"),
                    "every rerank.api value must be an env placeholder: " + t);
        }
    }
}
