package com.example.lms.assist;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.core.env.Environment;
import org.springframework.util.StringUtils;

import java.io.IOException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Function;

/**
 * Cross-JVM durable USD reservation and settlement ledger for product Jev calls.
 * Protects the $22 total ceiling ($18 user / $2 bounded verify / $2 ops reserve),
 * blocks developer-tool and automated burst bypasses, and holds unobserved spend conservatively.
 */
public final class JevBudgetLedger {

    public enum Bucket { USER_REQUEST, BOUNDED_VERIFY, OPS_RESERVE }

    public record Reservation(String id, Bucket bucket, BigDecimal reservedUsd, String dedupeKey, long createdAtMs) {}

    public record AdmissionOutcome(boolean admitted, String reasonCode, Reservation reservation) {
        public static AdmissionOutcome allow(Reservation r) { return new AdmissionOutcome(true, "ok", r); }
        public static AdmissionOutcome deny(String reason) { return new AdmissionOutcome(false, reason, null); }
    }

    public record Snapshot(
            BigDecimal effectiveTotalCapUsd,
            BigDecimal settledUsd,
            BigDecimal unknownHeldUsd,
            BigDecimal inflightReservedUsd,
            BigDecimal remainingTotalUsd,
            BigDecimal remainingUserUsd,
            long settledCalls,
            long unknownHeldCalls,
            int inflightCount) {}

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final BigDecimal INPUT_PRICE_PER_MILLION = new BigDecimal("0.042");
    private static final BigDecimal ONE_MILLION = new BigDecimal("1000000");
    private static final BigDecimal MIN_RESERVE_USD = new BigDecimal("0.000050000");
    private static final ConcurrentHashMap<Path, Object> JVM_FILE_LOCKS = new ConcurrentHashMap<>();
    private static final List<String> DEVTOOL_ENV_MARKERS = List.of(
            "CODEX_THREAD_ID", "CODEX_SANDBOX", "DEVIN_RUN_ID",
            "ANTIGRAVITY_AGENT_SUBPROCESS", "SELFASK_TRIAD_ACTIVE", "AWX_DEVTOOL_JEV_BLOCK");

    private final Environment env;
    private final Function<String, String> envReader;
    private final ConcurrentHashMap<String, Deque<Long>> ownerBurstTimestamps = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<String, CachedObservation<?>> recentDedupeCache = new ConcurrentHashMap<>();

    private record CachedObservation<T>(T value, long expiresAtMs) {}

    public JevBudgetLedger(Environment env, Function<String, String> envReader) {
        this.env = Objects.requireNonNull(env);
        this.envReader = envReader == null ? System::getenv : envReader;
    }

    public static BigDecimal estimateInputUsd(int payloadBytes) {
        long estTokens = Math.max(64L, (Math.max(0, payloadBytes) + 2L) / 3L);
        BigDecimal computed = BigDecimal.valueOf(estTokens)
                .multiply(INPUT_PRICE_PER_MILLION)
                .divide(ONE_MILLION, 9, RoundingMode.CEILING);
        return computed.compareTo(MIN_RESERVE_USD) >= 0 ? computed : MIN_RESERVE_USD;
    }

    public static BigDecimal costFromInputTokens(long inputTokens) {
        if (inputTokens <= 0L) return MIN_RESERVE_USD;
        return BigDecimal.valueOf(inputTokens)
                .multiply(INPUT_PRICE_PER_MILLION)
                .divide(ONE_MILLION, 9, RoundingMode.CEILING);
    }

    public String checkCallerIsolation(String ownerScopeKey, Bucket bucket, long nowMs) {
        if ("true".equalsIgnoreCase(env.getProperty("demo.jev.developer-tool-context", "false"))) {
            return "devtool_blocked";
        }
        for (String marker : DEVTOOL_ENV_MARKERS) {
            if (StringUtils.hasText(envReader.apply(marker))) {
                return "devtool_blocked";
            }
        }
        Object callerKind = com.example.lms.search.TraceStore.get("jev.caller.kind");
        if ("developer_tool".equalsIgnoreCase(String.valueOf(callerKind))) {
            return "devtool_blocked";
        }
        boolean synthetic = Boolean.TRUE.equals(com.example.lms.search.TraceStore.get("chat.request.syntheticProbe"));
        if (synthetic && bucket != Bucket.BOUNDED_VERIFY) {
            return "devtool_blocked";
        }
        if (bucket == Bucket.BOUNDED_VERIFY
                && !"true".equalsIgnoreCase(env.getProperty("demo.jev.verify.approved", "false"))) {
            return "verify_not_approved";
        }
        return checkOwnerBurst(ownerScopeKey, nowMs);
    }

