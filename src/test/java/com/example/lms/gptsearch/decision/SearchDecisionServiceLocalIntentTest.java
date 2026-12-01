package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SearchDecisionServiceLocalIntentTest {

    private final SearchDecisionService service = new SearchDecisionService();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void koreanLocalRecommendationTriggersLightSearch() {
        SearchDecision decision = service.decide("부산 해운대 맛집 추천", SearchMode.AUTO, null, 5);

        assertTrue(decision.shouldSearch(), decision.reason());
        assertEquals(SearchDecision.Depth.LIGHT, decision.depth());
    }

    @Test
    void koreanNearbyQueryTriggersLightSearch() {
        SearchDecision decision = service.decide("강남역 근처 카페", SearchMode.AUTO, null, 5);

        assertTrue(decision.shouldSearch(), decision.reason());
        assertEquals(SearchDecision.Depth.LIGHT, decision.depth());
    }

    @Test
    void englishNearMeTriggersLightSearch() {
        SearchDecision decision = service.decide("best ramen near me", SearchMode.AUTO, null, 5);

        assertTrue(decision.shouldSearch(), decision.reason());
        assertEquals(SearchDecision.Depth.LIGHT, decision.depth());
    }

    @Test
    void nonLocalQueriesKeepExistingDecisions() {
        assertFalse(service.decide("2+3", SearchMode.AUTO, null, 5).shouldSearch());
        assertFalse(service.decide("안녕", SearchMode.AUTO, null, 5).shouldSearch());
        assertFalse(service.decide("방금 추천한 거 다시 말해줘", SearchMode.AUTO, null, 5).shouldSearch());
    }
}
