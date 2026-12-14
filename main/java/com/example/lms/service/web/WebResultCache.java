package com.example.lms.service.web;

import java.nio.ByteBuffer;
import java.text.Normalizer;
import java.time.Duration;
import java.time.Instant;
import java.util.Objects;
import java.util.Optional;
import java.util.regex.Pattern;
import reactor.core.publisher.Mono;

public interface WebResultCache {
    Duration MAX_SCOPED_TTL = Duration.ofMinutes(5);
    Pattern SCOPED_ENVELOPE_EXPIRY_PREFIX = Pattern.compile("^(\\d{10,19})\\n");

    /**
     * Canonicalizes a query and optional route/mode qualifiers so cosmetically different whitespace
     * or Unicode normalization forms resolve to the same deterministic scoped cache key.
     */
    static String canonicalRequestIdentity(String query, String... qualifiers) {
        String normalizedQuery = query == null ? ""
                : Normalizer.normalize(query, Normalizer.Form.NFC)
                .trim()
                .replaceAll("\\s+", " ");
        StringBuilder sb = new StringBuilder();
        sb.append(normalizedQuery.length()).append(':').append(normalizedQuery);
        if (qualifiers != null) {
            for (String qualifier : qualifiers) {
                if (qualifier != null) {
                    String trimmed = Normalizer.normalize(qualifier, Normalizer.Form.NFC).trim();
                    if (!trimmed.isEmpty()) {
                        sb.append('\u001f').append(trimmed.length()).append(':').append(trimmed);
                    }
                }
            }
        }
        return sb.toString();
    }

    /**
     * Returns {@code true} only for scoped cache envelopes ({@code <epochMillis>\n<payload>})
     * whose timestamp is expired at the current instant; plain non-scoped strings return {@code false}.
     */
    static boolean isExpiredScopedEnvelope(String entry) {
        if (entry == null || entry.isEmpty()) {
            return false;
        }
        var matcher = SCOPED_ENVELOPE_EXPIRY_PREFIX.matcher(entry);
        if (!matcher.find()) {
            return false;
        }
        try {
            long expires = Long.parseLong(matcher.group(1));
            return expires <= Instant.now().toEpochMilli();
        } catch (NumberFormatException ignored) {
            return false;
        }
    }

    Mono<Optional<String>> get(String key);

    Mono<Void> put(String key, String json, Duration ttl);

    record Scope(String ownerHash, long sessionId, String graphScope, String docVersion) {
        public Scope {
            Objects.requireNonNull(ownerHash, "ownerHash");
            if (!ownerHash.matches("[a-f0-9]{64}") || sessionId <= 0
                    || !validPartition(graphScope) || !validPartition(docVersion)) {
                throw new IllegalArgumentException("Invalid evidence cache scope");
            }
        }

        public static Scope publicWeb(String ownerHash, long sessionId) {
            return new Scope(ownerHash, sessionId, "public-web", "unversioned");
        }

        private static boolean validPartition(String value) {
            return value != null && value.matches("[a-zA-Z0-9._:-]{1,128}");
        }

        String key(String requestIdentity) {
            String safeIdentity = requestIdentity == null ? "" : requestIdentity;
            String material = ownerHash + "\n" + sessionId + "\n"
                    + graphScope.length() + ":" + graphScope + "\n"
                    + docVersion.length() + ":" + docVersion + "\n"
                    + safeIdentity.length() + ":" + safeIdentity;
            // Keep the v2 big-endian layout without replacing unpaired surrogates with U+FFFD.
            ByteBuffer bytes = ByteBuffer.allocate(Math.multiplyExact(material.length(), Character.BYTES));
            bytes.asCharBuffer().put(material);
            return "web-result:v2:" + org.apache.commons.codec.digest.DigestUtils.sha256Hex(bytes.array());
        }
    }

    default Mono<Optional<String>> getScoped(Scope scope, String requestIdentity, boolean requireFresh) {
        if (requireFresh || scope == null || requestIdentity == null || requestIdentity.isBlank()) {
            return Mono.just(Optional.empty());
        }
        return get(scope.key(requestIdentity)).map(value -> value.flatMap(WebResultCache::unexpired));
    }

    default Mono<Void> putScoped(Scope scope, String requestIdentity, String json, Duration ttl, boolean requireFresh) {
        if (requireFresh || scope == null || requestIdentity == null || requestIdentity.isBlank()
                || json == null || ttl == null || ttl.isNegative() || ttl.isZero()) return Mono.empty();
        Duration bounded = ttl.compareTo(MAX_SCOPED_TTL) > 0 ? MAX_SCOPED_TTL : ttl;
        return Mono.defer(() -> put(scope.key(requestIdentity), Instant.now().plus(bounded).toEpochMilli()
                + "\n" + json, bounded));
    }

    private static Optional<String> unexpired(String entry) {
        int separator = entry.indexOf('\n');
        if (separator < 1) return Optional.empty();
        try {
            long expires = Long.parseLong(entry.substring(0, separator));
            return expires > Instant.now().toEpochMilli() ? Optional.of(entry.substring(separator + 1))
                    : Optional.empty();
        } catch (NumberFormatException malformed) {
            return Optional.empty();
        }
    }
}
