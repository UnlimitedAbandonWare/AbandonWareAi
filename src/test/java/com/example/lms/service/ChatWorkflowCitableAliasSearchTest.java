package com.example.lms.service;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.search.terms.SelectedTerms;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.auth.DomainProfileLoader;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.verification.SourceAnalyzerService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.HashMap;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.nullable;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ChatWorkflowCitableAliasSearchTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void anExplicitResultTypeDoesNotTriggerASecondLookupOrOverrideWebOff() {
        String query = "Java 17 Stream.toList()가 반환하는 List의 수정 가능 여부를 공식 문서로 확인해 줘.";
        String page = "https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/stream/Stream.html";
        var metadata = new HashMap<String, Object>();
        var web = mock(WebSearchRetriever.class);
        var passage = doc(page, "default List<T> toList() The returned List is unmodifiable.");
        when(web.fetchUserSelectedDocument(eq(java.net.URI.create(page)), org.mockito.ArgumentMatchers.anyLong(),
                eq(metadata), eq(query))).thenReturn(passage);
        var request = new ChatWebRetrievalStep.Request(query, List.of(query), 4, 1L, metadata,
                OrchestrationHints.builder().allowWeb(true).build(), false, null, false, true);
        ChatWebRetrievalStep.HybridLookup unexpected = (queries, n, id, meta) -> {
            throw new AssertionError("Unexpected fallback search");
        };
        assertEquals(List.of(passage), ChatWebRetrievalStep.run(request, unexpected, null, web, () -> false));
        metadata.put("searchMode", "OFF");
        assertTrue(ChatWebRetrievalStep.run(request, unexpected, null, web, () -> false).isEmpty());
        verify(web).fetchUserSelectedDocument(eq(java.net.URI.create(page)), org.mockito.ArgumentMatchers.anyLong(),
                eq(metadata), eq(query));
        verify(web, never()).retrieve(any(Query.class));
    }

    @Test
    void lightRetrievalReceivesTheAdmittedCitationFloorInItsActualMetadata() {
        String query = "What is the release policy?";
        for (int minimum : List.of(2, 3)) {
            var metadata = new HashMap<String, Object>(Map.of("webTopK", 1));
            var hints = OrchestrationHints.builder().allowWeb(true).webTopK(1).build();
            ChatWorkflow.applyWebCitationFloor(hints, metadata, minimum);
            var request = new ChatWebRetrievalStep.Request(query, List.of(query), 8, 1L, metadata, hints,
                    false, null, false, true);

            var result = ChatWebRetrievalStep.run(request, (queries, limit, sessionId, effective) -> {
                assertEquals(List.of(query), queries);
                assertEquals(minimum, effective.get("minCitations"));
                int cap = (Integer) effective.get("webTopK");
                return java.util.stream.IntStream.range(0, cap)
                        .mapToObj(i -> doc("https://example.org/policy/" + i, "Release policy."))
                        .toList();
            }, null, null, () -> false);

            assertEquals(minimum, hints.getWebTopK());
            assertEquals(minimum, result.stream()
                    .map(RagEvidenceAttributionService::publicContentSourceUrl).distinct().count());
            assertEquals(1, TraceStore.get("retrieval.web.citationFloor.before"));
            assertEquals(minimum, TraceStore.get("retrieval.web.citationFloor.effective"));
        }
    }

    @Test
    void floorPreservesHigherCapAndDoesNotReopenTheWebLane() {
        var metadata = new HashMap<String, Object>(Map.of("webTopK", 1));
        var hints = OrchestrationHints.builder().allowWeb(false).webTopK(1).build();
        ChatWorkflow.applyWebCitationFloor(hints, metadata, 3);
        assertFalse(hints.isAllowWeb());
        assertEquals(1, metadata.get("webTopK"));

        hints.setAllowWeb(true);
        hints.setWebTopK(6);
        ChatWorkflow.applyWebCitationFloor(hints, metadata, 3);
        assertEquals(6, metadata.get("webTopK"));
        assertEquals(Boolean.FALSE, TraceStore.get("retrieval.web.citationFloorApplied"));
    }

    @Test
    void admittedAliasIsQueryBoundAndConstraintPreserving() {
        String query = "원신에서 다니카가 뭐냐?";
        var terms = terms("다니카", "Danika");
        var selected = ChatWorkflow.selectCitableAliasQuery(query, terms, QueryDomain.GAME);
        assertNotNull(selected);
        assertEquals("다니카 Danika", selected.query());
        assertFalse(selected.aliasHash().contains("Danika"));

        assertNull(ChatWorkflow.selectCitableAliasQuery(query, null, QueryDomain.GAME));
        assertNull(ChatWorkflow.selectCitableAliasQuery(query,
                SelectedTerms.builder().exact(List.of("다니카")).must(List.of("다니카")).build(), QueryDomain.GAME));
        assertNull(ChatWorkflow.selectCitableAliasQuery("site:example.org 다니카", terms, QueryDomain.GAME));
    }

    @Test
    void citableGapUsesPromotionReasonAndDistinctLocatorAuthority() {
        assertTrue(ChatWorkflow.isCitablePromotionGap(citationGap()));
        assertFalse(ChatWorkflow.isCitablePromotionGap(
                RagEvidenceAttributionService.PromotionResult.unavailable()));
        assertFalse(ChatWorkflow.isCitablePromotionGap(new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                List.of(), 1, 0, 0, 0, 0, 0)));
        assertFalse(ChatWorkflow.isCitablePromotionGap(promotedResult()));
    }

    @Test
    void evidenceCoverageGapWithAWebLocatorPerformsOneDistinctSearchAndRepromotion() {
        var webRetriever = mock(WebSearchRetriever.class);
        var attribution = mock(RagEvidenceAttributionService.class);
        var workflow = workflow(webRetriever, attribution);
        String query = "원신에서 다니카가 뭐냐?";
        var original = doc("https://example.org/original-danica", "A narrow mention.");
        var supplemental = doc("https://example.org/danika-profile", "Danika is a game character.");
        var recovered = new RagEvidenceMetadata("W2", "WEB", "Profile", "https://example.org/danika-profile",
                null, null, null, 2, null, null);
        when(webRetriever.retrieve(any(Query.class))).thenReturn(List.of(supplemental));
        when(attribution.promoteForPromptDetailed(query, List.of(original, supplemental), List.of(),
                List.of(), QueryDomain.GAME, false)).thenReturn(new RagEvidenceAttributionService.PromotionResult(
                        RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                        RagEvidenceAttributionService.PromotionReason.PROMOTED,
                        List.of(recovered), 2, 2, 0, 0, 0, 0));
        installAliasTerms();

        var coverageGap = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED,
                List.of(), 1, 1, 0, 0, 0, 0);
        var repair = invokeAliasLeg(workflow, coverageGap, query, List.of(original), false, false, 0);
        assertNotNull(repair);
        assertEquals(List.of(recovered), ReflectionTestUtils.invokeMethod(repair, "evidence"));
        verify(webRetriever).retrieve(any(Query.class));
        verify(attribution).promoteForPromptDetailed(query, List.of(original, supplemental), List.of(),
                List.of(), QueryDomain.GAME, false);
        assertEquals("committed", TraceStore.get("chat.citableAlias.lastOutcome"));
    }

    @Test
    void evidenceCoverageGapWithoutAWebLocatorDoesNotReopenSearch() {
        var coverageGap = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED,
                List.of(), 1, 0, 2, 2, 0, 0);
        assertFalse(ChatWorkflow.isCitablePromotionGap(coverageGap));
    }

    @Test
    void selfContainedLatestQuestionWithNoLocatorGetsOneOfficialResearchLegEvenInExistingChat() {
        String query = "원신에서 최근에 새로 출시된 캐릭터가 누구야?";
        String source = "https://example.org/aster-release";
        var citation = new RagEvidenceMetadata("W1", "WEB", "Release notes", source,
                null, null, null, 1, null, null);
        var recovered = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED, List.of(citation), 1, 1, 0, 0, 0, 0);
        var noLocator = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR, List.of(), 0, 0, 0, 0, 0, 0);
        for (boolean followUp : List.of(false, true)) {
            TraceStore.clear();
            var web = mock(WebSearchRetriever.class);
            var attribution = mock(RagEvidenceAttributionService.class);
            var notes = doc(source, "The official update introduced Aster on the release date.");
            when(web.retrieve(any(Query.class))).thenReturn(List.of(notes));
            when(attribution.promoteForPromptDetailed(query, List.of(notes), List.of(), List.of(),
                    QueryDomain.GAME, followUp)).thenReturn(recovered);
            SelfAskSearchBudget.restore(SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO));

            var chat = workflow(web, attribution);
            var request = ChatRequestDto.builder().message(query).useWebSearch(true).useRag(true).build();
            Object result = ReflectionTestUtils.invokeMethod(chat, "maybeSearchCitableAlias", noLocator, query,
                    query, List.of(), List.of(), List.of(), QueryDomain.GAME, followUp, true, false, false, 0,
                    false, "LOW", request, Map.of());

            assertNotNull(result);
            assertEquals(List.of(citation), ReflectionTestUtils.invokeMethod(result, "evidence"));
            assertEquals("committed", TraceStore.get("chat.citableAlias.lastOutcome"));
            assertEquals(1, TraceStore.get("chat.citableAlias.repromotions"));
            verify(web).retrieve(any(Query.class));
        }
    }

    @Test
    void currentReleaseLookupKeepsTheNamedSubjectAndRequestedChronology() {
        String exact = "그런데 아스테라에서 최근에 나온 캐릭터가 뭐야?";
        assertEquals("아스테라 최신 신규 캐릭터 출시 공식 공지", ChatWorkflow.currentReleaseSearchQuery(exact));
        assertEquals("아스테라 최신 신규 캐릭터 출시 복각 예정 공식 공지",
                ChatWorkflow.currentReleaseSearchQuery("아스테라에서 요즘 가장 최근에 새로 출시된 캐릭터가 누구야? 복각과 예정도 알려줘."));
        assertNull(ChatWorkflow.currentReleaseSearchQuery("최근 나온 캐릭터가 뭐야?"));
        assertNull(ChatWorkflow.currentReleaseSearchQuery("아스테라에서 작년에 나온 캐릭터가 뭐야?"));
    }

    @Test
    void currentCoverageGapWithoutTrustedAliasTargetsReleaseNotes() {
        String query = "언리얼 엔진에서 우선순위별로 꽤 괜찮은 기능이 무엇인가요? 최근 나온 것으로요.";
        var fallback = ChatWorkflow.selectReleaseNotesRecoveryQuery(query);
        assertNotNull(fallback);
        assertEquals(query + " 공식 릴리스 노트", fallback.query());
        assertNull(ChatWorkflow.selectReleaseNotesRecoveryQuery("What is Aster SDK used for?"));
        assertNull(ChatWorkflow.selectReleaseNotesRecoveryQuery("latest official release notes for Aster SDK"));

        var webRetriever = mock(WebSearchRetriever.class);
        var workflow = workflow(webRetriever, mock(RagEvidenceAttributionService.class));
        when(webRetriever.retrieve(any(Query.class))).thenReturn(List.of());
        TraceStore.put("selectedTerms.fallback", true);
        SelfAskSearchBudget.restore(SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO));
        var coverageGap = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED,
                List.of(), 1, 1, 0, 0, 0, 0);

        assertNull(invokeAliasLeg(workflow, coverageGap, query,
                List.of(doc("https://example.org/first", "A broad mention.")), false, false, 0));
        verify(webRetriever).retrieve(org.mockito.ArgumentMatchers.argThat(q -> fallback.query().equals(q.text())));
        assertEquals("empty", TraceStore.get("chat.citableAlias.lastOutcome"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"committed", "locator_heading", "access_stopped", "heading_mismatch",
            "no_feature_passage", "repromotion_rejected", "unknown_origin", "source_profile_rejected",
            "explicitly_unverified", "newest_in_series", "specific_version", "indexed_same_locator",
            "targeted_index", "targeted_index_other_source", "targeted_index_release_document",
            "targeted_index_unrelated_document", "targeted_index_reads_publisher_document",
            "targeted_index_reads_reviewed_document", "targeted_index_reads_canonical_document",
            "targeted_index_canonical_title_mismatch"})
    void currentFeatureGapCarriesAnExactPublisherFeatureSentenceAtTheSameLocator(String outcome) {
        boolean specificVersion = "specific_version".equals(outcome);
        boolean newestInSeries = "newest_in_series".equals(outcome);
        boolean canonicalTitleMismatch = "targeted_index_canonical_title_mismatch".equals(outcome);
        boolean canonicalDocument = canonicalTitleMismatch || "targeted_index_reads_canonical_document".equals(outcome);
        boolean reviewedDocument = canonicalDocument || "targeted_index_reads_reviewed_document".equals(outcome);
        String publisher = reviewedDocument ? "https://www.unrealengine.com" : "https://example.org";
        String product = reviewedDocument ? "Unreal Engine" : "Orion";
        String productSlug = reviewedDocument ? "unreal-engine" : "orion";
        String query = (reviewedDocument ? "언리얼 엔진" : specificVersion ? "오리온 4.9 편집기" : "오리온 편집기")
                + "에서 우선순위별로 괜찮은 기능이 무엇인가요? 최근 나온 것으로요.";
        String url = publisher + "/news/" + productSlug + "-" + (newestInSeries || specificVersion ? "4-10" : "4-2")
                + "-is-now-available";
        String relatedUrl = newestInSeries || specificVersion
                ? "https://example.org/news/orion-4-9-is-now-available" : "https://example.org/related";
        boolean locatorHeading = "locator_heading".equals(outcome);
        boolean unknownOrigin = "unknown_origin".equals(outcome);
        boolean knownCommunity = "source_profile_rejected".equals(outcome);
        boolean explicitlyUnverified = "explicitly_unverified".equals(outcome);
        boolean indexedPassage = "indexed_same_locator".equals(outcome);
        boolean targetedIndex = "targeted_index".equals(outcome);
        boolean otherIndexSource = "targeted_index_other_source".equals(outcome);
        boolean readDocument = reviewedDocument || "targeted_index_reads_publisher_document".equals(outcome);
        boolean indexedDocument = "targeted_index_release_document".equals(outcome) || readDocument;
        boolean unrelatedDocument = "targeted_index_unrelated_document".equals(outcome);
        String documentationUrl = reviewedDocument
                ? "https://dev.epicgames.com/documentation/unreal-engine/unreal-engine-4-2-release-notes"
                : "https://example.org/documentation/orion-4-2-release-notes";
        String expectedOutcome = targetedIndex ? "committed_targeted_index"
                : otherIndexSource || unrelatedDocument ? "indexed_lookup_no_locator"
                : canonicalDocument ? "committed_publisher_document"
                : indexedDocument ? "committed_targeted_document"
                : indexedPassage ? "committed_indexed_passage"
                : locatorHeading || unknownOrigin || newestInSeries
                ? "committed" : explicitlyUnverified ? "source_profile_rejected" : outcome;
        String releaseTitle = product + " " + (newestInSeries || specificVersion ? "4.10" : "4.2") + " is now available";
        String linkedSource = explicitlyUnverified ? " https://openjdk.org/jeps/395" : "";
        String originalText = (locatorHeading ? "Orion 4.2 release highlights.\n" : "Title: " + releaseTitle + "\n")
                + (product + " adds new collaboration tools. ").repeat(17).stripTrailing() + linkedSource
                + "\n\n[출처] " + url;
        String feature = "Smart Merge is now Production-Ready and previews collaboration changes before applying them.";
        var publisherPage = mock(PageContentScraper.class);
        String heading = "heading_mismatch".equals(outcome) ? "Titan 8 is now available." : releaseTitle + ".";
        String originFeature = "no_feature_passage".equals(outcome)
                ? "Titan Migration is now generally available and moves database records between warehouses." : feature;
        when(publisherPage.fetchEvidencePage(eq(url), anyInt(), eq(false)))
                .thenReturn(new PageContentScraper.EvidencePage(heading + " " + originFeature, false));
        if (readDocument) {
            var evidencePage = canonicalDocument ? new PageContentScraper.EvidencePage(feature, false,
                    java.util.Optional.empty(), product + (canonicalTitleMismatch ? " 4.1" : " 4.2") + " Release Notes")
                    : new PageContentScraper.EvidencePage(product + " 4.2 Release Notes. " + feature, false);
            when(publisherPage.fetchEvidencePage(eq(documentationUrl), anyInt(), eq(true)))
                    .thenReturn(evidencePage);
        }
        var authority = new AuthorityScorer("", "", "", "", "", "", "",
                knownCommunity ? "example.org" : "", explicitlyUnverified ? "example.org" : "",
                1.0, 0.85, 0.80, 0.70, 0.55, 0.25);
        WebSearchProvider indexedProvider = targetedIndex || otherIndexSource || indexedDocument || unrelatedDocument
                ? mock(WebSearchProvider.class) : null;
        String lookup = reviewedDocument ? "site:dev.epicgames.com \"unreal engine 4.2\" official release notes new features"
                : "\"orion 4.2\" official release notes new features";
        if (indexedProvider != null) {
            String returnedUrl = canonicalDocument
                    ? "https://dev.epicgames.com/documentation/unreal-engine/unreal-engine-4-1-release-notes"
                    : targetedIndex ? url : indexedDocument ? documentationUrl
                    : unrelatedDocument ? "https://docs.example.net/documentation/orion-4-2-release-notes"
                    : "https://other.example.org/news/orion-4-2-is-now-available";
            String indexedBody = readDocument ? "Title: " + product + " 4.2 Release Notes\n"
                    + product + " adds collaboration tools." :
                    "Title: Orion 4.2 is now available.\n" + feature;
            when(indexedProvider.search(eq(lookup), eq(5))).thenReturn(List.of(indexedBody + "\nURL: " + returnedUrl));
        }
        var webRetriever = spy(new WebSearchRetriever(indexedProvider, null, publisherPage, authority, null, null, null));
        if (unknownOrigin || knownCommunity || explicitlyUnverified) {
            @SuppressWarnings("unchecked")
            org.springframework.beans.factory.ObjectProvider<AuthorityScorer> scorerProvider =
                    mock(org.springframework.beans.factory.ObjectProvider.class);
            when(scorerProvider.getIfAvailable()).thenReturn(authority);
            ReflectionTestUtils.setField(webRetriever, "comparisonSourceAnalyzer", new SourceAnalyzerService(scorerProvider));
        }
        String indexedText = "A different abstract for Orion Studio.\n" + feature + "\nURL: " + url;
        doReturn(List.of(doc(url, indexedPassage ? indexedText : originalText))).when(webRetriever).retrieve(any(Query.class));
        var attribution = mock(RagEvidenceAttributionService.class);
        var workflow = workflow(webRetriever, attribution);
        TraceStore.put("selectedTerms.fallback", true);
        SelfAskSearchBudget.restore(SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO));
        var gap = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED,
                List.of(), 1, 1, 0, 0, 0, 0);
        when(attribution.promoteForPromptDetailed(eq(query), anyList(), anyList(), anyList(), any(), eq(false)))
                .thenAnswer(call -> {
                    List<Content> docs = call.getArgument(1);
                    boolean rejected = "repromotion_rejected".equals(outcome) && docs.stream()
                            .anyMatch(doc -> doc.textSegment().text().contains(feature));
                    TraceStore.put("rag.evidence.promotion.promotedCount", rejected ? 0 : 2);
                    TraceStore.put("rag.evidence.public", rejected ? List.of() : List.of("baseline_public"));
                    TraceStore.put("rag.evidence.webLineage.promotionInput", rejected ? List.of() : List.of("baseline_input"));
                    if (rejected) return gap;
                    if (indexedDocument && docs.stream().anyMatch(doc -> documentationUrl.equals(
                            doc.textSegment().metadata().getString("url")))) {
                        return promotedResult(relatedUrl, url, documentationUrl);
                    }
                    return promotedResult(relatedUrl, url);
                });
        boolean priorAccess = "access_stopped".equals(outcome) || indexedPassage || indexedProvider != null;
        if (priorAccess) {
            TraceStore.put("web.pageScraper.fetchText.errorType", "HttpStatusException");
            TraceStore.put("web.pageScraper.fetchText.urlHash12", com.example.lms.trace.SafeRedactor.hash12(url));
        }

        String relatedText = newestInSeries || specificVersion
                ? "Title: Orion 4.9 is now available\nOrion adds new collaboration tools." : "Orion overview.";
        List<Content> baseline = indexedPassage ? List.of(doc(relatedUrl, relatedText), doc(url, originalText))
                : List.of(doc(relatedUrl, relatedText));
        var result = invokeAliasLeg(workflow, gap, query, baseline, false, false, 0);

        if (specificVersion) {
            assertNull(result);
            assertEquals("constraints", TraceStore.get("chat.citableAlias.lastSkipReason"));
            org.mockito.Mockito.verifyNoInteractions(publisherPage);
            verify(webRetriever, never()).retrieve(any(Query.class));
            return;
        }
        assertNotNull(result);
        verify(publisherPage, org.mockito.Mockito.times(priorAccess || knownCommunity || explicitlyUnverified ? 0 : 1))
                .fetchEvidencePage(eq(url), anyInt(), eq(false));
        if (canonicalDocument) verify(publisherPage).fetchEvidencePage(eq(documentationUrl), eq(8_000), eq(true));
        else if (readDocument) verify(publisherPage).fetchEvidencePage(eq(documentationUrl), anyInt(), eq(true));
        org.mockito.Mockito.verifyNoMoreInteractions(publisherPage);
        if (indexedProvider != null) {
            verify(indexedProvider).search(eq(lookup), eq(5));
            if (indexedDocument && !canonicalDocument) verify(indexedProvider).getName();
            org.mockito.Mockito.verifyNoMoreInteractions(indexedProvider);
        }
        verify(webRetriever).retrieve(any(Query.class));
        assertEquals(2, TraceStore.get("rag.evidence.promotion.promotedCount"));
        List<Content> enriched = ReflectionTestUtils.invokeMethod(result, "documents");
        if (canonicalTitleMismatch) {
            assertEquals(2, enriched.size());
            assertEquals(originalText, enriched.get(1).textSegment().text());
            assertEquals("heading_mismatch", TraceStore.get("chat.citableAlias.releaseFeatureOriginOutcome"));
            return;
        }
        var supplement = enriched.get(indexedDocument ? 2 : 1).textSegment();
        String sourceUrl = indexedDocument ? documentationUrl : url;
        assertEquals(sourceUrl, supplement.metadata().getString("url"));
        if (indexedDocument) assertEquals(originalText, enriched.get(1).textSegment().text());
        assertEquals(List.of("baseline_public"), TraceStore.get("rag.evidence.public"));
        assertEquals(List.of("baseline_input"), TraceStore.get("rag.evidence.webLineage.promotionInput"));
        if (!expectedOutcome.startsWith("committed")) {
            assertEquals(originalText, supplement.text());
            assertEquals(expectedOutcome, TraceStore.get("chat.citableAlias.releaseFeatureOriginOutcome"));
            return;
        }
        assertEquals(expectedOutcome, TraceStore.get("chat.citableAlias.releaseFeatureOriginOutcome"));
        assertNotNull(supplement.metadata().getString("contentVersion"));
        if (!indexedDocument) assertTrue(supplement.text().contains("Orion adds new collaboration tools."));
        assertTrue(supplement.text().contains(feature));
        List<RagEvidenceMetadata> evidence = ReflectionTestUtils.invokeMethod(result, "evidence");
        var context = com.example.lms.prompt.PromptContext.builder().userQuery(query).web(enriched)
                .evidence(evidence).build();
        assertTrue(new com.example.lms.prompt.StandardPromptBuilder().build(List.of(context), query).contains(feature));
        var verifierPassages = new HashMap<String, com.example.lms.service.verification.ClaimVerifierService.WebPassage>();
        ChatWorkflow.buildVerifierEvidenceContext(enriched, List.of(), List.of(), evidence, verifierPassages);
        var passage = verifierPassages.get(indexedDocument ? "W3" : "W2");
        assertEquals(sourceUrl, passage.url());
        assertTrue(passage.excerpt().contains(feature));
    }

    @Test
    void publisherDocumentationRelationAcceptsOnlyTheReviewedHostAndProductTree() {
        var announcement = java.net.URI.create("https://www.unrealengine.com/news/example-release");
        var docs = java.net.URI.create("https://dev.epicgames.com/documentation/en-us/unreal-engine/example-release-notes");
        assertTrue(DomainProfileLoader.isReviewedReleaseDocumentation(announcement, docs));
        assertFalse(DomainProfileLoader.isReviewedReleaseDocumentation(announcement,
                java.net.URI.create("https://dev.epicgames.com/community/unreal-engine/example-release-notes")));
        assertFalse(DomainProfileLoader.isReviewedReleaseDocumentation(
                java.net.URI.create("https://other.example.org/news/example-release"), docs));
        assertFalse(DomainProfileLoader.isReviewedReleaseDocumentation(announcement,
                java.net.URI.create("https://dev.epicgames.com.evil.example/documentation/unreal-engine/example-release-notes")));
    }

    @Test
    void sameSourceSupplementPreservesItsPassageAndVersionAtTheOriginalRank() {
        String url = "https://example.org/game-release";
        var original = doc(url, "The release introduced cooperative play.");
        var other = doc("https://example.org/guide", "A separate guide.");
        String extendedBody = "The release introduced cooperative play. It includes shared checkpoints.";
        String version = com.example.lms.search.provider.SameUrlEvidenceReconciler.contentVersionHash(extendedBody);
        var enriched = Content.from(TextSegment.from(extendedBody,
                Metadata.from(Map.of("url", url, "contentVersion", version, "sourceRevision", version))));

        assertEquals(List.of(enriched, other), ReflectionTestUtils.invokeMethod(ChatWorkflow.class,
                "mergeContentByLocator", List.of(original, other), List.of(enriched)));
    }

    @Test
    void sameSourceConflictAndNonSupplementPreserveTheBaseline() {
        String url = "https://example.org/game-release";
        var original = doc(url, "The consumer release costs $20 per month.");
        var conflict = doc(url, "The consumer release costs $20 per month. The consumer release costs $25 per month.");
        var unrelated = doc(url, "A separate extensive page mentions an unrelated product with a longer description.");

        assertEquals(List.of(original), ReflectionTestUtils.invokeMethod(ChatWorkflow.class,
                "mergeContentByLocator", List.of(original), List.of(conflict, unrelated)));
    }

    @Test
    void citableGapPerformsOneDistinctLegAndOneUnchangedRepromotion() {
        var webRetriever = mock(WebSearchRetriever.class);
        var attribution = mock(RagEvidenceAttributionService.class);
        var workflow = workflow(webRetriever, attribution);
        String originalUrl = "https://example.org/original-danica";
        String aliasUrl = "https://example.org/danika-profile";
        when(webRetriever.retrieve(any(Query.class))).thenReturn(List.of(doc(aliasUrl, "Danika is a game character.")));
        when(attribution.promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean())).thenReturn(promotedResult(originalUrl, aliasUrl));
        installAliasTerms();

        Object result = invokeAliasLeg(workflow, citationGap(), "원신에서 다니카가 뭐냐?",
                List.of(doc(originalUrl, "Original narrow mention.")), false, false, 0);

        assertNotNull(result);
        verify(webRetriever).retrieve(any(Query.class));
        verify(attribution).promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean());
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.attempted"));
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.reserved"));
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.terminal"));
        assertEquals("committed", TraceStore.get("chat.citableAlias.lastOutcome"));
        assertEquals(1, TraceStore.get("chat.citableAlias.repromotions"));
    }

    @Test
    void skipGatesCauseZeroNewWireAttempts() {
        for (String mode : List.of("adequate", "unknown_alias", "fallback", "budget", "opt_out", "constraints",
                "401", "403", "429")) {
            TraceStore.clear();
            var webRetriever = mock(WebSearchRetriever.class);
            var attribution = mock(RagEvidenceAttributionService.class);
            var workflow = workflow(webRetriever, attribution);
            if (!"unknown_alias".equals(mode) && !"constraints".equals(mode)) installAliasTerms();
            if ("constraints".equals(mode)) installAliasTerms();
            if ("budget".equals(mode)) {
                var budget = SelfAskSearchBudget.current();
                budget.tryDistinctExpansion("seed", "seed-a");
                budget.tryDistinctExpansion("seed", "seed-b");
                budget.tryDistinctExpansion("seed", "seed-c");
            }
            boolean optOut = "opt_out".equals(mode);
            String query = "constraints".equals(mode) ? "site:example.org 다니카" : "원신에서 다니카가 뭐냐?";
            if (mode.matches("4[0-9]{2}")) TraceStore.put("web.brave.httpStatus", Integer.parseInt(mode));
            if ("fallback".equals(mode)) TraceStore.put("selectedTerms.fallback", true);
            var promotion = "adequate".equals(mode) ? promotedResult() : citationGap();

            Object result = invokeAliasLeg(workflow, promotion, query, List.of(), optOut, false, 0);

            assertNull(result, mode);
            verify(webRetriever, never()).retrieve(any(Query.class));
            assertEquals(Boolean.FALSE, TraceStore.get("chat.citableAlias.attempted"), mode);
            assertEquals(Boolean.FALSE, TraceStore.get("chat.citableAlias.reserved"), mode);
            assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.skipped"), mode);
        }
    }

    @Test
    void stillInsufficientAliasResultPublishesNothingAndDoesNotReplay() {
        var webRetriever = mock(WebSearchRetriever.class);
        var attribution = mock(RagEvidenceAttributionService.class);
        var workflow = workflow(webRetriever, attribution);
        when(webRetriever.retrieve(any(Query.class))).thenReturn(List.of(doc("https://example.org/danika-profile", "Danika")));
        when(attribution.promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean())).thenReturn(citationGap());
        installAliasTerms();

        Object result = invokeAliasLeg(workflow, citationGap(), "원신에서 다니카가 뭐냐?", List.of(), false, false, 0);

        assertNull(result);
        verify(webRetriever).retrieve(any(Query.class));
        assertEquals("still_insufficient", TraceStore.get("chat.citableAlias.lastOutcome"));
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.terminal"));
        assertEquals(1, TraceStore.get("chat.citableAlias.repromotions"));
    }

    private static ChatWorkflow workflow(WebSearchRetriever webRetriever,
            RagEvidenceAttributionService attribution) {
        ChatWorkflow workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow, "webSearchRetriever", webRetriever);
        ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService", attribution);
        return workflow;
    }

    private static Object invokeAliasLeg(ChatWorkflow workflow,
            RagEvidenceAttributionService.PromotionResult promotion,
            String query, List<Content> originalDocs, boolean optOut, boolean scopeBound, int attachments) {
        return ReflectionTestUtils.invokeMethod(workflow, "maybeSearchCitableAlias",
                promotion, query, query, originalDocs, List.of(), List.of(), QueryDomain.GAME,
                false, true, optOut, scopeBound, attachments, false, "LOW",
                ChatRequestDto.builder().message(query).useWebSearch(true).useRag(true).build(), Map.of());
    }

    private static void installAliasTerms() {
        TraceStore.putInternal("selectedTerms", terms("다니카", "Danika"));
        SelfAskSearchBudget.restore(SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO));
    }

    private static SelectedTerms terms(String anchor, String alias) {
        return SelectedTerms.builder()
                .exact(List.of(anchor))
                .must(List.of(anchor))
                .aliases(List.of(alias))
                .domainProfile("GAME")
                .build();
    }

    private static RagEvidenceAttributionService.PromotionResult citationGap() {
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                List.of(), 1, 1, 0, 0, 0, 0);
    }

    private static RagEvidenceAttributionService.PromotionResult promotedResult(String... urls) {
        List<RagEvidenceMetadata> evidence = java.util.stream.IntStream.range(0, Math.max(1, urls.length))
                .mapToObj(i -> new RagEvidenceMetadata("W" + (i + 1), "WEB", "Release",
                        urls.length == 0 ? "https://example.org/original-danica" : urls[i],
                        null, null, null, 1, null, null))
                .toList();
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                evidence, evidence.size(), evidence.size(), 0, 0, 0, 0);
    }

    private static Content doc(String url, String text) {
        return Content.from(TextSegment.from(text, Metadata.from("url", url)));
    }
}
