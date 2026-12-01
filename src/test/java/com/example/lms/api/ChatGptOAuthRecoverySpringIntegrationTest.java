package com.example.lms.api;

import com.example.lms.config.AppSecurityConfig;
import com.example.lms.config.CustomSecurityConfig;
import com.example.lms.repository.AdministratorRepository;
import com.example.lms.security.AdminTokenGuardInterceptor;
import com.example.lms.security.ChatOpenSecurityConfig;
import com.example.lms.security.CustomUserDetailsService;
import com.example.lms.service.AdminDetailsServiceImpl;
import com.example.lms.service.AdminService;
import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatGptOAuthCliLoginFlow;
import com.example.lms.service.ChatGptOAuthConnectionStatus;
import com.example.lms.service.ChatGptOAuthRecoveryOperations;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.*;
import com.example.lms.service.UserService;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.example.lms.web.OwnerKeyBootstrapFilter;
import com.example.lms.web.TrustedProxyPolicy;
import jakarta.persistence.EntityManager;
import jakarta.persistence.EntityManagerFactory;
import jakarta.servlet.http.Cookie;
import java.net.URI;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextImpl;
import org.springframework.security.web.FilterChainProxy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.security.web.csrf.CsrfFilter;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.web.context.WebApplicationContext;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mockingDetails;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/** Actual production filter configs, synthetic sessions and transport only; no real OAuth/store access. */
@WebMvcTest(controllers=ChatGptOAuthRecoveryController.class,useDefaultFilters=false,properties={
        "spring.config.location=classpath:/oauth-recovery-spring-fixture.properties",
        "spring.config.import="})
@AutoConfigureMockMvc(addFilters=true)
@ContextConfiguration(classes=ChatGptOAuthRecoverySpringIntegrationTest.SliceApplication.class)
@DirtiesContext(classMode=DirtiesContext.ClassMode.AFTER_EACH_TEST_METHOD)
class ChatGptOAuthRecoverySpringIntegrationTest {
    private static final String BASE="/api/chatgpt-oauth/recovery";
    private static final String ORIGIN="https://127.0.0.1:18180";
    private static final String ALICE="synthetic-oauth-approved",BOB="synthetic-oauth-other";
    private static final String OWNER_A="11111111-1111-4111-8111-111111111111";
    private static final String OWNER_B="22222222-2222-4222-8222-222222222222";
    private static final String APPROVED_ACTOR=AttachmentOwnerIdentity.forActor(ALICE,OWNER_A).hash();

    // Explicit test root prevents loading LmsApplication runners, provider scanning and production config imports.
    @SpringBootConfiguration
    @Import({ChatGptOAuthRecoveryController.class,AppSecurityConfig.class,CustomSecurityConfig.class,
            ChatOpenSecurityConfig.class,CustomUserDetailsService.class,AdminTokenGuardInterceptor.class,ClientOwnerKeyResolver.class,
            OwnerKeyBootstrapFilter.class,TrustedProxyPolicy.class,FixtureBeans.class})
    static class SliceApplication {}

    @TestConfiguration(proxyBeanMethods=false)
    static class FixtureBeans {
        @Bean(destroyMethod="close") FixtureFlow fixtureFlow(){return new FixtureFlow();}
        @Bean EntityManagerFactory entityManagerFactory(){EntityManager em=org.mockito.Mockito.mock(EntityManager.class);EntityManagerFactory emf=org.mockito.Mockito.mock(EntityManagerFactory.class);org.mockito.Mockito.when(emf.createEntityManager()).thenReturn(em);return emf;}
    }

