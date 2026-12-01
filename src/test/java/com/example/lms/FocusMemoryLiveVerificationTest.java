package com.example.lms;

import com.example.lms.config.FocusMemoryEmbeddingConfig.FocusCloudEmbedding;
import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.boot.test.mock.mockito.SpyBean;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import java.net.CookieManager;
import java.net.URLDecoder;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

/** Explicit opt-in: real configured provider, three calls maximum, isolated H2 and existing HTTP routes. */
@EnabledIfEnvironmentVariable(named="AWX_FOCUS_MEMORY_LIVE", matches="true")
class FocusMemoryLiveVerificationTest extends Phase2ApplicationTestSupport {
    private static final String DATABASE="jdbc:h2:mem:focus-live-"+UUID.randomUUID()+";MODE=MariaDB;DB_CLOSE_DELAY=-1;DATABASE_TO_UPPER=false";
    @SpyBean FocusCloudEmbedding cloud;
    private final String channel="test-"+UUID.randomUUID().toString().replace("-","");
    private final List<Map<String,Object>> requests=new ArrayList<>();

    @DynamicPropertySource static void properties(DynamicPropertyRegistry registry){
        registry.add("spring.datasource.url",()->DATABASE);
        registry.add("server.port",()->System.getenv("AWX_AGENT_PORT"));
        registry.add("management.server.port",()->System.getenv("AWX_AGENT_PORT"));
        registry.add("demo.auth.proto-open",()->"false");
        registry.add("conversate.enabled",()->"true");
        registry.add("conversate.display.enabled",()->"true");
        registry.add("conversate.display.phone-test-enabled",()->"true");
        registry.add("focus.memory.embedding.local-enabled",()->"false");
        registry.add("focus.memory.embedding.cloud-enabled",()->"true");
    }

    JsonNode post(HttpClient client,String path,Object body) throws Exception {
        String requestId=UUID.randomUUID().toString();
        var builder=request(path,null).header("Content-Type","application/json")
            .header("Origin",origin()).header("X-Display-Client","1")
            .header("X-Display-Test-Channel",channel).header("X-Request-Id",requestId);
        ((CookieManager)client.cookieHandler().orElseThrow()).getCookieStore().getCookies().stream()
            .filter(c->c.getName().equals("XSRF-TOKEN")).findFirst()
            .ifPresent(c->builder.header("X-XSRF-TOKEN",URLDecoder.decode(c.getValue(),StandardCharsets.UTF_8)));
        var response=client.send(builder.POST(HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(body))).build(),HttpResponse.BodyHandlers.ofString());
        requests.add(Map.of("path",path,"http",response.statusCode(),"requestId",response.headers().firstValue("X-Request-Id").orElse(requestId)));
        assertThat(response.statusCode()).as("focus_live_http_status").isEqualTo(200);
        return mapper.readTree(response.body());
    }

    @Test void threeFactsUseConfiguredCloudAndPinnedRecallOnExistingHttpRoute() throws Exception {
        int leased=Integer.parseInt(System.getenv("AWX_AGENT_PORT"));
        assertThat(leased).isBetween(18200,18399);assertThat(port).isEqualTo(leased);
        Path root=Path.of("").toAbsolutePath().normalize();
        Path output=Path.of(System.getenv("AWX_FOCUS_MEMORY_EVIDENCE")).toAbsolutePath().normalize();
        assertThat(output.startsWith(root.resolve("data/agent-handoff/codex-autonomy"))).isTrue();
        String clientId=UUID.randomUUID().toString().replace("-","");
        var evidence=new LinkedHashMap<String,Object>();evidence.put("verdict","FAIL");
        evidence.put("scope","isolated-full-application-http");evidence.put("providerModel",cloud.fingerprint().split("\\|")[1]);
        clearInvocations(cloud);
        try {
            var client=client();get(client,"/login",null);
            var view=post(client,"/api/assist/display/phone-test",Map.of("epoch",0,"clientId",clientId,"activate",true));
            var identity=new LinkedHashMap<String,Object>();identity.put("assistId",view.path("assistId").asText());
            identity.put("epoch",view.path("epoch").asLong());identity.put("clientId",clientId);
            var store=post(client,"/api/assist/display/focus/settings/read",identity);
            var settings=store.path("settings").deepCopy();
            assertThat(settings.isObject()).as("focus_settings_shape").isTrue();
            ((com.fasterxml.jackson.databind.node.ObjectNode)settings).put("recallEnabled",true).put("rememberFactsEnabled",true);
            // A pinned fact remains authoritative even when its projection is unavailable.
            ((com.fasterxml.jackson.databind.node.ObjectNode)settings).putObject("memory").put("mode","FULL").put("graphMode","OFF").put("embeddingPrefer","LOCAL_ONLY");
            var configure=new LinkedHashMap<String,Object>(identity);configure.put("settingsVersion",store.path("settingsVersion").asLong());configure.put("settings",settings);
            var configured=post(client,"/api/assist/display/focus/settings",configure);
            long consent=configured.path("settingsVersion").asLong();assertThat(consent).isGreaterThan(0);
            String[] facts={"My synthetic verification name is Rowan.","A synthetic plant uses light to turn water and carbon dioxide into sugars.","A synthetic loaf of bread cooled on the kitchen shelf."};
            for(int i=0;i<facts.length;i++){
                if(i==1){
                    ((com.fasterxml.jackson.databind.node.ObjectNode)settings.path("memory")).put("embeddingPrefer","CLOUD_THEN_LOCAL");
                    configure.put("settingsVersion",consent);consent=post(client,"/api/assist/display/focus/settings",configure).path("settingsVersion").asLong();
                }
                var edit=Map.of("sourceId",UUID.randomUUID().toString(),"expectedRevision",0,"consentRevision",consent,"text",facts[i],
                    "entities",List.of("synthetic-fact-"+i),"assertionType","USER_REPORTED","confirmed",true,"tier",i==0?"PINNED":"LOG");
                var save=new LinkedHashMap<String,Object>(identity);save.put("edit",edit);
                assertThat(post(client,"/api/assist/display/focus/memory/save",save).path("indexed").asBoolean()).as("focus_cloud_live_unavailable_no_retry").isEqualTo(i>0);
            }
            var search=new LinkedHashMap<String,Object>(identity);search.put("text","Explain the process of photosynthesis.");
            var result=post(client,"/api/assist/display/focus/memory/search",search);
            evidence.put("retrievalMode",result.path("retrievalMode").asText());evidence.put("pinnedHits",result.path("pinnedHits").asInt());
            evidence.put("status",result.path("status").asText());
            assertThat(result.path("retrievalMode").asText()).isEqualTo("SCOPED_VECTOR");
            assertThat(result.path("pinnedHits").asInt()).isGreaterThanOrEqualTo(1);
            verify(cloud,times(3)).embed(anyString());evidence.put("pinnedProjection","unavailable_local_disabled");evidence.put("verdict","PASS");
        } finally {
            long calls=mockingDetails(cloud).getInvocations().stream().filter(i->i.getMethod().getName().equals("embed")).count();
            evidence.put("embeddingCalls",calls);evidence.put("requests",requests);evidence.put("authStateSaved",false);
            Files.createDirectories(output.getParent());Files.writeString(output,mapper.writerWithDefaultPrettyPrinter().writeValueAsString(evidence));
            assertThat(calls).isLessThanOrEqualTo(3);
        }
    }
}
