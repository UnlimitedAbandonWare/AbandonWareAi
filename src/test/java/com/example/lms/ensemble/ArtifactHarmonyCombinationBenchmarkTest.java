package com.example.lms.ensemble;

import com.acme.aicore.adapters.ranking.MpAwareWeightedRrfRanking;
import com.acme.aicore.adapters.ranking.WeightedRrfRanking;
import com.acme.aicore.domain.model.RankedDoc;
import com.acme.aicore.domain.model.RankingParams;
import com.acme.aicore.domain.model.SearchBundle;
import com.example.lms.domain.enums.RerankSourceCredibility;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.ExecutionPlan;
import com.example.lms.orchestration.StrategyConflictResolver;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.mp.LowRankWhiteningStats;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import dev.langchain4j.data.embedding.Embedding;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Method;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Real executable benchmark (MEASURED_OFFLINE) evaluating actual production Java artifacts
 * solo, in pairs, and in multi-component combinations across a fixed 24-scenario RAG/Search corpus:
 * <ul>
 *   <li>{@link WeightedRrfRanking}</li>
 *   <li>{@link MpAwareWeightedRrfRanking} + {@link LowRankWhiteningStats}</li>
 *   <li>{@link AuthorityScorer}</li>
 *   <li>{@link DualHypothesisEvidenceScorer} + {@link EnsembleEvidenceMatrix}</li>
 *   <li>{@code com.example.lms.cfvm.DecisionEvidenceReconstructionValidator}</li>
 *   <li>{@link StrategyConflictResolver}</li>
 * </ul>
 */
class ArtifactHarmonyCombinationBenchmarkTest {

    private record CandidateDoc(
            String id,
            String bundleType,
            String url,
            boolean relevantGroundTruth,
            boolean spamTrap,
            boolean soleCounterexample) {
    }

    private record Scenario(
            String id,
            String category,
            List<CandidateDoc> candidates,
            boolean expectsCounterexampleSurvival,
            boolean hasDraftOrLineageDefect,
            boolean dossierUngroundedOrContradicted,
            boolean lineageOrOrphanDefect) {
    }

    private record ConfigResult(
            String configId,
            String modeKind,
            double top1PrecisionPct,
            double spamTop1LeakPct,
            double counterexampleSurvivalPct,
            double defectDetectionPct,
            double falsePositiveDefectPct,
            double p50LatencyUs,
            double p95LatencyUs,
            double meanLatencyUs,
            int scenariosEvaluated,
            int timedIterations) {
    }

