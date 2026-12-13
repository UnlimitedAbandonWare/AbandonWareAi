package com.example.lms.agent.roster;

import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.example.lms.web.OwnerKeyBootstrapFilter;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.MediaType;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.userdetails.UserDetails;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import java.util.List;

/** Product roster API using the application's existing security and PROTO_OPEN policy. */
@RestController
@RequestMapping(value = "/api/agents", produces = MediaType.APPLICATION_JSON_VALUE)
@ConditionalOnProperty(prefix = "product-agents", name = "enabled", havingValue = "true", matchIfMissing = true)
public final class MultiAgentController {
    private final ProductAgentRegistry registry;
    private final MultiAgentRunService service;

    /** Inject the immutable catalog and bounded execution service. */
    public MultiAgentController(ProductAgentRegistry registry, MultiAgentRunService service) {
        this.registry = registry;
        this.service = service;
    }

    /** List all roster entries without invoking a model or search provider. */
    @GetMapping public List<ProductAgentRegistry.RosterEntry> agents() { return registry.roster(); }

    /** Run the requested agents after service-level input validation. */
    @PostMapping("/run") public MultiAgentRunService.RunResponse run(
            @RequestBody MultiAgentRunService.RunRequest request, HttpServletRequest servletRequest) {
        String username = servletRequest.getUserPrincipal() instanceof Authentication auth && auth.isAuthenticated()
                && auth.getPrincipal() instanceof UserDetails user ? user.getUsername() : null;
        String ownerKey = OwnerKeyBootstrapFilter.usableOwnerKey(new ClientOwnerKeyResolver(servletRequest).ownerKey());
        AttachmentOwnerIdentity owner = username == null && ownerKey == null ? null
                : AttachmentOwnerIdentity.forActor(username, ownerKey);
        return service.run(request, owner);
    }
}
