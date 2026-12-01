package com.example.lms.api;

import com.example.lms.assist.JevDecisionAdvisor;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Main /chat AUTO search-decision seam Jev shadow hook contract.
 * The credential env name is pinned to a never-set name so advise() can never
 * reach the network from a unit test, regardless of host env.
 */
class JevMainSurfaceShadowTest {

    private static final String NEVER_SET_CREDENTIAL = "AWX_JEV_TEST_NEVER_SET_CREDENTIAL";

    private final SearchDecisionService decisions = new SearchDecisionService();

    private static MockEnvironment envOff() {
        return new MockEnvironment()
                .withProperty("demo.jev.mode", "off")
                .withProperty("demo.jev.credential-env", NEVER_SET_CREDENTIAL);
    }

    private static MockEnvironment envOnUnconfigured() {
        return new MockEnvironment()
                .withProperty("demo.jev.mode", "on")
                .withProperty("demo.jev.credential-env", NEVER_SET_CREDENTIAL);
    }

    @Test
    void adviseMainSurfaceReturnsAdviceContractPerMode() {
        try (JevDecisionAdvisor advisor = new JevDecisionAdvisor(envOff())) {
            var advice = advisor.advise("main", "확정 질문", "search=WEB depth=LIGHT");
            assertNotNull(advice);
            assertEquals("off", advice.mode());
            assertEquals("off", advice.decision());
            assertEquals("disabled", advice.reasonCode());
            assertFalse(advice.usable());
        }
        try (JevDecisionAdvisor advisor = new JevDecisionAdvisor(envOnUnconfigured())) {
            var advice = advisor.advise("main", "확정 질문", "search=WEB depth=LIGHT");
            assertNotNull(advice);
            assertEquals("on", advice.mode());
            assertEquals("defer", advice.decision());
            assertEquals("jev_not_configured", advice.reasonCode());
            assertFalse(advice.usable());
        }
    }

    @Test
    void shadowHookDoesNotChangeAutoDecisionOutput() {
        String searchQuery = "What changed today?";
        String plainQuery = "Local smoke check. Answer in one sentence.";
        boolean searchExpected = ChatApiController.shouldUseWebForSearchMode(
                searchQuery, SearchMode.AUTO, true, true, decisions, 8);
        boolean plainExpected = ChatApiController.shouldUseWebForSearchMode(
                plainQuery, SearchMode.AUTO, true, false, decisions, 5);

        try (JevDecisionAdvisor off = new JevDecisionAdvisor(envOff());
             JevDecisionAdvisor onUnconfigured = new JevDecisionAdvisor(envOnUnconfigured())) {
            assertEquals(searchExpected, ChatApiController.shouldUseWebForSearchMode(
                    searchQuery, SearchMode.AUTO, true, true, decisions, 8, off));
            assertEquals(searchExpected, ChatApiController.shouldUseWebForSearchMode(
                    searchQuery, SearchMode.AUTO, true, true, decisions, 8, onUnconfigured));
            assertEquals(plainExpected, ChatApiController.shouldUseWebForSearchMode(
                    plainQuery, SearchMode.AUTO, true, false, decisions, 5, off));
            assertEquals(plainExpected, ChatApiController.shouldUseWebForSearchMode(
                    plainQuery, SearchMode.AUTO, true, false, decisions, 5, onUnconfigured));
            // OFF / FORCE_* branches never consult the advisor.
            assertFalse(ChatApiController.shouldUseWebForSearchMode(
                    searchQuery, SearchMode.OFF, true, true, decisions, 8, onUnconfigured));
            assertTrue(ChatApiController.shouldUseWebForSearchMode(
                    searchQuery, SearchMode.FORCE_LIGHT, true, true, decisions, 8, onUnconfigured));
        }
    }

    @Test
    void advisorNullLeavesTraceAndOutputUntouched() {
        TraceStore.clear();
        try {
            boolean sixArg = ChatApiController.shouldUseWebForSearchMode(
                    "What changed today?", SearchMode.AUTO, true, true, decisions, 8);
            boolean sevenArgNull = ChatApiController.shouldUseWebForSearchMode(
                    "What changed today?", SearchMode.AUTO, true, true, decisions, 8, null);
            assertEquals(sixArg, sevenArgNull);
            assertNull(TraceStore.get("chat.jev.main.verdict"));

            try (JevDecisionAdvisor off = new JevDecisionAdvisor(envOff())) {
                ChatApiController.shouldUseWebForSearchMode(
                        "What changed today?", SearchMode.AUTO, true, true, decisions, 8, off);
                assertEquals("off", TraceStore.get("chat.jev.main.verdict"));
                assertNull(TraceStore.get("chat.jev.main.agree"));
                assertNull(TraceStore.get("chat.jev.main.adviseFailed"));
            }
            try (JevDecisionAdvisor onUnconfigured = new JevDecisionAdvisor(envOnUnconfigured())) {
                ChatApiController.shouldUseWebForSearchMode(
                        "What changed today?", SearchMode.AUTO, true, true, decisions, 8, onUnconfigured);
                assertEquals("defer", TraceStore.get("chat.jev.main.verdict"));
                assertNull(TraceStore.get("chat.jev.main.adviseFailed"));
            }
        } finally {
            TraceStore.clear();
        }
    }
}
