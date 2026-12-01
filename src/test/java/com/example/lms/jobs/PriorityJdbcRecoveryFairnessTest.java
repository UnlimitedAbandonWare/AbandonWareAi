package com.example.lms.jobs;

import com.example.lms.domain.Administrator;
import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Clock;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CancellationException;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.FileSystemResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import org.springframework.orm.jpa.JpaTransactionManager;
import org.springframework.orm.jpa.LocalContainerEntityManagerFactoryBean;
import org.springframework.orm.jpa.persistenceunit.PersistenceManagedTypes;
import org.springframework.orm.jpa.vendor.HibernateJpaVendorAdapter;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;
import static org.junit.jupiter.api.Assertions.*;

/**
 * Prepared real JdbcJobService/H2/JPA transaction tests. No provider, scheduler,
 * production database, framework substitute, or copied production method.
 * Synthetic effect/receipt tables isolate the worker's local transaction contract;
 * the unchanged domain T0/T3/receipt tests remain separate required regressions.
 * NOT EXECUTED until WP04 authorizes the exact existing dependency paths.
 */
class PriorityJdbcRecoveryFairnessTest {
    private static final String TYPE = JobService.UNDERSTANDING_TYPE;
    private static final String OWNER = "a".repeat(64);
    private static final String EFFECT = "e".repeat(64);
    private static final String PREPARED = "한🙂"; // Three UTF-16 units, seven UTF-8 bytes.

    @Test void ordinaryAndCallbacksAdvanceUnderSixtyFourPollsOfDerivedLoad() {
        try (Fixture f = new Fixture()) {
            var ordinary = new AtomicInteger();
            var callbacks = new AtomicInteger();
            f.jobs.registerHandler("task_ask", new JobService.JobHandler() {
                public String execute(String payload) { ordinary.incrementAndGet(); return "{}"; }
                public boolean needsCompletion(String payload) { return true; }
                public boolean completed(String id, String payload, String body) {
                    callbacks.incrementAndGet(); return true;
                }
            });
            for (int i=0; i<64; i++) { f.ordinary(); f.jobs.runPendingOnce(); }
            f.sql.update("UPDATE awx_jobs SET callback_state='PENDING',callback_attempts=0,callback_next=0,callback_token=NULL,callback_until=NULL WHERE job_type='task_ask' AND state='SUCCEEDED'");
            ordinary.set(0); callbacks.set(0);
            var derived = new AtomicInteger();
            f.jobs.registerDerivedHandler(TYPE, new JobService.DerivedJobHandler() {
                public String compute(String payload) { return PREPARED; }
                public void commit(JobService.DerivedClaim claim, String payload, String prepared) {
                    assertTrue(TransactionSynchronizationManager.isActualTransactionActive());
                    f.jobs.requireDerivedLease(TYPE, claim);
                    derived.incrementAndGet(); f.jobs.completeDerived(TYPE, claim);
                }
            });
            for (int i=0; i<64; i++) { f.ordinary(); f.derived("mixed-"+i); }
            // The priming polls above total 64, so the first mixed poll is derived-first.
            f.jobs.runPendingOnce(); f.jobs.runPendingOnce();
            assertEquals(1, ordinary.get(), "ordinary work must advance within two successful polls");
            assertEquals(1, derived.get()); assertEquals(2, callbacks.get());
            for (int i=2; i<64; i++) {
                int before = ordinary.get()+derived.get();
                f.jobs.runPendingOnce();
                assertEquals(before+1, ordinary.get()+derived.get(), "one completed job per nonempty poll");
                assertEquals(i+1, callbacks.get(), "callback opportunity must precede either selected class");
            }
            assertEquals(32, ordinary.get()); assertEquals(32, derived.get()); assertEquals(64, callbacks.get());
            assertEquals(96,f.sql.queryForObject("SELECT COUNT(*) FROM awx_jobs WHERE job_type='task_ask' AND state='SUCCEEDED'",Integer.class));
            assertEquals(32,f.sql.queryForObject("SELECT COUNT(*) FROM awx_jobs WHERE job_type=? AND state='SUCCEEDED'",Integer.class,TYPE));
        }
    }

