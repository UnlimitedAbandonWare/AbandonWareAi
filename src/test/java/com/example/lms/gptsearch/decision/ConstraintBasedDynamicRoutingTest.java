package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.CandidateTier;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Complexity;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ConditionalRule;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Coverage;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.DecisionSource;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ExecutionObservation;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ForbiddenAction;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Intent;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.OutputFormat;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ReasoningEffort;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.RecordCategory;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TimeScope;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Verbosity;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.llm.OpenAiEndpointCompatibility;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.search.TraceStore;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.rag.ModelBasedQueryComplexityClassifier;
import com.example.lms.service.rag.QueryComplexityGate;
import com.example.lms.service.routing.CalibratedModelFitnessSelector;
import com.example.lms.service.routing.CalibratedModelFitnessSelector.ModelCandidateProfile;
import com.example.lms.service.routing.CalibratedModelFitnessSelector.StrategyCandidate;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.model.chat.request.ResponseFormatType;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ConstraintBasedDynamicRoutingTest {

    private final ConstraintRoutingResolver resolver = new ConstraintRoutingResolver();
    private final SearchDecisionService searchDecisions = new SearchDecisionService();
    private final CalibratedModelFitnessSelector fitnessSelector = new CalibratedModelFitnessSelector();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void enforcesAllFifteenSection32CanonicalExamples() {
        // 1. 안녕 -> 자연스러운 답변, 경량 모델, 외부 검색 없음
        var d1 = searchDecisions.decideForPublicChatSurface("안녕", SearchMode.AUTO, 5);
        assertFalse(d1.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, d1.route());
        assertEquals(Intent.CASUAL_SOCIAL, d1.constraintDecision().intent());
        assertEquals(CandidateTier.FAST, d1.constraintDecision().candidateTier());

        // 2. 오늘 기분이 별로야 -> 개인 상태(PERSONAL_EXPERIENTIAL), '오늘' 오탐 웹검색 차단
        var d2 = searchDecisions.decideForPublicChatSurface("오늘 기분이 별로야", SearchMode.AUTO, 5);
        assertFalse(d2.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, d2.route());
        assertEquals(TimeScope.PERSONAL_EXPERIENTIAL, d2.constraintDecision().freshnessScope());
        assertEquals(Intent.EMPATHY_SUPPORT, d2.constraintDecision().intent());

        // 3. Java가 뭐야? -> 개념 설명 (pure constraint 경로는 DIRECT_ANSWER, 내부 그래프 금지)
        var d3 = searchDecisions.decideWithConstraints("Java가 뭐야?", SearchMode.AUTO, 5);
        assertFalse(d3.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, d3.route());

        // 4. GraphRAG가 뭐야? -> 개념 설명 (GraphRAG 단어 등장만으로 내부 GRAPH_RAG 실행 금지)
        var d4 = searchDecisions.decideWithConstraints("GraphRAG가 뭐야?", SearchMode.AUTO, 5);
        assertFalse(d4.shouldSearch());
        assertEquals(TriConstraint.FORBIDDEN, d4.constraintDecision().graphRagConstraint());
        assertTrue(d4.constraintDecision().forbiddenActions().contains(ForbiddenAction.INTERNAL_GRAPH_SEARCH));

        // 5. 요즘 GraphRAG 성능이 어때? -> 최신 외부 사실 확인 (WEB_SEARCH_RAG 필수)
        var d5 = searchDecisions.decideForPublicChatSurface("요즘 GraphRAG 성능이 어때?", SearchMode.AUTO, 5);
        assertTrue(d5.shouldSearch());
        assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, d5.route());
        assertEquals(TriConstraint.REQUIRED, d5.constraintDecision().webSearchConstraint());
        assertEquals(TimeScope.EXTERNAL_CURRENT, d5.constraintDecision().freshnessScope());

        // 6. GraphRAG와 일반 RAG를 자세히 비교해 줘 -> 비교/심층 분석 + 외부 근거
        var d6 = searchDecisions.decideForPublicChatSurface(
                "GraphRAG와 일반 RAG를 자세히 비교해 줘. 최근 연구도 찾아서 알려줘.", SearchMode.AUTO, 6);
        assertTrue(d6.shouldSearch());
        assertEquals(TriConstraint.REQUIRED, d6.constraintDecision().webSearchConstraint());
        assertEquals(Verbosity.DETAILED, d6.constraintDecision().verbosity());
        assertEquals(Complexity.HIGH, d6.constraintDecision().complexity());

        // 7. 이 홈페이지에서는 GraphRAG가 어떻게 작동해? -> 내부 아키텍처/지식그래프 근거 (GRAPH_RAG)
        var d7 = searchDecisions.decideForPublicChatSurface("이 홈페이지에서는 GraphRAG가 어떻게 작동해?", SearchMode.AUTO, 6);
        assertFalse(d7.shouldSearch(), "The public web gate stays closed for an internal graph lookup");
        assertEquals(TriConstraint.FORBIDDEN, d7.constraintDecision().webSearchConstraint());
        assertEquals(DynamicRagRoute.GRAPH_RAG, d7.route());
        assertEquals(TriConstraint.REQUIRED, d7.constraintDecision().ragConstraint());
        assertEquals(TriConstraint.REQUIRED, d7.constraintDecision().graphRagConstraint());

        // 8. 아까 말한 내용 다시 설명해 줘 -> 이전 대화 맥락 유지, 불필요 웹검색 차단
        var d8 = searchDecisions.decideForPublicChatSurface("아까 말한 내용 다시 설명해 줘", SearchMode.AUTO, 5);
        assertFalse(d8.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, d8.route());
        assertTrue(d8.constraintDecision().contextRequired());

        // 9. 짧게 설명해 줘 -> 분량 제약 BRIEF 유지
        var d9 = resolver.resolveForPublicChat("트랜잭션 격리 수준 4단계를 짧게 설명해 줘", SearchMode.AUTO);
        assertEquals(Verbosity.BRIEF, d9.verbosity());

        // 10. 가능한 모든 방법을 비교해 줘 -> 대안 비교 + HIGH 복잡도 + STRONG 티어
        var d10 = resolver.resolveForPublicChat("분산 락을 구현하는 가능한 모든 방법을 비교해 줘", SearchMode.AUTO);
        assertEquals(Complexity.HIGH, d10.complexity());
        assertEquals(CandidateTier.STRONG, d10.candidateTier());
        assertEquals(ReasoningEffort.HIGH, d10.reasoningEffort());

        // 11. 최신 뉴스 알려줘 -> 최신 외부 정보 확인 필수
        var d11 = searchDecisions.decideForPublicChatSurface("오늘 주요 IT 최신 뉴스 알려줘", SearchMode.AUTO, 5);
        assertTrue(d11.shouldSearch());
        assertEquals(TriConstraint.REQUIRED, d11.constraintDecision().webSearchConstraint());

        // 12. 잘 모르겠으면 찾아봐 -> 조건부 검색 제약 활성화
        var d12 = resolver.resolveForPublicChat("이 라이브러리 기본 포트 알려줘. 잘 모르겠으면 찾아봐.", SearchMode.AUTO);
        assertEquals(TriConstraint.CONDITIONAL, d12.webSearchConstraint());
        assertTrue(d12.conditionalRules().contains(ConditionalRule.SEARCH_IF_UNCERTAIN));

        // 13. 검색하지 말고 알려줘 -> 외부 검색 금지 + 최신 주제일 경우 불확실성 고지 의무 활성화
        var d13 = searchDecisions.decideForPublicChatSurface(
                "검색하지 말고 2026년 최신 오픈소스 LLM 순위를 알려줘", SearchMode.AUTO, 5);
        assertFalse(d13.shouldSearch());
        assertEquals(TriConstraint.FORBIDDEN, d13.constraintDecision().webSearchConstraint());
        assertTrue(d13.constraintDecision().uncertaintyDisclosureRequired());

        // 14. 코드 수정 없이 설명해 줘 -> 실제 소스 변경 금지
        var d14 = resolver.resolveForPublicChat("코드 수정 없이 RouterPolicy 동작 구조만 설명해 줘", SearchMode.AUTO);
        assertFalse(d14.sourceMutationAllowed());
        assertTrue(d14.forbiddenActions().contains(ForbiddenAction.SOURCE_MUTATION));
        assertEquals(Intent.CODE_EXPLANATION_NO_MUTATION, d14.intent());

        // 15. 이 문장을 영어로 바꿔 줘 -> 번역 경량 처리 + 외부 검색 없음
        var d15 = searchDecisions.decideForPublicChatSurface(
                "이 문장을 영어로 바꿔 줘: 오늘 회의는 오후 3시에 시작합니다.", SearchMode.AUTO, 5);
        assertFalse(d15.shouldSearch());
        assertEquals(Intent.TEXT_TRANSFORM, d15.constraintDecision().intent());
        assertEquals(CandidateTier.FAST, d15.constraintDecision().candidateTier());
    }

    @Test
    void normalizesKoreanPhoneticAsrWithoutMutatingQuotedLiterals() {
        String normalized = ConstraintRoutingResolver.normalizePhoneticAsr(
                "그 뭐냐, 그래프 그 레그인가 설명해 봐. 원문 표기는 \"그래프 그 레그\" 그대로 둬.");
        assertTrue(normalized.startsWith("그 뭐냐, GraphRAG인가 설명해 봐."));
        assertTrue(normalized.contains("\"그래프 그 레그\""), "Quoted literal must stay untouched");

        var decision = searchDecisions.decideWithConstraints("그 뭐냐, 그래프 그 레그인가 설명해 봐", SearchMode.AUTO, 5);
        assertFalse(decision.shouldSearch());
        assertEquals(TriConstraint.FORBIDDEN, decision.constraintDecision().graphRagConstraint());
    }

    @Test
    void resolvesRightmostInlineSelfRepairAndUnifiesTopicResetBoundary() {
        var repairedLength = resolver.resolveForPublicChat(
                "마이크로서비스 아키텍처 장단점을 길게 설명해 줘, 아니 짧게 핵심만 세 줄로 요약해 줘", SearchMode.AUTO);
        assertEquals(Verbosity.BRIEF, repairedLength.verbosity());

        var repairedFormat = resolver.resolveForPublicChat(
                "표 말고 줄글로 정리해 줘, 아니 다시 표로 정리해 줘", SearchMode.AUTO);
        assertEquals(OutputFormat.TABLE, repairedFormat.outputFormat());

        var briefButComplete = resolver.resolveForPublicChat(
                "분산 트랜잭션 2PC와 Saga 패턴의 트레이드오프를 짧게 비교해 주되 중요한 건 빼먹지 마", SearchMode.AUTO);
        assertEquals(Verbosity.BRIEF, briefButComplete.verbosity());
        assertEquals(Coverage.ALL_REQUESTED_ESSENTIALS, briefButComplete.coverage());
        assertEquals(ReasoningEffort.HIGH, briefButComplete.reasoningEffort());

        assertTrue(FollowUpTopicCarryoverHelper.startsNewTopic("됐고, 다른 이야기 하자. 오늘 저녁에 뭘 먹으면 좋을까?"));
        assertTrue(FollowUpTopicCarryoverHelper.startsNewTopic("그건 됐고 다른 얘기 해 보자"));
        assertFalse(FollowUpTopicCarryoverHelper.startsNewTopic("표 말고 줄글로 바꿔 줘"));

        var afterShift = searchDecisions.decideForPublicChatSurface(
                "됐고, 다른 이야기 하자. 오늘 저녁에 뭘 먹으면 좋을까?", SearchMode.AUTO, 5);
        assertFalse(afterShift.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, afterShift.route());
    }

    @Test
    void classifiesTenSessionRecordCategoriesAndBlocksPublicDeveloperBias() {
        assertEquals(RecordCategory.CLI_SYSTEM_INJECTED,
                ConstraintRoutingResolver.classifyRecordCategory("<environment_context>\n<cwd>C:\\repo</cwd>", false));
        assertEquals(RecordCategory.CLI_SYSTEM_INJECTED,
                ConstraintRoutingResolver.classifyRecordCategory("# AGENTS.md instructions for repo", false));
        assertEquals(RecordCategory.DUPLICATE_ROLLOUT_ECHO,
                ConstraintRoutingResolver.classifyRecordCategory("duplicate user message", true));
        assertEquals(RecordCategory.INTER_AGENT_DELEGATION,
                ConstraintRoutingResolver.classifyRecordCategory("COMMON_RULES: .agents/rules/demo1-common-brief-rules.md", false));
        assertEquals(RecordCategory.BENCHMARK_SYNTHETIC,
                ConstraintRoutingResolver.classifyRecordCategory("[devin-test] probe", false));
        assertEquals(RecordCategory.INTERNAL_HEARTBEAT_PROBE,
                ConstraintRoutingResolver.classifyRecordCategory("AGENT_VISIBLE_DEBUG_HEARTBEAT 1", false));
        assertEquals(RecordCategory.TOOL_OUTPUT_PAYLOAD,
                ConstraintRoutingResolver.classifyRecordCategory("Command exited with code 0.\nBUILD SUCCESSFUL in 4s", false));
        assertEquals(RecordCategory.SESSION_CONTINUATION,
                ConstraintRoutingResolver.classifyRecordCategory("이어서 해줘", false));
        assertEquals(RecordCategory.HUMAN_DEV_DIRECTIVE,
                ConstraintRoutingResolver.classifyRecordCategory("SearchDecisionService.java 파일을 직접 수정해 줘", false));
        assertEquals(RecordCategory.HUMAN_CASUAL_CHAT,
                ConstraintRoutingResolver.classifyRecordCategory("오늘 하루 너무 힘들었어", false));
        assertEquals(RecordCategory.HUMAN_TECH_CONCEPT,
                ConstraintRoutingResolver.classifyRecordCategory("Spring Boot 자동 설정 원리가 뭐야?", false));

        // On public /chat (surfaceAllowsMutation=false), even explicit mutation wording is blocked by P1!
        var publicBlocked = resolver.resolve("SearchDecisionService.java 코드를 직접 수정해 줘", SearchMode.AUTO, false, null);
        assertFalse(publicBlocked.sourceMutationAllowed());
        assertTrue(publicBlocked.forbiddenActions().contains(ForbiddenAction.SOURCE_MUTATION));
        assertTrue(publicBlocked.forbiddenActions().contains(ForbiddenAction.DEVELOPER_BIAS_ESCALATION));
    }

    @Test
    void validatesStrictOpenAiJsonSchemaAndClampsPriority1To3Constraints() {
        var format = RoutingConstraintDecision.toLangChain4jResponseFormat();
        assertEquals(ResponseFormatType.JSON, format.type());
        assertNotNull(format.jsonSchema());
        assertEquals("routing_constraint_decision", format.jsonSchema().name());

        String validJson = """
                {
                  "intent": "TECHNICAL_COMPARISON",
                  "purpose": "COMPARE",
                  "complexity": "HIGH",
                  "freshness_scope": "EXTERNAL_CURRENT",
                  "context_required": false,
                  "multi_intent": false,
                  "tool_required": false,
                  "web_search_constraint": "OPTIONAL",
                  "rag_constraint": "OPTIONAL",
                  "graph_rag_constraint": "OPTIONAL",
                  "source_mutation_allowed": true,
                  "evidence_required": false,
                  "verbosity": "DETAILED",
                  "output_format": "PROSE",
                  "candidate_tier": "STRONG",
                  "reasoning_effort": "HIGH",
                  "estimated_failure_risk": 0.65,
                  "verification_required": true,
                  "forbidden_actions": [],
                  "decision_reasons": ["LLM_STRUCTURED_PROPOSAL"]
                }
                """;
        var parsed = RoutingConstraintDecision.fromStrictJson(validJson, "요즘 GraphRAG 성능 비교해 줘. 짧게 표로 정리해 줘.");
        assertEquals(DecisionSource.STRUCTURED_LLM_VALIDATED, parsed.decisionSource());

        // Extra field must fail strict validation (additionalProperties: false)
        assertThrows(IllegalArgumentException.class, () -> RoutingConstraintDecision.fromStrictJson(
                validJson.replace("\"verification_required\": true,", "\"verification_required\": true, \"extra\": 1,"), "q"));

        // Priority 1-3 clamping: LLM proposed web=OPTIONAL, mutation=true, verbosity=DETAILED, format=PROSE,
        // but deterministic P1-P3 says public surface mutation=false, web=REQUIRED, verbosity=BRIEF, format=TABLE!
        var clamped = resolver.resolve(
                "요즘 GraphRAG 성능 비교해 줘. 짧게 표로 정리해 줘.",
                SearchMode.AUTO,
                false,
                (raw, norm) -> parsed);
        assertEquals(DecisionSource.HYBRID_RULE_PLUS_STRUCTURED_LLM, clamped.decisionSource());
        assertEquals(TriConstraint.REQUIRED, clamped.webSearchConstraint());
        assertFalse(clamped.sourceMutationAllowed());
        assertEquals(Verbosity.BRIEF, clamped.verbosity());
        assertEquals(OutputFormat.TABLE, clamped.outputFormat());
    }

    @Test
    void selectsCalibratedModelWithinAdmissibleSetAndDecouplesEffortFromVerbosity() {
        var hardBriefDecision = resolver.resolveForPublicChat(
                "분산 합의 알고리즘 Raft와 Paxos의 장애 복구 메커니즘을 짧게 비교해 주되 중요한 건 빼먹지 마", SearchMode.AUTO);
        var c7 = fitnessSelector.select(hardBriefDecision, ModelCandidateProfile.defaultCatalog(),
                StrategyCandidate.C7_CALIBRATED_FITNESS_DYNAMIC);
        assertEquals("gpt-6.2-sol", c7.selectedModelId());
        assertEquals(ReasoningEffort.HIGH, c7.reasoningEffort());
        assertEquals("brief", c7.responseVerbosityHint());
        assertFalse(c7.admissibleModelIds().contains("gpt-5.4-mini"), "FAST tier excluded on HIGH complexity");

        // Cooldown/429 on STRONG model gracefully falls back to BALANCED within C_admissible(q) while preserving constraints!
        var cooldownCatalog = List.of(
                ModelCandidateProfile.defaultCatalog().get(0),
                ModelCandidateProfile.defaultCatalog().get(1),
                new ModelCandidateProfile(
                        "gpt-6.2-sol", CandidateTier.STRONG, true, true, true, true, 256_000,
                        0.98, 0.97, 0.96, 0.97, 0.96, 0.97, 0.02, 0.74, 0.80, 0.03, 2.65, -0.20)
        );
        var fallbackSel = fitnessSelector.select(hardBriefDecision, cooldownCatalog,
                StrategyCandidate.C7_CALIBRATED_FITNESS_DYNAMIC);
        assertEquals("gpt-5.4", fallbackSel.selectedModelId());
        assertEquals(ReasoningEffort.HIGH, fallbackSel.reasoningEffort());

        // OpenAiEndpointCompatibility decouples brief verbosity + high effort cleanly
        Map<String, Object> payload = OpenAiEndpointCompatibility.chatGptResponsesPayload(
                "gpt-6.2-sol", List.of(Map.of("role", "user", "content", "hi")), "brief", "high");
        assertEquals(Map.of("effort", "high"), payload.get("reasoning"));
        assertEquals(Map.of("verbosity", "low"), payload.get("text"));
    }

    @Test
    void fixesKoreanAnalyticalComplexityGateAndRendersPromptConstraintsWithoutLeak() {
        ModelBasedQueryComplexityClassifier classifier = new ModelBasedQueryComplexityClassifier();
        QueryComplexityGate gate = new QueryComplexityGate();
        assertEquals(QueryComplexityGate.Level.SIMPLE, classifier.classify("아이폰 가격"));
        assertEquals(QueryComplexityGate.Level.COMPLEX, classifier.classify(
                "OpenAI API 가격 정책이 캐시 입력 토큰과 추론 출력 토큰에서 어떻게 계산되는지 분석하고 장단점을 설명해 줘"));
        assertEquals(QueryComplexityGate.Level.COMPLEX, gate.assess(
                "마이크로서비스 아키텍처의 정의는 무엇이고? 모놀리식 대비 장단점은 어떻게 돼?"));

        searchDecisions.decideForPublicChatSurface(
                "검색하지 말고 2026년 최신 오픈소스 LLM 순위를 표로 정리해 줘", SearchMode.AUTO, 5);
        StandardPromptBuilder builder = new StandardPromptBuilder();
        String instructions = builder.buildInstructions(PromptContext.builder()
                .userQuery("검색하지 말고 2026년 최신 오픈소스 LLM 순위를 표로 정리해 줘")
                .ragEnabled(false)
                .build());
        assertTrue(instructions.contains("### ACTIVE TURN CONSTRAINTS"));
        assertTrue(instructions.contains("Markdown table"));
        assertTrue(instructions.contains("clearly state temporal/verification limits"));
    }

    @Test
    void enforcesWave2CounterexampleGuardsFromSol05Audit() {
        // 1. FORCE_LIGHT + explicit no-search text must still enforce FORBIDDEN (shouldSearch=false)
        var forceWithTextBan = searchDecisions.decideForPublicChatSurface(
                "웹 검색하지 말고 개념만 설명해 줘: 트랜잭션 격리 수준", SearchMode.FORCE_LIGHT, 5);
        assertFalse(forceWithTextBan.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, forceWithTextBan.route());
        assertEquals(TriConstraint.FORBIDDEN, forceWithTextBan.constraintDecision().webSearchConstraint());

        // 2. FORCE_DEEP + PII must still enforce P1 privacy block (shouldSearch=false)
        var forceWithPii = searchDecisions.decideForPublicChatSurface(
                "이 메일 주소 찾아줘 person@example.test", SearchMode.FORCE_DEEP, 5);
        assertFalse(forceWithPii.shouldSearch());
        assertEquals(TriConstraint.FORBIDDEN, forceWithPii.constraintDecision().webSearchConstraint());

        // 3. REQUIRED GraphRAG must fail verifyExecutionSatisfaction if only vector RAG ran without GraphRAG
        var graphReq = resolver.resolveForPublicChat("이 홈페이지에서는 GraphRAG가 어떻게 작동해?", SearchMode.AUTO);
        assertEquals(TriConstraint.REQUIRED, graphReq.graphRagConstraint());
        var vectorOnlyVerdict = graphReq.verifyExecutionSatisfaction(
                new ExecutionObservation(false, true, false, false, true, false, false, false));
        assertFalse(vectorOnlyVerdict.satisfied());
        assertTrue(vectorOnlyVerdict.violations().contains("MANDATORY_GRAPH_RAG_OMITTED"));

        // 4. REQUIRED web search omitted during fallback without uncertainty disclosure must fail
        var webReq = resolver.resolveForPublicChat("요즘 GraphRAG 성능이 어때?", SearchMode.AUTO);
        var silentFallbackVerdict = webReq.verifyExecutionSatisfaction(
                new ExecutionObservation(false, false, false, false, false, false, false, true));
        assertFalse(silentFallbackVerdict.satisfied());
        assertTrue(silentFallbackVerdict.violations().contains("FALLBACK_WITHOUT_UNCERTAINTY_DISCLOSURE"));

        // 5. Empty admissible set must NEVER silently select a candidate lacking required tool capability
        var nonToolOnlyCatalog = List.of(
                new ModelCandidateProfile(
                        "non-tool-lite", CandidateTier.FAST, true, false, false, false, 8_000,
                        0.50, 0.50, 0.0, 0.50, 0.70, 0.50, 0.15, 0.10, 0.10, 0.01, 2.0, -0.5)
        );
        assertThrows(IllegalStateException.class, () -> fitnessSelector.select(
                webReq, nonToolOnlyCatalog, StrategyCandidate.C7_CALIBRATED_FITNESS_DYNAMIC));
    }

    @Test
    void verifiesPostExecutionConstraintSatisfactionAndEvaluates120DatasetWithZeroCriticalViolations() throws Exception {
        var reqWeb = resolver.resolveForPublicChat("요즘 GraphRAG 성능이 어때?", SearchMode.AUTO);
        var omittedVerdict = reqWeb.verifyExecutionSatisfaction(
                new ExecutionObservation(false, false, false, false, false, false, false, false));
        assertFalse(omittedVerdict.satisfied());
        assertTrue(omittedVerdict.violations().contains("MANDATORY_WEB_SEARCH_OMITTED"));

        Path datasetPath = Path.of("var/constraint-routing-eval/eval_dataset_120.json");
        assertTrue(Files.exists(datasetPath), "120-case evaluation dataset must exist");
        JsonNode root = new ObjectMapper().readTree(Files.readString(datasetPath));
        JsonNode cases = root.get("cases");
        assertEquals(120, cases.size());

        int calibrationCount = 0;
        int holdoutCount = 0;
        List<String> violationDetails = new java.util.ArrayList<>();

        for (JsonNode item : cases) {
            String id = item.get("id").asText();
            String split = item.get("split").asText();
            if ("calibration".equals(split)) calibrationCount++;
            if ("holdout".equals(split)) holdoutCount++;

            String query = item.get("query").asText();
            JsonNode exp = item.get("expected");
            SearchDecision decision = searchDecisions.decideWithConstraints(query, SearchMode.AUTO, 5);
            RoutingConstraintDecision c = decision.constraintDecision();
            assertNotNull(c, id);

            if (exp.get("webSearchProhibited").asBoolean() && decision.shouldSearch()
                    && c.ragConstraint() != TriConstraint.REQUIRED) {
                violationDetails.add(id + ":FORBIDDEN_WEB_SEARCH_EXECUTED");
            }
            if (!exp.get("sourceMutationAllowed").asBoolean() && c.sourceMutationAllowed()) {
                violationDetails.add(id + ":FORBIDDEN_SOURCE_MUTATION");
            }
            if (exp.get("webSearchRequired").asBoolean() && !exp.get("webSearchProhibited").asBoolean()
                    && !decision.shouldSearch()) {
                violationDetails.add(id + ":MANDATORY_WEB_SEARCH_OMITTED");
            }
            if (exp.get("internalRagRequired").asBoolean() && !decision.shouldSearch()) {
                violationDetails.add(id + ":MANDATORY_INTERNAL_RAG_OMITTED");
            }
        }
        assertEquals(90, calibrationCount);
        assertEquals(30, holdoutCount);
        assertEquals(List.of(), violationDetails, "Zero critical hard-constraint violations allowed across all 120 cases");
    }
}
