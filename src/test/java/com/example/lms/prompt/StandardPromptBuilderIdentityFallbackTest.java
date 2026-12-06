package com.example.lms.prompt;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class StandardPromptBuilderIdentityFallbackTest {

    private final StandardPromptBuilder builder = new StandardPromptBuilder();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void unresolvedEntityWithoutEvidenceOverridesGeneralBackgroundAllowance() {
        var ctx = PromptContext.builder()
                .userQuery("Hebi가 뭐냐?")
                .unresolvedEntityIdentity(true)
                .unresolvedEntityName("Hebi")
                .generalBackgroundAllowed(true)
                .ragEnabled(true)
                .build();

        String instructions = builder.buildInstructions(ctx);

        assertThat(instructions)
                .startsWith("### INSTRUCTIONS:")
                .contains("no verifiable evidence", "Do NOT commit to a single homonym", "\"Hebi\"")
                .doesNotContain("give a concise answer from established general knowledge");
    }

    @Test
    void unresolvedIdentityWithOnlyUncitableCandidatesUsesExistingCluesBeforeAsking() {
        Content candidate = Content.from(TextSegment.from("The candidate contains an unrelated use of the name."));
        var ctx = PromptContext.builder()
                .userQuery("마르델이 뭐야?")
                .unresolvedEntityIdentity(true)
                .unresolvedEntityName("마르델")
                .ragEnabled(true)
                .web(List.of(candidate))
                .evidence(List.of())
                .build();

        assertThat(builder.buildInstructions(ctx))
                .startsWith("### INSTRUCTIONS: The available sources give no verifiable evidence")
                .contains("alternative spelling", "transcription", "attachment observations",
                        "only if an essential clue is still missing after permitted research")
                .doesNotContain("answer cautiously from general knowledge", "where the name appeared");
    }

    @Test
    void unresolvedEntityWithEvidenceEnforcesHomonymSeparation() {
        Content c1 = Content.from(TextSegment.from("Hebi is a virtual artist vocalist.", Metadata.from(Map.of("url", "https://hebi.co.kr"))));
        var ev1 = new RagEvidenceMetadata("W1", "WEB", "Hebi Official", "https://hebi.co.kr", null, null, null, null, null, null);
        var ctx = PromptContext.builder()
                .userQuery("Hebi가 뭐냐?")
                .unresolvedEntityIdentity(true)
                .unresolvedEntityName("Hebi")
                .ragEnabled(true)
                .web(List.of(c1))
                .evidence(List.of(ev1))
                .build();

        String instructions = builder.buildInstructions(ctx);

        assertThat(instructions)
                .contains("### ENTITY IDENTITY DISAMBIGUATION", "distinct homonymous entities")
                .doesNotContain("no verifiable evidence of the identity", "one brief clarifying question");
    }

    @Test
    void timelessConceptKeepsGeneralBackgroundAllowedWithoutUnresolvedGuard() {
        var ctx = PromptContext.builder()
                .userQuery("Heap이 뭐야?")
                .unresolvedEntityIdentity(false)
                .generalBackgroundAllowed(true)
                .ragEnabled(false)
                .build();

        String instructions = builder.buildInstructions(ctx);

        assertThat(instructions)
                .contains("Use established general knowledge at the requested level of detail")
                .contains("omit unused sources and URLs")
                .doesNotContain("no verifiable evidence", "ENTITY IDENTITY DISAMBIGUATION");
    }

    @Test
    void unresolvedEntityPromptAllowsConditionalPossibilitiesOverBareRefusal() {
        var ctx = PromptContext.builder()
                .userQuery("로스트가 뭐야?")
                .unresolvedEntityIdentity(true)
                .unresolvedEntityName("로스트")
                .generalBackgroundAllowed(true)
                .ragEnabled(true)
                .build();

        String instructions = builder.buildInstructions(ctx);

        assertThat(instructions)
                .contains("no verifiable evidence", "Do NOT commit to a single homonym",
                        "likely distinct meanings labeled as unconfirmed rather than returning a bare refusal");
    }
}
