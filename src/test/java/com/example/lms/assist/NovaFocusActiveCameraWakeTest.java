package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** An explicit photo command belongs to one uncommitted question, including active Focus. */
class NovaFocusActiveCameraWakeTest {
    static NovaFocusState state(boolean auto,boolean allowed){
        var d=NovaFocusSettings.defaults();
        return new NovaFocusState("server",new NovaFocusSettings(true,d.wakeWord(),1200,d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(auto,"FOLD_REAR",allowed),d.cameraWakeWord()));
    }
    static void say(NovaFocusState s,String id,String text,long now){s.input(new ConversateQuestionPolicy.Utterance(id,id,0,true,text),now);}
    static void finish(NovaFocusState s,NovaFocusState.Request r,String turn,long now){s.accepted(r,turn);s.answer(r,turn,"synthetic answer","ticket",now);var v=s.view(now);assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),turn,v.answerVersion(),"ticket","first_visible",now));assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),turn,v.answerVersion(),"ticket","presentation_done",now+1));}
    static NovaFocusState.Command shot(NovaFocusState s,long now,String question){
        assertNull(s.tick(now));var c=s.pendingCommand(now,1);assertNotNull(c);
        assertEquals(question,s.pendingQuestion().question());assertEquals("camera_wake",c.trigger());assertEquals("FOLD_REAR",c.source());return c;
    }
    static NovaFocusState.Request accept(NovaFocusState s,NovaFocusState.Command c,long now){
        assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(c.requestId(),c.captureId(),"phone",now));
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(c.requestId(),c.captureId(),"phone","QUJD","image/jpeg",now+1));
        var r=s.tick(now+2);assertNotNull(r);assertEquals(c.requestId(),r.requestId());assertEquals("QUJD",r.imageBase64());return r;
    }
    @Test void activeVoiceKeepsModeAndFollowupGetsANewCapture(){
        var s=state(false,true);s.open(0,"fold");say(s,"camera","데빈 손동작을 설명해",100);
        var c=shot(s,1300,"손동작을 설명해");var r=accept(s,c,1310);finish(s,r,"camera-turn",1320);
        say(s,"ordinary","다음 일반 질문",1400);var next=shot(s,2600,"다음 일반 질문");assertNotEquals(c.captureId(),next.captureId());assertNotEquals(c.requestId(),next.requestId());var followup=accept(s,next,2610);assertEquals("다음 일반 질문",followup.question());assertEquals("QUJD",followup.imageBase64());assertNull(s.pendingCommand(2612,1));
    }
    @Test void activeCameraOpenArmsNextQuestionWithoutReplacingAnswerOrActivation(){
        var s=state(false,true);s.open(0,"fold");say(s,"first","첫 질문",0);var first=s.tick(1200);finish(s,first,"first-turn",1210);
        String activation=s.activation();s.open(1220,"fold","CAMERA");s.open(1230,"fold","CAMERA");
        assertEquals(activation,s.activation());assertEquals("synthetic answer",s.view(1230).answerText());assertNull(s.pendingCommand(1230,1));
        say(s,"next","다음 사진 질문",1300);accept(s,shot(s,2500,"다음 사진 질문"),2510);
        assertEquals(1,((Number)s.diagnostics().get("captureAttempts")).intValue());
    }
    @Test void cameraDuringThinkingPreservesCommittedRequest(){
        var s=state(false,true);s.open(0,"fold");say(s,"a","현재 질문",0);var a=s.tick(1200);
        say(s,"b","데빈 새 사진 질문",1300);assertTrue(s.accepts(a));assertNull(s.tick(2500));assertNull(s.pendingCommand(2500,1));
        finish(s,a,"a-turn",2600);shot(s,2601,"새 사진 질문");
    }
    @Test void queuedOrdinaryQuestionCannotStealLaterCameraIntent(){
        var s=state(false,true);s.open(0,"fold");say(s,"a","현재 질문",0);var a=s.tick(1200);
        say(s,"b","대기 일반 질문",1300);say(s,"c","데빈 후속 사진 질문",2700);finish(s,a,"a-turn",2800);
        var b=s.tick(2801);assertNotNull(b);assertEquals("대기 일반 질문",b.question());assertNull(b.imageBase64());assertNull(s.pendingCommand(2801,1));
        finish(s,b,"b-turn",2802);shot(s,3900,"후속 사진 질문");
    }
    @Test void cameraCommandSeparatesAConfirmedDraftEvenBeforeQuietDeadline(){
        var s=state(false,true);s.open(0,"fold");say(s,"a","일반 질문",0);say(s,"b","데빈 사진 질문",100);
        var a=s.tick(1300);assertNotNull(a);assertEquals("일반 질문",a.question());assertNull(a.imageBase64());
        finish(s,a,"a-turn",1301);shot(s,1302,"사진 질문");
    }
    @Test void cameraCommandDoesNotPromoteOrDiscardAnotherInterimDraft(){
        var s=state(false,true);s.open(0,"fold");s.input(new ConversateQuestionPolicy.Utterance("a","a",0,false,"아직 말하는 중"),0);
        say(s,"b","데빈 사진 질문",100);var c=shot(s,1300,"사진 질문");assertEquals("아직 말하는 중",s.view(1300).draftText());
        var b=accept(s,c,1310);finish(s,b,"b-turn",1320);
        s.input(new ConversateQuestionPolicy.Utterance("a","a",1,true,"완료한 일반 질문"),1400);
        var a=s.tick(2600);assertNotNull(a);assertEquals("완료한 일반 질문",a.question());assertNull(a.imageBase64());
    }
    @Test void bareActiveCommandAnalyzesOnePhotoAndKeepsFollowingQuestionFresh(){
        var s=state(false,true);s.open(0,"fold");say(s,"wake","데빈",0);assertNull(s.tick(1199));assertNull(s.pendingCommand(1199,1));assertNull(s.tick(1200));var first=s.pendingCommand(1200,1);assertNotNull(first);assertTrue(s.pendingQuestion().question().contains("장면"));assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(first.requestId(),first.captureId(),"phone",1210));assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(first.requestId(),first.captureId(),"phone","QUJD","image/jpeg",1211));assertNull(s.tick(1212));assertNull(s.tick(2410));var scene=s.tick(2411);assertNotNull(scene);assertEquals("QUJD",scene.imageBase64());finish(s,scene,"scene",2412);assertNull(s.tick(2450));assertNull(s.pendingCommand(2450,1));
        say(s,"question","사진 질문",2500);var followup=shot(s,3700,"사진 질문");assertNotEquals(first.captureId(),followup.captureId());
    }

    @Test void cameraOpenDoesNotAttachToAnAlreadyQueuedOrdinaryQuestion(){
        var s=state(false,true);s.open(0,"fold");say(s,"a","현재 질문",0);var a=s.tick(1200);
        say(s,"b","대기 일반 질문",1300);say(s,"c","또 다른 일반 질문",2700);s.open(2800,"fold","CAMERA");
        say(s,"d","선택한 사진 질문",4000);finish(s,a,"a-turn",4100);
        var b=s.tick(4101);assertNotNull(b);assertEquals("대기 일반 질문",b.question());assertNull(b.imageBase64());finish(s,b,"b-turn",4102);
        var c=s.tick(4103);assertNotNull(c);assertEquals("또 다른 일반 질문",c.question());assertNull(c.imageBase64());finish(s,c,"c-turn",4104);
        shot(s,5200,"선택한 사진 질문");
    }
    @Test void interimCameraWordRetractedByFinalDoesNotCapture(){
        var s=state(false,true);s.open(0,"fold");s.input(new ConversateQuestionPolicy.Utterance("a","a",0,false,"데빈 질문"),0);
        s.input(new ConversateQuestionPolicy.Utterance("a","a",1,true,"일반 질문"),100);
        var r=s.tick(1300);assertNotNull(r);assertEquals("일반 질문",r.question());assertNull(r.imageBase64());
    }
    @Test void ordinaryMentionAndDefaultOrdinaryInputDoNotCapture(){
        var s=state(false,true);s.open(0,"fold");say(s,"a","어제 데빈한테 물어봤어",0);
        var r=s.tick(1200);assertNotNull(r);assertEquals("어제 데빈한테 물어봤어",r.question());assertNull(r.imageBase64());assertNull(s.pendingCommand(1200,1));
    }
    @Test void deniedActiveCameraStillAnswersTheStrippedQuestion(){
        var s=state(false,false);s.open(0,"fold");say(s,"a","데빈 사진 질문",0);
        var r=s.tick(1200);assertNotNull(r);assertEquals("사진 질문",r.question());assertNull(r.imageBase64());assertNull(s.pendingCommand(1200,1));
    }
    @Test void cameraFailurePreservesQuestionAndNextQuestionGetsANewCapture(){
        var s=state(false,true);s.open(0,"fold");say(s,"a","데빈 사진 질문",0);var c=shot(s,1200,"사진 질문");
        assertTrue(s.failSnapshot(c.requestId(),c.captureId(),"permission_denied",1210));assertNull(s.tick(1211));assertEquals("사진 질문",s.view(1211).questionText());assertEquals("permission_denied",s.view(1211).reason());assertFalse(s.inFlight());
        say(s,"b","일반 질문",1300);var next=shot(s,2500,"일반 질문");assertNotEquals(c.captureId(),next.captureId());assertNotEquals(c.requestId(),next.requestId());
    }

    @Test void closeEndsModeAndReconnectRequiresAFreshCaptureForTheNextQuestion(){
        for(boolean close:new boolean[]{true,false}){
            var s=state(false,true);s.open(0,"fold");say(s,"a","데빈 사진 질문",0);var c=shot(s,1200,"사진 질문");
            s.claimSnapshot(c.requestId(),c.captureId(),"phone",1210);if(close){s.close("closed");s.open(1220,"fold");}else s.suspend("reconnecting");
            assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(c.requestId(),c.captureId(),"phone","QUJD","image/jpeg",1230));
            say(s,"b","일반 질문",1300);if(close){var b=s.tick(2500);assertNotNull(b);assertNull(b.imageBase64());assertEquals("일반 질문",b.question());}else{var next=shot(s,2500,"일반 질문");assertNotEquals(c.captureId(),next.captureId());var b=accept(s,next,2510);assertEquals("일반 질문",b.question());}
        }
    }
    @Test void duplicateCameraFinalCannotProduceAnotherPhoto(){
        var s=state(false,true);s.open(0,"fold");say(s,"a","데빈 사진 질문",0);var c=shot(s,1200,"사진 질문");var r=accept(s,c,1210);finish(s,r,"a-turn",1220);
        say(s,"a","데빈 사진 질문",1300);assertNull(s.tick(2500));assertNull(s.pendingCommand(2500,1));assertEquals(1,((Number)s.diagnostics().get("captureAttempts")).intValue());
    }
    @Test void autoSnapshotOptInIsPreserved(){
        var s=state(true,true);s.open(0,"fold");say(s,"a","일반 질문",0);assertNull(s.tick(1200));assertEquals("auto",s.pendingCommand(1200,1).trigger());assertTrue(s.settings.snapshotOrDefault().enabled());
    }
    @Test void explicitVoiceOrButtonCameraModeSurvivesSuspendWithoutAnAutomaticPhoto(){
        for(boolean voice:new boolean[]{true,false}){
            var s=state(false,true);s.open(0,"fold");if(voice)say(s,"wake","데빈",10);else s.open(10,"fold","CAMERA");
            s.suspend("reconnecting");s.resume("ticket",20);say(s,"ordinary","일반 질문",30);
            var c=shot(s,1230,"일반 질문");var r=accept(s,c,1240);assertEquals("일반 질문",r.question());assertEquals("QUJD",r.imageBase64());assertNull(s.pendingCommand(1242,1));
        }
    }
    @Test void explicitCameraModeSurvivesProducerChangeWithoutReplayingAPhoto(){
        for(boolean voice:new boolean[]{true,false}){
            var s=state(false,true);s.open(0,"fold");if(voice)say(s,"wake","데빈",10);else s.open(10,"fold","CAMERA");
            s.sourceNamespace("new-epoch");say(s,"ordinary","일반 질문",30);
            var c=shot(s,1230,"일반 질문");var r=accept(s,c,1240);assertEquals("일반 질문",r.question());assertEquals("QUJD",r.imageBase64());assertNull(s.pendingCommand(1242,1));
        }
    }
}
