package com.example.lms.service.rag;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.plan.PlanHintApplier;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatService;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.DefaultResourceLoader;
import org.springframework.test.util.ReflectionTestUtils;

import java.lang.reflect.Method;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.function.BiFunction;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class AttributionNaturalQueryTest {
    @Test
    void compactAttachmentQuestionKeepsOperationAndDiscardsOnlyLayout() {
        var local = List.of(Document.from("반복 요청을 받은 대기열에 같은 원소가 이미 포함된 경우 다시 추가하면 대기열은 그대로 유지되며 offer의 결과는 false이다.",
                Metadata.from(Map.of("source", "attachment",
                        "sourceId", "attachment:00000000-0000-0000-0000-000000000004",
                        "sourceRevision", 1L, "displayName", "queue.txt",
                        "documentRole", "reference", "locator", "line 1"))));
        String q = "검색 없이 첨부 파일만 보고, 처음 원소 수가 0인 대기열에 같은 값을 두 번 넣은 뒤 두 번째 offer의 반환값과 최종 원소 개수를 알려 줘. "
                + "result=값, total=숫자 형식(단위 없이 정수로 표기) 한 줄과 출처 표시를 남겨 줘.";
        assertEquals(1, serviceWithThreshold(0.20).promoteForPromptDetailed(q, List.of(), List.of(), local,
                QueryDomain.GENERAL, false, true).evidence().size());
    }

    @Test
    void unversionedJavaMethodCanSelectTheBaselineButNotOverrideTheRequestedScope() {
        String query = "Java 공식 문서에서 Stream.toList()의 결과에 원소를 추가해도 되는지 출처와 함께 설명해 줘.";
        var source = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(query);
        org.junit.jupiter.api.Assertions.assertNotNull(source);
        assertTrue(source.matches("https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/stream/Stream.html"));
        for (String other : List.of("Stream.toList() official API", "Java 최신 버전 Stream.toList() 공식 문서",
                "Java Stream.toList() and List.add() official API", "Java Stream.toList() official API for version 21",
                "Java Stream.toList() 공식 문서 두 개를 비교해 줘.",
                "공식 Java Stream.toList() 문서, 오라클 제외하고 알려 줘.",
                "Official Java Stream.toList() documentation except Oracle.")) {
            assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(other), other);
        }
    }

    @Test
    void fetchedApiDeclarationSurvivesOnlyWithTheSelectedPublisherAndEdition() {
        String question = "Java 17 Stream.toList()가 돌려준 객체의 변경 제약을 공식 문서에서 확인해 줘.";
        String page = "https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/stream/Stream.html";
        String body = "toList default List<T> toList() The returned List is unmodifiable.";
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        TraceStore.put("web.origin.fetchOutcome", "FETCHED");
        TraceStore.putInternal("web.origin.boundLocator", com.example.lms.util.HashUtil.sha256(page));
        var admitted = service.promoteForPromptDetailed(question, List.of(webDoc(page, body)),
                List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(1, admitted.webCandidateCount());
        assertEquals(1, admitted.webCitableLocatorCount());
        assertEquals(List.of(page), admitted.evidence().stream().map(RagEvidenceMetadata::source).toList());
        var missing = service.promoteForPromptDetailed(question,
                List.of(Content.from(TextSegment.from(body))), List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(0, missing.webCitableLocatorCount());
        assertEquals(RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR, missing.reason());
        assertTrue(missing.evidence().isEmpty());
        for (String other : List.of(page.replace("/17/", "/21/"), page.replace("Stream.html", "IntStream.html"),
                "https://docs.oracle.com/javase/specs/jls/se17/html/jls-4.html")) {
            var rejected = service.promoteForPromptDetailed(question, List.of(webDoc(other, body)),
                    List.of(), List.of(), QueryDomain.GENERAL, false);
            assertTrue(rejected.evidence().isEmpty());
        }
    }

    @Test
    void qualifiedMethodStillIdentifiesItsOwnerWhenTheReturnTypeIsNamed() {
        String q = "Java 17 Stream.toList()가 반환하는 List는 수정 가능한지 공식 문서에서 확인해 줘.";
        var source = com.example.lms.service.rag.extract.RequestedSourceUrl.verificationSource(q);
        org.junit.jupiter.api.Assertions.assertNotNull(source);
        assertEquals("/en/java/javase/17/docs/api/java.base/java/util/stream/Stream.html", source.path());
        assertEquals("toList()", com.example.lms.service.rag.extract.RequestedSourceUrl.requestedDetail(
                java.net.URI.create("https://" + source.host() + source.path()), q));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(q + " List.add()와 비교"));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(
                "Java 17 Stream.toList()와 List의 공식 API를 비교해 줘."));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(
                "Java 17 Stream.toList()가 반환하는 List.add()의 공식 API"));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(q + " Java 21과 비교"));
    }

    @Test
    void aSecondEditionOrComparisonKeepsTheMultiDocumentRoute() {
        String q = "Java 17 Stream.toList() returns a List. ";
        var single = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(q + "Check the official API for JDK 17.");
        org.junit.jupiter.api.Assertions.assertNotNull(single);
        for (String suffix : List.of("Check the official API for JDK 21.", "Compare their official API contracts.",
                "Check the official API for JDK 17.0.2.")) {
            assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(q + suffix));
        }
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(
                "Java 17.0.2 Stream.toList() official API"));
    }

    @Test
    void fetchedMethodNeedsTheSelectedEditionAndAnActualMethodExcerpt() {
        String q = "Java 21 TreeSet에서 중복 값을 허용하는지 공식 API 근거로 알려 줘.";
        String url = "https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/TreeSet.html";
        var one = List.of(webDoc(url, "add public boolean add(E e) Adds the specified element if not already present."));
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        TraceStore.put("web.origin.fetchOutcome", "FETCHED");
        TraceStore.putInternal("web.origin.boundLocator", com.example.lms.util.HashUtil.sha256(url));
        assertEquals(1, service.promoteForPromptDetailed(q, one, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence().size());
        assertTrue(service.promoteForPromptDetailed(q, List.of(webDoc(url, "remove public boolean remove(Object o)")),
                List.of(), List.of(), QueryDomain.GENERAL, false).evidence().isEmpty());
        TraceStore.putInternal("web.origin.boundLocator", com.example.lms.util.HashUtil.sha256(url + "/wrong"));
        assertTrue(service.promoteForPromptDetailed(q, one, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence().isEmpty());
    }

    @Test
    void attachmentOutputLabelsAreSeparateFromTheFactsBeingRequested() {
        var local = List.of(Document.from("장치에서 같은 신호를 다시 보내면 push의 결과는 false이고 대기열은 그대로이다.",
                Metadata.from(Map.of("source", "attachment",
                        "sourceId", "attachment:00000000-0000-0000-0000-000000000003",
                        "sourceRevision", 1L, "displayName", "queue.txt",
                        "documentRole", "reference", "locator", "line 1"))));
        String q = "검색 없이 첨부 파일만 보고, 같은 신호를 두 번 보내면 push의 결과와 대기열 길이를 알려 줘. "
                + "flag=값, length=숫자 형식(단위 없이 정수로 표기) 한 줄과 출처 표시를 남겨 줘.";
        var gate = serviceWithThreshold(0.30);
        assertEquals(1, gate.promoteForPromptDetailed(q, List.of(), List.of(), local,
                QueryDomain.GENERAL, false, true).evidence().size());
        assertTrue(gate.promoteForPromptDetailed(q.replace("같은 신호를 두 번 보내면 push의 결과와 대기열 길이",
                "냉각 장치 출하 날짜별 공장별 일련번호"), List.of(), List.of(), local,
                QueryDomain.GENERAL, false, true).evidence().isEmpty());
    }

    @Test
    void singleNormativePageRespectsExplicitRequirementsAndAutomaticPlanDefaults() {
        String q = "Java 21 ArrayDeque 공식 API 문서에서 null 허용 여부를 확인해 줘.";
        var one = List.of(webDoc("https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/ArrayDeque.html",
                "Java 21 ArrayDeque 공식 API 문서. Null elements are prohibited."));
        var guard = GuardContext.defaultContext();
        var plans = new PlanHintApplier(new DefaultResourceLoader());
        plans.applyToGuardContext(plans.load("safe"), guard);
        GuardContextHolder.set(guard);
        TraceStore.putInternal("chat.plan.autoSelectedDefault", true);
        assertEquals(2, guard.getMinCitations());
        assertEquals(1, service.promoteForPromptDetailed(q, one, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence().size());
        assertTrue(service.promoteForPromptDetailed(q + " 독립 출처 두 곳으로 교차 검증해 줘.",
                one, List.of(), List.of(), QueryDomain.GENERAL, false).evidence().isEmpty());
        TraceStore.putInternal("chat.plan.autoSelectedDefault", false);
        assertTrue(service.promoteForPromptDetailed(q, one, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence().isEmpty());
        TraceStore.putInternal("chat.plan.autoSelectedDefault", true);
        guard.setMinCitations(2);
        assertTrue(service.promoteForPromptDetailed(q, one, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence().isEmpty());
    }

    private RagEvidenceAttributionService service;

    @BeforeEach
    void setUp() {
        service = serviceWithThreshold(0.30);
    }

    @AfterEach
    void clearGuard() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    private static RagEvidenceAttributionService serviceWithThreshold(double threshold) {
        return new RagEvidenceAttributionService(gateWithThreshold(threshold), new CitationGate(false), null);
    }

    private static EvidenceGate gateWithThreshold(double threshold) {
        var gate = new EvidenceGate(threshold, 0.02, 0.60, 0.80, false);
        var profile = new GuardProfileProps();
        profile.setProfile("PROFILE_HEX");
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        return gate;
    }

    @Test
    void koreanStableReleaseKeepsExplicitEnglishVersionForClaimReview() {
        String question = "Atlas 최신 안정 버전과 출시일을 알려 줘";
        String source = "https://example.org/downloads";
        String body = "Atlas 4.2.1 is the latest stable version, released on 9 March 2026.";
        TraceStore.put("rag.dynamic.route", "dynamic");

        var result = service.promoteForPromptDetailed(question, List.of(webDoc(source, body)),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(source), result.evidence().stream().map(RagEvidenceMetadata::source).toList());
        assertTrue(serviceWithThreshold(0.90).promoteForPromptDetailed(question, List.of(webDoc(source, body)),
                List.of(), List.of(), QueryDomain.GENERAL, false).evidence().isEmpty());
    }

    @Test
    void stableReleaseTranslationCannotCombinePassagesOrPromoteUnrelatedVersions() {
        var gate = gateWithThreshold(0.30);
        String query = "atlas 최신 안정 버전 출시일";
        String valid = "Latest stable version: Atlas 4.2.1";
        for (String invalid : List.of("Latest stable version: Atlas 4.2.1-beta",
                "Atlas 4.2.1 is the latest stable version; this claim is false.",
                "Latest stable version: Atlas 4.2.1. This is no longer true.",
                "Incorrect example:\nLatest stable version: Atlas 4.2.1",
                "Atlas 4.2.1 is not the latest stable version", "Atlas 4.2.1\nLatest stable version",
                "Atlas 4.2.1. Latest stable version: Other 5.6", "Latest stable version: AtlasPro 4.2.1",
                "https://example.org/Atlas/4.2.1 Latest stable version", "Atlas 4.2.1 is the latest preview")) {
            assertFalse(gate.hasSufficientCoverage(query, List.of(), List.of(), List.of(invalid),
                    false, QueryDomain.GENERAL), invalid);
        }
        assertFalse(gate.hasSufficientCoverage(query, List.of(), List.of(), List.of(valid, "Atlas archive"),
                false, QueryDomain.GENERAL));
        assertFalse(gate.hasSufficientCoverage(query, List.of(), List.of(), List.of(valid, valid.replace("4.2.1", "4.2.0")),
                false, QueryDomain.GENERAL));
        assertFalse(gate.hasSufficientCoverage(query, List.of(), List.of(valid), List.of(), false, QueryDomain.GENERAL));
        assertFalse(gate.hasSufficientCoverage(query, List.of(), List.of(), List.of(valid), false, QueryDomain.SENSITIVE));
        assertFalse(gate.hasSufficientCoverage(query, List.of(), List.of(), List.of(valid), true, QueryDomain.GENERAL));
        assertFalse(gate.hasSufficientCoverage(query + " 3.7", List.of(), List.of(), List.of(valid), false, QueryDomain.GENERAL));
        assertTrue(gate.hasSufficientCoverage(query, List.of(), List.of(), List.of(valid), false, QueryDomain.GENERAL));
    }

    @Test
    void technicalFeatureHeadingsRequireTheSameSubjectAndTwoBoundPassages() {
        requireTwoSources();
        String question = "Atlas4j의 주요 특징은 무엇인가요?";
        var first = webDoc("https://example.org/guide", "Atlas4j features include streaming and batching.");
        var second = webDoc("https://example.net/docs", "Key features of Atlas4j include streaming.");
        for (boolean priorTurn : List.of(false, true)) {
            var result = service.promoteForPromptDetailed(question, List.of(first, second),
                    List.of(), List.of(), QueryDomain.GENERAL, priorTurn);
            assertEquals(2, result.evidence().size());
        }
        for (String text : List.of("Features of Other4j. Atlas4j is unrelated.", "Atlas4jPro features include batching.",
                "Atlas4j\nFeatures of another library.", "https://example.net/Atlas4j/features",
                "The library Atlas4j is listed. Other features include batching.")) {
            var other = webDoc("https://example.net/docs", text);
            assertTrue(service.promoteForPromptDetailed(question, List.of(first, other),
                    List.of(), List.of(), QueryDomain.GENERAL, false).evidence().isEmpty(), text);
        }
        var noDetails = List.of(webDoc("https://example.org/guide", "Atlas4j features are unknown."),
                webDoc("https://example.net/docs", "Features of Atlas4j are undocumented."));
        assertTrue(service.promoteForPromptDetailed(question, noDetails, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence().isEmpty());
        assertTrue(serviceWithThreshold(0.99).promoteForPromptDetailed(question, List.of(first, second),
                List.of(), List.of(), QueryDomain.GENERAL, false).evidence().isEmpty());
        for (String constrained : List.of(question + " site:example.org", question + " 2.1", question + " 한국어 자료만")) {
            assertTrue(service.promoteForPromptDetailed(constrained, List.of(first, second),
                    List.of(), List.of(), QueryDomain.GENERAL, false).evidence().isEmpty());
        }
        GuardContextHolder.get().setHighRiskQuery(true);
        assertTrue(service.promoteForPromptDetailed(question, List.of(first, second),
                List.of(), List.of(), QueryDomain.GENERAL, false).evidence().isEmpty());
    }

    @Test
    void naturalComparativeNoiseDoesNotDropMixedLaneEvidence() {
        String question = "베스나랑 스커크 중에서 누가 더 쌤인지 진짜 궁금한데 알려주라";
        Content web = contentWithMetadata("https://example.org/lore/compare",
                "베스나는 스커크와 함께 쓸 때 더 강하다.", Map.of("url", "https://example.org/lore/compare"));
        Content vector = contentWithMetadata("vector-anchor",
                "스커크는 베스나와 견줄 만한 픽이다.", Map.of("filePath", "lore/vector-compare.md"));
        Document local = Document.from("원신 픽업에서는 베스나와 스커크가 함께 언급된다.",
                Metadata.from(Map.of("filePath", "lore/local-compare.md")));

        var result = service.promoteForPromptDetailed(question, List.of(web), List.of(vector), List.of(local),
                QueryDomain.GENERAL, false);

        assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, result.status());
        assertTrue(result.evidence().stream().anyMatch(item -> "WEB".equals(item.kind())));
        assertTrue(result.evidence().stream().anyMatch(item -> "VECTOR".equals(item.kind())));
        assertTrue(result.evidence().stream().anyMatch(item -> "LOCAL_DOC".equals(item.kind())));
    }

    @Test
    void recentKoreanFeatureQueryKeepsExactEnglishPublisherReleaseNotes() {
        String question = "언리얼 엔진에서 우선순위별로 꽤 괜찮은 기능이 무엇인가요? 최근 나온 것으로요.";
        String announcement = "https://www.unrealengine.com/news/unreal-engine-5-8-is-now-available";
        String documentation = "https://dev.epicgames.com/documentation/unreal-engine/unreal-engine-5-8-release-notes";
        String wrongVersion = documentation.replace("5-8-release-notes", "5-7-release-notes");
        String mirror = documentation.replace("dev.epicgames.com", "dev.epicgames.example.org");
        String passage = "Title: Unreal Engine 5.8 Release Notes\n\n"
                + "Iris is production-ready and uses a replication system for networked games.";
        Content old = webDoc(announcement, "언리얼 엔진 5.8은 최근 나온 월드 빌딩과 식생 제작 기능을 제공합니다.");
        TraceStore.put("rag.dynamic.route", "dynamic");

        var result = serviceWithThreshold(0.20).promoteForPromptDetailed(question,
                List.of(old, webDoc(mirror, passage), webDoc(wrongVersion, passage), webDoc(documentation, passage)),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of("W1", "W4"), result.evidence().stream().map(RagEvidenceMetadata::marker).toList());
        assertEquals(List.of(announcement, documentation),
                result.evidence().stream().map(RagEvidenceMetadata::source).toList());
        assertFalse(com.example.lms.service.rag.auth.DomainProfileLoader.matchesLocalizedReleaseDocumentation(
                "다른 엔진의 최근 기능을 알려 주세요", documentation, passage));

        String pinnedVersion = "언리얼 엔진 5.6에서 최근 나온 기능 중 무엇을 먼저 추천하나요?";
        var pinned = serviceWithThreshold(0.20).promoteForPromptDetailed(pinnedVersion,
                List.of(webDoc(announcement.replace("5-8", "5-6"), "언리얼 엔진 5.6에서 최근 나온 기능과 추천 기준입니다."),
                        webDoc(documentation, passage)),
                List.of(), List.of(), QueryDomain.GENERAL, false);
        assertFalse(pinned.evidence().stream().anyMatch(item -> documentation.equals(item.source())));
    }

    @Test
    void priorTurnNasaMissionSurvivesParticlesAndKeepsOnlyMatchingOfficialSource() {
        String question = "NASA의 아르테미스 I 임무, 목적이 뭐야? NASA 공식 출처 알려줘.";
        String support = "NASA used Artemis I to test the Orion spacecraft before crewed flights.";
        Content correct = webDoc("https://www.nasa.gov/mission/artemis-i/", support);
        Content wrongMission = webDoc("https://www.nasa.gov/mission/artemis-ii/",
                "NASA used Artemis II for a crewed lunar flight.");
        Content spoofed = webDoc("https://nasa.gov.example.org/mission/artemis-i/", support);

        var evidence = service.priorTurnCitableEvidence(question, List.of(wrongMission, spoofed, correct));

        assertEquals(List.of("https://www.nasa.gov/mission/artemis-i/"),
                evidence.stream().map(RagEvidenceMetadata::source).toList());
    }

    @Test
    void colloquialVersionedCitationRequestKeepsTheExactOfficialPassageOnly() {
        String question = "Spring Boot 3.3 마지막 오픈소스 패치 버전이 뭐야? 공식 원문 링크 좀 알려줘.";
        String official = "https://spring.io/blog/2025/06/19/spring-boot-3-3-13-available-now/";
        String passage = "Spring Boot 3.3.13 marks the end of open source support for Spring Boot 3.3.x.";
        Content correct = webDoc(official, passage);
        Content wrongVersion = webDoc("https://spring.io/blog/boot-4-0", "Spring Boot 4.0.1 is available now.");
        Content samePassageOnUnsafeHost = webDoc("https://chat.internal/blog/spring-boot", passage);

        var result = serviceWithThreshold(0.20).promoteForPromptDetailed(question,
                List.of(wrongVersion, samePassageOnUnsafeHost, correct), List.of(), List.of(),
                QueryDomain.GENERAL, false);

        assertEquals(List.of(official), result.evidence().stream().map(RagEvidenceMetadata::source).toList());
    }

    @Test
    void versionedCitationRequestAbstainsWhenOnlyWrongVersionIsAvailable() {
        String question = "Spring Boot 3.3 뭐임 진짜 궁금한데？ 원문도 좀 알려주라.";
        Content wrongVersion = webDoc("https://spring.io/blog/boot-4-0", "Spring Boot 4.0.1 is available now.");

        var result = serviceWithThreshold(0.30).promoteForPromptDetailed(question,
                List.of(wrongVersion), List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY, result.status());
        assertEquals(List.of(), result.evidence());
    }

    @Test
    void explicitKoreanLatinPairsCoverDistinctGroupsAndKeepExactMarkers() {
        requireTwoSources();
        for (var lookup : Map.of("젯슨(Jetson) 오린(Orin)", "Jetson Orin",
                "앤스로픽(Anthropic) 클로드(Claude)", "Anthropic Claude").entrySet()) {
            String primary = "https://example.org/spec";
            String second = "https://example.net/independent";
            var result = serviceWithThreshold(0.55).promoteForPromptDetailed(lookup.getKey(), List.of(
                    webDoc("https://example.org/unrelated", "An unrelated topic"),
                    webDoc(primary, lookup.getValue() + " product definition."),
                    webDoc(second, lookup.getValue() + " independent description.")),
                    List.of(), List.of(), QueryDomain.GENERAL, false);

            assertEquals(List.of("W2", "W3"), result.evidence().stream().map(RagEvidenceMetadata::marker).toList());
            assertEquals(List.of(primary, second), result.evidence().stream().map(RagEvidenceMetadata::source).toList());
        }
    }

    @Test
    void repeatsAcrossFormsOrLinesCannotSubstituteForIndependentGroupsOrSources() {
        requireTwoSources();
        var gate = serviceWithThreshold(0.55);
        String question = "젯슨(Jetson) 오린(Orin)";
        String url = "https://example.org/spec";
        for (String text : List.of("젯슨 Jetson and other details.", "Jetson details.\nOrin specifications.",
                "Jetsonic Orin", "Jetson Xavier")) {
            var result = gate.promoteForPromptDetailed(question,
                    List.of(webDoc(url, text), webDoc("https://example.net/other", text)),
                    List.of(), List.of(), QueryDomain.GENERAL, false);
            assertEquals(List.of(), result.evidence(), text);
        }

        var duplicates = gate.promoteForPromptDetailed(question,
                List.of(webDoc(url, "Jetson Orin overview."), webDoc(url + "#details", "Jetson Orin details.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, duplicates.reason());
    }

    @Test
    void ambiguousOrAbsentAssociationAndNonWebOrSensitiveInputsKeepBaseline() {
        requireTwoSources();
        var gate = serviceWithThreshold(0.55);
        String question = "젯슨(Jetson) 오린(Orin)";
        var english = List.of(webDoc("https://example.org/spec", "Jetson Orin documentation."),
                webDoc("https://example.net/related", "Jetson Orin reference."));
        for (String invalid : List.of("젯슨 오린", "젯슨(Jetson) 오린(Jetson)", "젯슨(Jetson) 젯슨(Orin) 오린")) {
            assertEquals(List.of(), gate.promoteForPromptDetailed(invalid, english, List.of(), List.of(),
                    QueryDomain.GENERAL, false).evidence());
        }
        assertEquals(List.of(), gate.promoteForPromptDetailed(question, List.of(), english, List.of(),
                QueryDomain.GENERAL, false).evidence());
        GuardContextHolder.get().setHighRiskQuery(true);
        assertEquals(List.of(), gate.promoteForPromptDetailed(question, english, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence());
    }

    @Test
    void rejectedAliasesCannotAdmitAnUnrelatedLocatorUsingCoverageFromOtherDocuments() {
        requireTwoSources();
        TraceStore.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        var gate = serviceWithThreshold(0.55);
        var web = List.of(webDoc("https://example.org/spec", "젯슨 오린 공식 명세."),
                webDoc("https://example.net/related", "젯슨 오린 제품 설명."),
                webDoc("https://example.edu/unrelated", "Jetson monitors the municipal weather dashboard."));
        var baseline = gate.promoteForPromptDetailed("젯슨 젯슨 오린", web, List.of(), List.of(),
                QueryDomain.GENERAL, false);
        var rejected = gate.promoteForPromptDetailed("젯슨(Jetson) 젯슨(Orin) 오린", web, List.of(), List.of(),
                QueryDomain.GENERAL, false);

        assertEquals(2, baseline.evidence().size());
        assertEquals(baseline.evidence(), rejected.evidence());
    }

    @Test
    void rejectedAliasesCannotRemoveTheRequestedOfficialSourceFilter() {
        requireTwoSources();
        TraceStore.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        String statement = "업체 official source confirms the release.";
        var result = service.promoteForPromptDetailed("업체(OpenAI) 업체(Anthropic) official source",
                List.of(webDoc("https://developers.openai.com/api/docs/models", statement),
                        webDoc("https://example.net/first", statement),
                        webDoc("https://example.org/second", statement)),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(), result.evidence());
        assertEquals(1, TraceStore.get("rag.evidence.promotion.namedOfficialFilteredCount"));
    }

    @Test
    void koreanCoverageFromAnUnboundPassageCannotPromoteUnrelatedLocators() {
        requireTwoSources();
        var result = serviceWithThreshold(0.55).promoteForPromptDetailed("젯슨(Jetson) 오린(Orin)", List.of(
                Content.from("젯슨 오린"), webDoc("https://example.org/one", "A different subject."),
                webDoc("https://example.net/two", "An unrelated source.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(), result.evidence());
    }

    @Test
    void dynamicIdentityCoverageKeepsOnlyTheCompleteKoreanNameWithEitherSpacing() {
        requireTwoSources();
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        String first = "https://example.org/overview";
        String second = "https://example.net/facility";
        var web = List.of(
                webDoc(first, "별빛 시민회관은 문화 행사 장소입니다."),
                webDoc(second, "별빛 시민회관은 시민을 위한 시설입니다."),
                webDoc("https://example.edu/unrelated", "별빛 전망대와 다른 지역 시민회관이 행사에 참여합니다."),
                webDoc("https://example.com/longer", "별빛시민회관길은 도로 이름입니다."),
                webDoc("https://example.edu/fragmented", "별빛 https://example.org/link 시민회관"),
                Content.from("별빛시민회관은 문화 행사 장소입니다."));

        for (String question : List.of("별빛시민회관이 뭐냐?", "별빛 시민회관이 뭐냐?")) {
            var result = service.promoteForPromptDetailed(question, web, List.of(), List.of(), QueryDomain.GENERAL, false);
            assertEquals(5, result.webCitableLocatorCount());
            assertEquals(List.of(first, second), result.evidence().stream().map(RagEvidenceMetadata::source).toList());
        }
    }

    @Test
    void dynamicIdentityCoverageKeepsExactNameAcrossSingleSyllableSpacing() {
        requireTwoSources();
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        String first = "https://example.org/repertoire";
        String second = "https://example.net/catalog";
        var web = List.of(
                webDoc(first, "푸른 밤 극장(Blue Night Theatre)은 실내 공연을 여는 극장입니다."),
                webDoc(second, "푸른밤극장은 소규모 연극을 상연합니다."),
                webDoc("https://example.edu/guide", "푸른 전망대와 다른 지역의 극장이 별도 시설입니다."));

        for (String question : List.of("푸른밤극장이 뭐냐?", "푸른 밤 극장이 뭐냐?")) {
            var result = service.promoteForPromptDetailed(question, web, List.of(), List.of(),
                    QueryDomain.GENERAL, false);

            assertEquals(3, result.webCitableLocatorCount(), question);
            assertEquals(List.of(first, second), result.evidence().stream().map(RagEvidenceMetadata::source).toList(),
                    question);
        }
    }

    @Test
    void detachedParticleResolvesOnlyTheWholeTitleInSourceBodies() {
        requireTwoSources();
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        String first = "https://example.org/repertoire";
        String second = "https://example.net/catalog";
        var web = List.of(
                webDoc(first, "흰 구름 마을은 어린이 소설입니다."),
                webDoc(second, "흰구름마을은 시골에서 벌어진 일을 다룹니다."),
                webDoc("https://example.edu/guide", "흰 구름 전망대와 인근 마을은 다른 장소입니다."));

        for (String question : List.of("흰 구름 마을이 뭐야?", "흰 구름 마을 이 뭐야?", "흰구름마을 은 뭐야?")) {
            var result = service.promoteForPromptDetailed(question, web, List.of(), List.of(),
                    QueryDomain.GENERAL, false);
            assertEquals(List.of(first, second), result.evidence().stream().map(RagEvidenceMetadata::source).toList(),
                    question);
        }
        var typo = service.promoteForPromptDetailed("흰 구룬 마을 이 뭐야?", web, List.of(), List.of(),
                QueryDomain.GENERAL, false);
        assertEquals(List.of(), typo.evidence());
    }

    @Test
    void detachedParticleDoesNotChooseBetweenTwoDocumentedTitles() {
        requireTwoSources();
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        String question = "흰 구름 마을 이 뭐야?";
        var shortTitle = List.of(webDoc("https://example.org/novel", "흰 구름 마을은 어린이 소설입니다."),
                webDoc("https://example.net/novel", "흰구름마을은 시골 마을을 배경으로 합니다."));
        var literalTitle = List.of(webDoc("https://example.org/film", "‘흰 구름 마을 이’는 단편 영화입니다."),
                webDoc("https://example.net/film", "단편 영화 ‘흰 구름 마을 이’가 상영됩니다."));
        var mixed = java.util.stream.Stream.concat(shortTitle.stream(), literalTitle.stream()).toList();

        var literal = service.promoteForPromptDetailed(question, literalTitle, List.of(), List.of(),
                QueryDomain.GENERAL, false);
        assertEquals(2, literal.evidence().size());

        var ambiguous = service.promoteForPromptDetailed(question, mixed, List.of(), List.of(),
                QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED, ambiguous.reason());
        assertEquals(List.of(), ambiguous.evidence());
    }

    @Test
    void detachedParticleDoesNotMistakeAStandaloneCompactTitleForTheShorterTitle() {
        requireTwoSources();
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        String question = "흰 구름 마을 이 뭐야?";
        var films = List.of(webDoc("https://example.org/film", "흰 구름 마을이\n단편 영화 소개입니다."),
                webDoc("https://example.net/film", "흰구름마을이\n단편 영화 상영 정보입니다."));
        var books = List.of(webDoc("https://example.org/novel", "흰 구름 마을이 주 무대인 어린이 소설입니다."),
                webDoc("https://example.net/novel", "흰구름마을은 시골 마을을 배경으로 합니다."));

        var literal = service.promoteForPromptDetailed(question, films, List.of(), List.of(),
                QueryDomain.GENERAL, false);
        assertEquals(List.of("https://example.org/film", "https://example.net/film"),
                literal.evidence().stream().map(RagEvidenceMetadata::source).toList());

        var mixed = java.util.stream.Stream.concat(films.stream(), books.stream()).toList();
        var ambiguous = service.promoteForPromptDetailed(question, mixed, List.of(), List.of(),
                QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED, ambiguous.reason());
        assertEquals(List.of(), ambiguous.evidence());
    }

    @Test
    void dynamicIdentityRejectionRemainsDistinctFromMissingWebLocators() {
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        var coverage = mock(EvidenceGate.class);
        when(coverage.hasSufficientCoverage("별빛시민회관", List.of(), List.of(), List.of(),
                false, QueryDomain.GENERAL)).thenReturn(true);
        var attribution = new RagEvidenceAttributionService(coverage, new CitationGate(false), null);
        String question = "별빛 시민회관이 뭐냐?";
        var wrongEntities = List.of(
                webDoc("https://example.org/center", "Starlight Science Center hosts workshops."),
                webDoc("https://example.net/road", "별빛시민회관길은 도로 이름입니다."));

        var rejected = attribution.promoteForPromptDetailed(question, wrongEntities, List.of(), List.of(),
                QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY, rejected.status());
        assertEquals(2, rejected.webCitableLocatorCount());
        assertEquals(RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED, rejected.reason());
        assertEquals(List.of(), rejected.evidence());

        var noLocator = attribution.promoteForPromptDetailed(question, List.of(), List.of(), List.of(),
                QueryDomain.GENERAL, false);
        assertEquals(0, noLocator.webCitableLocatorCount());
        assertEquals(RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR, noLocator.reason());
    }

    @Test
    void punctuationCannotReuseOneOccurrenceAcrossTwoAnchorGroups() {
        var result = serviceWithThreshold(0.55).promoteForPromptDetailed("젯슨(Jetson) Jetson.Jetson",
                List.of(webDoc("https://example.org/spec", "Jetson is described in the specification.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(), result.evidence());
        for (String anchors : List.of("젯슨 jetson.jetson", "젯슨 jetsonic")) {
            assertFalse(gateWithThreshold(0.55).hasSufficientExplicitWebCoverage(
                    anchors, List.of("Jetson specification."),
                    Map.of("젯슨", java.util.regex.Pattern.compile("(?i)\\bJetson\\b"))));
        }
    }

    @Test
    void unicodeCaseFoldingCannotReuseOneWordAsAnAsciiAliasAndStandaloneAnchor() {
        var result = serviceWithThreshold(0.55).promoteForPromptDetailed("스팀(Steam) Team",
                List.of(webDoc("https://example.org/spec", "\u017fteam specification.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(), result.evidence());
    }

    @Test
    void officialApiClassRequiresSingleEditionAndExactOracleLocation() {
        String q = "Java 17 HashSet은 중복을 허용하나요? Oracle Java 17 공식 API 문서를 찾아 주세요.";
        String url = "https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/HashSet.html";
        var source = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(q);
        org.junit.jupiter.api.Assertions.assertNotNull(source);
        assertTrue(source.matches(url + "#add(E)"));
        assertFalse(source.matches(url.replace("/17/", "/21/")));
        assertFalse(source.matches(url.replace("HashSet", "TreeSet")));
        assertFalse(source.matches(url.replace("oracle.com", "oracle.com.example.org")));
        assertFalse(source.matches(url.replace("https:", "http:")));
        assertFalse(source.matches(url.replace("docs.oracle.com", "user@docs.oracle.com")));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(q + " Java 21과 비교"));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(q + " ArrayList도 비교"));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource("Java 17 HashSet 예시"));
        assertEquals(null, com.example.lms.util.QueryTypeHeuristics.javaOfficialSource("Java 17 HashSet API 사용 예시"));
        var list = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource("Oracle JDK 21 java.util.ArrayList API documentation");
        org.junit.jupiter.api.Assertions.assertNotNull(list);
        assertTrue(list.matches(url.replace("HashSet", "ArrayList").replace("/17/", "/21/")));
        requireTwoSources();
        var one = List.of(webDoc(url, "Java 17 HashSet API 문서의 중복 원소와 추가 규칙"));
        var held = service.promoteForPromptDetailed(q, one, List.of(), List.of(), QueryDomain.GENERAL, false);
        assertTrue(held.evidence().isEmpty());
    }

    @Test
    void javaOfficialDocumentPreservesExplicitCitationMinimum() {
        String question = "OpenJDK JEP 444 Virtual Threads";
        String url = "https://openjdk.org/jeps/444";
        var web = List.of(webDoc(url, "OpenJDK JEP 444 Virtual Threads describes virtual threads."));

        var allowed = service.promoteForPromptDetailed(question, web, List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(List.of(url), allowed.evidence().stream().map(RagEvidenceMetadata::source).toList());

        requireTwoSources();
        var held = service.promoteForPromptDetailed(question, web, List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, held.reason());
        assertEquals(List.of(), held.evidence());
    }

    @Test
    void scopedAttachmentCoverageExcludesASeparateQuotationInstruction() {
        String question = "첨부한 문서에 따르면 Atlas 테스트 센서의 샘플링 간격은 몇 밀리초인가요? 근거 문장을 짧게 인용해 주세요.";
        var local = List.of(Document.from(
                "Fictional instrument acceptance record\nThe Atlas test sensor sampling interval is 47 milliseconds.",
                Metadata.from(Map.of("source", "attachment",
                        "sourceId", "attachment:00000000-0000-0000-0000-000000000001",
                        "sourceRevision", 1L, "displayName", "calibration.txt",
                        "documentRole", "reference", "locator", "line 2"))));
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        var productGate = serviceWithThreshold(0.20);

        var unrelated = productGate.promoteForPromptDetailed(question.replace("Atlas", "Comet"),
                List.of(), List.of(), local, QueryDomain.GENERAL, false, true);
        assertTrue(unrelated.evidence().isEmpty());
        var unscoped = productGate.promoteForPromptDetailed(question,
                List.of(), List.of(), local, QueryDomain.GENERAL, false, false);
        assertTrue(unscoped.evidence().isEmpty());
        String additionalQuestion = question.replace("인용해 주세요.", "인용하고 스펙트럼 정합성 기준값도 알려 주세요.");
        var mixed = productGate.promoteForPromptDetailed(additionalQuestion,
                List.of(), List.of(), local, QueryDomain.GENERAL, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED, mixed.reason());

        var scoped = productGate.promoteForPromptDetailed(question,
                List.of(), List.of(), local, QueryDomain.GENERAL, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, scoped.status());
        assertEquals(1, scoped.evidence().size());
        assertEquals("D1", scoped.evidence().get(0).marker());

        var vector = contentWithMetadata("unrelated-vector", "The sparrow enclosure uses oak.",
                Map.of("filePath", "fixtures/sparrow.md"));
        var mixedLanes = productGate.promoteForPromptDetailed(question,
                List.of(), List.of(vector), local, QueryDomain.GENERAL, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED, mixedLanes.reason());

        requireTwoSources();
        var corroboration = productGate.promoteForPromptDetailed(question,
                List.of(), List.of(), local, QueryDomain.GENERAL, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, corroboration.reason());

        var guard = GuardContext.defaultContext();
        guard.setUserQuery("두 개의 독립 출처로 확인해 주세요. " + question);
        GuardContextHolder.set(guard);
        var explicitCorroboration = productGate.promoteForPromptDetailed(question,
                List.of(), List.of(), local, QueryDomain.GENERAL, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, explicitCorroboration.reason());
    }

    @Test
    void ownedSingleAttachmentPreservesExplicitCitationMinimum() {
        String question = "Experimental calibration procedure";
        String sourceId = "attachment:00000000-0000-0000-0000-000000000001";
        var local = List.of(Document.from("Experimental calibration procedure calls for a reference sample.",
                Metadata.from(Map.of("source", "attachment", "sourceId", sourceId,
                        "sourceRevision", 1L, "displayName", "calibration.txt",
                        "documentRole", "reference", "locator", "line 1"))));

        var allowed = service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                QueryDomain.STUDY, false, true);
        assertEquals(1, allowed.evidence().size());
        assertEquals(sourceId, allowed.evidence().get(0).attachment().sourceId());

        requireTwoSources();
        var held = service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                QueryDomain.STUDY, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, held.reason());
        assertEquals(List.of(), held.evidence());
    }

    @Test
    void ownedSingleAttachmentDistinguishesPlanDefaultsFromRequiredCitationMinimum() {
        String question = "Experimental calibration procedure";
        String sourceId = "attachment:00000000-0000-0000-0000-000000000001";
        var local = List.of(Document.from("Experimental calibration procedure calls for a reference sample.",
                Metadata.from(Map.of("source", "attachment", "sourceId", sourceId,
                        "sourceRevision", 1L, "displayName", "calibration.txt",
                        "documentRole", "reference", "locator", "line 1"))));
        var applier = new PlanHintApplier(new DefaultResourceLoader());
        var safePlan = applier.load("safe");
        var guard = GuardContext.defaultContext();
        applier.applyToGuardContext(safePlan, guard);
        var secondPassage = Document.from("The experimental calibration procedure records the reference result.",
                Metadata.from(Map.of("source", "attachment", "sourceId", sourceId,
                        "sourceRevision", 1L, "displayName", "calibration.txt",
                        "documentRole", "reference", "locator", "line 4")));
        assertEquals(2, guard.getMinCitations());
        GuardContextHolder.set(guard.copy());
        TraceStore.putInternal("chat.plan.autoSelectedDefault", true);

        var allowed = service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                QueryDomain.STUDY, false, true);
        assertEquals(1, allowed.evidence().size());
        assertEquals(sourceId, allowed.evidence().get(0).attachment().sourceId());

        TraceStore.putInternal("chat.plan.autoSelectedDefault", false);
        var explicitPlan = service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                QueryDomain.STUDY, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, explicitPlan.reason());

        TraceStore.putInternal("chat.plan.autoSelectedDefault", true);
        guard.setMinCitations(2);
        applier.applyToGuardContext(safePlan, guard);
        GuardContextHolder.set(guard.copy());
        var required = service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                QueryDomain.STUDY, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, required.reason());

        var passages = List.of(local.get(0), secondPassage);
        var distinctCitations = service.promoteForPromptDetailed(question, List.of(), List.of(), passages,
                QueryDomain.STUDY, false, true);
        assertEquals(2, distinctCitations.evidence().size());

        // Coverage receives the narrowed lookup. Corroboration applies to the whole request.
        for (String fullQuestion : List.of("Compare at least 2 reputable sources.", "두 개의 독립 출처로 확인해 줘.")) {
            guard.setUserQuery(fullQuestion);
            GuardContextHolder.set(guard.copy());
            var notCorroborated = service.promoteForPromptDetailed(question, List.of(), List.of(), passages,
                    QueryDomain.STUDY, false, true);
            assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                    notCorroborated.reason());
        }
    }

    @Test
    void rawStrictRequestKeepsSafeCitationMinimumWithS1AndDoesNotLeakToAnotherRun() {
        String question = "Experimental calibration procedure";
        String sourceId = "attachment:00000000-0000-0000-0000-000000000001";
        var local = List.of(Document.from("Experimental calibration procedure calls for a reference sample.",
                Metadata.from(Map.of("source", "attachment", "sourceId", sourceId, "sourceRevision", 1L,
                        "displayName", "calibration.txt", "documentRole", "reference", "locator", "line 1"))));
        var guard = GuardContext.defaultContext();
        guard.setMode("S1");
        guard.setHeaderMode("S1");
        var applier = new PlanHintApplier(new DefaultResourceLoader());
        applier.applyToGuardContext(applier.load("safe"), guard);
        GuardContextHolder.set(guard);
        TraceStore.putInternal("chat.plan.autoSelectedDefault", true);

        var workflow = mock(ChatWorkflow.class);
        var chat = new ChatService(workflow);
        var runs = new ChatRunRegistry();
        ReflectionTestUtils.setField(runs, "replayCapacity", 16);
        try {
            for (boolean strict : List.of(true, false)) {
                var request = ChatRequestDto.builder().mode(strict ? "STRICT" : null).build();
                var result = new java.util.concurrent.atomic.AtomicReference<RagEvidenceAttributionService.PromotionResult>();
                when(workflow.continueChat(request, null)).thenAnswer(call -> {
                    result.set(service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                            QueryDomain.STUDY, false, true));
                    return null;
                });
                try (var ignored = ChatRunExecutionContext.bind(runs.beginOrJoin(strict ? 31L : 32L).context())) {
                    chat.continueChat(request, null);
                }
                assertEquals("S1", guard.getHeaderMode());
                assertEquals(strict ? 0 : 1, result.get().evidence().size());
                if (strict) assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                        result.get().reason());
            }
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    private static void requireTwoSources() {
        var guard = GuardContext.defaultContext();
        guard.setMinCitations(2);
        GuardContextHolder.set(guard);
    }

    @Test
    void rerankPreservesBothNaturalComparisonOperandsWhenEncoderReturnsNoise() throws Exception {
        String query = "원신에서 스커크가 쎄냐，\n베스나가 강하냐?";
        Content noiseA = Content.from("unrelated seasonal gardening noise");
        Content noiseB = Content.from("unrelated changelog noise");
        Content noiseC = Content.from("unrelated cooking noise");
        Content skirk = Content.from("스커크는 원신의 캐릭터다.");
        Content besna = Content.from("베스나는 원신에서 비교되는 캐릭터다.");
        List<Content> fused = List.of(noiseA, noiseB, noiseC, skirk, besna);
        List<Content> encoderNoise = List.of(noiseA, noiseB, noiseC);

        var result = runChatRerankStep(query, fused, 3, (backend, onnx) ->
                (CrossEncoderReranker) (q, candidates, topN) -> encoderNoise);
        List<Content> topDocs = topDocs(result);

        assertTrue(topDocs.contains(skirk), "스커크 evidence must survive colloquial comparison rerank");
        assertTrue(topDocs.contains(besna), "베스나 evidence must survive colloquial comparison rerank");
    }

    private static Object runChatRerankStep(String query, List<Content> fused, int keepN,
            BiFunction<String, Boolean, CrossEncoderReranker> selector) throws Exception {
        Class<?> step = Class.forName("com.example.lms.service.ChatRerankStep");
        Method run = Arrays.stream(step.getDeclaredMethods())
                .filter(method -> method.getName().equals("run") && method.getParameterCount() == 11)
                .findFirst()
                .orElseThrow();
        run.setAccessible(true);
        return run.invoke(null, query, fused, true, false, keepN,
                RerankKnobResolver.resolve(Map.of()), signals(), null, Map.of(), selector, true);
    }

    @SuppressWarnings("unchecked")
    private static List<Content> topDocs(Object result) throws Exception {
        Method accessor = result.getClass().getDeclaredMethod("topDocs");
        accessor.setAccessible(true);
        return (List<Content>) accessor.invoke(result);
    }

    private static OrchestrationSignals signals() {
        return new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
    }

    private static Content webDoc(String url, String text) {
        return contentWithMetadata(url, text, Map.of("url", url));
    }

    private static Content contentWithMetadata(String ignoredTitle, String text, Map<String, Object> metadata) {
        return Content.from(TextSegment.from(text, new Metadata(metadata)));
    }
}
