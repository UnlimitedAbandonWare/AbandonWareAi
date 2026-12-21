package com.example.lms.service.postprocess;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class FinalAnswerPostProcessorCitationIntegrityTest {
    static final String URL = "https://example.org/mission(1)?id=17";
    static final RagEvidenceMetadata SOURCE = source("W1", URL);
    static final FinalAnswerPostProcessor PROCESSOR = new FinalAnswerPostProcessor(new OutputSanitizer());

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void authoritativeEmptyCannotBorrowTraceEvidenceEvenAfterClaimPass() {
        TraceStore.put("rag.evidence.public", List.of(Map.of("marker", "W1", "kind", "WEB")));
        var result = finish("The launch is planned. [W1] [Official report W1](" + URL + ")", List.of(), true);
        assertTrue(result.changed());
        assertFalse(result.content().contains("[W1]"));
        assertFalse(result.content().contains(URL));
        assertTrue(result.content().contains("Official report"));
        assertEquals("The launch is planned. [W1]",
                PROCESSOR.process(new FinalAnswerPostProcessor.Request("The launch is planned. [W1]")).content());
    }

    @Test
    void documentSectionsBindWithoutAuthorizingRoutesOrChangedQueries() {
        String anchor = "[W1](" + URL + "#overview)";
        assertEquals(java.util.Set.of("W1"),
                FinalAnswerPostProcessor.citedWebMarkers(anchor, null, List.of(SOURCE)));
        assertTrue(finish("Result " + anchor, List.of(SOURCE), true).content().contains(anchor));
        for (String suffix : List.of("#/other", "#!page", "#%2Fother", "#%21page", "&extra=1#overview")) {
            assertTrue(FinalAnswerPostProcessor.citedWebMarkers(
                    "[W1](" + URL + suffix + ")", null, List.of(SOURCE)).isEmpty(), suffix);
        }
    }

    @Test
    void oneExactUrlCanBindTwiceButAnEditedQueryCannotBind() {
        String valid = "[W1](<" + URL + "> \"Source\")";
        String body = "Announcement " + valid + ". Confirmation " + valid + ". "
                + "[Claim W1](" + URL.replace("17", "18") + ") [W2]";
        String content = finish(body, List.of(SOURCE), true).content();
        assertEquals(2, content.split(java.util.regex.Pattern.quote(valid), -1).length - 1);
        assertTrue(content.contains("Claim"));
        assertFalse(content.contains("id=18"));
        assertFalse(content.contains("W2"));
    }

    @Test
    void distinctPassagesOnOneUrlCanBindButDuplicateRangesCannot() {
        var first = new RagEvidenceMetadata("W1", "WEB", "Opening", URL, null, 10, 12, 1, null, null);
        var second = new RagEvidenceMetadata("W2", "WEB", "Result", URL, null, 80, 84, 2, null, null);
        var duplicate = new RagEvidenceMetadata("W3", "WEB", "Duplicate", URL, null, 80, 84, 3, null, null);
        assertTrue(finish("Result [W2].", List.of(first, second), true).content().contains("[W2]"));
        String both = finish("Opening [W1]. Result [W2]. Duplicate [W3].",
                List.of(first, second, duplicate), true).content();
        assertTrue(both.contains("[W1]"));
        assertTrue(both.contains("[W2]"));
        assertFalse(both.contains("[W3]"));
    }

    @Test
    void replacesModelSuppliedAppendixRangeWithApprovedPassage() {
        var first = new RagEvidenceMetadata("W1", "WEB", "Opening", URL, null, 10, 12, 1, null, null);
        var second = new RagEvidenceMetadata("W2", "WEB", "Result", URL, null, 80, 84, 2, null, null);
        for (String heading : List.of("---\n### Sources", "### References")) {
            String body = "Result [W2].\n\n" + heading + "\n- [W2] Draft - " + URL + " (line 10-12)";
            var result = finish(body, List.of(first, second), true);
            assertTrue(result.content().contains("- [W2] Result - " + URL + " (line 80-84)"), heading);
            assertFalse(result.content().contains("(line 10-12)"), heading);
            assertTrue(result.memoryContent().contains("(line 80-84)"), heading);
        }
    }

    @Test
    void conflictingRowsAndCanonicalAliasesDoNotAuthorizeAnotherMarker() {
        String content = finish("A [W1], B [W2], C [W3].", List.of(SOURCE, SOURCE,
                source("W2", "https://example.org/doc%2Fpart"),
                source("W3", "https://example.org/doc%2fpart")), true).content();
        assertFalse(content.contains("[W1]"));
        assertTrue(content.contains("[W2]"));
        assertFalse(content.contains("[W3]"));
    }

    @Test
    void literalSpansDoNotExemptAdjacentCitationsOrReferenceDefinitions() {
        String body = """
                `[W9]` and \\[W8] and $[W7]$ and <code>[W6]</code>. Unbound [W5].

                ~~~md
                [W4]
                ~~~

                    [W3]

                A [Useful title][W1] and [W1].

                [W1]: https://example.org/wrong
                """;
        String content = finish(body, List.of(SOURCE), true).content();
        for (String literal : List.of("`[W9]`", "\\[W8]", "$[W7]$", "<code>[W6]</code>",
                "~~~md\n[W4]\n~~~", "    [W3]", "Useful title", "and [W1]")) {
            assertTrue(content.contains(literal), literal);
        }
        assertFalse(content.contains("[W5]"));
        assertFalse(content.contains("https://example.org/wrong"));
        assertFalse(content.contains("[Useful title][W1]"));
    }

    @Test
    void preservesMarkersInQuotedAndListCodeBlocksWithoutTreatingThemAsCitations() {
        String body = "A sensor uses a capacitive element.";
        for (String code : List.of(
                "> ~~~java\n> [W2]\n> ~~~",
                "- ~~~java\n  [W2]\n  ~~~",
                "- > ~~~java\n  > [W2]\n  > ~~~")) {
            String mixed = body + " [W1].\n\n" + code;
            assertEquals(mixed, finish(mixed, List.of(SOURCE), true).content());

            TraceStore.put("factVerifier.judgeUnavailable", true);
            String onlyCode = body + "\n\n" + code.replace("W2", "W1");
            var result = finish(onlyCode, List.of(SOURCE), false);
            assertEquals(onlyCode, result.content());
            assertFalse(result.memorySaveAllowed());
        }
    }

    @Test
    void detectsProseCitationAfterAnUnclosedListFenceEndsAtDedent() {
        TraceStore.put("factVerifier.judgeUnavailable", true);
        String body = "- Setup\n\n  ~~~java\n  [W2]\n\nThe sensor measures humidity [W1].";
        var result = finish(body, List.of(SOURCE), false);
        assertEquals("citation_verification_incomplete", result.reasonCode());
        assertTrue(result.content().endsWith(body));
        assertFalse(result.memorySaveAllowed());
    }

    @Test
    void preservesPairedDisplayMathWithoutUsingItsMarkersOrHeadings() {
        TraceStore.put("factVerifier.judgeUnavailable", true);
        String equation = "A display example.\n\n$$\n[W1]\n$$";
        assertEquals(equation, finish(equation, List.of(SOURCE), false).content());

        for (String citedBody : List.of(
                "Intro.\n\n$$\n### Sources\n$$\n\nThe sensor measures humidity [W1].",
                "$$x\n### Sources\n$$\n\nClaim [W1].",
                "\\[\n### Sources\n\\]\n\nClaim [W1].",
                "Claim [W1]. An example is $[W2]$.",
                "Claim [W1]. Escape: \\[W2].",
                "The estimate is $5 and the sensor uses a capacitive element [W1].",
                "The estimate is $5 [W1] and the upper price is $10.",
                "Intro.\n\n$$\n\nClaim [W1].\n\n~~~txt\n$$\n[W2]\n~~~",
                "\\[\n\nClaim [W1].\n\n~~~txt\n\\]\n[W2]\n~~~")) {
            var result = finish(citedBody, List.of(SOURCE), false);
            assertEquals("citation_verification_incomplete", result.reasonCode(), citedBody);
            assertTrue(result.content().endsWith(citedBody));
            assertFalse(result.memorySaveAllowed());
        }
    }

    @Test
    void requestFreezesEvidenceAndMemoryCannotRetainUnboundCitations() {
        List<RagEvidenceMetadata> evidence = new ArrayList<>(List.of(SOURCE));
        var request = request("Answer [W1].", "Memory [W4].", evidence, true);
        evidence.clear();
        var result = PROCESSOR.process(request);
        assertEquals(List.of(SOURCE), request.finalEvidence());
        assertTrue(result.content().contains("[W1]"));
        assertTrue(result.memorySaveAllowed());
        assertFalse(result.memoryContent().contains("W4"));
    }

    static RagEvidenceMetadata source(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", "Source", url, null, null, null, 1, null, null);
    }

    static FinalAnswerPostProcessor.Result finish(String text, List<RagEvidenceMetadata> evidence, boolean verified) {
        return PROCESSOR.process(request(text, text, evidence, verified));
    }

    private static FinalAnswerPostProcessor.Request request(String body, String memory,
            List<RagEvidenceMetadata> evidence, boolean verified) {
        return new FinalAnswerPostProcessor.Request(body, memory, verified, verified, true, false,
                false, false, false, null, evidence);
    }
}
