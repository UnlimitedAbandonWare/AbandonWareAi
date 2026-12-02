package com.example.lms.service.vector;

import com.example.lms.vector.FingerprintAwareEmbeddingStore;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingStore;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ApplicationListener;
import org.springframework.stereotype.Component;

/**
 * Warms the one-time Pinecone index describe/host verification off the first user
 * chat turn. Fires once on ApplicationReadyEvent and resolves the host on a daemon
 * thread; a failure only logs and the adapter's lazy host() path stays authoritative.
 * Gate: {@code nova.retrieval.vector.warmup.enabled} (default true).
 */
@Component
@ConditionalOnProperty(name = "nova.retrieval.vector.warmup.enabled", havingValue = "true", matchIfMissing = true)
public class PineconeVectorIndexWarmup implements ApplicationListener<ApplicationReadyEvent> {
    private final ObjectProvider<EmbeddingStore<TextSegment>> pineconeStore;

    public PineconeVectorIndexWarmup(
            @Qualifier("pineconeEmbeddingStore") ObjectProvider<EmbeddingStore<TextSegment>> pineconeStore) {
        this.pineconeStore = pineconeStore;
    }

    @Override
    public void onApplicationEvent(ApplicationReadyEvent event) {
        EmbeddingStore<TextSegment> store = pineconeStore.getIfAvailable();
        while (store instanceof FingerprintAwareEmbeddingStore wrapped) {
            store = wrapped.primaryWriteDelegate();
        }
        if (!(store instanceof PineconeVectorStoreAdapter adapter)) {
            LoggerFactory.getLogger("rag.pipeline").debug(
                    "[rag-pipeline] stage=vector operation=warmup status=skipped reason=no_pinecone_store");
            return;
        }
        Thread warm = new Thread(adapter::warmup, "pinecone-index-warmup");
        warm.setDaemon(true);
        warm.start();
    }
}
