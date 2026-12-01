package com.example.lms.api.even;

import com.example.lms.g2.agent.G2AnswerLengthSettings;
import com.fasterxml.jackson.core.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import java.util.function.LongSupplier;
import java.util.function.Supplier;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.*;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.context.SecurityContext;
import org.springframework.security.core.userdetails.UserDetails;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.web.bind.annotation.*;

/** Browser-bound issuer; owner-session issuance requires an existing form-login admin session. */
@RestController
@RequestMapping(G2LocalOwnerTokenController.ROOT)
public final class G2LocalOwnerTokenController {
    public static final String ROOT="/api/public/g2/owner-token", SCHEMA="g2-owner-token/v1";
    public static final String ISSUER_COOKIE="__Secure-G2-ISSUER";
    private static final long FALLBACK_TOKEN_TTL_SECONDS=604800,CHALLENGE_LIVE_NANOS=180_000_000_000L;
    private static final long ISSUER_SESSION_MAX_AGE_SECONDS=31_536_000L; // Browser-authority bound only; the credential's own lifetime is reported unclamped.
    private static final String SESSION=G2LocalOwnerTokenController.class.getName()+".browser";
    private static final int BODY_LIMIT=4096;
    private static final long WINDOW=60_000_000_000L;
    private static final JsonFactory JSON=JsonFactory.builder().enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
        .streamReadConstraints(StreamReadConstraints.builder().maxNestingDepth(2).maxStringLength(BODY_LIMIT).maxNumberLength(32).build()).build();

    /** Trusted server integration only. Implementations must not trust arbitrary forwarded headers/loopback. */
    public interface TrustedTransport { boolean trustedHttps(HttpServletRequest request); }
    public record Options(boolean enabled,String serviceOrigin,int metadataCapacity,int readsPerMinute,int approvalsPerMinute) {
        public Options {
            URI u=URI.create(Objects.requireNonNull(serviceOrigin));
            if(!"https".equals(u.getScheme())||u.getHost()==null||u.getRawUserInfo()!=null||u.getRawQuery()!=null||u.getRawFragment()!=null
                ||(u.getRawPath()!=null&&!u.getRawPath().isEmpty())||u.getPort()==0||u.getPort() < -1||u.getPort()>65535
                ||metadataCapacity<1||metadataCapacity>256||readsPerMinute<1||readsPerMinute>1000||approvalsPerMinute<1||approvalsPerMinute>1000)
                throw new IllegalArgumentException("Invalid fixed owner-token options");
        }
    }
    private static final class BrowserState {
        String binding,challengeId,credentialId,owner;
        long bindingCreatedNanos;
        @Override public String toString(){return "BrowserState[redacted]";}
    }
    /** Only public/encrypted metadata. No raw proof, owner or binding is retained in this index. */
    private static final class PublicChallenge {
        final G2LocalOwnerTokenState.Challenge challenge;
        final long createdNanos;
        String terminal;
        PublicChallenge(G2LocalOwnerTokenState.Challenge c,long n){challenge=c;createdNanos=n;}
        @Override public String toString(){return "PublicChallenge[redacted]";}
    }
    private static final class HttpFailure extends RuntimeException {
        final String code;final int status;final long retry;
        HttpFailure(String c,int s,long r){super(c);code=c;status=s;retry=r;}
    }
    private final G2LocalOwnerTokenState state;
    private final Options options;
    private final TrustedTransport transport;
    private final Supplier<String> ownerFactory,bindingFactory;
    private final LongSupplier nanoTime;
    @Autowired(required = false)
    private G2AnswerLengthSettings answerLengthSettings;
    private final Object indexLock=new Object();
    private final Map<String,PublicChallenge> byCode=new HashMap<>(),byId=new HashMap<>();
    private final Deque<Long> reads=new ArrayDeque<>(),approvals=new ArrayDeque<>(),starts=new ArrayDeque<>();
    /** Shared by all browser sessions on this issuer, in addition to State.begin() limits. */
    private final Deque<Long> ownerSessionIssues=new ArrayDeque<>();
    private long lastNanos;
    private int reservations;
    private boolean clockFault;
    public G2LocalOwnerTokenController(G2LocalOwnerTokenState state,Options options,TrustedTransport transport,
            Supplier<String> ownerFactory,Supplier<String> bindingFactory,LongSupplier nanoTime){
        this.state=Objects.requireNonNull(state);this.options=Objects.requireNonNull(options);this.transport=Objects.requireNonNull(transport);
        this.ownerFactory=Objects.requireNonNull(ownerFactory);this.bindingFactory=Objects.requireNonNull(bindingFactory);this.nanoTime=Objects.requireNonNull(nanoTime);lastNanos=nanoTime.getAsLong();
    }

