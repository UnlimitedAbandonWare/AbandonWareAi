package ai.abandonware.nova.orch.compress;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

class DynamicContextSinglePassGuardTest {
    @Test
    void composeKeepsReversedRelationsButDeduplicatesAnExactRepeat() {
        assertReversedRelationsPreserved("Alice", "Bob");
        assertReversedRelationsPreserved("A", "B");
        assertPassagesPreserved("Alice grants Bob access to systems during regular business days.",
                "Bob grants Alice access to systems during regular business days, normally.", "Alice Bob access");
    }

    private void assertReversedRelationsPreserved(String subject, String object) {
        assertPassagesPreserved(subject + " grants " + object + " access.",
                object + " grants " + subject + " access.", subject + " " + object + " access");
    }

    @Test
    void composeKeepsSignedCausalNegativeAndTemporalDifferencesAtTheSameLocator() {
        String change = "The reported rate change for Quartz Relay was ";
        String explanation = " shutdown while the mandatory rolling validation window remained open.";
        String permission = "The written operational policy explicitly ";
        String policy = " Quartz Relay requests from registered emergency operators during maintenance.";
        assertPassagesPreserved(change + "+5 units for registered operators in the normal baseline.",
                change + "-5 units for registered operators in the normal baseline.", "Quartz Relay rate");
        assertPassagesPreserved(permission + "allows" + policy, permission + "prohibits" + policy,
                "Quartz Relay requests");
        assertPassagesPreserved("Quartz Relay resumed before the" + explanation,
                "Quartz Relay resumed after the" + explanation, "Quartz Relay shutdown");
        assertPassagesPreserved("Quartz Relay resumed because of the" + explanation,
                "Quartz Relay resumed despite the" + explanation, "Quartz Relay shutdown");
    }

    @Test
    void appliedSpreadPreservesDifferentLocatorsOnOnePageWithinItsHostCap() {
        var properties = new NovaOrchestrationProperties();
        var config = properties.getRagCompressor();
        config.setAblationPressureThreshold(0.0d);
        config.setAnchorProbeEnabled(true);
        config.setProbeMode("spread");
        config.setDynamicGateEnabled(false);
        var composer = new DynamicContextCompressor(properties);
        var first = spreadPassage("shared", "page", "article-7", "Alice grants Bob access", 0.95);
        var second = spreadPassage("shared", "page", "article-8", "Bob grants Alice access", 0.95);
        var third = spreadPassage("shared", "other", "article-9", "Alice and Bob use regional access", 0.2);
        var result = composer.composeForPrompt("Alice Bob access", List.of(first, second, first, third,
                spreadPassage("one", "page", "other-1", "Alice access planning handbook", 0.7),
                spreadPassage("two", "page", "other-2", "Bob access guidance for teams", 0.7),
                spreadPassage("three", "page", "other-3", "Alice and Bob access rules", 0.7)), List.of());
        assertEquals(Boolean.TRUE, TraceStore.get("prompt.context.composer.spreadProbe.applied"));
        assertEquals(Boolean.FALSE, TraceStore.get("prompt.context.composer.spreadProbe.failSoft"));
        assertEquals(5, result.web().size());
        assertEquals(java.util.Set.of("article-7", "article-8", "other-1", "other-2", "other-3"), result.web()
                .stream().map(item -> metadata(item).get("locator")).collect(java.util.stream.Collectors.toSet()));
    }

    private static Content spreadPassage(String host, String page, String locator, String text, double score) {
        var source = provenance("https://" + host + ".example.org/" + page, locator, locator);
        source.put("authorityScore", score);
        source.put("rerankConfidence", score);
        source.put("noveltyScore", score);
        return content(text + " for Quartz network security operations during the scheduled weekly maintenance window.",
                source);
    }

    private void assertPassagesPreserved(String first, String second, String query) {
        var properties = new NovaOrchestrationProperties();
        var config = properties.getRagCompressor();
        config.setAblationPressureThreshold(0.0d);
        config.setAnchorProbeEnabled(false);
        config.setDynamicGateEnabled(false);
        var compressor = new DynamicContextCompressor(properties);
        var source = provenance("https://synthetic-evidence.go.kr/regulation", "article-7", "Regulation/7");
        var forward = content(first, source);
        var reverse = content(second, source);

        var composition = compressor.composeForPrompt(query,
                List.of(forward, reverse, forward), List.of());

        assertTrue(composition.decision().activated());
        assertEquals(2, composition.web().size());
        var texts = composition.web().stream().map(item -> item.textSegment().text()).toList();
        assertTrue(texts.contains(forward.textSegment().text()));
        assertTrue(texts.contains(reverse.textSegment().text()));
        for (var item : composition.web()) assertProvenancePreserved(source, metadata(item));
    }


