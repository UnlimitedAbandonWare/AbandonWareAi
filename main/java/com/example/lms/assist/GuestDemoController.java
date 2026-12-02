package com.example.lms.assist;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.util.*;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.*;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

/** Verified cookie -> existing Nova slot. Never binds a Display/Fold producer or relay. */
@RestController
@RequestMapping(produces=MediaType.APPLICATION_JSON_VALUE)
@ConditionalOnProperty(name="conversate.enabled",havingValue="true")
public class GuestDemoController {
    private final GuestDemoIdentity identities;
    private final NovaFocusService focus;
    public GuestDemoController(GuestDemoIdentity identities, NovaFocusService focus) { this.identities=identities;this.focus=focus; }
    @GetMapping("/demo/nova/config")
    public ResponseEntity<?> config() { identities.requireEnabled();return response(Map.of("enabled",true)); }
    @GetMapping(value={"/demo/nova","/demo/nova/"},produces=MediaType.TEXT_HTML_VALUE)
    public ResponseEntity<?> page(HttpServletRequest request) {
        identities.requireEnabled(); GuestDemoIdentity.Session session;
        String value=GuestDemoIdentity.token(request);
        if(value==null)session=identities.issue();
        else { try { session=identities.resolve(value); }
            catch(ResponseStatusException expired) { if(expired.getStatusCode().value()!=401)throw expired;session=identities.issue(); } }
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).header("Referrer-Policy","no-referrer")
            .header(HttpHeaders.SET_COOKIE,identities.cookie(session,request.isSecure()))
            .body(new ClassPathResource("static/demo/nova/index.html"));
    }
    private GuestDemoIdentity.Session session(HttpServletRequest request) {
        if(request.getParameterMap().containsKey("owner"))throw GuestDemoIdentity.failure(HttpStatus.FORBIDDEN,"guest_forbidden");
        if(request.getParameterNames().hasMoreElements())throw GuestDemoIdentity.failure(HttpStatus.BAD_REQUEST,"invalid_guest_request");
        var registered=identities.require(request);focus.attachGuest(registered);return registered;
    }
    @GetMapping("/demo/nova/session")
    public ResponseEntity<?> bootstrap(HttpServletRequest request) {
        var session=session(request);
        var result=new LinkedHashMap<String,Object>(state(session));result.put("csrf",session.csrf);
        var csrf=(CsrfToken)request.getAttribute(CsrfToken.class.getName());
        if(csrf!=null){result.put("csrfHeader",csrf.getHeaderName());result.put("csrfValue",csrf.getToken());}
        return response(result);
    }
    @GetMapping("/demo/nova/state")
    public ResponseEntity<?> state(HttpServletRequest request) { return response(state(session(request))); }
    private Map<String,Object> state(GuestDemoIdentity.Session session) {
        var settings=focus.settings(session.owner(),session.assistId,1);
        var view=focus.view(session.owner(),session.assistId,1);
        if(view==null)throw GuestDemoIdentity.failure(HttpStatus.CONFLICT,"focus_session_stale");
        return Map.of("settings",settings.settings(),"settingsVersion",settings.settingsVersion(),"questionsUsed",identities.used(session),
            "expiresAt",session.expiresAt,"csrf",session.csrf,"focus",view.forTarget("lens"));
    }
    private static void fields(JsonNode body,String...allowed) {
        if(body==null||!body.isObject())throw GuestDemoIdentity.failure(HttpStatus.BAD_REQUEST,"invalid_guest_request");
        if(body.has("owner"))throw GuestDemoIdentity.failure(HttpStatus.FORBIDDEN,"guest_forbidden");
        var names=Set.of(allowed);var fields=body.fieldNames();while(fields.hasNext())if(!names.contains(fields.next()))
            throw GuestDemoIdentity.failure(HttpStatus.BAD_REQUEST,"invalid_guest_request");
    }
    @PostMapping("/demo/nova/question")
    public ResponseEntity<?> question(HttpServletRequest request,@RequestBody JsonNode body) {
        var session=session(request);fields(body,"requestId","text");
        if(!body.path("requestId").isTextual()||!body.path("text").isTextual())throw GuestDemoIdentity.failure(HttpStatus.BAD_REQUEST,"invalid_guest_request");
        String requestId=body.path("requestId").textValue(),text=body.path("text").textValue();
        var view=focus.view(session.owner(),session.assistId,1);
        if(view==null)throw GuestDemoIdentity.failure(HttpStatus.CONFLICT,"focus_session_stale");
        // Validate against the existing state before reserving scarce guest budget.
        NovaFocusState.validateManualInput(requestId,text);
        if(identities.question(session,requestId,text)){
            if(!view.active())focus.open(session.owner(),session.assistId,1,"lens");
            focus.input(session.owner(),session.assistId,1,requestId,text);
        }
        return response(state(session));
    }
    @PostMapping("/demo/nova/settings")
    public ResponseEntity<?> settings(HttpServletRequest request,@RequestBody JsonNode body) {
        var session=session(request);fields(body,"settingsVersion","answerLengthChars");
        if(!body.path("settingsVersion").isIntegralNumber()||!body.path("settingsVersion").canConvertToLong()
                ||!body.path("answerLengthChars").isIntegralNumber()||!body.path("answerLengthChars").canConvertToInt())
            throw GuestDemoIdentity.failure(HttpStatus.BAD_REQUEST,"invalid_guest_request");
        focus.configure(session.owner(),session.assistId,1,body.path("settingsVersion").longValue(),GuestDemoIdentity.settings(body.path("answerLengthChars").intValue()));
        return response(state(session));
    }
    @PostMapping("/demo/nova/rendered")
    public ResponseEntity<?> rendered(HttpServletRequest request,@RequestBody JsonNode body) {
        var session=session(request);fields(body,"serverInstanceId","activationId","turnId","answerVersion","renderReceiptTicket","event","mode");
        var view=focus.view(session.owner(),session.assistId,1);
        if(view==null||!view.serverInstanceId().equals(body.path("serverInstanceId").asText())
                ||!view.activationId().equals(body.path("activationId").asText())||!view.turnId().equals(body.path("turnId").asText())
                ||view.answerVersion()!=body.path("answerVersion").asLong(-1)
                ||!Objects.equals(view.renderReceiptTicket(),body.path("renderReceiptTicket").asText()))
            throw GuestDemoIdentity.failure(HttpStatus.CONFLICT,"focus_session_stale");
        return response(Map.of("accepted",focus.rendered(new NovaFocusService.Receipt(view.serverInstanceId(),view.activationId(),view.turnId(),view.answerVersion(),view.renderReceiptTicket(),body.path("event").asText()))));
    }
    @DeleteMapping("/demo/nova/session")
    public ResponseEntity<?> leave(HttpServletRequest request) {
        var session=session(request);focus.detach(session.assistId,"guest_closed");identities.revoke(session);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).header(HttpHeaders.SET_COOKIE,GuestDemoIdentity.clearCookie(request.isSecure())).body(Map.of("closed",true));
    }
    @ExceptionHandler(ResponseStatusException.class)
    ResponseEntity<?> failed(ResponseStatusException error) { return ResponseEntity.status(error.getStatusCode()).contentType(MediaType.APPLICATION_JSON).cacheControl(CacheControl.noStore()).body(Map.of("reasonCode",Objects.toString(error.getReason(),"guest_failed"))); }
    @ExceptionHandler(IllegalArgumentException.class)
    ResponseEntity<?> invalid(IllegalArgumentException error) {
        String reason=Objects.toString(error.getMessage(),"invalid_guest_request");
        boolean conflict=Set.of("focus_session_stale","focus_settings_conflict").contains(reason);
        return ResponseEntity.status(conflict?HttpStatus.CONFLICT:HttpStatus.BAD_REQUEST).contentType(MediaType.APPLICATION_JSON).cacheControl(CacheControl.noStore()).body(Map.of("reasonCode",conflict?reason:"invalid_guest_request"));
    }
    private static <T> ResponseEntity<T> response(T body) { return ResponseEntity.ok().cacheControl(CacheControl.noStore()).header("Referrer-Policy","no-referrer").body(body); }
}
