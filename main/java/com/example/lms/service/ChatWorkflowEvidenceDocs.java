package com.example.lms.service;

import com.example.lms.service.guard.EvidenceAwareGuard.EvidenceDoc;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.function.Function;

/** Shared conversion; callers retain their distinct limits and exception boundaries. */
final class ChatWorkflowEvidenceDocs {
    private ChatWorkflowEvidenceDocs() {}

    @FunctionalInterface
    interface Locator {
        String apply(Content content, int index, boolean vector);
    }

    @FunctionalInterface
    interface Converter {
        EvidenceDoc apply(Content content, int index, boolean vector);
    }

    static EvidenceDoc convert(Content content, int index, boolean vector, Locator locator,
            Function<Content, String> title, Function<Content, String> snippet) {
        return new EvidenceDoc(locator.apply(content, index, vector), title.apply(content), snippet.apply(content));
    }

    static int append(List<EvidenceDoc> out, List<Content> web, List<Content> vectors, Converter converter) {
        int index = 1;
        if (web != null) {
            for (Content content : web) {
                out.add(converter.apply(content, index, false));
                index++;
            }
        }
        if (vectors != null) {
            for (Content content : vectors) {
                out.add(converter.apply(content, index, true));
                index++;
            }
        }
        return index;
    }
}