    /** Typed approval is a private fixture value, NOT an ApprovedManagementBinding Spring bean/provider. */
    static final class FixtureFlow implements ExistingLoginFlow,AutoCloseable {
        final AtomicInteger starts=new AtomicInteger(),cancels=new AtomicInteger(),polls=new AtomicInteger(),metadataReads=new AtomicInteger();
        final ChatGptOAuthCliLoginFlow authority;
        FixtureFlow(){
            Path root=Path.of("C:/synthetic-oauth-mockmvc-not-a-store");
            var installation=new ChatGptOAuthCliLoginFlow.ReviewedInstallation(root,
                    Path.of("C:/synthetic-oauth-interpreter-not-executed.exe"),"1".repeat(64),"2".repeat(64),"3".repeat(64));
            var approved=new ChatGptOAuthCliLoginFlow.ApprovedManagementBinding(installation,APPROVED_ACTOR);
            authority=ChatGptOAuthCliLoginFlow.createIfApproved(approved,APPROVED_ACTOR::equals,
                    fixed->ChatGptOAuthCliLoginFlow.storeMatches(fixed,
                            root.resolve(".secrets/chatgpt_oauth_credentials.json"),
                            root.resolve("data/agent-handoff/chatgpt-oauth/models.json")),bytes->Map.of()).orElseThrow();
        }
        public boolean canManage(Caller caller){return authority.canManage(caller);} // pure production gate only
        public Map<String,Object> connectionStatus(Caller caller){
            assertTrue(canManage(caller));metadataReads.incrementAndGet();return ChatGptOAuthConnectionStatus.unknown();
        }
        public Handle start(Caller caller,String id){
            assertTrue(canManage(caller));starts.incrementAndGet();
            return new Handle(){
                public Progress poll(){polls.incrementAndGet();return new Progress(Phase.WAITING_FOR_USER,Reason.NONE);}
                public boolean cancel(){cancels.incrementAndGet();return true;}
            };
        }
        public void close(){authority.close();} // authority.start/status are never called
    }

    @Autowired MockMvc mvc;
    @Autowired ConfigurableApplicationContext context;
    @Autowired WebApplicationContext webContext;
    @Autowired FilterChainProxy springSecurityFilterChain;
    @Autowired ChatGptOAuthRecoveryController controller;
    @Autowired FixtureFlow flow;
    @MockBean AdministratorRepository administratorRepository;
    @MockBean AdminDetailsServiceImpl adminDetailsService;
    @MockBean AdminService adminService;
    @MockBean UserService userService;

    private MockHttpSession alice;
    @BeforeEach void syntheticAuthenticatedSession(){alice=session(ALICE);}
    private MockHttpSession session(String name){
        var session=new MockHttpSession(webContext.getServletContext());
        session.setAttribute(HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY,
                new SecurityContextImpl(new UsernamePasswordAuthenticationToken(name,null,
                        List.of(new SimpleGrantedAuthority("ROLE_USER")))));
        return session;
    }
    private MockHttpServletRequestBuilder request(boolean mutation,String path,MockHttpSession session,String owner){
        var builder=mutation?post(URI.create(ORIGIN+path)):get(URI.create(ORIGIN+path));
        builder.secure(true).cookie(new Cookie(OwnerKeyBootstrapFilter.OWNER_KEY,owner)).with(req->{
            req.setRemoteAddr("127.0.0.1");req.setLocalAddr("127.0.0.1");return req;
        });
        if(session!=null)builder.session(session);
        if(mutation)builder.header("Origin",ORIGIN).header("Sec-Fetch-Site","same-origin");
        return builder;
    }
    private SecurityFilterChain selectedProductionChain(){
        MockHttpServletRequest request=request(false,BASE,alice,OWNER_A).buildRequest(webContext.getServletContext());
        SecurityFilterChain selected=springSecurityFilterChain.getFilterChains().stream()
                .filter(chain->chain.matches(request)).findFirst().orElseThrow();
        String beanName=context.getBeansOfType(SecurityFilterChain.class).entrySet().stream()
                .filter(entry->entry.getValue()==selected).map(Map.Entry::getKey).findFirst().orElseThrow();
        String factory=context.getBeanFactory().getBeanDefinition(beanName).getFactoryBeanName();
        assertNotNull(factory,"Selected chain must be produced by an imported production configuration");
        Object configuration=context.getBean(factory);
        assertTrue(configuration instanceof AppSecurityConfig||configuration instanceof CustomSecurityConfig
                ||configuration instanceof ChatOpenSecurityConfig,"Boot fallback/test-defined chain is not accepted");
        assertFalse(mockingDetails(selected).isMock());assertFalse(mockingDetails(configuration).isMock());
        return selected;
    }
    private void noAuthenticationSideEffects(){
        assertEquals(0,flow.starts.get());assertEquals(0,flow.cancels.get());assertEquals(0,flow.polls.get());
    }

