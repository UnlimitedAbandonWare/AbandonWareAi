package com.example.lms.config;

import java.net.InetAddress;
import org.apache.catalina.connector.Connector;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.boot.web.server.WebServerFactoryCustomizer;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;

/** Serves the launcher-owned HUD port with the same servlet security chain as the main port. */
@Configuration
@Profile("meta-display")
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
public class MetaDisplayHttpPortConfig implements WebServerFactoryCustomizer<TomcatServletWebServerFactory> {
    private final int hudPort;

    public MetaDisplayHttpPortConfig(@Value("${netty.port:0}") int hudPort) {
        this.hudPort = hudPort;
    }

    @Override
    public void customize(TomcatServletWebServerFactory factory) {
        if (hudPort <= 0 || hudPort == factory.getPort()) return;
        Connector hud = new Connector(TomcatServletWebServerFactory.DEFAULT_PROTOCOL);
        hud.setPort(hudPort);
        hud.setProperty("address", InetAddress.getLoopbackAddress().getHostAddress());
        factory.addAdditionalTomcatConnectors(hud);
    }
}
