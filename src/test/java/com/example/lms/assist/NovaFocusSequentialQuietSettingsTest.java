package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** DTO-only fixtures; no real profile, provider, camera or turn machine. */
class NovaFocusSequentialQuietSettingsTest {
    private final ObjectMapper mapper=new ObjectMapper();
    private ObjectNode base(){return mapper.valueToTree(NovaFocusSettings.defaults());}
    @Test void legacyQuietAndDefaultRemainUnchanged()throws Exception{
        assertEquals(1200,NovaFocusSettings.defaults().utteranceQuietMs());
        var node=base();node.put("utteranceQuietMs",1300);
        var restored=mapper.readValue(mapper.writeValueAsString(node),NovaFocusSettings.class);
        assertEquals(1300,restored.utteranceQuietMs());
    }
    @Test void threeFourFiveSecondsRoundtripWithBothPhotoSettings()throws Exception{
        for(int quiet:new int[]{3000,4000,5000})for(boolean auto:new boolean[]{false,true}){
            var node=base();node.put("utteranceQuietMs",quiet);node.putObject("snapshot").put("enabled",auto).put("source","FOLD_REAR").put("cameraAllowed",true);
            var restored=mapper.readValue(mapper.writeValueAsString(node),NovaFocusSettings.class);
            assertEquals(quiet,restored.utteranceQuietMs());assertEquals(auto,restored.snapshotOrDefault().enabled());assertTrue(restored.snapshotOrDefault().cameraAllowedOrDefault());
        }
    }
    @Test void exactBrowserSavedFourSecondFixtureUsesExistingSchema()throws Exception{
        String file=System.getProperty("quiet.settings.browserFixture");ObjectNode node;
        if(file!=null)node=(ObjectNode)mapper.readTree(java.nio.file.Files.readString(java.nio.file.Path.of(file)));
        else{node=base();node.put("utteranceQuietMs",4000);node.putObject("snapshot").put("enabled",true).put("source","FOLD_REAR").put("cameraAllowed",true);node.putArray("cameraAliases").add("photo helper").add("scan helper");}
        var restored=mapper.treeToValue(node,NovaFocusSettings.class);
        assertEquals(4000,restored.utteranceQuietMs());assertTrue(restored.snapshotOrDefault().enabled());assertEquals(2,restored.cameraAliases().size());
    }
    @Test void default1200AndSequential4000CoexistWithoutMigrationConflict()throws Exception{
        assertEquals(1200,NovaFocusSettings.defaults().utteranceQuietMs());
        for(int legacy:new int[]{1200,1300}){
            var node=base();node.put("utteranceQuietMs",legacy);
            assertEquals(legacy,mapper.readValue(mapper.writeValueAsString(node),NovaFocusSettings.class).utteranceQuietMs());
        }
        for(int preset:new int[]{3000,4000,5000}){
            var node=base();node.put("utteranceQuietMs",preset);node.putObject("snapshot").put("enabled",true).put("source","FOLD_REAR").put("cameraAllowed",true);
            var restored=mapper.readValue(mapper.writeValueAsString(node),NovaFocusSettings.class);
            assertEquals(preset,restored.utteranceQuietMs());assertTrue(restored.snapshotOrDefault().enabled());
            assertEquals(1200,NovaFocusSettings.defaults().utteranceQuietMs());
        }
    }
}
