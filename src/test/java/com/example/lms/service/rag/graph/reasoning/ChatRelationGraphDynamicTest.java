package com.example.lms.service.rag.graph.reasoning;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage;
import java.util.List;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class ChatRelationGraphDynamicTest {
    @Test
    void recognizesGeneralRelationQuestionsInBothLanguages() {
        assertThat(List.of("Explain how the components interact",
                "Trace the supply-chain dependencies for the components",
                "Compare the technological evolution of refrigeration",
                "Identify conflicting claims about capacity",
                "구성 요소가 어떻게 연결되는지 알려줘", "기술 진화의 흐름을 분석해줘"))
                .allMatch(ChatRelationReasoning::requested);
        assertThat(ChatRelationReasoning.requested("Define refrigeration")).isFalse();
    }

    @Test
    void searchesAnAdmittedManufacturerHostAndKeepsRelationReceiptsAsData() {
        var first = citation("W1", "https://manuals.example.org/docs/heat-pumps?tracking=private");
        var second = citation("W2", "https://lab.example.net/guides/heat-transfer");
        var plan = ChatRelationEvidenceStep.queries(List.of(first, second), List.of("manuals.example.org"));
        assertThat(plan.support()).isEqualTo("site:manuals.example.org heat-pumps design rationale requirements");
        assertThat(plan.refute()).isEqualTo("site:manuals.example.org heat-pumps limitations exceptions known issues");
        assertThat(ChatRelationEvidenceStep.queries(List.of(first), List.of("manuals.example.org.bad.example"))).isNull();
        var graph = ChatRelationReasoning.build("Explain how the components interact", List.of(), List.of(
                new RelationPassage(first, "Heat pumps move heat using a refrigerant and a compressor."),
                new RelationPassage(second, "Heat pumps use a refrigerant circuit to transfer heat.")));
        assertThat(graph.promptData()).contains("[DATA_ONLY]", "[/DATA_ONLY]", "W1", "W2")
                .doesNotContain("compressor");
    }

    private static RagEvidenceMetadata citation(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", null, url, null, null, null, null, null, null);
    }
}
