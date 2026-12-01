package com.example.lms.prompt;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic history and prompt contract only, never real camera/model quality proof. */
class FocusPhotoContextBoundaryTest {
    private final StandardPromptBuilder builder=new StandardPromptBuilder();

    @Test void historicalPhotoReadingCannotBecomeCurrentVisualEvidence() {
        String question="What does the current warning mean?";
        String historical="User: Earlier synthetic price?\nAssistant: Earlier photo showed 12500 won.";
        var ctx=PromptContext.builder().userQuery(question).history(historical)
                .focusAnswerLengthChars(400).ragEnabled(false).build();
        String body=builder.build(ctx),instruction=builder.buildInstructions(ctx);
        assertTrue(body.contains("Earlier photo showed 12500 won."),"keep continuity, but classify its evidence scope");
        assertTrue(body.endsWith("### USER QUESTION\n"+question));
        assertTrue(instruction.contains("### FOCUS CURRENT PHOTO EVIDENCE"),"photo temporal boundary must survive canonical text-only fallback");
        assertTrue(instruction.contains("Only images attached to the current request"));
        assertTrue(instruction.contains("Past photo observations and prices"));
        assertTrue(instruction.contains("no current image"));
        assertTrue(instruction.contains("unreadable text or prices"));
    }

    @Test void photoBoundarySurvivesCustomFormatAndSearchPermission() {
        var ctx=PromptContext.builder().userQuery("Help me solve this.").focusAnswerLengthChars(400)
                .focusAnswerInstruction("Use two short sentences.").ragEnabled(false).build();
        String instruction=builder.buildInstructions(ctx);
        assertTrue(instruction.contains("Use two short sentences."));
        assertTrue(instruction.contains("### FOCUS CURRENT PHOTO EVIDENCE"));
        assertTrue(instruction.contains("current question"));
    }

    @Test void ordinaryChatKeepsItsExistingScope() {
        var ctx=PromptContext.builder().userQuery("An ordinary question").build();
        assertFalse(builder.buildInstructions(ctx).contains("### FOCUS CURRENT PHOTO EVIDENCE"));
    }
}
