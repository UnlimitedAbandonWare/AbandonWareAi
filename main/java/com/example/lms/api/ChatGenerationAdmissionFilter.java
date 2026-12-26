package com.example.lms.api;

import com.example.lms.infra.upstash.UpstashRedisClient;
import com.example.lms.web.ClientOwnerKeyResolver;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import org.apache.commons.codec.digest.DigestUtils;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import javax.sql.DataSource;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;

/** Distributed cost admission, after authentication and bounded body intake, before generation. */
@Component
@Order(Ordered.LOWEST_PRECEDENCE - 100)
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
@ConditionalOnProperty(name = "chat.admission.enabled", havingValue = "true", matchIfMissing = true)
public final class ChatGenerationAdmissionFilter extends OncePerRequestFilter {
    private static final long RETENTION_MS = Duration.ofHours(24).toMillis();
    private static final Set<String> GENERATION = Set.of("/api/chat", "/api/chat/sync", "/api/chat/stream");
    private static final Set<String> PROTECTED_RAG = Set.of("/api/rag/query", "/api/rag/probe");
    private static final String REDIS_PREFIX = "chat:{admission}:";
    private final UpstashRedisClient redis;
    private final JdbcTemplate jdbc;
    private final org.springframework.transaction.support.TransactionTemplate transactions;
    @org.springframework.beans.factory.annotation.Autowired
    private com.fasterxml.jackson.databind.ObjectMapper json = new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules();
    private static final String COMPLETION_ATTRIBUTE = ChatGenerationAdmissionFilter.class.getName()+".completion";
    private static final String RETIREMENT_ATTRIBUTE = ChatGenerationAdmissionFilter.class.getName()+".retireBeforeDispatch";
    private final ClientOwnerKeyResolver owners;
    private final String script;
    @Value("${demo.mode:${DEMO_MODE:false}}") private boolean demoMode;
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.core.env.Environment environment;
    private boolean demoAdmission() {
        return demoMode || (environment != null && environment.acceptsProfiles(org.springframework.core.env.Profiles.of("local")));
    }
    /** Request-scoped approval only. It retains no question, answer, credential or remote claim. */
    public static final class DemoPermit implements java.util.function.Consumer<Object>, Runnable {
        private final AtomicBoolean completed = new AtomicBoolean();
        public boolean accepted() { return true; }
        public boolean completed() { return completed.get(); }
        @Override public void accept(Object ignored) { completed.set(true); }
        @Override public void run() { /* Explicit local/demo cost approval. */ }
    }
    @Value("${chat.admission.user-capacity:20}") private int userCapacity = 20;
    @Value("${chat.admission.user-per-minute:2}") private int userPerMinute = 2;
    @Value("${chat.admission.ip-capacity:60}") private int ipCapacity = 60;
    @Value("${chat.admission.ip-per-minute:12}") private int ipPerMinute = 12;
    @Value("${chat.admission.service-capacity:60}") private int serviceCapacity = 60;
    @Value("${chat.admission.service-refill-seconds:360}") private int serviceRefillSeconds = 360;
    @Value("${chat.admission.protected-capacity:8}") private int protectedCapacity = 8;
    @Value("${chat.admission.protected-refill-seconds:150}") private int protectedRefillSeconds = 150;
    // Retain explicit demo rolling-window overrides alongside the token buckets.
    @Value("${chat.admission.turn-window.per-minute:0}") private int turnPerMinute;
    @Value("${chat.admission.private-development:false}") private boolean privateDevelopment;
    @Value("${chat.admission.private-development-allowed-ports:18190}") private String privateDevelopmentAllowedPorts = "18190";
    @Value("${chat.admission.turn-window.hourly-enabled:false}") private boolean turnHourlyEnabled;
    @Value("${chat.admission.turn-window.per-hour:10}") private int turnPerHour = 10;
    @Value("${chat.admission.turn-window.max-keys:8192}") private int turnMaxKeys = 8192;
    private java.util.function.LongSupplier turnClock = System::currentTimeMillis;
    private volatile RollingTurnWindow turnWindow;
    private record RateDecision(long code, long retryMs, String scope) {}
    private synchronized RollingTurnWindow turnWindow() {
        if (turnWindow == null) turnWindow = new RollingTurnWindow(turnMaxKeys, turnClock);
        return turnWindow;
    }
    public long getEvictedTurnWindowKeys() { return turnWindow == null ? 0 : turnWindow.evictedKeys(); }
    public long getEvictedTurnReplayKeys() { return turnWindow == null ? 0 : turnWindow.evictedReplayKeys(); }