    /** Direct-call compatibility; the mapped servlet route supplies the response for cookie recovery. */
    public ResponseEntity<Map<String,Object>> status(HttpServletRequest request){return status(request,null);}
    @GetMapping("/status") public ResponseEntity<Map<String,Object>> status(HttpServletRequest request,HttpServletResponse response){return handle(()->{
        ingress(request,false);admit(reads,options.readsPerMinute());
        Map<String,Object> out=base();out.put("issuanceEnabled",options.enabled());out.put("challenge",null);out.put("credential",null);out.put("csrf",csrf(request));
        boolean ownerSession=hasOwnerSession(request);
        out.put("ownerGate","admin-session");out.put("ownerSession",ownerSession);
        HttpSession session=request.getSession(false);
        if(options.enabled()){
            var active=ownerSession ? state.activeCredentialStatus(trusted(ownerFactory.get())) : null;
            if(active!=null)out.put("credential",credentialStatus(active));
            if(session==null){if(hasIssuerCookie(request))clearIssuerCookie(request,response);}
            else synchronized(session){BrowserState b=browser(session,false);
                if(b!=null){
                    try{requireIssuerCookie(request,b);}catch(HttpFailure invalid){
                        if(!Set.of("BINDING_REQUIRED","BINDING_MISMATCH","BINDING_EXPIRED").contains(invalid.code))throw invalid;
                        // fail-soft: stale browser authority returns only public status so issuance can recover.
                        clearIssuerCookie(request,response);return ok(out);
                    }
                    if(b.challengeId!=null)out.put("challenge",challengeStatus(state.challengeStatus(b.challengeId,b.binding)));
                    if(b.credentialId!=null&&active==null)out.put("credential",credentialStatus(state.credentialStatus(b.credentialId,b.owner)));}
                else if(hasIssuerCookie(request))clearIssuerCookie(request,response);
            }
        }
        return ok(out);
    });}
    @PostMapping("/challenges") public ResponseEntity<Map<String,Object>> start(HttpServletRequest request,HttpServletResponse response){return handle(()->{
        ingress(request,true);enabled();body(request,Set.of());csrf(request);admit(starts,10);reserve();
        try {
            HttpSession session=request.getSession(true);
            synchronized(session){
                BrowserState previous=browser(session,false);
                request.changeSessionId(); // Rotate before creating or associating fresh issuance authority.
                String rawCookie=bindingFactory.get(),binding;
                try{binding=cookieBinding(rawCookie);}catch(HttpFailure malformed){throw failure("FACTORY_FAILED",503);}
                String owner=trusted(ownerFactory.get());
                if(previous!=null&&previous.challengeId!=null){state.cancel(previous.challengeId,previous.binding);terminal(previous.challengeId,"CANCELLED");}
                BrowserState next=new BrowserState();next.binding=binding;next.owner=owner;
                synchronized(indexLock){next.bindingCreatedNanos=tick();}
                if(previous!=null)next.credentialId=previous.credentialId;
                session.setAttribute(SESSION,next);
                issuerCookie(request,response,rawCookie);
                G2LocalOwnerTokenState.Challenge challenge=state.begin(binding,owner);
                if(!challenge.pairingCode().matches("[A-Z0-9]{8,32}")||!safeId(challenge.id())){
                    state.cancel(challenge.id(),binding);throw failure("FACTORY_FAILED",503);
                }
                synchronized(indexLock){
                    if(byCode.containsKey(challenge.pairingCode())||byId.containsKey(challenge.id())){state.cancel(challenge.id(),binding);throw failure("FACTORY_FAILED",503);}
                    PublicChallenge publicInfo=new PublicChallenge(challenge,tick());byCode.put(challenge.pairingCode(),publicInfo);byId.put(challenge.id(),publicInfo);
                }
                next.challengeId=challenge.id();Map<String,Object> out=base();out.put("challengeId",challenge.id());out.put("pairingCode",challenge.pairingCode());out.put("expiresAtEpochMs",challenge.expiresAt().toEpochMilli());return ok(out);
            }
        } finally {synchronized(indexLock){reservations--;}}
    });}
    @GetMapping("/challenges/by-code/{code}") public ResponseEntity<Map<String,Object>> lookup(@PathVariable("code") String code,HttpServletRequest request){return handle(()->{
        ingress(request,false);enabled();admit(reads,options.readsPerMinute());
        if(code==null||!code.matches("[A-Z0-9]{8,32}"))throw failure("INVALID_INPUT",400);
        PublicChallenge p;
        synchronized(indexLock){p=byCode.get(code);if(p==null)throw failure("NOT_FOUND",404);live(p);}
        Map<String,Object> out=base();out.put("challengeId",p.challenge.id());out.put("pairingCode",p.challenge.pairingCode());out.put("ciphertextBase64",Base64.getEncoder().encodeToString(p.challenge.ciphertext()));out.put("expiresAtEpochMs",p.challenge.expiresAt().toEpochMilli());out.put("csrf",csrf(request));return ok(out);
    });}
    @PostMapping("/approvals") public ResponseEntity<Map<String,Object>> approve(HttpServletRequest request){return handle(()->{
        ingress(request,false);enabled();admit(approvals,options.approvalsPerMinute());Map<String,String> data=body(request,Set.of("challengeId","proofBase64"));csrf(request);
        String id=data.get("challengeId"),encoded=data.get("proofBase64");if(!safeId(id)||encoded==null||!encoded.matches("[A-Za-z0-9+/]{43}="))throw failure("INVALID_INPUT",400);
        byte[] proof;
        try{proof=Base64.getDecoder().decode(encoded);}catch(IllegalArgumentException ignored){throw failure("INVALID_INPUT",400);}
        try {
            if(proof.length!=32||!Base64.getEncoder().encodeToString(proof).equals(encoded))throw failure("INVALID_INPUT",400);
            synchronized(indexLock){PublicChallenge p=byId.get(id);if(p==null)throw failure("NOT_FOUND",404);live(p);}
            return ok(challengeStatus(state.approve(id,G2LocalOwnerTokenState.SCOPE,proof)));
        }finally{Arrays.fill(proof,(byte)0);}
    });}
    @PostMapping("/issue") public ResponseEntity<Map<String,Object>> issue(HttpServletRequest request){return handle(()->{
        ingress(request,true);enabled();body(request,Set.of());csrf(request);HttpSession session=boundSession(request);
        synchronized(session){BrowserState b=bound(session);requireIssuerCookie(request,b);G2LocalOwnerTokenState.Issued issued=state.issue(b.challengeId,b.binding);
            b.credentialId=issued.credentialId();terminal(b.challengeId,"CONSUMED");Map<String,Object> out=base();
            // Explicit allowlist, never serialize Issued/Verified (they include owner/binding).
            out.put("credentialId",issued.credentialId());out.put("token",issued.token());out.put("expiresAtEpochMs",issued.expiresAt().toEpochMilli());return ok(out);}
    });}
    /** Issues once from a real saved admin login, without a client-side DPAPI proof step. */
    @PostMapping("/owner-session/issue")
    public ResponseEntity<Map<String,Object>> issueOwnerSession(HttpServletRequest request,HttpServletResponse response){return handle(()->{
        ingress(request,true);enabled();
        if(!hasOwnerSession(request))throw failure("OWNER_LOGIN_REQUIRED",403);
        body(request,Set.of());requireCsrfHeader(request);admit(ownerSessionIssues,5);
        boolean replaceExisting="replace".equals(request.getHeader("X-Awx-G2-Enrollment"));
        HttpSession session=request.getSession(false);
        synchronized(session){
            BrowserState previous=browser(session,false);
            request.changeSessionId();
            String rawCookie=bindingFactory.get(),binding;
            try{binding=cookieBinding(rawCookie);}catch(HttpFailure malformed){throw failure("FACTORY_FAILED",503);}
            BrowserState next=new BrowserState();next.binding=binding;next.owner=trusted(ownerFactory.get());
            synchronized(indexLock){next.bindingCreatedNanos=tick();}
            if(previous!=null&&previous.challengeId!=null){state.cancel(previous.challengeId,previous.binding);terminal(previous.challengeId,"CANCELLED");}
            if(previous!=null)next.credentialId=previous.credentialId;
            G2LocalOwnerTokenState.Challenge challenge=state.begin(binding,next.owner);next.challengeId=challenge.id();
            state.approveOwnerSession(challenge.id(),binding,G2LocalOwnerTokenState.SCOPE);
            G2LocalOwnerTokenState.Issued issued=state.issue(challenge.id(),binding,replaceExisting);next.credentialId=issued.credentialId();
            session.setAttribute(SESSION,next);issuerCookie(request,response,rawCookie);
            Map<String,Object> out=base();out.put("credentialId",issued.credentialId());out.put("token",issued.token());
            out.put("expiresAtEpochMs",issued.expiresAt().toEpochMilli());return ok(out);
        }
    });}
    @PostMapping("/revoke") public ResponseEntity<Map<String,Object>> revoke(HttpServletRequest request){return handle(()->{
        ingress(request,true);enabled();body(request,Set.of());csrf(request);HttpSession session=boundSession(request);
        synchronized(session){BrowserState b=browser(session,false);if(b==null)throw failure("BINDING_REQUIRED",403);requireIssuerCookie(request,b);if(b.credentialId==null)throw failure("BINDING_REQUIRED",403);return ok(credentialStatus(state.revokeOwned(b.credentialId,b.owner)));}
    });}

