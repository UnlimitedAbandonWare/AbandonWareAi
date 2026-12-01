package com.example.lms.vector;

import dev.langchain4j.data.embedding.Embedding;

/**
 * An {@link Embedding} tagged at production time with the fingerprint of the
 * model that actually produced the vector. {@code ApiLaneEmbeddingModel} tags
 * each result at the moment the producing delegate is known, and
 * {@link FingerprintAwareEmbeddingStore} stamps that fingerprint so a lane
 * trip between embed and add cannot mark a segment with the wrong space.
 *
 * <p>Equality stays class-scoped (the superclass uses {@code getClass()}), so
 * a tagged instance never compares equal to an untagged one.
 */
public final class FingerprintedEmbedding extends Embedding {

    private final EmbeddingFingerprint producer;

    public FingerprintedEmbedding(float[] vector, EmbeddingFingerprint producer) {
        super(vector);
        this.producer = producer;
    }

    public EmbeddingFingerprint producer() {
        return producer;
    }

    /** Producer fingerprint when {@code e} was tagged at embed time, else null. */
    public static EmbeddingFingerprint producerOf(Embedding e) {
        return (e instanceof FingerprintedEmbedding fe) ? fe.producer() : null;
    }
}
