package com.example.lms.assist;
import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import java.time.Clock;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class NovaFocusRingExitTest {
 static final String OWNER="a".repeat(64);
 static NovaFocusService service(boolean gesture) throws Exception {
  var history=mock(NovaFocusHistoryService.class);
  var tree=NovaFocusModelSelectionTest.JSON.valueToTree(NovaFocusSettings.defaults());
  ((com.fasterxml.jackson.databind.node.ObjectNode)tree).put("enabled",true).put("gestureTriggerEnabled",gesture);
  var settings=NovaFocusModelSelectionTest.JSON.treeToValue(tree,NovaFocusSettings.class);
  when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,settings));
  when(history.open(anyString(),anyString())).thenReturn(7L);
  @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
  when(provider.getIfAvailable()).thenReturn(mock(NovaFocusAnswer.class));
  var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),Clock.systemUTC());
  service.attach(OWNER,"r1-synthetic","assist",1);return service;
 }
 void checkClose(String kind,boolean gesture)throws Exception{
  try(var s=service(gesture)){
   assertTrue(s.open(OWNER,"assist",1,"fold",kind).active());
   assertEquals(Map.of("accepted",true,"pick","close"),s.gesture(OWNER,"assist",1,"close"));
   var v=s.view(OWNER,"assist",1);assertFalse(v.active());assertEquals(Boolean.FALSE,v.cameraMode());assertEquals("ARMED",v.phase());assertEquals("gesture_closed",v.reason());
  }
 }
 @Test void cameraOffClosesImmediately()throws Exception{checkClose("CAMERA",false);}
 @Test void novaOffClosesImmediately()throws Exception{checkClose("NOVA",false);}
 @Test void cameraOnClosesImmediately()throws Exception{checkClose("CAMERA",true);}
 @Test void novaOnClosesImmediately()throws Exception{checkClose("NOVA",true);}
 @Test void offStillRejectsModeOpeningAndInactiveClose()throws Exception{
  try(var s=service(false)){for(var pick:new String[]{"nova","devin","luna","close"})assertEquals(Map.of("accepted",false,"reason","gesture_trigger_disabled"),s.gesture(OWNER,"assist",1,pick));}
 }
 @Test void wrongOwnerAndEpochCannotCloseTheActiveMode()throws Exception{
  try(var s=service(false)){s.open(OWNER,"assist",1,"fold","CAMERA");
   assertEquals(Map.of("accepted",false,"reason","focus_unavailable"),s.gesture("b".repeat(64),"assist",1,"close"));
   assertEquals(Map.of("accepted",false,"reason","focus_unavailable"),s.gesture(OWNER,"assist",2,"close"));assertTrue(s.view(OWNER,"assist",1).active());}
 }
 @Test void invalidPickCannotCloseTheActiveMode()throws Exception{
  try(var s=service(false)){s.open(OWNER,"assist",1,"fold","CAMERA");assertEquals(Map.of("accepted",false,"reason","gesture_pick_invalid"),s.gesture(OWNER,"assist",1,"close-all"));assertTrue(s.view(OWNER,"assist",1).active());}
 }
}