    @GetMapping("/answer-length")
    public ResponseEntity<Map<String,Object>> answerLength(HttpServletRequest request) {
        return handle(() -> {
            requireAnswerLengthOwner(request, false);
            return ok(Map.of("maxChars", answerLengthSettings.current(),
                    "minChars", G2AnswerLengthSettings.MIN_CHARS,
                    "maxAllowedChars", G2AnswerLengthSettings.MAX_CHARS, "csrf", csrf(request)));
        });
    }

    @PostMapping("/answer-length")
    public ResponseEntity<Map<String,Object>> saveAnswerLength(HttpServletRequest request) {
        return handle(() -> {
            requireAnswerLengthOwner(request, true);
            requireCsrfHeader(request);
            int value = G2AnswerLengthSettings.parse(body(request, Set.of("maxChars")).get("maxChars"));
            if (value == 0) throw failure("INVALID_INPUT", 400);
            answerLengthSettings.save(value);
            return ok(Map.of("maxChars", answerLengthSettings.current()));
        });
    }

    private void requireAnswerLengthOwner(HttpServletRequest request, boolean write) {
        ingress(request, write);
        if (!hasOwnerSession(request)) throw failure("OWNER_LOGIN_REQUIRED", 403);
        if (answerLengthSettings == null) throw failure("DISABLED", 503);
    }

