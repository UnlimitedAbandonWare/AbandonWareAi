package com.example.lms.api;

import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatGptOAuthRecoveryOperations;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.*;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.example.lms.web.OwnerKeyBootstrapFilter;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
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
    private final ClientOwnerKeyResolver owner;
    private final ChatGptOAuthRecoveryOperations operations;
    @Autowired
    public ChatGptOAuthRecoveryController(ClientOwnerKeyResolver owner,ObjectProvider<ExistingLoginFlow> existingFlow) {
        this(owner,new ChatGptOAuthRecoveryOperations(Clock.systemUTC(),Duration.ofMinutes(5),existingFlow.getIfAvailable()));
    }
    /** Synthetic fixture seam; production injection uses the normal request-scoped owner resolver. */
    public ChatGptOAuthRecoveryController(ClientOwnerKeyResolver owner,ChatGptOAuthRecoveryOperations operations) {
        this.owner=Objects.requireNonNull(owner);this.operations=Objects.requireNonNull(operations);
    }
    @GetMapping
    public ResponseEntity<Snapshot> read(HttpServletRequest request,Authentication auth) {
        return response(200,operations.read(caller(request,auth)));
    }
    @PostMapping("/start")
    public ResponseEntity<Snapshot> start(HttpServletRequest request,Authentication auth,
            @RequestBody(required=false) Map<String,Object> body) {
        Caller caller=caller(request,auth);checkMutation(request,body);
        return response(202,operations.start(caller));
    }
    @GetMapping("/operations/{operationId}")
    public ResponseEntity<Snapshot> status(@PathVariable String operationId,HttpServletRequest request,Authentication auth) {
        return response(200,operations.status(caller(request,auth),operationId));
    }
    @PostMapping("/operations/{operationId}/cancel")
    public ResponseEntity<Snapshot> cancel(@PathVariable String operationId,HttpServletRequest request,Authentication auth,
            @RequestBody(required=false) Map<String,Object> body) {
        Caller caller=caller(request,auth);checkMutation(request,body);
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
                || Set.of("anonymoususer","anonymous").contains(auth.getName().toLowerCase(Locale.ROOT)))
            throw new Rejected(401,Reason.AUTHENTICATION_REQUIRED);
        // Existing resolver rejects public owner headers; require its canonical server-issued cookie shape.
        String cookie=OwnerKeyBootstrapFilter.usableOwnerKey(owner.ownerKey());
        if(cookie==null)throw new Rejected(403,Reason.OWNER_CONTEXT_UNAVAILABLE);
        return new Caller(AttachmentOwnerIdentity.forAnonymous(cookie).hash(),
                AttachmentOwnerIdentity.forAdministrator(auth.getName()).hash(),isServerDesktop(request));
    }
    private static boolean isServerDesktop(HttpServletRequest request) {
        if(request.getHeader("Forwarded")!=null || request.getHeader("X-Forwarded-Host")!=null
                || request.getHeader("X-Forwarded-For")!=null)return false;
        String remote=request.getRemoteAddr();String host=request.getServerName();
        return Set.of("127.0.0.1","::1","0:0:0:0:0:0:0:1").contains(remote==null?"":remote)
                && Set.of("127.0.0.1","localhost","::1","[::1]","0:0:0:0:0:0:0:1")
                        .contains(host==null?"":host.toLowerCase(Locale.ROOT));
    }
    private static void checkMutation(HttpServletRequest request,Map<String,Object> body) {
        if(body!=null&&!body.isEmpty())throw new Rejected(400,Reason.UNSUPPORTED_INPUT);
        if("cross-site".equalsIgnoreCase(request.getHeader("Sec-Fetch-Site")))throw new Rejected(403,Reason.CROSS_ORIGIN);
        String origin=request.getHeader("Origin");
        if(origin!=null) {
            try {
                URI uri=URI.create(origin);
                int port=uri.getPort()>=0?uri.getPort():"https".equals(uri.getScheme())?443:80;
                if(!Objects.equals(uri.getScheme(),request.getScheme()) || !Objects.equals(uri.getHost(),request.getServerName())
                        || port!=request.getServerPort() || uri.getRawUserInfo()!=null || uri.getRawQuery()!=null
                        || uri.getRawFragment()!=null || uri.getRawPath()!=null&&!uri.getRawPath().isEmpty())
                    throw new Rejected(403,Reason.CROSS_ORIGIN);
            } catch(IllegalArgumentException invalid) { throw new Rejected(403,Reason.CROSS_ORIGIN); }
        }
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
