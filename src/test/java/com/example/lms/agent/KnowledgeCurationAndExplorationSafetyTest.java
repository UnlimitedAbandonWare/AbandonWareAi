package com.example.lms.agent;

import com.example.lms.domain.knowledge.DomainKnowledge;
import com.example.lms.domain.knowledge.EntityAttribute;
import com.example.lms.dto.learning.EvidenceSnippet;
import com.example.lms.llm.ChatModel;
import com.example.lms.repository.DomainKnowledgeRepository;
import com.example.lms.search.QueryExpander;
import com.example.lms.search.SmartQueryPlanner;
import com.example.lms.search.TraceStore;
import com.example.lms.service.VectorStoreService;
import com.example.lms.service.vector.VectorSidService;
import com.example.lms.service.knowledge.DefaultKnowledgeBaseService;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.service.rag.handler.KnowledgeGraphHandler;
import com.example.lms.service.vector.VectorBackendHealthService;
import com.example.lms.service.verification.ClaimVerifierService;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Instant;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class KnowledgeCurationAndExplorationSafetyTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void curationSkipsWithZeroLlmCallsWhenUnhealthyOrNoGroundedSources() {
        CuriosityTriggerService curiosity = mock(CuriosityTriggerService.class);
        SynthesisService synthesis = mock(SynthesisService.class);
        KnowledgeBaseService kb = mock(KnowledgeBaseService.class);
        VectorBackendHealthService health = mock(VectorBackendHealthService.class);
        HybridRetriever hybrid = mock(HybridRetriever.class);

        KnowledgeCurationScheduler scheduler = new KnowledgeCurationScheduler(curiosity, synthesis, kb);
        ReflectionTestUtils.setField(scheduler, "vectorBackendHealth", health);
        ReflectionTestUtils.setField(scheduler, "hybridRetriever", hybrid);
        ReflectionTestUtils.setField(scheduler, "minEntityCodepoints", 2);
        ReflectionTestUtils.setField(scheduler, "blockedEntitiesCsv", "e,unknown,n/a,na,none,null");
        ReflectionTestUtils.setField(scheduler, "requireGroundedCollector", true);

        // 1. Embedding unhealthy -> 0 total LLM calls (curiosity + synthesis)
        when(health.probeEmbeddingOnlyNow()).thenReturn(false);
        scheduler.runCycle();
        verifyNoInteractions(curiosity, synthesis, kb);

        // 2. Default allowCuriosityLlm=false without gapLogger -> 0 total LLM calls even when healthy
        when(health.probeEmbeddingOnlyNow()).thenReturn(true);
        scheduler.runCycle();
        verifyNoInteractions(curiosity, synthesis, kb);

        // 3. With deterministic gapLogger: transient empty collector does NOT permanently poison the gap (F10)
        KnowledgeGapLogger gapLogger = new KnowledgeGapLogger();
        ReflectionTestUtils.setField(scheduler, "gapLogger", gapLogger);
        gapLogger.logEvent("Java 21 JEP 444", "TECH", "JEP444", "status");
        when(hybrid.retrieveAll(anyList(), anyInt(), any(), any())).thenReturn(List.of(Content.from("no url snippet")));
        scheduler.runCycle();
        verifyNoInteractions(curiosity, synthesis, kb);

        // Next cycle: SKIPPED/REJECTED KB status must NOT lock out future curation (SOL 5 F10)
        gapLogger.logEvent("Java 21 JEP 444", "TECH", "JEP444", "status");
        Content groundedDoc = Content.from(TextSegment.from(
                "JEP 444 Virtual Threads finalized in JDK 21.",
                Metadata.from(Map.of("url", "https://openjdk.org/jeps/444", "title", "JEP 444"))));
        when(hybrid.retrieveAll(anyList(), anyInt(), any(), any())).thenReturn(List.of(groundedDoc));
        when(synthesis.synthesizeAndVerify(anyList(), any())).thenReturn(Optional.of(
                new VerifiedKnowledge("TECH", "JEP444", "{\"entity\":\"JEP444\",\"attributes\":{\"status\":\"Final\"},\"sources\":[\"https://openjdk.org/jeps/444\"]}", List.of("https://openjdk.org/jeps/444"), 0.85)));
        when(kb.integrateVerifiedKnowledge(anyString(), anyString(), anyString(), anyList(), anyDouble()))
                .thenReturn(KnowledgeBaseService.IntegrationStatus.SKIPPED,
                        KnowledgeBaseService.IntegrationStatus.REJECTED,
                        KnowledgeBaseService.IntegrationStatus.CREATED);
        scheduler.runCycle();
        gapLogger.logEvent("Java 21 JEP 444", "TECH", "JEP444", "status");
        scheduler.runCycle();
        gapLogger.logEvent("Java 21 JEP 444", "TECH", "JEP444", "status");
        scheduler.runCycle();
        // Once CREATED succeeds, duplicate event is blocked by processedGapKeys
        gapLogger.logEvent("Java 21 JEP 444", "TECH", "JEP444", "status");
        scheduler.runCycle();
        verify(synthesis, times(3)).synthesizeAndVerify(anyList(), any());
        verify(kb, times(3)).integrateVerifiedKnowledge(eq("TECH"), eq("JEP444"), anyString(), eq(List.of("https://openjdk.org/jeps/444")), eq(0.85));
        verifyNoInteractions(curiosity);
    }

    @Test
    void curationCollectsGroundedUrlAndRejectsHallucinatedModelSources() {
        ChatModel chatModel = mock(ChatModel.class);
        ClaimVerifierService verifier = mock(ClaimVerifierService.class);
        SynthesisService realSynthesis = new SynthesisService(chatModel, verifier);
        ReflectionTestUtils.setField(realSynthesis, "verifyModel", "gemma4:26b");
        ReflectionTestUtils.setField(realSynthesis, "minUrlSources", 1);
        ReflectionTestUtils.setField(realSynthesis, "maxUnknownAttrRatio", 0.50);
        ReflectionTestUtils.setField(realSynthesis, "rejectVerificationNeeded", true);

        String fabricatedJson = """
                {
                  "entity": "JEP444",
                  "domain": "TECH",
                  "attributes": { "status": "Final" },
                  "sources": ["https://hallucinated.example/not-in-input"]
                }
                """;
        when(chatModel.generate(anyString(), anyDouble(), anyInt())).thenReturn(fabricatedJson);
        when(verifier.verifyClaims(anyString(), eq(fabricatedJson.strip()), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(fabricatedJson, List.of(), true, true, false));

        Optional<VerifiedKnowledge> rejected = realSynthesis.synthesizeAndVerify(
                List.of("[SOURCE_URL] https://openjdk.org/jeps/444\nVirtual threads graduated in JDK 21."),
                new CuriosityTriggerService.KnowledgeGap("JEP 444 status", "JDK 21 JEP 444", "TECH", "JEP444"));
        assertTrue(rejected.isEmpty(), "Hallucinated URL not grounded in collected rawData must fail verification");

        String groundedJson = """
                {
                  "entity": "JEP444",
                  "domain": "TECH",
                  "attributes": { "status": "Final" },
                  "sources": ["https://openjdk.org/jeps/444"]
                }
                """;
        when(chatModel.generate(anyString(), anyDouble(), anyInt())).thenReturn(groundedJson);
        when(verifier.verifyClaims(anyString(), eq(groundedJson.strip()), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(groundedJson, List.of(), true, true, false));

        Optional<VerifiedKnowledge> accepted = realSynthesis.synthesizeAndVerify(
                List.of("[SOURCE_URL] https://openjdk.org/jeps/444\nVirtual threads graduated in JDK 21."),
                new CuriosityTriggerService.KnowledgeGap("JEP 444 status", "JDK 21 JEP 444", "TECH", "JEP444"));
        assertTrue(accepted.isPresent(), "Grounded URL matching rawData passes curation");

        // SOL 5 F03/B02/B03: Reject ungrounded body URLs, path-case drift, hash-router fragments (#/, #!), and empty '?' drift
        String mixedJson = """
                {
                  "entity": "JEP444",
                  "domain": "TECH",
                  "attributes": { "status": "Final" },
                  "sources": [
                    "https://openjdk.org/jeps/444",
                    "https://hallucinated.example/sneak",
                    "https://third-party.example/mentioned-only",
                    "https://other.example/not-present",
                    "https://openjdk.org/jeps/444#/other",
                    "https://openjdk.org/jeps/444#!bang",
                    "https://openjdk.org/jeps/444?",
                    "https://openjdk.org/JEPS/444"
                  ]
                }
                """;
        when(chatModel.generate(anyString(), anyDouble(), anyInt())).thenReturn(mixedJson);
        when(verifier.verifyClaims(anyString(), eq(mixedJson.strip()), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(mixedJson, List.of(), true, true, false));
        Optional<VerifiedKnowledge> mixedAccepted = realSynthesis.synthesizeAndVerify(
                List.of("[SOURCE_URL] https://OpenJDK.org/jeps/444\n[TITLE] JEP 444\n[BODY]\ntext\nSOURCE: https://other.example/not-present\nSee third-party mention https://third-party.example/mentioned-only only in prose."),
                new CuriosityTriggerService.KnowledgeGap("JEP 444 status", "JDK 21 JEP 444", "TECH", "JEP444"));
        assertTrue(mixedAccepted.isPresent());
        assertEquals(List.of("https://openjdk.org/jeps/444"), mixedAccepted.get().sources());
        assertFalse(mixedAccepted.get().structuredDataJson().contains("hallucinated.example"),
                "Hallucinated URL must be removed from structuredDataJson so mergeSources cannot restore it");
        assertFalse(mixedAccepted.get().structuredDataJson().contains("third-party.example"),
                "Prose-mentioned URL without [SOURCE_URL] header must not be promoted to verified sources");
        assertFalse(mixedAccepted.get().structuredDataJson().contains("other.example"),
                "Declared-style SOURCE: line inside body text must not be promoted to verified sources");
        assertFalse(mixedAccepted.get().structuredDataJson().contains("#/other"),
                "Hash-router fragment #/other must be rejected consistently with collector policy");
        assertFalse(mixedAccepted.get().structuredDataJson().contains("#!bang"),
                "Hash-router fragment #!bang must be rejected consistently with collector policy");
        assertFalse(mixedAccepted.get().structuredDataJson().contains("444?"),
                "Trailing query delimiter '?' must not collapse into bare path");
        assertFalse(mixedAccepted.get().structuredDataJson().contains("/JEPS/"),
                "URL path comparison must preserve path case");

        String routedOnlyJson = """
                {
                  "entity": "JEP444",
                  "domain": "TECH",
                  "attributes": { "status": "Final" },
                  "sources": [
                    "https://openjdk.org/jeps/444#/other",
                    "https://openjdk.org/jeps/444#!bang"
                  ]
                }
                """;
        when(chatModel.generate(anyString(), anyDouble(), anyInt())).thenReturn(routedOnlyJson);
        when(verifier.verifyClaims(anyString(), eq(routedOnlyJson.strip()), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(routedOnlyJson, List.of(), true, true, false));
        Optional<VerifiedKnowledge> routedOnlyRejected = realSynthesis.synthesizeAndVerify(
                List.of("[SOURCE_URL] https://openjdk.org/jeps/444\n[TITLE] JEP 444\n[BODY]\nSOURCE: https://openjdk.org/jeps/444#/other"),
                new CuriosityTriggerService.KnowledgeGap("JEP 444 status", "JDK 21 JEP 444", "TECH", "JEP444"));
        assertTrue(routedOnlyRejected.isEmpty(), "Routed fragment only candidate must yield Optional.empty");
    }

    @Test
    void autonomousExplorationExtractsPublicMetadataAndBlocksPrivateOrUnconsentedExternalIngest() {
        Content validPublic = Content.from(TextSegment.from(
                "Spring Boot 3 external config precedence",
                Metadata.from(Map.of(
                        "url", "https://docs.spring.io/spring-boot/reference/features/external-config.html",
                        "title", "Externalized Configuration",
                        "credibilityTier", "OFFICIAL"))));
        Content privateAttachment = Content.from(TextSegment.from(
                "secret doc", Metadata.from(Map.of("source", "attachment", "filename", "secret.txt"))));
        Content localUrl = Content.from(TextSegment.from(
                "local status", Metadata.from(Map.of("url", "http://127.0.0.1:18180/internal"))));
        Content rfc1918Url = Content.from(TextSegment.from(
                "rfc1918", Metadata.from(Map.of("url", "http://10.0.0.5/internal"))));
        Content oauthUrl = Content.from(TextSegment.from(
                "oauth callback", Metadata.from(Map.of("url", "https://example.org/cb?code=secret&state=xyz"))));

        Optional<EvidenceSnippet> extracted = AutonomousExplorationService.toVerifiedSnippet(validPublic);
        assertTrue(extracted.isPresent());
        assertEquals("https://docs.spring.io/spring-boot/reference/features/external-config.html", extracted.get().url());
        assertEquals("Externalized Configuration", extracted.get().title());
        assertEquals("OFFICIAL", extracted.get().credibilityTier());
        assertTrue(AutonomousExplorationService.toVerifiedSnippet(privateAttachment).isEmpty());
        assertEquals("", AutonomousExplorationService.toVerifiedSnippet(localUrl).orElseThrow().url());
        assertEquals("", AutonomousExplorationService.toVerifiedSnippet(rfc1918Url).orElseThrow().url());
        assertEquals("", AutonomousExplorationService.toVerifiedSnippet(oauthUrl).orElseThrow().url());

        // Gate check F04 & F05: externalCurationAllowed=false AND PII/email queries block BEFORE planner/expander/retriever
        KnowledgeGapLogger logger = new KnowledgeGapLogger();
        SmartQueryPlanner planner = mock(SmartQueryPlanner.class);
        QueryExpander expander = mock(QueryExpander.class);
        HybridRetriever retriever = mock(HybridRetriever.class);
        com.example.lms.learning.gemini.GeminiCurationService gemini = mock(com.example.lms.learning.gemini.GeminiCurationService.class);
        FreeTierApiThrottleService throttle = mock(FreeTierApiThrottleService.class);

        AutonomousExplorationService svc = new AutonomousExplorationService(
                logger, planner, expander, retriever, gemini, throttle);

        logger.logEvent("Spring Boot property precedence", "TECH", "SpringBoot", "qa");
        svc.explore();
        verifyNoInteractions(planner, expander, retriever, gemini);

        // With externalCurationAllowed=true, PII/email queries are still blocked BEFORE planner/expander/retriever
        KnowledgeGapLogger consentedLogger = new KnowledgeGapLogger();
        AutonomousExplorationService consentedSvc = new AutonomousExplorationService(
                consentedLogger, planner, expander, retriever, gemini, throttle);
        ReflectionTestUtils.setField(consentedSvc, "externalCurationAllowed", true);
        consentedLogger.logEvent("alice@example.com account details", "GENERAL", "User", "qa");
        consentedSvc.explore();
        verifyNoInteractions(planner, expander, retriever, gemini);
    }

    @Test
    @SuppressWarnings("unchecked")
    void knowledgeGraphHandlerFiltersUnverifiedAndContradictoryRelationships() {
        DomainKnowledgeRepository repo = mock(DomainKnowledgeRepository.class);
        VectorStoreService vectorStore = mock(VectorStoreService.class);
        VectorSidService sidService = mock(VectorSidService.class);
        ObjectProvider<com.example.lms.service.rag.graph.KnowledgeDeltaGraphProjector> projector = mock(ObjectProvider.class);

        DefaultKnowledgeBaseService kb = new DefaultKnowledgeBaseService(
                repo, new ObjectMapper(), vectorStore, sidService, projector);

        DomainKnowledge unverified = entityWith("TECH", "UnverifiedNode", Map.of(
                "__VERIFICATION_NEEDED", "true",
                "RELATIONSHIP_PREFERRED", "PoisonPartner"
        ));
        DomainKnowledge contradictory = entityWith("TECH", "ConflictNode", Map.of(
                "__VERIFICATION_NEEDED", "false",
                "RELATIONSHIP_PREFERRED", "GoodPartner, DualPartner",
                "RELATIONSHIP_ANTAGONISTIC", "DualPartner"
        ));

        when(repo.findAllDomains()).thenReturn(List.of("TECH"));
        when(repo.findEntityTypesByDomain("TECH")).thenReturn(List.of("CONCEPT"));
        when(repo.findByDomainAndEntityType("TECH", "CONCEPT")).thenReturn(List.of(unverified, contradictory));
        when(repo.findByDomainAndEntityNameIgnoreCase("TECH", "UnverifiedNode")).thenReturn(Optional.of(unverified));
        when(repo.findByDomainAndEntityNameIgnoreCase("TECH", "ConflictNode")).thenReturn(Optional.of(contradictory));

        assertTrue(kb.isVerificationNeeded("TECH", "UnverifiedNode"));
        assertFalse(kb.isVerificationNeeded("TECH", "ConflictNode"));

        KnowledgeGraphHandler handler = new KnowledgeGraphHandler(kb, null, null, null, null);
        // Public scoped path does not fall back to unscoped JPA relations:
        assertTrue(handler.retrieve(Query.from("Tell me about UnverifiedNode")).isEmpty());

        // SOL 5 F06: Fail-closed when KB lookup throws + filter 2nd-hop unverified nodes + public Neo4j filtering
        when(repo.findByDomainAndEntityNameIgnoreCase("TECH", "ErrorNode")).thenThrow(new RuntimeException("db_down"));
        assertTrue(kb.isVerificationNeeded("TECH", "ErrorNode"), "KB lookup error must fail-closed");

        // Direct 1-hop & 2-hop associative paths must skip unverified targets/middle nodes (SOL 5 F06)
        DomainKnowledge hopRoot = entityWith("TECH", "HopRoot", Map.of(
                "__VERIFICATION_NEEDED", "false",
                "RELATIONSHIP_PREFERRED", "UnverifiedNode, VerifiedPartner"
        ));
        DomainKnowledge verifiedPartner = entityWith("TECH", "VerifiedPartner", Map.of(
                "__VERIFICATION_NEEDED", "false"
        ));
        when(repo.findByDomainAndEntityNameIgnoreCase("TECH", "HopRoot")).thenReturn(Optional.of(hopRoot));
        when(repo.findByDomainAndEntityNameIgnoreCase("TECH", "VerifiedPartner")).thenReturn(Optional.of(verifiedPartner));
        @SuppressWarnings("unchecked")
        List<Content> directHopOut = (List<Content>) ReflectionTestUtils.invokeMethod(
                handler, "retrieveJpa", "TECH", Set.of("HopRoot"), "HopRoot");
        assertFalse(directHopOut == null || directHopOut.isEmpty());
        String directHopText = directHopOut.stream().map(c -> c.textSegment().text()).reduce("", (a, b) -> a + "\n" + b);
        assertTrue(directHopText.contains("VerifiedPartner"));
        assertFalse(directHopText.contains("UnverifiedNode"), "Verified entity -> Unverified target direct relationship must be filtered");

        @SuppressWarnings("unchecked")
        List<Content> twoHop = (List<Content>) ReflectionTestUtils.invokeMethod(
                handler, "associativePaths", "TECH", "HopRoot",
                Map.of("RELATIONSHIP_PREFERRED", Set.of("UnverifiedNode")), "HopRoot");
        assertTrue(twoHop == null || twoHop.isEmpty(), "2-hop traversal through unverified middle node must yield 0 paths");

        // Public Neo4j path filters unverified & contradicting rows & unverified direct targets
        var neo4j = mock(com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.class);
        when(neo4j.isConfiguredEnabled()).thenReturn(true);
        when(neo4j.hasPassword()).thenReturn(true);
        when(neo4j.lookup(eq("TECH"), any(), anyInt())).thenReturn(List.of(
                new com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.Neo4jKgEntry(
                        "UnverifiedNode", "CONCEPT", 0.9, Instant.now(),
                        Map.of("RELATIONSHIP_PREFERRED", Set.of("PoisonPartner")), List.of("https://example.org/p")),
                new com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.Neo4jKgEntry(
                        "ConflictNode", "CONCEPT", 0.9, Instant.now(),
                        Map.of(
                                "RELATIONSHIP_PREFERRED", Set.of("GoodPartner", "DualPartner", "UnverifiedNode"),
                                "RELATIONSHIP_ANTAGONISTIC", Set.of("DualPartner")), List.of("https://example.org/c"))
        ));
        KnowledgeGraphHandler neo4jHandler = new KnowledgeGraphHandler(kb, neo4j, null, null, null);
        @SuppressWarnings("unchecked")
        List<Content> neo4jOut = (List<Content>) ReflectionTestUtils.invokeMethod(
                neo4jHandler, "retrieveNeo4j", "TECH", Set.of("UnverifiedNode", "ConflictNode"), "ConflictNode");
        assertFalse(neo4jOut == null || neo4jOut.isEmpty());
        String neoJoined = neo4jOut.stream().map(c -> c.textSegment().text()).reduce("", (a, b) -> a + "\n" + b);
        assertFalse(neoJoined.contains("PoisonPartner"), "Neo4j unverified entity must be blocked");
        assertFalse(neoJoined.contains("UnverifiedNode"), "Neo4j direct unverified relationship target must be blocked");
        assertTrue(neoJoined.contains("GoodPartner"));
        assertFalse(neoJoined.contains("DualPartner"), "Neo4j contradictory partner must be filtered");

        @SuppressWarnings("unchecked")
        List<Content> unverifiedJpaOut = (List<Content>) ReflectionTestUtils.invokeMethod(
                handler, "retrieveJpa", "TECH", Set.of("UnverifiedNode"), "Tell me about UnverifiedNode");
        assertTrue(unverifiedJpaOut != null && unverifiedJpaOut.isEmpty(),
                "Unverified KB entities must not leak into JPA KG retrieval");

        @SuppressWarnings("unchecked")
        List<Content> conflictJpaOut = (List<Content>) ReflectionTestUtils.invokeMethod(
                handler, "retrieveJpa", "TECH", Set.of("ConflictNode"), "Tell me about ConflictNode");
        assertFalse(conflictJpaOut == null || conflictJpaOut.isEmpty());
        String joined = conflictJpaOut.stream().map(c -> c.textSegment().text()).reduce("", (a, b) -> a + "\n" + b);
        assertTrue(joined.contains("GoodPartner"));
        assertFalse(joined.contains("DualPartner"), "Directly contradicting partner must be suppressed from positive output");
        assertEquals(1, TraceStore.get("retrieval.kg.jpa.contradictionsFiltered"));
    }

    private static DomainKnowledge entityWith(String domain, String entity, Map<String, String> attrsMap) {
        DomainKnowledge dk = new DomainKnowledge();
        dk.setDomain(domain);
        dk.setEntityName(entity);
        dk.setEntityType("CONCEPT");
        dk.setConfidenceScore(0.90);
        dk.setLastAccessedAt(Instant.now());
        Set<EntityAttribute> attrs = new LinkedHashSet<>();
        attrsMap.forEach((k, v) -> {
            EntityAttribute ea = new EntityAttribute();
            ea.setOwner(dk);
            ea.setAttributeKey(k);
            ea.setAttributeValue(v);
            attrs.add(ea);
        });
        dk.setAttributes(attrs);
        return dk;
    }
}
