package com.example.lms.g2.fast;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.g2.agent.G2AgentAnswerPipeline;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.LongSupplier;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class FallbackLlmClientBudgetTest {
    @AfterEach void cleanup() { TimeBudgetContext.clear(); }

    private static TimeBudget budget(long millis, AtomicLong clock) throws Exception {
        var constructor = TimeBudget.class.getDeclaredConstructor(long.class, LongSupplier.class);
        constructor.setAccessible(true);
        return constructor.newInstance(millis, (LongSupplier) clock::get);
    }

    @Test void explicitBudgetReachesPipelineAndContextIsCleared() {
        var pipeline = mock(G2AgentAnswerPipeline.class);
        when(pipeline.answer(any(ChatRequestDto.class))).thenAnswer(call -> {
            var seen = TimeBudgetContext.get();
            assertNotNull(seen, "the fallback's deadline must reach the grounded pipeline");
            assertTrue(seen.remainingMillis() <= 600);
            return null;
        });
        FallbackLlmClient.pipeline(pipeline).answer("public fixture", Duration.ofMillis(600));
        verify(pipeline).answer(any(ChatRequestDto.class));
        assertNull(TimeBudgetContext.get());
    }

    @Test void shorterParentBudgetAndCancellationRemainEffective() throws Exception {
        var clock = new AtomicLong();
        var parent = budget(200, clock);
        TimeBudgetContext.set(parent);
        var pipeline = mock(G2AgentAnswerPipeline.class);
        when(pipeline.answer(any(ChatRequestDto.class))).thenAnswer(call -> {
            var child = TimeBudgetContext.get();
            assertNotSame(parent, child);
            assertEquals(200, child.remainingMillis());
            clock.set(150_000_000L);
            assertEquals(50, child.remainingMillis());
            parent.cancel();
            assertTrue(child.expired());
            return null;
        });
        FallbackLlmClient.pipeline(pipeline).answer("public fixture", Duration.ofSeconds(2));
        verify(pipeline).answer(any(ChatRequestDto.class));
        assertSame(parent, TimeBudgetContext.scopedBudget());
    }

    @Test void narrowerStageBudgetIsAppliedAndParentRestored() throws Exception {
        var parent = budget(8_000, new AtomicLong());
        TimeBudgetContext.set(parent);
        var pipeline = mock(G2AgentAnswerPipeline.class);
        when(pipeline.answer(any(ChatRequestDto.class))).thenAnswer(call -> {
            assertEquals(600, TimeBudgetContext.get().remainingMillis());
            return null;
        });
        FallbackLlmClient.pipeline(pipeline).answer("public fixture", Duration.ofMillis(600));
        assertSame(parent, TimeBudgetContext.get());
    }

    @Test void exhaustedOrCancelledParentDoesNotStartPipeline() throws Exception {
        for (boolean cancelled : new boolean[]{false, true}) {
            var clock = new AtomicLong();
            var parent = budget(100, clock);
            if (cancelled) parent.cancel(); else clock.set(100_000_000L);
            TimeBudgetContext.set(parent);
            var pipeline = mock(G2AgentAnswerPipeline.class);
            assertNull(FallbackLlmClient.pipeline(pipeline).answer("public fixture", Duration.ofSeconds(2)));
            verifyNoInteractions(pipeline);
            assertSame(parent, TimeBudgetContext.scopedBudget());
        }
    }

    @Test void invalidBudgetCannotStartUnboundedWork() {
        for (Duration allowance : new Duration[]{null, Duration.ZERO, Duration.ofMillis(-1), Duration.ofNanos(1)}) {
            var pipeline = mock(G2AgentAnswerPipeline.class);
            assertNull(FallbackLlmClient.pipeline(pipeline).answer("public fixture", allowance));
            verifyNoInteractions(pipeline);
        }
    }

    @Test void runtimeFailureRestoresOriginalContext() throws Exception {
        var parent = budget(5_000, new AtomicLong());
        TimeBudgetContext.set(parent);
        var pipeline = mock(G2AgentAnswerPipeline.class);
        when(pipeline.answer(any(ChatRequestDto.class))).thenThrow(new IllegalStateException("fixture"));
        assertNull(FallbackLlmClient.pipeline(pipeline).answer("public fixture", Duration.ofMillis(600)));
        assertSame(parent, TimeBudgetContext.scopedBudget());
    }
}
