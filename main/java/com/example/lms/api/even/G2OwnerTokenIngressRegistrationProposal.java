package com.example.lms.api.even;

import jakarta.servlet.DispatcherType;
import jakarta.servlet.Filter;
import java.util.EnumSet;
import java.util.List;
import java.util.Objects;
import org.springframework.boot.web.servlet.FilterRegistrationBean;

/**
 * Inert wiring proposal. This class is deliberately NOT a configuration,
 * component, or bean provider. Calling disabled() only constructs objects;
 * it does not register them with a servlet context.
 *
 * Future explicit bean wiring must inject ONE G2OwnerTokenIngress built from
 * the issuer's existing state/options/TrustedTransport and the existing
 * ClientOwnerKeyResolver. Expose each returned registration separately only
 * through a separately reviewed wiring change. Both remain disabled here.
 */
public final class G2OwnerTokenIngressRegistrationProposal {
    private G2OwnerTokenIngressRegistrationProposal() {}

    public record DisabledPair(FilterRegistrationBean<Filter> early,
                               FilterRegistrationBean<Filter> late) {}

    public static DisabledPair disabled(G2OwnerTokenIngress ingress) {
        Objects.requireNonNull(ingress);
        return new DisabledPair(
                registration("g2OwnerTokenEarly", ingress.earlyFilter(), G2OwnerTokenIngress.EARLY_ORDER),
                registration("g2OwnerTokenLate", ingress.lateFilter(), G2OwnerTokenIngress.LATE_ORDER));
    }

    private static FilterRegistrationBean<Filter> registration(String name, Filter filter, int order) {
        FilterRegistrationBean<Filter> bean = new FilterRegistrationBean<>(filter);
        bean.setName(name);
        // Inspect reserved credentials even on a wrong route or redispatch.
        bean.setUrlPatterns(List.of("/*"));
        bean.setDispatcherTypes(EnumSet.allOf(DispatcherType.class));
        // Preserve legacy async behavior. The reserved-token wrapper alone
        // denies async until a real servlet async contract has been proved.
        bean.setAsyncSupported(true);
        bean.setOrder(order);
        bean.setEnabled(false);
        return bean;
    }
}
