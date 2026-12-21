package com.example.lms.api;

import com.example.lms.dto.RagEvidenceMetadata;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatHarmonyCitationPublicationTest {
    private static final String GOOD_URL = "https://example.org/public/evidence";
    private static final String WRONG_URL = "https://example.net/unbound";

    @Test
    void videoStyleZeroEvidenceBodyDoesNotLeakBareMarkers() {
        String body = "Alpha is described in one short answer [W1]. A second sentence repeats it [W1].";

        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", body, List.of());

        assertFalse(visible.contains("[W1]"));
        assertTrue(visible.contains("Alpha is described"));
        assertTrue(visible.contains("second sentence"));
    }

    @Test
    void zeroEvidenceMarkerOnlyBodyKeepsNoEvidenceFallback() {
        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", "[W1] [W1]", List.of());

        assertEquals("검색 결과가 질문과 충분히 맞지 않아 답변을 구성하기 어렵습니다.", visible);
    }

    @Test
    void mixedMappedAndUnknownBareMarkersKeepOnlyTheUniqueMappedMarker() {
        var evidence = List.of(web("W1", GOOD_URL));

        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", "First fact [W1]. Second fact [W99].", evidence);

        assertTrue(visible.contains("[W1]"));
        assertFalse(visible.contains("[W99]"));
    }

    @Test
    void mappedBareAndLinkedCitationsRemainResolvable() {
        var evidence = List.of(web("W1", GOOD_URL));
        String body = "Bare fact [W1]. Linked fact [W1](" + GOOD_URL + "). Repeated fact [W1].";

        assertEquals(body, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", body, evidence));
    }

    @Test
    void wrongUrlsAndDuplicateEvidenceMarkersAreNotResolvable() {
        var evidence = List.of(web("W1", GOOD_URL));
        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha",
                "Wrong [W1](" + WRONG_URL + "). Right [W1](" + GOOD_URL + ").", evidence);

        assertFalse(visible.contains(WRONG_URL));
        assertTrue(visible.contains("[W1](" + GOOD_URL + ")"));

        var duplicateEvidence = List.of(
                web("W1", GOOD_URL),
                web("W1", "https://example.org/public/other"));
        String duplicateVisible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha",
                "Bare [W1]. Link [W1](" + GOOD_URL + ").", duplicateEvidence);

        assertFalse(duplicateVisible.contains("[W1]"));
        assertFalse(duplicateVisible.contains(GOOD_URL));
    }

    @Test
    void nonWebOrUnsafeEvidenceDoesNotBindABareMarker() {
        var localOnly = List.of(source("W1", "LOCAL", GOOD_URL));
        var unsafeUserInfo = List.of(web("W1", "https://user:pass@example.org/public/evidence"));
        var unsafeLocalhost = List.of(web("W1", "http://localhost/evidence"));

        for (var evidence : List.of(localOnly, unsafeUserInfo, unsafeLocalhost)) {
            String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), "Explain alpha", "Fact [W1].", evidence);
            assertFalse(visible.contains("[W1]"), String.valueOf(evidence));
        }
    }

    @Test
    void referenceStyleInjectionIsNotPublishedAsCitationSyntax() {
        var evidence = List.of(web("W1", GOOD_URL));
        String injected = "Fact [W1][injected].\n\n[injected]: " + WRONG_URL;

        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", injected, evidence);

        assertFalse(visible.contains("[W1][injected]"));
        assertFalse(visible.contains(WRONG_URL));

        String markerDefinition = "Fact [W1].\n\n[W1]: " + WRONG_URL;
        String visibleDefinition = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", markerDefinition, evidence);

        assertFalse(visibleDefinition.contains("[W1]: " + WRONG_URL));
        assertFalse(visibleDefinition.contains(WRONG_URL));
    }

    @Test
    void sparseTraceDoesNotDisableUnboundBareMarkerCleanup() {
        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                new HashMap<>(), "Explain alpha", "Sparse trace fact [W1].", List.of());

        assertFalse(visible.contains("[W1]"));
        assertTrue(visible.contains("Sparse trace fact"));
    }

    @Test
    void literalEscapedAndCodeExamplesKeepTheirMeaning() {
        String literal = "Escaped: \\[W1]\n"
                + "Inline: `[W1](" + WRONG_URL + ")`\n"
                + "```text\n[W1]\n```";

        assertEquals(literal, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Show the syntax examples", literal, List.of()));
    }

    @Test
    void unsupportedTraceCleanupStillKeepsLiteralEscapedAndCodeMarkers() {
        String body = "Unsupported prose [W1]. Escaped \\[W2]\n"
                + "Inline `[W3](" + WRONG_URL + ")`\n"
                + "```text\n[W4]\n```";

        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                unsupportedZeroEvidence(), "Explain alpha", body, List.of());

        assertFalse(visible.contains("prose [W1]"));
        assertTrue(visible.contains("Escaped \\[W2]"));
        assertTrue(visible.contains("`[W3](" + WRONG_URL + ")`"));
        assertTrue(visible.contains("```text\n[W4]\n```"));
    }

    @Test
    void tildeFenceKeepsCitationExamplesAndSpacingDuringProseCleanup() {
        String code = "~~~~text\n  [W1]  \\[W1]\n~~~\n[W2]\n~~~~";
        String body = "Unsupported prose [W99].\n\n" + code;

        assertEquals("Unsupported prose.\n\n" + code,
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                        unsupportedZeroEvidence(), "Explain alpha", body, List.of()));
    }

    @Test
    void quotedTildeFenceKeepsLiteralMarkerWhileProseMarkerIsRemoved() {
        String code = "> ~~~text\n> Citation [W99] code\n> ~~~";
        String body = code + "\n\nUnsupported prose [W99].";

        assertEquals(code + "\n\nUnsupported prose.",
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                        unsupportedZeroEvidence(), "Explain alpha", body, List.of()));
    }

    @Test
    void unclosedQuotedTildeFenceEndsBeforeUnquotedProse() {
        String code = "> ~~~text\n> Citation [W99] code";
        String body = code + "\n\nUnsupported prose [W99].";

        assertEquals(code + "\n\nUnsupported prose.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", body, List.of()));
    }

    @Test
    void bareQuoteLineStaysInsideUnclosedQuotedFence() {
        String code = "> ~~~text\n> Line1 [W99]\n>\n> Line3 [W99]";
        String body = code + "\n\nUnsupported prose [W99].";

        assertEquals(code + "\n\nUnsupported prose.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                unsupportedZeroEvidence(), "Explain alpha", body, List.of()));
    }

    @Test
    void nestedQuotedFenceEndsWhenQuoteDepthDrops() {
        String code = "> > ~~~text\n> > Inner [W99]";
        String body = code + "\n> Outer prose [W99].";

        assertEquals(code + "\n> Outer prose.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", body, List.of()));
    }

    @Test
    void unclosedQuotedBacktickFenceEndsBeforeUnquotedProse() {
        String code = "> ```text\n> Code [W99]";
        String body = code + "\n\nUnsupported prose [W99].";

        assertEquals(code + "\n\nUnsupported prose.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                unsupportedZeroEvidence(), "Explain alpha", body, List.of()));
    }

    @Test
    void boundProseCitationSurvivesAfterAnUnclosedQuotedFence() {
        String code = "> ~~~text\n> Literal [W99]";
        String body = code + "\n\nSupported prose [W1]. Unsupported prose [W99].";

        assertEquals(code + "\n\nSupported prose [W1]. Unsupported prose.",
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                        approved(), "Explain alpha", body, List.of(web("W1", GOOD_URL))));
    }

    @Test
    void referenceDefinitionIsPreservedOnlyInsideTheQuotedFence() {
        String code = "> ~~~text\r\n> [W99]: https://example.com";
        String body = code + "\r\n\r[W99]: https://example.com\n\nTrailing prose.";

        assertEquals(code + "\r\n\r\nTrailing prose.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", body, List.of()));
    }

    @Test
    void inlineCodePreservesMarkerAcrossLazyBlockquoteContinuation() {
        String body = "> Quoted `\nOutside [W99] `.";

        assertEquals(body, shapeWithoutEvidence(body));
    }

    @Test
    void blankLineAndQuoteDepthIncreaseBreakInlineCode() {
        String body = "Opening `\n\nUnsupported [W99] `\n\nOpening `\n> Quoted [W99] `.";

        assertEquals("Opening `\n\nUnsupported `\n\nOpening `\n> Quoted `.", shapeWithoutEvidence(body));
    }

    @Test
    void quoteReentryAfterLazyLinePreservesInlineCodeUntilQuoteDepthIncreases() {
        String sameDepth = "> Quoted `\nOutside\n> Next [W99] `.";
        String shallowerDepth = "> > Deep `\nOutside\n> Mid [W99] `.";

        assertEquals(sameDepth, shapeWithoutEvidence(sameDepth));
        assertEquals(shallowerDepth, shapeWithoutEvidence(shallowerDepth));
        assertEquals("> Quoted `\nOutside\n> > Deeper `.",
                shapeWithoutEvidence("> Quoted `\nOutside\n> > Deeper [W99] `."));
    }

    @Test
    void quotedAtxHeadingBacktickDoesNotShieldFollowingProseMarker() {
        assertEquals("> # Heading `\n> Prose `.", shapeWithoutEvidence("> # Heading `\n> Prose [W99] `."));
    }

    @Test
    void atxHeadingPreservesOnlyItsInlineCodeMarker() {
        assertEquals("# Heading `[W99]` prose.", shapeWithoutEvidence("# Heading `[W99]` prose [W99]."));
    }

    @Test
    void setextUnderlineBreaksInlineCodeBeforeFollowingProse() {
        assertEquals("Heading `\n---\nProse `.", shapeWithoutEvidence("Heading `\n---\nProse [W99] `."));
    }

    @Test
    void thematicBreakBreaksInlineCodeBeforeFollowingProse() {
        assertEquals("Opening `\n* * *\nProse `.", shapeWithoutEvidence("Opening `\n* * *\nProse [W99] `."));
    }

    @Test
    void newListItemBreaksInlineCodeFromPreviousItem() {
        assertEquals("- Item 1 `\n- Item 2 `.", shapeWithoutEvidence("- Item 1 `\n- Item 2 [W99] `."));
    }

    @Test
    void escapedBacktickDoesNotOpenInlineCode() {
        assertEquals("> Escaped \\` prose `.", shapeWithoutEvidence("> Escaped \\` prose [W99] `."));
    }

    @Test
    void escapedBackslashAllowsFollowingBacktickToOpenInlineCode() {
        assertEquals("Double \\\\`code [W99]` prose.",
                shapeWithoutEvidence("Double \\\\`code [W99]` prose [W99]."));
    }

    @Test
    void backslashInsideInlineCodeDoesNotEscapeClosingBacktick() {
        assertEquals("`code \\` prose `", shapeWithoutEvidence("`code \\` prose [W99]`"));
    }

    @Test
    void unboundProseMarkerBeforeParentheticalIsRemovedInsteadOfEscaped() {
        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", "Example fact [W99] (aside).", List.of());

        assertEquals("Example fact (aside).", visible);
    }

    @Test
    void deliberateExactOutputRetainsMarkerLiteral() {
        assertEquals("[W1]", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Reply with [W1] only", "[W1]", List.of()));
    }

    @Test
    void citationShapingPreservesMathAndEscapedMarkersAlongsideBoundEvidence() {
        String body = "A verified claim [W1]. Formula $x_{[W2]}$ and \\[W3].";
        assertEquals(body, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Explain alpha", body, List.of(web("W1", GOOD_URL))));
    }

    @Test
    void citationShapingPreservesPairedDisplayMathButRemovesUnboundProseMarkers() {
        String source = "Math:\n\n$$\nx_{[W2]}\n$$\n\n\\[\ny_{\\[W3]}\n\\]\n\nUnbound [W99].";
        String expected = "Math:\n\n$$\nx_{[W2]}\n$$\n\n\\[\ny_{\\[W3]}\n\\]\n\nUnbound.";
        assertEquals(expected, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                unsupportedZeroEvidence(), "Explain alpha", source, List.of()));
    }

    @Test
    void inlineMathDoesNotShieldUnboundCitationLinksOrCurrencyProse() {
        assertEquals("Unmatched $x_{}.", shapeWithoutEvidence("Unmatched $x_{[W99]}."));
        assertEquals("Costs $5 to $10.", shapeWithoutEvidence("Costs $5 [W99] to $10."));
        assertEquals("Formula $x_{}$.",
                shapeWithoutEvidence("Formula $x_{[W99](https://example.org/$x$)}$."));
        assertEquals("Formula $x_{}$.",
                shapeWithoutEvidence("Formula $x_{[W99](https://example.org/evidence)}$."));
    }

    private static String shapeWithoutEvidence(String body) {
        return ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(approved(), "Explain alpha", body, List.of());
    }

    private static RagEvidenceMetadata web(String marker, String url) {
        return source(marker, "WEB", url);
    }

    private static RagEvidenceMetadata source(String marker, String kind, String url) {
        return new RagEvidenceMetadata(marker, kind, null, url, null, null, null, null, null, null);
    }

    private static Map<String, Object> unsupportedZeroEvidence() {
        Map<String, Object> meta = approved();
        meta.put("finalAnswer.evidenceReleaseRequired", false);
        meta.put("finalAnswer.releaseReason", "evidence_unverified_release");
        meta.put("prompt.citableEvidenceCount", 0);
        meta.put("prompt.citableEvidenceRenderedCount", 0);
        meta.put("rag.evidence.promotion.promotedCount", 0);
        return meta;
    }

    private static Map<String, Object> approved() {
        return new HashMap<>(Map.of("finalAnswer.releaseStatus", "APPROVE", "finalAnswer.releaseAllowed", true));
    }
}
