package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Clock;
import java.util.*;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseCookie;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/** Process-local, signed guest identities. No authentication or producer authority. */
@Component
public class GuestDemoIdentity {
    static final String COOKIE_NAME = "novaGuest";
    static final String CSRF_HEADER = "X-Nova-Demo-CSRF";
    static final String REQUEST_SESSION = GuestDemoIdentity.class.getName() + ".session";
    static final long TTL_MS = 2 * 60 * 60 * 1000L;
    private final byte[] signingKey = new byte[32];
    private final Clock clock;
    private final PublicRequestBudgetGuard budgets;
    private final Map<String,Session> sessions = new HashMap<>();
    @Value("${nova.guest-demo.enabled:false}") private boolean enabled;
    @Autowired(required=false) private NovaFocusService focus;

    static final class Session {
        final String id = UUID.randomUUID().toString();
        final String assistId = "guest-" + UUID.randomUUID();
        final String csrf = UUID.randomUUID().toString();
        final long expiresAt;
        final Map<String,String> questions = new HashMap<>();
        Session(long expiresAt) { this.expiresAt = expiresAt; }
        String owner() { return "guest:" + id; }
        @Override public String toString() { return "GuestDemoSession[redacted]"; }
    }
    @Autowired public GuestDemoIdentity(PublicRequestBudgetGuard budgets) { this(budgets, Clock.systemUTC()); }
    GuestDemoIdentity(PublicRequestBudgetGuard budgets, Clock clock) {
        this.budgets = budgets; this.clock = clock; new SecureRandom().nextBytes(signingKey);
    }
    boolean enabled() { return enabled; }
    void requireEnabled() { if (!enabled) throw failure(HttpStatus.NOT_FOUND, "guest_demo_disabled"); }
    static boolean isGuest(String owner) { return owner != null && owner.startsWith("guest:"); }
    /** The only writable guest preference is display length; all capabilities stay server-owned. */
    static NovaFocusSettings settings(int answerLength) {
        var d = NovaFocusSettings.defaults();
        return new NovaFocusSettings(true, d.wakeWord(), d.utteranceQuietMs(), d.followupIdleMs(),
            d.wakeListenTimeoutMs(), d.presentation(), false, false,
            new NovaFocusSettings.Snapshot(false, "FOLD_REAR", false),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.AUTO, null,
                new NovaFocusSettings.Routing(NovaFocusSettings.ExecutionTarget.API_ONLY, true, List.of())),
            new NovaFocusSettings.RecentContext(false, 180, 12, 2000),
            new NovaFocusSettings.Memory(NovaFocusSettings.Memory.Mode.OFF,
                NovaFocusSettings.Memory.GraphMode.OFF, 4, NovaFocusSettings.Memory.EmbeddingPrefer.CLOUD_THEN_LOCAL, null),
            answerLength, false, null);
    }
    synchronized Session issue() {
        requireEnabled(); purgeExpired();
        if (sessions.size() >= 5) throw failure(HttpStatus.TOO_MANY_REQUESTS, "guest_capacity");
        var session = new Session(clock.millis() + TTL_MS); sessions.put(session.id, session); return session;
    }
    synchronized Session resolve(String token) {
        requireEnabled(); purgeExpired();
        if (token == null || token.length() > 200) throw failure(HttpStatus.UNAUTHORIZED, "guest_session_expired");
        var parts = token.split("\\.", -1);
        if (parts.length != 3 || !parts[0].matches("[a-f0-9-]{36}") || !parts[1].matches("[0-9]{1,16}")
                || !parts[2].matches("[a-f0-9]{64}")) throw failure(HttpStatus.UNAUTHORIZED, "guest_session_expired");
        String payload = parts[0] + "." + parts[1];
        if (!MessageDigest.isEqual(signature(payload).getBytes(StandardCharsets.US_ASCII),
                parts[2].getBytes(StandardCharsets.US_ASCII))) throw failure(HttpStatus.UNAUTHORIZED, "guest_session_expired");
        var session = sessions.get(parts[0]);
        if (session == null || !parts[1].equals(Long.toString(session.expiresAt)))
            throw failure(HttpStatus.UNAUTHORIZED, "guest_session_expired");
        return session;
    }
    synchronized Session require(HttpServletRequest request) {
        requireEnabled();
        if (request.getAttribute(REQUEST_SESSION) instanceof Session registered
                && sessions.get(registered.id) == registered && clock.millis() < registered.expiresAt) return registered;
        return resolve(token(request));
    }
    static String token(HttpServletRequest request) {
        if (request.getCookies() == null) return null;
        String found = null;
        for (Cookie candidate : request.getCookies()) if (COOKIE_NAME.equals(candidate.getName())) {
            if (found != null) throw failure(HttpStatus.UNAUTHORIZED, "guest_session_expired");
            found = candidate.getValue();
        }
        return found;
    }
    String signedToken(Session session) {
        String payload = session.id + "." + session.expiresAt; return payload + "." + signature(payload);
    }
    String cookie(Session session, boolean secure) {
        long remaining = Math.max(0, (session.expiresAt - clock.millis()) / 1000);
        return ResponseCookie.from(COOKIE_NAME, signedToken(session)).httpOnly(true).secure(secure)
            .sameSite("Strict").path("/demo/nova").maxAge(remaining).build().toString();
    }
    static String clearCookie(boolean secure) {
        return ResponseCookie.from(COOKIE_NAME, "").httpOnly(true).secure(secure).sameSite("Strict")
            .path("/demo/nova").maxAge(0).build().toString();
    }
    void csrf(Session session, String presented) {
        if (presented == null || !MessageDigest.isEqual(session.csrf.getBytes(StandardCharsets.US_ASCII),
                presented.getBytes(StandardCharsets.US_ASCII))) throw failure(HttpStatus.FORBIDDEN, "guest_csrf");
    }
    synchronized boolean question(Session session, String requestId, String text) {
        if (sessions.get(session.id) != session || clock.millis() >= session.expiresAt)
            throw failure(HttpStatus.UNAUTHORIZED, "guest_session_expired");
        NovaFocusState.validateManualInput(requestId, text);
        String bodyHash = NovaFocusHistoryService.digest(text.strip());
        String acceptedHash = session.questions.get(requestId);
        if (acceptedHash != null) {
            if (!acceptedHash.equals(bodyHash)) throw failure(HttpStatus.CONFLICT, "guest_request_conflict");
            return false;
        }
        budgets.validateGuestQuestions(session.questions.size() + 1);
        budgets.validateGuestMoney(NovaFocusHistoryService.digest(session.id+":"+requestId+":"+bodyHash));
        session.questions.put(requestId, bodyHash); return true;
    }
    synchronized int used(Session session) { return session.questions.size(); }
    synchronized void revoke(Session session) { sessions.remove(session.id, session); }
    @org.springframework.scheduling.annotation.Scheduled(fixedDelay=60_000)
    synchronized List<Session> purgeExpired() {
        var expired = sessions.values().stream().filter(s -> clock.millis() >= s.expiresAt).toList();
        expired.forEach(s -> { sessions.remove(s.id, s); if (focus != null) focus.detach(s.assistId, "guest_expired"); });
        return expired;
    }
    private String signature(String value) {
        try {
            var mac = Mac.getInstance("HmacSHA256"); mac.init(new SecretKeySpec(signingKey, "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(value.getBytes(StandardCharsets.US_ASCII)));
        } catch (java.security.GeneralSecurityException failure) { throw new IllegalStateException("guest_signing_unavailable", failure); }
    }
    static ResponseStatusException failure(HttpStatus status, String code) { return new ResponseStatusException(status, code); }
}