    private void ingress(HttpServletRequest r,boolean requireOrigin){
        if(!transport.trustedHttps(r))throw failure("TRANSPORT_DENIED",403);
        if(r.getQueryString()!=null)throw failure("INVALID_INPUT",400);
        Enumeration<String> origins=r.getHeaders("Origin");
        if(origins==null||!origins.hasMoreElements()){if(requireOrigin)throw failure("ORIGIN_DENIED",403);return;}
        String origin=origins.nextElement();if(origins.hasMoreElements()||!options.serviceOrigin().equals(origin))throw failure("ORIGIN_DENIED",403);
    }
    private void enabled(){if(!options.enabled())throw failure("DISABLED",503);}
    /** PROTO_OPEN stamps request auth; only the saved, typed login context is issuance authority. */
    private static boolean hasOwnerSession(HttpServletRequest request){
        HttpSession session=request.getSession(false);if(session==null)return false;
        Object saved=session.getAttribute(HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY);
        if(!(saved instanceof SecurityContext context))return false;
        var auth=context.getAuthentication();
        // Never fall back to ambient request ROLE_ADMIN (including servlet isUserInRole).
        return auth!=null&&auth.isAuthenticated()&&!(auth instanceof AnonymousAuthenticationToken)
                &&auth.getPrincipal() instanceof UserDetails&&!"proto-open".equals(auth.getName())&&!"admin-token".equals(auth.getName())
                &&auth.getAuthorities().stream().anyMatch(a->"ROLE_ADMIN".equals(a.getAuthority()));
    }
    /** Spring also checks this header; keep the route fail-closed in standalone adapters. */
    private static void requireCsrfHeader(HttpServletRequest request){
        Map<String,Object> expected=csrf(request);Enumeration<String> headers=request.getHeaders((String)expected.get("headerName"));
        if(headers==null||!headers.hasMoreElements())throw failure("CSRF_DENIED",403);
        String actual=headers.nextElement();
        if(headers.hasMoreElements()||!MessageDigest.isEqual(((String)expected.get("value")).getBytes(StandardCharsets.UTF_8),actual.getBytes(StandardCharsets.UTF_8)))throw failure("CSRF_DENIED",403);
    }
    private void reserve(){synchronized(indexLock){long now=tick();pruneDead(now);if(byId.size()+reservations>=options.metadataCapacity())throw failure("CAPACITY",503);reservations++;}}
    /** Drops terminal/expired index entries so challenge capacity recovers; live() entries are never touched. */
    private void pruneDead(long now){byId.values().removeIf(p->{if(p.terminal!=null||now-p.createdNanos>=CHALLENGE_LIVE_NANOS){byCode.remove(p.challenge.pairingCode(),p);return true;}return false;});}
    private void terminal(String id,String value){synchronized(indexLock){PublicChallenge p=byId.get(id);if(p!=null)p.terminal=value;}}
    private void live(PublicChallenge p){if(p.terminal!=null)throw failure(p.terminal,409);if(tick()-p.createdNanos>=CHALLENGE_LIVE_NANOS)throw failure("EXPIRED",410);}
    private long tick(){long now=nanoTime.getAsLong();if(clockFault||now<lastNanos){clockFault=true;throw failure("CLOCK_FAULT",503);}lastNanos=now;return now;}
    private void admit(Deque<Long> bucket,int max){synchronized(indexLock){long n=tick();while(!bucket.isEmpty()&&n-bucket.peekFirst()>=WINDOW)bucket.removeFirst();if(bucket.size()>=max)throw new HttpFailure("RATE_LIMITED",429,Math.max(1,(WINDOW-(n-bucket.peekFirst())+999_999_999L)/1_000_000_000L));bucket.addLast(n);}}
    private static HttpSession boundSession(HttpServletRequest r){HttpSession s=r.getSession(false);if(s==null)throw failure("BINDING_REQUIRED",403);return s;}
    private static BrowserState browser(HttpSession s,boolean required){Object value=s.getAttribute(SESSION);if(value instanceof BrowserState b)return b;if(required)throw failure("BINDING_REQUIRED",403);return null;}
    private static BrowserState bound(HttpSession s){BrowserState b=browser(s,true);if(b.challengeId==null||b.binding==null)throw failure("BINDING_REQUIRED",403);return b;}
    private static boolean safeId(String id){return id!=null&&id.matches("[A-Za-z0-9_-]{1,128}");}
    private static String trusted(String value){if(value==null||value.isBlank()||value.length()>256||value.chars().anyMatch(Character::isISOControl))throw failure("FACTORY_FAILED",503);return value;}
    private static Map<String,Object> csrf(HttpServletRequest r){Object value=r.getAttribute(CsrfToken.class.getName());if(!(value instanceof CsrfToken token)||token.getToken()==null||token.getToken().isBlank())throw failure("CSRF_UNAVAILABLE",503);Map<String,Object> out=new RedactedResponseMap();out.putAll(Map.of("headerName",token.getHeaderName(),"value",token.getToken()));return Collections.unmodifiableMap(out);}
    private static Map<String,String> body(HttpServletRequest r,Set<String> fields){
        String encoding=r.getHeader("Content-Encoding");if(encoding!=null&&!"identity".equalsIgnoreCase(encoding))throw failure("UNSUPPORTED_CONTENT_TYPE",415);
        try{MediaType type=MediaType.parseMediaType(Objects.toString(r.getContentType(),""));if(!MediaType.APPLICATION_JSON.isCompatibleWith(type)||!"application".equals(type.getType())||!"json".equals(type.getSubtype())||(type.getCharset()!=null&&!java.nio.charset.StandardCharsets.UTF_8.equals(type.getCharset())))throw failure("UNSUPPORTED_CONTENT_TYPE",415);}catch(IllegalArgumentException ex){throw failure("UNSUPPORTED_CONTENT_TYPE",415);}
        if(r.getContentLengthLong()>BODY_LIMIT)throw failure("BODY_TOO_LARGE",413);
        byte[] bytes;
        try{bytes=r.getInputStream().readNBytes(BODY_LIMIT+1);}catch(IOException ex){throw failure("INVALID_INPUT",400);}
        try {
            if(bytes.length>BODY_LIMIT)throw failure("BODY_TOO_LARGE",413);
            Map<String,String> result=new HashMap<>();
            try(JsonParser parser=JSON.createParser(bytes)){
                if(parser.nextToken()!=JsonToken.START_OBJECT)throw failure("INVALID_INPUT",400);
                while(parser.nextToken()!=JsonToken.END_OBJECT){
                    if(parser.currentToken()!=JsonToken.FIELD_NAME)throw failure("INVALID_INPUT",400);
                    String key=parser.currentName();if(!fields.contains(key)||result.containsKey(key))throw failure("INVALID_INPUT",400);
                    if(parser.nextToken()!=JsonToken.VALUE_STRING)throw failure("INVALID_INPUT",400);result.put(key,parser.getText());
                }
                if(parser.nextToken()!=null||!result.keySet().equals(fields))throw failure("INVALID_INPUT",400);
            }catch(IOException ignored){throw failure("INVALID_INPUT",400);}
            return result;
        } finally {Arrays.fill(bytes,(byte)0);}
    }
    /** Separate route-only capability, never changes servlet/login/OAuth session cookie policy. */
    private void issuerCookie(HttpServletRequest r,HttpServletResponse response,String rawBinding){
        response.addHeader(HttpHeaders.SET_COOKIE,ResponseCookie.from(ISSUER_COOKIE,rawBinding)
                .path(r.getContextPath()+ROOT).secure(true).httpOnly(true).sameSite("Strict").maxAge(cookieMaxAgeSeconds()).build().toString());
    }
    /** Expire only the route-scoped capability, preserving the saved login session. */
    private static void clearIssuerCookie(HttpServletRequest r,HttpServletResponse response){
        if(response!=null)response.addHeader(HttpHeaders.SET_COOKIE,ResponseCookie.from(ISSUER_COOKIE,"")
                .path(r.getContextPath()+ROOT).secure(true).httpOnly(true).sameSite("Strict").maxAge(0).build().toString());
    }
    private static boolean hasIssuerCookie(HttpServletRequest r){
        Cookie[] cookies=r.getCookies();if(cookies!=null)for(Cookie c:cookies)if(ISSUER_COOKIE.equals(c.getName()))return true;return false;
    }
    private void requireIssuerCookie(HttpServletRequest r,BrowserState b){
        Cookie[] cookies=r.getCookies();String raw=null;int count=0;
        if(cookies!=null)for(Cookie c:cookies)if(ISSUER_COOKIE.equals(c.getName())){raw=c.getValue();count++;}
        if(count!=1)throw failure("BINDING_MISMATCH",403);
        String actual=cookieBinding(raw);
        if(!MessageDigest.isEqual(actual.getBytes(StandardCharsets.US_ASCII),b.binding.getBytes(StandardCharsets.US_ASCII)))throw failure("BINDING_MISMATCH",403);
        synchronized(indexLock){if(tick()-b.bindingCreatedNanos>=cookieMaxAgeSeconds()*1_000_000_000L)throw failure("BINDING_EXPIRED",403);}
    }
    /** Only this digest is retained in HttpSession/TokenState; raw32 bytes live in the scoped cookie. */
    private static String cookieBinding(String raw){
        if(raw==null||!raw.matches("[A-Za-z0-9_-]{43}"))throw failure("BINDING_MISMATCH",403);
        byte[] bytes;
        try{bytes=Base64.getUrlDecoder().decode(raw);}catch(IllegalArgumentException invalid){throw failure("BINDING_MISMATCH",403);}
        try{
            if(bytes.length!=32||!Base64.getUrlEncoder().withoutPadding().encodeToString(bytes).equals(raw))throw failure("BINDING_MISMATCH",403);
            return Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256").digest(bytes));
        }catch(NoSuchAlgorithmException impossible){throw new IllegalStateException("SHA-256 unavailable");}
        finally{Arrays.fill(bytes,(byte)0);}
    }
    private Map<String,Object> base(){Map<String,Object> out=schema();out.put("serviceOrigin",options.serviceOrigin());out.put("endpointPath","/api/chat/sync");out.put("scope",G2LocalOwnerTokenState.SCOPE);long ttl=tokenTtlSeconds();out.put("tokenTtlSeconds",ttl);out.put("persistent",ttl>ISSUER_SESSION_MAX_AGE_SECONDS);out.put("issuerSessionMaxAgeSeconds",cookieMaxAgeSeconds());out.put("requestsPerMinute",10);return out;}
    /** Cookie/binding age = three-minute challenge window plus the issuer-session lifetime, bounded
        by its own sanity cap so a durable credential does not mint a ~100-year browser authority. */
    private long cookieMaxAgeSeconds(){return CHALLENGE_LIVE_NANOS/1_000_000_000L+Math.min(tokenTtlSeconds(),ISSUER_SESSION_MAX_AGE_SECONDS);}
    /** Real credential TTL via State.tokenTtl() (d-ttl-config). Reflective so this compiles with or without
        the getter; a missing/non-positive value falls back to the default seven days. A persisted
        ~100-year lifetime is returned unclamped; only issuer-session cookie age keeps a sanity cap. */
    private long tokenTtlSeconds(){
        for(String name:new String[]{"tokenTtl","tokenTtlSeconds"})try{
            java.lang.reflect.Method getter=G2LocalOwnerTokenState.class.getDeclaredMethod(name);
            if(getter.getParameterCount()!=0)continue;
            getter.trySetAccessible();
            Object value=getter.invoke(state);
            long seconds=value instanceof java.time.Duration d?d.getSeconds():value instanceof Number n?n.longValue():-1L;
            if(seconds>0)return seconds;
        }catch(ReflectiveOperationException|RuntimeException ignored){}
        return FALLBACK_TOKEN_TTL_SECONDS;
    }
    /** Redacts diagnostic formatting; Map entries remain available to JSON serialization. */
    private static final class RedactedResponseMap extends LinkedHashMap<String,Object> {
        @Override public String toString(){return "G2OwnerTokenResponse[redacted]";}
    }
    private static Map<String,Object> schema(){Map<String,Object> out=new RedactedResponseMap();out.put("schemaVersion",SCHEMA);return out;}
    private static Map<String,Object> challengeStatus(G2LocalOwnerTokenState.ChallengeStatus s){Map<String,Object> out=schema();out.put("challengeId",s.id());out.put("state",s.state().name());out.put("expiresAtEpochMs",s.expiresAt().toEpochMilli());return out;}
    private static Map<String,Object> credentialStatus(G2LocalOwnerTokenState.CredentialStatus s){Map<String,Object> out=schema();out.put("credentialId",s.credentialId());out.put("state",s.state().name());out.put("expiresAtEpochMs",s.expiresAt().toEpochMilli());return out;}
    private static HttpFailure failure(String c,int s){return new HttpFailure(c,s,0);}
    private static ResponseEntity<Map<String,Object>> ok(Map<String,Object> data){return response(200,data,0);}
    private static ResponseEntity<Map<String,Object>> response(int code,Map<String,Object> data,long retry){var b=ResponseEntity.status(code).contentType(MediaType.APPLICATION_JSON).header(HttpHeaders.CACHE_CONTROL,"private, no-store").header(HttpHeaders.PRAGMA,"no-cache");if(retry>0)b.header(HttpHeaders.RETRY_AFTER,Long.toString(retry));return b.body(data);}
    private static ResponseEntity<Map<String,Object>> error(String code,int status,long retry){Map<String,Object> data=schema();data.put("error",code);return response(status,data,retry);}
    private static ResponseEntity<Map<String,Object>> handle(Supplier<ResponseEntity<Map<String,Object>>> action){try{return action.get();}catch(HttpFailure e){return error(e.code,e.status,e.retry);}catch(G2LocalOwnerTokenState.Failure e){return error(e.error().name(),e.httpStatus(),e.retryAfterSeconds());}catch(RuntimeException ignored){return error("INTERNAL_ERROR",503,0);}}
}
