package com.example.lms.service;

import com.example.lms.llm.DynamicChatModelFactory;
import com.example.lms.llm.RequestedModelSelection;
import com.example.lms.routing.RoutingInvocation;
import com.example.lms.routing.RoutingProfile.Role;
import com.example.lms.search.TraceStore;
import com.example.lms.service.routing.PolicyBasedModelRouter;
import com.example.lms.service.routing.RouterPolicy;
import dev.langchain4j.model.chat.ChatModel;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.when;

class PolicyBasedModelRouterPreferredTest {
    private static final String PREFERRED = "llmrouter.openai-economy";
    private static final String AUTOMATIC = "chatgpt-oauth:fixture-auto";

    private final RecordingFactory factory = new RecordingFactory();
    private final PolicyBasedModelRouter router =
            new PolicyBasedModelRouter(new ChatModel() {}, null, null, null, factory);

    @BeforeEach
    void setUp() {
        TraceStore.clear();
        RequestedModelSelection.begin(null);
        ReflectionTestUtils.setField(router, "apiFirstEnabled", true);
    }

    @AfterEach
    void tearDown() {
        TraceStore.clear();
    }

    @Test
    void availableCatalogPreferenceWinsOverAutomaticOauth() {
        markCatalogPreference();
        assertRoute(PREFERRED, PREFERRED, "explicit_llmrouter_preferred");
        assertEquals(List.of(PREFERRED), factory.constructed);
    }

    @Test
    void unavailableCatalogPreferenceKeepsAutomaticOauth() {
        markCatalogPreference();
        factory.preferredAvailable = false;
        assertRoute(PREFERRED, AUTOMATIC, "complex_main_oauth");
        assertEquals(List.of(AUTOMATIC), factory.constructed);
    }

    @Test
    void failedPreferenceConstructionKeepsAutomaticOauth() {
        markCatalogPreference();
        factory.failPreferredConstruction = true;
        assertRoute(PREFERRED, AUTOMATIC, "complex_main_oauth");
        assertEquals(List.of(PREFERRED, AUTOMATIC), factory.constructed);
    }

    @Test
    void automaticModeStillStartsWithOauth() {
        assertRoute("llmrouter.auto", AUTOMATIC, "complex_main_oauth");
        assertEquals(List.of(AUTOMATIC), factory.constructed);
    }

    @Test
    void aPlanRouteOnAnAutomaticRequestDoesNotBecomeAnExplicitPreference() {
        assertRoute(PREFERRED, AUTOMATIC, "complex_main_oauth");
        assertEquals(List.of(AUTOMATIC), factory.constructed);
    }

    @Test
    void preferredRouteProbesEligibilityOnce() {
        markCatalogPreference();
        factory.failRepeatPreferenceProbe = true;
        assertRoute(PREFERRED, PREFERRED, "explicit_llmrouter_preferred");
        assertEquals(1, factory.preferredProbes);
    }

    @Test
    void failedPreferenceEligibilityLookupKeepsAutomaticOauth() {
        markCatalogPreference();
        factory.failPreferenceProbe = true;
        assertRoute(PREFERRED, AUTOMATIC, "complex_main_oauth");
        assertEquals(List.of(AUTOMATIC), factory.constructed);
        assertEquals(1, factory.preferredProbes);
    }

    @Test
    void unavailableOptionalTiersDoNotAbortAValidPreferredRoute() {
        markCatalogPreference();
        factory.failOptionalTierProbe = true;
        var policy = mock(RouterPolicy.class);
        when(policy.shouldPromote(any())).thenReturn(true);
        var promotingRouter = new PolicyBasedModelRouter(new ChatModel() {}, null, null, policy, factory);
        ReflectionTestUtils.setField(promotingRouter, "apiFirstEnabled", true);
        promotingRouter.routeMain("fact", "high", "short", 64, PREFERRED, "fixture content query", false);
        assertEquals(PREFERRED, RequestedModelSelection.mainDecision().selectedKey());
        assertEquals(List.of(PREFERRED), factory.constructed);
    }

    @Test
    void aBoundMainRoleKeepsItsExistingRoutingPath() {
        markCatalogPreference();
        var bound = mock(RoutingInvocation.class);
        try (var invocations = mockStatic(RoutingInvocation.class)) {
            invocations.when(() -> RoutingInvocation.current(Role.MAIN_DEFAULT))
                    .thenReturn(Optional.of(bound));
            assertRoute(PREFERRED, AUTOMATIC, "complex_main_oauth");
            assertEquals(List.of(AUTOMATIC), factory.constructed);
        }
    }

    @Test
    void fixedOauthStillUsesTheRequestedIdentity() {
        String fixed = "chatgpt-oauth:fixture-fixed";
        RequestedModelSelection.begin(fixed);
        assertRoute(fixed, fixed, "explicit_main");
        assertEquals(List.of(fixed), factory.constructed);
    }

    private static void markCatalogPreference() {
        RequestedModelSelection.begin(null, null, PREFERRED);
    }

    private void assertRoute(String requested, String selected, String reason) {
        router.routeMain("fact", "low", "short", 64, requested, "fixture content query", false);
        var decision = RequestedModelSelection.mainDecision();
        assertEquals(requested, decision.requestedKey());
        assertEquals(selected, decision.selectedKey());
        assertEquals(reason, decision.reason());
    }

    private static final class RecordingFactory extends DynamicChatModelFactory {
        private final List<String> constructed = new ArrayList<>();
        private boolean preferredAvailable = true;
        private boolean failPreferredConstruction;
        private boolean failPreferenceProbe;
        private boolean failOptionalTierProbe;
        private boolean failRepeatPreferenceProbe;
        private int preferredProbes;

        RecordingFactory() {
            super(null, null);
        }

        @Override
        public String automaticMainRoute() {
            return AUTOMATIC;
        }

        @Override
        public boolean canServe(String id) {
            if (!PREFERRED.equals(id)) {
                if (failOptionalTierProbe && !AUTOMATIC.equals(id)) {
                    throw new IllegalStateException("fixture optional tier eligibility failure");
                }
                return true;
            }
            preferredProbes++;
            if (failPreferenceProbe || (preferredProbes > 1 && failRepeatPreferenceProbe)) {
                throw new IllegalStateException("fixture eligibility lookup failure");
            }
            return preferredAvailable;
        }

        @Override
        public ChatModel lcWithTimeout(String id, Double temperature, Double topP, Integer maxTokens,
                int timeout) {
            constructed.add(id);
            if (PREFERRED.equals(id) && failPreferredConstruction) {
                throw new IllegalStateException("fixture construction unavailable");
            }
            return new ChatModel() {};
        }

        @Override
        public ChatModel lcWithTimeout(String id, Double temperature, Double topP, Double frequencyPenalty,
                Double presencePenalty, Integer maxTokens, int timeout, Integer retries) {
            constructed.add(id);
            return new ChatModel() {};
        }
    }
}
