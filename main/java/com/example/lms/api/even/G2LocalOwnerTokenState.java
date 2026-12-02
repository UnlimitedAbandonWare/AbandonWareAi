package com.example.lms.api.even;

import java.io.IOException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.Base64;
import java.util.Deque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.LongSupplier;
import java.util.function.Supplier;

/**
 * Transport-independent owner approval and ONE GLOBAL G2 credential, optionally durable.
 * No login/session/authority is created here. All owner and binding arguments are
 * trusted server inputs, never values accepted from a public request body.
 *
 * The protector must server-Protect the server-generated private nonce under the
 * intended Windows user's CurrentUser account. The helper explicitly confirms
 * the public pairing code, scope and lifetime, then Unprotects that exact
 * ciphertext locally. This class never decrypts client-supplied ciphertext.
 *
 * Factories are trusted, bounded, non-reentrant dependencies. Production wiring
 * must use independent CSPRNG nonce(32 bytes), public IDs, pairing codes and tokens
 * (at least 256 secret bits); deterministic tests MUST NOT be wired in production.
 * The nonce factory transfers ownership of its array. Protector must not retain
 * or mutate the nonce; the class zeroes that transient array after protection.
 * There are intentionally NO default production/random factories in this prototype.
 */
public final class G2LocalOwnerTokenState {
    public static final String SCOPE = "POST /api/chat/sync";
    private static final Duration CHALLENGE_TTL = Duration.ofMinutes(3);
    /** JVM token lifetime in hours: default 168, numeric values clamped to 1..168. */
    private static final Duration TOKEN_TTL = resolveTokenTtl(System.getProperty("awx.g2.pc-owner.token-ttl-hours"));
    // Persisted credentials outlive ordinary JVM/session lifetimes; restore never refreshes this deadline.
    private static final Duration PERSISTED_TTL = Duration.ofDays(36525);
    static Duration resolveTokenTtl(String raw) {
        if (raw == null || raw.isBlank()) return Duration.ofHours(168);
        try {
            long hours = Long.parseLong(raw.trim());
            return Duration.ofHours(Math.max(1, Math.min(168, hours)));
        } catch (NumberFormatException invalid) {
            return Duration.ofHours(168);
        }
    }
    /** Configured issued-token lifetime (read by the controller for cookie age and tokenTtlSeconds). */
    public Duration tokenTtl() { return hashStore == null ? TOKEN_TTL : PERSISTED_TTL; }
    private static final long WINDOW_NANOS = Duration.ofMinutes(1).toNanos();
    private static final int MAX_TEXT = 256;
    private static final int MAX_CIPHERTEXT = 16_384;

    public record Config(boolean enabled, int maxChallenges, int maxCredentials,
                         int beginPerMinute, int requestsPerMinute) {
        public Config {
            if (maxChallenges < 1 || maxChallenges > 65_536 || maxCredentials < 1 || maxCredentials > 65_536
                    || beginPerMinute < 1 || beginPerMinute > 10_000 || requestsPerMinute < 1 || requestsPerMinute > 10_000) {
                throw new IllegalArgumentException("Invalid bounded state configuration");
            }
        }
        public static Config defaults() { return new Config(true, 256, 256, 10, 10); }
    }

    @FunctionalInterface
    public interface ChallengeProtector {
        byte[] protect(byte[] privateNonce) throws Exception;
    }

    public enum Error {
        DISABLED, INVALID_INPUT, NOT_FOUND, BINDING_MISMATCH, OWNER_MISMATCH,
        SCOPE_DENIED, INVALID_PROOF, INVALID_STATE, EXPIRED, REVOKED, CONSUMED,
        CANCELLED, PROTECTION_FAILED, FACTORY_FAILED, BUSY, CAPACITY,
        RATE_LIMITED, INITIAL_COOLDOWN, CLOCK_FAULT, PERSISTENCE_FAILED, ACTIVE_CREDENTIAL
    }
    public enum ChallengeState { PROTECTING, PENDING, APPROVED, CONSUMED, CANCELLED, EXPIRED, FAILED }
    public enum CredentialState { ACTIVE, REVOKED, EXPIRED }

