package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import com.example.lms.config.AgentToolOpsConfig;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.persistence.EntityManagerFactory;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.mock.web.MockServletContext;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.orm.jpa.JpaTransactionManager;
import org.springframework.orm.jpa.LocalContainerEntityManagerFactoryBean;
import org.springframework.orm.jpa.support.PersistenceAnnotationBeanPostProcessor;
import org.springframework.orm.jpa.vendor.HibernateJpaVendorAdapter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.support.AnnotationConfigWebApplicationContext;
import org.springframework.web.servlet.config.annotation.EnableWebMvc;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerAdapter;

import javax.sql.DataSource;
import java.time.Clock;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/** Actual MVC/Jackson/JPA boundary; no server, production datasource or model call. */
class NovaFocusSettingsHttpPersistenceTest {
    private int contractAssertions, isolationAssertions, requests;
    private ObjectMapper mapper;
    private NovaFocusAnswer model;
    private MockMvc mvc;
    private Map<String,Object> connection;

    @Configuration
    @EnableWebMvc
    static class Fixture implements WebMvcConfigurer {
        @Autowired ObjectMapper mapper;
        @Override public void extendMessageConverters(List<HttpMessageConverter<?>> converters) {
            converters.stream().filter(MappingJackson2HttpMessageConverter.class::isInstance)
                .map(MappingJackson2HttpMessageConverter.class::cast).forEach(c->c.setObjectMapper(mapper));
        }
        @Bean DataSource dataSource() {
            return new DriverManagerDataSource("jdbc:h2:mem:settings_http_"+UUID.randomUUID().toString().replace("-","")+
                ";MODE=MySQL;DB_CLOSE_DELAY=-1","sa","");
        }
        @Bean LocalContainerEntityManagerFactoryBean entityManagerFactory(DataSource dataSource) {
            var f=new LocalContainerEntityManagerFactoryBean();f.setDataSource(dataSource);
            f.setPackagesToScan("com.example.lms");f.setJpaVendorAdapter(new HibernateJpaVendorAdapter());
            f.setJpaPropertyMap(Map.of("hibernate.hbm2ddl.auto","create-drop","hibernate.show_sql","false"));
            return f;
        }
        @Bean static PersistenceAnnotationBeanPostProcessor persistence(){return new PersistenceAnnotationBeanPostProcessor();}
        @Bean JpaTransactionManager transactionManager(EntityManagerFactory emf){return new JpaTransactionManager(emf);}
        @Bean NovaFocusHistoryService history(JpaTransactionManager tx,ObjectMapper mapper) {
            return new NovaFocusHistoryService(tx,mapper,mock(ChatHistoryService.class));
        }
        @Bean NovaFocusAnswer answer(){return mock(NovaFocusAnswer.class);}
        @Bean PublicChatAdmissionGuard admission(){return new PublicChatAdmissionGuard();}
        @Bean(destroyMethod="close") NovaFocusService focus(NovaFocusHistoryService history,ObjectProvider<NovaFocusAnswer> answer,PublicChatAdmissionGuard admission) {
            return new NovaFocusService(history,answer,admission);
        }
        @Bean(destroyMethod="close") ConversateSessionService sessions(NovaFocusService focus) {
            var s=new ConversateSessionService();ReflectionTestUtils.setField(s,"novaFocus",focus);return s;
        }
        @Bean ClientOwnerKeyResolver owner() {
            var owner=mock(ClientOwnerKeyResolver.class);
            when(owner.ownerKey()).thenReturn("settings-http-fixture-"+UUID.randomUUID());return owner;
        }
        @Bean DisplayConversateController controller(ConversateSessionService sessions,ClientOwnerKeyResolver owner,NovaFocusService focus) {
            var c=new DisplayConversateController(sessions,owner,new InterviewDemoPublicAddress(),Clock.systemUTC());
            ReflectionTestUtils.setField(c,"phoneTestEnabled",true);ReflectionTestUtils.setField(c,"novaFocus",focus);return c;
        }
    }

