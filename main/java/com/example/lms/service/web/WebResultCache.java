package com.example.lms.service.web;

import java.time.Duration;
import java.time.Instant;
import java.nio.charset.StandardCharsets;
import java.util.Objects;
import java.util.Optional;
import reactor.core.publisher.Mono;

public interface WebResultCache {
    Duration MAX_SCOPED_TTL = Duration.ofMinutes(5);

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
            String material = ownerHash + "\n" + sessionId + "\n" + graphScope + "\n" + docVersion
                    + "\n" + requestIdentity;
            return "web-result:v2:" + org.apache.commons.codec.digest.DigestUtils
                    .sha256Hex(material.getBytes(StandardCharsets.UTF_8));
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
