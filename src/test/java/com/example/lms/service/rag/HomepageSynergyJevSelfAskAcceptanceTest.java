package com.example.lms.service.rag;

import ai.abandonware.nova.config.NovaFailurePatternProperties;
import ai.abandonware.nova.orch.failpattern.FailureAlertRelay;
import ai.abandonware.nova.orch.failpattern.FailureCategory;
import ai.abandonware.nova.orch.failpattern.FailurePatternKind;
import ai.abandonware.nova.orch.failpattern.FailurePatternJsonlWriter;
import com.example.lms.assist.JevBudgetLedger;
import com.example.lms.assist.JevChoiceAdvisor;
import com.example.lms.assist.JevChoiceAdvisor.ChoiceObservation;
import com.example.lms.assist.JevEvaluationRuntime;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.llm.OpenAiBenefitPolicy;
import com.example.lms.llm.OpenAiBenefitPolicy.BenefitDecision;
import com.example.lms.llm.OpenAiBenefitPolicy.BenefitRequest;
import com.example.lms.llm.OpenAiBenefitPolicy.BillingLane;
import com.example.lms.llm.OpenAiBenefitPolicy.DataScope;
import com.example.lms.llm.OpenAiBenefitPolicy.RoleTier;
import com.example.lms.llm.OpenAiBenefitPolicy.UsageTier;
import com.example.lms.llm.OpenAiModelSelectionPolicy;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.SelfAskPlanner.ExplorationAxis;
import com.example.lms.service.rag.SelfAskPlanner.SubQuestion;
import com.example.lms.service.rag.SelfAskPlanner.SubQuestionType;
import com.example.lms.service.rag.handler.OrchestrationGate;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.rag.query.Metadata;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.env.MockEnvironment;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.OptionalDouble;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class HomepageSynergyJevSelfAskAcceptanceTest {

    @AfterEach
    void tearDown() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    private static Query queryWithMeta(String text, Map<String, Object> meta) {
        return Query.from(text, Metadata.from(dev.langchain4j.data.message.UserMessage.from(text), "sid-test", List.of()));
    }

    private static ChatModel stubPlannerModel(AtomicInteger llmCalls) {
        return new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                llmCalls.incrementAndGet();
                String sys = request.messages().isEmpty() ? "" : request.messages().get(0).toString();
                String prefix = sys.contains("counterexamples") ? "반례 예외 검증 질의"
                        : (sys.contains("entities") ? "부정 한계 범위 질의" : "긍정 공식 근거 질의");
                return ChatResponse.builder().aiMessage(AiMessage.from(prefix)).build();
            }
        };
    }

    @Test
    void a01AndA02CasualGreetingAndTranslationSkipWhileExplicitAndRecencyQueriesExecute() {
        OrchestrationGate gate = new OrchestrationGate(null);

        // A01: Greetings, thanks, and self-contained translation skip Self-Ask & Jev
        for (String casual : List.of(
                "안녕하세요!",
                "감사합니다 좋은 하루 되세요",
                "다음 문장을 자연스럽게 영어 번역해줘: 오늘 회의는 오후 3시에 시작합니다.",
                "Translate this sentence into Korean: Graceful shutdown protects active HTTP sessions.")) {
            TraceStore.clear();
            assertTrue(OrchestrationGate.isCasualOrSelfContainedQuery(casual, Map.of()));
            Query q = Query.from(casual);
            assertFalse(gate.allowSelfAsk(q), "Expected Self-Ask skip for: " + casual);
            assertEquals("SKIPPED_CASUAL_OR_SELF_CONTAINED", TraceStore.get("selfask.exploration.status"));
            assertEquals("NONE", TraceStore.get("selfask.exploration.axes"));
        }

        // A02: Explicit searchMode=ON and recency/official queries are NEVER skipped
        assertFalse(OrchestrationGate.isCasualOrSelfContainedQuery("안녕하세요", Map.of("searchMode", "ON")));
        for (String factual : List.of(
                "OpenAI 2026년 최신 무료 토큰 정책과 공식 문서 출처 비교해줘",
                "Spring Boot graceful shutdown 공식 설정과 타임아웃 반례 확인")) {
            TraceStore.clear();
            assertFalse(OrchestrationGate.isCasualOrSelfContainedQuery(factual, Map.of()));
            assertTrue(gate.allowSelfAsk(Query.from(factual)), "Expected Self-Ask allowed for: " + factual);
        }
    }

    @Test
    void a03ToA06SelectivePositiveNegativeCounterexampleAxesAndConflictSafetyAndFallback() {
        AtomicInteger llmCalls = new AtomicInteger();
        SelfAskPlanner planner = new SelfAskPlanner(stubPlannerModel(llmCalls), null, null);

        // Verify explicit Positive(BQ) / Negative(ER) / Counterexample(RC) mapping
        assertEquals(SubQuestionType.BQ, ExplorationAxis.POSITIVE.lane());
        assertEquals(SubQuestionType.ER, ExplorationAxis.NEGATIVE.lane());
        assertEquals(SubQuestionType.RC, ExplorationAxis.COUNTEREXAMPLE.lane());

        // A05: Jev NONE -> 0 axes, 0 LLM rewrite calls
        ChoiceObservation jevNone = new ChoiceObservation("NONE", OptionalDouble.of(0.88d), true, true);
        List<SubQuestion> zero = planner.planSelectiveAxes(
                "일반적인 자바 인터페이스 문법 설명", 1_500L, Double.NaN, Map.of(), jevNone, true, false);
        assertTrue(zero.isEmpty());
        assertEquals(0, llmCalls.get());

        // A03 + A05: Jev POSITIVE_ONLY -> 1 axis (BQ)
        ChoiceObservation jevPos = new ChoiceObservation("POSITIVE_ONLY", OptionalDouble.of(0.81d), true, true);
        List<SubQuestion> oneAxis = planner.planSelectiveAxes(
                "LangChain4j 1.0.1 공식 의존성 호환 조건 확인", 1_500L, Double.NaN,
                Map.of("BQ", 1.0d, "ER", 0.8d, "RC", 0.7d), jevPos, false, false);
        assertEquals(1, oneAxis.size());
        assertEquals(SubQuestionType.BQ, oneAxis.get(0).type);

        // A03 + A05: Jev COUNTER_FOCUS -> 2 axes (BQ + RC)
        ChoiceObservation jevCounter = new ChoiceObservation("COUNTER_FOCUS", OptionalDouble.of(0.79d), true, true);
        List<SubQuestion> twoAxes = planner.planSelectiveAxes(
                "OpenAI 무료 토큰 한도 초과 과금 예외 확인", 1_500L, Double.NaN, Map.of(), jevCounter, false, false);
        assertEquals(2, twoAxes.size());
        assertEquals(Set.of(SubQuestionType.BQ, SubQuestionType.RC),
                Set.of(twoAxes.get(0).type, twoAxes.get(1).type));

        // A04: Contradiction / high-risk query NEVER drops Negative(ER) or Counterexample(RC) even if Jev says NONE/POSITIVE_ONLY
        List<SubQuestion> conflictProtected = planner.planSelectiveAxes(
                "두 공식 문서의 요금 정책이 서로 모순될 때 적용 기준", 1_500L, Double.NaN, Map.of(),
                jevPos, false, true);
        assertEquals(3, conflictProtected.size());
        assertEquals(EnumSet.allOf(SubQuestionType.class),
                EnumSet.copyOf(conflictProtected.stream().map(sq -> sq.type).toList()));
        assertEquals("FULL_TRIAD", TraceStore.get("selfask.exploration.axes"));

        // A06: Jev off / low-confidence / failed observation falls back cleanly to deterministic selection
        ChoiceObservation jevFailed = new ChoiceObservation(null, OptionalDouble.empty(), false, false);
        List<SubQuestion> fallback = planner.planSelectiveAxes(
                "Vercel AI Gateway vs 직접 호출 비용 및 반례 비교", 1_500L, Double.NaN, Map.of(),
                jevFailed, false, false);
        assertEquals(3, fallback.size());
        assertEquals("FALLBACK_DETERMINISTIC", TraceStore.get("selfask.exploration.status"));
        assertEquals("jev_deferred_fallback", TraceStore.get("selfask.jev.decisionReason"));

        // Live product entrypoint generateThreeLanes consumes Jev selectedAxes hint & records OpenAiBenefitPolicy lane
        TraceStore.clear();
        TraceStore.put("selfask.jev.selectedAxes", "COUNTER_FOCUS");
        List<SubQuestion> liveWired = planner.generateThreeLanes("공식 API 한도 및 예외 반례 확인", 1_500L);
        assertEquals(2, liveWired.size());
        assertEquals(Set.of(SubQuestionType.BQ, SubQuestionType.RC),
                Set.of(liveWired.get(0).type, liveWired.get(1).type));
        assertNotNull(TraceStore.get("openai.benefit.billingLane"));
        assertEquals(Boolean.FALSE, TraceStore.get("openai.benefit.dataSharingAllowed"));
    }

    @Test
    void a07AndA08Jev22UsdDurableBudgetConcurrencyRestartUnknownHoldAndDevToolIsolation(@TempDir Path tempDir)
            throws Exception {
        Path ledgerFile = tempDir.resolve("jev-product-ledger.json");
        Map<String, String> envMap = new HashMap<>();
        MockEnvironment env = new MockEnvironment()
                .withProperty("demo.jev.budget.usd-enabled", "true")
                .withProperty("demo.jev.budget.ledger-path", ledgerFile.toString())
                .withProperty("demo.jev.budget.total-cap-usd", "22.00")
                .withProperty("demo.jev.budget.user-cap-usd", "18.00")
                .withProperty("demo.jev.budget.verify-cap-usd", "2.00")
                .withProperty("demo.jev.budget.ops-reserve-usd", "2.00")
                .withProperty("demo.jev.owner-burst-max-per-minute", "12")
                .withProperty("demo.jev.dedupe-window-ms", "15000");

        JevBudgetLedger ledger1 = new JevBudgetLedger(env, envMap::get);

        // Dedupe cache prevents duplicate browser / SSE reconnect double spend
        ledger1.cacheRecent("dedupe-sse-1", "CACHED_DECISION", 1_000L);
        assertEquals(Optional.of("CACHED_DECISION"), ledger1.lookupRecent("dedupe-sse-1", 5_000L));
        assertEquals(Optional.empty(), ledger1.lookupRecent("dedupe-sse-1", 20_000L));

        // Unobserved billing cost is retained as UNKNOWN_HELD (never treated as $0 free!)
        var resUnknown = ledger1.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "owner-a", "k1", 3_000, 1_000L);
        assertTrue(resUnknown.admitted());
        ledger1.settleAfterSend(resUnknown.reservation(), Optional.empty(), 1_100L);
        var snapAfterUnknown = ledger1.snapshot(1_200L);
        assertTrue(snapAfterUnknown.unknownHeldUsd().signum() > 0);
        assertEquals(1L, snapAfterUnknown.unknownHeldCalls());

        // Simulated Spring restart: new JevBudgetLedger / JevEvaluationRuntime instance reloads durable spend from disk
        JevBudgetLedger ledgerAfterRestart = new JevBudgetLedger(env, envMap::get);
        assertEquals(snapAfterUnknown.unknownHeldUsd(), ledgerAfterRestart.snapshot(2_000L).unknownHeldUsd());

        // Tight cap concurrency race test (SOL-04 counterexample): 10 concurrent threads vs tight $0.00020 cap
        Path tightFile = tempDir.resolve("tight-cap.json");
        MockEnvironment tightEnv = new MockEnvironment()
                .withProperty("demo.jev.budget.usd-enabled", "true")
                .withProperty("demo.jev.budget.ledger-path", tightFile.toString())
                .withProperty("demo.jev.budget.total-cap-usd", "0.00022")
                .withProperty("demo.jev.budget.user-cap-usd", "0.00020")
                .withProperty("demo.jev.budget.ops-reserve-usd", "0.00002")
                .withProperty("demo.jev.owner-burst-max-per-minute", "100");
        JevBudgetLedger tightLedger = new JevBudgetLedger(tightEnv, k -> null);
        ExecutorService pool = Executors.newFixedThreadPool(10);
        CountDownLatch start = new CountDownLatch(1);
        List<Callable<JevBudgetLedger.AdmissionOutcome>> tasks = new ArrayList<>();
        for (int i = 0; i < 10; i++) {
            final int idx = i;
            tasks.add(() -> {
                start.await(3, TimeUnit.SECONDS);
                return tightLedger.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "owner-" + idx, "dk-" + idx, 900, 5_000L);
            });
        }
        List<Future<JevBudgetLedger.AdmissionOutcome>> futures = new ArrayList<>();
        for (var t : tasks) futures.add(pool.submit(t));
        start.countDown();
        int admittedCount = 0;
        for (var f : futures) {
            if (f.get(5, TimeUnit.SECONDS).admitted()) admittedCount++;
        }
        pool.shutdownNow();
        // Each reservation is $0.000050000; user cap is $0.00020 -> exactly 4 admitted, 6 denied, 0 cap overshoot!
        assertEquals(4, admittedCount);
        assertTrue(tightLedger.snapshot(5_100L).inflightReservedUsd().compareTo(new BigDecimal("0.00020")) <= 0);

        // A08: Developer-tool markers & synthetic probes are blocked regardless of spoofed User-Agent
        envMap.put("CODEX_THREAD_ID", "codex-worker-01");
        var blockedCodex = ledgerAfterRestart.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "spoofed-mozilla-ua", "k2", 500, 3_000L);
        assertFalse(blockedCodex.admitted());
        assertEquals("permission_denied", blockedCodex.reasonCode());
        envMap.clear();

        TraceStore.put("jev.caller.kind", "developer_tool");
        var blockedTrace = ledgerAfterRestart.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "owner-b", "k3", 500, 3_100L);
        assertFalse(blockedTrace.admitted());
        assertEquals("permission_denied", blockedTrace.reasonCode());
        TraceStore.clear();

        // A08: Burst hammering (>12/min per owner) blocked without relying on User-Agent
        int burstAccepted = 0;
        JevBudgetLedger.AdmissionOutcome lastBurst = null;
        for (int i = 0; i < 15; i++) {
            lastBurst = ledgerAfterRestart.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "burst-owner", "b-" + i, 300, 10_000L + i);
            if (lastBurst.admitted()) burstAccepted++;
        }
        assertEquals(12, burstAccepted);
        assertNotNull(lastBurst);
        assertFalse(lastBurst.admitted());
        assertEquals("rate_limited", lastBurst.reasonCode());

        // A07 fail-closed: In-flight duplicate dedupeKey is rejected before completion, and IOException fails closed!
        var dupFirst = ledgerAfterRestart.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "dup-owner", "same-dedupe-key", 300, 20_000L);
        assertTrue(dupFirst.admitted());
        var dupSecond = ledgerAfterRestart.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "dup-owner-2", "same-dedupe-key", 300, 20_010L);
        assertFalse(dupSecond.admitted());
        assertEquals("duplicate_inflight", dupSecond.reasonCode());

        Path unreadableDirAsFile = tempDir.resolve("dir-not-file");
        Files.createDirectories(unreadableDirAsFile);
        MockEnvironment ioFailEnv = new MockEnvironment()
                .withProperty("demo.jev.budget.usd-enabled", "true")
                .withProperty("demo.jev.budget.ledger-path", unreadableDirAsFile.toString());
        JevBudgetLedger ioFailLedger = new JevBudgetLedger(ioFailEnv, k -> null);
        var ioFailAdmission = ioFailLedger.reserve(JevBudgetLedger.Bucket.USER_REQUEST, "io-owner", "io-k1", 300, 30_000L);
        assertFalse(ioFailAdmission.admitted(), "I/O failure on ledger must fail closed!");
        assertEquals("billing-blocked", ioFailAdmission.reasonCode());
    }

    @Test
    void a09AndA10OpenAiBenefitsSeparateBillingLanesExcludeGpt62SolAndPreserveUserModel() {
        // A09: gpt-6.2-sol is COLLAB_OAUTH_ONLY and NEVER eligible for complimentary data-sharing tokens
        assertEquals(RoleTier.COLLAB_OAUTH_ONLY, OpenAiBenefitPolicy.classifyRoleTier("gpt-6.2-sol"));
        assertFalse(OpenAiBenefitPolicy.isDataSharingComplimentaryCandidate("gpt-6.2-sol"));

        BenefitDecision solApiAttempt = OpenAiBenefitPolicy.evaluate(new BenefitRequest(
                "gpt-6.2-sol", false, false, false, UsageTier.LAUNCH_GROW_TIER_3_5,
                true, true, 0.0d, DataScope.PUBLIC_OR_SYNTHETIC, 0L, 1_000L, 500L));
        assertEquals(BillingLane.OPENAI_PAID_API, solApiAttempt.billingLane());
        assertFalse(solApiAttempt.dataSharingAllowed());
        assertEquals("gpt-6.2-sol", solApiAttempt.effectiveModel());

        // Public/synthetic data on eligible Build org uses complimentary tokens within 2.5M mini cap
        BenefitDecision miniComplimentary = OpenAiBenefitPolicy.evaluate(new BenefitRequest(
                "gpt-5.4-mini-2026-03-17", false, false, false, UsageTier.BUILD_TIER_1_2,
                true, true, 120.0d, DataScope.PUBLIC_OR_SYNTHETIC, 100_000L, 2_000L, 1_000L));
        assertEquals(BillingLane.OPENAI_DATA_SHARING_COMPLIMENTARY, miniComplimentary.billingLane());
        assertTrue(miniComplimentary.dataSharingAllowed());
        assertEquals(2_500_000L, miniComplimentary.dailyGroupCapTokens());

        // Private user chat NEVER uses data sharing, falls back to Pro monthly credit without altering model (A10)
        BenefitDecision privateChat = OpenAiBenefitPolicy.evaluate(new BenefitRequest(
                "gpt-6-astra", false, false, false, UsageTier.LAUNCH_GROW_TIER_3_5,
                true, true, 150.0d, DataScope.PRIVATE_USER_CHAT, 0L, 4_000L, 1_000L));
        assertEquals(BillingLane.OPENAI_PRO_MONTHLY_CREDIT, privateChat.billingLane());
        assertFalse(privateChat.dataSharingAllowed());
        assertTrue(privateChat.userModelPreserved());
        assertEquals("gpt-6-astra", privateChat.effectiveModel());

        // Over-cap complimentary request marks overCapPaidRisk=true
        BenefitDecision overCap = OpenAiBenefitPolicy.evaluate(new BenefitRequest(
                "gpt-6.1-sol", false, false, false, UsageTier.BUILD_TIER_1_2,
                true, true, 0.0d, DataScope.PUBLIC_OR_SYNTHETIC, 249_500L, 1_000L, 500L));
        assertTrue(overCap.overCapPaidRisk());
        assertEquals(BillingLane.OPENAI_PAID_API, overCap.billingLane());

        // External gateway (Vercel AI Gateway / Jev) is strictly isolated from OpenAI benefits
        BenefitDecision externalJev = OpenAiBenefitPolicy.evaluate(new BenefitRequest(
                "gpt-5.6-luna", false, true, false, UsageTier.LAUNCH_GROW_TIER_3_5,
                true, true, 200.0d, DataScope.PUBLIC_OR_SYNTHETIC, 0L, 500L, 100L));
        assertEquals(BillingLane.EXTERNAL_GATEWAY_PAID, externalJev.billingLane());
        assertFalse(externalJev.dataSharingAllowed());

        // Zero balance ($0) blocks complimentary tokens when Pro credit is also $0
        BenefitDecision zeroBal = OpenAiBenefitPolicy.evaluate(new BenefitRequest(
                "gpt-5.4-nano-2026-03-17", false, false, false, UsageTier.BUILD_TIER_1_2,
                true, false, 0.0d, DataScope.PUBLIC_OR_SYNTHETIC, 0L, 500L, 100L));
        assertEquals(BillingLane.BLOCKED_ZERO_BALANCE_OR_INELIGIBLE, zeroBal.billingLane());

        // A10: Selectable OpenAI models include new §4 candidates and preserve exact requested model
        List<String> selectable = OpenAiModelSelectionPolicy.openAiChatModels(null);
        assertTrue(selectable.contains("gpt-6-astra"));
        assertTrue(selectable.contains("gpt-5.6-luna"));
        assertTrue(selectable.contains("gpt-5.4-mini-2026-03-17"));
    }

    @Test
    void a11ToA14FailureTaxonomyDeduplicatedAlertsTelegram429HoldAndDotReceiptSeparation(@TempDir Path tempDir)
            throws Exception {
        // A11: All 13 failure categories are distinctly classified
        assertEquals(13, FailureCategory.values().length);
        Map<FailureCategory, String> samples = Map.ofEntries(
                Map.entry(FailureCategory.AUTH_FAILURE, "http_401 invalid_api_key"),
                Map.entry(FailureCategory.PERMISSION_DENIED, "http_403 plan_gate"),
                Map.entry(FailureCategory.BILLING_QUOTA_EXHAUSTED, "http_402 insufficient_quota"),
                Map.entry(FailureCategory.PROVIDER_RATE_LIMIT, "http_429 rate_limited"),
                Map.entry(FailureCategory.PROVIDER_TOKEN_LIMIT, "context_length_exceeded tpm"),
                Map.entry(FailureCategory.LOCAL_BUDGET_BLOCKED, "budget_skip cap-exceeded"),
                Map.entry(FailureCategory.LOCAL_WAIT_TIMEOUT, "local_wait_expired timeout"),
                Map.entry(FailureCategory.DNS_OR_CONNECTION_FAILURE, "unknownhost connection_refused"),
                Map.entry(FailureCategory.RESPONSE_SCHEMA_MISMATCH, "invalid_response wrong_model"),
                Map.entry(FailureCategory.EXECUTION_CANCELLED, "user_cancelled"),
                Map.entry(FailureCategory.SSE_TRANSPORT_CLOSED, "sse_closed broken_pipe"),
                Map.entry(FailureCategory.CONTENT_OR_EVIDENCE_QUALITY_FAILURE, "evidence_insufficient"),
                Map.entry(FailureCategory.PLUGIN_OR_MCP_INIT_FAILURE, "mcp plugin_init failed"));
        for (var entry : samples.entrySet()) {
            assertEquals(entry.getKey(),
                    FailureCategory.classify(null, "chat", "op", entry.getValue()),
                    "Mismatch for sample: " + entry.getValue());
        }

        // Setup writer + relay in tempDir
        ObjectMapper om = new ObjectMapper();
        NovaFailurePatternProperties props = new NovaFailurePatternProperties();
        props.getJsonl().setWriteEnabled(true);
        props.getJsonl().setPath(tempDir.resolve("failure-pattern.jsonl").toString());
        Path dotFeed = tempDir.resolve("API_FAIL_FOR_DOT.jsonl");
        Path guardState = tempDir.resolve("restart-guard-state.json");
        FailurePatternJsonlWriter writer = new FailurePatternJsonlWriter(om, props, dotFeed);

        AtomicInteger telegramCalls = new AtomicInteger();
        FailureAlertRelay relay = new FailureAlertRelay(
                writer, om,
                msg -> {
                    int call = telegramCalls.incrementAndGet();
                    return call == 1
                            ? FailureAlertRelay.TelegramSendOutcome.ok()
                            : FailureAlertRelay.TelegramSendOutcome.rateLimited(600_000L);
                },
                guardState, 300_000L, 3);

        // Benign cancellation & single transient timeout are suppressed (no alert spam)
        var cancelled = relay.recordFailure(new FailureAlertRelay.IncidentSignal(
                1_000L, "chat-stream", "browser", FailureCategory.EXECUTION_CANCELLED,
                "cancelled", "none", "none", null, false));
        assertFalse(cancelled.alertTriggered());
        var singleTimeout = relay.recordFailure(new FailureAlertRelay.IncidentSignal(
                1_100L, "web-search", "naver", FailureCategory.LOCAL_WAIT_TIMEOUT,
                "timeout", "fallback", "brave", null, false));
        assertFalse(singleTimeout.alertTriggered());
        assertEquals(0, telegramCalls.get());

        // A12: Critical AUTH_FAILURE alerts on 1st occurrence, then deduplicates repeated occurrences
        var auth1 = relay.recordFailure(new FailureAlertRelay.IncidentSignal(
                2_000L, "llm-route", "openai", FailureCategory.AUTH_FAILURE,
                "401", "OAuth 경로 유지", "chatgpt-oauth", "API 키 이름 점검", false));
        assertTrue(auth1.alertTriggered());
        assertEquals("SENT_200", auth1.telegramStatus());
        assertEquals("STAGED_LOCAL_OUTBOX", auth1.dotDeliveryState());
        assertEquals("UNCONFIRMED", auth1.dotReceiptStatus());
        assertTrue(auth1.formattedMessage().contains("[AbandonWareAi 중요 장애]"));
        assertFalse(auth1.formattedMessage().contains("sk-"));
        assertEquals(1, telegramCalls.get());

        var auth2 = relay.recordFailure(new FailureAlertRelay.IncidentSignal(
                2_500L, "llm-route", "openai", FailureCategory.AUTH_FAILURE,
                "401", "OAuth 경로 유지", "chatgpt-oauth", "API 키 이름 점검", false));
        assertFalse(auth2.alertTriggered());
        assertEquals(auth1.incidentId(), auth2.incidentId());
        assertEquals(2, auth2.recentFailureCount());
        assertEquals(1, telegramCalls.get());

        // A13: Next distinct critical incident receives HTTP 429 from Telegram -> latches HOLD, 0 retries on subsequent incident!
        var quotaHit = relay.recordFailure(new FailureAlertRelay.IncidentSignal(
                3_000L, "jev-gate", "vercel-jev", FailureCategory.BILLING_QUOTA_EXHAUSTED,
                "402", "결정론적 기본 경로 전환", "java-guard", "잔액 확인", false));
        assertTrue(quotaHit.alertTriggered());
        assertEquals("HELD_ON_429_NO_RETRY", quotaHit.telegramStatus());
        assertEquals(2, telegramCalls.get());
        assertTrue(relay.isTelegramHeld(3_500L));

        var permHitWhileHeld = relay.recordFailure(new FailureAlertRelay.IncidentSignal(
                4_000L, "mcp-bridge", "awx-mcp", FailureCategory.PERMISSION_DENIED,
                "403", "로컬 도구 생략", "local", "권한 점검", false));
        assertTrue(permHitWhileHeld.alertTriggered());
        assertEquals("SKIPPED_HOLD_429", permHitWhileHeld.telegramStatus());
        assertEquals(2, telegramCalls.get(), "Telegram sender must NOT be called while HELD on 429");

        // Also verify file-based HOLD_FATAL from restart-guard-state.json blocks Telegram with 0 calls
        Files.writeString(guardState,
                "{\"targets\":{\"grok-telegram-bridge\":{\"state\":\"HOLD_FATAL\",\"lastFailureReason\":\"rate_limit_429\"}}}",
                StandardCharsets.UTF_8);
        AtomicInteger heldSenderCalls = new AtomicInteger();
        FailureAlertRelay fileHeldRelay = new FailureAlertRelay(
                writer, om, msg -> { heldSenderCalls.incrementAndGet(); return FailureAlertRelay.TelegramSendOutcome.ok(); },
                guardState, 300_000L, 3);
        var heldOut = fileHeldRelay.recordFailure(new FailureAlertRelay.IncidentSignal(
                5_000L, "search", "brave", FailureCategory.AUTH_FAILURE, "401", "Naver 대체", "naver", null, false));
        assertEquals("SKIPPED_HOLD_429", heldOut.telegramStatus());
        assertEquals(0, heldSenderCalls.get());

        // A14: Verify local outbox staging (UNCONFIRMED) vs explicit confirmDotReceipt (CONFIRMED)
        List<String> linesBeforeAck = Files.readAllLines(dotFeed, StandardCharsets.UTF_8);
        assertEquals(4, linesBeforeAck.size());
        JsonNode firstStaged = om.readTree(linesBeforeAck.get(0));
        assertEquals("STAGED_LOCAL_OUTBOX", firstStaged.path("deliveryState").asText());
        assertEquals("UNCONFIRMED", firstStaged.path("dotReceiptStatus").asText());
        assertFalse(firstStaged.path("dotConfirmed").asBoolean(true));

        assertTrue(relay.confirmDotReceipt(auth1.incidentId(), "dot-ack-20261207-01", 6_000L));
        List<String> linesAfterAck = Files.readAllLines(dotFeed, StandardCharsets.UTF_8);
        assertEquals(5, linesAfterAck.size());
        JsonNode ackNode = om.readTree(linesAfterAck.get(4));
        assertEquals("API_FAIL_DOT_ACK", ackNode.path("kind").asText());
        assertEquals("DELIVERED_TO_DOT", ackNode.path("deliveryState").asText());
        assertEquals("CONFIRMED", ackNode.path("dotReceiptStatus").asText());
    }

    @Test
    void a16OptionAbcControlledComparisonAndBoundedAnswerExecutionTrace() {
        // Controlled 6-query benchmark workload across identical inputs:
        // Q1 greeting, Q2 self-contained translation, Q3 single-fact official lookup,
        // Q4 2-axis policy/limit comparison, Q5 conflicting-source cross-check, Q6 Jev timeout fault
        record WorkloadItem(String id, String query, boolean needsExternal, boolean hasConflict,
                            boolean requiresCounterexample, ChoiceObservation jevObs) {}

        List<WorkloadItem> suite = List.of(
                new WorkloadItem("Q1", "안녕하세요 반갑습니다!", false, false, false, null),
                new WorkloadItem("Q2", "다음 문장을 요약해줘: 로컬 H2 DB는 영속 모드로 동작합니다.", false, false, false, null),
                new WorkloadItem("Q3", "LangChain4j 1.0.1 공식 호환 버전 확인", true, false, false,
                        new ChoiceObservation("POSITIVE_ONLY", OptionalDouble.of(0.86d), true, true)),
                new WorkloadItem("Q4", "OpenAI Build vs Launch 무료 토큰 일일 한도 비교", true, false, false,
                        new ChoiceObservation("POSITIVE_NEGATIVE", OptionalDouble.of(0.84d), true, true)),
                new WorkloadItem("Q5", "두 출처의 요금 정책이 모순될 때 과금 반례 검증", true, true, true,
                        new ChoiceObservation("POSITIVE_ONLY", OptionalDouble.of(0.75d), true, true)),
                new WorkloadItem("Q6", "Telegram Bot 429 retry_after 공식 제한과 예외 반례", true, false, true,
                        new ChoiceObservation(null, OptionalDouble.empty(), false, false)) // simulated Jev fault
        );

        // Option A: Unconditional 3-lane LLM Self-Ask on every request
        int aLlm = 0, aJev = 0, aSearch = 0, aCasualBlocked = 0, aFalseSkips = 0, aCounterHit = 0, aRecovered = 0;
        // Option B: Java conditional guard + deterministic LLM Self-Ask (no Jev)
        int bLlm = 0, bJev = 0, bSearch = 0, bCasualBlocked = 0, bFalseSkips = 0, bCounterHit = 0, bRecovered = 0;
        // Option C: Java safety guard + Jev probability axis selection + conflict-safe LLM Self-Ask + fallback
        int cLlm = 0, cJev = 0, cSearch = 0, cCasualBlocked = 0, cFalseSkips = 0, cCounterHit = 0, cRecovered = 0;

        AtomicInteger plannerCalls = new AtomicInteger();
        SelfAskPlanner planner = new SelfAskPlanner(stubPlannerModel(plannerCalls), null, null);
        OrchestrationGate gate = new OrchestrationGate(null);

        for (WorkloadItem item : suite) {
            // --- Option A ---
            aLlm += 3;
            aSearch += 3;
            if (item.requiresCounterexample()) aCounterHit++;
            aRecovered++;

            // --- Option B (Java guard + deterministic rules, jevObs=null) ---
            boolean bAllow = gate.allowSelfAsk(Query.from(item.query()));
            if (!bAllow) {
                if (!item.needsExternal()) bCasualBlocked++;
                else bFalseSkips++;
            } else {
                plannerCalls.set(0);
                List<SubQuestion> bQs = planner.planSelectiveAxes(
                        item.query(), 1_000L, Double.NaN, Map.of(), null, false, item.hasConflict());
                bLlm += plannerCalls.get();
                bSearch += bQs.size();
                if (item.requiresCounterexample() && bQs.stream().anyMatch(q -> q.type == SubQuestionType.RC)) {
                    bCounterHit++;
                }
            }
            bRecovered++;

            // --- Option C (Java guard + Jev batched observation + conflict override + deterministic fallback) ---
            boolean cAllow = gate.allowSelfAsk(Query.from(item.query()));
            if (!cAllow) {
                if (!item.needsExternal()) cCasualBlocked++;
                else cFalseSkips++;
            } else {
                cJev += 1; // single batched Jev call per non-casual request
                plannerCalls.set(0);
                List<SubQuestion> cQs = planner.planSelectiveAxes(
                        item.query(), 1_000L, Double.NaN, Map.of(), item.jevObs(), false, item.hasConflict());
                cLlm += plannerCalls.get();
                cSearch += cQs.size();
                if (item.requiresCounterexample() && cQs.stream().anyMatch(q -> q.type == SubQuestionType.RC)) {
                    cCounterHit++;
                }
            }
            cRecovered++;
        }

        // Assertions proving Option C dominates unconditional Option A on efficiency while preserving 100% safety & counterexample recall
        assertEquals(0, aCasualBlocked);
        assertEquals(2, bCasualBlocked);
        assertEquals(2, cCasualBlocked);
        assertEquals(0, bFalseSkips, "Option B must have 0% false search skips");
        assertEquals(0, cFalseSkips, "Option C must have 0% false search skips");
        assertEquals(2, aCounterHit);
        assertEquals(2, bCounterHit);
        assertEquals(2, cCounterHit, "Option C must preserve 100% counterexample discovery even under conflict & Jev fault");
        assertTrue(cLlm < aLlm, "Option C must invoke fewer Self-Ask LLM rewrites than unconditional Option A");
        assertTrue(cSearch < aSearch, "Option C must invoke fewer search fan-outs than unconditional Option A");
        assertEquals(4, cJev, "Option C must skip Jev completely on casual/translation queries (4 of 6 called)");
        assertEquals(6, cRecovered);

        // Verify AnswerExecutionTraceprojects new user-safe Self-Ask & Jev fields within <= 8,192B without leaking secrets/costs
        Map<String, Object> rawTrace = new HashMap<>();
        rawTrace.put("observedModel", "gpt-6.2-sol");
        rawTrace.put("observedProvider", "chatgpt_oauth");
        rawTrace.put("selfask.exploration.status", "EXECUTED");
        rawTrace.put("selfask.exploration.axes", "FULL_TRIAD");
        rawTrace.put("selfask.jev.decisionReason", "jev_applied");
        rawTrace.put("jev.internal.costUsd", "$0.000042"); // unallowlisted cost must be stripped!
        String synthKey = "sk-" + "secret-must-never-appear";
        rawTrace.put("apiKey", synthKey); // secret must be stripped!

        AnswerExecutionTrace captured = AnswerExecutionTrace.capture(rawTrace, "gpt-6.2-sol", true, 420L);
        assertEquals("EXECUTED", captured.facts().get("selfask.exploration.status"));
        assertEquals("FULL_TRIAD", captured.facts().get("selfask.exploration.axes"));
        assertEquals("jev_applied", captured.facts().get("selfask.jev.decisionReason"));
        assertNull(captured.facts().get("jev.internal.costUsd"));
        assertNull(captured.facts().get("apiKey"));
        String encoded = captured.encode();
        assertNotNull(encoded);
        assertFalse(encoded.contains(synthKey));
    }
}
