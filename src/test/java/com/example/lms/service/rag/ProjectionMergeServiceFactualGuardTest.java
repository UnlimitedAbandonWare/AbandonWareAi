package com.example.lms.service.rag;

import com.example.lms.orchestration.control.RagControlRuntimeAdapter;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;

class ProjectionMergeServiceFactualGuardTest {
    private static final String GROUNDED = "The current sources do not establish that claim.";
    private static final String CREATIVE = "An unofficial side quest.";
    private static final String HEADER = "### (실험적 아이디어 · 비공식)";

    private final ProjectionMergeService service = new ProjectionMergeService();

    @AfterEach
    void clearRequestContext() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {"Orion Valley Mira", "별빛 계곡에서 미라가 누구야?", "Brainstorm Labs",
            "What is fictional worldbuilding?", "Imagine Dragons", "Is Mira a fictional character?",
            "'상상해 줘'라는 표현의 뜻"})
    void factualQueryKeepsOnlyTheGroundedDraft(String query) {
        request(query);
        assertEquals(GROUNDED, service.mergeDualView(GROUNDED, CREATIVE));
        assertEquals("", service.mergeDualView(null, CREATIVE));
    }

    @Test
    void missingRequestContextCannotAuthorizeProjection() {
        assertEquals(GROUNDED, service.mergeDualView(GROUNDED, CREATIVE));
    }

    @ParameterizedTest
    @ValueSource(strings = {"Brainstorm a side quest for Mira.", "Please brainstorm three side quests.",
            "Invent a fictional side quest.",
            "미라의 가상 이야기를 창작해 줘."})
    void explicitCreativeRequestKeepsTheExistingBlockFormat(String query) {
        request(query);
        String block = "\n\n---\n" + HEADER + "\n" + CREATIVE;
        assertEquals(GROUNDED + block, service.mergeDualView(GROUNDED, HEADER + "\n" + CREATIVE));
        assertEquals(GROUNDED + block, service.mergeDualView(GROUNDED + block, CREATIVE));
        assertEquals(GROUNDED + "\n\n---\n### Custom\n" + CREATIVE,
                service.merge(GROUNDED, CREATIVE, Map.of("free-header", "### Custom")));
        assertEquals(GROUNDED, service.merge(GROUNDED, CREATIVE, Map.of("keep-free-side-notes", false)));
    }

    @Test
    void retrievalBoundCreativeRequestDoesNotAppendAnUnverifiedSection() {
        request("Brainstorm a side quest using the retrieved sources.");
        RagControlRuntimeAdapter.capturePresentationInput(RagControlRuntimeAdapter.RuntimeInput.evidenceNeeded(true));
        assertEquals(GROUNDED, service.mergeDualView(GROUNDED, CREATIVE));
    }

    @Test
    void effectiveWebSearchAlsoReservesTheDraftForVerification() {
        request("Brainstorm a side quest for Mira.");
        TraceStore.put("web.evidenceSupplier.webEnabled", true);
        assertEquals(GROUNDED, service.mergeDualView(GROUNDED, CREATIVE));
    }

    @Test
    void recoveredWebEvidenceAlsoReservesTheDraftForVerification() {
        request("Brainstorm a side quest for Mira.");
        TraceStore.put("chat.search.autoDecision.draftRecoveryAccepted", true);
        assertEquals(GROUNDED, service.mergeDualView(GROUNDED, CREATIVE));
    }

    @Test
    void explicitMissingEvidenceDirectiveTakesPriorityOverBrainstorming() {
        request("Brainstorm a side quest. If no reliable evidence is available, return evidence_needed.");
        assertEquals(GROUNDED, service.mergeDualView(GROUNDED, CREATIVE));
    }

    @Test
    void polishCannotReintroduceTheApplicationSectionOnFactualTurns() {
        String marker = "\n\n---\n" + HEADER + "\n";
        request("Orion Valley Mira");
        assertEquals(GROUNDED, service.normalizeMergedView(GROUNDED + marker + CREATIVE));
        request("Brainstorm a side quest for Mira.");
        assertEquals(GROUNDED + marker + CREATIVE,
                service.normalizeMergedView(GROUNDED + marker + HEADER + "\n" + CREATIVE));
    }

    private static void request(String query) {
        var context = GuardContext.defaultContext();
        context.setUserQuery(query);
        GuardContextHolder.set(context);
    }
}