    /** retryAfterSeconds=0 means no automatic retry hint; never forward dependency causes. */
    public static final class Failure extends RuntimeException {
        private final Error error;
        private final int httpStatus;
        private final long retryAfterSeconds;
        private Failure(Error error, int httpStatus, long retryAfterSeconds) {
            super(error.name());
            this.error = error;
            this.httpStatus = httpStatus;
            this.retryAfterSeconds = retryAfterSeconds;
        }
        public Error error() { return error; }
        public int httpStatus() { return httpStatus; }
        public long retryAfterSeconds() { return retryAfterSeconds; }
    }

    public record Challenge(String id, String pairingCode, byte[] ciphertext, String scope, Instant expiresAt) {
        public Challenge { ciphertext = ciphertext.clone(); }
        @Override public byte[] ciphertext() { return ciphertext.clone(); }
        @Override public String toString() { return "Challenge[redacted]"; }
    }
    public record ChallengeStatus(String id, ChallengeState state, String scope, Instant expiresAt) {
        @Override public String toString() { return "ChallengeStatus[state=" + state + "]"; }
    }
    /** Only this one successful issue result carries plaintext. Do not log/serialize it except the issue response. */
    public record Issued(String token, String credentialId, String owner, String scope, Instant expiresAt) {
        @Override public String toString() { return "Issued[redacted]"; }
    }
    /** Identity metadata, NOT an ADMIN/user-login authority. Never use as a generic session principal. */
    public record Verified(String credentialId, String owner, String binding, String scope, Instant expiresAt) {
        @Override public String toString() { return "Verified[redacted]"; }
    }
    public record CredentialStatus(String credentialId, CredentialState state, String scope,
                                   Instant issuedAt, Instant expiresAt) {
        @Override public String toString() { return "CredentialStatus[state=" + state + "]"; }
    }
    public record Admission(Verified credential, int remaining, long resetAfterSeconds) {
        @Override public String toString() { return "Admission[remaining=" + remaining + "]"; }
    }

    private static final class ChallengeRecord {
        final String id, pairingCode, binding, owner;
        final String scope = SCOPE;
        final byte[] nonceHash;
        final Instant createdAt, expiresAt;
        final long startedNanos;
        ChallengeState state = ChallengeState.PROTECTING;
        ChallengeRecord(String id, String pair, String binding, String owner, byte[] nonceHash, Instant now, long nanos) {
            this.id = id; this.pairingCode = pair; this.binding = binding; this.owner = owner;
            this.nonceHash = nonceHash; this.createdAt = now; this.expiresAt = now.plus(CHALLENGE_TTL); this.startedNanos = nanos;
        }
    }
    private static final class CredentialRecord {
        final String id, owner, binding, tokenHash;
        final String scope = SCOPE;
        final Instant issuedAt, expiresAt;
        final long startedNanos;
        CredentialState state = CredentialState.ACTIVE;
        CredentialRecord(String id, String owner, String binding, String hash, Instant now, long nanos) {
            this.id = id; this.owner = owner; this.binding = binding; this.tokenHash = hash;
            this.issuedAt = now; this.expiresAt = now.plus(TOKEN_TTL); this.startedNanos = nanos;
        }
        CredentialRecord(G2OwnerTokenHashStore.Entry entry, String owner, String binding, Instant now, long nanos) {
            this.id = entry.credentialId(); this.owner = owner; this.binding = binding; this.tokenHash = entry.tokenHash();
            this.issuedAt = now; this.expiresAt = entry.expiresAt(); this.startedNanos = nanos;
        }
    }

    private final Object lock = new Object();
    private final Config config;
    private final Clock clock;
    private final LongSupplier nanoTime;
    private final Supplier<byte[]> nonceFactory;
    private final Supplier<String> publicIdFactory, pairingCodeFactory, tokenFactory;
    private final ChallengeProtector protector;
    // Never prune these registries or silently evict terminal/active records to make space.
    private final Map<String, ChallengeRecord> challenges = new HashMap<>();
    private final Map<String, ChallengeRecord> activeByBinding = new HashMap<>();
    private final Set<String> usedPairingCodes = new HashSet<>();
    private final Map<String, CredentialRecord> credentialsById = new HashMap<>();
    private final Map<String, CredentialRecord> credentialsByHash = new HashMap<>();
    private final Deque<Long> beginAdmissions = new ArrayDeque<>();
    private final Deque<Long> chatAdmissions = new ArrayDeque<>();
    private final long startedNanos;
    private long lastNanos;
    private boolean clockFault, factoryRunning;
    private ChallengeRecord protectionInFlight;
    private CredentialRecord activeCredential;
    private G2OwnerTokenHashStore hashStore;
    private boolean restoredCredential;
    /** Observes committed revoke/reissue transitions; fired outside the state lock. */
    private final List<G2CredentialLifecycleListener> lifecycleListeners = new CopyOnWriteArrayList<>();

