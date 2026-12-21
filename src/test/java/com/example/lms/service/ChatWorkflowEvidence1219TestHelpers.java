package com.example.lms.service;

import com.example.lms.service.guard.EvidenceAwareGuard.EvidenceDoc;
import dev.langchain4j.rag.content.Content;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Run against refactor/final helper only; the baseline deliberately has no extracted helper. */
class ChatWorkflowEvidence1219TestHelpers {
    @Test void appendRetainsPartialMutableOutputOnFailureAndStopsBeforeVectorLane() {
        var out = new ArrayList<EvidenceDoc>();
        var calls = new ArrayList<String>();
        var failure = new IllegalStateException("synthetic conversion failure");
        var thrown = assertThrows(IllegalStateException.class, () -> ChatWorkflowEvidenceDocs.append(out,
                Arrays.asList(null,null,null), Arrays.asList((Content)null), (doc,index,vector) -> {
                    calls.add(index + ":" + vector);
                    if (index == 2) throw failure;
                    return new EvidenceDoc("id:" + index,"title","snippet");
                }));
        assertSame(failure, thrown);
        assertEquals(List.of("1:false", "2:false"), calls);
        assertEquals(List.of("id:1"), out.stream().map(EvidenceDoc::id).toList());
        out.add(new EvidenceDoc("mutable","title","snippet"));
        assertEquals(2, out.size());
    }
    @Test void nullContentStillConsumesAnIndexAndVectorNumbersContinue() {
        var out = new ArrayList<EvidenceDoc>();
        int next = ChatWorkflowEvidenceDocs.append(out, Arrays.asList((Content)null), Arrays.asList((Content)null),
                (doc,index,vector) -> new EvidenceDoc((vector ? "vector:" : "web:") + index,"title","snippet"));
        assertEquals(3, next);
        assertEquals(List.of("web:1","vector:2"), out.stream().map(EvidenceDoc::id).toList());
    }
    @Test void conversionPreservesEvaluationOrderAndDoesNotReadPastFailure() {
        var calls = new ArrayList<String>();
        assertThrows(IllegalArgumentException.class, () -> ChatWorkflowEvidenceDocs.convert(null,7,true,
                (doc,index,vector) -> {calls.add(index + ":" + vector); return "id";},
                doc -> {calls.add("title"); throw new IllegalArgumentException("synthetic title failure");},
                doc -> {calls.add("snippet"); return "snippet";}));
        assertEquals(List.of("7:true","title"), calls);
    }
}
