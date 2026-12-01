package com.example.lms.vector;

import java.util.Objects;
import java.util.Set;
import java.util.function.Supplier;

/**
 * An {@link EmbeddingFingerprint} view whose reads delegate to the fingerprint
 * of the embedding model that is actually producing vectors right now: the
 * query-embed API lane view while the lane serves, the configured local
 * fingerprint once the lane is refused at wiring or tripped at runtime
 * (401/403/429). Evaluated lazily per call so a mid-run lane trip switches the
 * stamp and the search filter together.
 *
 * <p>Consumers that stamp or filter with a single static fingerprint
 * ({@code FingerprintAwareEmbeddingStore},
 * {@code com.example.lms.service.vector.PineconeVectorStoreAdapter},
 * {@code com.example.lms.service.embedding.DecoratingEmbeddingModel} cache
 * keys) keep working unchanged because this is an EmbeddingFingerprint
 * subtype.
 */
public final class EffectiveEmbeddingFingerprint extends EmbeddingFingerprint {

    private final EmbeddingFingerprint fallback;
    private final Supplier<EmbeddingFingerprint> current;

    public EffectiveEmbeddingFingerprint(EmbeddingFingerprint fallback, Supplier<EmbeddingFingerprint> current) {
        this.fallback = Objects.requireNonNull(fallback, "fallback");
        this.current = current;
    }

    private EmbeddingFingerprint c() {
        EmbeddingFingerprint f = current == null ? null : current.get();
        return f == null ? fallback : f;
    }

    /**
     * The fingerprint effective right now: the lane view while the lane
     * serves, the configured fallback once refused/tripped. Lets producers tag
     * a vector with the fp of the model that created it instead of re-reading
     * the lane at add time.
     */
    public EmbeddingFingerprint snapshot() {
        return c();
    }

    @Override
    public String provider() {
        return c().provider();
    }

    @Override
    public String model() {
        return c().model();
    }

    @Override
    public int dimensions() {
        return c().dimensions();
    }

    @Override
    public boolean allowLegacy() {
        return c().allowLegacy();
    }

    @Override
    public boolean bypassIfMetadataMissing() {
        return c().bypassIfMetadataMissing();
    }

    @Override
    public String embId() {
        return c().embId();
    }

    @Override
    public String fingerprint() {
        return c().fingerprint();
    }

    @Override
    public int getFingerprintLength() {
        return c().getFingerprintLength();
    }

    @Override
    public boolean isEnabled() {
        return c().isEnabled();
    }

    @Override
    public boolean matches(String fpValue) {
        return c().matches(fpValue);
    }

    /**
     * Directional legacy-stamp compat: while the lane serves (current view is
     * not the configured fallback), reads accept both the serving fingerprint
     * and the fallback fingerprint — segments written during the lane-on/
     * static-stamp window carry the fallback stamp but are lane-space vectors.
     * When the fallback itself is effective (lane refused/tripped), strict
     * self only, so genuinely cross-space vectors stay dropped.
     */
    @Override
    public Set<String> acceptedFingerprints() {
        EmbeddingFingerprint c = c();
        if (c == null || c == fallback) {
            return Set.of(fallback.fingerprint());
        }
        return Set.of(c.fingerprint(), fallback.fingerprint());
    }
}
