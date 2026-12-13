package com.example.lms.uaw.autolearn;

import com.example.lms.jobs.JdbcJobService;
import com.example.lms.jobs.JobService;
import com.example.lms.scheduler.VectorStoreFlushScheduler;
import com.example.lms.search.TraceStore;
import com.example.lms.service.VectorStoreService;
import com.example.lms.uaw.orchestration.UawOrchestrationGate;
import com.example.lms.uaw.presence.UserAbsenceGate;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import javax.sql.DataSource;
import java.lang.reflect.Proxy;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.Statement;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

class AutoLearnAndIdleSchedulerBackoffTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    @SuppressWarnings("unchecked")
    void diagnosticsDefaultFalseMatchesYamlAndDisabledTicksStopRepeatingTraceNoise() {
        MockEnvironment env = new MockEnvironment();
        Map<String, Object> snap = SelfLearningBridgeDiagnostics.snapshot(env, Map.of(), Map.of());
        Map<String, Object> idleTrain = (Map<String, Object>) snap.get("idleTrain");
        Map<String, Object> datasetPipeline = (Map<String, Object>) snap.get("datasetPipeline");
        assertEquals(Boolean.FALSE, idleTrain.get("autolearnEnabled"));
        assertEquals(Boolean.FALSE, idleTrain.get("idleTriggerEnabled"));
        assertEquals(Boolean.FALSE, idleTrain.get("enabled"));
        assertEquals(Boolean.FALSE, datasetPipeline.get("idleTrainCurationAllowed"));

        // Verify omitted AutoLearn config defaults to false in BOTH diagnostics and orchestrator (SOL 5 F08)
        UserAbsenceGate absenceGate = mock(UserAbsenceGate.class);
        UawOrchestrationGate orchGate = mock(UawOrchestrationGate.class);
        UawAutolearnService autolearnSvc = mock(UawAutolearnService.class);
        AutolearnRagRetrainOrchestrator retrain = mock(AutolearnRagRetrainOrchestrator.class);
        AutoLearnBudgetManager budget = mock(AutoLearnBudgetManager.class);
        UawAutolearnQualityTracker tracker = mock(UawAutolearnQualityTracker.class);

        UawAutolearnOrchestrator omittedOrchestrator = new UawAutolearnOrchestrator(
                env, new UawAutolearnProperties(), absenceGate, orchGate, autolearnSvc, retrain, budget, tracker);
        omittedOrchestrator.tick();
        assertEquals("disabled", TraceStore.get("uaw.idle.skip.reason"));
        TraceStore.clear();

        MockEnvironment disabledEnv = new MockEnvironment()
                .withProperty("uaw.autolearn.enabled", "false")
                .withProperty("uaw.autolearn.idle-trigger.enabled", "false");
        UawAutolearnProperties props = new UawAutolearnProperties();
        props.getIdleTrigger().setEnabled(false);
        UawAutolearnOrchestrator orchestrator = new UawAutolearnOrchestrator(
                disabledEnv, props, absenceGate, orchGate, autolearnSvc, retrain, budget, tracker);

        orchestrator.tick();
        assertEquals("disabled", TraceStore.get("uaw.idle.skip.reason"));
        TraceStore.clear();

        for (int i = 0; i < 99; i++) {
            orchestrator.tick();
        }
        assertNull(TraceStore.get("uaw.idle.skip.reason"));
        verifyNoInteractions(autolearnSvc, retrain);
    }

    @Test
    void vectorStoreFlushSchedulerFastPathsEmptyQueueAndFlushesImmediatelyWhenNonEmpty() {
        VectorStoreService store = mock(VectorStoreService.class);
        VectorStoreFlushScheduler scheduler = new VectorStoreFlushScheduler(store);

        when(store.pendingSize()).thenReturn(0);
        for (int i = 0; i < 1000; i++) {
            scheduler.tick();
        }
        verify(store, times(1000)).pendingSize();
        verifyNoMoreInteractions(store);

        when(store.pendingSize()).thenReturn(1);
        scheduler.tick();
        verify(store, times(1)).triggerFlushIfDue();
    }

    @Test
    void jdbcJobServiceAppliesIdleBackoffAndWakesImmediatelyOnEnqueue() throws Exception {
        String url = "jdbc:h2:mem:job_backoff_" + System.nanoTime() + ";MODE=MySQL;DB_CLOSE_DELAY=-1";
        DriverManagerDataSource rawDs = new DriverManagerDataSource(url, "sa", "");
        try (Connection conn = rawDs.getConnection(); Statement st = conn.createStatement()) {
            for (String path : new String[]{
                    "main/resources/db/migration/V20260912__durable_jobs.sql",
                    "main/resources/db/migration/V20260912_03__job_idempotency.sql",
                    "main/resources/db/migration/V20260929__f01_understanding_receipt.sql"}) {
                String sql = Files.readString(Path.of(path)).lines()
                        .filter(line -> !line.trim().startsWith("--"))
                        .collect(java.util.stream.Collectors.joining("\n"));
                for (String stmt : sql.split(";")) {
                    String s = stmt.trim();
                    if (!s.isBlank()) st.execute(s);
                }
            }
        }

        AtomicInteger sqlSelectCount = new AtomicInteger();
        DataSource countingDs = wrapCountingDataSource(rawDs, sqlSelectCount);
        AtomicLong nowMs = new AtomicLong(1_000_000L);
        Clock mutableClock = new Clock() {
            @Override public ZoneId getZone() { return ZoneId.of("UTC"); }
            @Override public Clock withZone(ZoneId zone) { return this; }
            @Override public Instant instant() { return Instant.ofEpochMilli(nowMs.get()); }
        };

        DataSourceTransactionManager txManager = new DataSourceTransactionManager(countingDs);
        try (JdbcJobService jobService = new JdbcJobService(
                countingDs, new ObjectMapper(), mutableClock, txManager, Set.of("legacy"), Set.of())) {
            AtomicInteger executed = new AtomicInteger();
            jobService.registerHandler("legacy", payload -> {
                executed.incrementAndGet();
                return "{\"ok\":true}";
            });

            // Simulate 40 ticks at 250ms intervals (10s total idle)
            for (int i = 0; i < 40; i++) {
                jobService.runPendingOnce();
                nowMs.addAndGet(250L);
            }
            int idleQueries = sqlSelectCount.get();
            assertTrue(idleQueries <= 7, "Adaptive backoff must reduce 40 empty polls across 10s from 40 queries to <= 7 (observed=" + idleQueries + ")");
            System.out.println("BENCHMARK_JDBC_IDLE_10S_QUERIES=" + idleQueries + " (vs baseline=40)");

            // Immediate wake-up on new enqueue even during 4s backoff window
            jobService.enqueue("legacy", "{\"ping\":1}", Map.of(), null);
            jobService.runPendingOnce();
            assertEquals(1, executed.get(), "New job must wake idle poller immediately without waiting out backoff");

            // SOL 5 F09: concurrent enqueue AFTER empty SELECT returns and BEFORE worker enters finally must NEVER lose its wakeup
            var latchAfterSelect = new java.util.concurrent.CountDownLatch(1);
            var latchWake = new java.util.concurrent.CountDownLatch(1);
            var blockedOnce = new java.util.concurrent.atomic.AtomicBoolean(false);
            DataSource slowDs = (DataSource) Proxy.newProxyInstance(
                    DataSource.class.getClassLoader(),
                    new Class<?>[]{DataSource.class},
                    (p, m, a) -> {
                        Object result = countingDs.getClass().getMethod(m.getName(), m.getParameterTypes()).invoke(countingDs, a);
                        if ("getConnection".equals(m.getName()) && result instanceof Connection rawConn) {
                            return wrapPostEmptySelectConnection(rawConn, blockedOnce, latchAfterSelect, latchWake);
                        }
                        return result;
                    });
            var slowTxMgr = new DataSourceTransactionManager(slowDs);
            try (JdbcJobService raceService = new JdbcJobService(
                    slowDs, new ObjectMapper(), mutableClock, slowTxMgr,
                    Set.of("legacy"), Set.of())) {
                AtomicInteger raceExecuted = new AtomicInteger();
                raceService.registerHandler("legacy", payload -> {
                    raceExecuted.incrementAndGet();
                    return "{\"race\":true}";
                });
                var worker = java.util.concurrent.Executors.newSingleThreadExecutor();
                var fut = worker.submit(raceService::runPendingOnce);
                assertTrue(latchAfterSelect.await(2, java.util.concurrent.TimeUnit.SECONDS));
                // Concurrently enqueue and commit AFTER empty SELECT finished but BEFORE worker enters finally!
                raceService.enqueue("legacy", "{\"race\":1}", Map.of(), null);
                latchWake.countDown();
                fut.get(3, java.util.concurrent.TimeUnit.SECONDS);
                worker.shutdownNow();
                // Subsequent poll MUST NOT be suppressed by stale empty-poll backoff
                raceService.runPendingOnce();
                assertEquals(1, raceExecuted.get(), "Concurrent enqueue after empty SELECT must execute immediately without backoff");

                // SOL 5 F09 commit boundary: outer Spring transaction suppresses pre-commit wake, then wakes afterCommit
                raceService.runPendingOnce(); // empty -> enters 250ms backoff window
                long preCommitAllowed = ((Number) ReflectionTestUtils.getField(raceService, "nextPollAllowedAtMs")).longValue();
                assertTrue(preCommitAllowed > mutableClock.millis(), "Idle poll must establish backoff before TX enqueue");
                new org.springframework.transaction.support.TransactionTemplate(slowTxMgr).executeWithoutResult(tx -> {
                    raceService.enqueue("legacy", "{\"tx\":1}", Map.of(), null);
                    long duringTxAllowed = ((Number) ReflectionTestUtils.getField(raceService, "nextPollAllowedAtMs")).longValue();
                    assertEquals(preCommitAllowed, duringTxAllowed, "Backoff must remain suppressed until transaction commits");
                });
                long afterCommitAllowed = ((Number) ReflectionTestUtils.getField(raceService, "nextPollAllowedAtMs")).longValue();
                assertEquals(0L, afterCommitAllowed, "Transaction commit must wake idle poller immediately");
                raceService.runPendingOnce();
                assertEquals(2, raceExecuted.get(), "Post-commit job must execute immediately");
            }
        }
    }

    @Test
    void isolatedAutoLearnPreemptsWhenUserPresentWithoutTouchingProductionDefaults() {
        MockEnvironment isolatedEnabled = new MockEnvironment()
                .withProperty("uaw.autolearn.enabled", "true")
                .withProperty("uaw.autolearn.idle-trigger.enabled", "true");
        UawAutolearnProperties props = new UawAutolearnProperties();
        props.getIdleTrigger().setEnabled(true);
        UserAbsenceGate absenceGate = mock(UserAbsenceGate.class);
        UawOrchestrationGate orchGate = mock(UawOrchestrationGate.class);
        UawAutolearnService autolearnSvc = mock(UawAutolearnService.class);
        AutolearnRagRetrainOrchestrator retrain = mock(AutolearnRagRetrainOrchestrator.class);
        AutoLearnBudgetManager budget = mock(AutoLearnBudgetManager.class);
        UawAutolearnQualityTracker tracker = mock(UawAutolearnQualityTracker.class);

        when(orchGate.decide(anyString(), anyDouble(), any(), any()))
                .thenReturn(new UawOrchestrationGate.Decision(false, "user_present", 0.12));

        UawAutolearnOrchestrator orchestrator = new UawAutolearnOrchestrator(
                isolatedEnabled, props, absenceGate, orchGate, autolearnSvc, retrain, budget, tracker);

        orchestrator.tick();
        assertEquals("user_present", TraceStore.get("uaw.idle.skip.reason"));
        verifyNoInteractions(autolearnSvc, retrain, budget);
    }

    private static DataSource wrapCountingDataSource(DataSource delegate, AtomicInteger selectCounter) {
        return (DataSource) Proxy.newProxyInstance(
                DataSource.class.getClassLoader(),
                new Class<?>[]{DataSource.class},
                (proxy, method, args) -> {
                    Object res = method.invoke(delegate, args);
                    if ("getConnection".equals(method.getName()) && res instanceof Connection conn) {
                        return Proxy.newProxyInstance(
                                Connection.class.getClassLoader(),
                                new Class<?>[]{Connection.class},
                                (cp, cm, ca) -> {
                                    Object cr = cm.invoke(conn, ca);
                                    if ("prepareStatement".equals(cm.getName()) && cr instanceof PreparedStatement ps
                                            && ca != null && ca.length > 0
                                            && String.valueOf(ca[0]).contains("SELECT task_id,payload FROM awx_jobs")) {
                                        selectCounter.incrementAndGet();
                                    }
                                    return cr;
                                });
                    }
                    return res;
                });
    }

    private static Connection wrapPostEmptySelectConnection(
            Connection delegate,
            java.util.concurrent.atomic.AtomicBoolean blockedOnce,
            java.util.concurrent.CountDownLatch latchAfterSelect,
            java.util.concurrent.CountDownLatch latchWake) {
        return (Connection) Proxy.newProxyInstance(
                Connection.class.getClassLoader(),
                new Class<?>[]{Connection.class},
                (cp, cm, ca) -> {
                    Object cr = cm.invoke(delegate, ca);
                    if ("prepareStatement".equals(cm.getName()) && cr instanceof PreparedStatement ps
                            && ca != null && ca.length > 0
                            && String.valueOf(ca[0]).contains("SELECT task_id,payload FROM awx_jobs")) {
                        return Proxy.newProxyInstance(
                                PreparedStatement.class.getClassLoader(),
                                new Class<?>[]{PreparedStatement.class},
                                (pp, pm, pa) -> {
                                    Object pr = pm.invoke(ps, pa);
                                    if ("close".equals(pm.getName()) && blockedOnce.compareAndSet(false, true)) {
                                        latchAfterSelect.countDown();
                                        latchWake.await(2, java.util.concurrent.TimeUnit.SECONDS);
                                    }
                                    return pr;
                                });
                    }
                    return cr;
                });
    }
}
