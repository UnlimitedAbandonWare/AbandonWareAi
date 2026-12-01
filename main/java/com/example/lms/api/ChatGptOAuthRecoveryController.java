package com.example.lms.api;

import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatGptOAuthRecoveryOperations;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.*;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.example.lms.web.OwnerKeyBootstrapFilter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.web.bind.annotation.*;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Duration;
import java.util.*;

/** Fixed management contract, not a shell endpoint or OAuth callback. No execution adapter is supplied by default. */
@RestController
@RequestMapping("/api/chatgpt-oauth/recovery")
public class ChatGptOAuthRecoveryController {
    private static final Set<String> LOOPBACK_ADDRESSES = Set.of("127.0.0.1", "::1", "0:0:0:0:0:0:0:1");
    private final ClientOwnerKeyResolver owner;
    private final ChatGptOAuthRecoveryOperations operations;
    private final String publicLaunchOrigin;
    @Autowired
    public ChatGptOAuthRecoveryController(ClientOwnerKeyResolver owner, ObjectProvider<ExistingLoginFlow> existingFlow,
            @Value("${chatgpt.oauth.recovery.enabled:false}") boolean recoveryEnabled,
            @Value("${chatgpt.oauth.recovery.public-launch-origin:}") String publicLaunchOrigin) {
        this(owner, new ChatGptOAuthRecoveryOperations(Clock.systemUTC(), Duration.ofMinutes(5),
                existingFlow.getIfAvailable(), recoveryEnabled ? Reason.BRIDGE_UNAVAILABLE : Reason.RECOVERY_DISABLED),
                publicLaunchOrigin);
    }
    /** Synthetic fixture seam; production injection uses the normal request-scoped owner resolver. */
    public ChatGptOAuthRecoveryController(ClientOwnerKeyResolver owner,ChatGptOAuthRecoveryOperations operations) {
        this(owner, operations, "");
    }
    public ChatGptOAuthRecoveryController(ClientOwnerKeyResolver owner, ChatGptOAuthRecoveryOperations operations,
            String publicLaunchOrigin) {
        this.owner=Objects.requireNonNull(owner);this.operations=Objects.requireNonNull(operations);
        this.publicLaunchOrigin = publicLaunchOrigin != null
                && publicLaunchOrigin.matches("https://[a-z0-9-]+(?:\\.[a-z0-9-]+)+") ? publicLaunchOrigin : "";
    }
    @GetMapping
    public ResponseEntity<Snapshot> read(HttpServletRequest request,Authentication auth) {
        return response(200,operations.read(caller(request,auth)));
    }
    @PostMapping("/start")
    public ResponseEntity<Snapshot> start(HttpServletRequest request,Authentication auth,
            @RequestBody(required=false) Map<String,Object> body) {
        Caller caller=caller(request,auth);checkMutation(request,body,caller);
        return response(202,operations.start(caller));
    }
    @GetMapping("/operations/{operationId}")
    public ResponseEntity<Snapshot> status(@PathVariable String operationId,HttpServletRequest request,Authentication auth) {
        return response(200,operations.status(caller(request,auth),operationId));
    }
    @PostMapping("/operations/{operationId}/cancel")
    public ResponseEntity<Snapshot> cancel(@PathVariable String operationId,HttpServletRequest request,Authentication auth,
            @RequestBody(required=false) Map<String,Object> body) {
        Caller caller=caller(request,auth);checkMutation(request,body,caller);
        return response(200,operations.cancel(caller,operationId));
    }
    /** Completion is an observation, never a browser assertion that a callback succeeded. */
    @GetMapping("/operations/{operationId}/completion")
    public ResponseEntity<Snapshot> completion(@PathVariable String operationId,HttpServletRequest request,Authentication auth) {
        return response(200,operations.status(caller(request,auth),operationId));
    }
    private Caller caller(HttpServletRequest request,Authentication auth) {
        if(auth==null || !auth.isAuthenticated() || auth instanceof AnonymousAuthenticationToken
                || auth.getName()==null || auth.getName().isBlank()
                || Set.of("anonymoususer","anonymous","proto-open","admin-token").contains(auth.getName().toLowerCase(Locale.ROOT)))
            throw new Rejected(401,Reason.AUTHENTICATION_REQUIRED);
        if(auth.getAuthorities()==null || auth.getAuthorities().stream().noneMatch(a->"ROLE_ADMIN".equals(a.getAuthority())))
            throw new Rejected(403,Reason.AUTHENTICATION_REQUIRED);
        if (!isSameSiteRequest(request)) throw new Rejected(403, Reason.CROSS_ORIGIN);
        // Existing resolver rejects public owner headers; require its canonical server-issued cookie shape.
        String cookie=OwnerKeyBootstrapFilter.usableOwnerKey(owner.ownerKey());
        if(cookie==null)throw new Rejected(403,Reason.OWNER_CONTEXT_UNAVAILABLE);
        HttpServletRequest transport = rawRequest(request);
        return new Caller(AttachmentOwnerIdentity.forAnonymous(cookie).hash(),
                AttachmentOwnerIdentity.forAdministrator(auth.getName()).hash(),
                isDirectServerDesktop(request, transport), isApprovedPublicIngress(request, transport));
    }
    private static HttpServletRequest rawRequest(HttpServletRequest request) {
        HttpServletRequest transport = request;
        while (transport instanceof HttpServletRequestWrapper wrapper
                && wrapper.getRequest() instanceof HttpServletRequest original) {
            transport = original;
        }
        return transport;
    }
    private boolean isApprovedPublicIngress(HttpServletRequest request, HttpServletRequest transport) {
        return !publicLaunchOrigin.isEmpty() && isSameOrigin(request, publicLaunchOrigin)
                && request.getServerName().equals(transport.getServerName())
                && transport.getHeader("Forwarded") == null && transport.getHeader("X-Forwarded-Prefix") == null
                && "https".equals(transport.getHeader("X-Forwarded-Proto")) && isLoopbackConnector(transport);
    }
    private static boolean isLoopbackConnector(HttpServletRequest transport) {
        return LOOPBACK_ADDRESSES.contains(transport.getRemoteAddr())
                && LOOPBACK_ADDRESSES.contains(transport.getLocalAddr());
    }
    private static boolean isDirectServerDesktop(HttpServletRequest request, HttpServletRequest transport) {
        for (String header : List.of("Forwarded", "X-Forwarded-For", "X-Forwarded-Host",
                "X-Forwarded-Port", "X-Forwarded-Proto", "X-Forwarded-Prefix")) {
            if (transport.getHeader(header) != null) return false;
        }
        return "http".equals(transport.getScheme())
                && Set.of("localhost", "127.0.0.1", "[::1]", "::1").contains(request.getServerName())
                && isLoopbackConnector(transport);
    }
    private static boolean isSameSiteRequest(HttpServletRequest request) {
        if("cross-site".equalsIgnoreCase(request.getHeader("Sec-Fetch-Site")))return false;
        String origin=request.getHeader("Origin");
        return origin==null || isSameOrigin(request,origin);
    }
    private static boolean isSameOrigin(HttpServletRequest request,String origin) {
        try {
            URI uri=URI.create(origin);
            int port=uri.getPort()>=0?uri.getPort():"https".equals(uri.getScheme())?443:80;
            return Objects.equals(uri.getScheme(),request.getScheme()) && Objects.equals(uri.getHost(),request.getServerName())
                    && port==request.getServerPort() && uri.getRawUserInfo()==null && uri.getRawQuery()==null
                    && uri.getRawFragment()==null && (uri.getRawPath()==null || uri.getRawPath().isEmpty());
        } catch(IllegalArgumentException invalid) { return false; }
    }
    private void checkMutation(HttpServletRequest request, Map<String,Object> body, Caller caller) {
        if(body!=null&&!body.isEmpty())throw new Rejected(400,Reason.UNSUPPORTED_INPUT);
        if (caller.publicLaunch() && !publicLaunchOrigin.equals(request.getHeader("Origin")))
            throw new Rejected(403,Reason.CROSS_ORIGIN);
        Object attribute=request.getAttribute(CsrfToken.class.getName());
        if(!(attribute instanceof CsrfToken token))throw new Rejected(403,Reason.CSRF_REQUIRED);
        String supplied=request.getHeader(token.getHeaderName());String expected=token.getToken();
        if(supplied==null || expected==null || supplied.length()>4096
                || !MessageDigest.isEqual(expected.getBytes(StandardCharsets.UTF_8),supplied.getBytes(StandardCharsets.UTF_8)))
            throw new Rejected(403,Reason.CSRF_REQUIRED);
    }
    private static ResponseEntity<Snapshot> response(int status,Snapshot body) {
        return ResponseEntity.status(status).cacheControl(CacheControl.noStore()).body(body);
    }
    @ExceptionHandler(Rejected.class)
    public ResponseEntity<Map<String,Object>> rejected(Rejected failure) {
        return ResponseEntity.status(failure.status()).cacheControl(CacheControl.noStore())
                .body(Map.of("reasonCode",failure.reasonCode(),"schemaVersion","awx.chatgpt-oauth.recovery-error.v1"));
    }
}
