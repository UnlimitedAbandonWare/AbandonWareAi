package com.example.lms.assist;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import com.fasterxml.jackson.databind.node.ObjectNode;
class DisplayFourWpNightTest {
  NovaFocusSettings settings(boolean luna,String... aliases)throws Exception{
    var d=NovaFocusSettings.defaults();var base=new NovaFocusSettings(true,d.wakeWord(),1200,20000,12000,d.presentation(),false,false,new NovaFocusSettings.Snapshot(false,"FOLD_REAR",true),null,null,null,null,null,null,null,null,null,null,null,false,luna,null,null);
    ObjectNode node=NovaFocusModelSelectionTest.JSON.valueToTree(base);node.putArray("cameraAliases");for(var a:aliases)node.withArray("cameraAliases").add(a);
    var config=NovaFocusModelSelectionTest.JSON.treeToValue(node,NovaFocusSettings.class);new NovaFocusState("validation",config);return config;
  }
  ConversateQuestionPolicy.Utterance u(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,0,true,text);}
  @Test void aliasesRoundtripAndExplicitFinalOnly()throws Exception{
    var config=settings(false,"대빈","데비인");var json=NovaFocusModelSelectionTest.JSON.writeValueAsString(config);assertTrue(json.contains("대빈"));
    var s=new NovaFocusState("server",config);assertFalse(s.input(u("ordinary","면접 대비를 해야겠다"),0));assertFalse(s.input(u("mention","오늘 대빈 이야기를 들었다"),10));
    assertTrue(s.input(u("call","대빈. 이거 설명"),20));assertNull(s.tick(1220));var c=s.pendingCommand(1220,1);assertNotNull(c);assertEquals("camera_wake",c.trigger());
    assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(c.requestId(),c.captureId(),1230));s.failSnapshot(c.requestId(),c.captureId(),"camera_request_timeout",21230);
    var r=s.tick(21240);assertNotNull(r);assertNull(r.imageBase64());assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(c.requestId(),c.captureId(),"QUJD","image/jpeg",21250));
  }
  @Test void aliasesRejectNormalizationDuplicatesControlsAndCommandCollisions()throws Exception{
    for(var aliases:new String[][]{{"대빈","대빈"},{"노바"},{"루나"},{"클린"},{"데빈"},{"x\u0007y"},{""},{"x".repeat(17)}})assertThrows(Exception.class,()->settings(false,aliases));
  }
  @Test void lunaCannotOpenFromOrdinaryMentionAndRepeatedCallKeepsOpen()throws Exception{
    var s=new NovaFocusState("server",settings(true));assertFalse(s.input(u("mention","오늘 루나"),0));
    assertTrue(s.input(u("one","루나."),10));assertTrue(s.view(10).luna().active());assertEquals("luna_no_scripts",s.view(10).reason());
    s.input(u("two","루나."),20);assertTrue(s.view(20).luna().active());s.input(u("exit","클린"),30);assertFalse(s.view(30).luna().active());
  }
  @Test void lunaSwitchesFromNovaAndDoesNotStartCamera()throws Exception{
    var s=new NovaFocusState("server",settings(true));s.input(u("nova","노바 질문"),0);assertTrue(s.active());s.input(u("luna","루나"),10);
    assertTrue(s.view(10).luna().active());assertFalse(s.active());assertNull(s.pendingCommand(1210,1));assertNull(s.tick(1210));
  }

  @Test void cameraPartialCorrectedToMentionCannotCapture()throws Exception{
    var s=new NovaFocusState("server",settings(false,"대빈"));assertFalse(s.input(new ConversateQuestionPolicy.Utterance("p","p",0,false,"대빈"),0));assertFalse(s.active());
    assertFalse(s.input(new ConversateQuestionPolicy.Utterance("p","p",1,true,"오늘 대빈 이야기를 들었다"),10));assertNull(s.pendingCommand(20000,1));
  }
  @Test void aliasBoundsUnicodeAndExplicitClear()throws Exception{
    assertThrows(Exception.class,()->settings(false,"café","cafe\u0301"));assertThrows(Exception.class,()->settings(false,"a","b","c","d","e","f","g","h","i"));
    var eight=settings(false,"a","b","c","d","e","f","g","h");assertTrue(NovaFocusModelSelectionTest.JSON.writeValueAsString(eight).contains("cameraAliases"));
    var empty=settings(false);assertFalse(new NovaFocusState("server",empty).input(u("no_alias","대빈 질문"),0));
  }
  @Test void serviceVoiceSwitchPreservesLunaAfterCancellingFocus()throws Exception{
    var h=org.mockito.Mockito.mock(NovaFocusHistoryService.class);var config=settings(true);String owner="a".repeat(64);
    org.mockito.Mockito.when(h.settings(owner,"night")).thenReturn(new NovaFocusHistoryService.Settings(1,config));
    org.springframework.beans.factory.ObjectProvider<NovaFocusAnswer> provider=org.mockito.Mockito.mock(org.springframework.beans.factory.ObjectProvider.class);
    try(var service=new NovaFocusService(h,provider,new com.example.lms.api.PublicChatAdmissionGuard(),java.time.Clock.fixed(java.time.Instant.ofEpochMilli(100),java.time.ZoneOffset.UTC))){
      service.attach(owner,"night","assist",1);service.audio(owner,"assist",1,u("nova","노바 질문"));assertTrue(service.view(owner,"assist",1).active());
      assertTrue(service.audio(owner,"assist",1,u("luna","루나")));assertTrue(service.view(owner,"assist",1).luna().active());assertFalse(service.view(owner,"assist",1).active());
      assertFalse(service.audio("foreign","assist",1,u("foreign","클린")));assertTrue(service.view(owner,"assist",1).luna().active());
    }
  }
}
