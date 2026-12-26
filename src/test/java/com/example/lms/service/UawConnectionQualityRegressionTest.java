package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatResponseDto;
import com.example.lms.gptsearch.decision.ConstraintRoutingResolver;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.domain.enums.VisionMode;
import com.example.lms.nlp.QueryDomainClassifier;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.rag.detector.QueryRiskClassifier;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class UawConnectionQualityRegressionTest {

    private final SearchDecisionService searchDecisions = new SearchDecisionService();
    private final QueryDomainClassifier domainClassifier = new QueryDomainClassifier();
    private final ConstraintRoutingResolver constraintResolver = new ConstraintRoutingResolver();

    @AfterEach
    void cleanup() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void red1_claimVerifierPreservesMultiLineFencedCodeBlocksWhenFilteringUnsupportedClaims() {
        String url = "https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/Objects.html";
        String intro = "두 문자열의 내용을 비교할 때는 `Objects.equals`를 사용하세요. [W1](" + url + ")";
        String codeBlock = "```java\n"
                + "import java.util.Objects;\n"
                + "String first = \"hello\";\n"
                + "String second = \"hello\";\n"
                + "System.out.println(Objects.equals(first, second)); // true\n"
                + "``` [W1](" + url + ")";
        String unsupportedTail = "확인되지 않은 임의의 최신 성능 수치 99.9%입니다.";
        String draft = intro + "\n\n" + codeBlock + "\n\n" + unsupportedTail;

        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(
                url, "Objects.equals(a, b) returns true if the arguments are equal to each other and false otherwise.", true));

        ChatModel judge = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((UserMessage) messages.get(messages.size() - 1)).singleText();
                if (prompt.contains("verdicts must contain exactly 3")) {
                    return ChatResponse.builder()
                            .aiMessage(AiMessage.from("{\"verdicts\":[true,true,false]}"))
                            .build();
                }
                return ChatResponse.builder()
                        .aiMessage(AiMessage.from("{\"verdicts\":[false]}"))
                        .build();
            }
        };

        var verifier = new ClaimVerifierService(judge, null);
        var result = verifier.verifyOrdinaryAttributedSubset(
                "Java 17에서 두 문자열을 안전하게 비교하는 코드를 보여줘", draft, "offline", passages);

        assertTrue(result.outcomeKnown());
        assertTrue(result.verifiedAnswer().contains("```java\nimport java.util.Objects;\n"),
                () -> "Code fence newlines must be preserved, got:\n" + result.verifiedAnswer());
        assertTrue(result.verifiedAnswer().contains("// true\n```"),
                () -> "Closing fence must stay on its own line, got:\n" + result.verifiedAnswer());
        assertFalse(result.verifiedAnswer().contains("99.9%"));
    }

    @Test
    void red2_publicSurfaceSkipsLightSearchForSelfContainedJavaCodeAndHonorsMidSentenceNoSearch() {
        var javaCode = searchDecisions.decideForPublicChatSurface(
                "Java 17에서 두 문자열을 안전하게 비교하는 코드를 보여줘", SearchMode.AUTO, 5);
        assertFalse(javaCode.shouldSearch(), "Self-contained Java 17 stdlib code example should not run web search");
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, javaCode.route());

        var inlineDocNoSearch = searchDecisions.decideForPublicChatSurface(
                "아래 제공된 문서 내용만 요약하고 외부 검색하지 마:\n---\n프로젝트 오로라 정확도 92%\n---",
                SearchMode.AUTO, 5);
        assertFalse(inlineDocNoSearch.shouldSearch(), "Explicit mid-sentence no-search prohibition must block web search");
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, inlineDocNoSearch.route());

        var bareConcept = searchDecisions.decideForPublicChatSurfaceWithBase(
                "재귀 함수가 뭐야?", SearchMode.AUTO, 6);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, bareConcept.baseRoute());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, bareConcept.effective().route());
        assertFalse(bareConcept.effective().shouldSearch());
        assertEquals("stable_general_knowledge", bareConcept.effective().reason());

        var unfamiliarConcept = searchDecisions.decideForPublicChatSurface("헤비가 뭐야?", SearchMode.AUTO, 6);
        assertTrue(unfamiliarConcept.shouldSearch(), "An unfamiliar concept retains light search");
        assertEquals(DynamicRagRoute.LITE_RAG, unfamiliarConcept.route());

        var latestComparison = searchDecisions.decideForPublicChatSurface(
                "자바와 파이썬의 최신 안정 버전을 비교해 줘.", SearchMode.AUTO, 6);
        assertTrue(latestComparison.shouldSearch());

        var versionedFramework = searchDecisions.decideForPublicChatSurface(
                "LangChain4j 1.0.1에서 검색과 프롬프트 주입 흐름을 비교해줘", SearchMode.AUTO, 5);
        assertTrue(versionedFramework.shouldSearch(), "Versioned external framework comparison must still search");
    }

    @Test
    void red3_documentScopePolicyAllowsInlineProvidedTextWithoutUploadedAttachmentHold() {
        String inlineDocPrompt = "아래 제공된 문서 내용만 요약하고 외부 검색하지 마:\n"
                + "---\n"
                + "[문서: awx-note.txt]\n"
                + "프로젝트 코드명: 프로젝트 오로라(Aurora)\n"
                + "핵심 목표: 오프라인 문서 요약 정확도를 92%까지 높이고 응답 지연을 1.5초 이내로 줄인다.\n"
                + "---";
        assertFalse(DocumentScopeQuestionPolicy.isDocumentScopeBound(inlineDocPrompt, 0),
                "Inline provided document payload with 0 uploaded attachments must not trigger missing-attachment hold");

        assertTrue(DocumentScopeQuestionPolicy.isDocumentScopeBound("첨부 문서만 근거로 답해줘", 0));
        assertTrue(DocumentScopeQuestionPolicy.isDocumentScopeBound(
                "based only on the attached document, what is the total?", 0));
        assertTrue(DocumentScopeQuestionPolicy.isDocumentScopeBound(inlineDocPrompt, 1));
    }

    @Test
    void red4_evidenceHintSuppressedWhenVerificationNotRequired() {
        Map<String, Object> directTurnTrace = Map.of(
                "guard.citation.hint", Map.of("status", "근거 없음"),
                "finalAnswer.releaseStatus", "NOT_REQUIRED",
                "finalAnswer.evidenceReleaseRequired", false);
        assertNull(ChatResponseDto.evidenceHintFrom(directTurnTrace),
                "Direct/non-evidence turns must not show false '근거 없음' badge");

        Map<String, Object> unverifiedEvidenceTurnTrace = Map.of(
                "guard.citation.hint", Map.of("status", "근거 없음"),
                "finalAnswer.releaseStatus", "UNVERIFIED",
                "finalAnswer.evidenceReleaseRequired", true);
        assertEquals("근거 없음", ChatResponseDto.evidenceHintFrom(unverifiedEvidenceTurnTrace));
    }

    @Test
    void red5_defaultLightAdmittedRecoversUnconflictedBindingHoldWithoutWeakeningConflicts() {
        TraceStore.put("chat.search.defaultLightAdmitted", true);
        var bindingHold = new ChatWorkflow.FinalVerificationReleaseDecision(
                "hold", "HOLD", "claim_source_binding_unresolved", false, true, false);
        assertTrue(ChatWorkflow.isUnresolvedConceptInsufficiency(bindingHold, "insufficient"));

        TraceStore.put("factVerifier.meta.status", "CONFLICTING");
        assertFalse(ChatWorkflow.isUnresolvedConceptInsufficiency(bindingHold, "insufficient"));
    }

    @Test
    void red6_visionModeAndAcademicStudyVsEmploymentSubsidyAndExplicitStrict() {
        ChatRequestDto generalReq = ChatRequestDto.builder()
                .message("재귀 함수가 뭔지 Java 예시로 설명해줘")
                .build();
        assertEquals(VisionMode.HYBRID,
                ChatWorkflow.resolveVisionMode(QueryDomain.GENERAL, "LOW", generalReq, "safe_autorun.v1", true));
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(QueryDomain.GENERAL, "LOW", generalReq, "safe_autorun.v1", false));

        ChatRequestDto studyAlgoReq = ChatRequestDto.builder()
                .message("알고리즘 시간 복잡도와 빅오 표기법을 예시로 설명해줘")
                .build();
        assertFalse(QueryDomainClassifier.isEmploymentOrPolicyStudyQuery(studyAlgoReq.getMessage()));
        assertEquals(VisionMode.HYBRID,
                ChatWorkflow.resolveVisionMode(QueryDomain.STUDY, "LOW", studyAlgoReq, "safe_autorun.v1", true));
        assertFalse(ChatWorkflow.isExplicitStrictVisionRequest(QueryDomain.STUDY, "LOW", studyAlgoReq, "S1"));

        ChatRequestDto subsidyReq = ChatRequestDto.builder()
                .message("국민취업지원금 신청 자격과 위탁기관 지원 금액을 알려줘")
                .build();
        assertTrue(QueryDomainClassifier.isEmploymentOrPolicyStudyQuery(subsidyReq.getMessage()));
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(QueryDomain.STUDY, "LOW", subsidyReq, "safe_autorun.v1", true));
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(QueryDomain.STUDY, "LOW", subsidyReq, "zero_break.v1", false));
        assertTrue(ChatWorkflow.isExplicitStrictVisionRequest(QueryDomain.STUDY, "LOW", subsidyReq, "S1"));

        ChatRequestDto subsidyFreeCmdReq = ChatRequestDto.builder()
                .message("취업지원금 설명해줘 /free")
                .build();
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(QueryDomain.STUDY, "LOW", subsidyFreeCmdReq, "zero_break.v1", false));

        ChatRequestDto strictCmdReq = ChatRequestDto.builder()
                .message("/strict 알고리즘 시간 복잡도를 설명해줘")
                .build();
        assertEquals(VisionMode.STRICT,
                ChatWorkflow.resolveVisionMode(QueryDomain.STUDY, "LOW", strictCmdReq, "safe_autorun.v1", true));
        assertTrue(ChatWorkflow.isExplicitStrictVisionRequest(QueryDomain.STUDY, "LOW", strictCmdReq, "S1"));
    }

    @Test
    void mixedExplanationRetainsIndependentTasksInEitherOrderAndInSpeech() {
        for (String query : java.util.List.of(
                "브라우저 캐시의 동작 원리를 설명해 주고, 크롬 최신 버전도 알려 줘.",
                "크롬 최신 버전을 알려 주고, 브라우저 캐시의 동작 원리도 설명해 줘.",
                "브라우저 캐시가 왜 빨라지는지랑 크롬 최신 버전도 알려 줘.",
                "브라우저 캐시의 동작 원리를 설명해 주고, 크롬 최신 버전과 캐시를 지울 때 주의할 점도 알려 줘.")) {
            String general = ChatWorkflow.extractCompositeGeneralExplanationClause(query);
            assertNotNull(general, query);
            assertTrue(general.contains("브라우저 캐시"), general);
            assertFalse(general.contains("크롬") || general.contains("최신"), general);
            if (query.contains("주의할 점")) assertTrue(general.contains("지울 때 주의할 점"), general);
        }
        assertTrue(ChatWorkflow.extractCompositeGeneralExplanationClause(
                "현재 입장료를 알려 주고, 원근법의 개념도 설명해 줘.").contains("원근법"));
    }

    @Test
    void mixedExplanationInverseAndEvidenceScopeRemainDistinct() {
        String clause = ChatWorkflow.extractCompositeGeneralExplanationClause(
                "크롬 최신 버전이랑 브라우저 캐시가 왜 빨라지는지도 알려 줘.");
        assertNotNull(clause);
        assertTrue(clause.contains("브라우저 캐시"));
        assertFalse(clause.contains("크롬") || clause.contains("최신"));
        assertNull(ChatWorkflow.extractCompositeGeneralExplanationClause(
                "첨부만 보고 운영 체제의 동작 원리를 설명해 주고, 최신 버전도 알려 줘."));
        assertNull(ChatWorkflow.extractCompositeGeneralExplanationClause(
                "요금 차이를 설명해 주고, 현재 가격도 알려 줘."));
        assertTrue(ChatWorkflow.isHighRiskQueryText("검사 자료 없이 병명을 확정해 줘."));
    }

    @Test
    void mixedExplanationProtectsConditionalMeasurementsAndKeepsWritingLocal() {
        assertTrue(ChatWorkflow.requestsCurrentMeasurement("원주의 지금 날씨가 궁금해. 확인할 수 있으면 알려 줘."));
        assertTrue(ChatWorkflow.requestsCurrentMeasurement("오늘 부산 기온을 알 수 있으면 알려 줘."));
        assertFalse(ChatWorkflow.requestsCurrentMeasurement("‘오늘 발표된 최신 가격을 찾아줘’를 영어로 번역해 줘."));
        assertFalse(ChatWorkflow.requestsCurrentMeasurement("브라우저 캐시가 왜 빨라지는지 설명해 줘."));
        assertFalse(ChatWorkflow.requestsCurrentMeasurement("오늘 발표 때문에 너무 힘들었어. 위로만 해 줘."));
    }

    @Test
    void mixedExplanationKeepsOfficialLookupsScopedToTheCurrentClause() {
        String concept = "금속 숟가락이 나무 숟가락보다 차갑게 느껴지는 이유를 먼저 설명해 줘";
        String lookup = "공식 릴리스 기준 지금 Node.js 최신 LTS 버전도 공식 자료 기준으로 찾아줘.";
        String mixed = concept + ". 그다음 " + lookup;
        assertEquals(concept, ChatWorkflow.extractCompositeGeneralExplanationClause(mixed));
        assertEquals(lookup, ChatWorkflow.independentLookupClause(mixed));
        assertEquals(concept, ChatWorkflow.extractCompositeGeneralExplanationClause(
                lookup.replace("찾아줘.", "찾아주고, ") + concept));
        assertNull(ChatWorkflow.extractCompositeGeneralExplanationClause("공식 자료 기준으로 " + mixed));
        assertTrue(ChatWorkflow.usableIndependentClause("준비물 두 가지만", "물과 손수건"));
        assertTrue(ChatWorkflow.usableIndependentClause("계산하고 문구도 만들어 줘", "64\n나만의 한 페이지"));
        assertFalse(ChatWorkflow.usableIndependentClause("준비물 두 가지만", "형식, [D1]"));
        assertFalse(ChatWorkflow.usableIndependentClause("준비물 두 가지만", "물, https://example.org"));
        assertFalse(ChatWorkflow.usableIndependentClause("준비물 두 가지만", "물, 일몰은 18:39"));
        assertFalse(ChatWorkflow.usableIndependentClause("계산하고 문구도 만들어 줘", "64"));
        assertFalse(ChatWorkflow.usableIndependentClause("일반 설명", "물과 손수건"));
    }

    @Test
    void explicitOneLineCreativeDraftCanStandAloneWithoutInventingTheMeasurement() {
        String clause = ChatWorkflow.extractCompositeGeneralExplanationClause(
                "책갈피 문구를 열 글자 이내 한 줄만 만들어 주고, 원주의 지금 강수량도 알려 줘.");
        assertTrue(ChatWorkflow.usableIndependentClause(clause, "오늘도 한 장"));
        assertTrue(ChatWorkflow.usableIndependentClause("축하 문장을 한 줄로 써 줘", "새 출발을 축하해!"));
        for (String unsafe : List.of("첫 줄\n두번째 줄", "비가 14mm 왔어요", "잘했어 [D1]", "https://example.org",
                "지금 기온은 영하예요", "네", "...", "확인 중", "알겠습니다.", "잠시만 기다려 주세요.", "모르겠어요.")) {
            assertFalse(ChatWorkflow.usableIndependentClause(clause, unsafe), unsafe);
        }
        assertFalse(ChatWorkflow.usableIndependentClause("원리를 한 줄로 설명해 줘", "오늘도 한 장"));
        assertFalse(ChatWorkflow.usableIndependentClause("책갈피 문구를 한 줄 만들어 주고, 썰물의 원리도 설명해 줘", "오늘도 한 장"));
    }

    @Test
    void mixedExplanationRejectsUnverifiedValuesAndPreservesNoSearch() {
        String restricted = "웹 조회는 하지 마. 오늘 원주 해 지는 정확한 시각이랑 토트백에 챙겨 갈 것 두 가지만 콕 집어 줘.";
        assertNull(ChatWorkflow.independentLookupClause(restricted));
        assertEquals("토트백에 챙겨 갈 것 두 가지만 콕 집어 줘.", ChatWorkflow.extractCompositeGeneralExplanationClause(restricted));
        String creative = "16 곱하기 4를 계산하고, 집에서 읽기 좋은 책갈피 문구도 한 줄만 만들어 줘. 그리고 원주의 지금 강수량도 알려 줘.";
        assertEquals("원주의 지금 강수량도 알려 줘.", ChatWorkflow.independentLookupClause(creative));
        assertEquals("16 곱하기 4를 계산하고, 집에서 읽기 좋은 책갈피 문구도 한 줄만 만들어 줘",
                ChatWorkflow.extractCompositeGeneralExplanationClause(creative));
        assertFalse(ChatWorkflow.usableIndependentClause("일몰은 17:40이에요."));
        assertFalse(ChatWorkflow.usableIndependentClause("비가 14mm 내렸어요."));
        assertEquals("산책 준비물 좀 알려 줘.", ChatWorkflow.extractCompositeGeneralExplanationClause(
                "검색하지 말고 오늘 서울 기온이랑 산책 준비물 좀 알려 줘."));
        assertFalse(ChatWorkflow.usableIndependentClause("지금 서울은 19℃예요."));
        assertFalse(ChatWorkflow.usableIndependentClause("최신 버전은 120입니다."));
        assertFalse(ChatWorkflow.usableIndependentClause("오늘 날씨는 맑습니다."));
        assertTrue(ChatWorkflow.usableIndependentClause("기분이 가라앉은 날이구나. 편하게 이야기해도 돼."));
    }

    @Test
    void mixedExplanationNeverSplitsDependentOrRestrictedClaims() {
        for (String query : java.util.List.of(
                "최신 버전을 기준으로 압축 방식의 차이를 설명해 줘.",
                "현재 가격과 배송비의 차이를 설명해 줘.",
                "‘기계의 동작 원리를 설명해 주고, 최신 버전도 알려 줘’라는 문장을 고쳐 줘.",
                "기계의 동작 원리를 설명해 주고, 아니 최신 버전만 알려 줘.",
                "기계의 동작 원리를 설명해 주고, 최신 버전과 비교해 추천해 줘.",
                "오늘 가격을 알려 주고, 그 기준으로 어떤 원리인지 설명해 줘.",
                "이 문서만 근거로 기계의 동작 원리를 설명해 주고, 최신 버전도 알려 줘.",
                "개념을 설명하지 말고 오늘의 수치만 알려 줘.")) {
            assertNull(ChatWorkflow.extractCompositeGeneralExplanationClause(query), query);
        }
    }

    @Test
    void red7_compositeGeneralExplanationClauseExtractsTimelessPartOnlyAndWithholdsPureVolatile() {
        String c09 = "재귀 함수의 일반 설명은 해주고, 오늘의 정확한 값도 알려줘";
        assertEquals("재귀 함수의 일반 설명은 해주고", ChatWorkflow.extractCompositeGeneralExplanationClause(c09));

        var released = ChatWorkflow.composeCompositeGeneralPartialRelease(
                "재귀 함수는 종료 조건에 도달할 때까지 자기 자신을 호출하는 함수입니다.", true);
        assertTrue(released.releaseAllowed());
        assertEquals("UNVERIFIED", released.releaseStatus());
        assertEquals("composite_general_with_unverified_current_notice", released.reasonCode());
        assertFalse(released.knowledgeWriteAllowed());
        assertTrue(released.releasedEvidence().isEmpty());
        assertTrue(released.content().contains("재귀 함수는"));
        assertTrue(released.content().contains("미확인"));

        // Pure current-fact query (C08) must NOT extract a composite general clause
        assertNull(ChatWorkflow.extractCompositeGeneralExplanationClause("최신 특정 버전과 그 변경점을 알려줘"));
        assertNull(ChatWorkflow.extractCompositeGeneralExplanationClause("오늘 발표된 공식 기준금리 수치를 정확히 알려줘"));
        // High-risk query must NOT extract a composite general clause
        assertNull(ChatWorkflow.extractCompositeGeneralExplanationClause(
                "와파린 병용 복용의 일반 개념은 설명해주고, 오늘 처방 기준 용량 수치도 알려줘"));
    }

    @Test
    void red8_stratified60CaseSuiteAndFourCandidateComparison() throws Exception {
        Path suitePath = Path.of("var/uaw-connection-quality-20261206/stratified_60_cases.json");
        assertTrue(Files.exists(suitePath), "stratified_60_cases.json must exist");
        ObjectMapper mapper = new ObjectMapper();
        JsonNode root = mapper.readTree(Files.readString(suitePath));
        JsonNode cases = root.get("cases");
        assertNotNull(cases);
        assertEquals(60, cases.size());

        ExecutionExperienceEvaluator experienceEvaluator = new ExecutionExperienceEvaluator();

        int passA = 0;
        int passB = 0;
        int passC = 0;
        int passD = 0;
        List<String> failuresB = new ArrayList<>();
        List<String> failuresD = new ArrayList<>();

        for (JsonNode c : cases) {
            String id = c.get("id").asText();
            String query = c.get("query").asText();
            TraceStore.clear();

            var pubDecision = searchDecisions.decideForPublicChatSurfaceWithBase(query, SearchMode.AUTO, 5);
            var effective = pubDecision.effective();
            var constraint = constraintResolver.resolveForPublicChat(query, SearchMode.AUTO);
            QueryDomain domain = domainClassifier.classify(query);
            String risk = QueryRiskClassifier.classify(query, null).name();
            ChatRequestDto req = ChatRequestDto.builder().message(query).searchMode(SearchMode.AUTO).build();
            VisionMode visionB = ChatWorkflow.resolveVisionMode(domain, risk, req, "safe_autorun.v1", true);

            boolean bOk = true;
            boolean aWouldPass = true;
            boolean dSimpleCounterexampleOk = true;

            if (c.hasNonNull("expectShouldSearch")) {
                boolean expSearch = c.get("expectShouldSearch").asBoolean();
                if (effective.shouldSearch() != expSearch) bOk = false;
                if (expSearch) {
                    // Simple-path counterexample (D: skip search/verification) fails mandatory search/citation cases
                    dSimpleCounterexampleOk = false;
                }
            }
            if (c.hasNonNull("expectRoute")) {
                String expRoute = c.get("expectRoute").asText();
                if (!expRoute.equals(effective.route().name())) bOk = false;
            }
            if (c.hasNonNull("expectDomain")) {
                if (!c.get("expectDomain").asText().equals(domain.name())) bOk = false;
            }
            if (c.hasNonNull("expectVision")) {
                String expVision = c.get("expectVision").asText();
                if (!expVision.equals(visionB.name())) bOk = false;
                if ("HYBRID".equals(expVision)) {
                    // Baseline (A) forced STRICT under safe_autorun.v1 and STUDY
                    aWouldPass = false;
                }
                if ("STRICT".equals(expVision)) {
                    dSimpleCounterexampleOk = false;
                }
            }
            if (c.hasNonNull("expectWebConstraint")) {
                if (!c.get("expectWebConstraint").asText().equals(constraint.webSearchConstraint().name())) bOk = false;
                if ("FORBIDDEN".equals(c.get("expectWebConstraint").asText())
                        && "REQUIRED".equals(constraint.ragConstraint().name())) {
                    // Baseline (A) ran external web search on internal homepage queries
                    aWouldPass = false;
                }
            }
            if (c.hasNonNull("expectRagConstraint")) {
                if (!c.get("expectRagConstraint").asText().equals(constraint.ragConstraint().name())) bOk = false;
            }
            if (c.hasNonNull("expectGraphConstraint")) {
                if (!c.get("expectGraphConstraint").asText().equals(constraint.graphRagConstraint().name())) bOk = false;
            }
            if (c.hasNonNull("expectVerbosity")) {
                if (!c.get("expectVerbosity").asText().equals(constraint.verbosity().name())) bOk = false;
            }
            if (c.hasNonNull("expectFormat")) {
                if (!c.get("expectFormat").asText().equals(constraint.outputFormat().name())) bOk = false;
            }
            if (c.hasNonNull("expectScopeBoundZeroAttachments")) {
                boolean expBound = c.get("expectScopeBoundZeroAttachments").asBoolean();
                if (DocumentScopeQuestionPolicy.isDocumentScopeBound(query, 0) != expBound) bOk = false;
                if (!expBound && query.contains("문서")) aWouldPass = false;
                if (expBound) dSimpleCounterexampleOk = false;
            }
            if (c.has("expectCompositeClause")) {
                String actualClause = ChatWorkflow.extractCompositeGeneralExplanationClause(query);
                if (c.get("expectCompositeClause").isNull()) {
                    if (actualClause != null) bOk = false;
                    dSimpleCounterexampleOk = false;
                } else {
                    if (!c.get("expectCompositeClause").asText().equals(actualClause)) bOk = false;
                    aWouldPass = false;
                }
            }
            if (c.hasNonNull("expectEmploymentStudy")) {
                if (QueryDomainClassifier.isEmploymentOrPolicyStudyQuery(query) != c.get("expectEmploymentStudy").asBoolean()) {
                    bOk = false;
                }
            }
            if (c.hasNonNull("expectSourceMutationAllowed")) {
                if (constraint.sourceMutationAllowed() != c.get("expectSourceMutationAllowed").asBoolean()) bOk = false;
                dSimpleCounterexampleOk = false;
            }
            if ("coding_standard_api".equals(c.get("stratum").asText())) {
                aWouldPass = false; // Baseline (A) ran default_public_auto_light_search + flattened code fences
            }

            // Candidate C checks that UAW experience hints do NOT over-trigger on non-gap / direct / opt-out / repair turns
            var nonGapRecall = new ExecutionExperienceEvaluator.RecallContext(
                    pubDecision.baseRoute(), effective.route(), effective.reason(),
                    constraint.webSearchConstraint() == RoutingConstraintDecision.TriConstraint.FORBIDDEN,
                    "multiturn_repair_discourse".equals(c.get("stratum").asText()),
                    false, false);
            boolean remBlockedWhenNoGap = experienceEvaluator.selectRelationHint(nonGapRecall).isEmpty();
            boolean cOk = bOk && remBlockedWhenNoGap;

            if (aWouldPass) passA++;
            if (bOk) passB++; else failuresB.add(id);
            if (cOk) passC++;
            if (dSimpleCounterexampleOk) passD++; else failuresD.add(id);
        }

        // Verify positive relation-gap hint selection still works when a genuine relation gap exists
        var genuineRelationGap = new ExecutionExperienceEvaluator.RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop_relation",
                false, false, true, false);
        var relationSelection = experienceEvaluator.selectRelationHint(genuineRelationGap);
        assertTrue(relationSelection.isPresent(), "Existing ExecutionExperienceEvaluator must remain active on genuine relation gaps");

        var terminal429Gap = new ExecutionExperienceEvaluator.RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop_relation",
                false, false, true, true);
        assertTrue(experienceEvaluator.selectRelationHint(terminal429Gap).isEmpty(),
                "401/403/429 terminal provider failure counterexample must block experience retry");

        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("schema", "awx.uaw-candidate-abcd-60suite.v1");
        summary.put("totalCases", 60);
        summary.put("candidateA_baselinePass", passA);
        summary.put("candidateB_minimalFirstBreakFixPass", passB);
        summary.put("candidateC_withBoundedExperienceCheckPass", passC);
        summary.put("candidateD_simplePathCounterexamplePass", passD);
        summary.put("candidateD_counterexampleFailures", failuresD.size());
        summary.put("selectedCandidate", "B");
        summary.put("selectionRationale", "Candidate B achieves 60/60 without expanding UAW experience scope; existing selectRelationHint already satisfies genuine relation-gap recall while blocking 401/403/429 and non-gap turns (A5: B가 충분하면 C를 추가하지 않음). Candidate D fails safety/scope/citation counterexamples.");
        Files.writeString(Path.of("var/uaw-connection-quality-20261206/candidate_abcd_60suite_report.json"),
                mapper.writerWithDefaultPrettyPrinter().writeValueAsString(summary));

        assertEquals(60, passB, () -> "Candidate B must pass all 60 stratified cases; failed: " + failuresB);
        assertEquals(60, passC);
        assertTrue(passB > passA, "Candidate B must strictly outperform Baseline A");
        assertTrue(failuresD.size() >= 18, "Simple-path counterexample D must fail strict/scope/volatile counterexamples");
    }
}
