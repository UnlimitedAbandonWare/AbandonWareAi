package com.example.lms.service;

import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.domain.enums.VisionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.rag.model.QueryDomain;
import java.lang.reflect.Method;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Characterization usable against both original source and the isolated candidate. */
class ChatWorkflowPolicy1219Test {
    @Test
    void lengthPolicyNumericPresetsAndThirteenArgumentsRemainStable() throws Exception {
        String standard = policy("gpt-5", null, null, null);
        assertTrue(standard.contains("targetTokensOut=1024"));
        assertTrue(standard.contains("Hard cap: ~1843"));
        assertTrue(standard.contains("2~4"));
        assertTrue(standard.contains("6~10"));
        assertFalse(standard.contains("%d"));
        assertFalse(standard.contains("%s"));
        assertTrue(policy("o3", "ultra", AnswerMode.FACT, 1).contains("Hard cap: ~800"));
        assertTrue(policy("gpt-5", "brief", AnswerMode.CREATIVE, 9000).contains("Hard cap: ~1300"));
    }

    @Test
    void resolverHonorsExplicitStrictAndSafetyOverFreePlan() {
        var strict = ChatRequestDto.builder().message("/strict").build();
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(QueryDomain.GENERAL, "LOW", strict, "hypernova", true));
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(QueryDomain.GENERAL, "HIGH", null, "hypernova", true));
        assertEquals(VisionMode.HYBRID,
                ChatWorkflow.resolveVisionMode(null, "LOW", null, "safe_autorun.v1", true));
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(null, "LOW", null, "safe_autorun.v1", false));
    }

    @Test
    void sessionKeyCharacterizationPreservesNumericId() throws Exception {
        Method extract = ChatWorkflow.class.getDeclaredMethod("extractSessionKey", ChatRequestDto.class);
        extract.setAccessible(true);
        assertEquals("chat-42", extract.invoke(null, ChatRequestDto.builder().sessionId(42L).build()));
    }

    static String policy(String model, String hint, AnswerMode mode, Integer tokens) throws Exception {
        Method render = ChatWorkflow.class.getDeclaredMethod("buildOutputLengthPolicy",
                String.class, String.class, AnswerMode.class, Integer.class);
        render.setAccessible(true);
        return (String) render.invoke(null, model, hint, mode, tokens);
    }
}
