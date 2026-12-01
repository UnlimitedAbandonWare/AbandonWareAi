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

/** A stored lens-settings row carries the same strict Patch types as the write path, so a
    hand-edited or older-schema blob with coerced values ("true", 20000.0, "1000") must still
    decode: undecodable top-level fields drop to their defaults while valid fields and
    sttPolicy survive. The write path stays strict. */
class DisplayLensStoredStrictDecodeTest {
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

    @Test void canonicalStoredRowRoundTripsUnchanged() throws Exception {
        try(var context=open()) {
            var blob=mapper.createObjectNode();
            blob.put("transcriptFontPx",30).put("hintFontPx",24)
                .put("transcriptMaxLines",5).put("hintPageLines",6)
                .put("transcriptTtlMs",15_000).put("hintTtlMs",25_000)
                .put("autoPageMs",4_000).put("hintTargetChars",500)
                .put("historyEnabled",false).put("historyWindowMs",60_000)
                .put("historyMaxChars",1_000).put("historyMaxTokens",200)
                .put("topicResetEnabled",false)
                .put("triggerQuietMs",3_000).put("cueCooldownMs",15_000).put("forceAfterMs",240_000);
            var trigger=blob.putObject("autoVoiceTrigger");
            trigger.put("modeEnabled",false).put("hintsEnabled",true).putArray("phrases");
            trigger.put("language","ko").put("hintLines",4).put("hintChars",300).put("preset","general");
            blob.putObject("sttPolicy").put("engine","soniox").put("fallbackAllowed",true).putArray("allowedFallbacks").add("deepgram");
            plant(blob);
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            var display=start.path("testStatus").path("lensDisplay");
            assertEquals(30,display.path("transcriptFontPx").asInt());
            assertEquals(24,display.path("hintFontPx").asInt());
            assertEquals(5,display.path("transcriptMaxLines").asInt());
            assertEquals(6,display.path("hintPageLines").asInt());
            assertEquals(15_000L,display.path("transcriptTtlMs").asLong());
            assertEquals(25_000L,display.path("hintTtlMs").asLong());
            assertEquals(4_000L,display.path("autoPageMs").asLong());
            assertEquals(500,display.path("hintTargetChars").asInt());
            assertFalse(display.path("historyEnabled").asBoolean());
            assertEquals(60_000L,display.path("historyWindowMs").asLong());
            assertEquals(1_000,display.path("historyMaxChars").asInt());
            assertEquals(200,display.path("historyMaxTokens").asInt());
            assertFalse(display.path("topicResetEnabled").asBoolean());
            assertEquals(3_000L,display.path("triggerQuietMs").asLong());
            assertEquals(15_000L,display.path("cueCooldownMs").asLong());
            assertEquals(240_000L,display.path("forceAfterMs").asLong());
            assertEquals("soniox",display.path("sttPolicy").path("engine").asText(),"stored sttPolicy survives a canonical decode");
        }
    }

    @Test void coercedBooleanStoredFieldDropsToDefault() throws Exception {
        try(var context=open()) {
            var blob=mapper.createObjectNode();
            blob.put("historyEnabled","true"); // hand-edited legacy row: string, not a JSON boolean
            blob.put("transcriptFontPx",30);
            plant(blob);
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            var display=start.path("testStatus").path("lensDisplay");
            assertEquals(30,display.path("transcriptFontPx").asInt(),"valid stored field survives a coerced sibling");
            assertTrue(display.path("historyEnabled").asBoolean(),"stored true or the default - never unreadable");
        }
    }

    @Test void coercedNumberStoredFieldsKeepValidSiblings() throws Exception {
        try(var context=open()) {
            var blob=mapper.createObjectNode();
            blob.put("transcriptTtlMs",20_000.0);  // float the strict long reader rejects
            blob.put("hintTargetChars","1000");   // string the strict int reader rejects
            blob.put("transcriptFontPx",30);
            blob.putObject("sttPolicy").put("engine","soniox").put("fallbackAllowed",true).putArray("allowedFallbacks").add("deepgram");
            plant(blob);
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            var display=start.path("testStatus").path("lensDisplay");
            assertEquals(30,display.path("transcriptFontPx").asInt(),"valid stored field survives coerced siblings");
            assertEquals("soniox",display.path("sttPolicy").path("engine").asText(),"stored sttPolicy survives coerced siblings");
            long ttl=display.path("transcriptTtlMs").asLong();
            assertTrue(ttl>=LensDisplayPrefs.MIN_TTL_MS&&ttl<=LensDisplayPrefs.MAX_TTL_MS,"dropped field takes its in-range default");
            int chars=display.path("hintTargetChars").asInt();
            assertTrue(chars>=LensDisplayPrefs.MIN_TARGET_CHARS&&chars<=LensDisplayPrefs.MAX_TARGET_CHARS,"dropped field takes its in-range default");
        }
    }

    @Test void strictWriteStillRejectsCoercedBoolean() throws Exception {
        try(var context=open()) {
            var start=read(http("phone-test",Map.of("clientId","a".repeat(32),"activate",true),200));
            connection=Map.of("assistId",start.get("assistId").textValue(),"epoch",start.get("epoch").longValue(),"clientId","a".repeat(32));
            long version=start.path("testStatus").path("lensSettingsVersion").longValue();
            var bad=mapper.createObjectNode().put("historyEnabled",1);
            var rejected=read(http("relay/lens-settings",lens(version,bad),400));
            assertEquals("invalid_display_request",rejected.path("reason").asText(),"write path stays strict");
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