    @Test void fixedCommitRetryCallsHookOutsideSqlWithoutRecomputing() {
        try (Fixture f = new Fixture()) {
            var probe = new Probe(f); probe.failHookOnce = true;
            f.jobs.registerDerivedHandler(TYPE, probe);
            String id = f.derived("hook-retry");
            f.jobs.runPendingOnce();
            assertEquals("OUTCOME_UNKNOWN", f.state(id));
            assertEquals("COMMIT", f.sql.queryForObject("SELECT phase FROM awx_jobs WHERE task_id=?", String.class, id));
            assertEquals(0, f.effects()); assertEquals(0, f.receipts());
            assertEquals(1, probe.computes.get()); assertEquals(1, probe.hooks.get()); assertEquals(0, probe.commits.get());
            f.retry(id); f.jobs.runPendingOnce();
            assertEquals("SUCCEEDED", f.state(id));
            assertEquals(1, probe.computes.get(), "fixed checkpoint retry must not replay compute");
            assertEquals(2, probe.hooks.get()); assertEquals(1, probe.commits.get());
            assertEquals(1, f.effects()); assertEquals(1, f.receipts());
        }
    }

    @Test void flaglessCancellationFromHookHasNoT3EffectInThatAttempt() {
        try (Fixture f = new Fixture()) {
            assertFalse(Thread.currentThread().isInterrupted());
            var probe = new Probe(f); probe.cancelHook = true;
            f.jobs.registerDerivedHandler(TYPE, probe);
            String id = f.derived("hook-cancellation"); f.jobs.runPendingOnce();
            assertEquals(1, probe.computes.get()); assertEquals(1, probe.hooks.get());
            assertEquals(0, probe.commits.get()); assertEquals(0, f.effects()); assertEquals(0, f.receipts());
            assertNotEquals("SUCCEEDED", f.state(id));
            assertFalse(Thread.currentThread().isInterrupted(), "flagless CancellationException does not invent an interrupt flag");
        }
    }

    @Test void malformedFixedCheckpointNeverReachesHookOrCommitOnRetry() {
        for (String corruption : new String[]{"missing", "wrong-task", "wrong-ref", "wrong-hash", "utf8-bytes"}) {
            try (Fixture f = new Fixture()) {
                var probe = new Probe(f); probe.failHookOnce = true;
                f.jobs.registerDerivedHandler(TYPE, probe);
                String id = f.derived("corrupt-"+corruption); f.jobs.runPendingOnce();
                assertEquals("OUTCOME_UNKNOWN", f.state(id), corruption);
                switch (corruption) {
                    case "missing" -> f.sql.update("DELETE FROM awx_job_results WHERE task_id=?", id);
                    case "wrong-task" -> f.sql.update("UPDATE awx_job_results SET task_id=? WHERE task_id=?", UUID.randomUUID().toString(), id);
                    case "wrong-ref" -> f.sql.update("UPDATE awx_jobs SET result_ref=? WHERE task_id=?", UUID.randomUUID().toString(), id);
                    case "wrong-hash" -> f.sql.update("UPDATE awx_job_results SET body_sha256=? WHERE task_id=?", "0".repeat(64), id);
                    case "utf8-bytes" -> f.sql.update("UPDATE awx_job_results SET body_bytes=3 WHERE task_id=?", id);
                    default -> throw new AssertionError(corruption);
                }
                f.retry(id); f.jobs.runPendingOnce();
                assertEquals("FAILED", f.state(id), corruption);
                assertEquals(1, probe.computes.get(), corruption);
                assertEquals(1, probe.hooks.get(), "invalid persisted checkpoint must be rejected before another projection: "+corruption);
                assertEquals(0, probe.commits.get(), corruption);
                assertEquals(0, f.effects(), corruption); assertEquals(0, f.receipts(), corruption);
            }
        }
    }

