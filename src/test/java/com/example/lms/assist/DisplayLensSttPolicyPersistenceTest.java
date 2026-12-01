package com.example.lms.assist;

import com.example.lms.config.AgentToolOpsConfig;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.web.MockServletContext;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.support.AnnotationConfigWebApplicationContext;

import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/** sttPolicy rides inside the owner-scoped lens-settings JSON blob (same row as LensDisplayPrefs):
    PATCH stores it, testStatus.lensDisplay echoes it, a cache-evicted reread proves DB persistence,
    invalid values are rejected with invalid_stt_policy, and an explicit JSON null clears it. */
class DisplayLensSttPolicyPersistenceTest {
    private ObjectMapper mapper;
    private MockMvc mvc;
    private DisplayConversateController controller;
    private Map<String,Object> connection;

    @Test void sttPolicyPersistsEchoesValidatesAndClears() throws Exception {
        try(var context=new AnnotationConfigWebApplicationContext()) {
            var environment=new MockEnvironment() {
                @Override public Map<String,Object> getSystemProperties(){return Map.of();}
                @Override public Map<String,Object> getSystemEnvironment(){return Map.of();}
            };
            environment.withProperty("conversate.display.phone-test-enabled","true");
            context.setEnvironment(environment);
            context.setServletContext(new MockServletContext());
            context.register(AgentToolOpsConfig.class,NovaFocusSettingsHttpPersistenceTest.Fixture.class);
            context.addBeanFactoryPostProcessor(factory->{
                for(String name:factory.getBeanDefinitionNames())factory.getBeanDefinition(name).setLazyInit(true);
            });
            context.refresh();
            mapper=context.getBean(ObjectMapper.class);
            controller=context.getBean(DisplayConversateController.class);
            mvc=MockMvcBuilders.webAppContextSetup(context).build();

            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            assertFalse(start.path("testStatus").path("lensDisplay").path("sttPolicy").isObject(),"fresh owner has no stored sttPolicy");
            long version=start.path("testStatus").path("lensSettingsVersion").longValue();

            var patch=mapper.createObjectNode();
            patch.putObject("sttPolicy").put("engine","local").put("fallbackAllowed",false).putArray("allowedFallbacks");
            var saved=read(http("relay/lens-settings",lens(version,patch),200));
            var echo=saved.path("testStatus").path("lensDisplay").path("sttPolicy");
            assertEquals("local",echo.path("engine").asText(),"PATCHed sttPolicy is echoed in testStatus.lensDisplay");
            assertFalse(echo.path("fallbackAllowed").asBoolean(true));
            assertTrue(echo.path("allowedFallbacks").isArray()&&echo.path("allowedFallbacks").isEmpty());
            long savedVersion=saved.path("testStatus").path("lensSettingsVersion").longValue();
            assertTrue(savedVersion>version,"CAS version advanced");

            // The value must come back from the persisted JSON blob, not the controller memory cache.
            cache().clear();
            var again=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            var persisted=again.path("testStatus").path("lensDisplay").path("sttPolicy");
            assertEquals("local",persisted.path("engine").asText(),"sttPolicy reread from the persisted JSON blob");

            var bad=mapper.createObjectNode();
            bad.putObject("sttPolicy").put("engine","bogus").put("fallbackAllowed",false).putArray("allowedFallbacks");
            assertEquals("invalid_stt_policy",read(http("relay/lens-settings",lens(savedVersion,bad),400)).path("reason").asText(),
                "unknown engine rejected with a display-safe reason");
            var badLocal=mapper.createObjectNode();
            badLocal.putObject("sttPolicy").put("engine","local").put("fallbackAllowed",true).putArray("allowedFallbacks").add("soniox");
            assertEquals("invalid_stt_policy",read(http("relay/lens-settings",lens(savedVersion,badLocal),400)).path("reason").asText(),
                "local engine with fallbacks rejected");
            var badFallback=mapper.createObjectNode();
            badFallback.putObject("sttPolicy").put("engine","soniox").put("fallbackAllowed",false).putArray("allowedFallbacks").add("deepgram");
            assertEquals("invalid_stt_policy",read(http("relay/lens-settings",lens(savedVersion,badFallback),400)).path("reason").asText(),
                "fallback list without fallbackAllowed rejected");

            var good=mapper.createObjectNode();
            good.putObject("sttPolicy").put("engine","soniox").put("fallbackAllowed",true).putArray("allowedFallbacks").add("deepgram");
            var saved2=read(http("relay/lens-settings",lens(savedVersion,good),200));
            assertEquals("soniox",saved2.path("testStatus").path("lensDisplay").path("sttPolicy").path("engine").asText());
            long saved2Version=saved2.path("testStatus").path("lensSettingsVersion").longValue();

            var clear=mapper.createObjectNode();clear.putNull("sttPolicy");
            var cleared=read(http("relay/lens-settings",lens(saved2Version,clear),200));
            assertTrue(cleared.path("testStatus").path("lensDisplay").path("sttPolicy").isNull(),"explicit null clears the stored policy");
            cache().clear();
            var again2=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            assertTrue(again2.path("testStatus").path("lensDisplay").path("sttPolicy").isNull(),"cleared policy stays cleared after reread");
        }
    }

