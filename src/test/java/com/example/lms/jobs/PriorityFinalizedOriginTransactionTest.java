package com.example.lms.jobs;

import com.example.lms.domain.enums.MemoryMode;
import com.example.lms.guard.GuardProfile;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.MemoryReinforcementService;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.graph.GeneralGraphSourceAuthority;
import com.example.lms.service.understanding.DeferredUnderstandingTask;
import com.example.lms.service.understanding.UnderstandingCommitService;
import com.example.lms.service.understanding.UnderstandingReceiptRepository;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Clock;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.orm.jpa.JpaTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.when;

/**
 * Exercises the new FINALIZED_MEMORY T0 branch on the existing real JPA/H2
 * chat fixture, retaining its source authority, strict history and shared TM.
 * Existing source fixture/assertions are copied unchanged into this packet.
 * Memory/provider collaborators remain the existing fixture's boundary doubles;
 * no T3 memory-sink or distributed exactly-once claim is made by these T0 tests.
 * Prepared only: real symbol/typecheck and execution await WP04.
 */
class PriorityFinalizedOriginTransactionTest {
    @Test void finalizedT0PersistsPositiveAssistantAndOnePendingIntentTogether() throws Exception {
        try (Fixture f=new Fixture()) {
            assertTrue(f.stage());
            Long assistant=f.persist();
            assertNotNull(assistant); assertTrue(assistant>0);
            assertEquals(3,f.count("ChatMessage")); assertEquals(1,f.count("awx_jobs"));
            assertEquals(0,f.count("awx_understanding_receipts")); assertEquals(0,f.count("f01_reinforce_effect"));
            assertEquals("PENDING",f.sql.queryForObject("SELECT state FROM awx_jobs",String.class));
            assertEquals(JobService.FINALIZED_MEMORY_TYPE,f.sql.queryForObject("SELECT job_type FROM awx_jobs",String.class));
            var payload=new ObjectMapper().readValue(f.sql.queryForObject("SELECT payload FROM awx_jobs",String.class),
                    DeferredUnderstandingTask.FinalizedMemoryTask.class);
            assertEquals(assistant.longValue(),payload.assistantMessageId());
            assertEquals(f.run.clientToken(),payload.originalRunId());
            assertEquals("FINALIZED_MEMORY",payload.kind());
            assertEquals("synthetic answer",f.sql.queryForObject("SELECT content FROM ChatMessage WHERE id=?",String.class,assistant));
        }
    }
    @Test void finalizedIntentInsertFailureRollsBackTheStrictAssistant() {
        try (Fixture f=new Fixture()) {
            assertTrue(f.stage());
            f.sql.execute("ALTER TABLE awx_jobs ADD CONSTRAINT priority_no_finalized CHECK(job_type <> '"+JobService.FINALIZED_MEMORY_TYPE+"')");
            assertThrows(RuntimeException.class,f::persist);
            assertEquals(2,f.count("ChatMessage")); assertEquals(0,f.count("awx_jobs"));
            assertEquals(0,f.count("awx_understanding_receipts")); assertEquals(0,f.count("f01_reinforce_effect"));
        }
    }
    @Test void finalizedAssistantDatabaseFailureLeavesNoIntentOrEffect() {
        try (Fixture f=new Fixture()) {
            assertTrue(f.stage());
            Long existingMax=f.sql.queryForObject("SELECT MAX(id) FROM ChatMessage",Long.class);
            assertNotNull(existingMax);
            f.sql.execute("ALTER TABLE ChatMessage ADD CONSTRAINT priority_no_new_assistant CHECK(id <= "+existingMax+" OR role <> 'assistant')");
            assertThrows(RuntimeException.class,f::persist);
            assertEquals(2,f.count("ChatMessage")); assertEquals(0,f.count("awx_jobs"));
            assertEquals(0,f.count("awx_understanding_receipts")); assertEquals(0,f.count("f01_reinforce_effect"));
        }
    }
    @Test void cancellationAfterFinalizedPlanPreventsBothT0Rows() {
        try (Fixture f=new Fixture()) {
            assertTrue(f.stage());
            var plan=f.commits.prepareTranscript(f.run,"synthetic answer",false);
            assertTrue(f.registry.cancelExact(f.scope.sessionId(),f.run.clientToken()));
            assertFalse(f.run.tryBeginTranscriptCommit());
            assertFalse(f.run.runTerminalSideEffect(()->f.commits.persistOrigin(f.run,f.scope.sessionId(),"synthetic answer",plan)));
            assertEquals(2,f.count("ChatMessage")); assertEquals(0,f.count("awx_jobs"));
            assertEquals(0,f.count("f01_reinforce_effect"));
        }
    }
    private static final class Fixture implements AutoCloseable {
        final JdbcJobF01TransactionGateTest established=new JdbcJobF01TransactionGateTest();
        final AutoCloseable seed;
        final JdbcTemplate sql;
        final ChatRunRegistry registry;
        final ChatRunExecutionContext run;
        final GeneralGraphScope scope;
        final JdbcJobService jobs;
        final UnderstandingCommitService commits;
        Fixture() {
            established.database();
            Object original=ReflectionTestUtils.invokeMethod(established,"t0Fixture");
            assertNotNull(original); seed=(AutoCloseable)original;
            registry=ReflectionTestUtils.invokeMethod(original,"registry");
            run=ReflectionTestUtils.invokeMethod(original,"run");
            scope=ReflectionTestUtils.invokeMethod(original,"scope");
            UnderstandingCommitService originalCommits=ReflectionTestUtils.invokeMethod(original,"commits");
            assertNotNull(originalCommits);
            sql=(JdbcTemplate)ReflectionTestUtils.getField(established,"jdbc");
            var manager=(JpaTransactionManager)ReflectionTestUtils.getField(established,"manager");
            var memory=(MemoryReinforcementService)ReflectionTestUtils.getField(originalCommits,"memory");
            when(memory.finalizedMemoryEnabled()).thenReturn(true);
            jobs=new JdbcJobService(sql.getDataSource(),new ObjectMapper(),Clock.systemUTC(),manager,
                    Set.of(JobService.UNDERSTANDING_TYPE,JobService.FINALIZED_MEMORY_TYPE),Set.of());
            jobs.registerDerivedHandler(JobService.FINALIZED_MEMORY_TYPE,new JobService.DerivedJobHandler() {
                public String compute(String payload) { throw new AssertionError("T0 must not execute compute"); }
                public void commit(JobService.DerivedClaim claim,String payload,String prepared) { throw new AssertionError("T0 must not execute T3"); }
            });
            commits=new UnderstandingCommitService(jobs,
                (GeneralGraphSourceAuthority)ReflectionTestUtils.getField(originalCommits,"sources"),
                (ChatHistoryService)ReflectionTestUtils.getField(originalCommits,"history"),
                (UnderstandingReceiptRepository)ReflectionTestUtils.getField(originalCommits,"receipts"),
                memory,new ObjectMapper(),manager);
        }
        boolean stage() {
            return commits.stageFinalized(run,scope,"synthetic question","synthetic answer",GuardProfile.NORMAL,
                    MemoryMode.FULL,true,false,List.of(new DeferredUnderstandingTask.FinalizedWrite("memory.reinforce",.5,null)),null);
        }
        Long persist() {
            var plan=commits.prepareTranscript(run,"synthetic answer",false);
            assertNotNull(plan); assertTrue(run.markGenerationSucceeded()); assertTrue(run.tryBeginTranscriptCommit());
            var id=new AtomicReference<Long>();
            assertTrue(run.runTerminalSideEffect(()->id.set(commits.persistOrigin(run,scope.sessionId(),"synthetic answer",plan))));
            return id.get();
        }
        int count(String table) {
            if(!Set.of("ChatMessage","awx_jobs","awx_understanding_receipts","f01_reinforce_effect").contains(table))
                throw new AssertionError("unlisted synthetic fixture table");
            return sql.queryForObject("SELECT COUNT(*) FROM "+table,Integer.class);
        }
        public void close() {
            try { jobs.close(); }
            finally {
                try { seed.close(); }
                catch(Exception failure) { throw new IllegalStateException("synthetic_fixture_close",failure); }
                finally { established.close(); }
            }
        }
    }
}
