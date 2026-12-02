package com.abandonware.ai.agent.integrations.service.rag.kalloc;

import static org.junit.jupiter.api.Assertions.*;

import java.time.Duration;
import org.junit.jupiter.api.Test;

class KAllocatorTest {
    @Test
    void preservesTheCostSavingTargetWhenThereIsSpareCapacity() {
        var settings = new KAllocator.Settings();
        settings.policy = "cost_saver";
        var plan = new KAllocator(settings).decide(null);
        assertArrayEquals(new int[]{4, 4, 4}, new int[]{plan.webK, plan.vectorK, plan.kgK});
        assertEquals(24, plan.poolLimit);
    }

    @Test
    void handlesTightShareAndInfeasibleMinimumWithoutGrowingTheCap() {
        var settings = new KAllocator.Settings();
        settings.maxSourceShare = 0.34;
        settings.maxTotalK = 32;
        var allocator = new KAllocator(settings);
        var balanced = assertTimeoutPreemptively(Duration.ofSeconds(2), () -> allocator.decide(null));
        assertArrayEquals(new int[]{8, 8, 8}, new int[]{balanced.webK, balanced.vectorK, balanced.kgK});
        settings.minPerSource = Integer.MAX_VALUE;
        settings.maxTotalK = 7;
        var tight = allocator.decide(null);
        assertEquals(7, tight.webK + tight.vectorK + tight.kgK);
        assertEquals(7, tight.poolLimit);
        assertTrue(Math.max(tight.webK, Math.max(tight.vectorK, tight.kgK)) <= 3);
        settings.maxTotalK = 0;
        var off = allocator.decide(null);
        assertEquals(0, off.webK + off.vectorK + off.kgK);
    }
}
