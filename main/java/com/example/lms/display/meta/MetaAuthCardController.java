package com.example.lms.display.meta;

import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatGptOAuthRecoveryOperations;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.*;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.example.lms.web.OwnerKeyBootstrapFilter;
import jakarta.servlet.http.HttpServletRequest;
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
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.*;

/**
 * Meta Ray-Ban Display 전용 ChatGPT OAuth 로그인/운영 카드 생산자 (600x600 color surface).
 * G2AuthQrController 의 copy-adapt (DESIGN §2.1 Option A) — g2 자산·보안설정은 건드리지 않고
 * 서비스 계층 ChatGptOAuthRecoveryOperations(Snapshot) 만 재사용한다 (read-only 계약).
 * QR payload 는 서버 설정 기반 절대 URL 뿐 — 요청 Host/Origin 을 신뢰하지 않고,
 * 토큰·verifier·authorize URL 같은 OAuth 물질은 계약상 이 계층에 도달하지 않는다
 * (ChatGptOAuthCliLoginFlow.java:182 "Never inspect a credential, authorize URL, ...").
 */
@RestController
@RequestMapping("/api/display/meta/auth")
public class MetaAuthCardController {
    /** 폰이 여는 표면(프라이머리 /chat 연결 카드) 과 operation 리소스 절대 URL 을 담는 카드 계약. */
    public record MetaAuthCardView(String schemaVersion,String operationId,String phase,String state,
            String reasonCode,String operationUrl,String surfaceUrl,String qrUrl,
            String expiresAt,Long expiresInSec) {}
    private static final String DEFAULT_PUBLIC_BASE="https://abandonwareai.kro.kr";
    private static final String OPERATION_PATH="/api/chatgpt-oauth/recovery/operations/";

    private final ClientOwnerKeyResolver owner;
    private final ChatGptOAuthRecoveryOperations operations;
    private final Clock clock;
    private final String publicBase,surfacePath,qrTarget;

    @Autowired
    public MetaAuthCardController(ClientOwnerKeyResolver owner,ObjectProvider<ExistingLoginFlow> existingFlow,
            @Value("${meta.display.auth.public-base-url:"+DEFAULT_PUBLIC_BASE+"}") String publicBaseUrl,
            @Value("${meta.display.auth.surface-path:/chat}") String surfacePath,
            @Value("${meta.display.auth.qr-target:operation}") String qrTarget) {
        this(owner,new ChatGptOAuthRecoveryOperations(Clock.systemUTC(),Duration.ofMinutes(5),
                existingFlow.getIfAvailable()),Clock.systemUTC(),publicBaseUrl,surfacePath,qrTarget);
    }
    /** Synthetic fixture seam; production injection uses the normal request-scoped owner resolver. */
    public MetaAuthCardController(ClientOwnerKeyResolver owner,ChatGptOAuthRecoveryOperations operations,
            Clock clock,String publicBaseUrl,String surfacePath,String qrTarget) {
        this.owner=Objects.requireNonNull(owner);this.operations=Objects.requireNonNull(operations);
        this.clock=Objects.requireNonNull(clock);
        this.publicBase=sanitizeBase(publicBaseUrl);
        this.surfacePath=sanitizeSurface(surfacePath);
        this.qrTarget="surface".equals(qrTarget)?"surface":"operation";
    }

    @GetMapping
    public ResponseEntity<MetaAuthCardView> read(HttpServletRequest request,Authentication auth) {
        return response(200,view(operations.read(caller(request,auth))));
    }
    @PostMapping("/operations")
    public ResponseEntity<MetaAuthCardView> start(HttpServletRequest request,Authentication auth,
            @RequestBody(required=false) Map<String,Object> body) {
        Caller caller=caller(request,auth);checkMutation(request,body);
        return response(202,view(operations.start(caller)));
    }
    @GetMapping("/operations/{operationId}")
    public ResponseEntity<MetaAuthCardView> status(@PathVariable String operationId,HttpServletRequest request,Authentication auth) {
        return response(200,view(operations.status(caller(request,auth),operationId)));
    }

    /** qrUrl: operation 활성이면 recovery operation 리소스 절대 URL(기본), 아니면 로그인 surface. */
    private MetaAuthCardView view(Snapshot s) {
        String id=s.operationId();
        String operationUrl=id==null?null:publicBase+OPERATION_PATH+id;
        String surfaceUrl=publicBase+surfacePath;
        String qrUrl="operation".equals(qrTarget)&&operationUrl!=null?operationUrl:surfaceUrl;
        Long expiresInSec=null;
        if(s.expiresAt()!=null) {
            try { expiresInSec=Math.max(0L,Duration.between(clock.instant(),Instant.parse(s.expiresAt())).getSeconds()); }
            catch(DateTimeParseException ignored) {}
        }
        return new MetaAuthCardView("awx.meta.auth-card.v1",id,s.phase(),s.state(),s.reasonCode(),
                operationUrl,surfaceUrl,qrUrl,s.expiresAt(),expiresInSec);
    }

    // --- caller/mutation 계약: G2AuthQrController.java:100-137 과 동일 의미 ---
    private Caller caller(HttpServletRequest request,Authentication auth) {
        if(auth==null || !auth.isAuthenticated() || auth instanceof AnonymousAuthenticationToken
                || auth.getName()==null || auth.getName().isBlank()
                || Set.of("anonymoususer","anonymous").contains(auth.getName().toLowerCase(Locale.ROOT)))
            throw new Rejected(401,Reason.AUTHENTICATION_REQUIRED);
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

    /** QR payload 는 요청 Host 가 아니라 서버 설정에서만 온다. http(s) host[:port] 외는 기본값. */
    private static String sanitizeBase(String configured) {
        String v=configured==null?"":configured.trim();
        if(v.endsWith("/"))v=v.substring(0,v.length()-1);
        if(!v.matches("(?i)^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$"))v=DEFAULT_PUBLIC_BASE;
        return v;
    }
    private static String sanitizeSurface(String path) {
        String v=path==null?"":path.trim();
        if(!v.matches("^/[A-Za-z0-9/_.-]*$")||v.contains(".."))v="/chat";
        return v;
    }
    private static ResponseEntity<MetaAuthCardView> response(int status,MetaAuthCardView body) {
        return ResponseEntity.status(status).cacheControl(CacheControl.noStore()).body(body);
    }
    @ExceptionHandler(Rejected.class)
    public ResponseEntity<Map<String,Object>> rejected(Rejected failure) {
        return ResponseEntity.status(failure.status()).cacheControl(CacheControl.noStore())
                .body(Map.of("reasonCode",failure.reasonCode(),"schemaVersion","awx.meta.auth-card-error.v1"));
    }
}
