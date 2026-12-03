package com.example.lms.service.rag;

import com.example.lms.service.guard.VectorPoisonGuard;
import com.example.lms.vector.EmbeddingFingerprint;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** Shares the retrieval input and query cache with local cosine reranking. */
@Component
final class RetrievalQueryEmbedding {
    private final String instructionPrefix;
    private final boolean shareLocalQuery;
    @Autowired(required = false)
    private VectorPoisonGuard vectorPoisonGuard;

    RetrievalQueryEmbedding(
            @Value("${embedding.ollama.retrieval-query-instruction:}") String instruction,
            @Value("${embedding.provider:${embeddings.provider:ollama}}") String provider,
            @Value("${embeddings.provider:}") String legacyProvider,
            @Value("${embedding.api-lane.enabled:true}") boolean apiLane,
            @Value("${embedding.fallback.enabled:false}") boolean backup,
            @Value("${embedding.port-fallback.enabled:false}") boolean portFallback,
            @Value("${embedding.cross-gpu-fallback.enabled:false}") boolean crossGpuFallback) {
        boolean localOllama = !apiLane && !backup
                && "ollama".equals(EmbeddingFingerprint.resolveProvider(provider, legacyProvider));
        instructionPrefix = localOllama && !instruction.isBlank() ? "Instruct: " + instruction.strip() + "\nQuery:" : "";
        shareLocalQuery = localOllama && !portFallback && !crossGpuFallback;
    }

    Embedding forRetrieval(EmbeddingModel model, String query) {
        return model.embed(instructionPrefix + query).content();
    }

    Embedding forRerank(EmbeddingModel model, String query) {
        if (!shareLocalQuery) return model.embed(TextSegment.from(query)).content();
        String input = vectorPoisonGuard == null ? query : vectorPoisonGuard.sanitizeQueryForVectorSearch(query);
        return forRetrieval(model, input);
    }
}