    @Test void selectedRealChainMustSupplyTheRequestCsrfContract(){
        assertTrue(selectedProductionChain().getFilters().stream().anyMatch(CsrfFilter.class::isInstance),
                "A missing production CSRF integration is a failure; do not add a permissive test filter");
    }
    @Test void anonymousMetadataRequestIsRejectedBeforeAnyFlowObservation()throws Exception{
        selectedProductionChain();
        int code=mvc.perform(request(false,BASE,null,OWNER_A)).andReturn().getResponse().getStatus();
        assertTrue(code==401||code==403,"Only an explicit API authentication denial is accepted");
        noAuthenticationSideEffects();assertEquals(0,flow.metadataReads.get());
    }
    @Test void authenticatedStartWithoutCsrfIsForbiddenWithoutStartingAnything()throws Exception{
        selectedProductionChain();
        mvc.perform(request(true,BASE+"/start",alice,OWNER_A)).andExpect(status().isForbidden());
        noAuthenticationSideEffects();
    }
    @Test void approvedMetadataGetUsesActualMvcSerializationAndHasNoAuthSideEffects()throws Exception{
        selectedProductionChain();
        mvc.perform(request(false,BASE,alice,OWNER_A)).andExpect(status().isOk())
                .andExpect(jsonPath("$.schemaVersion").value("awx.chatgpt-oauth.recovery-operation.v1"))
                .andExpect(jsonPath("$.credentialCompletion").value("unobserved"))
                .andExpect(jsonPath("$.connectionStatus.proofKind").value("metadata_only"))
                .andExpect(jsonPath("$.connectionStatus.generationState").value("unverified"))
                .andExpect(jsonPath("$.token").doesNotExist()).andExpect(jsonPath("$.ownerHash").doesNotExist());
        noAuthenticationSideEffects();assertEquals(1,flow.metadataReads.get());
    }
    @Test void anotherAuthenticatedActorSharingTheCookieCannotObserveTheStore()throws Exception{
        selectedProductionChain();
        mvc.perform(request(false,BASE,session(BOB),OWNER_A)).andExpect(status().isNotFound());
        noAuthenticationSideEffects();assertEquals(0,flow.metadataReads.get());
    }
    @Test void anotherCookieCannotReadAnOwnedOperationThroughTheRealChain()throws Exception{
        selectedProductionChain();
        // Domain-only fixture setup, not evidence that a mutation passed HTTP/CSRF.
        var operations=(ChatGptOAuthRecoveryOperations)ReflectionTestUtils.getField(controller,"operations");
        assertNotNull(operations);
        String id=operations.start(new Caller(AttachmentOwnerIdentity.forAnonymous(OWNER_A).hash(),APPROVED_ACTOR,true)).operationId();
        int metadataBefore=flow.metadataReads.get();
        mvc.perform(request(false,BASE+"/operations/"+id,alice,OWNER_B)).andExpect(status().isNotFound());
        assertEquals(1,flow.starts.get());assertEquals(0,flow.cancels.get());assertEquals(0,flow.polls.get());
        assertEquals(metadataBefore,flow.metadataReads.get());
    }
    @Test void legitimateCsrfMustRoundTripFromTheRealGetIntoTheRealPost()throws Exception{
        selectedProductionChain();
        MvcResult read=mvc.perform(request(false,BASE,alice,OWNER_A)).andExpect(status().isOk()).andReturn();
        Object attribute=read.getRequest().getAttribute(CsrfToken.class.getName());
        assertInstanceOf(CsrfToken.class,attribute,"No handcrafted token is substituted when production supplies none");
        CsrfToken token=(CsrfToken)attribute;assertNotNull(token.getToken());assertFalse(token.getToken().isBlank());
        Cookie xsrf=read.getResponse().getCookie("XSRF-TOKEN");assertNotNull(xsrf,"Production repository must emit the CSRF cookie for the round trip");
        mvc.perform(request(true,BASE+"/start",alice,OWNER_A).cookie(xsrf).header(token.getHeaderName(),token.getToken()))
                .andExpect(status().isAccepted()).andExpect(jsonPath("$.phase").value("WAITING_FOR_USER"));
        assertEquals(1,flow.starts.get());assertEquals(0,flow.cancels.get());assertEquals(0,flow.polls.get());
    }
    @Test void noApprovalProviderOrProductionExecutorBeanIsActivated(){
        assertEquals(0,context.getBeanNamesForType(ChatGptOAuthCliLoginFlow.ApprovedManagementBinding.class).length);
        assertEquals(0,context.getBeanNamesForType(ChatGptOAuthCliLoginFlow.class).length);
        assertEquals(1,context.getBeanNamesForType(ExistingLoginFlow.class).length);
        assertSame(flow,context.getBean(ExistingLoginFlow.class));
    }
}
