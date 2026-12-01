package com.example.lms.assist;

import com.example.lms.config.AgentToolOpsConfig;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.persistence.EntityManagerFactory;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.web.MockServletContext;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.support.AnnotationConfigWebApplicationContext;

import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/** A lens-settings blob stored under older/wider ranges must still decode: the read path clamps
    out-of-range values and drops invalid sub-objects, while the write path stays strict. */
class DisplayLensLegacyDecodeTest {
    private ObjectMapper mapper;
    private MockMvc mvc;
    private EntityManagerFactory emf;
    private com.example.lms.web.ClientOwnerKeyResolver owners;
    private Map<String,Object> connection;

    private AnnotationConfigWebApplicationContext open() {
        var context=new AnnotationConfigWebApplicationContext();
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
        mvc=MockMvcBuilders.webAppContextSetup(context).build();
        emf=context.getBean(EntityManagerFactory.class);
        owners=context.getBean(com.example.lms.web.ClientOwnerKeyResolver.class);
        return context;
    }

    @Test void storedOutOfRangeValuesReadBackClamped() throws Exception {
        try(var context=open()) {
            var blob=mapper.createObjectNode();
            blob.put("transcriptFontPx",30);
            blob.put("transcriptTtlMs",150_000); // above today's MAX_TTL_MS - the strict write path rejects it
            blob.put("hintPageLines",20);        // above MAX_HINT_PAGE_LINES
            blob.putObject("sttPolicy").put("engine","soniox").put("fallbackAllowed",true).putArray("allowedFallbacks").add("deepgram");
            plant(blob);
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            var display=start.path("testStatus").path("lensDisplay");
            assertEquals(100_000L,display.path("transcriptTtlMs").asLong(),"out-of-range TTL clamps to MAX_TTL_MS");
            assertEquals(13,display.path("hintPageLines").asInt(),"out-of-range page lines clamp to MAX_HINT_PAGE_LINES");
            assertEquals(30,display.path("transcriptFontPx").asInt(),"in-range stored field is preserved");
            assertEquals("soniox",display.path("sttPolicy").path("engine").asText(),"valid stored sttPolicy is preserved");
        }
    }

    @Test void strictWriteStillRejectsOutOfRange() throws Exception {
        try(var context=open()) {
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            long version=start.path("testStatus").path("lensSettingsVersion").longValue();
            var bad=mapper.createObjectNode().put("transcriptTtlMs",150_000);
            var rejected=read(http("relay/lens-settings",lens(version,bad),400));
            assertEquals("invalid_lens_settings:transcriptTtlMs",rejected.path("reason").asText(),"write path stays strict");
        }
    }

    @Test void corruptAutoVoiceTriggerKeepsStoredSttPolicy() throws Exception {
        try(var context=open()) {
            var blob=mapper.createObjectNode();
            blob.put("transcriptFontPx",30);
            blob.putObject("sttPolicy").put("engine","soniox").put("fallbackAllowed",true).putArray("allowedFallbacks").add("deepgram");
            blob.putObject("autoVoiceTrigger").put("phrases","hey nova"); // corrupt: phrases must be an array
            plant(blob);
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            var display=start.path("testStatus").path("lensDisplay");
            assertEquals("soniox",display.path("sttPolicy").path("engine").asText(),"valid stored sttPolicy survives a corrupt autoVoiceTrigger");
            assertEquals(30,display.path("transcriptFontPx").asInt(),"in-range stored field is preserved");
            var trigger=display.path("autoVoiceTrigger");
            assertFalse(trigger.path("modeEnabled").asBoolean(),"corrupt autoVoiceTrigger falls back to defaults");
            assertEquals(0,trigger.path("phraseCount").asInt());
            assertEquals("ko",trigger.path("language").asText());
            long version=start.path("testStatus").path("lensSettingsVersion").longValue();
            var saved=read(http("relay/lens-settings",lens(version,mapper.createObjectNode().put("transcriptFontPx",28)),200));
            var echo=saved.path("testStatus").path("lensDisplay");
            assertEquals("soniox",echo.path("sttPolicy").path("engine").asText(),"an unrelated save must not drop the stored sttPolicy");
            assertEquals(28,echo.path("transcriptFontPx").asInt());
        }
    }

    /** Writes a blob no strict PATCH could produce, straight into the owner-scoped settings row. */
    private void plant(JsonNode settings) throws Exception {
        var em=emf.createEntityManager();
        try{
            em.getTransaction().begin();
            var row=new NovaFocusProfile();
            String owner=org.apache.commons.codec.digest.DigestUtils.sha256Hex(
                "public-display:"+owners.ownerKey()+":"+"test-"+"d".repeat(32));
            row.setId(NovaFocusHistoryService.scope(owner,"LENS_SETTINGS"));
            row.setOwnerKey(owner);row.setChannel("LENS_SETTINGS");
            row.setSettingsJson(mapper.writeValueAsString(settings));
            row.setSettingsVersion(1);
            em.persist(row);
            em.getTransaction().commit();
        }finally{em.close();}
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
