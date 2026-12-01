package com.example.lms.vector;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.Locale;
import java.util.Objects;
import java.util.Set;

/**
 * EmbeddingFingerprint provides a stable identifier for the currently
 * configured embedding model.
 *
 * <p>
 * Stored/retrieved vectors must be produced with the same embedding
 * configuration.
 * If an index built with a different embedding model is queried with the
 * current model,
 * similarities become meaningless and retrieval may look "random" (off-topic
 * context).
 *
 * <p>
 * This component enables stamping stored segments with a fingerprint and
 * filtering
 * retrieval results to prevent cross-model contamination.
 */
@Component
public class EmbeddingFingerprint {

    public static final String META_EMB_FP = "emb_fp";
    public static final String META_EMB_ID = "emb_id";
    public static final String META_EMB_PROVIDER = "emb_provider";
    public static final String META_EMB_MODEL = "emb_model";
    public static final String META_EMB_DIM = "emb_dim";

    @Value("${embedding.provider:${embeddings.provider:ollama}}")
    private String provider;
    @Value("${embeddings.provider:}")
    private String legacyProvider;

    @Value("${embedding.model:qwen3-embedding:4b}")
    private String model;

    @Value("${embedding.dimensions:1536}")
    private int dimensions;

    @Value("${embedding.normalization-mode:SLICE_TO_CONFIGURED_DIM}")
    private String normalization;

    @Value("${vector.fingerprint.enabled:true}")
    private boolean enabled;

    /**
     * Allow returning legacy segments without emb_fp metadata. Default: false
     * (safe).
     */
    @Value("${vector.fingerprint.allow-legacy:false}")
    private boolean allowLegacy;

    /**
     * When the backing vector store does not preserve metadata, emb_fp may be
     * missing for all matches.
     * In that case fingerprint filtering is impossible. If this is true, we
     * automatically bypass the fp-filter
     * (legacy mode) rather than spamming warnings and returning unstable results.
     */
    @Value("${vector.fingerprint.bypass-if-metadata-missing:true}")
    private boolean bypassIfMetadataMissing;

    public String provider() {
        return resolveProvider(provider, legacyProvider);
    }

    /** Keep delegate selection and stored-vector identity on the same explicit configuration. */
    public static String resolveProvider(String canonical, String legacy) {
        String selected = norm(canonical);
        String alias = norm(legacy);
        if (!selected.isEmpty() && !alias.isEmpty() && !selected.equals(alias)) {
            throw new IllegalArgumentException("embedding_provider_conflict");
        }
        if (selected.isEmpty()) selected = alias;
        return selected.isEmpty() ? "ollama" : selected;
    }

    public String model() {
        return norm(model);
    }

    public int dimensions() {
        return dimensions;
    }

    public boolean allowLegacy() {
        return allowLegacy;
    }

    public boolean bypassIfMetadataMissing() {
        return bypassIfMetadataMissing;
    }

    /** Human-readable embedding id: provider|model|dimensions */
    public String embId() {
        return provider() + "|" + model() + "|" + dimensions;
    }

    /** Fingerprint used for strict equality checks. */
    public String fingerprint() {
        String mode = norm(normalization);
        // Preserve the established default contract; a changed transformation is a different space.
        return mode.isEmpty() || "slice_to_configured_dim".equals(mode)
                ? embId() : embId() + "|normalization=" + mode;
    }

    /** Returns the length of the fingerprint string. */
    public int getFingerprintLength() {
        return fingerprint().length();
    }

    /** Returns whether fingerprint checking is enabled. */
    public boolean isEnabled() {
        return enabled;
    }

    public boolean matches(String fpValue) {
        if (fpValue == null || fpValue.isBlank())
            return false;
        return Objects.equals(fingerprint(), fpValue.trim());
    }

    /**
     * Stored {@link #META_EMB_FP} values accepted on read. The plain
     * fingerprint accepts only itself; {@link EffectiveEmbeddingFingerprint}
     * widens this set while the API lane serves, so segments stamped with the
     * configured local fingerprint during the lane-on/static-stamp window
     * (provider differs, same dimension + normalization) still hit.
     */
    public Set<String> acceptedFingerprints() {
        return Set.of(fingerprint());
    }

    /** Read-path acceptance against {@link #acceptedFingerprints()}. */
    public boolean acceptsStored(String fpValue) {
        return fpValue != null && acceptedFingerprints().contains(fpValue.trim());
    }

    private static String norm(String s) {
        if (s == null)
            return "";
        return s.trim().toLowerCase(Locale.ROOT);
    }

    /**
     * Non-managed snapshot fingerprint for the model the query-embed API lane
     * actually serves. Normalization and filter policy (enabled / allowLegacy /
     * bypassIfMetadataMissing) are inherited from the configured local
     * fingerprint so the same {@link #fingerprint()} suffix rule applies.
     */
    public static EmbeddingFingerprint laneView(String provider, String model, int dimensions,
            EmbeddingFingerprint policyTemplate) {
        EmbeddingFingerprint f = new EmbeddingFingerprint();
        f.provider = provider;
        f.legacyProvider = "";
        f.model = model;
        f.dimensions = dimensions;
        if (policyTemplate != null) {
            f.normalization = policyTemplate.normalization;
            f.enabled = policyTemplate.enabled;
            f.allowLegacy = policyTemplate.allowLegacy;
            f.bypassIfMetadataMissing = policyTemplate.bypassIfMetadataMissing;
        }
        return f;
    }
}
