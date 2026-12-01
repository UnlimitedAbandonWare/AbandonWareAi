package com.example.lms.assist;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.persistence.EntityManagerFactory;
import org.junit.jupiter.api.*;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.orm.jpa.SharedEntityManagerCreator;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
class NovaFocusWebSearchResetTest {
 static AnnotationConfigApplicationContext context;
 static NovaFocusHistoryService store;
 final ObjectMapper mapper=new ObjectMapper();
 @BeforeAll static void start(){context=new AnnotationConfigApplicationContext(NovaFocusHistoryTest.Database.class);store=context.getBean(NovaFocusHistoryService.class);}
 @AfterAll static void stop(){if(context!=null)context.close();}
 NovaFocusHistoryService fresh(){var h=new NovaFocusHistoryService(context.getBean(org.springframework.transaction.PlatformTransactionManager.class),mapper,null);ReflectionTestUtils.setField(h,"em",SharedEntityManagerCreator.createSharedEntityManager(context.getBean(EntityManagerFactory.class)));return h;}
 NovaFocusHistoryService.Settings seed(String owner,String channel,boolean web){
  var current=store.settings(owner,channel);return store.settingsPatch(owner,channel,current.settingsVersion(),mapper.createObjectNode().put("webSearchEnabled",web));
 }
 @Test void explicitResetClearsTrueAndFalseToInheritedAndSurvivesReopen(){
  for(boolean old:new boolean[]{true,false}){
   String owner=UUID.randomUUID().toString();var before=seed(owner,"own",old);
   ObjectNode expected=mapper.valueToTree(before.settings());expected.putNull("webSearchEnabled");
   var reset=store.settingsPatch(owner,"own",before.settingsVersion(),mapper.createObjectNode().put("resetWebSearchPolicy",true));
   assertNull(reset.settings().webSearchEnabled());assertEquals(before.settingsVersion()+1,reset.settingsVersion());
   assertEquals(expected,mapper.valueToTree(reset.settings()));
   var read=fresh().settings(owner,"own");assertNull(read.settings().webSearchEnabled());assertEquals(expected,mapper.valueToTree(read.settings()));
   assertFalse(((ObjectNode)mapper.valueToTree(read.settings())).has("resetWebSearchPolicy"));
  }
 }
 @Test void existingOmittedAndNullStillPreserveFalseAndResetFalseIsNoOp() throws Exception{
  String owner=UUID.randomUUID().toString();var current=seed(owner,"own",false);
  for(var patch:List.of(mapper.createObjectNode(),mapper.createObjectNode().putNull("webSearchEnabled"))){
   current=store.settingsPatch(owner,"own",current.settingsVersion(),patch);assertEquals(Boolean.FALSE,current.settings().webSearchEnabled());
  }
  var full=(ObjectNode)mapper.valueToTree(current.settings());full.remove("webSearchEnabled");
  current=store.settings(owner,"own",current.settingsVersion(),mapper.treeToValue(full,NovaFocusSettings.class));assertEquals(Boolean.FALSE,current.settings().webSearchEnabled());
  current=store.settingsPatch(owner,"own",current.settingsVersion(),mapper.createObjectNode().put("resetWebSearchPolicy",false));
  assertEquals(Boolean.FALSE,current.settings().webSearchEnabled());
 }
 @Test void resetUsesExistingCasAndOnlyTargetOwnerChannel(){
  String owner=UUID.randomUUID().toString(),other=UUID.randomUUID().toString();
  var target=seed(owner,"own",false);var otherChannel=seed(owner,"other",false);var otherOwner=seed(other,"own",false);
  var reset=store.settingsPatch(owner,"own",target.settingsVersion(),mapper.createObjectNode().put("resetWebSearchPolicy",true));assertNull(reset.settings().webSearchEnabled());
  assertThrows(IllegalArgumentException.class,()->store.settingsPatch(owner,"own",target.settingsVersion(),mapper.createObjectNode().put("webSearchEnabled",true)));
  assertEquals(Boolean.FALSE,fresh().settings(owner,"other").settings().webSearchEnabled());assertEquals(otherChannel.settingsVersion(),fresh().settings(owner,"other").settingsVersion());
  assertEquals(Boolean.FALSE,fresh().settings(other,"own").settings().webSearchEnabled());assertEquals(otherOwner.settingsVersion(),fresh().settings(other,"own").settingsVersion());
 }
 @Test void malformedOrContradictoryResetRejectsWithoutChangingStoredValue(){
  String owner=UUID.randomUUID().toString();var initial=seed(owner,"own",false);
  var patches=List.of(mapper.createObjectNode().putNull("resetWebSearchPolicy"),mapper.createObjectNode().put("resetWebSearchPolicy","true"),mapper.createObjectNode().put("resetWebSearchPolicy",1),mapper.createObjectNode().put("resetWebSearchPolicy",true).put("webSearchEnabled",true));
  for(var patch:patches){assertThrows(IllegalArgumentException.class,()->store.settingsPatch(owner,"own",initial.settingsVersion(),patch));assertEquals(initial.settingsVersion(),fresh().settings(owner,"own").settingsVersion());assertEquals(Boolean.FALSE,fresh().settings(owner,"own").settings().webSearchEnabled());}
 }
}