    public ChatGenerationAdmissionFilter(UpstashRedisClient redis, DataSource dataSource, ClientOwnerKeyResolver owners) {
        this.redis = redis; this.owners = owners; this.jdbc = new JdbcTemplate(dataSource);
        this.transactions = new org.springframework.transaction.support.TransactionTemplate(new org.springframework.jdbc.datasource.DataSourceTransactionManager(dataSource));
        this.transactions.setTimeout(2);
        this.jdbc.setQueryTimeout(2);
        try { this.script = new ClassPathResource("redis/chat_admission.lua").getContentAsString(StandardCharsets.UTF_8); }
        catch (IOException failure) { throw new IllegalStateException("chat_admission_script_missing"); }
    }
    @jakarta.annotation.PostConstruct void validate() {
        if (java.util.stream.IntStream.of(userCapacity, userPerMinute, ipCapacity, ipPerMinute,
                serviceCapacity, serviceRefillSeconds, protectedCapacity, protectedRefillSeconds,
                turnPerHour, turnMaxKeys).anyMatch(value -> value < 1 || value > 100_000)
                || turnPerMinute < 0 || turnPerMinute > 100_000)
            throw new IllegalStateException("chat_admission_invalid_limits");
        if (privateDevelopment && (environment == null
                || !environment.acceptsProfiles(org.springframework.core.env.Profiles.of("local & !prod"))
                || !isAllowedPrivateDevPort(environment.getProperty("server.port"))
                || !Set.of("127.0.0.1", "::1").contains(environment.getProperty("server.address", "")))) {
            throw new IllegalStateException("chat_admission_private_development_requires_local_18190");
        }
    }

    boolean isAllowedPrivateDevPort(String rawPort) {
        if (rawPort == null || rawPort.isBlank()) {
            return false;
        }
        String candidate = rawPort.trim();
        if (!isValidPortToken(candidate)) {
            return false;
        }
        String spec = (privateDevelopmentAllowedPorts == null || privateDevelopmentAllowedPorts.isBlank())
                ? "18190"
                : privateDevelopmentAllowedPorts;
        for (String token : spec.split(",")) {
            String trimmed = token.trim();
            if (isValidPortToken(trimmed) && trimmed.equals(candidate)) {
                return true;
            }
        }
        return false;
    }