    public G2LocalOwnerTokenState(Config config, Clock clock, LongSupplier nanoTime,
                                  Supplier<byte[]> nonceFactory, Supplier<String> publicIdFactory,
                                  Supplier<String> pairingCodeFactory, Supplier<String> tokenFactory,
                                  ChallengeProtector protector) {
        this.config = Objects.requireNonNull(config);
        this.clock = Objects.requireNonNull(clock);
        this.nanoTime = Objects.requireNonNull(nanoTime);
        this.nonceFactory = Objects.requireNonNull(nonceFactory);
        this.publicIdFactory = Objects.requireNonNull(publicIdFactory);
        this.pairingCodeFactory = Objects.requireNonNull(pairingCodeFactory);
        this.tokenFactory = Objects.requireNonNull(tokenFactory);
        this.protector = Objects.requireNonNull(protector);
        this.startedNanos = this.lastNanos = nanoTime.getAsLong();
    }

    /** Trusted wiring only, once before publication; direct construction remains memory-only for harnesses. */
    void initializePersistence(G2OwnerTokenHashStore store, String trustedOwner) {
        synchronized (lock) {
            if (hashStore != null || !challenges.isEmpty() || !credentialsById.isEmpty()) {
                throw new IllegalStateException("G2 persistence must initialize before use");
            }
            requireText(trustedOwner);
            hashStore = Objects.requireNonNull(store);
            if (!config.enabled()) return;
            try {
                var snapshot = hashStore.load();
                if (snapshot.isEmpty()) return;
                // Owner/binding are trusted runtime metadata, never additional fields in the hash-only file.
                CredentialRecord restored = new CredentialRecord(snapshot.get(), trustedOwner, "g2-restored",
                        clock.instant(), startedNanos);
                credentialsById.put(restored.id, restored);
                credentialsByHash.put(restored.tokenHash, restored);
                activeCredential = restored;
                restoredCredential = true;
                auditCredential("RESTORE", restored, "SUCCESS");
            } catch (IOException | RuntimeException unavailable) {
                // Fail closed without propagating filesystem/parser details or crashing startup.
                recordAudit("RESTORE", "", "", "STORE_UNAVAILABLE");
            }
        }
    }

    /** Binding must be fresh, trusted, and associated with a changed HttpSession ID by the adapter. */
    public Challenge begin(String trustedBinding, String verifiedOwner) {
        ChallengeRecord c;
        byte[] nonce = null;
        synchronized (lock) {
            gate();
            requireText(trustedBinding); requireText(verifiedOwner);
            long now = tick();
            if (protectionInFlight != null) throw failure(Error.BUSY, 503, 1);
            if (challenges.size() >= config.maxChallenges()) throw failure(Error.CAPACITY, 503, 0);
            checkWindow(beginAdmissions, config.beginPerMinute(), now);
            // Charge attempts BEFORE any potentially expensive factory/protection work.
            beginAdmissions.addLast(now);
            factoryRunning = true;
            try {
                nonce = nonceFactory.get();
                if (nonce == null || nonce.length != 32) throw failure(Error.FACTORY_FAILED, 503, 0);
                String id = generatedText(publicIdFactory, false);
                String pair = generatedText(pairingCodeFactory, false);
                if (knownId(id) || usedPairingCodes.contains(pair) || id.equals(pair)) throw failure(Error.FACTORY_FAILED, 503, 0);
                c = new ChallengeRecord(id, pair, trustedBinding, verifiedOwner, sha256(nonce), clock.instant(), now);
                ChallengeRecord old = activeByBinding.get(trustedBinding);
                if (old != null) terminal(old, ChallengeState.CANCELLED);
                challenges.put(id, c);
                usedPairingCodes.add(pair);
                activeByBinding.put(trustedBinding, c);
                protectionInFlight = c;
            } catch (RuntimeException ex) {
                if (nonce != null) Arrays.fill(nonce, (byte) 0);
                throw failure(Error.FACTORY_FAILED, 503, 0);
            } finally {
                factoryRunning = false;
            }
        }
        // Only protection is outside the lock. The reserved record/capacity/rate slot
        // prevents unbounded work. Cancellation never releases this slot prematurely.
        byte[] ciphertext = null;
        boolean protectedOk = false;
        try {
            byte[] result = protector.protect(nonce);
            if (result != null && result.length > 0 && result.length <= MAX_CIPHERTEXT
                    && !MessageDigest.isEqual(nonce, result)) {
                ciphertext = result.clone();
                protectedOk = true;
            }
        } catch (Exception ignored) {
            // Dependency errors may contain raw proof or OS details. Do not preserve the cause.
        } finally {
            Arrays.fill(nonce, (byte) 0);
            synchronized (lock) {
                if (protectionInFlight == c) protectionInFlight = null;
                if (!protectedOk && c.state == ChallengeState.PROTECTING) terminal(c, ChallengeState.FAILED);
            }
        }
        synchronized (lock) {
            long now = tick();
            expire(c, now);
            requireChallengeState(c, ChallengeState.PROTECTING);
            c.state = ChallengeState.PENDING;
            return new Challenge(c.id, c.pairingCode, ciphertext, c.scope, c.expiresAt);
        }
    }

