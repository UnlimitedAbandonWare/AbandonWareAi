package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.legacy.ChatServiceLegacy;
import com.example.lms.service.patch.ChatServiceLegacyPatch;
import org.junit.jupiter.api.Test;
import org.springframework.cache.annotation.Cacheable;
import org.springframework.expression.spel.standard.SpelExpressionParser;
import org.springframework.expression.spel.support.StandardEvaluationContext;

import java.util.HashSet;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ResponseCacheNamespaceTest {
    @Test
    void sharedCacheHasDistinctV3KeysForTheFourLegacyResultTypes() throws Exception {
        String message = "untrusted raw cache fixture";
        ChatRequestDto req = ChatRequestDto.builder().message(message).build();
        String v3 = ChatService.cacheKey(req);
        var context = new StandardEvaluationContext();
        context.setVariable("req", req);
        var spel = new SpelExpressionParser();
        var keys = new HashSet<String>();
        keys.add(v3);
        for (Class<?> type : List.of(ChatOrchestrator.class, ChatServiceLegacy.class,
                ChatOrchestratorPatch.class, ChatServiceLegacyPatch.class)) {
            var cache = type.getMethod("continueChat", ChatRequestDto.class).getAnnotation(Cacheable.class);
            assertEquals("chatResponses", cache.value()[0]);
            String key = spel.parseExpression(cache.key()).getValue(context, String.class);
            assertTrue(key.startsWith(v3 + ":"));
            assertFalse(key.contains(message));
            assertTrue(keys.add(key));
            assertEquals(Boolean.FALSE, spel.parseExpression(cache.condition()).getValue(context, Boolean.class));
        }
    }
}