    @Test void actualMvcSaveReadPreservesPromptScriptsFalseAndNullPatchMeaning() throws Exception {
        boolean complete=false;
        try(var context=new AnnotationConfigWebApplicationContext()) {
            var environment=new MockEnvironment() {
                @Override public Map<String,Object> getSystemProperties(){return Map.of();}
                @Override public Map<String,Object> getSystemEnvironment(){return Map.of();}
            };
            environment.withProperty("conversate.display.phone-test-enabled","true");
            context.setEnvironment(environment);
            context.setServletContext(new MockServletContext());
            context.register(AgentToolOpsConfig.class,Fixture.class);
            // Use the actual conditional mapper factory. Other production tools must remain uninstantiated.
            context.addBeanFactoryPostProcessor(factory->{
                for(String name:factory.getBeanDefinitionNames()) {
                    var definition=factory.getBeanDefinition(name);
                    definition.setLazyInit(true);
                }
            });
            context.refresh();mapper=context.getBean(ObjectMapper.class);
            model=context.getBean(NovaFocusAnswer.class);
            guard(mockingDetails(model).isMock(),"Only a mock answer provider is registered");
            guard(context.getBeanNamesForType(ObjectMapper.class).length==1,"Exactly one test-context mapper");
            guard(context.getBean("agentToolObjectMapper")==mapper,"Actual production mapper bean selected");
            var definition=context.getBeanFactory().getBeanDefinition("agentToolObjectMapper");
            guard("agentToolOpsConfig".equals(definition.getFactoryBeanName()),"Production config factory");
            guard("agentToolObjectMapper".equals(definition.getFactoryMethodName()),"Production factory method");
            guard(ReflectionTestUtils.getField(context.getBean(NovaFocusHistoryService.class),"mapper")==mapper,
                "Persistence shares the selected mapper");
            var converters=context.getBean(RequestMappingHandlerAdapter.class).getMessageConverters();
            var json=converters.stream().filter(MappingJackson2HttpMessageConverter.class::isInstance)
                .map(MappingJackson2HttpMessageConverter.class::cast).toList();
            guard(!json.isEmpty()&&json.stream().allMatch(c->c.getObjectMapper()==mapper),"MVC uses the selected mapper");
            guard(((DriverManagerDataSource)context.getBean(DataSource.class)).getUrl().startsWith("jdbc:h2:mem:settings_http_"),
                "Only the dedicated in-memory datasource");
            mvc=MockMvcBuilders.webAppContextSetup(context).build();
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            state(start.has("assistId")&&start.get("assistId").isTextual(),"Assist field present");
            state(start.has("epoch")&&start.get("epoch").isIntegralNumber(),"Epoch field present");
            state(start.path("focusProducer").asBoolean(),"Fixture owns the producer binding");
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            var initial=read(http("focus/settings/read",connection,200));long version=version(initial);
            String prompt="offline MVC prompt line one\nline two";
            var scripts=mapper.createArrayNode();
            scripts.addObject().put("title","First|title").put("text","paragraph one\n\nparagraph two");
            scripts.addObject().put("title","Second").put("text","last paragraph");
            var patch=mapper.createObjectNode().put("answerPreset","CUSTOM").put("answerInstruction",prompt);
            patch.set("lunaScripts",scripts);
            for(String name:List.of("enabled","recallEnabled","rememberFactsEnabled","lunaEnabled","gestureTriggerEnabled","quickAnswerEnabled","webSearchEnabled"))patch.put(name,false);
            var saved=read(http("focus/settings",save(version,patch),200));equal(version+1,version(saved),"Save advances CAS once");
            var fresh=read(http("focus/settings/read",connection,200));equal(version(saved),version(fresh),"New request reads persisted version");
            assertFields(fresh,prompt,scripts);
            var preserve=mapper.createObjectNode();
            for(String name:List.of("answerInstruction","answerPreset","lunaScripts","lunaEnabled"))preserve.putNull(name);
            var kept=read(http("focus/settings",save(version(fresh),preserve),200));
            var reopened=read(http("focus/settings/read",connection,200));equal(version(kept),version(reopened),"Null-patch new request version");
            assertFields(reopened,prompt,scripts);
            var clear=mapper.createObjectNode().put("answerInstruction","");clear.putArray("lunaScripts");
            var cleared=read(http("focus/settings",save(version(reopened),clear),200));
            var clearedRead=read(http("focus/settings/read",connection,200));equal(version(cleared),version(clearedRead),"Clear stored version");
            assertFields(clearedRead,"",mapper.createArrayNode());
            var bad=mapper.createObjectNode().putNull("enabled");
            http("focus/settings",save(version(clearedRead),bad),400);
            equal(clearedRead,read(http("focus/settings/read",connection,200)),"Primitive null rejects atomically");
            http("focus/settings",save(version(clearedRead),mapper.nullNode()),400);
            equal(clearedRead,read(http("focus/settings/read",connection,200)),"Root null rejects atomically");
            http("focus/settings",save(version,mapper.createObjectNode().put("enabled",true)),409);
            equal(clearedRead,read(http("focus/settings/read",connection,200)),"Stale CAS rejects atomically");
            verifyNoInteractions(model);isolationAssertions++;
            for(var method:AgentToolOpsConfig.class.getDeclaredMethods())
                if(method.isAnnotationPresent(Bean.class)&&!method.getName().equals("agentToolObjectMapper"))
                    guard(!context.getBeanFactory().containsSingleton(method.getName()),"Unused production tool bean remains lazy: "+method.getName());
            guard(!context.getBeanFactory().containsSingleton("manifestValidatorRunner"),"No manifest runner initialized");
            complete=true;
        } finally {
            System.out.println("SETTINGS_HTTP_RESULT={\"complete\":"+complete+",\"contractAssertions\":"+contractAssertions+
                ",\"isolationAssertions\":"+isolationAssertions+",\"requests\":"+requests+
                ",\"mockProviderInvocations\":"+(model==null?0:mockingDetails(model).getInvocations().size())+
                ",\"providerBoundToMock\":"+(model!=null&&mockingDetails(model).isMock())+",\"socketServersStartedByFixture\":0}");
        }
    }