    /** expectedScope is the adapter's fixed trusted scope; proof is exactly the server nonce recovered locally. */
    public ChallengeStatus approve(String id, String expectedScope, byte[] proof) {
        synchronized (lock) {
            gate();
            if (!SCOPE.equals(expectedScope)) throw failure(Error.SCOPE_DENIED, 403, 0);
            ChallengeRecord c = findChallenge(id);
            expire(c, tick());
            requireChallengeState(c, ChallengeState.PENDING);
            if (proof == null || proof.length != 32 || !MessageDigest.isEqual(c.nonceHash, sha256(proof))) {
                throw failure(Error.INVALID_PROOF, 403, 0);
            }
            c.state = ChallengeState.APPROVED;
            return view(c);
        }
    }

    /**
     * Approves only a pending, bound challenge after the adapter verifies a real owner login.
     * No proof bytes are accepted; the adapter supplies the fixed trusted scope.
     */
    public ChallengeStatus approveOwnerSession(String id, String trustedBinding, String expectedScope) {
        synchronized (lock) {
            gate();
            if (!SCOPE.equals(expectedScope)) throw failure(Error.SCOPE_DENIED, 403, 0);
            ChallengeRecord c = boundChallenge(id, trustedBinding);
            expire(c, tick());
            requireChallengeState(c, ChallengeState.PENDING);
            c.state = ChallengeState.APPROVED;
            return view(c);
        }
    }

    /** One lock commits insertion, challenge consumption and previous GLOBAL credential revocation together. */
    public Issued issue(String id, String trustedBinding) {
        return issue(id, trustedBinding, true);
    }

    Issued issue(String id, String trustedBinding, boolean replaceExisting) {
        final Issued issued;
        final String replacedCredentialId;
        synchronized (lock) {
            gate();
            ChallengeRecord c = boundChallenge(id, trustedBinding);
            long checkedAt = tick();
            expire(c, checkedAt);
            requireChallengeState(c, ChallengeState.APPROVED);
            if (!replaceExisting && activeCredential != null) {
                expire(activeCredential, checkedAt);
                if (activeCredential != null) {
                    terminal(c, ChallengeState.CANCELLED);
                    throw failure(Error.ACTIVE_CREDENTIAL, 409, 0);
                }
            }
            if (credentialsById.size() >= config.maxCredentials()) throw failure(Error.CAPACITY, 503, 0);
            final String token, credentialId, hash;
            factoryRunning = true;
            try {
                token = generatedText(tokenFactory, true);
                credentialId = generatedText(publicIdFactory, false);
                hash = tokenHash(token);
                if (knownId(credentialId) || credentialsByHash.containsKey(hash)) throw failure(Error.FACTORY_FAILED, 503, 0);
            } catch (RuntimeException ignored) {
                throw failure(Error.FACTORY_FAILED, 503, 0);
            } finally {
                factoryRunning = false;
            }
            // A slow/failing factory must not extend approval or revoke the previous token.
            long now = tick();
            expire(c, now);
            requireChallengeState(c, ChallengeState.APPROVED);
            Instant issuedAt = clock.instant();
            CredentialRecord next = hashStore == null
                    ? new CredentialRecord(credentialId, c.owner, c.binding, hash, issuedAt, now)
                    : new CredentialRecord(new G2OwnerTokenHashStore.Entry(hash, credentialId,
                            issuedAt.plus(PERSISTED_TTL), SCOPE), c.owner, c.binding, issuedAt, now);
            saveCredential(next);
            Issued result = new Issued(token, next.id, next.owner, next.scope, next.expiresAt);
            credentialsById.put(next.id, next);
            credentialsByHash.put(hash, next);
            String replaced = null;
            if (activeCredential != null && activeCredential.state == CredentialState.ACTIVE) {
                activeCredential.state = CredentialState.REVOKED;
                auditCredential("REVOKE", activeCredential, "REISSUED");
                replaced = activeCredential.id;
            }
            terminal(c, ChallengeState.CONSUMED);
            activeCredential = next;
            auditCredential("ISSUE", next, "SUCCESS");
            issued = result;
            replacedCredentialId = replaced;
        }
        if (replacedCredentialId != null) fireReissued(replacedCredentialId, issued.credentialId());
        return issued;
    }