    @Test void restoreDefaultsKeepsSttPolicy() throws Exception {
        try(var context=new AnnotationConfigWebApplicationContext()) {
            var environment=new MockEnvironment() {
                @Override public Map<String,Object> getSystemProperties(){return Map.of();}
                @Override public Map<String,Object> getSystemEnvironment(){return Map.of();}
            };
            environment.withProperty("conversate.display.phone-test-enabled","true");
            context.setEnvironment(environment);
            context.setServletContext(new MockServletContext());
            context.register(AgentToolOpsConfig.class,NovaFocusSettingsHttpPersistenceTest.Fixture.class);
            context.addBeanFactoryPostProcessor(factory->{
                for(String name:factory.getBeanDefinitionNames())factory.getBeanDefinition(name).setLazyInit(true);
            });
            context.refresh();
            mapper=context.getBean(ObjectMapper.class);
            controller=context.getBean(DisplayConversateController.class);
            mvc=MockMvcBuilders.webAppContextSetup(context).build();

            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            long version=start.path("testStatus").path("lensSettingsVersion").longValue();

            var patch=mapper.createObjectNode();
            patch.putObject("sttPolicy").put("engine","soniox").put("fallbackAllowed",true).putArray("allowedFallbacks").add("deepgram");
            var saved=read(http("relay/lens-settings",lens(version,patch),200));
            long savedVersion=saved.path("testStatus").path("lensSettingsVersion").longValue();

            // Display "restore defaults" resets display fields but must not wipe the separately saved STT policy.
            var reset=lens(savedVersion,mapper.createObjectNode());reset.put("restoreDefaults",true);
            var restored=read(http("relay/lens-settings",reset,200));
            var display=restored.path("testStatus").path("lensDisplay");
            assertEquals(26,display.path("transcriptFontPx").asInt(),"display fields return to factory defaults");
            var echo=display.path("sttPolicy");
            assertEquals("soniox",echo.path("engine").asText(),"restoreDefaults keeps the stored sttPolicy");
            assertTrue(echo.path("fallbackAllowed").asBoolean());
            assertEquals("deepgram",echo.path("allowedFallbacks").path(0).asText());

            cache().clear();
            var again=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            var persisted=again.path("testStatus").path("lensDisplay").path("sttPolicy");
            assertEquals("soniox",persisted.path("engine").asText(),"sttPolicy survives restoreDefaults in the persisted blob");
        }
    }

