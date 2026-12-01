package com.example.lms.api.even;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import org.apache.catalina.Valve;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.boot.web.server.WebServerFactoryCustomizer;
import org.springframework.core.Ordered;

/** Optional explicit registration only. Existing valves retain identity and relative order. */
public final class G2TomcatProxyTransportInstaller implements WebServerFactoryCustomizer<TomcatServletWebServerFactory>, Ordered {
    private final G2TomcatProxyTransport transport;
    public G2TomcatProxyTransportInstaller(G2TomcatProxyTransport transport) { this.transport = Objects.requireNonNull(transport); }
    @Override public int getOrder() { return Ordered.LOWEST_PRECEDENCE; }
    @Override public void customize(TomcatServletWebServerFactory factory) {
        Objects.requireNonNull(factory);
        if (!transport.activationSelected()) return;
        List<Valve> existing = new ArrayList<>(factory.getEngineValves());
        for (Valve valve : existing) {
            if (valve instanceof G2TomcatProxyTransport && valve != transport) {
                throw new IllegalStateException("Ambiguous G2 transport installation");
            }
        }
        if (existing.stream().filter(v -> v == transport).count() > 1) {
            throw new IllegalStateException("Duplicate G2 transport installation");
        }
        List<Valve> ordered = new ArrayList<>(existing.size() + 1);
        ordered.add(transport);
        for (Valve valve : existing) if (valve != transport) ordered.add(valve);
        factory.setEngineValves(ordered);
    }
}