    private ObjectNode save(long version,JsonNode settings) {
        var body=mapper.valueToTree(connection);((ObjectNode)body).put("settingsVersion",version);
        ((ObjectNode)body).set("settings",settings);return (ObjectNode)body;
    }
    private MvcResult http(String route,Object body,int status) throws Exception {
        requests++;
        var request=post("/api/assist/display/"+route).contentType("application/json").accept("application/json")
            .content(mapper.writeValueAsBytes(body)).header("Origin","https://example.test").header("X-Display-Client","1")
            .header("X-Display-Test-Channel","test-"+"c".repeat(32))
            .with(h->{h.setScheme("https");h.setServerName("example.test");h.setServerPort(443);return h;});
        var result=mvc.perform(request).andReturn();equal(status,result.getResponse().getStatus(),"HTTP status for "+route);
        if(status==200)state(result.getResponse().getContentType()!=null&&result.getResponse().getContentType().startsWith("application/json"),"JSON response negotiated");
        return result;
    }
    private JsonNode read(MvcResult result)throws Exception{return mapper.readTree(result.getResponse().getContentAsByteArray());}
    private long version(JsonNode body) {
        state(body.has("settingsVersion")&&body.get("settingsVersion").isIntegralNumber(),"Version field is present/integral");
        return body.get("settingsVersion").longValue();
    }
    private void assertFields(JsonNode body,String prompt,JsonNode scripts) {
        state(body.has("settings")&&body.get("settings").isObject(),"Settings object present");var settings=body.get("settings");
        state(settings.has("answerInstruction")&&settings.get("answerInstruction").isTextual(),"Prompt field present/text");
        equal(prompt,settings.get("answerInstruction").textValue(),"Exact multiline prompt");
        state(settings.has("answerPreset")&&settings.get("answerPreset").isTextual(),"Preset field present/text");
        equal("CUSTOM",settings.get("answerPreset").textValue(),"Preset preserved");
        state(settings.has("lunaScripts")&&settings.get("lunaScripts").isArray(),"Scripts field present/array");
        equal(scripts,settings.get("lunaScripts"),"Exact structured titles/paragraphs");
        for(String name:List.of("enabled","recallEnabled","rememberFactsEnabled","lunaEnabled","gestureTriggerEnabled","quickAnswerEnabled","webSearchEnabled")) {
            state(settings.has(name),"Boolean field present: "+name);
            state(settings.get(name).isBoolean(),"Boolean type: "+name);
            equal(false,settings.get(name).booleanValue(),"Explicit false retained: "+name);
        }
    }
    private void state(boolean value,String label){contractAssertions++;assertTrue(value,label);}
    private void equal(Object expected,Object actual,String label){contractAssertions++;assertEquals(expected,actual,label);}
    private void guard(boolean value,String label){isolationAssertions++;assertTrue(value,label);}
}