    @BeforeEach
    void clearTraceBefore() {
        TraceStore.clear();
    }

    @AfterEach
    void clearTraceAfter() {
        TraceStore.clear();
    }

    @Test
    void compressPreservesCitationLocatorAndOfficialAnchorMetadata() {
        DynamicContextCompressor compressor = new DynamicContextCompressor(new NovaOrchestrationProperties());
        String anchor = "horizon";
        Map<String, Object> provenance = provenance(
                "https://example.org/research/horizon",
                "doc-7#paragraph-4",
                "Document/doc-7 -> Section/2 -> Paragraph/4");
        String originalText = longEvidenceText(anchor, "alpha");

        Content compressed = compressor.compress(anchor, List.of(content(originalText, provenance)), 3, 240, 160).get(0);

        assertTrue(compressed.textSegment().text().length() < originalText.length());
        assertTrue(compressed.textSegment().text().contains(anchor));
        Map<String, Object> metadata = metadata(compressed);
        assertProvenancePreserved(provenance, metadata);
        assertEquals("true", String.valueOf(metadata.get("compressed_pass_done")));
        assertEquals("true", String.valueOf(metadata.get("_nova.compressed")));
    }

    @Test
    void compressReturnsInputWithoutWorkWhenEveryDocumentIsAlreadyCompressed() {
        DynamicContextCompressor compressor = new DynamicContextCompressor(new NovaOrchestrationProperties());
        String originalText = longEvidenceText("horizon", "sealed-all");
        Map<String, Object> metadataInput = provenance(
                "https://example.org/research/sealed-all",
                "doc-8#paragraph-1",
                "Document/doc-8 -> Section/1 -> Paragraph/1");
        metadataInput.put("_nova.compressed", "true");
        Content sealed = content(originalText, metadataInput);
        List<Content> docs = List.of(sealed);

        List<Content> result = compressor.compress("horizon", docs, 3, 120, 80);

        assertSame(docs, result);
        assertSame(sealed, result.get(0));
        assertEquals(originalText, result.get(0).textSegment().text());
        assertProvenancePreserved(metadataInput, metadata(result.get(0)));
    }

    @Test
    void compressDoesNotRecompressSealedDocumentsMixedWithFreshEvidence() {
        DynamicContextCompressor compressor = new DynamicContextCompressor(new NovaOrchestrationProperties());
        String anchor = "horizon";
        String sealedUrl = "https://example.org/research/sealed-mixed";
        String freshUrl = "https://example.net/research/fresh-mixed";
        String sealedText = longEvidenceText(anchor, "sealed-mixed");
        String freshText = longEvidenceText(anchor, "fresh-mixed");
        Map<String, Object> sealedMetadata = provenance(
                sealedUrl,
                "doc-9#paragraph-2",
                "Document/doc-9 -> Section/2 -> Paragraph/2");
        sealedMetadata.put("compressed_pass_done", "true");
        Content sealed = content(sealedText, sealedMetadata);
        Content fresh = content(freshText, provenance(
                freshUrl,
                "doc-10#paragraph-3",
                "Document/doc-10 -> Section/3 -> Paragraph/3"));

        List<Content> result = compressor.compress(anchor, List.of(sealed, fresh), 4, 220, 140);

        Content sealedOut = findByUrl(result, sealedUrl);
        assertNotNull(sealedOut);
        assertSame(sealed, sealedOut);
        assertEquals(sealedText, sealedOut.textSegment().text());
        assertProvenancePreserved(sealedMetadata, metadata(sealedOut));

        Content freshOut = findByUrl(result, freshUrl);
        assertNotNull(freshOut);
        assertNotSame(fresh, freshOut);
        assertTrue(freshOut.textSegment().text().length() < freshText.length());
        assertEquals("true", String.valueOf(metadata(freshOut).get("compressed_pass_done")));
        assertProvenancePreserved(metadata(fresh), metadata(freshOut));
    }

