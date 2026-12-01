package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.persistence.EntityManagerFactory;
import org.junit.jupiter.api.*;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.orm.jpa.SharedEntityManagerCreator;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;

class NovaFocusContinuitySettingsTest {
    private static AnnotationConfigApplicationContext context;
    private static NovaFocusHistoryService store;
    private final ObjectMapper mapper=new ObjectMapper();
    private static final String[] KEYS={"waitForUtteranceEnd","followupContextEnabled"};
    @BeforeAll static void start(){context=new AnnotationConfigApplicationContext(NovaFocusHistoryTest.Database.class);store=context.getBean(NovaFocusHistoryService.class);}
    @AfterAll static void stop(){if(context!=null)context.close();}
    private boolean effective(NovaFocusSettings s,String key) throws Exception {
        return (boolean)NovaFocusSettings.class.getMethod(key+"OrDefault").invoke(s);
    }
    private NovaFocusHistoryService reopened(){
        var h=new NovaFocusHistoryService(context.getBean(org.springframework.transaction.PlatformTransactionManager.class),mapper,null);
        ReflectionTestUtils.setField(h,"em",SharedEntityManagerCreator.createSharedEntityManager(context.getBean(EntityManagerFactory.class)));return h;
    }
    @Test void legacyDtoDefaultsOnWithoutChangingQuietOrTranscriptPolicy() throws Exception {
        var legacy=NovaFocusSettings.defaults();
        assertEquals(1200,legacy.utteranceQuietMs());
        for(String key:KEYS)assertTrue(effective(legacy,key));
        var raw=(ObjectNode)mapper.valueToTree(legacy);for(String key:KEYS)raw.remove(key);
        var decoded=mapper.treeToValue(raw,NovaFocusSettings.class);
        for(String key:KEYS)assertTrue(effective(decoded,key));
    }
    @Test void explicitOnAndOffRoundTripIndependently() throws Exception {
        for(boolean wait:new boolean[]{false,true})for(boolean follow:new boolean[]{false,true}){
            var raw=(ObjectNode)mapper.valueToTree(NovaFocusSettings.defaults());
            raw.put(KEYS[0],wait).put(KEYS[1],follow);
            var decoded=mapper.readValue(mapper.writeValueAsString(raw),NovaFocusSettings.class);
            assertEquals(wait,effective(decoded,KEYS[0]));assertEquals(follow,effective(decoded,KEYS[1]));
            assertEquals(1200,decoded.utteranceQuietMs());
        }
    }
    @Test void saveReloadAndLegacyDtoOmissionPreserveOff() throws Exception {
        String owner=UUID.randomUUID().toString(),channel="continuity";
        var initial=store.settings(owner,channel);
        var node=(ObjectNode)mapper.valueToTree(initial.settings());
        node.put(KEYS[0],false).put(KEYS[1],false).put("utteranceQuietMs",4000);
        store.settings(owner,channel,initial.settingsVersion(),mapper.treeToValue(node,NovaFocusSettings.class));
        var off=reopened().settings(owner,channel);
        for(String key:KEYS)assertFalse(effective(off.settings(),key));
        node=(ObjectNode)mapper.valueToTree(off.settings());for(String key:KEYS)node.remove(key);
        store.settings(owner,channel,off.settingsVersion(),mapper.treeToValue(node,NovaFocusSettings.class));
        var read=reopened().settings(owner,channel);
        for(String key:KEYS)assertFalse(effective(read.settings(),key));
        assertEquals(4000,read.settings().utteranceQuietMs());
        for(String key:KEYS)node.put(key,true);
        store.settings(owner,channel,read.settingsVersion(),mapper.treeToValue(node,NovaFocusSettings.class));
        for(String key:KEYS)assertTrue(effective(reopened().settings(owner,channel).settings(),key));
        assertEquals(4000,reopened().settings(owner,channel).settings().utteranceQuietMs());
    }
    @Test void nullPatchPreservesOffAndMigrationCopyPreservesBothFlags() throws Exception {
        String owner=UUID.randomUUID().toString(),channel="continuity-patch";
        var initial=store.settings(owner,channel);
        var raw=(ObjectNode)mapper.valueToTree(initial.settings());
        raw.put(KEYS[0],false).put(KEYS[1],false).put("utteranceQuietMs",3000);
        store.settings(owner,channel,initial.settingsVersion(),mapper.treeToValue(raw,NovaFocusSettings.class));
        var saved=store.settings(owner,channel);
        var patch=mapper.createObjectNode();for(String key:KEYS)patch.putNull(key);
        store.settingsPatch(owner,channel,saved.settingsVersion(),patch);
        var current=reopened().settings(owner,channel);
        for(String key:KEYS)assertFalse(effective(current.settings(),key));
        var legacy=(ObjectNode)mapper.valueToTree(current.settings());legacy.put("wakeListenTimeoutMs",8000);legacy.remove("wakeListenTimeoutExplicit");
        var em=context.getBean(EntityManagerFactory.class).createEntityManager();
        try{em.getTransaction().begin();em.find(NovaFocusProfile.class,NovaFocusHistoryService.scope(owner,channel)).setSettingsJson(mapper.writeValueAsString(legacy));em.getTransaction().commit();}finally{em.close();}
        var migrated=reopened().settings(owner,channel).settings();
        assertEquals(12000,migrated.wakeListenTimeoutMs());
        for(String key:KEYS)assertFalse(effective(migrated,key));
        assertEquals(3000,migrated.utteranceQuietMs());
    }
}
