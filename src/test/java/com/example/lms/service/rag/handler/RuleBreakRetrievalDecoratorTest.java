package com.example.lms.service.rag.handler;

import com.example.lms.guard.rulebreak.RuleBreakContext;
import com.example.lms.guard.rulebreak.RuleBreakPolicy;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.HashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;

class RuleBreakRetrievalDecoratorTest {

    @Test
    void preservesIdentityAndDoesNotMutateCallerOptionsAcrossRuleBreakContexts() {
        assertNull(RuleBreakRetrievalDecorator.safe(null));
        assertNull(RuleBreakRetrievalDecorator.decorateOptions(null, null));

        Map<String, Object> sentinel = new HashMap<>(Map.of("topK", 8, "mode", "hybrid"));
        assertSame(sentinel, RuleBreakRetrievalDecorator.safe(sentinel));

        RuleBreakContext inactive = RuleBreakContext.inactive();
        RuleBreakContext active = RuleBreakContext.active(
                RuleBreakPolicy.SAFE_EXPLORE, "test-scope", Instant.now().plusSeconds(60), "req-1", "hash-1");
        RuleBreakContext expired = RuleBreakContext.active(
                RuleBreakPolicy.SAFE_EXPLORE, "test-scope", Instant.now().minusSeconds(5), "req-2", "hash-2");

        for (RuleBreakContext ctx : new RuleBreakContext[]{null, inactive, active, expired}) {
            Object decorated = RuleBreakRetrievalDecorator.decorateOptions(sentinel, ctx);
            assertSame(sentinel, decorated);
            assertEquals(Map.of("topK", 8, "mode", "hybrid"), sentinel);
        }
    }
}
