package com.example.lms.assist;
import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class GestureOffBoundaryTest {
 static NovaFocusSettings settings(boolean gesture,boolean camera) throws Exception {
  ObjectNode tree=NovaFocusModelSelectionTest.JSON.valueToTree(NovaFocusSettings.defaults());
  tree.put("enabled",true);tree.put("gestureTriggerEnabled",gesture);tree.put("lunaEnabled",true);
  tree.put("answerInstruction","fixture instruction");
  var scripts=tree.putArray("lunaScripts");scripts.addObject().put("title","one").put("text","one");scripts.addObject().put("title","two").put("text","two");
  tree.putObject("snapshot").put("enabled",true).put("source","FOLD_REAR").put("cameraAllowed",camera);
  return NovaFocusModelSelectionTest.JSON.treeToValue(tree,NovaFocusSettings.class);
 }
 @Test void configureOffClearsQueuedPickAndOnNeverReplaysIt() throws Exception {
  for(String pick:List.of("nova","devin","close")){
   var s=new NovaFocusState("boot",settings(true,true));s.queueGesture(pick,100);assertEquals(pick,s.view(100).gesture().pick());
   s.configure(settings(false,true),101);assertNull(s.view(101).gesture().pick());assertFalse(s.view(101).gesture().enabled());
   s.configure(settings(true,true),102);assertNull(s.view(102).gesture().pick());assertEquals(1,s.view(102).gesture().seq());
  }
 }
 @Test void closeDropsQueuedGesture() throws Exception {
  var s=new NovaFocusState("boot",settings(true,true));s.queueGesture("devin",100);s.close("user_stop");assertNull(s.view(101).gesture().pick());
 }
 @Test void allSupportedGesturesAreRejectedWhenMasterOff() throws Exception {
  try(var f=new Fixture(settings(false,true))){
   for(String pick:List.of("nova","devin","close","luna","luna-script-1"))assertEquals(Map.of("accepted",false,"reason","gesture_trigger_disabled"),f.service.gesture(f.owner,"assist",1,pick),pick);
   assertFalse(f.service.view(f.owner,"assist",1).luna().active());
   assertEquals(Map.of("accepted",false,"reason","gesture_pick_invalid"),f.service.gesture(f.owner,"assist",1,"bogus"));
  }
 }
 @Test void lunaSwitchCancelsFocusAndItsCaptureButDoesNotChangeSettings() throws Exception {
  var settings=settings(true,true);
  try(var f=new Fixture(settings)){
   f.service.open(f.owner,"assist",1,"fold","CAMERA");f.service.input(f.owner,"assist",1,"one","question");f.time.now=1200;f.service.maintain();
   assertNotNull(f.service.snapshotCommand(f.owner,"assist",1,1200));
   assertEquals(true,f.service.gesture(f.owner,"assist",1,"luna").get("accepted"));
   var view=f.service.view(f.owner,"assist",1);assertFalse(view.active());assertTrue(view.luna().active());assertNull(f.service.snapshotCommand(f.owner,"assist",1,1200));
   assertEquals(settings,f.service.settings(f.owner,"assist",1).settings());verify(f.answer,never()).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
  }
 }
 @Test void stoppedAndReattachedSlotCannotReplayQueuedPick() throws Exception {
  try(var f=new Fixture(settings(true,true))){f.service.gesture(f.owner,"assist",1,"devin");f.service.detach("assist","user_stop");assertNull(f.service.view(f.owner,"assist",1));f.service.attach(f.owner,"live","next",2);assertNull(f.service.view(f.owner,"next",2).gesture().pick());}
 }
 @Test void delayedGestureOpenCannotReopenAfterOffOrClose() throws Exception {
  for(boolean off:List.of(false,true))try(var f=new Fixture(settings(true,true))){
   f.service.gesture(f.owner,"assist",1,"devin");
   if(off){var disabled=settings(false,true);when(f.history.settings(f.owner,"live",0,disabled)).thenReturn(new NovaFocusHistoryService.Settings(1,disabled));f.service.configure(f.owner,"assist",1,0,disabled);}
   else f.service.close(f.owner,"assist",1,"user_closed");
   var method=org.springframework.util.ReflectionUtils.findMethod(NovaFocusService.class,"open",String.class,String.class,long.class,String.class,String.class,String.class);
   assertThrows(IllegalArgumentException.class,()->{
    if(method==null)f.service.open(f.owner,"assist",1,"fold","CAMERA");
    else try{method.invoke(f.service,f.owner,"assist",1,"fold","CAMERA","gesture-1");}catch(java.lang.reflect.InvocationTargetException e){throw (RuntimeException)e.getCause();}
   });
   assertFalse(f.service.view(f.owner,"assist",1).active());assertNull(f.service.snapshotCommand(f.owner,"assist",1,0));
  }
 }
 @Test void delayedGestureCloseAfterOffIsRejectedButManualCloseStillWorks() throws Exception {
  try(var f=new Fixture(settings(true,true))){
   f.service.open(f.owner,"assist",1,"fold");f.service.gesture(f.owner,"assist",1,"close");var off=settings(false,true);
   when(f.history.settings(f.owner,"live",0,off)).thenReturn(new NovaFocusHistoryService.Settings(1,off));f.service.configure(f.owner,"assist",1,0,off);
   var method=org.springframework.util.ReflectionUtils.findMethod(NovaFocusService.class,"close",String.class,String.class,long.class,String.class,String.class);
   assertThrows(IllegalArgumentException.class,()->{
    if(method==null)f.service.close(f.owner,"assist",1,"user_closed");
    else try{method.invoke(f.service,f.owner,"assist",1,"user_closed","gesture-1");}catch(java.lang.reflect.InvocationTargetException e){throw (RuntimeException)e.getCause();}catch(IllegalAccessException e){throw new AssertionError(e);}
   });
   assertTrue(f.service.view(f.owner,"assist",1).active());f.service.close(f.owner,"assist",1,"user_closed");assertFalse(f.service.view(f.owner,"assist",1).active());
  }
 }
 @Test void oldEpochGestureCannotOpenAfterDeferredHistoryAndReattachOrSuspend() throws Exception {
  for(boolean suspend:List.of(false,true))try(var f=new Fixture(settings(true,true))){
   f.service.gesture(f.owner,"assist",1,"devin");var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
   when(f.history.open(anyString(),anyString())).thenAnswer(c->{entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));return 7L;});
   var worker=Executors.newSingleThreadExecutor();
   try{var result=worker.submit(()->gestureOpen(f));assertTrue(entered.await(3,TimeUnit.SECONDS));
    if(suspend)f.service.suspend(f.owner,"assist",2,"disconnected");else f.service.attach(f.owner,"live","assist",2);
    release.countDown();var failure=assertThrows(ExecutionException.class,()->result.get(3,TimeUnit.SECONDS));assertEquals("focus_session_stale",failure.getCause().getMessage());
    assertFalse(f.service.view(f.owner,"assist",2).active());assertNull(f.service.snapshotCommand(f.owner,"assist",2,0));
   }finally{release.countDown();worker.shutdownNow();}
  }
 }
 static NovaFocusState.View gestureOpen(Fixture f){
  var method=org.springframework.util.ReflectionUtils.findMethod(NovaFocusService.class,"open",String.class,String.class,long.class,String.class,String.class,String.class);
  if(method==null)return f.service.open(f.owner,"assist",1,"fold","CAMERA");
  try{return (NovaFocusState.View)method.invoke(f.service,f.owner,"assist",1,"fold","CAMERA","gesture-1");}catch(java.lang.reflect.InvocationTargetException e){throw (RuntimeException)e.getCause();}catch(IllegalAccessException e){throw new AssertionError(e);}
 }
 @Test void cameraOffAfterAdapterEntryInvalidatesPreProviderPermissionSupplier() throws Exception {
  var on=settings(true,true);var off=settings(true,false);
  try(var f=new Fixture(on)){
   var entered=new CountDownLatch(1);var release=new CountDownLatch(1);var checked=new CountDownLatch(1);var allowed=new java.util.concurrent.atomic.AtomicBoolean(true);
   when(f.answer.answerResult(any(),any(),any(),any(),any(),any(),any(),any())).thenAnswer(c->{assertNotNull(c.getArgument(2));entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));allowed.set(((java.util.function.BooleanSupplier)c.getArgument(6)).getAsBoolean());checked.countDown();throw new CancellationException("focus_request_stale");});
   try{f.service.open(f.owner,"assist",1,"fold","CAMERA");f.service.input(f.owner,"assist",1,"one","question");f.time.now=1200;f.service.maintain();var cmd=f.service.snapshotCommand(f.owner,"assist",1,1200);assertNotNull(cmd);
    f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId());f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),jpeg(),"image/jpeg",null);f.time.now=1300;f.service.maintain();assertTrue(entered.await(3,TimeUnit.SECONDS));
    when(f.history.settings(f.owner,"live",0,off)).thenReturn(new NovaFocusHistoryService.Settings(1,off));f.service.configure(f.owner,"assist",1,0,off);
   }finally{release.countDown();}
   assertTrue(checked.await(3,TimeUnit.SECONDS));assertFalse(allowed.get());
  }
 }
 @Test void gestureAndCameraSettingsSurviveSaveReopenWithPromptModelAndOwnerIsolation() throws Exception {
  try(var context=new org.springframework.context.annotation.AnnotationConfigApplicationContext(NovaFocusHistoryTest.Database.class)){
   var store=context.getBean(NovaFocusHistoryService.class);String owner=UUID.randomUUID().toString();
   for(boolean on:List.of(true,false)){
    var tree=(ObjectNode)NovaFocusModelSelectionTest.JSON.valueToTree(settings(on,false));tree.put("reasoningPreset","STANDARD").put("wakeWord","fixture wake").put("cameraWakeWord","fixture photo").put("exitWord","fixture stop");
    tree.putObject("answerSelection").put("mode","FIXED").put("modelId","llmrouter.gemini-pro").putObject("routing").put("executionTarget","API_ONLY").put("fallbackAllowed",false).putArray("allowedFallbackIds");
    tree.put("lunaEnabled",false);tree.putArray("lunaScripts");tree.putArray("cameraAliases");
    var expected=NovaFocusModelSelectionTest.JSON.treeToValue(tree,NovaFocusSettings.class);var before=store.settings(owner,"roundtrip");store.settings(owner,"roundtrip",before.settingsVersion(),expected);
    var restarted=new NovaFocusHistoryService(context.getBean(org.springframework.transaction.PlatformTransactionManager.class),NovaFocusModelSelectionTest.JSON,null);
    ReflectionTestUtils.setField(restarted,"em",org.springframework.orm.jpa.SharedEntityManagerCreator.createSharedEntityManager(context.getBean(jakarta.persistence.EntityManagerFactory.class)));
    var read=restarted.settings(owner,"roundtrip").settings();assertEquals(expected,read);assertEquals(on,read.gestureTriggerEnabledOrDefault());assertFalse(read.snapshotOrDefault().cameraAllowedOrDefault());
    assertNotEquals(read.wakeWord(),restarted.settings("other-"+owner,"roundtrip").settings().wakeWord());
   }
  }
 }
 @Test void cameraOffBeforeQueuedWorkerSendsQuestionWithoutImage() throws Exception {
  var on=settings(true,true);var off=settings(true,false);
  try(var f=new Fixture(on)){
   var workers=(ExecutorService)ReflectionTestUtils.getField(f.service,"workers");var occupied=new CountDownLatch(2);var release=new CountDownLatch(1);var called=new CountDownLatch(1);
   for(int i=0;i<2;i++)workers.submit(()->{occupied.countDown();try{release.await(5,TimeUnit.SECONDS);}catch(InterruptedException e){Thread.currentThread().interrupt();}});
   assertTrue(occupied.await(3,TimeUnit.SECONDS));
   when(f.answer.answerResult(any(),any(),any(),any(),any(),any(),any(),any())).thenAnswer(c->{assertEquals("question",c.getArgument(1));assertNull(c.getArgument(2));assertNull(c.getArgument(3));called.countDown();return new NovaFocusAnswer.Result("text-only",null);});
   try{
    f.service.open(f.owner,"assist",1,"fold","CAMERA");f.service.input(f.owner,"assist",1,"one","question");f.time.now=1200;f.service.maintain();var cmd=f.service.snapshotCommand(f.owner,"assist",1,1200);assertNotNull(cmd);
    assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId()).get("granted"));
    assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),jpeg(),"image/jpeg",null).get("accepted"));
    f.time.now=1300;f.service.maintain();assertEquals("THINKING",f.service.view(f.owner,"assist",1).phase());
    when(f.history.settings(f.owner,"live",0,off)).thenReturn(new NovaFocusHistoryService.Settings(1,off));f.service.configure(f.owner,"assist",1,0,off);
    assertEquals(on.answerSelectionOrDefault(),off.answerSelectionOrDefault());assertEquals(on.effectiveAnswerInstruction(),off.effectiveAnswerInstruction());
   }finally{release.countDown();}
   assertTrue(called.await(3,TimeUnit.SECONDS),"one text-only fake answer");verify(f.answer,times(1)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());assertNull(f.service.snapshotCommand(f.owner,"assist",1,1300));
  }
 }
 static String jpeg() throws Exception {
  var image=new java.awt.image.BufferedImage(16,16,java.awt.image.BufferedImage.TYPE_INT_RGB);
  for(int y=0;y<16;y++)for(int x=0;x<16;x++)image.setRGB(x,y,((x*17)<<16)|((y*17)<<8)|((x+y)*8));
  var out=new java.io.ByteArrayOutputStream();assertTrue(javax.imageio.ImageIO.write(image,"JPEG",out));return Base64.getEncoder().encodeToString(out.toByteArray());
 }
 static class Time extends Clock {volatile long now;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId z){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}}
 static class Fixture implements AutoCloseable {
  final String owner="a".repeat(64);final Time time=new Time();final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);final NovaFocusAnswer answer=mock(NovaFocusAnswer.class);final NovaFocusService service;
  @SuppressWarnings("unchecked") Fixture(NovaFocusSettings settings){ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);when(provider.getIfAvailable()).thenReturn(answer);when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,settings));when(history.open(anyString(),anyString())).thenReturn(7L);when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Accepted("turn",7L,"ACCEPTED",true));when(history.context(anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Context(List.of(),"",List.of()));service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time);service.attach(owner,"live","assist",1);}
  public void close(){service.close();}
 }
}