    @Test void failureAfterLocalEffectReceiptAndCompletionRollsBackAllThree() {
        try (Fixture f = new Fixture()) {
            var probe = new Probe(f); probe.failCommitOnce = true;
            f.jobs.registerDerivedHandler(TYPE, probe);
            String id = f.derived("t3-rollback"); f.jobs.runPendingOnce();
            assertEquals("OUTCOME_UNKNOWN", f.state(id));
            assertEquals(0, f.effects(), "local effect must roll back with receipt and completion");
            assertEquals(0, f.receipts());
            f.retry(id); f.jobs.runPendingOnce();
            assertEquals("SUCCEEDED", f.state(id));
            assertEquals(1, f.effects()); assertEquals(1, f.receipts());
            assertEquals(1, probe.computes.get()); assertEquals(2, probe.hooks.get()); assertEquals(2, probe.commits.get());
        }
    }

    @Test void persistedReceiptRecoveryAfterJobTtlSkipsComputeHookAndCommit() {
        try (Fixture f = new Fixture()) {
            var probe = new Probe(f);
            f.jobs.registerDerivedHandler(TYPE, probe);
            String first = f.derived("receipt-first"); f.jobs.runPendingOnce();
            assertEquals("SUCCEEDED", f.state(first));
            assertEquals(1, f.effects()); assertEquals(1, f.receipts());
            f.sql.update("UPDATE awx_jobs SET expires_at=0 WHERE task_id=?", first);
            f.jobs.maintenance();
            assertEquals(0, f.sql.queryForObject("SELECT COUNT(*) FROM awx_jobs WHERE task_id=?", Integer.class, first));
            String replay = f.derived("receipt-replay"); f.jobs.runPendingOnce();
            assertEquals("SUCCEEDED", f.state(replay));
            assertEquals(1, probe.computes.get()); assertEquals(1, probe.hooks.get()); assertEquals(1, probe.commits.get());
            assertEquals(1, f.effects()); assertEquals(1, f.receipts());
        }
    }

    @Test void derivedOnlyRetainsOneCompletionPerPoll() {
        try (Fixture f = new Fixture()) {
            var completed = new AtomicInteger();
            f.jobs.registerDerivedHandler(TYPE, new JobService.DerivedJobHandler() {
                public String compute(String payload) { return PREPARED; }
                public void commit(JobService.DerivedClaim claim, String payload, String prepared) {
                    f.jobs.requireDerivedLease(TYPE, claim); f.jobs.completeDerived(TYPE, claim); completed.incrementAndGet();
                }
            });
            for (int i=0; i<12; i++) f.derived("only-"+i);
            for (int i=0; i<12; i++) { f.jobs.runPendingOnce(); assertEquals(i+1, completed.get()); }
            assertEquals(12,f.sql.queryForObject("SELECT COUNT(*) FROM awx_jobs WHERE job_type=? AND state='SUCCEEDED'",Integer.class,TYPE));
        }
    }

    private static final class Probe implements JobService.DerivedJobHandler {
        final Fixture f;
        final AtomicInteger computes = new AtomicInteger(), hooks = new AtomicInteger(), commits = new AtomicInteger();
        boolean failHookOnce, cancelHook, failCommitOnce;
        Probe(Fixture f) { this.f=f; }
        public boolean recover(JobService.DerivedClaim claim, String payload) {
            assertTrue(TransactionSynchronizationManager.isActualTransactionActive());
            f.jobs.requireDerivedLease(TYPE, claim);
            if (f.receipts()==0) return false;
            f.jobs.completeDerived(TYPE, claim); return true;
        }
        public String compute(String payload) {
            assertFalse(TransactionSynchronizationManager.isActualTransactionActive());
            computes.incrementAndGet(); return PREPARED;
        }
        public void beforeCommit(JobService.DerivedClaim claim, String payload, String prepared) {
            assertFalse(TransactionSynchronizationManager.isActualTransactionActive(), "hook must observe no ambient SQL transaction");
            assertEquals(PREPARED, prepared);
            int n=hooks.incrementAndGet();
            if (cancelHook) throw new CancellationException("synthetic_flagless_cancel");
            if (failHookOnce && n==1) throw new IllegalStateException("synthetic_projection_failure");
        }
        public void commit(JobService.DerivedClaim claim, String payload, String prepared) {
            assertTrue(TransactionSynchronizationManager.isActualTransactionActive());
            assertEquals(PREPARED, prepared);
            int n=commits.incrementAndGet(); f.jobs.requireDerivedLease(TYPE, claim);
            f.sql.update("INSERT INTO priority_test_effect(effect_key) VALUES(?)", EFFECT);
            f.sql.update("INSERT INTO priority_test_receipt(effect_key) VALUES(?)", EFFECT);
            f.jobs.completeDerived(TYPE, claim);
            if (failCommitOnce && n==1) throw new IllegalStateException("synthetic_after_local_effect_receipt_completion");
        }
    }

