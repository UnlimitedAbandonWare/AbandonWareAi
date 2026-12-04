package com.example.lms.prompt;

import com.example.lms.domain.enums.VisionMode;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.guard.GuardProfile;
import com.example.lms.rag.model.QueryDomain;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.regex.Pattern;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class StandardPromptBuilderNonCitableContextTest {
    private static final Pattern WEB_MARKER = Pattern.compile("\\[W[0-9]+]");
    private final StandardPromptBuilder builder = new StandardPromptBuilder();

    @Test
    void emptyCitableEvidenceKeepsWebAsBackgroundWithoutCitationMarkers() {
        String url = "https://example.test/unpromoted";
        Content web = Content.from(TextSegment.from("Unpromoted web fact", Metadata.from("url", url)));
        var context = PromptContext.builder()
                .userQuery("What is the unpromoted fact?")
                .web(List.of(web))
                .evidence(List.of())
                .build();

        String prompt = builder.build(List.of(context), "What is the unpromoted fact?");
        String instructions = builder.buildInstructions(context);

        assertTrue(prompt.contains("Unpromoted web fact"));
        assertTrue(prompt.contains("[WEB BACKGROUND - do not cite]"));
        assertTrue(prompt.contains("do not cite them or assign citation markers"));
        assertFalse(WEB_MARKER.matcher(prompt).find());
        assertTrue(instructions.contains("Do not cite the background web context"));
        assertFalse(instructions.contains("distinct supported context"));
        assertFalse(instructions.contains("마커를 붙이고"));
        assertFalse(WEB_MARKER.matcher(instructions).find());
    }

    @Test
    void groundedOverviewUsesExactPromotedPassagesAndKeepsOtherTextInBackground() {
        String first = "https://example.test/release";
        String second = "https://example.test/spec";
        String query = "What is the new compiler and what does it support?";
        var context = PromptContext.builder().userQuery(query).queryDomain(QueryDomain.GENERAL)
                .web(List.of(web(first, "The compiler is a build tool."),
                        web("https://example.test/background", "Unconfirmed: the compiler supports every platform."),
                        web(second, "Cross compilation is supported on Linux only.")))
                .evidence(List.of(evidence("W1", first), evidence("W3", second)))
                .build();

        String instructions = builder.buildInstructions(context);
        String prompt = builder.build(context);

        assertTrue(instructions.contains("Lead with the supported identity"));
        assertTrue(instructions.contains("distinct supported context and useful facts"));
        assertTrue(instructions.contains("Preserve qualifiers and state material gaps briefly"));
        assertTrue(prompt.contains("[W1]\n| The compiler is a build tool."));
        assertTrue(prompt.contains("[W3]\n| Cross compilation is supported on Linux only."));
        assertTrue(prompt.indexOf("[W1]\n") < prompt.indexOf("[W3]\n"));
        assertFalse(prompt.contains("[W2]"));

        assertFalse(builder.buildInstructions(context.toBuilder().guardProfile(GuardProfile.STRICT).build())
                .contains("distinct supported context"));
        assertFalse(builder.buildInstructions(context.toBuilder().verbosityHint("brief").minWordCount(0).build())
                .contains("distinct supported context"));
    }

    private static RagEvidenceMetadata evidence(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", "Release", url, null, null, null, 1, null, null);
    }

    private static Content web(String url, String text) {
        return Content.from(TextSegment.from(text, Metadata.from("url", url)));
    }

    @Test
    void ordinaryOverviewKeepsUsefulIndependentExplanationWithUnrelatedOrPartialEvidence() {
        String query = "What is a Bloom filter and when is it useful?";
        String url = "https://example.test/reference";
        var base = PromptContext.builder().userQuery(query).queryDomain(QueryDomain.GENERAL)
                .ragEnabled(true).build();

        assertTrue(builder.buildInstructions(base).contains("Answer from your own knowledge"));
        for (String passage : List.of("A bowerbird decorates its nest.",
                "A Bloom filter is a probabilistic membership test.")) {
            var context = base.toBuilder().web(List.of(web(url, passage))).evidence(List.of(evidence("W1", url)))
                    .build();
            String instructions = builder.buildInstructions(context);
            assertTrue(instructions.contains("answer independently explainable parts as uncited general background"));
            assertTrue(instructions.contains("Cite evidence-backed claims with the current marker of their supporting passage"));
            assertFalse(instructions.contains("reply '정보 없음'"));
        }
    }

    @Test
    void sourceBoundPromptKeepsUnsupportedPointsUnconfirmed() {
        String url = "https://example.test/reference";
        var context = PromptContext.builder().userQuery("Use only this source to explain Bloom filters.")
                .queryDomain(QueryDomain.GENERAL).guardProfile(GuardProfile.STRICT).visionMode(VisionMode.STRICT)
                .web(List.of(web(url, "A bowerbird decorates its nest."))).evidence(List.of(evidence("W1", url)))
                .build();

        String instructions = builder.buildInstructions(context);
        assertTrue(instructions.contains("Respect the requested source scope"));
        assertTrue(instructions.contains("mark unsupported source-dependent points as unconfirmed"));
        assertTrue(instructions.contains("Do NOT fabricate information not present in the snippets"));
        assertFalse(instructions.contains("as uncited general background"));

        String noSourceInstructions = builder.buildInstructions(context.toBuilder()
                .ragEnabled(true).web(List.of()).evidence(List.of()).build());
        assertTrue(noSourceInstructions.contains("Use only relevant passages permitted by the requested source scope"));
        assertFalse(noSourceInstructions.contains("Answer from your own knowledge"));
    }

    @Test
    void fileScopedElaborationWithWebEvidenceDoesNotGrantIndependentBackground() {
        String url = "https://example.test/reference";
        var context = PromptContext.builder().userQuery("Tell me more")
                .queryDomain(QueryDomain.GENERAL).verbosityHint("deep").fileContext("Confine this turn to the attachment.")
                .web(List.of(web(url, "An unrelated web passage."))).evidence(List.of(evidence("W1", url)))
                .generalBackgroundAllowed(true).build();

        String instructions = builder.buildInstructions(context);
        assertTrue(instructions.contains("Respect the requested source scope"));
        assertFalse(instructions.contains("as uncited general background"));
        assertFalse(instructions.contains("Answer the general question directly"));
    }

    @Test
    void promotedWebEvidenceMarkerIsExactAndUnpromotedRowsStayBackground() {
        String unpromotedUrl = "https://example.test/unpromoted";
        String promotedUrl = "https://example.test/promoted";
        Content unpromoted = Content.from(TextSegment.from("Unpromoted row", Metadata.from("url", unpromotedUrl)));
        Content promoted = Content.from(TextSegment.from("Promoted row", Metadata.from("url", promotedUrl)));
        var evidence = new RagEvidenceMetadata("W2", "WEB", "Promoted", promotedUrl,
                null, null, null, 2, null, null);
        var context = PromptContext.builder()
                .userQuery("Compare the rows")
                .web(List.of(unpromoted, promoted))
                .evidence(List.of(evidence))
                .build();

        String prompt = builder.build(List.of(context), "Compare the rows");
        String instructions = builder.buildInstructions(context);

        assertTrue(prompt.contains("[W2] kind=WEB; title=Promoted; source=" + promotedUrl));
        assertTrue(prompt.contains("[W2]\n| Promoted row\n"));
        assertTrue(prompt.contains("[WEB BACKGROUND - do not cite]\n| Unpromoted row\n"));
        assertFalse(prompt.contains("[W1]\n"));
        var markers = WEB_MARKER.matcher(prompt).results()
                .map(result -> result.group().substring(1, result.group().length() - 1))
                .distinct().toList();
        assertEquals(List.of("W2"), markers);
        assertTrue(instructions.contains("CITABLE EVIDENCE METADATA에 나열된 현재 마커만"));
        assertFalse(instructions.contains("[W1]"));
    }
}
