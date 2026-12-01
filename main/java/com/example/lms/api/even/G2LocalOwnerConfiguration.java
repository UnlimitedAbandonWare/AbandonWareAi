package com.example.lms.api.even;

import com.example.lms.web.OwnerKeyBootstrapFilter;
import com.example.lms.web.ClientOwnerKeyResolver;
import jakarta.servlet.Filter;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import java.security.SecureRandom;
import java.nio.file.Path;
import java.time.Clock;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;
import java.util.UUID;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

/**
 * Default ON. Only the exact JVM property awx.g2.pc-owner.enabled=false disables
 * the fixed G2 boundary. Snapshot once so all beans in this context agree.
 * No random secret is generated at bean construction time.
 */
@Configuration(proxyBeanMethods=false)
public class G2LocalOwnerConfiguration {
    private final boolean enabled = !"false".equals(System.getProperty("awx.g2.pc-owner.enabled"));
    @Bean public G2LocalOwnerTokenController.Options g2LocalOwnerOptions(){
        return new G2LocalOwnerTokenController.Options(enabled,
                enabled ? "https://abandonwareai.kro.kr" : "https://g2-owner.invalid",256,120,30);
    }
    @Bean public G2TomcatProxyTransport g2LocalOwnerTransport(G2LocalOwnerTokenController.Options options,Environment environment){
        // Resolve at request time: local.server.port is published after an ephemeral connector starts.
        return new G2TomcatProxyTransport(options,()->trustedPort(environment));
    }
    static int trustedPort(Environment environment){
        for(String key:new String[]{"awx.g2.owner.trusted-port","local.server.port","server.port"}){
            Integer port=environment.getProperty(key,Integer.class);
            if(port!=null){if(port<0||port>65535)throw new IllegalArgumentException("invalid_g2_trusted_port");return port;}
        }
        return 18180;
    }
    @Bean public G2LocalOwnerTokenState g2LocalOwnerTokenState(Environment environment,
            ObjectProvider<G2CredentialLifecycleListener> lifecycleListeners){
        var state = new G2LocalOwnerTokenState(new G2LocalOwnerTokenState.Config(enabled,256,256,10,10),Clock.systemUTC(),System::nanoTime,
                ()->randomBytes(32),()->"g2c_"+randomText(24),G2LocalOwnerConfiguration::pairingCode,
                ()->"awxe_"+randomText(32),nonce->new WindowsDpapiChallengeProtector().protect(nonce));
        // Durable by default; harnesses can disable it or select a private instance-specific path.
        if (environment.getProperty("awx.g2.owner.persist", Boolean.class, true)) {
            Path file = Path.of(environment.getProperty("awx.g2.owner.credentials-file",
                    G2OwnerTokenHashStore.DEFAULT_FILE.toString()));
            state.initializePersistence(new G2OwnerTokenHashStore(file, Clock.systemUTC()), dedicatedOwner());
        }
        lifecycleListeners.orderedStream().forEach(state::addLifecycleListener);
        return state;
    }
    @Bean public G2LocalOwnerTokenController g2LocalOwnerTokenController(G2LocalOwnerTokenState state,
            G2LocalOwnerTokenController.Options options,G2LocalOwnerTokenController.TrustedTransport transport){
        return new G2LocalOwnerTokenController(state,options,transport,G2LocalOwnerConfiguration::dedicatedOwner,
                ()->randomText(32),System::nanoTime);
    }
    @Bean public G2OwnerTokenIngress g2LocalOwnerIngress(G2LocalOwnerTokenState state,
            G2LocalOwnerTokenController.Options options,G2LocalOwnerTokenController.TrustedTransport transport,
            ObjectProvider<ClientOwnerKeyResolver> owners){
        // OFF mode needs no application resolver. This no-request resolver is
        // unreachable from HTTP because both registrations remain disabled.
        return new G2OwnerTokenIngress(state,options,transport,
                options.enabled() ? owners.getObject() : new ClientOwnerKeyResolver());
    }
    @Bean public G2OwnerTokenIngressRegistrationProposal.DisabledPair g2LocalOwnerIngressRegistrations(
            G2OwnerTokenIngress ingress,G2LocalOwnerTokenController.Options options){
        var pair=G2OwnerTokenIngressRegistrationProposal.disabled(ingress);
        pair.early().setEnabled(options.enabled());
        pair.late().setEnabled(options.enabled());
        return pair;
    }
    @Bean public FilterRegistrationBean<Filter> g2LocalOwnerEarly(
            G2OwnerTokenIngressRegistrationProposal.DisabledPair pair){return pair.early();}
    @Bean public FilterRegistrationBean<Filter> g2LocalOwnerLate(
            G2OwnerTokenIngressRegistrationProposal.DisabledPair pair){return pair.late();}
    @Bean public G2TomcatProxyTransportInstaller g2LocalOwnerTransportInstaller(G2TomcatProxyTransport transport){
        return new G2TomcatProxyTransportInstaller(transport);
    }
    private static final class RandomHolder {static final SecureRandom RANDOM=new SecureRandom();}
    private static final class OwnerHolder {static final String OWNER=validatedOwner(UUID.randomUUID().toString());}
    private static String dedicatedOwner(){return OwnerHolder.OWNER;}
    private static String validatedOwner(String value){
        String checked=OwnerKeyBootstrapFilter.usableOwnerKey(value);
        if(!value.equals(checked))throw new IllegalStateException("Dedicated owner namespace unavailable");
        return checked;
    }
    private static byte[] randomBytes(int length){byte[] result=new byte[length];RandomHolder.RANDOM.nextBytes(result);return result;}
    private static String randomText(int length){byte[] bytes=randomBytes(length);try{return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);}finally{Arrays.fill(bytes,(byte)0);}}
    private static String pairingCode(){byte[] bytes=randomBytes(6);try{return HexFormat.of().withUpperCase().formatHex(bytes);}finally{Arrays.fill(bytes,(byte)0);}}
}