    private static final class Fixture implements AutoCloseable {
        final DriverManagerDataSource ds;
        final LocalContainerEntityManagerFactoryBean factory;
        final JpaTransactionManager tm;
        final TransactionTemplate tx;
        final JdbcTemplate sql;
        final JdbcJobService jobs;
        Fixture() {
            ds=new DriverManagerDataSource("jdbc:h2:mem:priority_resume_"+UUID.randomUUID()+";MODE=MariaDB;DB_CLOSE_DELAY=-1", "sa", "");
            factory=new LocalContainerEntityManagerFactoryBean(); factory.setDataSource(ds);
            factory.setJpaVendorAdapter(new HibernateJpaVendorAdapter());
            factory.setManagedTypes(PersistenceManagedTypes.of(ChatSession.class.getName(),ChatMessage.class.getName(),Administrator.class.getName()));
            factory.setJpaPropertyMap(Map.of("hibernate.hbm2ddl.auto","create-drop","hibernate.show_sql","false"));
            factory.afterPropertiesSet();
            tm=new JpaTransactionManager(Objects.requireNonNull(factory.getObject()));
            assertSame(ds,tm.getDataSource(),"JPA/JDBC must participate in the exact same DataSource");
            tx=new TransactionTemplate(tm); sql=new JdbcTemplate(ds);
            new ResourceDatabasePopulator(
                new FileSystemResource("main/resources/db/migration/V20260912__durable_jobs.sql"),
                new FileSystemResource("main/resources/db/migration/V20260912_03__job_idempotency.sql"),
                new FileSystemResource("main/resources/db/migration/V20260929__f01_understanding_receipt.sql")).execute(ds);
            sql.execute("CREATE TABLE priority_test_effect(effect_key VARCHAR(64) PRIMARY KEY)");
            sql.execute("CREATE TABLE priority_test_receipt(effect_key VARCHAR(64) PRIMARY KEY)");
            jobs=new JdbcJobService(ds,new ObjectMapper(),Clock.systemUTC(),tm,Set.of(TYPE,"task_ask"),Set.of("task_ask"));
        }
        String derived(String key) {
            return tx.execute(status -> jobs.enqueueDerivedOnce(TYPE,Map.of("synthetic",true),
                new JobService.DerivedIdentity(OWNER,1,"run-"+key,EFFECT),key,"f".repeat(64)).taskId());
        }
        String ordinary() { return jobs.enqueue("task_ask",Map.of(),Map.of("ownerHash",OWNER),null); }
        void retry(String id) { sql.update("UPDATE awx_jobs SET next_attempt_at=0 WHERE task_id=?",id); }
        String state(String id) { return sql.queryForObject("SELECT state FROM awx_jobs WHERE task_id=?",String.class,id); }
        int effects() { return sql.queryForObject("SELECT COUNT(*) FROM priority_test_effect",Integer.class); }
        int receipts() { return sql.queryForObject("SELECT COUNT(*) FROM priority_test_receipt",Integer.class); }
        public void close() {
            try { jobs.close(); }
            finally { try { factory.destroy(); } finally { sql.execute("SHUTDOWN"); } }
        }
    }
}
