package com.example.lms.service;

import static org.junit.jupiter.api.Assertions.assertSame;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import com.example.lms.orchestration.ExecutionPlan;
import com.example.lms.orchestration.ExecutionPlanApplier;
import com.example.lms.orchestration.StrategyConflictResolver;
import org.junit.jupiter.api.Test;

class ExecutionPlanSingleResolutionTest {
    @Test
    void resolvesOncePerApplicationAndStillReevaluatesNextStage() {
        var resolver = mock(StrategyConflictResolver.class);
        var first = ExecutionPlan.normal();
        var later = ExecutionPlan.normal();
        when(resolver.resolve(any())).thenReturn(first, later);
        var applier = new ExecutionPlanApplier(resolver);
        assertSame(first, applier.apply(null, null));
        assertSame(later, applier.apply(null, null));
        verify(resolver, times(2)).resolve(any());
    }
}