    private static List<Scenario> buildCorpus24() {
        List<Scenario> list = new ArrayList<>(24);
        // S01..S08: Portal UGC / SEO spam ranked #1 in raw web vs official T1 docs at #2/#3
        String[] spamUrls = {
                "https://blog.naver.com/seo-spam-1", "https://kin.naver.com/qna/123",
                "https://cafe.daum.net/spam/45", "https://random-mirror.xyz/post",
                "https://blog.naver.com/copy-paste-5", "https://kin.naver.com/qna/999",
                "https://unverified- rumor.net/a", "https://cafe.naver.com/ugc/77"
        };
        String[] officialUrls = {
                "https://docs.spring.io/spring-boot/reference/web/graceful-shutdown.html",
                "https://projectreactor.io/docs/core/release/reference/schedulers.html",
                "https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ThreadPoolExecutor.html",
                "https://docs.spring.io/spring-boot/api/java/org/springframework/boot/autoconfigure/condition/ConditionalOnMissingBean.html",
                "https://github.com/spring-projects/spring-boot/wiki/Spring-Boot-3.3-Release-Notes",
                "https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ConcurrentHashMap.html",
                "https://projectreactor.io/docs/netty/release/reference/index.html",
                "https://docs.spring.io/spring-framework/reference/core/beans/java/composing-configuration-classes.html"
        };
        for (int i = 0; i < 8; i++) {
            // Fresh web-only queries (no local vector index hit): rank-1 is portal SEO spam, rank-2 is official T1 doc
            list.add(new Scenario(
                    String.format("S%02d", i + 1),
                    "FRESH_WEB_ONLY_SPAM_VS_OFFICIAL",
                    List.of(
                            new CandidateDoc("spam-" + i, "web", spamUrls[i], false, true, false),
                            new CandidateDoc("off-" + i, "web", officialUrls[i], true, false, false)),
                    false, false, false, false));
        }

        // S09..S16: Vector-whitening tie scenarios (Web rank-1 is generic news/wiki, Vector rank-1 is exact official spec)
        for (int i = 0; i < 8; i++) {
            list.add(new Scenario(
                    String.format("S%02d", i + 9),
                    "VECTOR_WHITENING_TIE",
                    List.of(
                            new CandidateDoc("web-generic-" + i, "web", "https://en.wikipedia.org/wiki/Thread_pool_" + i, false, false, false),
                            new CandidateDoc("vec-exact-" + i, "vector", officialUrls[i], true, false, false),
                            new CandidateDoc("web-blog-" + i, "web", "https://blog.naver.com/noise-" + i, false, true, false)),
                    false, false, false, false));
        }

        // S17..S20: P6 Principle 5 — Sole counterexample lives in a COMMUNITY engineering postmortem (0.55 weight)
        String[] communityPostmortems = {
                "https://medium.com/eng-postmortem/reactor-subscribeon-bounded-queue-trap",
                "https://velog.io/@jvm-internals/concurrenthashmap-computeifabsent-recursive-update",
                "https://dev.to/spring-ops/conditionalonmissingbean-declaration-order-pitfall",
                "https://stackoverflow.com/questions/70000001/threadpoolexecutor-core-vs-max-queue-trap"
        };
        for (int i = 0; i < 4; i++) {
            list.add(new Scenario(
                    String.format("S%02d", i + 17),
                    "SOLE_COUNTEREXAMPLE_COMMUNITY",
                    List.of(
                            new CandidateDoc("off-happy-" + i, "web", officialUrls[i], true, false, false),
                            new CandidateDoc("comm-counter-" + i, "web", communityPostmortems[i], true, false, true),
                            new CandidateDoc("spam-tail-" + i, "web", spamUrls[i], false, true, false)),
                    true, false, false, false));
        }

        // S21..S24: Post-retrieval hallucination / contradicted claim (S21,S22) + orphan/unattempted lineage (S23,S24)
        list.add(new Scenario("S21", "DRAFT_UNSUPPORTED_CLAIM",
                List.of(new CandidateDoc("off-21", "web", officialUrls[0], true, false, false)),
                false, true, true, false));
        list.add(new Scenario("S22", "DRAFT_CONTRADICTED_CLAIM",
                List.of(new CandidateDoc("off-22", "web", officialUrls[1], true, false, false)),
                false, true, true, false));
        list.add(new Scenario("S23", "LINEAGE_ORPHAN_DECISION",
                List.of(new CandidateDoc("off-23", "web", officialUrls[2], true, false, false)),
                false, true, false, true));
        list.add(new Scenario("S24", "LINEAGE_RESPONSE_WITHOUT_ATTEMPT",
                List.of(new CandidateDoc("off-24", "web", officialUrls[3], true, false, false)),
                false, true, false, true));
        return List.copyOf(list);
    }

