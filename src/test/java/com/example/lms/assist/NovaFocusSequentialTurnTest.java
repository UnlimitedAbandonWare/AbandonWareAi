package com.example.lms.assist;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

/** Synthetic clock, ASR and image events: no provider, device or profile access. */
class NovaFocusSequentialTurnTest {
 static NovaFocusState state(int quiet,boolean camera){var d=NovaFocusSettings.defaults();var v=new NovaFocusSettings(true,d.wakeWord(),quiet,d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(false,"FOLD_REAR",true),d.cameraWakeWord());var s=new NovaFocusState("sequential-synthetic",v);s.open(0,"fold",camera?"CAMERA":"NOVA");return s;}
 static void speech(NovaFocusState s,String id,int revision,boolean fin,String text,long t){assertTrue(s.input(new ConversateQuestionPolicy.Utterance(id,id,revision,fin,text),t));}
 static NovaFocusState.Command capture(NovaFocusState s,long t){assertNull(s.tick(t));var c=s.pendingCommand(t,1);assertNotNull(c,"explicit photo request must create exactly one capture");assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(c.requestId(),c.captureId(),"phone",t));return c;}
 static void image(NovaFocusState s,NovaFocusState.Command c,String bytes,long t){assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(c.requestId(),c.captureId(),"phone",bytes,"image/jpeg",t));}
 static void answer(NovaFocusState s,NovaFocusState.Request r,String turn,long t){s.accepted(r,turn);s.answer(r,turn,"A synthetic answer that must finish rendering.","ticket-"+turn,t);}
 static void done(NovaFocusState s,String turn,long t){var v=s.view(t);assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),turn,v.answerVersion(),"ticket-"+turn,"first_visible",t));assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),turn,v.answerVersion(),"ticket-"+turn,"presentation_done",t+1));}
 @Test void photoFirstThenPartialFinalAndQuietBecomeOneQuestion(){
  var s=state(4000,true);var c=capture(s,4000);image(s,c,"QUJD",4100);speech(s,"q",0,false,"눈앞 표지",4200);assertNull(s.tick(10000),"interim cannot become a request even after long silence");speech(s,"q",1,true,"눈앞 표지의 핵심을 알려 줘",10100);assertNull(s.tick(14099));var r=s.tick(14100);assertNotNull(r);assertEquals("눈앞 표지의 핵심을 알려 줘",r.question());assertEquals("QUJD",r.imageBase64());assertEquals(c.requestId(),r.requestId());assertNull(s.tick(15000));
 }
 @Test void photoOnlyAutomaticallySummarizesAfterTriggerQuietAndReadyAtThreeFourFiveSeconds(){
  for(int quiet:new int[]{3000,4000,5000}){var s=state(quiet,true);var c=capture(s,quiet);image(s,c,"QUJD",quiet+100);assertNull(s.tick(quiet+101),"photo ready leaves room for speech");assertNull(s.tick(quiet*2L+99));var r=s.tick(quiet*2L+100);assertNotNull(r,"photo-only has an automatic scene question after ready quiet");assertFalse(r.question().isBlank());assertTrue(r.question().contains("장면"));assertEquals("QUJD",r.imageBase64());answer(s,r,"photo"+quiet,quiet*2+101);done(s,"photo"+quiet,quiet*2+102);for(int i=0;i<6;i++){assertNull(s.tick(quiet*3L+i*1000));assertNull(s.pendingCommand(quiet*3L+i*1000,1),"no idle recapture");}}
 }
 @Test void finalSpeechFirstWaitsForImageButDoesNotRestartCompletedVoiceQuiet(){
  var s=state(4000,true);speech(s,"q",1,true,"가격 표시가 읽히는지 알려 줘",10);var c=capture(s,4010);assertNull(s.tick(8000));assertNull(s.tick(8999));image(s,c,"REVG",9000);var r=s.tick(9001);assertNotNull(r);assertEquals("가격 표시가 읽히는지 알려 줘",r.question());assertEquals("REVG",r.imageBase64());
 }
 @Test void finalBeforeLatePartialCannotReopenOrChangeCommittedQuestion(){
  var s=state(3000,true);speech(s,"q",2,true,"확정 질문",0);var c=capture(s,3000);image(s,c,"QUJD",3010);speech(s,"q",1,false,"이전 중간 문장",3020);var r=s.tick(6010);assertNotNull(r);assertEquals("확정 질문",r.question());speech(s,"q",3,true,"늦은 수정",6020);assertNull(s.tick(10000));assertEquals("확정 질문",r.question());
 }
 @Test void modelCompletionDoesNotReleaseNextSpeechBeforeRealPresentationDone(){
  var s=state(4000,false);speech(s,"a",1,true,"첫 번째 질문",0);var a=s.tick(4000);assertNotNull(a);speech(s,"b",0,false,"다음",4100);answer(s,a,"a",4200);speech(s,"b",1,true,"다음 질문을 보존해",4300);assertNull(s.tick(10000),"model done is not rendering done");assertEquals("",s.view(10000).draftText(),"buffered next speech must not appear as current-turn input");var v=s.view(10000);assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),"a",v.answerVersion(),"ticket-a","first_visible",10001));assertNull(s.tick(10002),"first visible is not all text shown");done(s,"a",10003);var b=s.tick(10005);assertNotNull(b);assertEquals("다음 질문을 보존해",b.question());assertNotEquals(a.requestId(),b.requestId());
 }
 @Test void renderingTimeoutNeverPretendsOutputFinishedAndReceiptCanRecover(){
  var s=state(3000,false);speech(s,"a",1,true,"첫 질문",0);var a=s.tick(3000);answer(s,a,"a",3010);speech(s,"b",1,true,"두 번째 질문",3020);assertNull(s.tick(200000),"TTL cannot unlock output");assertEquals("presentation_unconfirmed",s.view(200000).reason());done(s,"a",200001);assertNotNull(s.tick(200003),"a real delayed receipt releases the buffered turn");
 }
 @Test void quietSeparatedSpeechDuringGenerationAndRenderingUsesDistinctNextTurns(){
  var s=state(4000,false);speech(s,"a",1,true,"현재 질문",0);var a=s.tick(4000);speech(s,"b",1,true,"다음 문장 앞부분",4100);assertNull(s.tick(9000));speech(s,"c",1,true,"그다음 이어지는 문장",9100);answer(s,a,"a",9200);speech(s,"d",0,false,"마지막",9300);done(s,"a",14000);var b=s.tick(15000);assertNotNull(b);assertEquals("다음 문장 앞부분",b.question());answer(s,b,"b",15001);done(s,"b",15002);speech(s,"d",1,true,"마지막 세부 질문",15100);assertNull(s.tick(19099));var next=s.tick(19100);assertNotNull(next);assertEquals("그다음 이어지는 문장 마지막 세부 질문",next.question());assertNotEquals(b.requestId(),next.requestId());assertEquals("현재 질문",a.question());
 }
 @Test void repeatedExplicitPhotosWhileWaitingChooseLatestCaptureAndOneAnswer(){
  var s=state(4000,true);var old=capture(s,4000);image(s,old,"QUJD",4010);s.open(4200,"fold","CAMERA");var latest=capture(s,4200);assertNotEquals(old.captureId(),latest.captureId());assertEquals(NovaFocusState.SNAPSHOT_DUPLICATE,s.acceptSnapshot(old.requestId(),old.captureId(),"phone","QUJD","image/jpeg",4210));assertNull(s.tick(8000));image(s,latest,"REVG",8100);assertNull(s.tick(8199));assertNull(s.tick(12099),"latest photo ready starts its photo-only quiet window");var r=s.tick(12100);assertNotNull(r);assertEquals("REVG",r.imageBase64());assertNull(s.tick(13000));assertEquals(2,((Number)s.diagnostics().get("captureAttempts")).intValue());
 }
 @Test void novaAndCloseFenceCaptureAndModelCompletionInsideSameActivation(){
  for(boolean close:new boolean[]{false,true}){var s=state(3000,true);String activation=s.activation();var c=capture(s,3000);s.open(3010,"fold","NOVA");assertEquals(activation,s.activation());assertNull(s.pendingCommand(3010,1));assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(c.requestId(),c.captureId(),"QUJD","image/jpeg",3020));speech(s,"voice",1,true,"음성 전용 질문",3030);var v=s.tick(6030);assertNotNull(v);assertNull(v.imageBase64());if(close)s.close("user_closed");else{s.open(6040,"fold","CAMERA");s.open(6050,"fold","NOVA");}s.answer(v,"stale","늦은 답변","bad-ticket",6060);assertFalse(s.view(6060).answerText().contains("늦은 답변"));}
 }
 @Test void cancelledOrReconnectedCollectionCannotSubmitOldImage(){
  var s=state(4000,true);var c=capture(s,4000);image(s,c,"QUJD",4010);s.suspend("reconnecting");s.sourceNamespace("new-producer");s.resume("resume-ticket",4020);assertNull(s.tick(10000));assertEquals(NovaFocusState.SNAPSHOT_DUPLICATE,s.acceptSnapshot(c.requestId(),c.captureId(),"phone","QUJD","image/jpeg",10001));speech(s,"next",1,true,"재연결 뒤 새 장면 질문",10010);var fresh=capture(s,14010);assertNotEquals(c.captureId(),fresh.captureId());image(s,fresh,"REVG",14020);var r=s.tick(18020);assertNotNull(r);assertEquals("REVG",r.imageBase64());
 }
 @Test void failedPhotoOnlyDoesNotInventASceneOrCallModel(){
  var s=state(3000,true);var c=capture(s,3000);assertTrue(s.failSnapshot(c.requestId(),c.captureId(),"permission_denied",3100));assertNull(s.tick(6100));assertEquals("permission_denied",s.view(6100).reason());assertNull(s.pendingCommand(6100,1));assertTrue(s.view(6100).cameraMode());speech(s,"next",1,true,"실패 뒤 새 질문",6200);assertNotNull(capture(s,9200));
 }
 @Test void novaVoiceAndUnrelatedConversatePolicyRemainImageFree(){
  var s=state(3000,false);speech(s,"v",0,false,"말하는 중",0);assertNull(s.tick(9000));speech(s,"v",1,true,"음성 질문",9010);assertNull(s.tick(12009));var r=s.tick(12010);assertNotNull(r);assertNull(r.imageBase64());assertTrue(r.images().isEmpty());var p=new ConversateQuestionPolicy();assertEquals("PARTIAL",p.acceptForCue(new ConversateQuestionPolicy.Utterance("c","c",0,false,"conversate")).kind());assertEquals("CUE_PENDING",p.acceptForCue(new ConversateQuestionPolicy.Utterance("c","c",1,true,"conversate")).kind());
 }

 @Test void bareCameraHigherFinalRetractionKeepsTheNextQuestionVoiceOnly(){
  for(String correction:new String[]{"일반 질문으로 정정",""}){var s=state(3000,false);speech(s,"wake",1,true,"데빈",0);speech(s,"wake",2,true,correction,100);if(correction.isBlank())speech(s,"q",1,true,"다음 일반 질문",200);var r=s.tick(3200);assertNotNull(r);assertNull(r.imageBase64());assertNull(s.pendingCommand(3200,1));assertFalse(s.view(3200).cameraMode());}
 }
 @Test void staleOrOutOfOrderOutputReceiptsCannotUnlockBufferedSpeech(){
  var s=state(3000,false);speech(s,"a",1,true,"현재 질문",0);var a=s.tick(3000);answer(s,a,"a",3010);speech(s,"b",1,true,"다음 질문",3020);var v=s.view(7000);assertFalse(s.receipt(v.serverInstanceId(),v.activationId(),"a",v.answerVersion(),"ticket-a","presentation_done",7000));assertFalse(s.receipt(v.serverInstanceId(),v.activationId(),"a",v.answerVersion()+1,"ticket-a","first_visible",7001));assertNull(s.tick(7002));done(s,"a",7003);assertNotNull(s.tick(7005));
 }
 @Test void abandonedInterimDuringPhotoCollectionCancelsInsteadOfCreatingDefaultPhotoAnswer(){
  var s=state(3000,true);var c=capture(s,3000);image(s,c,"QUJD",3010);speech(s,"partial",0,false,"아직 말하는 중",3020);assertNull(s.tick(64000));assertEquals("input_unconfirmed",s.view(64000).reason());assertNull(s.tick(70000));assertNull(s.pendingCommand(70000,1));
 }
 @Test void explicitCameraFailureRetainsQuestionForRetryAndNeverSilentlyCallsTextModel(){
  var s=state(3000,true);speech(s,"q",1,true,"확인할 질문",0);var c=capture(s,3000);assertTrue(s.failSnapshot(c.requestId(),c.captureId(),"permission_denied",3010));assertNull(s.tick(3011));assertNull(s.tick(10000));assertEquals("확인할 질문",s.view(10000).questionText());assertTrue(s.view(10000).cameraMode());speech(s,"retry",1,true,"새 사진으로 다시 확인",10100);capture(s,13100);
 }

 @Test void serviceSubmitsLatestQuestionAndFrameTogetherOnlyAfterAllGates() throws Exception {
  try(var f=new ServiceFixture(true)){
   f.time.now=4000;f.service.maintain();var c=f.service.snapshotCommand(f.owner,"assist",1,4000);assertNotNull(c);
   assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,c.requestId(),c.captureId()).get("granted"));
   f.audio("q",0,false,"표지에 적힌",4100);f.time.now=4200;f.service.snapshotResult(f.owner,"assist",1,c.requestId(),c.captureId(),"QUJD","image/jpeg",null);f.service.maintain();assertEquals(0,f.calls.get());
   f.audio("q",1,true,"표지에 적힌 핵심 내용은",4300);f.time.now=8299;f.service.maintain();assertEquals(0,f.calls.get());verify(f.history,never()).accept(anyString(),anyString(),anyString(),anyString(),anyString());
   f.time.now=8300;f.service.maintain();f.awaitCalls(1);f.awaitAnswer();assertEquals(1,f.calls.get());assertTrue(f.questions.get(0).contains("표지에 적힌 핵심 내용은"));assertEquals("QUJD",f.images.get(0));
  }
 }
 @Test void serviceModelDoneKeepsNextTurnBufferedUntilValidatedRenderDone() throws Exception {
  try(var f=new ServiceFixture(false)){
   f.audio("a",1,true,"첫 질문",0);f.time.now=4000;f.service.maintain();f.awaitCalls(1);f.awaitAnswer();
   f.audio("b",1,true,"다음 질문",4100);f.time.now=9000;f.service.maintain();assertEquals(1,f.calls.get());assertEquals("",f.service.view(f.owner,"assist",1).draftText());
   var v=f.service.view(f.owner,"assist",1);assertTrue(f.service.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"first_visible")));f.service.maintain();assertEquals(1,f.calls.get());
   assertTrue(f.service.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"presentation_done")));f.service.maintain();f.awaitCalls(2);f.awaitAnswer();assertEquals(2,f.calls.get());assertEquals("다음 질문",f.questions.get(1));
  }
 }
 @Test void serviceNovaCancelsPhotoCollectionAndNoOldFrameReachesAdapter() throws Exception {
  try(var f=new ServiceFixture(true)){
   f.time.now=4000;f.service.maintain();var c=f.service.snapshotCommand(f.owner,"assist",1,4000);assertNotNull(c);f.service.snapshotClaim(f.owner,"assist",1,c.requestId(),c.captureId());
   f.time.now=4010;f.service.open(f.owner,"assist",1,"fold","NOVA");assertEquals(false,f.service.snapshotResult(f.owner,"assist",1,c.requestId(),c.captureId(),"QUJD","image/jpeg",null).get("accepted"));
   f.audio("v",1,true,"음성 질문",4020);f.time.now=8020;f.service.maintain();f.awaitCalls(1);f.awaitAnswer();assertEquals(1,f.calls.get());assertTrue(f.images.isEmpty());assertEquals("음성 질문",f.questions.get(0));
  }
 }
 static class ServiceTime extends java.time.Clock {volatile long now;public java.time.ZoneId getZone(){return java.time.ZoneOffset.UTC;}public java.time.Clock withZone(java.time.ZoneId z){return this;}public java.time.Instant instant(){return java.time.Instant.ofEpochMilli(now);}}
 static final class ServiceFixture implements AutoCloseable {
  final String owner="a".repeat(64);final ServiceTime time=new ServiceTime();
  final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);final NovaFocusAnswer adapter=mock(NovaFocusAnswer.class);
  final java.util.concurrent.atomic.AtomicInteger calls=new java.util.concurrent.atomic.AtomicInteger();final java.util.List<String> questions=new java.util.concurrent.CopyOnWriteArrayList<>(),images=new java.util.concurrent.CopyOnWriteArrayList<>();final NovaFocusService service;
  ServiceFixture(boolean camera){
   var d=NovaFocusSettings.defaults();var cfg=new NovaFocusSettings(true,d.wakeWord(),4000,d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(false,"FOLD_REAR",true),d.cameraWakeWord());
   when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,cfg));when(history.open(anyString(),anyString())).thenReturn(7L);var seq=new java.util.concurrent.atomic.AtomicInteger();when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenAnswer(c->new NovaFocusHistoryService.Accepted("turn-"+seq.incrementAndGet(),7L,"ACCEPTED",true));when(history.terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString())).thenReturn(true);
   doAnswer(c->{questions.add(c.getArgument(1));String image=c.getArgument(2);if(image!=null)images.add(image);calls.incrementAndGet();return new NovaFocusAnswer.Result(image==null?"A synthetic answer":"SNAPSHOT_USABLE: 1 | ok\nA synthetic scene summary",null);}).when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
   doAnswer(c->{questions.add(c.getArgument(1));java.util.List<NovaFocusState.SnapImage> list=c.getArgument(2);images.add(list.get(0).imageBase64());calls.incrementAndGet();return new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nA synthetic scene summary",null);}).when(adapter).answerResultImages(any(),any(),anyList(),any(),any(),any(),any());
   @SuppressWarnings("unchecked") org.springframework.beans.factory.ObjectProvider<NovaFocusAnswer> provider=mock(org.springframework.beans.factory.ObjectProvider.class);when(provider.getIfAvailable()).thenReturn(adapter);
   service=new NovaFocusService(history,provider,new com.example.lms.api.PublicChatAdmissionGuard(),time);service.attach(owner,"synthetic-sequential-channel","assist",1);service.open(owner,"assist",1,"fold",camera?"CAMERA":"NOVA");
  }
  void audio(String id,int rev,boolean fin,String text,long t){time.now=t;assertTrue(service.audio(owner,"assist",1,new ConversateQuestionPolicy.Utterance(id,id,rev,fin,text)));}
  void awaitCalls(int count)throws Exception{long until=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(3);while(calls.get()<count&&System.nanoTime()<until)Thread.sleep(5);assertEquals(count,calls.get());}
  void awaitAnswer()throws Exception{long until=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(3);while(System.nanoTime()<until){if("ANSWER_READY".equals(service.view(owner,"assist",1).phase())&&!Boolean.TRUE.equals(service.diagnostics(owner,"assist",1).get("busy")))return;Thread.sleep(5);}fail("synthetic worker answer missing");}
  public void close(){service.close();}
 }

 @Test void serviceNovaDuringGenerationCancelsAdapterBeforeNextVoiceTurn() throws Exception {
  try(var f=new ServiceFixture(true)){
   var entered=new java.util.concurrent.CountDownLatch(1);var released=new java.util.concurrent.CountDownLatch(1);
   doAnswer(c->{f.calls.incrementAndGet();if(c.getArgument(2)==null){f.questions.add(c.getArgument(1));return new NovaFocusAnswer.Result("New voice answer",null);}entered.countDown();assertTrue(released.await(3,java.util.concurrent.TimeUnit.SECONDS));return new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nStale photo answer",null);}).when(f.adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
   doAnswer(c->{released.countDown();return null;}).when(f.adapter).cancel(7L);
   try{f.time.now=4000;f.service.maintain();var c=f.service.snapshotCommand(f.owner,"assist",1,4000);assertNotNull(c);f.service.snapshotClaim(f.owner,"assist",1,c.requestId(),c.captureId());f.time.now=4010;f.service.snapshotResult(f.owner,"assist",1,c.requestId(),c.captureId(),"QUJD","image/jpeg",null);f.time.now=8010;f.service.maintain();assertTrue(entered.await(3,java.util.concurrent.TimeUnit.SECONDS));
    f.time.now=8020;f.service.open(f.owner,"assist",1,"fold","NOVA");verify(f.adapter).cancel(7L);f.audio("voice",1,true,"새 음성 질문",8030);
    long until=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(3);while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<until)Thread.sleep(5);
    f.time.now=12030;f.service.maintain();f.awaitCalls(2);f.awaitAnswer();assertFalse(f.service.view(f.owner,"assist",1).answerText().contains("Stale photo"));assertEquals("새 음성 질문",f.questions.get(0));
   }finally{released.countDown();}
  }
 }

 @Test void typedPhotoQuestionAndNewVoiceDuringCaptureRemainSeparateTurns(){
  var s=state(4000,true);s.typed("manual","수동 사진 질문",0);var first=capture(s,4000);image(s,first,"QUJD",4100);speech(s,"voice",1,true,"다음 음성 질문",4200);var a=s.tick(8100);assertNotNull(a);assertEquals("수동 사진 질문",a.question());assertEquals(NovaFocusState.typedRequestId("manual"),a.requestId());answer(s,a,"manual",8101);done(s,"manual",8102);var next=capture(s,8200);image(s,next,"REVG",8300);var b=s.tick(12300);assertNotNull(b);assertEquals("다음 음성 질문",b.question());assertEquals("REVG",b.imageBase64());assertNotEquals(a.requestId(),b.requestId());
 }
 @Test void producerReplacementRequiresAFreshCaptureInsteadOfSubmittingPriorReadyImage(){
  var s=state(4000,true);speech(s,"q",1,true,"현재 사진 질문",0);var old=capture(s,4000);image(s,old,"QUJD",4100);s.sourceNamespace("replacement-producer");assertNull(s.tick(8100),"producer replacement cannot submit the prior frame");var fresh=s.pendingCommand(8100,1);assertNotNull(fresh);assertNotEquals(old.captureId(),fresh.captureId());assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(fresh.requestId(),fresh.captureId(),"phone",8100));image(s,fresh,"REVG",8200);var r=s.tick(12200);assertNotNull(r);assertEquals("현재 사진 질문",r.question());assertEquals("REVG",r.imageBase64());
 }
 @Test void typedFollowUpTurnStartsImmediatelyAfterFirstVisibleAndPresentationDoneReceipts(){
  var s=state(4000,false);s.typed("first","첫 번째 입력 질문",0);var a=s.tick(4000);assertNotNull(a);assertEquals("첫 번째 입력 질문",a.question());answer(s,a,"turn-a",4100);s.typed("second","두 번째 입력 질문",4200);assertNull(s.tick(8000),"output pending holds the buffered typed turn");assertNull(s.tick(9000));var v=s.view(9000);assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),"turn-a",v.answerVersion(),"ticket-turn-a","first_visible",9001));assertNull(s.tick(9002),"first visible alone cannot release the buffered turn");assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),"turn-a",v.answerVersion(),"ticket-turn-a","presentation_done",9003));var b=s.tick(9004);assertNotNull(b,"typed follow-up starts right after both receipts");assertEquals("두 번째 입력 질문",b.question());assertEquals(NovaFocusState.typedRequestId("second"),b.requestId());assertNotEquals(a.requestId(),b.requestId());s.accepted(b,"turn-b");var nv=s.view(9004);assertEquals("THINKING",nv.phase());answer(s,b,"turn-b",9005);var av=s.view(9006);assertEquals("turn-b",av.turnId());assertEquals("두 번째 입력 질문",av.questionText());assertNotEquals(v.turnId(),av.turnId());
 }
}
