package com.example.lms.prompt;

import com.example.lms.service.ChatConversationContext.Scope;
import com.example.lms.guard.ConversationFrameV1;
import com.example.lms.guard.InteractionEvidencePolicy;
import java.util.List;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class SurfacePromptIsolationFocusedTest {
    @Test
    void ordinaryChatDoesNotPickDisplayPolicyFromAStrayLength() {
        var input = PromptContext.builder().userQuery("fixture question")
                .minWordCount(100).sectionSpec(List.of("Fixture outline"))
                .focusAnswerLengthChars(400).focusAnswerInstruction("DISPLAY_SENTINEL").build();
        assertThat(new StandardPromptBuilder().buildInstructions(input))
                .contains("Fixture outline").doesNotContain("DISPLAY FOCUS OUTPUT", "DISPLAY_SENTINEL");
    }

    @Test
    void metaDisplayRetainsItsPolicyWhenContextIsCopied() {
        var context = PromptContext.builder().userQuery("fixture question")
                .conversationScope(Scope.META_FOCUS).focusAnswerLengthChars(400)
                .focusAnswerInstruction("DISPLAY_SENTINEL").build().toBuilder().build();
        assertThat(new StandardPromptBuilder().buildInstructions(context))
                .contains("DISPLAY FOCUS OUTPUT", "DISPLAY_SENTINEL").doesNotContain("EVEN G2 ANSWER");
    }

    @Test
    void evenOutputUsesItsOwnInstructionsWithoutRequiringPriorTurns() {
        var context = PromptContext.builder().userQuery("fixture question")
                .conversationScope(Scope.G2).focusAnswerInstruction("EVEN_SENTINEL").build().toBuilder().build();
        assertThat(new StandardPromptBuilder().buildInstructions(context))
                .contains("EVEN G2 ANSWER", "EVEN_SENTINEL").doesNotContain("DISPLAY FOCUS OUTPUT", "RAG tutor");
    }

    @Test
    void evenOutputRetainsSharedDefensiveAndSafetyPolicies() {
        var defensive = new InteractionEvidencePolicy.Decision(InteractionEvidencePolicy.FeatureMode.ENFORCE, null,
                InteractionEvidencePolicy.SecurityStance.DEFENSIVE, InteractionEvidencePolicy.EvidenceMode.STRICT,
                null, InteractionEvidencePolicy.FailureMode.FAIL_CLOSED, List.of());
        var safety = new ConversationFrameV1(ConversationFrameV1.Mode.ENFORCE, ConversationFrameV1.Stance.SAFETY_FIRST,
                null, false, false, false, null);
        var context = PromptContext.builder().userQuery("fixture question").conversationScope(Scope.G2)
                .focusAnswerInstruction("EVEN_SENTINEL").interactionPolicyDecision(defensive).conversationFrame(safety).build();
        assertThat(new StandardPromptBuilder().buildInstructions(context))
                .contains("EVEN G2 ANSWER", "EVEN_SENTINEL\n", "DEFENSIVE EVIDENCE HANDLING", "SAFETY-FIRST RESPONSE")
                .doesNotContain("EVEN_SENTINEL###");
    }
}
