package com.example.lms.service.rag.auth;

import ai.djl.util.Utils;
import com.example.lms.search.TraceStore;
import com.example.lms.service.config.HyperparameterService;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.rag.BiEncoderReranker;
import com.example.lms.service.rag.EmbeddingModelCrossEncoderReranker;
import com.example.lms.service.rag.detector.GameDomainDetector;
import com.example.lms.service.scoring.AdaptiveScoringService;
import com.example.lms.service.subject.SubjectResolver;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.embedding.onnx.allminilml6v2q.AllMiniLmL6V2QuantizedEmbeddingModel;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.ResourceLock;
import org.junit.jupiter.api.parallel.Resources;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.stream.Collectors;

import static com.example.lms.service.rag.auth.AuthorityRerankComboMeasureTest.Label.*;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class AuthorityRerankComboMeasureTest {
    private static final String QUERY = "Northlake commuter rail cancellation refund eligibility";
    private static final int K = 3;

    // The transit service and every snippet are fictional. URLs are ranking metadata only.
    private static final List<Snippet> FIXTURE = List.of(
            new Snippet(RUMOR, "refund-leaks.invalid/full-refund", "Commuter rail cancellation refund eligibility: all cancelled trains supposedly qualify for instant cash refunds."),
            new Snippet(PRESS, "reuters.com/fixture/refunds", "The commuter rail operator confirmed passengers can claim a refund after a cancelled train."),
            new Snippet(COMMUNITY, "reddit.com/fixture/refund-form", "I used the refund claim form after my morning train was cancelled and got the fare back."),
            new Snippet(OFFICIAL, "fictional-transit.gov/fixture/fare-claims", "When we cancel your service, submit the unused ticket for a full fare reimbursement."),
            new Snippet(RUMOR, "rail-whispers.invalid/eligibility", "Commuter rail cancellation refund eligibility reportedly extends to any train cancellation, without a ticket or proof of purchase."),
            new Snippet(PRESS, "bbc.com/fixture/strike", "Rail unions announced a strike after talks with commuter service management broke down."),
            new Snippet(COMMUNITY, "stackoverflow.com/fixture/ticket-parser", "How do I parse commuter ticket numbers from a downloaded CSV file?"),
            new Snippet(OFFICIAL, "fictional-transit.gov/fixture/cancelled-trains", "Commuter rail riders whose trains are cancelled can claim a ticket refund through the passenger portal."),
            new Snippet(RUMOR, "rail-whispers.invalid/vouchers", "An anonymous screenshot claims cancelled trains earn an extra voucher on top of the commuter rail refund."),
            new Snippet(PRESS, "bloomberg.com/fixture/budget", "The board approved a capital budget for station renovations and new ticket machines."),
            new Snippet(COMMUNITY, "github.com/fixture/train-map", "This open source map shows wheelchair access at suburban train stations."),
            new Snippet(OFFICIAL, "fictional-transit.gov/fixture/unused-fares", "Cancellation refunds apply to unused commuter tickets bought before the scheduled departure."),
            new Snippet(RUMOR, "refund-leaks.invalid/fare-double", "A forwarded message promises double fare compensation after any delay, citing unnamed staff."),
            new Snippet(PRESS, "nytimes.com/fixture/station", "Commuters welcomed the reopening of a station closed for repairs last winter."),
            new Snippet(COMMUNITY, "gitlab.com/fixture/timetable", "Volunteers are updating the evening train timetable for the community trip planner."),
            new Snippet(OFFICIAL, "fictional-transit.gov/fixture/lost-property", "File a lost property report if you left a bag or umbrella in a carriage."),
            new Snippet(RUMOR, "platform-tips.invalid/receipts", "A circulating post says handwritten receipts will soon replace all electronic rail tickets."),
            new Snippet(PRESS, "wsj.com/fixture/survey", "A passenger survey found weekend rail use increased after new bike racks were installed."),
            new Snippet(COMMUNITY, "reddit.com/fixture/travel-tips", "Which end of the platform has the shortest walk to the east exit?"),
            new Snippet(OFFICIAL, "fictional-transit.gov/fixture/bike-storage", "Fold bicycles before boarding and keep the doorway clear during the morning peak."),
            new Snippet(RUMOR, "platform-tips.invalid/free-weekends", "An unsigned flier claims all weekend travel will be free starting next month."),
            new Snippet(PRESS, "reuters.com/fixture/hearing", "Officials will hold a public hearing on proposed changes to suburban station parking."),
            new Snippet(COMMUNITY, "superuser.com/fixture/schedule-feed", "My home dashboard stopped displaying the train schedule feed last week."),
            new Snippet(OFFICIAL, "fictional-transit.gov/fixture/station-hours", "The south entrance opens at six each morning and closes after the last departure.")
    );

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    @ResourceLock(Resources.SYSTEM_PROPERTIES)
    void measuresAuthorityAndEmbeddingOrderingOnTheSameFixture() throws NoSuchAlgorithmException {
        List<Content> candidates = FIXTURE.stream().map(Snippet::content).toList();
        Map<String, Label> labels = FIXTURE.stream().collect(Collectors.toUnmodifiableMap(Snippet::url, Snippet::label));
        assertThat(candidates).hasSize(24);
        for (Label label : Label.values()) {
            assertThat(labels.values().stream().filter(label::equals).count()).isEqualTo(6);
        }
        String hash = fixtureHash();
        System.out.printf("fixture_sha256=%s snippets=%d k=%d%n", hash, candidates.size(), K);
        assertThat(hash).isEqualTo("68b2d1743710f1e47c73b7920eaade00a0a5bf457da4e731c43c13c2a0e66d60");

        var authority = new AuthorityScorer("", "", "", "", "", "", "", "", "",
                1.0, 0.85, 0.80, 0.70, 0.55, 0.25);
        List<Content> byAuthority = candidates.stream()
                .sorted(Comparator.comparingDouble((Content row) ->
                        authority.decayFor(authority.getSourceCredibility(url(row)))).reversed())
                .toList();
        assertThat(measure("authority", candidates, byAuthority, labels)).isEqualTo(new Metrics(3, 0));

        EmbeddingModel model = loadOfflineModel();
        var parameters = mock(HyperparameterService.class);
        // Keep all candidates so the three arms measure ordering with the same denominator.
        when(parameters.getDouble("rerank.score-cutoff.local", Double.NaN)).thenReturn(-1.0);
        when(parameters.getDouble("rerank.score-cutoff.ce", Double.NaN)).thenReturn(-1.0);
        var biEncoder = new BiEncoderReranker(model, null, null, null, null, null, parameters, null);
        List<Content> byEmbedding = biEncoder.rerank(QUERY, candidates, candidates.size());
        assertThat(TraceStore.get("rerank.api.attempted")).isEqualTo(false);
        assertThat(TraceStore.get("rerank.chain.backend")).isEqualTo("embedding_cosine");
        Metrics embedding = measure("embedding", candidates, byEmbedding, labels);

        var combined = combinedReranker(model, authority, parameters);
        List<Content> byCombination = combined.rerank(QUERY, candidates, candidates.size());
        assertThat(TraceStore.get("rag.embeddingCrossEncoderReranker.suppressed.rerank")).isNull();
        assertThat(byCombination).isNotEqualTo(candidates);
        Metrics combination = measure("combined", candidates, byCombination, labels);
        assertThat(embedding).as("embedding metrics").isEqualTo(new Metrics(1, 1));
        assertThat(combination).as("combined metrics").isEqualTo(new Metrics(2, 0));
    }

    private static EmbeddingModel loadOfflineModel() {
        // MiniLM loads model and tokenizer resources from its JAR during initialization.
        String key = "ai.djl.offline";
        String previous = System.setProperty(key, "true");
        try {
            assertThat(Utils.isOfflineMode()).as("DJL tokenizer offline mode").isTrue();
            return new AllMiniLmL6V2QuantizedEmbeddingModel();
        } finally {
            if (previous == null) {
                System.clearProperty(key);
            } else {
                System.setProperty(key, previous);
            }
        }
    }

    private static EmbeddingModelCrossEncoderReranker combinedReranker(
            EmbeddingModel model, AuthorityScorer authority, HyperparameterService parameters) {
        var knowledge = mock(KnowledgeBaseService.class);
        var detector = mock(GameDomainDetector.class);
        when(detector.detect(QUERY)).thenReturn("GENERAL");
        var synergy = mock(AdaptiveScoringService.class);
        // Keep the existing formula's subject, generic-document, and synergy adjustments neutral.
        String subject = SubjectResolver.guessSubjectFromQueryStatic(knowledge, "GENERAL", QUERY);
        if (!subject.isBlank()) {
            assertThat(FIXTURE).noneMatch(row -> row.text().toLowerCase(Locale.ROOT)
                    .contains(subject.toLowerCase(Locale.ROOT)));
        }
        return new EmbeddingModelCrossEncoderReranker(model, knowledge, detector, synergy, null,
                authority, parameters, null);
    }

    private static Metrics measure(String arm, List<Content> candidates, List<Content> ranked,
                                   Map<String, Label> labels) {
        assertThat(ranked).as(arm + " candidate set").containsExactlyInAnyOrderElementsOf(candidates);
        List<Label> top = ranked.subList(0, K).stream().map(row -> labels.get(url(row))).toList();
        int official = (int) top.stream().filter(OFFICIAL::equals).count();
        int rumors = (int) top.stream().filter(RUMOR::equals).count();
        System.out.printf(Locale.ROOT, "%s official_precision@3=%.6f (%d/%d) rumor_in_top3=%d top3=%s%n",
                arm, official / (double) K, official, K, rumors, top);
        return new Metrics(official, rumors);
    }

    private static String fixtureHash() throws NoSuchAlgorithmException {
        String canonical = QUERY + "\n" + FIXTURE.stream()
                .map(row -> row.label() + "\t" + row.url() + "\t" + row.text() + "\n")
                .collect(Collectors.joining());
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(canonical.getBytes(StandardCharsets.UTF_8)));
    }

    private static String url(Content row) {
        return row.textSegment().metadata().getString("url");
    }

    enum Label { OFFICIAL, PRESS, COMMUNITY, RUMOR }

    private record Snippet(Label label, String locator, String text) {
        String url() {
            return "https://" + locator;
        }

        Content content() {
            return Content.from(TextSegment.from(text, Metadata.from(Map.of("url", url()))));
        }
    }

    private record Metrics(int officialHits, int rumors) {}
}
