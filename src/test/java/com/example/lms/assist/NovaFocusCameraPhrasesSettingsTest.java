package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic settings only; no user profile, device, database or provider calls. */
class NovaFocusCameraPhrasesSettingsTest {
    private final ObjectMapper mapper=new ObjectMapper();
    private ObjectNode base(){
        ObjectNode node=mapper.valueToTree(NovaFocusSettings.defaults());
        node.put("wakeWord","Nova").put("cameraWakeWord","Devin").put("exitWord","Close").put("lunaWord","Luna");
        return node;
    }
    private NovaFocusSettings decode(ObjectNode node)throws Exception{return mapper.treeToValue(node,NovaFocusSettings.class);}
    @Test void legacySingleCommandAndMissingDefaultSurviveRoundtrip()throws Exception{
        var old=base();old.remove("cameraAliases");old.put("cameraWakeWord","legacy camera");
        assertEquals(List.of("legacy camera"),decode(old).cameraWakeWords());
        assertEquals(List.of("legacy camera"),mapper.readValue(mapper.writeValueAsString(decode(old)),NovaFocusSettings.class).cameraWakeWords());
        old.remove("cameraWakeWord");assertEquals(List.of("\uB370\uBE48"),decode(old).cameraWakeWords());
        old.put("cameraWakeWord","");assertTrue(decode(old).cameraWakeWords().isEmpty());
    }
    @Test void multiplePhrasesNormalizeAndRestoreWithoutChangingThePrimary()throws Exception{
        var node=base();node.putArray("cameraAliases").add(" photo helper ").add("cafe\u0301");
        var value=decode(node);value.validateCameraAliases();
        var restored=mapper.readValue(mapper.writeValueAsString(value),NovaFocusSettings.class);
        assertEquals(List.of("Devin","photo helper","caf\u00e9"),restored.cameraWakeWords());
        node.putArray("cameraAliases");assertEquals(List.of("Devin"),decode(node).cameraWakeWords());
    }
    @Test void invalidEmptyDuplicateAndConflictingPhrasesAreRejected(){
        for(var phrases:List.of(List.of(""),List.of(" "),List.of("photo","PHOTO"),List.of("caf\u00e9","cafe\u0301"),
                List.of("Devin"),List.of("Nova"),List.of("Close"),List.of("Luna"),List.of("x".repeat(17)),
                List.of("ph\toto"),List.of("a","b","c","d","e","f","g","h","i"))){
            assertThrows(Exception.class,()->{var node=base();node.set("cameraAliases",mapper.valueToTree(phrases));decode(node).validateCameraAliases();});
        }
    }
    @Test void multiwordCameraPhrasesDoNotMatchOrdinarySentenceMentions()throws Exception{
        var node=base();node.putArray("cameraAliases").add("photo helper").add("scan helper").add("lens helper");
        String browserFixture=System.getProperty("camera.phrases.browserFixture");
        if(browserFixture!=null){node=(ObjectNode)mapper.readTree(java.nio.file.Files.readString(java.nio.file.Path.of(browserFixture)));assertEquals(3,node.path("cameraAliases").size());}
        for(String phrase:decode(node).cameraWakeWords()){
            assertTrue(NovaWakeMatcher.findCommand("We discussed "+phrase+" yesterday",phrase).isEmpty());
            assertTrue(NovaWakeMatcher.findCommand(phrase+"ness is ordinary text",phrase).isEmpty());
            assertEquals("what is this",NovaWakeMatcher.findCommand(phrase+", what is this",phrase).orElseThrow().question());
        }
    }
}
