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
                .doesNotContain("returned no verifiable evidence");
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
                .doesNotContain("no verifiable evidence", "ENTITY IDENTITY DISAMBIGUATION");
    }
}
