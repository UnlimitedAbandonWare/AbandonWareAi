package com.example.lms.service;

import com.example.lms.learning.context.RagLearningSupportContext;
import com.example.lms.prompt.PromptContext;
import com.example.lms.service.verbosity.VerbosityProfile;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatPromptContextStepTest {
    private static final List<ChatHistoryService.RecentHistoryTurn> HISTORY =
            List.of(new ChatHistoryService.RecentHistoryTurn(17L, "user", "earlier", 1));

    @Test
    void suppliedConversationKeepsTheConfirmedQuestionAndSearchRequirement() {
        var conversation = new ChatConversationContext(
                List.of(new ChatConversationContext.Turn("recent question", "recent answer")), "", List.of())
                .withFocusGoogleSearch(true, true);
        var context = contextFor(conversation);
        assertEquals("confirmed", context.userQuery());
        assertTrue(context.focusNativeGoogleSearch());
        assertEquals("", context.history());
        assertNull(context.lastAssistantAnswer());
        assertEquals(HISTORY, context.recentHistoryTurns());
        assertTrue(context.topicMemoryScoped());
        assertFalse(context.unresolvedEntityIdentity());
        assertTrue(context.generalBackgroundAllowed());
        assertEquals(2, conversation.roleMessages().size());
    }

    @Test
    void ordinaryChatUsesOriginalQuestionAndKeepsConfirmedSubjectSeparate() {
        var context = contextFor(ChatConversationContext.empty());
        assertEquals("confirmed", context.userQuery());
        assertTrue(context.systemInstruction().contains("네리아"));
        assertFalse(context.focusNativeGoogleSearch());
        assertEquals(List.of(), context.web());
        assertEquals(List.of(), context.rag());
        assertEquals("inline", context.citationStyle());
        assertEquals("recent question", context.history());
        assertEquals("recent answer", context.lastAssistantAnswer());
        assertFalse(context.topicMemoryScoped());
        assertTrue(context.unresolvedEntityIdentity());
        assertEquals("ambiguous name", context.unresolvedEntityName());
        assertFalse(context.generalBackgroundAllowed());
    }

    @Test
    void onlyKnownAudienceHintsReachThePrompt() {
        for (String audience : List.of("dev", "pm", "enduser")) {
            assertEquals(audience, contextFor(ChatConversationContext.empty(), audience).audience());
        }
        assertNull(contextFor(ChatConversationContext.empty(), null).audience());
        assertNull(contextFor(ChatConversationContext.empty(), "dev\nextra instruction").audience());
    }

    private static PromptContext contextFor(ChatConversationContext conversation) {
        return contextFor(conversation, "enduser");
    }

    private static PromptContext contextFor(ChatConversationContext conversation, String audience) {
        var turn = new ChatPromptContextStep.Turn("confirmed", "네리아", "recent answer",
                "recent question", HISTORY, conversation.present(), Map.of(), conversation, null);
        var evidence = new ChatPromptContextStep.Evidence(true, null, List.of(), null, Map.of(),
                RagLearningSupportContext.empty(), null);
        var verbosity = new VerbosityProfile("standard", 0, 300, audience, "inline", List.of());
        var policy = new ChatPromptContextStep.Policy("GENERAL", null, null, null, verbosity,
                List.of(), null, null, null, null, null,
                !conversation.present(), "ambiguous name", conversation.present());
        return ChatPromptContextStep.assemble(turn, evidence, policy, key -> null, key -> null).build();
    }
}