    @Test
    void composeForPromptKeepsSealedTextIntactAndPreservesCitationLocators() {
        NovaOrchestrationProperties props = new NovaOrchestrationProperties();
        NovaOrchestrationProperties.RagCompressorProps cfg = props.getRagCompressor();
        cfg.setTargetChars(80);
        cfg.setMaxCharsPerContent(180);
        cfg.setAnchorWindowChars(120);
        cfg.setMinDocs(1);
        cfg.setMaxDocs(4);
        cfg.setMaxContents(4);
        cfg.setAnchorProbeEnabled(false);
        cfg.setDynamicGateEnabled(false);
        DynamicContextCompressor compressor = new DynamicContextCompressor(props);
        String anchor = "horizon";
        String sealedUrl = "https://example.org/research/sealed-compose";
        String freshUrl = "https://example.net/research/fresh-compose";
        String sealedText = longEvidenceText(anchor, "sealed-compose");
        String freshText = longEvidenceText(anchor, "fresh-compose");
        Map<String, Object> sealedMetadata = provenance(
                sealedUrl,
                "doc-11#paragraph-4",
                "Document/doc-11 -> Section/4 -> Paragraph/4");
        sealedMetadata.put("compressed_pass_done", "true");
        Content sealed = content(sealedText, sealedMetadata);
        Content fresh = content(freshText, provenance(
                freshUrl,
                "doc-12#paragraph-5",
                "Document/doc-12 -> Section/5 -> Paragraph/5"));

        DynamicContextCompressor.PromptContextComposition composition =
                compressor.composeForPrompt("horizon evidence", List.of(sealed, fresh), List.of());

        assertTrue(composition.decision().activated());
        assertEquals(2, composition.web().size());
        Content sealedOut = findByUrl(composition.web(), sealedUrl);
        assertNotNull(sealedOut);
        assertEquals(sealedText, sealedOut.textSegment().text());
        assertProvenancePreserved(sealedMetadata, metadata(sealedOut));

        Content freshOut = findByUrl(composition.web(), freshUrl);
        assertNotNull(freshOut);
        assertTrue(freshOut.textSegment().text().length() < freshText.length());
        assertProvenancePreserved(metadata(fresh), metadata(freshOut));
        assertEquals("true", String.valueOf(metadata(freshOut).get("compressed_pass_done")));
    }

    @Test
    void composeKeepsTheBoundedPublisherAndRequestedOriginWindowsContiguous() {
        NovaOrchestrationProperties props = new NovaOrchestrationProperties();
        var cfg = props.getRagCompressor();
        cfg.setTargetChars(80);
        cfg.setMaxCharsPerContent(180);
        cfg.setAnchorWindowChars(120);
        cfg.setMinDocs(1);
        cfg.setMaxDocs(4);
        cfg.setMaxContents(4);
        cfg.setAnchorProbeEnabled(false);
        cfg.setDynamicGateEnabled(false);
        var compressor = new DynamicContextCompressor(props);
        String url = "https://docs.example.org/public/project";
        String purpose = "Atlas mirrors approved manifests for independent review.";
        String source = "Atlas project overview. " + "General information about deployment patterns. ".repeat(11)
                + purpose + " Ordinary project notes. ".repeat(15) + " Atlas index and catalog.";
        for (String originKey : List.of("publisherOriginExcerpt", "provider")) {
            Map<String, Object> metadata = provenance(url, "readme#overview", "Document/readme");
            metadata.put(originKey, "provider".equals(originKey) ? "requested_document" : "true");
            var composed = compressor.composeForPrompt("Atlas index catalog",
                    List.of(content(source, metadata)), List.of());
            assertTrue(composed.decision().activated());
            assertEquals(source, findByUrl(composed.web(), url).textSegment().text());
            assertEquals(source, compressor.compress("Atlas index catalog", List.of(content(source, metadata)),
                    4, 180, 120).get(0).textSegment().text());
        }
    }

    private static Content content(String text, Map<String, Object> metadata) {
        return Content.from(TextSegment.from(text, Metadata.from(metadata)));
    }

    private static Map<String, Object> metadata(Content content) {
        return content.textSegment().metadata().toMap();
    }

    private static Content findByUrl(List<Content> docs, String url) {
        for (Content doc : docs == null ? List.<Content>of() : docs) {
            if (doc != null && url.equals(String.valueOf(metadata(doc).get("url")))) {
                return doc;
            }
        }
        return null;
    }

    private static Map<String, Object> provenance(String url, String locator, String graphPath) {
        Map<String, Object> metadata = new LinkedHashMap<>();
        metadata.put("url", url);
        metadata.put("source", url);
        metadata.put("locator", locator);
        metadata.put("graphPath", graphPath);
        metadata.put("officialAnchor", "official:" + locator);
        metadata.put("official_anchor", "legacy:" + locator);
        metadata.put("sourceId", "source:" + locator);
        return metadata;
    }

    private static void assertProvenancePreserved(Map<String, Object> expected, Map<String, Object> actual) {
        for (String key : List.of("url", "source", "locator", "graphPath", "officialAnchor", "official_anchor", "sourceId")) {
            assertEquals(expected.get(key), actual.get(key), key);
        }
    }

    private static String longEvidenceText(String anchor, String salt) {
        String filler = ("Background note " + salt + " describes unrelated measurement context. ").repeat(12);
        String anchorSentence = "The " + anchor
                + " calibration record keeps qualifier limits, uncertainty, and citation context for audit. ";
        String tail = ("Tail note " + salt + " expands supplemental provenance explanation. ").repeat(12);
        return filler + anchorSentence + tail;
    }
}