    private static boolean isValidPortToken(String token) {
        if (token == null || !token.matches("[1-9][0-9]{0,4}")) {
            return false;
        }
        int port = Integer.parseInt(token);
        return port >= 1 && port <= 65535;
    }
    @Override protected boolean shouldNotFilter(HttpServletRequest request) {
        String path = path(request);
        return !"POST".equals(request.getMethod()) || !(GENERATION.contains(path) || PROTECTED_RAG.contains(path))
                || ("/api/chat/stream".equals(path) && Boolean.parseBoolean(request.getParameter("attach")));
    }
    @Override protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        if (PROTECTED_RAG.contains(path(request))) {
            try {
                reserveProtected(ownerHash(SecurityContextHolder.getContext().getAuthentication()), clientIp(request));
            } catch (RateRejection limited) {
                rejectRate(response, limited.scope, limited.retryMs);
                return;
            } catch (RuntimeException unavailable) {
                reject(response, 503, "chat_admission_unavailable", 1000);
                return;
            }
            chain.doFilter(request, response);
            return;
        }
        String key = request.getHeader("Idempotency-Key");
        if (key != null && !key.matches("[A-Za-z0-9._:-]{1,128}")) {
            reject(response, 400, "invalid_idempotency_key", 0); return;
        }
        if (demoAdmission()) {
            response.setHeader("X-Admission-Mode", "demo-memory-rolling");
            RollingTurnWindow window;
            RollingTurnWindow.Result stamp;
            try {
                window = turnWindow();
                var auth = SecurityContextHolder.getContext().getAuthentication();
                String owner = ownerHash(auth);
                String ip = clientIp(request);
                String replay = key == null ? null : DigestUtils.sha256Hex(owner + "\n" + path(request) + "\n" + key);
                String fingerprint = null;
                if (key != null) {
                    Object bodyHash = request.getAttribute("chat.admission.bodySha256");
                    if (!(bodyHash instanceof String hash) || !hash.matches("[a-fA-F0-9]{64}"))
                        throw new IllegalStateException("bounded_body_required");
                    String canonicalHash = Objects.toString(request.getAttribute("chat.admission.semanticSha256"), hash);
                    fingerprint = SemanticRequestFingerprint.request(request, path(request), canonicalHash);
                }
                stamp = window.tryAcquire(replay, fingerprint, rollingRules(owner), bucketRules(owner, ip, false));
            } catch (RuntimeException unavailable) {
                reject(response, 503, "chat_admission_unavailable", 1000); return;
            }
            if (stamp.rejectionReason() != null) {
                reject(response, 409, stamp.rejectionReason(), 0); return;
            }
            if (!stamp.accepted()) {
                rejectRate(response, stamp.scope(), stamp.retryAfterMs());
                return;
            }
            request.setAttribute("chat.admission.turnStamp", stamp);
            var permit = new DemoPermit();
            request.setAttribute("chat.admission.demoPermit", permit);
            request.setAttribute(COMPLETION_ATTRIBUTE, permit);
            try { chain.doFilter(request, response); }
            finally {
                if (Boolean.TRUE.equals(request.getAttribute("chat.admission.neverDispatched"))) window.release(stamp);
            }
            return;
        }
        Claim claim = null;
        try {
            var auth = SecurityContextHolder.getContext().getAuthentication();
            String owner = ownerHash(auth);
            String ip = clientIp(request);
            Object bodyHash = request.getAttribute("chat.admission.bodySha256");
            if (!(bodyHash instanceof String hash) || !hash.matches("[a-fA-F0-9]{64}"))
                throw new IllegalStateException("bounded_body_required");
            String canonicalHash = Objects.toString(request.getAttribute("chat.admission.semanticSha256"), (String) bodyHash);
            String fingerprint = SemanticRequestFingerprint.request(request, path(request), canonicalHash);
            String keyHash = key == null ? "unused" : DigestUtils.sha256Hex("v2\n" + owner + "\n" + path(request) + "\n" + key);
            String token = UUID.randomUUID().toString();
            if (key != null) {
                jdbc.update("DELETE FROM awx_chat_requests WHERE key_hash=? AND expires_at<=?", keyHash, System.currentTimeMillis());
                if (rejectExisting(response, keyHash, fingerprint)) return;
                // Retain pre-upgrade fences conservatively until their original retention ends.
                String legacyKey = DigestUtils.sha256Hex(owner + ":" + key);
                jdbc.update("DELETE FROM awx_chat_requests WHERE key_hash=? AND expires_at<=?", legacyKey, System.currentTimeMillis());
                String legacyFingerprint = DigestUtils.sha256Hex(request.getMethod()+"\n"+path(request)+"\n"+Objects.toString(request.getQueryString(),"")+"\n"+bodyHash);
                if (rejectExisting(response, legacyKey, legacyFingerprint)) return;
            }
            var decision = distributedAdmission(bucketRules(owner, ip, false), keyHash, fingerprint, token, key != null);
            if (decision.code() == 0) { rejectRate(response, decision.scope(), decision.retryMs()); return; }
            if (decision.code() == 2) { reject(response, 409, "idempotency_duplicate", 0); return; }
            if (decision.code() == 3) { reject(response, 409, "idempotency_payload_mismatch", 0); return; }
            if (decision.code() != 1) throw admissionUnavailable();
            if (key != null) {
                try {
                    jdbc.update("INSERT INTO awx_chat_requests(key_hash,owner_hash,fingerprint,claim_token,state,created_at) VALUES(?,?,?,?,'IN_PROGRESS',?)",
                            keyHash, owner, fingerprint, token, System.currentTimeMillis());
                } catch (DuplicateKeyException duplicate) {
                    if (rejectExisting(response, keyHash, fingerprint)) return;
                    throw duplicate;
                }
                claim = new Claim(keyHash, token, "/api/chat/stream".equals(path(request)));
                request.setAttribute(COMPLETION_ATTRIBUTE, (java.util.function.Consumer<Object>) claim::complete);
                request.setAttribute(RETIREMENT_ATTRIBUTE, (java.util.function.BooleanSupplier) claim::retireBeforeDispatch);
            }
        } catch (RuntimeException unavailable) {
            reject(response, 503, "chat_admission_unavailable", 1000); return;
        }
        try {
            chain.doFilter(request, response);
            if (claim != null) {
                if (request.isAsyncStarted()) {
                    try { request.getAsyncContext().addListener(claim); }
                    catch (IllegalStateException alreadyCompleted) { claim.finish(false); }
                } else claim.finish(response.getStatus() < 500);
            }
        } catch (IOException | ServletException | RuntimeException failed) {
            if (claim != null) claim.finish(false);
            throw failed;
        }
    }
    private String ownerHash(Authentication auth) {
        boolean realUser = auth != null && auth.isAuthenticated() && !(auth instanceof AnonymousAuthenticationToken)
                && !Set.of("proto-open", "admin-token").contains(auth.getName());
        return DigestUtils.sha256Hex(realUser ? "user:" + auth.getName() : "owner:" + owners.ownerKey());
    }
    private String clientIp(HttpServletRequest request) {
        String ip = owners.clientIpHash(request);
        if (ip == null || !ip.matches("[a-fA-F0-9]{64}")) throw admissionUnavailable();
        return ip;
    }
    private List<RollingTurnWindow.Rule> rollingRules(String owner) {
        if (privateDevelopment) return List.of();
        int retained = Math.max(turnPerMinute * 60, turnPerHour);
        var rules = new ArrayList<RollingTurnWindow.Rule>(2);
        if (turnPerMinute > 0)
            rules.add(new RollingTurnWindow.Rule("owner:" + owner, turnPerMinute, 60_000, retained, "minute"));
        if (turnHourlyEnabled)
            rules.add(new RollingTurnWindow.Rule("owner:" + owner, turnPerHour, 3_600_000, retained, "hour"));
        return rules;
    }
    private List<RollingTurnWindow.BucketRule> bucketRules(String owner, String ip, boolean protectedWork) {
        if (privateDevelopment) return List.of();
        var buckets = new ArrayList<RollingTurnWindow.BucketRule>(protectedWork ? 4 : 3);
        buckets.add(new RollingTurnWindow.BucketRule("user:" + owner, userCapacity, 60_000.0 / userPerMinute, "user", false));
        buckets.add(new RollingTurnWindow.BucketRule("ip:" + ip, ipCapacity, 60_000.0 / ipPerMinute, "ip", false));
        buckets.add(new RollingTurnWindow.BucketRule("service", serviceCapacity, serviceRefillSeconds * 1000.0, "service", true));
        if (protectedWork) {
            buckets.add(new RollingTurnWindow.BucketRule("protected", protectedCapacity,
                    protectedRefillSeconds * 1000.0, "protected", true));
        }
        return buckets;
    }
    private RateDecision distributedAdmission(List<RollingTurnWindow.BucketRule> buckets, String keyHash,
                                              String fingerprint, String token, boolean idempotent) {
        if (!redis.enabled()) throw admissionUnavailable();
        var keys = new ArrayList<String>();
        keys.add(REDIS_PREFIX + "key:" + keyHash);
        var args = new ArrayList<>(List.of(fingerprint, token, idempotent ? "1" : "0", Long.toString(RETENTION_MS)));
        for (var bucket : buckets) {
            keys.add(REDIS_PREFIX + bucket.key());
            args.add(Integer.toString(bucket.capacity()));
            args.add(Double.toString(bucket.refillMillis()));
        }
        List<Long> reply = redis.eval(script, keys, args).block(Duration.ofSeconds(2));
        if (reply == null || reply.size() != 3) throw admissionUnavailable();
        long index = reply.get(2);
        if (reply.get(0) == 0 && (index < 1 || index > buckets.size() || reply.get(1) < 1)) {
            throw admissionUnavailable();
        }
        return new RateDecision(reply.get(0), reply.get(1), index > 0 ? buckets.get((int) index - 1).scope() : null);
    }
    private boolean rejectExisting(HttpServletResponse response, String key, String fingerprint) throws IOException {
        var rows = jdbc.query("SELECT r.fingerprint,r.state,x.result_json,x.content_type FROM awx_chat_requests r LEFT JOIN awx_chat_request_results x ON x.key_hash=r.key_hash WHERE r.key_hash=?",
                (rs, row) -> new String[]{rs.getString(1),rs.getString(2),rs.getString(3),rs.getString(4)}, key);
        if (rows.isEmpty()) return false;
        var prior=rows.get(0);boolean same = prior[0].equals(fingerprint);
        String replay = same && "COMPLETED".equals(prior[1]) ? replayableBody(prior[2]) : null;
        if (replay != null) {
            response.setStatus(200);response.setCharacterEncoding("UTF-8");response.setContentType(prior[3]);
            response.setHeader("Cache-Control","no-store");response.setHeader("X-Idempotent-Replay","true");
            response.setHeader("Access-Control-Expose-Headers","X-Idempotent-Replay");
            response.getWriter().write("text/event-stream".equals(prior[3])?"event: final\ndata: "+replay+"\n\n":replay);
            return true;
        }
        reject(response, 409, same ? "idempotency_duplicate" : "idempotency_payload_mismatch", 0);
        return true;
    }

    private String replayableBody(String stored) {
        if (stored == null) return null;
        try {
            var receipt = json.readTree(stored);
            var body = receipt.path("body");
            return receipt.path("receiptVersion").asInt() == 1 && body.isObject()
                    ? json.writeValueAsString(body) : null;
        } catch (com.fasterxml.jackson.core.JsonProcessingException invalid) {
            return null;
        }
    }
    /** Capture only hashes; the returned function never retains a servlet request or live content. */
    public Runnable costCheck(HttpServletRequest request) {
        var auth = SecurityContextHolder.getContext().getAuthentication();
        if (!demoAdmission() && (auth == null || !auth.isAuthenticated() || auth instanceof AnonymousAuthenticationToken))
            throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.UNAUTHORIZED, "authentication_required");
        String owner = ownerHash(auth);
        String ip = clientIp(request);
        return () -> reserveProtected(owner, ip);
    }
    public Runnable costCheckCurrentRequest() {
        var attributes = org.springframework.web.context.request.RequestContextHolder.getRequestAttributes();
        if (attributes instanceof org.springframework.web.context.request.ServletRequestAttributes servlet)
            return costCheck(servlet.getRequest());
        if (demoAdmission()) return new DemoPermit();
        throw admissionUnavailable();
    }
    private void reserveProtected(String owner, String ip) {
        try {
            var buckets = bucketRules(owner, ip, true);
            if (demoAdmission()) {
                var decision = turnWindow().tryAcquire(null, null, List.of(), buckets);
                if (!decision.accepted()) throw new RateRejection(decision.scope(), decision.retryAfterMs());
            } else {
                var decision = distributedAdmission(buckets, "unused", "unused", "unused", false);
                if (decision.code() == 0) throw new RateRejection(decision.scope(), decision.retryMs());
                if (decision.code() != 1) throw admissionUnavailable();
            }
        } catch (org.springframework.web.server.ResponseStatusException classified) { throw classified; }
        catch (RuntimeException unavailable) { throw admissionUnavailable(); }
    }
    private static org.springframework.web.server.ResponseStatusException admissionUnavailable() {
        return new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE,"chat_admission_unavailable");
    }
    private static final class RateRejection extends org.springframework.web.server.ResponseStatusException {
        private final org.springframework.http.HttpHeaders headers = new org.springframework.http.HttpHeaders();
        private final String scope;
        private final long retryMs;
        RateRejection(String scope, long retryMs) {
            super(org.springframework.http.HttpStatus.TOO_MANY_REQUESTS,"chat_rate_limited");
            this.scope = scope;
            this.retryMs = retryMs;
            headers.set("X-RateLimit-Scope", scope);
            headers.set("Retry-After",Long.toString(Math.max(1,(retryMs+999)/1000)));
        }
        @Override public org.springframework.http.HttpHeaders getHeaders() {return headers;}
    }
    @Scheduled(fixedDelay = 60_000) public void purgeExpired() {
        if (demoAdmission()) return;
        try { jdbc.update("DELETE FROM awx_chat_requests WHERE expires_at<=? LIMIT 1000", System.currentTimeMillis()); }
        catch (RuntimeException unavailable) { /* Admission itself fails closed; preserve unknown claims. */ System.getLogger(ChatGenerationAdmissionFilter.class.getName()).log(System.Logger.Level.DEBUG,"admission purge failed; claims preserved",unavailable);}
    }
    private final class Claim implements AsyncListener {
        private final String key, token;
        private final boolean stream;
        private final AtomicBoolean finished = new AtomicBoolean();
        private final AtomicBoolean detached = new AtomicBoolean();
        Claim(String key, String token, boolean stream) { this.key = key; this.token = token; this.stream=stream; }
        void complete(Object result) {
            var persistence = stream
                    ? result instanceof com.example.lms.dto.ChatStreamEvent event
                        && "final".equals(event.type()) && event.generationTermination() == null
                            ? event.answerPersistence() : null
                    : result instanceof com.example.lms.dto.ChatResponseDto dto && dto.getGenerationTermination() == null
                            ? dto.getAnswerPersistence() : null;
            var persistedAnswer = com.example.lms.dto.ChatResponseDto.AnswerPersistence.PERSISTED;
            var ephemeralAnswer = com.example.lms.dto.ChatResponseDto.AnswerPersistence.EPHEMERAL;
            if ((persistence != persistedAnswer && persistence != ephemeralAnswer)
                    || !finished.compareAndSet(false, true)) return;
            try {
                long now = System.currentTimeMillis();
                if (persistence == ephemeralAnswer) {
                    jdbc.update("UPDATE awx_chat_requests SET state='EPHEMERAL',completed_at=?,expires_at=? "
                            + "WHERE key_hash=? AND claim_token=? AND state IN ('IN_PROGRESS','OUTCOME_UNKNOWN')",
                            now, now + RETENTION_MS, key, token);
                    return;
                }
                // Google grounded output is for this live request only. Preserve the main replay contract.
                com.fasterxml.jackson.databind.JsonNode persisted=json.valueToTree(result);
                if(persisted instanceof com.fasterxml.jackson.databind.node.ObjectNode object)
                    object.remove("googleSearchRescue");
                var receipt = json.createObjectNode();
                receipt.put("receiptVersion", 1);
                receipt.set("body", persisted);
                byte[] encoded=json.writeValueAsBytes(receipt);
                if(encoded.length>2*1024*1024)throw new IllegalStateException("result_limit");
                String body=new String(encoded,StandardCharsets.UTF_8);
                transactions.executeWithoutResult(status->{
                    int changed=jdbc.update("UPDATE awx_chat_requests SET state='COMPLETED',completed_at=?,expires_at=? "
                            + "WHERE key_hash=? AND claim_token=? AND state IN ('IN_PROGRESS','OUTCOME_UNKNOWN')",
                            now,now+RETENTION_MS,key,token);
                    if(changed==1)jdbc.update("INSERT INTO awx_chat_request_results(key_hash,result_json,content_type) VALUES(?,?,?)",key,body,stream?"text/event-stream":"application/json");
                });
            } catch(Exception unavailable) { markUnknown(); }
        }
        boolean retireBeforeDispatch() {
            if (!finished.compareAndSet(false, true)) return false;
            long now = System.currentTimeMillis();
            try {
                return jdbc.update("UPDATE awx_chat_requests SET state='REJECTED_BEFORE_DISPATCH',completed_at=?,expires_at=? "
                                + "WHERE key_hash=? AND claim_token=? AND state='IN_PROGRESS'",
                        now, now + RETENTION_MS, key, token) == 1;
            } catch (RuntimeException unavailable) {
                markUnknown();
                return false;
            }
        }
        void finish(boolean completed) {
            // A detached SSE worker can still deliver its typed receipt. Fence re-dispatch
            // immediately, but leave the original claim's one terminal callback available.
            if (stream) {
                if (finished.get() || !detached.compareAndSet(false, true)) return;
            } else if (!finished.compareAndSet(false, true)) return;
            markUnknown();
        }
        private void markUnknown() {
            try { jdbc.update("UPDATE awx_chat_requests SET state='OUTCOME_UNKNOWN',completed_at=NULL,expires_at=NULL WHERE key_hash=? AND claim_token=? AND state='IN_PROGRESS'",key,token); }
            catch (RuntimeException unavailable) { /* Keep the non-expiring fence; never retry inference. */ System.getLogger(ChatGenerationAdmissionFilter.class.getName()).log(System.Logger.Level.DEBUG,"admission outcome fence update failed; non-expiring fence kept",unavailable);}
        }
        public void onComplete(AsyncEvent event) { finish(((HttpServletResponse) event.getAsyncContext().getResponse()).getStatus() < 500); }
        public void onTimeout(AsyncEvent event) { finish(false); }
        public void onError(AsyncEvent event) { finish(false); }
        public void onStartAsync(AsyncEvent event) { event.getAsyncContext().addListener(this); }
    }
    // Called before a rejected stream can subscribe or dispatch a generation worker.
    static boolean retireBeforeDispatch(HttpServletRequest request) {
        if (request == null) return false;
        request.setAttribute("chat.admission.neverDispatched", Boolean.TRUE);
        Object retirement = request.getAttribute(RETIREMENT_ATTRIBUTE);
        return retirement instanceof java.util.function.BooleanSupplier claim
                ? claim.getAsBoolean() : request.getAttribute("chat.admission.demoPermit") instanceof DemoPermit;
    }

    @SuppressWarnings("unchecked")
    public static java.util.function.Consumer<Object> completion(HttpServletRequest request) {
        Object receipt=request==null?null:request.getAttribute(COMPLETION_ATTRIBUTE);
        return receipt instanceof java.util.function.Consumer<?>?(java.util.function.Consumer<Object>)receipt:ignored->{};
    }
    private static String path(HttpServletRequest request) {
        String servlet = request.getServletPath();
        return servlet == null || servlet.isEmpty() ? request.getRequestURI().substring(request.getContextPath().length()) : servlet;
    }
    private static void rejectRate(HttpServletResponse response, String scope, long retryMs) throws IOException {
        response.setHeader("X-RateLimit-Scope", scope);
        reject(response, 429, "chat_rate_limited", retryMs);
    }
    private static void reject(HttpServletResponse response, int status, String reason, long retryMs) throws IOException {
        response.setStatus(status); response.setContentType("application/json");
        if (retryMs > 0) response.setHeader("Retry-After", Long.toString(Math.max(1, (retryMs + 999) / 1000)));
        response.getWriter().write("{\"error\":\"" + reason + "\"}");
    }
}
