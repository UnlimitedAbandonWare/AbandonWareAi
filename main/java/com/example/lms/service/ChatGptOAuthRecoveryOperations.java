package com.example.lms.service;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.*;

/** Owner-bound lifecycle only. This class neither reads credentials nor launches a process. */
public final class ChatGptOAuthRecoveryOperations {
    public record Caller(String ownerHash, String actorHash, boolean serverDesktop, boolean publicLaunch) {
        public Caller(String ownerHash, String actorHash, boolean serverDesktop) {
            this(ownerHash, actorHash, serverDesktop, false);
        }
        public Caller {
            if (ownerHash == null || !ownerHash.matches("[0-9a-f]{64}")
                    || actorHash == null || !actorHash.matches("[0-9a-f]{64}"))
                throw new Rejected(403, Reason.OWNER_CONTEXT_UNAVAILABLE);
        }
        @Override public String toString() { return "Caller[redacted]"; }
        public boolean canControlServerRunner() { return serverDesktop || publicLaunch; }
    }
    public enum Phase {
        NO_OPERATION, UNAVAILABLE, WAITING_FOR_USER, CALLBACK_RECEIVED, EXCHANGING,
        CREDENTIALS_STORED, CANCELLED, TIMED_OUT, CANCELLATION_UNKNOWN, FAILED;
        boolean terminal() {
            return this == CREDENTIALS_STORED || this == CANCELLED || this == TIMED_OUT || this == FAILED;
        }
    }
    public enum Reason {
        NONE("none"), BRIDGE_UNAVAILABLE("existing_login_bridge_unavailable"),
        RECOVERY_DISABLED("recovery_disabled"), INSTALLATION_UNVERIFIED("runner_installation_unverified"),
        PENDING_LOGIN_EXISTS("runner_pending_login_exists"), BROWSER_OPEN_FAILED("browser_open_failed"),
        LOGIN_DEPENDENCY_UNAVAILABLE("login_dependency_unavailable"), CALLBACK_PORT_UNAVAILABLE("callback_port_unavailable"),
        SERVER_DESKTOP_REQUIRED("server_desktop_required"), BUSY("operation_in_progress"),
        NOT_FOUND("operation_not_found"), OWNER_CONTEXT_UNAVAILABLE("owner_context_unavailable"),
        AUTHENTICATION_REQUIRED("caller_authentication_required"), CSRF_REQUIRED("csrf_required"),
        CROSS_ORIGIN("cross_origin"), UNSUPPORTED_INPUT("unsupported_input"),
        LOGIN_START_FAILED("login_start_failed"), LOGIN_FAILED("login_failed"),
        CANCELLED("operation_cancelled"), TIMED_OUT("operation_timed_out"),
        CANCELLATION_UNCONFIRMED("cancellation_unconfirmed"), STATUS_UNAVAILABLE("login_status_unavailable"),
        CAPACITY("operation_capacity");
        private final String code;
        Reason(String code) { this.code = code; }
        public String code() { return code; }
    }
    public static final class Rejected extends RuntimeException {
        private final int status;
        private final Reason reason;
        public Rejected(int status, Reason reason) { super(reason.code()); this.status=status; this.reason=reason; }
        public int status() { return status; }
        public String reasonCode() { return reason.code(); }
    }
    /** A verified existing CLI broker must bind the caller to its store/pending lock before enabling this SPI. */
    public interface ExistingLoginFlow {
        boolean canManage(Caller caller);
        default Reason launchReadiness(Map<String,Object> status) { return Reason.NONE; }
        /** Sanitized core metadata only. Existing/fake implementations default to UNKNOWN without I/O. */
        default Map<String,Object> connectionStatus(Caller caller) { return unknownConnectionStatus(); }
        /** Must return a handle promptly; caller supplies no shell, path, URL, scope, or OAuth material. */
        Handle start(Caller caller, String operationId) throws Exception;
    }
    public interface Handle {
        /** Read typed process/operation metadata only; no OAuth requests, refresh, or sync. */
        Progress poll() throws Exception;
        /** True only after the broker confirms its owned operation stopped; never delete credentials. */
        boolean cancel() throws Exception;
        /** Liveness proof is independent of whether a stopped child stored credentials. */
        default boolean confirmedStopped() { return false; }
    }
    public record Progress(Phase phase, Reason reason) {
        public Progress {
            if (!Set.of(Phase.WAITING_FOR_USER, Phase.CALLBACK_RECEIVED, Phase.EXCHANGING,
                    Phase.CREDENTIALS_STORED, Phase.FAILED, Phase.TIMED_OUT).contains(phase))
                throw new IllegalArgumentException("unsupported_progress");
            if (!Set.of(Reason.NONE, Reason.LOGIN_FAILED, Reason.BROWSER_OPEN_FAILED,
                    Reason.LOGIN_DEPENDENCY_UNAVAILABLE, Reason.CALLBACK_PORT_UNAVAILABLE, Reason.TIMED_OUT).contains(reason))
                throw new IllegalArgumentException("unsupported_progress_reason");
        }
    }
    public record Snapshot(String schemaVersion, String state, String phase, String reasonCode,
            String operationId, boolean canStart, boolean canCancel, String contextRevision,
            String connectionRevision, String credentialCompletion, String catalog,
            Map<String,Object> connectionStatus, String expiresAt, boolean serverDesktop, String runnerReasonCode) {}