    /** Read-only authentication check, with NO quota charge and NO authorities created. */
    public Verified verify(String token, String method, String path) {
        synchronized (lock) { gate(); return view(verified(token, method, path, tick())); }
    }

    /** Exactly one charge at the chosen HTTP ingress, separate from any filter verify(). */
    public Admission admit(String token, String method, String path) {
        synchronized (lock) {
            gate();
            long now = tick();
            CredentialRecord c = verified(token, method, path, now);
            long age = now - startedNanos;
            // A restored bearer already completed issuance before this JVM; ordinary quotas still apply.
            if (!restoredCredential && age < WINDOW_NANOS) throw failure(Error.INITIAL_COOLDOWN, 429, seconds(WINDOW_NANOS - age));
            checkWindow(chatAdmissions, config.requestsPerMinute(), now);
            chatAdmissions.addLast(now);
            return new Admission(view(c), config.requestsPerMinute() - chatAdmissions.size(),
                    seconds(WINDOW_NANOS - (now - chatAdmissions.peekFirst())));
        }
    }

    public ChallengeStatus cancel(String id, String trustedBinding) {
        synchronized (lock) {
            gate();
            ChallengeRecord c = boundChallenge(id, trustedBinding);
            expire(c, tick());
            if (isLive(c)) terminal(c, ChallengeState.CANCELLED);
            return view(c);
        }
    }

    public ChallengeStatus challengeStatus(String id, String trustedBinding) {
        synchronized (lock) { gate(); ChallengeRecord c = boundChallenge(id, trustedBinding); expire(c, tick()); return view(c); }
    }

    public CredentialStatus credentialStatus(String id, String trustedOwner) {
        synchronized (lock) { gate(); CredentialRecord c = ownedCredential(id, trustedOwner); expire(c, tick()); return status(c); }
    }

    CredentialStatus activeCredentialStatus(String trustedOwner) {
        synchronized (lock) {
            gate();
            CredentialRecord current = activeCredential;
            if (current == null || !current.owner.equals(trustedOwner)) return null;
            expire(current, tick());
            return activeCredential == null ? null : status(current);
        }
    }

    public CredentialStatus revokeOwned(String id, String trustedOwner) {
        final CredentialStatus result;
        final boolean revokedNow;
        synchronized (lock) {
            gate();
            CredentialRecord c = ownedCredential(id, trustedOwner);
            expire(c, tick());
            boolean transitioned = false;
            if (c.state == CredentialState.ACTIVE) {
                if (hashStore != null) {
                    try { hashStore.revoke(c.id); }
                    catch (IOException | RuntimeException unavailable) {
                        recordAudit("REVOKE", "", "", "STORE_UNAVAILABLE");
                        throw failure(Error.PERSISTENCE_FAILED, 503, 0);
                    }
                }
                c.state = CredentialState.REVOKED;
                auditCredential("REVOKE", c, "SUCCESS");
                transitioned = true;
            }
            if (activeCredential == c) activeCredential = null;
            result = status(c);
            revokedNow = transitioned;
        }
        if (revokedNow) fireRevoked(id);
        return result;
    }

