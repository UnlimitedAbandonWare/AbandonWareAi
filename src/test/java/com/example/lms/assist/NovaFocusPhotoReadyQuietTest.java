package com.example.lms.assist;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
/** Clock-driven real State acceptance. No provider, profile, server or device. */
class NovaFocusPhotoReadyQuietTest {
 static NovaFocusState state(int quiet){var d=NovaFocusSettings.defaults();var s=new NovaFocusState("photo-ready-fixture",new NovaFocusSettings(true,d.wakeWord(),quiet,d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(false,"FOLD_REAR",true),d.cameraWakeWord()));s.open(0,"fold","CAMERA");return s;}
 static NovaFocusState.Command capture(NovaFocusState s,long at){assertNull(s.tick(at));var c=s.pendingCommand(at,1);assertNotNull(c);assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(c.requestId(),c.captureId(),"phone",at));return c;}
 static void ready(NovaFocusState s,NovaFocusState.Command c,String bytes,long at){assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(c.requestId(),c.captureId(),"phone",bytes,"image/jpeg",at));}
 static void speech(NovaFocusState s,String id,int revision,boolean fin,String text,long at){assertTrue(s.input(new ConversateQuestionPolicy.Utterance(id,id,revision,fin,text),at));}
 static void photoOnly(int quiet){
  var s=state(quiet);var c=capture(s,quiet);long at=quiet+100;ready(s,c,"QUJD",at);
  assertNull(s.tick(at+1),"photo ready must leave a quiet window for the wearer to speak");assertNull(s.tick(at+quiet-1),"no automatic request before configured photo-only quiet");
  var r=s.tick(at+quiet);assertNotNull(r);assertEquals("QUJD",r.imageBase64());assertTrue(r.question().contains("장면"));assertTrue(s.view(at+quiet).cameraMode());assertNull(s.tick(at+quiet+1),"one admission only");assertNull(s.pendingCommand(at+quiet+1,1),"no duplicate capture");
 }
 @Test void photoOnlyWaitsThreeSecondsAfterReady(){photoOnly(3000);}
 @Test void photoOnlyWaitsFourSecondsAfterReady(){photoOnly(4000);}
 @Test void photoOnlyWaitsFiveSecondsAfterReady(){photoOnly(5000);}
 @Test void speechArrivingDuringThePhotoWindowWaitsForFinalAndItsOwnQuiet(){
  for(int quiet:new int[]{3000,4000,5000}){var s=state(quiet);var c=capture(s,quiet);long at=quiet+100;ready(s,c,"QUJD",at);long partial=at+quiet-200;assertNull(s.tick(partial-1));speech(s,"q",0,false,"Read this",partial);assertNull(s.tick(at+quiet+1000),"partial cannot dispatch at the photo deadline");long fin=at+quiet+1100;speech(s,"q",1,true,"Read this sign",fin);assertNull(s.tick(fin+quiet-1));var r=s.tick(fin+quiet);assertNotNull(r);assertEquals("Read this sign",r.question());assertEquals("QUJD",r.imageBase64());assertNull(s.tick(fin+quiet+1));}
 }
 @Test void aLatePhotoDoesNotRestartQuietForAnAlreadyFinalVoiceQuestion(){
  for(int quiet:new int[]{3000,4000,5000}){var s=state(quiet);speech(s,"q",1,true,"A completed voice question",0);var c=capture(s,quiet);long at=quiet+9000;assertNull(s.tick(at-1));ready(s,c,"QUJD",at);var r=s.tick(at+1);assertNotNull(r,"voice quiet already elapsed while awaiting photo");assertEquals("A completed voice question",r.question());assertEquals("QUJD",r.imageBase64());}
 }
 @Test void latestExplicitPhotoResetsOnlyThePhotoOnlyReadyWindow(){
  var s=state(4000);var old=capture(s,4000);ready(s,old,"QUJD",4100);assertNull(s.tick(7999));s.open(8000,"fold","CAMERA");var latest=capture(s,8000);assertNotEquals(old.captureId(),latest.captureId());ready(s,latest,"REVG",8100);assertNull(s.tick(8101));assertNull(s.tick(12099));var r=s.tick(12100);assertNotNull(r);assertEquals("REVG",r.imageBase64());assertTrue(r.question().contains("장면"));assertNull(s.tick(12101));
 }
 @Test void closeAndNovaDuringThePhotoWindowFenceTheOldPhoto(){
  for(boolean close:new boolean[]{false,true}){var s=state(4000);var c=capture(s,4000);ready(s,c,"QUJD",4100);assertNull(s.tick(4101));if(close)s.close("user_closed");else s.open(4200,"fold","NOVA");assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(c.requestId(),c.captureId(),"phone","QUJD","image/jpeg",4300));assertNull(s.tick(10000));if(close)assertFalse(s.view(10000).active());else{assertFalse(s.view(10000).cameraMode());speech(s,"voice",1,true,"Voice after Nova",10100);var r=s.tick(14100);assertNotNull(r);assertNull(r.imageBase64());}}
 }
}
