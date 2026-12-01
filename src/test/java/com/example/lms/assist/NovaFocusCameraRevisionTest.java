package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Accepted pre-admission revisions can retract their own voice photo intent. */
class NovaFocusCameraRevisionTest {
    static NovaFocusState state(boolean auto){var d=NovaFocusSettings.defaults();var s=new NovaFocusState("server",new NovaFocusSettings(true,d.wakeWord(),1200,d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(auto,"FOLD_REAR",true),d.cameraWakeWord()));s.open(0,"fold");return s;}
    static void say(NovaFocusState s,String id,int revision,String text,long time){s.input(new ConversateQuestionPolicy.Utterance(id,id,revision,true,text),time);}
    static NovaFocusState.Request ordinary(NovaFocusState s,long now,String expected){var r=s.tick(now);assertNotNull(r);assertEquals(expected,r.question());assertNull(r.imageBase64());assertNull(s.pendingCommand(now,1));return r;}
    static NovaFocusState.Command camera(NovaFocusState s,long now,String expected,String trigger){assertNull(s.tick(now));var c=s.pendingCommand(now,1);assertNotNull(c);assertEquals(expected,s.pendingQuestion().question());assertEquals(trigger,c.trigger());return c;}

    @Test void higherFinalRemovingCommandRetractsItsPhotoIntent(){
        var s=state(false);say(s,"a",1,"데빈 사진 질문",0);say(s,"a",2,"일반 질문으로 정정",100);
        ordinary(s,1300,"일반 질문으로 정정");assertEquals(0,((Number)s.diagnostics().get("captureAttempts")).intValue());
    }
    @Test void emptyFinalRetractionCannotArmAnotherOrdinarySource(){
        var s=state(false);say(s,"a",1,"데빈 사진 질문",0);say(s,"a",2,"",100);assertNull(s.tick(1300));
        say(s,"b",1,"다음 일반 질문",1400);ordinary(s,2600,"다음 일반 질문");
    }
    @Test void aCorrectionOfAnotherSourcePreservesTheValidVoiceReservation(){
        var s=state(false);say(s,"wake",1,"데빈",0);say(s,"question",1,"사진 질문",100);say(s,"question",2,"정정한 사진 질문",200);
        camera(s,1400,"정정한 사진 질문","camera_wake");
    }
    @Test void independentCameraButtonIntentSurvivesVoiceCommandRetraction(){
        var s=state(false);s.open(0,"fold","CAMERA");say(s,"a",1,"데빈 사진 질문",100);say(s,"a",2,"일반 문장으로 정정",200);
        camera(s,1400,"일반 문장으로 정정","camera_wake");
    }
    @Test void bareVoiceReservationCanBeRetractedByItsHigherFinal(){
        var s=state(false);say(s,"wake",1,"데빈",0);say(s,"wake",2,"일반 질문으로 정정",100);
        ordinary(s,1300,"일반 질문으로 정정");
    }
    @Test void emptyBareVoiceRetractionDoesNotArmTheFollowingQuestion(){
        var s=state(false);say(s,"wake",1,"데빈",0);say(s,"wake",2,"",100);say(s,"q",1,"다음 일반 질문",200);
        ordinary(s,1400,"다음 일반 질문");
    }
    @Test void autoOptInStillCapturesButNoLongerClaimsAnExplicitCameraWake(){
        var s=state(true);say(s,"a",1,"데빈 사진 질문",0);say(s,"a",2,"일반 질문으로 정정",100);
        camera(s,1300,"일반 질문으로 정정","auto");assertTrue(s.settings.snapshotOrDefault().enabled());
    }
    @Test void staleLowerRevisionCannotRetractANewerCameraCommand(){
        var s=state(false);say(s,"a",2,"데빈 최신 사진 질문",0);say(s,"a",1,"오래된 일반 정정",100);
        camera(s,1200,"최신 사진 질문","camera_wake");
    }
    @Test void correctedFinalCameraQuestionKeepsItsPhotoIntent(){
        var s=state(false);say(s,"a",1,"데빈 초기 사진 질문",0);say(s,"a",2,"데빈 정정한 사진 질문",100);
        camera(s,1300,"정정한 사진 질문","camera_wake");
    }
    @Test void admittedSnapshotRequestRemainsImmutableOnALateRevision(){
        var s=state(false);say(s,"a",1,"데빈 확정한 사진 질문",0);var c=camera(s,1200,"확정한 사진 질문","camera_wake");
        say(s,"a",2,"늦은 일반 정정",1300);assertEquals(c.captureId(),s.pendingCommand(1300,1).captureId());assertEquals(c.requestId(),s.pendingQuestion().requestId());assertEquals("확정한 사진 질문",s.pendingQuestion().question());
    }
    @Test void queuedCameraQuestionRemainsFrozenLikeOtherQueuedQuestions(){
        var s=state(false);say(s,"a",1,"데빈 첫 사진 질문",0);say(s,"b",1,"데빈 다음 사진 질문",100);say(s,"a",2,"대기 후 늦은 일반 정정",200);
        camera(s,1300,"첫 사진 질문","camera_wake");
    }
    @Test void producerChangeDropsUnconfirmedQuestionButKeepsExplicitCameraMode(){
        var s=state(false);say(s,"wake",1,"데빈",0);s.input(new ConversateQuestionPolicy.Utterance("q","q",0,false,"사진 질문 중"),100);
        s.sourceNamespace("new-epoch");say(s,"next",1,"다음 일반 질문",200);camera(s,1400,"다음 일반 질문","camera_wake");assertEquals(1,((Number)s.diagnostics().get("captureAttempts")).intValue());
    }
}
