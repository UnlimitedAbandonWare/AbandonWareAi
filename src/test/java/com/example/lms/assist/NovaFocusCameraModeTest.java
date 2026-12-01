package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Explicit camera mode is a session contract, not a one-photo reservation. Synthetic images only. */
class NovaFocusCameraModeTest {
    static final ObjectMapper JSON=new ObjectMapper();
    static NovaFocusSettings settings(boolean auto,boolean allowed){var d=NovaFocusSettings.defaults();return new NovaFocusSettings(true,d.wakeWord(),1200,d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(auto,"FOLD_REAR",allowed),d.cameraWakeWord());}
    static NovaFocusState state(){return new NovaFocusState("camera-mode-test",settings(false,true));}
    static void say(NovaFocusState s,String id,String text,long now){s.input(new ConversateQuestionPolicy.Utterance(id,id,1,true,text),now);}
    static boolean camera(NovaFocusState s,long now){return JSON.valueToTree(s.view(now)).path("cameraMode").asBoolean(false);}
    static NovaFocusState.Command command(NovaFocusState s,long now,String question){assertNull(s.tick(now));var c=s.pendingCommand(now,1);assertNotNull(c,"admitted camera question needs a fresh capture command");assertEquals(question,s.pendingQuestion().question());return c;}
    static NovaFocusState.Request captured(NovaFocusState s,NovaFocusState.Command c,String image,long now){assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(c.requestId(),c.captureId(),"phone",now));assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(c.requestId(),c.captureId(),"phone",image,"image/jpeg",now+1));var r=s.tick(now+2);assertNotNull(r);assertEquals(image,r.imageBase64());return r;}
    static void answer(NovaFocusState s,NovaFocusState.Request r,String turn,long now){s.accepted(r,turn);s.answer(r,turn,"Synthetic scene summary","ticket",now);var v=s.view(now);assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),turn,v.answerVersion(),"ticket","first_visible",now));assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),turn,v.answerVersion(),"ticket","presentation_done",now+1));}

    @Test void serverViewAndBothTargetProjectionsExposeAcceptedCameraMode(){
        var s=state();say(s,"wake","데빈 장면의 핵심을 설명해",0);
        assertTrue(camera(s,1));assertTrue(JSON.valueToTree(s.view(1).forTarget("fold")).path("cameraMode").asBoolean());assertTrue(JSON.valueToTree(s.view(1).forTarget("lens")).path("cameraMode").asBoolean());
        assertNull(s.pendingCommand(1,1),"mode entry cannot upload before the question quiet gate");
    }
    @Test void oneWakeKeepsCameraAcrossAnswersAndEachFollowupUsesFreshIdentityAndImage(){
        var s=state();say(s,"first","데빈 첫 장면의 핵심을 설명해",0);var a=command(s,1200,"첫 장면의 핵심을 설명해");var first=captured(s,a,"QUJD",1210);answer(s,first,"a",1220);assertTrue(camera(s,1220));
        say(s,"next","지금 보이는 물체의 용도는",1300);var b=command(s,2500,"지금 보이는 물체의 용도는");assertNotEquals(a.captureId(),b.captureId());assertNotEquals(a.requestId(),b.requestId());var next=captured(s,b,"REVG",2510);assertEquals(1,next.images().size());assertEquals("REVG",next.images().get(0).imageBase64());assertNotEquals(first.imageBase64(),next.imageBase64());answer(s,next,"b",2520);assertTrue(camera(s,2520));
        for(long t=2600;t<8000;t+=500){assertNull(s.tick(t));assertNull(s.pendingCommand(t,1));}assertEquals(2,((Number)s.diagnostics().get("captureAttempts")).intValue(),"idle mode must not schedule captures");
    }
    @Test void videoComplaintRemainsTheCurrentPhotoQuestionInsteadOfAUrlDefinitionRequest(){
        var s=state();say(s,"first","데빈 장면을 설명해",0);var a=command(s,1200,"장면을 설명해");answer(s,captured(s,a,"QUJD",1210),"a",1220);
        String correction="URL 용어 설명은 그만하고 눈앞 장면의 핵심을 알려 줘";say(s,"correction",correction,1300);var b=command(s,2500,correction);var r=captured(s,b,"REVG",2510);assertEquals(correction,r.question());assertEquals("REVG",r.imageBase64(),"current correction is paired with its own fresh frame");
    }
    @Test void sameActivationNovaStopsPendingCaptureAndRejectsItsLateImage(){
        var s=state();say(s,"camera","데빈 사진 질문",0);var c=command(s,1200,"사진 질문");assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(c.requestId(),c.captureId(),1300));String activation=s.activation();
        say(s,"nova","노바 음성 질문",1400);assertEquals(activation,s.activation());assertFalse(camera(s,1400));assertNull(s.pendingCommand(1400,1));assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(c.requestId(),c.captureId(),"QUJD","image/jpeg",1450));
        var voice=s.tick(2600);assertNotNull(voice);assertEquals("음성 질문",voice.question());assertNull(voice.imageBase64());assertTrue(voice.images().isEmpty());
    }
    @Test void sameActivationNovaFencesLatePhotoPartialAndFinalAnswer(){
        var s=state();say(s,"camera","데빈 사진 질문",0);var old=captured(s,command(s,1200,"사진 질문"),"QUJD",1210);s.accepted(old,"old-turn");s.foldPartial(old,"old-turn","Old photo partial");String activation=s.activation();
        say(s,"nova","노바 새 음성 질문",1300);assertEquals(activation,s.activation());assertFalse(s.accepts(old));assertFalse(camera(s,1300));s.foldPartial(old,"old-turn","Old photo partial must be ignored");s.answer(old,"old-turn","Stale photo answer","old-ticket",1350);assertFalse(s.view(1350).answerText().contains("Stale photo answer"));
        var voice=s.tick(2500);assertNotNull(voice);assertEquals("새 음성 질문",voice.question());assertNull(voice.imageBase64());answer(s,voice,"voice-turn",2510);assertEquals("voice-turn",s.view(2510).turnId());
    }
    @Test void directNovaOpenSwitchesTheSameActivationWithoutReopeningCamera(){
        var s=state();s.open(0,"fold","CAMERA");String activation=s.activation();assertTrue(camera(s,0));assertNull(s.tick(100));s.open(200,"fold","NOVA");assertEquals(activation,s.activation());assertFalse(camera(s,200));assertNull(s.pendingCommand(200,1));say(s,"voice","음성 질문",300);assertNotNull(s.tick(1500));
    }
    @Test void snapshotAndModelFailurePreserveCameraModeButNeverReuseTheFailedCapture(){
        var s=state();say(s,"first","데빈 첫 사진 질문",0);var a=command(s,1200,"첫 사진 질문");assertTrue(s.failSnapshot(a.requestId(),a.captureId(),"permission_denied",1210));assertNull(s.tick(1211));assertEquals("첫 사진 질문",s.view(1211).questionText());assertTrue(camera(s,1211));assertFalse(s.inFlight());
        say(s,"retry","현재 장면을 다시 확인",1300);var b=command(s,2500,"현재 장면을 다시 확인");assertNotEquals(a.captureId(),b.captureId());var request=captured(s,b,"REVG",2510);s.failed(request,"backend_timeout");assertTrue(camera(s,2520));
        say(s,"next","다시 현재 장면을 설명해",2600);var c=command(s,3800,"다시 현재 장면을 설명해");assertNotEquals(a.captureId(),c.captureId());assertNotEquals(b.captureId(),c.captureId());assertNotEquals(request.requestId(),c.requestId());
    }

    @Test void suspendAndReconnectKeepModeWithoutReplayingAnOldCapture(){
        var s=state();say(s,"first","데빈 사진 질문",0);var c=command(s,1200,"사진 질문");var r=captured(s,c,"QUJD",1210);assertTrue(camera(s,1212));s.suspend("capture_changed");assertFalse(s.accepts(r));s.sourceNamespace("reconnected-capture");s.resume("resume-ticket",1300);assertTrue(camera(s,1300));assertNull(s.pendingCommand(1300,1));assertNull(s.tick(1400));
        say(s,"next","재연결 뒤 현재 장면",1500);var next=command(s,2700,"재연결 뒤 현재 장면");assertNotEquals(c.captureId(),next.captureId());
    }
    @Test void cameraAllowedOffAndCloseStopCommandsAndInvalidateLateImages(){
        var s=state();say(s,"camera","데빈 사진 질문",0);var c=command(s,1200,"사진 질문");s.claimSnapshot(c.requestId(),c.captureId(),1201);s.configure(settings(false,false),1210);assertFalse(camera(s,1210));assertNull(s.pendingCommand(1210,1));assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(c.requestId(),c.captureId(),"QUJD","image/jpeg",1220));s.close("user_closed");assertFalse(camera(s,1230));assertNull(s.pendingCommand(1230,1));
    }
    @Test void interimAndRetractedFinalCameraWordsDoNotLeavePersistentMode(){
        var s=state();s.open(0,"fold");s.input(new ConversateQuestionPolicy.Utterance("revision","revision",0,false,"데빈 사진 질문"),0);assertFalse(camera(s,1));say(s,"revision","일반 질문으로 정정",100);assertFalse(camera(s,101));assertNotNull(s.tick(1300));
        var revised=state();revised.open(0,"fold");say(revised,"r","데빈 사진 질문",0);assertTrue(camera(revised,1));revised.input(new ConversateQuestionPolicy.Utterance("r","r",2,true,"일반 질문으로 정정"),100);assertFalse(camera(revised,101));assertNotNull(revised.tick(1300));
    }
    @Test void novaVoiceRemainsImageFreeEvenWhenLegacyAutomaticSnapshotSettingIsOn(){
        var s=new NovaFocusState("server",settings(true,true));say(s,"nova","노바 음성 질문",0);var r=s.tick(1200);assertNotNull(r);assertFalse(camera(s,1200));assertNull(r.imageBase64());assertNull(s.pendingCommand(1200,1));
    }
    @Test void bareCameraWakeSummarizesOnceThenMaintainsModeWithoutPeriodicUpload(){
        var s=state();say(s,"wake","데빈",0);assertTrue(camera(s,1));assertNull(s.tick(1199));assertNull(s.pendingCommand(1199,1));assertNull(s.tick(1200));var first=s.pendingCommand(1200,1);assertNotNull(first);assertTrue(s.pendingQuestion().question().contains("장면"));assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(first.requestId(),first.captureId(),"phone",1210));assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(first.requestId(),first.captureId(),"phone","QUJD","image/jpeg",1211));assertNull(s.tick(1212));assertNull(s.tick(2410));var scene=s.tick(2411);assertNotNull(scene);assertEquals("QUJD",scene.imageBase64());answer(s,scene,"scene",2412);
        for(long now=2450;now<5000;now+=500){assertNull(s.tick(now));assertNull(s.pendingCommand(now,1));}say(s,"question","지금 장면의 핵심",5100);var followup=command(s,6300,"지금 장면의 핵심");assertNotEquals(first.captureId(),followup.captureId());
    }

    @Test void bareFinalCameraModeSurvivesReconnectBeforeItsFirstQuestion(){
        for(boolean suspend:new boolean[]{true,false}){var s=state();say(s,"wake","데빈",0);assertTrue(camera(s,1));if(suspend){s.suspend("reconnecting");s.resume("ticket",20);}else s.sourceNamespace("new-producer");assertTrue(camera(s,21));assertNull(s.pendingCommand(21,1));assertNull(s.tick(100));say(s,"question","현재 장면",200);command(s,1400,"현재 장면");}
    }
    @Test void existingNovaOpenEndpointWithNullKindSwitchesCurrentCameraSession(){
        var s=state();s.open(0,"fold","CAMERA");String activation=s.activation();s.open(100,"fold",null);assertEquals(activation,s.activation());assertFalse(camera(s,100));assertNull(s.pendingCommand(100,1));
    }
}