    /** Trusted wiring only, once before publication; listeners observe only committed transitions. */
    public void addLifecycleListener(G2CredentialLifecycleListener listener) {
        lifecycleListeners.add(Objects.requireNonNull(listener));
    }

    /** Runs after the lock released and the transition committed; a bad listener cannot break it. */
    private void fireRevoked(String credentialId) {
        for (G2CredentialLifecycleListener listener : lifecycleListeners) {
            try { listener.onRevoked(credentialId); }
            catch (RuntimeException failed) {
                AUDIT.warn("[AWX][g2-owner-audit] lifecycle listener failed event=REVOKE cause={}",
                        failed.getClass().getSimpleName());
            }
        }
    }
    private void fireReissued(String previousCredentialId, String newCredentialId) {
        for (G2CredentialLifecycleListener listener : lifecycleListeners) {
            try { listener.onReissued(previousCredentialId, newCredentialId); }
            catch (RuntimeException failed) {
                AUDIT.warn("[AWX][g2-owner-audit] lifecycle listener failed event=REISSUE cause={}",
                        failed.getClass().getSimpleName());
            }
        }
    }

    private void saveCredential(CredentialRecord credential) {
        if (hashStore == null) return;
        try {
            hashStore.save(new G2OwnerTokenHashStore.Entry(credential.tokenHash, credential.id,
                    credential.expiresAt, credential.scope));
        } catch (IOException | RuntimeException unavailable) {
            recordAudit("ISSUE", "", "", "STORE_UNAVAILABLE");
            throw failure(Error.PERSISTENCE_FAILED, 503, 0);
        }
    }

    /** Only digest-derived fingerprints cross the audit boundary, never bearer/owner/binding. */
    private static void auditCredential(String event, CredentialRecord credential, String outcome) {
        byte[] hash = Base64.getUrlDecoder().decode(credential.tokenHash);
        try { recordAudit(event, credential.id, java.util.HexFormat.of().formatHex(hash, 0, 6), outcome); }
        finally { Arrays.fill(hash, (byte) 0); }
    }
    /** No-op until d-audit-log lands; c-integrator wires the static audit call after that lane is DONE. */
    private static final org.slf4j.Logger AUDIT = org.slf4j.LoggerFactory.getLogger("awx.g2.owner-token.audit");
    /** t376u Grok: fingerprint-only audit line (fp12 = first 6 bytes of the stored SHA-256 token digest). */
    private static void recordAudit(String event, String credentialId, String tokenFingerprint12, String outcome) {
        G2OwnerTokenAudit.record(event, credentialId, tokenFingerprint12, outcome); // t376u JSONL audit (var/g2-owner/audit.jsonl)
        try { AUDIT.info("[AWX][g2-owner-audit] event={} credentialId={} fp12={} outcome={} epochMs={}", event, credentialId, tokenFingerprint12, outcome, System.currentTimeMillis()); }
        catch (RuntimeException ignored) { }
    }

