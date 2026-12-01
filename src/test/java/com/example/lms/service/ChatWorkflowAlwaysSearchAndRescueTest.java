package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.guard.InteractionEvidencePolicy;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.service.guard.GuardContext;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class ChatWorkflowAlwaysSearchAndRescueTest {

    private static ChatRequestDto webAllowed(Boolean alwaysSearch) {
        return ChatRequestDto.builder()
                .message("자바 GC 원리를 쉽게 설명해줘")
                .useWebSearch(Boolean.TRUE)
                .searchMode(SearchMode.AUTO)
                .alwaysSearchNaverBrave(alwaysSearch)
                .build();
    }

    @Test
    void resolveFlagPrefersRequestThenUserThenAdminThenFactory() {
        assertNull(ChatWorkflow.resolveAlwaysSearchNaverBrave(null));
        assertNull(ChatWorkflow.resolveAlwaysSearchNaverBrave(webAllowed(null)));

        ChatRequestDto factoryOnly = webAllowed(null);
        factoryOnly.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of(),
                Map.of("alwaysSearchNaverBrave", Boolean.TRUE)));
        assertEquals(Boolean.TRUE, ChatWorkflow.resolveAlwaysSearchNaverBrave(factoryOnly));

        ChatRequestDto adminOverFactory = webAllowed(null);
        adminOverFactory.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of("alwaysSearchNaverBrave", Boolean.FALSE), Map.of(),
                Map.of("alwaysSearchNaverBrave", Boolean.TRUE)));
        assertEquals(Boolean.FALSE, ChatWorkflow.resolveAlwaysSearchNaverBrave(adminOverFactory));

        ChatRequestDto userOverAdmin = webAllowed(null);
        userOverAdmin.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of("alwaysSearchNaverBrave", Boolean.TRUE),
                Map.of("alwaysSearchNaverBrave", Boolean.FALSE), Map.of(), Map.of()));
        assertEquals(Boolean.TRUE, ChatWorkflow.resolveAlwaysSearchNaverBrave(userOverAdmin));

        ChatRequestDto requestWins = webAllowed(Boolean.TRUE);
        requestWins.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of("alwaysSearchNaverBrave", Boolean.FALSE), Map.of(), Map.of(), Map.of()));
        assertEquals(Boolean.TRUE, ChatWorkflow.resolveAlwaysSearchNaverBrave(requestWins));
    }

    @Test
    void eligibleRequiresFlagWebModeNotOffAndNoScopeBlock() {
        assertTrue(ChatWorkflow.alwaysSearchNaverBraveEligible(webAllowed(Boolean.TRUE), false));

        assertFalse(ChatWorkflow.alwaysSearchNaverBraveEligible(webAllowed(Boolean.FALSE), false));
        assertFalse(ChatWorkflow.alwaysSearchNaverBraveEligible(webAllowed(null), false));
        assertFalse(ChatWorkflow.alwaysSearchNaverBraveEligible(null, false));

        ChatRequestDto webOff = ChatRequestDto.builder()
                .message("질문")
                .useWebSearch(Boolean.FALSE)
                .searchMode(SearchMode.AUTO)
                .alwaysSearchNaverBrave(Boolean.TRUE)
                .build();
        assertFalse(ChatWorkflow.alwaysSearchNaverBraveEligible(webOff, false));

        ChatRequestDto modeOff = ChatRequestDto.builder()
                .message("질문")
                .useWebSearch(Boolean.TRUE)
                .searchMode(SearchMode.OFF)
                .alwaysSearchNaverBrave(Boolean.TRUE)
                .build();
        assertFalse(ChatWorkflow.alwaysSearchNaverBraveEligible(modeOff, false));

        assertFalse(ChatWorkflow.alwaysSearchNaverBraveEligible(webAllowed(Boolean.TRUE), true));
    }

    @Test
    void guardContextReceivesBoundEligibility() {
        GuardContext gctx = new GuardContext();
        gctx.setAlwaysSearchNaverBrave(
                ChatWorkflow.alwaysSearchNaverBraveEligible(webAllowed(Boolean.TRUE), false));
        assertTrue(gctx.isAlwaysSearchNaverBrave());

        GuardContext off = new GuardContext();
        off.setAlwaysSearchNaverBrave(
                ChatWorkflow.alwaysSearchNaverBraveEligible(webAllowed(Boolean.FALSE), false));
        assertFalse(off.isAlwaysSearchNaverBrave());
    }

    @Test
    void autoHeuristicOverrideKeepsExclusionPolicies() {
        GuardContext clean = new GuardContext();
        var neutral = InteractionEvidencePolicy.offDecision();
        var defensive = new InteractionEvidencePolicy.Decision(
                InteractionEvidencePolicy.FeatureMode.ENFORCE,
                InteractionEvidencePolicy.ResponseStyle.STANDARD,
                InteractionEvidencePolicy.SecurityStance.DEFENSIVE,
                InteractionEvidencePolicy.EvidenceMode.STRICT,
                InteractionEvidencePolicy.MemoryWriteMode.SUPPRESS,
                InteractionEvidencePolicy.FailureMode.FAIL_CLOSED,
                List.of());

        assertTrue(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                true, "자바 GC 원리를 쉽게 설명해줘", clean, neutral, null, null));

        assertFalse(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                false, "자바 GC 원리를 쉽게 설명해줘", clean, neutral, null, null));

        assertFalse(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                true, "안녕", clean, neutral, null, null));

        GuardContext sensitive = new GuardContext();
        sensitive.setSensitiveTopic(true);
        assertFalse(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                true, "자바 GC 원리를 쉽게 설명해줘", sensitive, neutral, null, null));

        assertFalse(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                true, "자바 GC 원리를 쉽게 설명해줘", clean, defensive, null, null));

        assertFalse(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                true, "자바 GC 원리를 쉽게 설명해줘", clean, neutral, "BLOCK", null));

        assertFalse(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                true, "자바 GC 원리를 쉽게 설명해줘", clean, neutral, null, "HIGH"));

        assertTrue(ChatWorkflow.alwaysSearchAutoHeuristicOverride(
                true, "자바 GC 원리를 쉽게 설명해줘", null, null, null, null));
    }

    @Test
    void googleSearchRescueFlagPropagatesThroughRequestPath() {
        ChatRequestDto dto = ChatRequestDto.builder()
                .message("질문")
                .googleSearchRescueEnabled(Boolean.TRUE)
                .build();
        assertTrue(dto.isGoogleSearchRescueEnabled());
        assertTrue(dto.toBuilder().build().isGoogleSearchRescueEnabled());

        ChatRequestDto unset = ChatRequestDto.builder().message("질문").build();
        assertNull(unset.getGoogleSearchRescueEnabled());
        assertFalse(unset.isGoogleSearchRescueEnabled());

        ChatRequestDto off = ChatRequestDto.builder()
                .message("질문")
                .googleSearchRescueEnabled(Boolean.FALSE)
                .build();
        assertFalse(off.isGoogleSearchRescueEnabled());
        assertFalse(off.toBuilder().build().isGoogleSearchRescueEnabled());
    }
}