    private String checkOwnerBurst(String ownerScopeKey, long nowMs) {
        int maxPerMin = Math.max(1, env.getProperty("demo.jev.owner-burst-max-per-minute", Integer.class, 12));
        String key = StringUtils.hasText(ownerScopeKey) ? ownerScopeKey : "anonymous-product-scope";
        Deque<Long> window = ownerBurstTimestamps.computeIfAbsent(key, k -> new ArrayDeque<>());
        synchronized (window) {
            long cutoff = nowMs - 60_000L;
            while (!window.isEmpty() && window.peekFirst() < cutoff) {
                window.pollFirst();
            }
            if (window.size() >= maxPerMin) {
                return "rate_limited";
            }
            window.addLast(nowMs);
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    public <T> Optional<T> lookupRecent(String dedupeKey, long nowMs) {
        if (!StringUtils.hasText(dedupeKey)) return Optional.empty();
        CachedObservation<?> hit = recentDedupeCache.get(dedupeKey);
        if (hit == null) return Optional.empty();
        if (nowMs >= hit.expiresAtMs()) {
            recentDedupeCache.remove(dedupeKey, hit);
            return Optional.empty();
        }
        return Optional.ofNullable((T) hit.value());
    }

    public <T> void cacheRecent(String dedupeKey, T value, long nowMs) {
        long ttlMs = Math.max(0L, env.getProperty("demo.jev.dedupe-window-ms", Long.class, 15_000L));
        if (!StringUtils.hasText(dedupeKey) || value == null || ttlMs <= 0L) return;
        if (recentDedupeCache.size() > 512) {
            recentDedupeCache.entrySet().removeIf(e -> nowMs >= e.getValue().expiresAtMs());
        }
        recentDedupeCache.put(dedupeKey, new CachedObservation<>(value, nowMs + ttlMs));
    }

    public AdmissionOutcome reserve(Bucket bucket, String ownerScopeKey, String dedupeKey, int estimatedBytes, long nowMs) {
        String isolationBlock = checkCallerIsolation(ownerScopeKey, bucket, nowMs);
        if (isolationBlock != null) {
            return AdmissionOutcome.deny("rate_limited".equals(isolationBlock) ? "rate_limited" : "permission_denied");
        }
        if (!usdProtectionEnabled()) {
            return AdmissionOutcome.allow(new Reservation("unmetered", bucket, BigDecimal.ZERO, dedupeKey, nowMs));
        }
        Optional<BigDecimal> effectiveTotal = resolveEffectiveTotalCap();
        if (effectiveTotal.isEmpty()) {
            return AdmissionOutcome.deny("billing-blocked");
        }
        BigDecimal reserveUsd = estimateInputUsd(estimatedBytes);
        return withLockedState(nowMs, () -> AdmissionOutcome.deny("billing-blocked"), state -> {
            if (StringUtils.hasText(dedupeKey) && state.hasInflightDedupeKey(dedupeKey)) {
                return AdmissionOutcome.deny("duplicate_inflight");
            }
            BigDecimal totalCap = effectiveTotal.get();
            BigDecimal opsReserve = decimalProp("demo.jev.budget.ops-reserve-usd", "2.00");
            BigDecimal bucketCap = switch (bucket) {
                case USER_REQUEST -> decimalProp("demo.jev.budget.user-cap-usd", "18.00");
                case BOUNDED_VERIFY -> decimalProp("demo.jev.budget.verify-cap-usd", "2.00");
                case OPS_RESERVE -> opsReserve;
            };
            BigDecimal committedTotal = state.totalCommitted();
            if (committedTotal.add(reserveUsd).compareTo(totalCap) > 0) {
                return AdmissionOutcome.deny("budget_skip");
            }
            if (bucket != Bucket.OPS_RESERVE) {
                BigDecimal nonOpsCeiling = totalCap.subtract(opsReserve).max(BigDecimal.ZERO);
                BigDecimal nonOpsCommitted = state.bucketCommitted(Bucket.USER_REQUEST)
                        .add(state.bucketCommitted(Bucket.BOUNDED_VERIFY));
                if (nonOpsCommitted.add(reserveUsd).compareTo(nonOpsCeiling) > 0) {
                    return AdmissionOutcome.deny("budget_skip");
                }
            }
            if (state.bucketCommitted(bucket).add(reserveUsd).compareTo(bucketCap) > 0) {
                return AdmissionOutcome.deny("budget_skip");
            }
            String id = "jev-" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);
            Reservation r = new Reservation(id, bucket, reserveUsd, dedupeKey == null ? "" : dedupeKey, nowMs);
            state.inflight.put(id, r);
            state.dirty = true;
            return AdmissionOutcome.allow(r);
        });
    }

    public void releaseBeforeSend(Reservation reservation, long nowMs) {
        if (reservation == null || "unmetered".equals(reservation.id()) || !usdProtectionEnabled()) return;
        withLockedState(nowMs, () -> null, state -> {
            if (state.inflight.remove(reservation.id()) != null) {
                state.dirty = true;
            }
            return null;
        });
    }

    public void settleAfterSend(Reservation reservation, Optional<BigDecimal> observedUsd, long nowMs) {
        if (reservation == null || "unmetered".equals(reservation.id()) || !usdProtectionEnabled()) return;
        withLockedState(nowMs, () -> null, state -> {
            Reservation removed = state.inflight.remove(reservation.id());
            BigDecimal heldAmount = removed != null ? removed.reservedUsd() : reservation.reservedUsd();
            Bucket b = removed != null ? removed.bucket() : reservation.bucket();
            if (observedUsd != null && observedUsd.isPresent() && observedUsd.get().signum() >= 0) {
                state.settled.put(b, state.settled.getOrDefault(b, BigDecimal.ZERO).add(observedUsd.get()));
                state.settledCalls++;
            } else {
                state.unknownHeld.put(b, state.unknownHeld.getOrDefault(b, BigDecimal.ZERO).add(heldAmount));
                state.unknownHeldCalls++;
            }
            state.dirty = true;
            return null;
        });
    }

    public Snapshot snapshot(long nowMs) {
        BigDecimal totalCap = resolveEffectiveTotalCap().orElse(BigDecimal.ZERO);
        if (!usdProtectionEnabled()) {
            BigDecimal userCap = decimalProp("demo.jev.budget.user-cap-usd", "18.00");
            return new Snapshot(totalCap, BigDecimal.ZERO, BigDecimal.ZERO, BigDecimal.ZERO,
                    totalCap, userCap, 0L, 0L, 0);
        }
        return withLockedState(nowMs,
                () -> new Snapshot(totalCap, totalCap, BigDecimal.ZERO, BigDecimal.ZERO,
                        BigDecimal.ZERO, BigDecimal.ZERO, 0L, 0L, 0),
                state -> {
            BigDecimal settled = sumMap(state.settled);
            BigDecimal unknown = sumMap(state.unknownHeld);
            BigDecimal inflight = state.inflightTotal();
            BigDecimal committed = settled.add(unknown).add(inflight);
            BigDecimal remTotal = totalCap.subtract(committed).max(BigDecimal.ZERO);
            BigDecimal userCap = decimalProp("demo.jev.budget.user-cap-usd", "18.00");
            BigDecimal opsReserve = decimalProp("demo.jev.budget.ops-reserve-usd", "2.00");
            BigDecimal nonOpsRem = totalCap.subtract(opsReserve)
                    .subtract(state.bucketCommitted(Bucket.USER_REQUEST))
                    .subtract(state.bucketCommitted(Bucket.BOUNDED_VERIFY))
                    .max(BigDecimal.ZERO);
            BigDecimal userRem = userCap.subtract(state.bucketCommitted(Bucket.USER_REQUEST))
                    .max(BigDecimal.ZERO).min(nonOpsRem);
            return new Snapshot(totalCap, settled, unknown, inflight, remTotal, userRem,
                    state.settledCalls, state.unknownHeldCalls, state.inflight.size());
        });
    }

    private boolean usdProtectionEnabled() {
        String configuredPath = env.getProperty("demo.jev.budget.ledger-path", "");
        boolean allowPaid = env.getProperty("demo.jev.allow-paid", Boolean.class, false);
        boolean explicitUsd = env.getProperty("demo.jev.budget.usd-enabled", Boolean.class, false);
        return allowPaid || explicitUsd || StringUtils.hasText(configuredPath);
    }

    private Optional<BigDecimal> resolveEffectiveTotalCap() {
        if ("true".equalsIgnoreCase(env.getProperty("demo.jev.budget.require-verified-balance", "false"))
                && !StringUtils.hasText(env.getProperty("demo.jev.budget.observed-balance-usd"))) {
            return Optional.empty();
        }
        BigDecimal cap = decimalProp("demo.jev.budget.total-cap-usd", "22.00");
        if (cap.signum() <= 0) return Optional.empty();
        String observedRaw = env.getProperty("demo.jev.budget.observed-balance-usd");
        if (StringUtils.hasText(observedRaw)) {
            try {
                BigDecimal observed = new BigDecimal(observedRaw.trim());
                if (observed.signum() <= 0) return Optional.empty();
                cap = cap.min(observed);
            } catch (NumberFormatException malformed) {
                return Optional.empty();
            }
        }
        return Optional.of(cap);
    }

    private BigDecimal decimalProp(String key, String fallback) {
        String raw = env.getProperty(key, fallback);
        try {
            BigDecimal v = new BigDecimal(raw == null ? fallback : raw.trim());
            return v.signum() < 0 ? BigDecimal.ZERO : v;
        } catch (RuntimeException bad) {
            return new BigDecimal(fallback);
        }
    }

    private Path ledgerPath() {
        String raw = env.getProperty("demo.jev.budget.ledger-path", "var/jev-budget/product-budget-ledger.json");
        return Path.of(raw.trim()).toAbsolutePath().normalize();
    }

    private <R> R withLockedState(long nowMs, java.util.function.Supplier<R> onIoFailure, Function<LedgerState, R> fn) {
        Path path = ledgerPath();
        Object jvmMutex = JVM_FILE_LOCKS.computeIfAbsent(path, p -> new Object());
        synchronized (jvmMutex) {
            try {
                Path parent = path.getParent();
                if (parent != null) Files.createDirectories(parent);
                try (FileChannel ch = FileChannel.open(path,
                        StandardOpenOption.CREATE, StandardOpenOption.READ, StandardOpenOption.WRITE);
                     var ignoredLock = ch.lock()) {
                    LedgerState state = readState(ch, nowMs);
                    R out = fn.apply(state);
                    if (state.dirty) writeState(ch, state);
                    return out;
                }
            } catch (IOException | RuntimeException ioFailure) {
                return onIoFailure.get();
            }
        }
    }

    private LedgerState readState(FileChannel ch, long nowMs) throws IOException {
        LedgerState st = new LedgerState();
        long size = ch.size();
        if (size <= 0L) return st;
        ByteBuffer buf = ByteBuffer.allocate((int) Math.min(size, 1_048_576L));
        ch.position(0L);
        while (buf.hasRemaining() && ch.read(buf) > 0) { /* fill */ }
        String raw = new String(buf.array(), 0, buf.position(), StandardCharsets.UTF_8).trim();
        if (raw.isEmpty()) return st;
        JsonNode root = JSON.readTree(raw);
        st.settledCalls = root.path("settledCalls").asLong(0L);
        st.unknownHeldCalls = root.path("unknownHeldCalls").asLong(0L);
        readBucketMap(root.path("settled"), st.settled);
        readBucketMap(root.path("unknownHeld"), st.unknownHeld);
        long staleMs = Math.max(5_000L, env.getProperty("demo.jev.budget.inflight-stale-ms", Long.class, 120_000L));
        JsonNode inf = root.path("inflight");
        if (inf.isArray()) {
            for (JsonNode item : inf) {
                String id = item.path("id").asText("");
                Bucket b = parseBucket(item.path("bucket").asText("USER_REQUEST"));
                BigDecimal usd = new BigDecimal(item.path("reservedUsd").asText("0"));
                long created = item.path("createdAtMs").asLong(nowMs);
                if (!id.isEmpty() && nowMs - created >= staleMs) {
                    st.unknownHeld.put(b, st.unknownHeld.getOrDefault(b, BigDecimal.ZERO).add(usd));
                    st.unknownHeldCalls++;
                    st.dirty = true;
                } else if (!id.isEmpty()) {
                    st.inflight.put(id, new Reservation(id, b, usd, item.path("dedupeKey").asText(""), created));
                }
            }
        }
        return st;
    }

    private static void writeState(FileChannel ch, LedgerState st) throws IOException {
        Map<String, Object> doc = new LinkedHashMap<>();
        doc.put("schema", "awx.jev-product-budget.v1");
        doc.put("settledCalls", st.settledCalls);
        doc.put("unknownHeldCalls", st.unknownHeldCalls);
        doc.put("settled", stringMap(st.settled));
        doc.put("unknownHeld", stringMap(st.unknownHeld));
        List<Map<String, Object>> inf = new ArrayList<>();
        for (Reservation r : st.inflight.values()) {
            inf.add(Map.of("id", r.id(), "bucket", r.bucket().name(),
                    "reservedUsd", r.reservedUsd().toPlainString(),
                    "dedupeKey", r.dedupeKey(), "createdAtMs", r.createdAtMs()));
        }
        doc.put("inflight", inf);
        byte[] bytes = JSON.writeValueAsBytes(doc);
        ch.truncate(0L);
        ch.position(0L);
        ByteBuffer out = ByteBuffer.wrap(bytes);
        while (out.hasRemaining()) ch.write(out);
        ch.force(true);
    }

    private static void readBucketMap(JsonNode node, Map<Bucket, BigDecimal> target) {
        if (!node.isObject()) return;
        for (Bucket b : Bucket.values()) {
            if (node.has(b.name())) {
                try { target.put(b, new BigDecimal(node.path(b.name()).asText("0"))); }
                catch (NumberFormatException ignored) { /* keep zero */ }
            }
        }
    }

    private static Map<String, String> stringMap(Map<Bucket, BigDecimal> src) {
        Map<String, String> out = new LinkedHashMap<>();
        for (Bucket b : Bucket.values()) {
            out.put(b.name(), src.getOrDefault(b, BigDecimal.ZERO).toPlainString());
        }
        return out;
    }

    private static Bucket parseBucket(String raw) {
        try { return Bucket.valueOf(raw); } catch (RuntimeException e) { return Bucket.USER_REQUEST; }
    }

    private static BigDecimal sumMap(Map<Bucket, BigDecimal> map) {
        BigDecimal total = BigDecimal.ZERO;
        for (BigDecimal v : map.values()) total = total.add(v);
        return total;
    }

    private static final class LedgerState {
        final EnumMap<Bucket, BigDecimal> settled = new EnumMap<>(Bucket.class);
        final EnumMap<Bucket, BigDecimal> unknownHeld = new EnumMap<>(Bucket.class);
        final Map<String, Reservation> inflight = new LinkedHashMap<>();
        long settledCalls;
        long unknownHeldCalls;
        boolean dirty;

        BigDecimal inflightTotal() {
            BigDecimal sum = BigDecimal.ZERO;
            for (Reservation r : inflight.values()) sum = sum.add(r.reservedUsd());
            return sum;
        }

        boolean hasInflightDedupeKey(String dedupeKey) {
            if (!StringUtils.hasText(dedupeKey)) return false;
            for (Reservation r : inflight.values()) {
                if (dedupeKey.equals(r.dedupeKey())) return true;
            }
            return false;
        }

        BigDecimal bucketCommitted(Bucket b) {
            BigDecimal sum = settled.getOrDefault(b, BigDecimal.ZERO)
                    .add(unknownHeld.getOrDefault(b, BigDecimal.ZERO));
            for (Reservation r : inflight.values()) {
                if (r.bucket() == b) sum = sum.add(r.reservedUsd());
            }
            return sum;
        }

        BigDecimal totalCommitted() {
            return sumMap(settled).add(sumMap(unknownHeld)).add(inflightTotal());
        }
    }
}