    @Test void restoreDefaultsKeepsAutoVoiceTrigger() throws Exception {
        try(var context=new AnnotationConfigWebApplicationContext()) {
            var environment=new MockEnvironment() {
                @Override public Map<String,Object> getSystemProperties(){return Map.of();}
                @Override public Map<String,Object> getSystemEnvironment(){return Map.of();}
            };
            environment.withProperty("conversate.display.phone-test-enabled","true");
            context.setEnvironment(environment);
            context.setServletContext(new MockServletContext());
            context.register(AgentToolOpsConfig.class,NovaFocusSettingsHttpPersistenceTest.Fixture.class);
            context.addBeanFactoryPostProcessor(factory->{
                for(String name:factory.getBeanDefinitionNames())factory.getBeanDefinition(name).setLazyInit(true);
            });
            context.refresh();
            mapper=context.getBean(ObjectMapper.class);
            controller=context.getBean(DisplayConversateController.class);
            mvc=MockMvcBuilders.webAppContextSetup(context).build();

            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            long version=start.path("testStatus").path("lensSettingsVersion").longValue();

            var patch=mapper.createObjectNode();
            patch.put("transcriptFontPx",30);
            var av=patch.putObject("autoVoiceTrigger");
            av.put("modeEnabled",true);av.put("hintLines",5);
            av.putArray("phrases").addObject().put("id","p1").put("language","ko").put("text","hey nova");
            var saved=read(http("relay/lens-settings",lens(version,patch),200));
            var avEcho=saved.path("testStatus").path("lensDisplay").path("autoVoiceTrigger");
            assertEquals(1,avEcho.path("phraseCount").asInt(),"typed auto-voice phrase is stored");
            assertEquals(5,avEcho.path("hintLines").asInt());

            // Enabling auto-voice disarms the session (epoch++), so the next request re-reads fresh ids.
            var refresh=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",refresh.get("assistId").textValue(),"epoch",refresh.get("epoch").longValue(),"clientId","a".repeat(32));
            long savedVersion=refresh.path("testStatus").path("lensSettingsVersion").longValue();

            // Display "restore defaults" resets display fields but must not wipe the separately saved auto-voice trigger.
            var reset=lens(savedVersion,mapper.createObjectNode());reset.put("restoreDefaults",true);
            var restored=read(http("relay/lens-settings",reset,200));
            var display=restored.path("testStatus").path("lensDisplay");
            assertEquals(26,display.path("transcriptFontPx").asInt(),"display fields return to factory defaults");
            var echo=display.path("autoVoiceTrigger");
            assertEquals(1,echo.path("phraseCount").asInt(),"restoreDefaults keeps the stored auto-voice phrases");
            assertEquals(5,echo.path("hintLines").asInt(),"restoreDefaults keeps autoVoiceTrigger.hintLines");
            assertTrue(echo.path("modeEnabled").asBoolean(),"restoreDefaults keeps hands-free mode on");

            cache().clear();
            var again=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            var persisted=again.path("testStatus").path("lensDisplay").path("autoVoiceTrigger");
            assertEquals(1,persisted.path("phraseCount").asInt(),"autoVoiceTrigger survives restoreDefaults in the persisted blob");
            assertEquals(5,persisted.path("hintLines").asInt());
            assertTrue(persisted.path("modeEnabled").asBoolean());
        }
    }

    @SuppressWarnings("unchecked") private Map<String,NovaFocusHistoryService.LensSettings> cache() {
        return (Map<String,NovaFocusHistoryService.LensSettings>)ReflectionTestUtils.getField(controller,"lensSettingsCache");
    }
    private ObjectNode lens(long version,JsonNode display) {
        var body=mapper.valueToTree(connection);((ObjectNode)body).put("expectedSettingsVersion",version);
        ((ObjectNode)body).set("display",display);return (ObjectNode)body;
    }
    private MvcResult http(String route,Object body,int status) throws Exception {
        var request=post("/api/assist/display/"+route).contentType("application/json").accept("application/json")
            .content(mapper.writeValueAsBytes(body)).header("Origin","https://example.test").header("X-Display-Client","1")
            .header("X-Display-Test-Channel","test-"+"d".repeat(32))
            .with(h->{h.setScheme("https");h.setServerName("example.test");h.setServerPort(443);return h;});
        var result=mvc.perform(request).andReturn();
        assertEquals(status,result.getResponse().getStatus(),"HTTP status for "+route);
        return result;
    }
    private JsonNode read(MvcResult result) throws Exception {return mapper.readTree(result.getResponse().getContentAsByteArray());}
}