    private void gate() {
        if (!config.enabled()) throw failure(Error.DISABLED, 503, 0);
        if (factoryRunning) throw failure(Error.BUSY, 503, 1);
    }
    private long tick() {
        long now = nanoTime.getAsLong();
        // Subtraction intentionally supports normal System.nanoTime signed rollover.
        if (now - lastNanos < 0) clockFault = true;
        lastNanos = now;
        if (clockFault) throw failure(Error.CLOCK_FAULT, 503, 0);
        return now;
    }
    private void checkWindow(Deque<Long> admissions, int limit, long now) {
        while (!admissions.isEmpty() && now - admissions.peekFirst() >= WINDOW_NANOS) admissions.removeFirst();
        if (admissions.size() >= limit) {
            throw failure(Error.RATE_LIMITED, 429, seconds(WINDOW_NANOS - (now - admissions.peekFirst())));
        }
    }
    private CredentialRecord verified(String token, String method, String path, long now) {
        if (!"POST".equals(method) || !"/api/chat/sync".equals(path)) throw failure(Error.SCOPE_DENIED, 403, 0);
        if (token == null || token.isBlank() || token.length() > MAX_TEXT) throw failure(Error.NOT_FOUND, 401, 0);
        CredentialRecord c = credentialsByHash.get(tokenHash(token));
        if (c == null) throw failure(Error.NOT_FOUND, 401, 0);
        expire(c, now);
        if (c.state == CredentialState.EXPIRED) throw failure(Error.EXPIRED, 401, 0);
        if (c.state != CredentialState.ACTIVE || c != activeCredential) throw failure(Error.REVOKED, 401, 0);
        return c;
    }
    private ChallengeRecord findChallenge(String id) {
        requireText(id);
        ChallengeRecord c = challenges.get(id);
        if (c == null) throw failure(Error.NOT_FOUND, 404, 0);
        return c;
    }
    private ChallengeRecord boundChallenge(String id, String binding) {
        requireText(binding);
        ChallengeRecord c = findChallenge(id);
        if (!c.binding.equals(binding)) throw failure(Error.BINDING_MISMATCH, 403, 0);
        return c;
    }
    private CredentialRecord ownedCredential(String id, String owner) {
        requireText(id); requireText(owner);
        CredentialRecord c = credentialsById.get(id);
        if (c == null) throw failure(Error.NOT_FOUND, 404, 0);
        if (!c.owner.equals(owner)) throw failure(Error.OWNER_MISMATCH, 403, 0);
        return c;
    }
    private boolean knownId(String id) { return challenges.containsKey(id) || credentialsById.containsKey(id); }
    private static boolean isLive(ChallengeRecord c) {
        return c.state == ChallengeState.PROTECTING || c.state == ChallengeState.PENDING || c.state == ChallengeState.APPROVED;
    }
    private void terminal(ChallengeRecord c, ChallengeState state) {
        c.state = state;
        activeByBinding.remove(c.binding, c);
    }
    private void expire(ChallengeRecord c, long now) {
        if (isLive(c) && (!clock.instant().isBefore(c.expiresAt) || now - c.startedNanos >= CHALLENGE_TTL.toNanos())) {
            terminal(c, ChallengeState.EXPIRED);
        }
    }
    private void expire(CredentialRecord c, long now) {
        if (c.state == CredentialState.ACTIVE && (!clock.instant().isBefore(c.expiresAt) || now - c.startedNanos >= tokenTtl().toNanos())) {
            c.state = CredentialState.EXPIRED;
            if (activeCredential == c) activeCredential = null;
        }
    }
    private static void requireChallengeState(ChallengeRecord c, ChallengeState required) {
        if (c.state == required) return;
        switch (c.state) {
            case EXPIRED -> throw failure(Error.EXPIRED, 410, 0);
            case CONSUMED -> throw failure(Error.CONSUMED, 409, 0);
            case CANCELLED -> throw failure(Error.CANCELLED, 409, 0);
            case FAILED -> throw failure(Error.PROTECTION_FAILED, 503, 0);
            default -> throw failure(Error.INVALID_STATE, 409, 0);
        }
    }
    private static ChallengeStatus view(ChallengeRecord c) { return new ChallengeStatus(c.id, c.state, c.scope, c.expiresAt); }
    private static Verified view(CredentialRecord c) { return new Verified(c.id, c.owner, c.binding, c.scope, c.expiresAt); }
    private static CredentialStatus status(CredentialRecord c) { return new CredentialStatus(c.id, c.state, c.scope, c.issuedAt, c.expiresAt); }
    private static void requireText(String value) {
        if (value == null || value.isBlank() || value.length() > MAX_TEXT) throw failure(Error.INVALID_INPUT, 400, 0);
    }
    private static String generatedText(Supplier<String> factory, boolean token) {
        String value = factory.get();
        if (value == null || value.isBlank() || value.length() > MAX_TEXT || (token && value.length() < 32)) {
            throw failure(Error.FACTORY_FAILED, 503, 0);
        }
        return value;
    }
    private static byte[] sha256(byte[] value) {
        try { return MessageDigest.getInstance("SHA-256").digest(value); }
        catch (NoSuchAlgorithmException impossibleOnJdk17) { throw new IllegalStateException("SHA-256 unavailable"); }
    }
    private static String tokenHash(String token) {
        return G2OwnerTokenHashStore.hashToken(token);
    }
    private static long seconds(long nanos) { return Math.max(1, (nanos + 999_999_999L) / 1_000_000_000L); }
    private static Failure failure(Error error, int httpStatus, long retry) { return new Failure(error, httpStatus, retry); }
}
