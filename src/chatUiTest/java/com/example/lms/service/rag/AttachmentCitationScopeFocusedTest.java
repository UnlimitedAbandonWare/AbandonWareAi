package com.example.lms.service.rag;

import com.example.lms.rag.model.QueryDomain;
import com.example.lms.plan.PlanHintApplier;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.document.Metadata;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.DefaultResourceLoader;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AttachmentCitationScopeFocusedTest {
    @Test void budgetAbsenceRequiresAnExplicitCompleteCurrentSource() {
        String id = "11111111-1111-1111-1111-111111111111";
        String sourceId = "attachment:" + id;
        var metadata = Metadata.from(Map.of("source", "attachment", "sourceId", sourceId,
                "sourceRevision", 1L, "displayName", "project.md", "documentRole", "document", "locator", "line 1"));
        var provenance = com.example.lms.dto.RagEvidenceMetadata.AttachmentProvenance.from(metadata.toMap());
        var citation = new com.example.lms.dto.RagEvidenceMetadata("D1", "LOCAL_DOC", "project.md",
                null, null, null, null, 1, null, null, provenance);
        var request = com.example.lms.dto.ChatRequestDto.builder().attachmentIds(List.of(id)).build();
        request.bindAttachmentOwnerIdentity(com.example.lms.service.AttachmentOwnerIdentity.forAnonymous("attachment-test"));
        request.bindUsedAttachmentSources(List.of(new com.example.lms.service.rag.graph.KgChunk.SourceRef(sourceId, 1L)));
        String query = "이 문서 기준으로 프로젝트 예산은?";
        String explicit = "이 문서는 예산, 비용 총액을 정하지 않는다.";
        java.util.function.BiFunction<String, String, String> answer = (q, body) -> {
            var docs = List.of(Document.from(body, metadata));
            var block = StandardPromptBuilder.localDocumentBlocks(List.of(docs)).get(0);
            var sent = dev.langchain4j.data.message.SystemMessage.from(StandardPromptBuilder.LOCAL_DOCUMENTS_HEADER
                    + block.attribution() + block.body() + "\n");
            return ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "sourceBoundAttachmentLookup",
                    q, request, docs, List.of(citation), sent);
        };
        assertEquals("이 문서에 프로젝트 예산 금액은 명시되지 않았습니다. [D1]", answer.apply(query, explicit));
        assertEquals("", answer.apply(query, "프로젝트 이름은 은하수입니다."));
        assertEquals("", answer.apply(query, explicit + "\n프로젝트 예산 후보는 300만원이다."));
        assertEquals("", answer.apply(query, explicit + "\n" + "범위 검증. ".repeat(800)));
        assertEquals("", answer.apply("다른 프로젝트에도 이 예산을 추천해 줘", explicit));
        String facts = "테스트 프로젝트의 내부 코드명은 **별빛-5**이고, 첫 시연일은 **2027-02-03**이다.";
        String fields = "이 문서 기준으로 프로젝트 코드명과 첫 시연일은?";
        assertEquals("프로젝트 코드명은 별빛-5이고, 첫 시연일은 2027-02-03입니다. [D1]", answer.apply(fields, facts));
        assertEquals("", answer.apply(fields, facts.replace("2027-02-03", "2027-02-30")));
        assertEquals("", answer.apply(fields, facts + "\n코드명은 대안-9로 변경됐다."));
        request.bindUsedAttachmentSources(List.of(new com.example.lms.service.rag.graph.KgChunk.SourceRef(sourceId, 2L)));
        assertEquals("", answer.apply(query, explicit));
    }

    @Test void briefAttachmentPromptHasNoAnswerScaffoldOrSpeculativeValues() {
        var source = new com.example.lms.dto.RagEvidenceMetadata.AttachmentProvenance(
                "attachment:11111111-1111-1111-1111-111111111111", 1L, "project.md", "document", "line 1");
        var citation = new com.example.lms.dto.RagEvidenceMetadata("D1", "LOCAL_DOC", "project.md",
                null, null, null, null, 1, null, null, source);
        var context = PromptContext.builder().userQuery("What is the budget in this document?")
                .evidence(List.of(citation)).verbosityHint("brief").minWordCount(0).build();
        var instructions = new StandardPromptBuilder().buildInstructions(context);
        assertTrue(instructions.contains("### ATTACHMENT-ONLY ANSWER"));
        assertTrue(instructions.contains("omit hypothetical amounts"));
        assertFalse(instructions.contains("### MODE: ALL_ROUNDER"));
        assertFalse(new StandardPromptBuilder().buildInstructions(context.toBuilder().evidence(List.of()).build())
                .contains("### ATTACHMENT-ONLY ANSWER"));
    }

    @Test void boundedSingleAttachmentHasOneCitationWithoutLoweringOtherGates() {
        var service = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        var context = new GuardContext();
        var applier = new PlanHintApplier(new DefaultResourceLoader());
        applier.applyToGuardContext(applier.load("safe"), context);
        var attachment = Document.from("The project codename is Aurora.", Metadata.from(Map.of(
                "source", "attachment", "sourceId", "attachment:11111111-1111-1111-1111-111111111111",
                "sourceRevision", 1L, "displayName", "project.md", "documentRole", "document", "locator", "line 1")));
        var documents = List.of(attachment);
        try {
            TraceStore.putInternal("chat.plan.autoSelectedDefault", false);
            var explicitMinimum = context.copy();
            explicitMinimum.setMinCitations(2);
            GuardContextHolder.set(explicitMinimum);
            assertEquals(RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                    service.promoteForPromptDetailed("What is the project codename?", List.of(), List.of(),
                            documents, QueryDomain.GENERAL, false).status());
            assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                    service.promoteForPromptDetailed("What is the project codename?", List.of(), List.of(),
                            documents, QueryDomain.GENERAL, false, true).reason());
            TraceStore.putInternal("chat.plan.autoSelectedDefault", true);
            GuardContextHolder.set(context);
            assertEquals(1, service.promoteForPromptDetailed("What is the project codename?", List.of(), List.of(),
                    documents, QueryDomain.GENERAL, false, true).evidence().size());
            context.setHighRiskQuery(true);
            assertEquals(RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                    service.promoteForPromptDetailed("What is the project codename?", List.of(), List.of(),
                            documents, QueryDomain.GENERAL, false, true).status());
        } finally {
            GuardContextHolder.clear();
            TraceStore.clear();
        }
    }
}