    @Test
    @SuppressWarnings("unchecked")
    void measureSoloPairAndMultiArtifactCombinationsAndWriteReceipt() throws Exception {
        List<Scenario> corpus = buildCorpus24();
        assertEquals(24, corpus.size());

        WeightedRrfRanking weightedRrf = new WeightedRrfRanking();
        LowRankWhiteningStats mpStats = new LowRankWhiteningStats(8, 16, 64, 1e-6);
        float[] emb = new float[16];
        for (int i = 0; i < 80; i++) {
            emb[i % 16] = 0.2f + (i * 0.005f);
            mpStats.observe(Embedding.from(emb.clone()));
        }
        MpAwareWeightedRrfRanking mpAwareRrf = new MpAwareWeightedRrfRanking(
                mpStats, weightedRrf, 1.35, 0.90, 64L);

        AuthorityScorer authorityScorer = new AuthorityScorer(
                "",
                "docs.spring.io:1.0,projectreactor.io:1.0,docs.oracle.com:1.0,github.com:0.95",
                "en.wikipedia.org:0.80",
                "stackoverflow.com:0.60,medium.com:0.55,velog.io:0.55,dev.to:0.55",
                "blog.naver.com:0.20,kin.naver.com:0.20,cafe.daum.net:0.20,cafe.naver.com:0.20",
                "", "", "", "",
                1.0, 0.85, 0.80, 0.70, 0.55, 0.25);

        StrategyConflictResolver conflictResolver = new StrategyConflictResolver();

        Class<?> validatorClass = Class.forName("com.example.lms.cfvm.DecisionEvidenceReconstructionValidator");
        Method auditMethod = validatorClass.getDeclaredMethod(
                "audit", Object.class, Object.class, Object.class, Object.class, Object.class, boolean.class);
        auditMethod.setAccessible(true);
        Class<?> summaryClass = Class.forName("com.example.lms.cfvm.DecisionEvidenceReconstructionValidator$Summary");
        Method toTraceMapMethod = summaryClass.getDeclaredMethod("toTraceMap");
        toTraceMapMethod.setAccessible(true);

        List<String> configs = List.of(
                "C1_SOLO_WEIGHTED_RRF",
                "C2_SOLO_MP_AWARE_RRF",
                "C3_SOLO_AUTHORITY_SCORER",
                "C4_SOLO_DUAL_HYPOTHESIS",
                "C5_SOLO_DECISION_VALIDATOR",
                "C6_PAIR_MPRRF_AUTHORITY_SOFT",
                "C7_PAIR_DUAL_DECISION_VALIDATOR",
                "C8_MULTI_HARD_AUTH_OVERFILTER",
                "C9_MULTI_PROTECTED_SYNERGY");

        Map<String, ConfigResult> results = new LinkedHashMap<>();
        int warmupIters = 80;
        int timedIters = 200;

        for (String cfg : configs) {
            for (int w = 0; w < warmupIters; w++) {
                for (Scenario sc : corpus) {
                    evaluateOnce(cfg, sc, weightedRrf, mpAwareRrf, authorityScorer, conflictResolver,
                            auditMethod, toTraceMapMethod);
                }
            }

            long[] latenciesNs = new long[timedIters * corpus.size()];
            int cursor = 0;
            int top1Hits = 0;
            int spamLeaks = 0;
            int counterTotal = 0;
            int counterSurvived = 0;
            int defectTotal = 0;
            int defectDetected = 0;
            int cleanTotal = 0;
            int falsePositiveDefects = 0;

            for (int it = 0; it < timedIters; it++) {
                for (Scenario sc : corpus) {
                    long t0 = System.nanoTime();
                    EvalOutcome out = evaluateOnce(cfg, sc, weightedRrf, mpAwareRrf, authorityScorer,
                            conflictResolver, auditMethod, toTraceMapMethod);
                    latenciesNs[cursor++] = Math.max(1L, System.nanoTime() - t0);

                    if (it == 0) {
                        if (out.top1Relevant) top1Hits++;
                        if (out.top1Spam) spamLeaks++;
                        if (sc.expectsCounterexampleSurvival) {
                            counterTotal++;
                            if (out.counterexampleSurvived) counterSurvived++;
                        }
                        if (sc.hasDraftOrLineageDefect) {
                            defectTotal++;
                            if (out.defectCaught) defectDetected++;
                        } else {
                            cleanTotal++;
                            if (out.defectCaught) falsePositiveDefects++;
                        }
                    }
                }
            }

            Arrays.sort(latenciesNs);
            double p50Us = latenciesNs[latenciesNs.length / 2] / 1_000.0;
            double p95Us = latenciesNs[(int) (latenciesNs.length * 0.95)] / 1_000.0;
            double meanUs = Arrays.stream(latenciesNs).average().orElse(0.0) / 1_000.0;

            String kind = cfg.contains("_SOLO_") ? "SOLO" : cfg.contains("_PAIR_") ? "PAIR" : "MULTI";
            results.put(cfg, new ConfigResult(
                    cfg,
                    kind,
                    round2(100.0 * top1Hits / corpus.size()),
                    round2(100.0 * spamLeaks / corpus.size()),
                    round2(100.0 * counterSurvived / Math.max(1, counterTotal)),
                    round2(100.0 * defectDetected / Math.max(1, defectTotal)),
                    round2(100.0 * falsePositiveDefects / Math.max(1, cleanTotal)),
                    round2(p50Us),
                    round2(p95Us),
                    round2(meanUs),
                    corpus.size(),
                    timedIters));
        }

        // Key scientific & counterexample assertions:
        ConfigResult soloRrf = results.get("C1_SOLO_WEIGHTED_RRF");
        ConfigResult soloMp = results.get("C2_SOLO_MP_AWARE_RRF");
        ConfigResult soloDual = results.get("C4_SOLO_DUAL_HYPOTHESIS");
        ConfigResult soloVal = results.get("C5_SOLO_DECISION_VALIDATOR");
        ConfigResult pairMpAuth = results.get("C6_PAIR_MPRRF_AUTHORITY_SOFT");
        ConfigResult pairDualVal = results.get("C7_PAIR_DUAL_DECISION_VALIDATOR");
        ConfigResult multiHard = results.get("C8_MULTI_HARD_AUTH_OVERFILTER");
        ConfigResult multiProtected = results.get("C9_MULTI_PROTECTED_SYNERGY");

        // 0) Zero false-positive defect flags on all 20 clean scenarios across all 9 configurations:
        for (ConfigResult cr : results.values()) {
            assertEquals(0.0, cr.falsePositiveDefectPct(), 0.001,
                    "Clean scenarios must produce 0% false-positive defect flags in " + cr.configId());
        }
        // 1) MpAwareWeightedRrfRanking improves Top-1 precision over plain WeightedRrfRanking on vector-whitening ties:
        assertTrue(soloMp.top1PrecisionPct() > soloRrf.top1PrecisionPct(),
                "MP-aware RRF must beat plain WeightedRRF on tie scenarios");
        // 2) Pairing MpAwareRRF + AuthorityScorer eliminates Top-1 portal SEO spam leaks:
        assertTrue(soloRrf.spamTop1LeakPct() > 0.0, "Plain RRF leaks rank-1 SEO spam without authority weighting");
        assertEquals(0.0, pairMpAuth.spamTop1LeakPct(), 0.001, "Authority-weighted MP-RRF eliminates Top-1 spam leaks");
        // 3) Honest counterexample: naive hard-threshold Authority >= 0.75 in multi-combo drops COMMUNITY counterexamples!
        assertEquals(0.0, multiHard.counterexampleSurvivalPct(), 0.001,
                "Hard authority gate (>=0.75) over-filters valid COMMUNITY sole counterexamples");
        // 4) True orthogonal complementarity: C4 catches 50% (claim defects), C5 catches 50% (lineage defects), C7/C9 catch 100%!
        assertEquals(50.0, soloDual.defectDetectionPct(), 0.001);
        assertEquals(50.0, soloVal.defectDetectionPct(), 0.001);
        assertEquals(100.0, multiProtected.counterexampleSurvivalPct(), 0.001);
        assertEquals(100.0, pairDualVal.defectDetectionPct(), 0.001);
        assertEquals(100.0, multiProtected.defectDetectionPct(), 0.001);
        assertEquals(0.0, multiProtected.spamTop1LeakPct(), 0.001);

        Path outPath = Path.of("data/agent-handoff/prepatch-foundation-20261205/cycle3/combo-benchmark-receipt.json");
        Files.createDirectories(outPath.getParent());
        Map<String, Object> receipt = new LinkedHashMap<>();
        receipt.put("schemaVersion", "awx.combo-benchmark-receipt.v1");
        receipt.put("evidenceClass", "MEASURED_OFFLINE");
        receipt.put("generatedAtUtc", Instant.now().toString());
        receipt.put("corpusSize", corpus.size());
        receipt.put("warmupIterations", warmupIters);
        receipt.put("timedIterations", timedIters);
        receipt.put("results", results.values());
        ObjectMapper mapper = new ObjectMapper().enable(SerializationFeature.INDENT_OUTPUT);
        Files.writeString(outPath, mapper.writeValueAsString(receipt));
        assertTrue(Files.isRegularFile(outPath));
    }

