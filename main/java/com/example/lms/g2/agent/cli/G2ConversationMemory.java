package com.example.lms.g2.agent.cli;

import com.example.lms.api.even.G2CredentialLifecycleListener;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** Bounded, synchronized server memory above all backends; only successful pairs are stored. */
@Component
public final class G2ConversationMemory implements G2CredentialLifecycleListener {
    private static final int TURN_CHARS = 800;
    private final boolean enabled;
    private final int maxTurns;
    private final long idleMs;
    private final Clock clock;
    private final int maxSessions;
    private final int maxChars;
    private final LinkedHashMap<String, Session> sessions = new LinkedHashMap<>(16, .75f, true);
    /** Per-credential epoch; a revoke/reissue advances it so stale in-flight commits drop. */
    private final LinkedHashMap<String, Long> epochs = new LinkedHashMap<>(16, .75f, false);
    private int chars;

    /** Default retention is 12 pairs, six idle hours, 1024 credentials and two million characters. */
    @Autowired
    public G2ConversationMemory(@Value("${awx.g2.agent.memory.enabled:true}") boolean enabled,
            @Value("${awx.g2.agent.memory.max-turns:12}") int maxTurns,
            @Value("${awx.g2.agent.memory.idle-ttl-minutes:360}") long idleMinutes) {
        this(enabled, maxTurns, Duration.ofMinutes(Math.max(1, Math.min(43_200, idleMinutes))),
                Clock.systemUTC(), 1024, 2_000_000);
    }

    G2ConversationMemory(boolean enabled, int maxTurns, Duration ttl, Clock clock,
            int maxSessions, int maxChars) {
        this.enabled = enabled;
        this.maxTurns = Math.max(1, Math.min(12, maxTurns));
        this.idleMs = Math.max(1, ttl.toMillis());
        this.clock = clock;
        this.maxSessions = Math.max(1, maxSessions);
        this.maxChars = Math.max(1, maxChars);
    }

    /** Derives a non-reversible namespace from the verified credential ID, never its bearer token. */
    public static String sessionKey(String credentialId) {
        return sessionKey(credentialId, false);
    }

    public static String sessionKey(String credentialId, boolean dabark) {
        if (credentialId == null || credentialId.isBlank()) throw new IllegalArgumentException("credential_required");
        String namespace = dabark ? "dabark-conversation:" : "g2-conversation:";
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest((namespace + credentialId).getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException("sha256_unavailable");
        }
    }

    /** Returns an immutable chronological snapshot, refreshing idle time only for this credential. */
    public synchronized List<G2CliBackend.Message> recent(String key) {
        if (!enabled) return List.of();
        expire();
        Session session = sessions.get(key);
        if (session == null) return List.of();
        session.touched = clock.millis();
        return List.copyOf(session.messages);
    }

    /** Epoch captured when a turn is admitted; commit() compares it at store time. */
    public synchronized long admit(String key) {
        return epochs.getOrDefault(key, 0L);
    }

    /** Commits the pair only while the epoch captured at admission is still current. */
    public synchronized void commit(String key, long admittedEpoch, String question, String answer) {
        if (admittedEpoch != 0L || epochs.containsKey(key)) return;
        remember(key, question, answer);
    }

    /** A revoked credential loses its session and its epoch, killing in-flight commits. */
    @Override public synchronized void onRevoked(String credentialId) {
        evictCredential(credentialId);
    }

    /** Only the replaced credential is evicted; the successor keeps its own namespace. */
    @Override public synchronized void onReissued(String previousCredentialId, String newCredentialId) {
        evictCredential(previousCredentialId);
    }

    private void evictCredential(String credentialId) {
        if (credentialId == null || credentialId.isBlank()) return;
        evictSession(sessionKey(credentialId, false));
        evictSession(sessionKey(credentialId, true));
    }

    private void evictSession(String key) {
        Session removed = sessions.remove(key);
        if (removed != null) {
            chars -= removed.messages.stream().mapToInt(message -> message.content().length()).sum();
        }
        epochs.merge(key, 1L, Long::sum);
        while (epochs.size() > 2L * maxSessions) {
            var eldest = epochs.keySet().iterator();
            eldest.next();
            eldest.remove();
        }
    }

    /** Stores a whole pair atomically; global eviction never leaves a partial pair. */
    public synchronized void remember(String key, String question, String answer) {
        if (!enabled || question == null || answer == null || answer.isBlank()) return;
        expire();
        Session session = sessions.computeIfAbsent(key, ignored -> new Session());
        session.touched = clock.millis();
        session.messages.add(new G2CliBackend.Message("user", clip(question)));
        session.messages.add(new G2CliBackend.Message("assistant", clip(answer)));
        chars += clip(question).length() + clip(answer).length();
        while (session.messages.size() > maxTurns * 2) {
            chars -= session.messages.remove(0).content().length();
            chars -= session.messages.remove(0).content().length();
        }
        while (sessions.size() > maxSessions || chars > maxChars) removeOldest();
    }

    private static String clip(String value) {
        value = G2DataRedactor.redact(value);
        int end = Math.min(TURN_CHARS, value.length());
        if (end < value.length() && Character.isHighSurrogate(value.charAt(end - 1))) end--;
        return value.substring(0, end);
    }

    private void expire() {
        var iterator = sessions.entrySet().iterator();
        while (iterator.hasNext()) {
            Session session = iterator.next().getValue();
            if (clock.millis() - session.touched >= idleMs) {
                chars -= session.messages.stream().mapToInt(message -> message.content().length()).sum();
                iterator.remove();
            }
        }
    }

    private void removeOldest() {
        var iterator = sessions.entrySet().iterator();
        Session session = iterator.next().getValue();
        chars -= session.messages.stream().mapToInt(message -> message.content().length()).sum();
        iterator.remove();
    }

    private static final class Session {
        private long touched;
        private final List<G2CliBackend.Message> messages = new ArrayList<>();
    }
}
