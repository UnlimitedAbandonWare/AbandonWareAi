package com.example.lms.assist;

import com.example.lms.service.ChatHistoryService;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.orm.jpa.*;
import org.springframework.orm.jpa.vendor.HibernateJpaVendorAdapter;
import org.springframework.test.util.ReflectionTestUtils;
import java.nio.file.Path;
import java.util.Map;
import java.util.Optional;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** transcriptCorrection.enabled/model/timeoutMs/mode persist through save -> reload -> reopen. */
class NovaFocusCorrectionSettingsTest {
    @TempDir Path temporary;
    private final ObjectMapper mapper=new ObjectMapper();
    record Database(LocalContainerEntityManagerFactoryBean factory,NovaFocusHistoryService history) implements AutoCloseable {
        public void close(){factory.destroy();}
    }
    Database open(String url){
        var source=new DriverManagerDataSource(url,"sa","");
        var factory=new LocalContainerEntityManagerFactoryBean();factory.setDataSource(source);
        factory.setPackagesToScan("com.example.lms");factory.setJpaVendorAdapter(new HibernateJpaVendorAdapter());
        factory.setJpaPropertyMap(Map.of("hibernate.hbm2ddl.auto","update","hibernate.show_sql","false"));
        factory.afterPropertiesSet();
        var existingHistory=mock(ChatHistoryService.class);when(existingHistory.getRollingSummary(anyLong())).thenReturn(Optional.empty());
        var store=new NovaFocusHistoryService(new JpaTransactionManager(factory.getObject()),new ObjectMapper(),existingHistory);
        ReflectionTestUtils.setField(store,"em",SharedEntityManagerCreator.createSharedEntityManager(factory.getObject()));
        return new Database(factory,store);
    }
    private ObjectNode base(){return (ObjectNode)mapper.valueToTree(NovaFocusSettings.defaults());}
    private ObjectNode withCorrection(ObjectNode node,boolean enabled,String model,int timeoutMs,String mode){
        var tc=node.putObject("transcriptCorrection");tc.put("enabled",enabled);tc.put("model",model);tc.put("timeoutMs",timeoutMs);tc.put("mode",mode);return node;
    }
    private String db(String name){return "jdbc:h2:file:"+temporary.resolve(name).toAbsolutePath().toString().replace('\\','/')+";MODE=MariaDB;DATABASE_TO_UPPER=false";}

    @Test void correctionBlockIsAcceptedAndSerialized() throws Exception {
        var value=mapper.treeToValue(withCorrection(base(),true,"gemini-3.8-flash",2000,"FAST"),NovaFocusSettings.class);
        var tc=((ObjectNode)mapper.valueToTree(value)).path("transcriptCorrection");
        assertTrue(tc.path("enabled").asBoolean(false));
        assertEquals("gemini-3.8-flash",tc.path("model").asText());
        assertEquals(2000,tc.path("timeoutMs").asInt());
        assertEquals("FAST",tc.path("mode").asText());
    }
    @Test void fourValuesSurviveSaveReadAndDatabaseReopen() throws Exception {
        String owner="tcorr-owner",channel="tcorr-channel";
        try(var first=open(db("tcorr"))){
            var saved=first.history().settings(owner,channel,0,
                mapper.treeToValue(withCorrection(base(),true,"gemini-3.8-flash",1500,"FAST"),NovaFocusSettings.class));
            assertEquals(1,saved.settingsVersion());
        }
        try(var second=open(db("tcorr"))){
            var stored=second.history().settings(owner,channel);
            assertEquals(1,stored.settingsVersion());
            var tc=((ObjectNode)mapper.valueToTree(stored.settings())).path("transcriptCorrection");
            assertTrue(tc.path("enabled").asBoolean(false));
            assertEquals("gemini-3.8-flash",tc.path("model").asText());
            assertEquals(1500,tc.path("timeoutMs").asInt());
            assertEquals("FAST",tc.path("mode").asText());
        }
    }
    @Test void legacySaveWithoutBlockPreservesStoredValues() throws Exception {
        String owner="tcorr-owner",channel="tcorr-channel";
        try(var db=open(db("tcorr-legacy"))){
            db.history().settings(owner,channel,0,
                mapper.treeToValue(withCorrection(base(),true,"gemini-3.8-flash",2000,"NORMAL"),NovaFocusSettings.class));
            var next=db.history().settings(owner,channel,1,mapper.treeToValue(base(),NovaFocusSettings.class));
            var tc=((ObjectNode)mapper.valueToTree(next.settings())).path("transcriptCorrection");
            assertTrue(tc.path("enabled").asBoolean(false));
            assertEquals("gemini-3.8-flash",tc.path("model").asText());
            assertEquals(2000,tc.path("timeoutMs").asInt());
            assertEquals("NORMAL",tc.path("mode").asText());
        }
    }
    @Test void patchAppliesAndNullPatchPreservesBlock() throws Exception {
        String owner="tcorr-owner",channel="tcorr-channel";
        try(var db=open(db("tcorr-patch"))){
            var patch=mapper.createObjectNode();
            patch.putObject("transcriptCorrection").put("enabled",true).put("model","gemini-3.5-flash-lite").put("timeoutMs",3000).put("mode","NORMAL");
            var saved=db.history().settingsPatch(owner,channel,0,patch);
            var tc=((ObjectNode)mapper.valueToTree(saved.settings())).path("transcriptCorrection");
            assertTrue(tc.path("enabled").asBoolean(false));
            assertEquals("gemini-3.5-flash-lite",tc.path("model").asText());
            var nullPatch=mapper.createObjectNode();nullPatch.putNull("transcriptCorrection");
            var kept=db.history().settingsPatch(owner,channel,saved.settingsVersion(),nullPatch);
            var tc2=((ObjectNode)mapper.valueToTree(kept.settings())).path("transcriptCorrection");
            assertTrue(tc2.path("enabled").asBoolean(false));
            assertEquals("gemini-3.5-flash-lite",tc2.path("model").asText());
            assertEquals(3000,tc2.path("timeoutMs").asInt());
        }
    }
    @Test void timeoutClampsIntoRange() throws Exception {
        var low=base();low.putObject("transcriptCorrection").put("enabled",true).put("timeoutMs",100);
        assertEquals(500,((ObjectNode)mapper.valueToTree(mapper.treeToValue(low,NovaFocusSettings.class)))
            .path("transcriptCorrection").path("timeoutMs").asInt());
        var high=base();high.putObject("transcriptCorrection").put("enabled",true).put("timeoutMs",99999);
        assertEquals(8000,((ObjectNode)mapper.valueToTree(mapper.treeToValue(high,NovaFocusSettings.class)))
            .path("transcriptCorrection").path("timeoutMs").asInt());
    }
    @Test void nonGeminiModelIsRejectedBySave() throws Exception {
        String owner="tcorr-owner",channel="tcorr-channel";
        try(var db=open(db("tcorr-model"))){
            var patch=mapper.createObjectNode();
            patch.putObject("transcriptCorrection").put("enabled",true).put("model","gpt-5.6-luna").put("timeoutMs",2000);
            assertThrows(IllegalArgumentException.class,()->db.history().settingsPatch(owner,channel,0,patch));
            assertEquals(0,db.history().settings(owner,channel).settingsVersion());
        }
    }
}