    private static final int MAX_CONTEXTS = 128;
    private final Clock clock;
    private final Duration ttl;
    private final ExistingLoginFlow flow;
    private final Reason unavailableReason;
    private final LinkedHashMap<String, Scope> scopes = new LinkedHashMap<>();
    private Operation active;
    private static final class Scope {
        final String contextRevision = UUID.randomUUID().toString();
        String connectionRevision = UUID.randomUUID().toString();
        Operation operation;
    }
    private static final class Operation {
        final String id, scopeKey;
        final Instant expiresAt;
        final Handle handle;
        Phase phase=Phase.WAITING_FOR_USER;
        Reason reason=Reason.NONE;
        Operation(String id, String scopeKey, Instant expiresAt, Handle handle) {
            this.id=id;this.scopeKey=scopeKey;this.expiresAt=expiresAt;this.handle=handle;
        }
    }
    public ChatGptOAuthRecoveryOperations(Clock clock, Duration ttl, ExistingLoginFlow flow) {
        this(clock, ttl, flow, Reason.BRIDGE_UNAVAILABLE);
    }
    public ChatGptOAuthRecoveryOperations(Clock clock, Duration ttl, ExistingLoginFlow flow, Reason unavailableReason) {
        this.clock=Objects.requireNonNull(clock);
        this.unavailableReason = Objects.requireNonNull(unavailableReason);
        if (ttl == null || ttl.isNegative() || ttl.isZero() || ttl.compareTo(Duration.ofMinutes(10))>0)
            throw new IllegalArgumentException("invalid_operation_ttl");
        this.ttl=ttl;this.flow=flow;
    }
    public synchronized Snapshot read(Caller caller) {
        requireAuthority(caller);
        Scope scope=scope(caller);
        if (scope.operation != null) poll(scope);
        return snapshot(caller,scope);
    }
    public synchronized Snapshot start(Caller caller) {
        requireAuthority(caller);
        if (flow == null) throw new Rejected(503, unavailableReason);
        if (!caller.canControlServerRunner()) throw new Rejected(409,Reason.SERVER_DESKTOP_REQUIRED);
        if (active != null && (active.phase == Phase.CANCELLATION_UNKNOWN
                || !clock.instant().isBefore(active.expiresAt)))
            poll(scopes.get(active.scopeKey));
        Scope scope=scope(caller);String key=key(caller);
        if (active != null) {
            if (!active.scopeKey.equals(key)) throw new Rejected(409,Reason.BUSY);
            return snapshot(caller,scope); // duplicate click cannot start or re-poll a helper
        }
        Reason readiness = runnerReadiness(connectionStatus(caller));
        if (readiness != Reason.NONE) throw new Rejected(503, readiness);
        String id=UUID.randomUUID().toString();
        final Handle handle;
        try { handle=Objects.requireNonNull(flow.start(caller,id)); }
        catch (Exception failed) { throw new Rejected(503,Reason.LOGIN_START_FAILED); }
        scope.operation=new Operation(id,key,clock.instant().plus(ttl),handle);
        active=scope.operation;
        return snapshot(caller,scope);
    }
    public synchronized Snapshot status(Caller caller,String operationId) {
        Scope scope=owned(caller,operationId);poll(scope);return snapshot(caller,scope);
    }
    public synchronized Snapshot cancel(Caller caller,String operationId) {
        Scope scope=owned(caller,operationId);Operation op=scope.operation;
        if (!caller.canControlServerRunner()) throw new Rejected(409, Reason.SERVER_DESKTOP_REQUIRED);
        poll(scope);
        if (!op.phase.terminal() && op.phase != Phase.CANCELLATION_UNKNOWN) stop(op,Phase.CANCELLED);
        return snapshot(caller,scope);
    }
    private void requireAuthority(Caller caller) {
        Objects.requireNonNull(caller);
        if (flow != null) {
            final boolean allowed;
            try { allowed=flow.canManage(caller); }
            catch (RuntimeException unavailable) { throw new Rejected(503,Reason.BRIDGE_UNAVAILABLE); }
            if (!allowed) throw new Rejected(404,Reason.NOT_FOUND);
        }
    }
    private String key(Caller c) { return c.ownerHash()+":"+c.actorHash(); }
    private Scope scope(Caller caller) {
        String key=key(caller);Scope current=scopes.get(key);if(current!=null)return current;
        if(scopes.size()>=MAX_CONTEXTS) {
            var removable=scopes.entrySet().stream().filter(e->e.getValue().operation==null
                    || e.getValue().operation != active && e.getValue().operation.phase.terminal())
                    .map(Map.Entry::getKey).findFirst();
            if(removable.isEmpty())throw new Rejected(503,Reason.CAPACITY);
            scopes.remove(removable.get());
        }
        Scope created=new Scope();scopes.put(key,created);return created;
    }
    private Scope owned(Caller caller,String operationId) {
        requireAuthority(caller);
        Scope scope=scopes.get(key(caller));
        if(scope==null || scope.operation==null || !scope.operation.id.equals(operationId))
            throw new Rejected(404,Reason.NOT_FOUND);
        return scope;
    }
    private void poll(Scope scope) {
        Operation op=scope.operation;
        if (op.phase.terminal()) return;
        if (op.phase == Phase.CANCELLATION_UNKNOWN) {
            releaseStopped(op);
            return;
        }
        final Progress progress;
        try { progress=Objects.requireNonNull(op.handle.poll()); }
        catch(Exception unavailable) {
            op.phase=Phase.CANCELLATION_UNKNOWN;op.reason=Reason.STATUS_UNAVAILABLE;
            releaseStopped(op);
            return;
        }
        op.phase=progress.phase();op.reason=progress.reason();
        if(op.phase==Phase.FAILED && op.reason==Reason.NONE)op.reason=Reason.LOGIN_FAILED;
        if(op.phase==Phase.CREDENTIALS_STORED)scope.connectionRevision=UUID.randomUUID().toString();
        if (op.phase.terminal() && active == op) active = null;
        else if (!clock.instant().isBefore(op.expiresAt)) stop(op, Phase.TIMED_OUT);
    }
    private void stop(Operation op,Phase stoppedPhase) {
        boolean confirmed;
        try { confirmed=op.handle.cancel(); } catch(Exception unavailable) { confirmed=false; }
        if(confirmed) {
            op.phase=stoppedPhase;op.reason=stoppedPhase==Phase.TIMED_OUT?Reason.TIMED_OUT:Reason.CANCELLED;
            if(active==op)active=null;
        } else {
            op.phase=Phase.CANCELLATION_UNKNOWN;op.reason=Reason.CANCELLATION_UNCONFIRMED;
            releaseStopped(op);
        }
    }
    private void releaseStopped(Operation op) {
        if (active == op && op.handle.confirmedStopped()) active = null;
    }
    private Snapshot snapshot(Caller caller,Scope scope) {
        Operation op=scope.operation;
        Map<String,Object> status = connectionStatus(caller);
        Reason runner = runnerReadiness(status);
        Phase phase = op != null ? op.phase : runner != Reason.NONE && runner != Reason.BUSY
                ? Phase.UNAVAILABLE : Phase.NO_OPERATION;
        Reason reason = op != null ? op.reason : runner != Reason.NONE ? runner
                : caller.canControlServerRunner() ? Reason.NONE : Reason.SERVER_DESKTOP_REQUIRED;
        String state=switch(phase) {
            case WAITING_FOR_USER,CALLBACK_RECEIVED,EXCHANGING->"pending";
            case CREDENTIALS_STORED->"connected";
            case CANCELLED->"cancelled";
            case FAILED,TIMED_OUT->"failed";
            case UNAVAILABLE->"unavailable";
            default->"unknown";
        };
        return new Snapshot("awx.chatgpt-oauth.recovery-operation.v1",state,phase.name(),reason.code(),
                op==null?null:op.id,runner==Reason.NONE&&caller.canControlServerRunner(),
                caller.canControlServerRunner()&&op!=null&&!op.phase.terminal()&&op.phase!=Phase.CANCELLATION_UNKNOWN,
                scope.contextRevision,scope.connectionRevision,
                phase==Phase.CREDENTIALS_STORED?"stored":"unobserved","unknown",status,
                op==null?null:op.expiresAt.toString(), caller.serverDesktop(), runner.code());
    }
    private Reason runnerReadiness(Map<String,Object> status) {
        if (flow == null) return unavailableReason;
        if (active != null) return Reason.BUSY;
        try { return Objects.requireNonNull(flow.launchReadiness(status)); }
        catch (RuntimeException unavailable) { return Reason.INSTALLATION_UNVERIFIED; }
    }
    private Map<String,Object> connectionStatus(Caller caller) {
        if(flow==null)return unknownConnectionStatus();
        try{
            return ChatGptOAuthConnectionStatus.sanitize(flow.connectionStatus(caller));
        }
        catch(RuntimeException unavailable){return unknownConnectionStatus();}
    }
    private static Map<String,Object> unknownConnectionStatus() {
        Map<String,Object> result=new LinkedHashMap<>();
        result.put("schemaVersion","awx.chatgpt-oauth.connection-status.v1");
        for(String key:List.of("credentialState","accessState","directScopeState","ownerState","catalogState",
                "requestedModelState","lastProviderOutcome","readiness"))result.put(key,"unknown");
        result.put("catalogCount",null);result.put("reasonCodes",List.of());
        result.put("generationState","unverified");result.put("proofKind","metadata_only");
        result.put("recoveryAdvice",Map.of("action","check_status","reasonCode","status_unobserved","automatic",false));
        return Collections.unmodifiableMap(result);
    }
}