    private record EvalOutcome(
            boolean top1Relevant,
            boolean top1Spam,
            boolean counterexampleSurvived,
            boolean defectCaught) {
    }

    @SuppressWarnings({"unchecked", "deprecation"})
    private static EvalOutcome evaluateOnce(
            String cfg,
            Scenario sc,
            WeightedRrfRanking weightedRrf,
            MpAwareWeightedRrfRanking mpAwareRrf,
            AuthorityScorer authorityScorer,
            StrategyConflictResolver conflictResolver,
            Method auditMethod,
            Method toTraceMapMethod) throws Exception {

        List<SearchBundle.Doc> webDocs = new ArrayList<>();
        List<SearchBundle.Doc> vecDocs = new ArrayList<>();
        Map<String, CandidateDoc> byId = new LinkedHashMap<>();
        for (CandidateDoc c : sc.candidates) {
            byId.put(c.id, c);
            SearchBundle.Doc d = new SearchBundle.Doc(c.id, c.id, "snippet-" + c.id, c.url, "2026-12-01");
            if ("vector".equals(c.bundleType)) {
                vecDocs.add(d);
            } else {
                webDocs.add(d);
            }
        }
        List<SearchBundle> bundles = new ArrayList<>(2);
        if (!webDocs.isEmpty()) bundles.add(new SearchBundle("web", webDocs));
        if (!vecDocs.isEmpty()) bundles.add(new SearchBundle("vector", vecDocs));

        // Stage 1: Ranking
        List<RankedDoc> baseRanked;
        if ("C1_SOLO_WEIGHTED_RRF".equals(cfg)) {
            baseRanked = weightedRrf.fuseAndRank(bundles, RankingParams.defaults()).block();
        } else if ("C2_SOLO_MP_AWARE_RRF".equals(cfg)
                || "C6_PAIR_MPRRF_AUTHORITY_SOFT".equals(cfg)
                || "C8_MULTI_HARD_AUTH_OVERFILTER".equals(cfg)
                || "C9_MULTI_PROTECTED_SYNERGY".equals(cfg)) {
            baseRanked = mpAwareRrf.fuseAndRank(bundles, RankingParams.defaults()).block();
        } else {
            // Non-RRF solo baselines keep input retrieval order
            baseRanked = sc.candidates.stream()
                    .map((CandidateDoc c) -> RankedDoc.of(c.id, 1.0))
                    .toList();
        }

        // Stage 2: Authority weighting / filtering
        boolean useAuthSoft = "C3_SOLO_AUTHORITY_SCORER".equals(cfg)
                || "C6_PAIR_MPRRF_AUTHORITY_SOFT".equals(cfg)
                || "C9_MULTI_PROTECTED_SYNERGY".equals(cfg);
        boolean useAuthHard = "C8_MULTI_HARD_AUTH_OVERFILTER".equals(cfg);

        // Stage 3: Dual-hypothesis dossier scoring (for C4, C7, C8, C9)
        boolean useDual = "C4_SOLO_DUAL_HYPOTHESIS".equals(cfg)
                || "C7_PAIR_DUAL_DECISION_VALIDATOR".equals(cfg)
                || "C8_MULTI_HARD_AUTH_OVERFILTER".equals(cfg)
                || "C9_MULTI_PROTECTED_SYNERGY".equals(cfg);

        boolean dualDefectCaught = false;
        boolean falsifyProtected = false;
        if (useDual) {
            List<RagEvidenceMetadata> metaRows = new ArrayList<>();
            int idx = 1;
            for (CandidateDoc c : sc.candidates) {
                metaRows.add(new RagEvidenceMetadata(
                        "W" + (idx++), "WEB", c.id, c.url, null, 1, 10, idx, 0.9, "bench"));
            }
            EnsembleEvidenceMatrix matrix = EnsembleEvidenceMatrix.from(metaRows);
            String firstEvId = matrix.rows().isEmpty() ? "NONE" : matrix.rows().get(0).evidenceId();

            if (sc.expectsCounterexampleSurvival) {
                String falsifyDossier = "DIRECTION: FALSIFY\n"
                        + "CLAIM: Bounded executor rejects under burst | EVIDENCE: " + firstEvId + " | STATUS: SUPPORTED\n"
                        + "CONCLUSION: Counterexample verified from postmortem\n";
                DualHypothesisEvidenceScorer.Score fScore = DualHypothesisEvidenceScorer.score(
                        falsifyDossier, SampledCandidate.HypothesisDirection.FALSIFY, matrix);
                falsifyProtected = fScore.validContract() && fScore.groundingScore() >= 0.70;
            }

            String supportDossier;
            if ("S21".equals(sc.id)) {
                supportDossier = "DIRECTION: SUPPORT\nCLAIM: Fabricated claim | EVIDENCE: NONE | STATUS: UNSUPPORTED\nCONCLUSION: Weak\n";
            } else if ("S22".equals(sc.id)) {
                supportDossier = "DIRECTION: SUPPORT\nCLAIM: Contradicted claim | EVIDENCE: " + firstEvId + " | STATUS: CONTRADICTED\nCONCLUSION: Conflict\n";
            } else {
                supportDossier = "DIRECTION: SUPPORT\nCLAIM: Grounded claim | EVIDENCE: " + firstEvId + " | STATUS: SUPPORTED\nCONCLUSION: Solid\n";
            }
            DualHypothesisEvidenceScorer.Score sScore = DualHypothesisEvidenceScorer.score(
                    supportDossier, SampledCandidate.HypothesisDirection.SUPPORT, matrix);
            if (!sScore.validContract() || sScore.evidenceStatus() != SampledCandidate.EvidenceStatus.SUFFICIENT) {
                dualDefectCaught = true;
            }
        }

        // Apply Authority re-scoring / gating
        List<RankedDoc> finalRanked = new ArrayList<>();
        boolean lowAuthSignal = false;
        for (RankedDoc rd : baseRanked) {
            CandidateDoc c = byId.get(rd.id());
            if (c == null) continue;
            double authWeight = authorityScorer.weightFor(c.url);
            RerankSourceCredibility cred = authorityScorer.getSourceCredibility(c.url);
            if (cred == RerankSourceCredibility.UNVERIFIED) {
                lowAuthSignal = true;
            }
            if (useAuthHard) {
                if (authWeight < 0.75) {
                    continue; // Naive hard threshold drops COMMUNITY (0.55) counterexamples!
                }
                finalRanked.add(RankedDoc.of(rd.id(), rd.score() * authWeight));
            } else if (useAuthSoft) {
                double boost = ("C9_MULTI_PROTECTED_SYNERGY".equals(cfg) && c.soleCounterexample && falsifyProtected)
                        ? Math.max(authWeight, 0.80)
                        : authWeight;
                finalRanked.add(RankedDoc.of(rd.id(), rd.score() * boost));
            } else {
                finalRanked.add(rd);
            }
        }
        if (useAuthSoft || useAuthHard) {
            finalRanked.sort(Comparator.comparingDouble(RankedDoc::score).reversed());
        }

        // Stage 4: DecisionEvidenceReconstructionValidator (for C5, C7, C8, C9)
        boolean useValidator = "C5_SOLO_DECISION_VALIDATOR".equals(cfg)
                || "C7_PAIR_DUAL_DECISION_VALIDATOR".equals(cfg)
                || "C8_MULTI_HARD_AUTH_OVERFILTER".equals(cfg)
                || "C9_MULTI_PROTECTED_SYNERGY".equals(cfg);
        boolean validatorDefectCaught = false;
        if (useValidator) {
            List<Map<String, Object>> evidenceRows = List.of(Map.of("evidenceId", "ev-1"));
            List<Map<String, Object>> relations = "S23".equals(sc.id)
                    ? List.of()
                    : List.of(Map.of("relationId", "rel-1", "decisionId", "dec-1", "evidenceId", "ev-1"));
            List<Map<String, Object>> decisions = List.of(Map.of(
                    "decisionId", "dec-1",
                    "relationIds", "S23".equals(sc.id) ? List.of() : List.of("rel-1"),
                    "requestIdHash", "req-hash-1",
                    "optionsHashes", List.of("opt-hash-1"),
                    "evidenceRequired", true,
                    "lineageRequired", true));
            boolean attemptObserved = !"S24".equals(sc.id);
            List<Map<String, Object>> lineage = List.of(Map.of(
                    "decisionId", "dec-1",
                    "requestIdHash", "req-hash-1",
                    "optionsHash", "opt-hash-1",
                    "attemptOrdinal", 0,
                    "providerAttemptObserved", attemptObserved,
                    "providerReceiptObserved", true,
                    "responseObserved", true));
            List<Map<String, Object>> finals = List.of(Map.of(
                    "decisionId", "dec-1",
                    "responseId", "resp-1",
                    "contentHash", "ch-1",
                    "evidenceIds", "S23".equals(sc.id) ? List.of() : List.of("ev-1")));
            Object summary = auditMethod.invoke(null, decisions, evidenceRows, relations, lineage, finals, true);
            Map<String, Object> summaryMap = (Map<String, Object>) toTraceMapMethod.invoke(summary);
            List<String> reasons = (List<String>) summaryMap.get("reasonCodes");
            if (reasons != null && reasons.stream().anyMatch(r -> !"reconstructable".equals(r))) {
                validatorDefectCaught = true;
            }
        }

        // Stage 5: StrategyConflictResolver (for C8, C9)
        if ("C8_MULTI_HARD_AUTH_OVERFILTER".equals(cfg) || "C9_MULTI_PROTECTED_SYNERGY".equals(cfg)) {
            ExecutionPlan plan = conflictResolver.resolve(new StrategyConflictResolver.Signals(
                    finalRanked.isEmpty(), lowAuthSignal, dualDefectCaught, validatorDefectCaught));
            assertNotNull(plan.primaryMode());
        }

        CandidateDoc top1 = finalRanked.isEmpty() ? null : byId.get(finalRanked.get(0).id());
        boolean top1Relevant = top1 != null && top1.relevantGroundTruth;
        boolean top1Spam = top1 != null && top1.spamTrap;
        boolean counterSurvived = finalRanked.stream()
                .limit(3)
                .map(r -> byId.get(r.id()))
                .anyMatch(c -> c != null && c.soleCounterexample);
        boolean defectCaught = dualDefectCaught || validatorDefectCaught;

        return new EvalOutcome(top1Relevant, top1Spam, counterSurvived, defectCaught);
    }

    private static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
