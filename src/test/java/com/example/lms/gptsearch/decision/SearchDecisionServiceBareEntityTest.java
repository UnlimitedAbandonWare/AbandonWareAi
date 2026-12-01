package com.example.lms.gptsearch.decision;

import com.example.lms.api.ChatApiController;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.SelfAskSearchBudget;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;

class SearchDecisionServiceBareEntityTest {
    private final SearchDecisionService decisions = new SearchDecisionService();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    @SuppressWarnings("unchecked")
    void ordinaryAutoAdmitsOneUnchangedLightLookupForEachBareName() {
        for (String query : List.of("Genshin Impact Danica", "Lunar Harbor Zephyr")) {
            var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
            SelfAskSearchBudget.restore(budget);
            Consumer<String> provider = mock(Consumer.class);
            var decision = decisions.decide(query, SearchMode.AUTO, null, 3);

            assertTrue(decision.shouldSearch(), query);
            assertEquals(SearchDecision.Depth.LIGHT, decision.depth());
            if (admitted(query, SearchMode.AUTO, true)
                    && SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), query)) {
                provider.accept(query);
            }
            verify(provider).accept(query);
            verifyNoMoreInteractions(provider);
            assertEquals(1, TraceStore.get("executionMode.queryCount"));
            assertEquals(1, TraceStore.get("executionMode.httpAttempts"));
            assertEquals(Boolean.FALSE, TraceStore.get("executionMode.expanded"));
        }
    }

    @Test
    void localInstructionsAndPrivateInputStayOutsideTheNewAdmission() {
        for (String query : List.of("Previous Chat Message", "Translate This Text", "Show My Account",
                "Lunar Harbor Zephyr user@example.test", "lunar harbor zephyr", "Translate into Korean: The sky is blue.")) {
            assertFalse(admitted(query, SearchMode.AUTO, true), query);
        }
        assertFalse(admitted("Lunar Harbor Zephyr", SearchMode.OFF, true));
        assertFalse(admitted("Lunar Harbor Zephyr", SearchMode.AUTO, false));
        assertFalse(decisions.decide("Lunar Harbor Zephyr", SearchMode.AUTO, List.of("unknown"), 3).shouldSearch());
    }

    @Test
    void ordinaryAutoDoesNotAdmitTitleCaseSocialPhrases() {
        for (String query : List.of("Good Morning Everyone", "Good Afternoon To All", "Good Evening Dear Friends",
                "Good Night Sleep Tight", "Happy Birthday Everyone", "Happy New Year", "Thank You Very Much",
                "See You Tomorrow", "Hello There Everyone", "Congratulations On Graduating",
                "Good Morning To You All", "See You Next Week", "See You Later Guys")) {
            assertFalse(decisions.decide(query, SearchMode.AUTO, null, 3).shouldSearch(), query);
            assertFalse(admitted(query, SearchMode.AUTO, true), query);
        }
    }

    @Test
    void ordinaryAutoAdmitsNamesWithTitleCaseWordsOrAProductAcronym() {
        for (String query : List.of("Genshin Impact Danica", "Honkai Star Rail", "Nvidia GeForce RTX",
                "Good Morning America", "Hello Kitty Island Adventure", "See You Again Wiz Khalifa")) {
            var decision = decisions.decide(query, SearchMode.AUTO, null, 3);
            assertTrue(decision.shouldSearch(), query);
            assertEquals(SearchDecision.Depth.LIGHT, decision.depth(), query);
            assertTrue(admitted(query, SearchMode.AUTO, true), query);
        }
    }

    @Test
    void publicAdmissionStillUsesItsOwnEnablementAndLightDepth() {
        String query = "Genshin Impact Danica";
        var controller = mock(ChatApiController.class, CALLS_REAL_METHODS);
        var request = ChatRequestDto.builder().message(query).useRag(true).build();
        assertFalse(decisions.decideForPublicChat(query, 3).shouldSearch());
        assertTrue(ReflectionTestUtils.<Boolean>invokeMethod(controller, "decidePublicWebSearch",
                request, SearchMode.AUTO, true, 3));
        assertEquals("LIGHT", TraceStore.get("chat.search.autoDecision.depth"));
        assertFalse(ReflectionTestUtils.<Boolean>invokeMethod(controller, "decidePublicWebSearch",
                request, SearchMode.OFF, true, 3));
    }

    private boolean admitted(String query, SearchMode mode, boolean webAllowed) {
        return Boolean.TRUE.equals(ReflectionTestUtils.invokeMethod(ChatApiController.class,
                "shouldUseWebForSearchMode", query, mode, webAllowed, true, decisions, 3));
    }
}
