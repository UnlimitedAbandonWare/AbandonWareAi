package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** 확정된 질문당 단발 촬영 계약: 설정 OFF 0회, 확정 1건 1장, 중복 0회, 지연 폐기, 권한 없는 명령 불가. */
class NovaFocusSnapshotStateTest {
    // Legacy auto-snapshot policy is tested through legacy open; explicit voice NOVA is image-free (CameraModeTest).
    static NovaFocusSettings settings(boolean on,String source){
        var d=NovaFocusSettings.defaults();
        return new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(on,source));
    }
    static NovaFocusState state(boolean on){return state(on,"FOLD_REAR");}
    static NovaFocusState state(boolean on,String source){return new NovaFocusState("server",settings(on,source));}
    ConversateQuestionPolicy.Utterance u(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,0,true,text);}

    @Test void disabledSettingProducesTextOnlyRequest(){
        var s=state(false);s.open(0,"fold");s.input(u("a","질문"),0);
        var r=s.tick(1200);assertNotNull(r);assertNull(r.imageBase64());assertNull(r.imageMediaType());
        assertNull(s.pendingCommand(1200,1));assertEquals("THINKING",s.view(1200).phase());
    }
    @Test void confirmedQuestionIssuesOneCommandAndHoldsGeneration(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);
        assertNull(s.tick(1200));assertEquals("SNAPSHOT",s.view(1200).phase());
        var cmd=s.pendingCommand(1200,7);assertNotNull(cmd);assertEquals("snapshot",cmd.kind());
        assertEquals("server",cmd.serverInstanceId());assertEquals("FOLD_REAR",cmd.source());
        assertFalse(cmd.claimed());assertTrue(cmd.expiresInMs()>0&&cmd.expiresInMs()<=NovaFocusState.SNAPSHOT_TIMEOUT_MS);
        assertEquals(7,cmd.settingsVersion());
        var again=s.pendingCommand(1300,7);assertEquals(cmd.captureId(),again.captureId());assertNull(s.tick(1300));
        assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),1300));
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1400));
        var request=s.tick(1400);assertNotNull(request);assertEquals("QUJD",request.imageBase64());assertEquals("image/jpeg",request.imageMediaType());
        assertEquals("질문",request.question());assertNull(s.pendingCommand(1400,7));
    }
    @Test void wakeOnlyAndInterimNeverCapture(){
        var s=state(true);s.input(u("a","노바"),0);
        assertNull(s.tick(4000));assertNull(s.pendingCommand(4000,1));
        s.input(new ConversateQuestionPolicy.Utterance("a","a",1,false,"노바"),4100);
        assertNull(s.pendingCommand(5000,1));
        s.input(new ConversateQuestionPolicy.Utterance("a","a",2,true,"노바"),5100);
        assertNull(s.tick(6400));assertNull(s.pendingCommand(6400,1));
    }
    @Test void duplicateResultIsIdempotentAndDoesNotRegenerate(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),1250);
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1300));
        assertEquals(NovaFocusState.SNAPSHOT_DUPLICATE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1400));
        var request=s.tick(1400);assertNotNull(request);assertEquals("QUJD",request.imageBase64());
        assertNull(s.tick(1500));
        assertEquals(1,s.diagnostics().get("capturesCompleted"));assertEquals(1,s.diagnostics().get("duplicateSuppressed"));
    }
    @Test void conflictingImageForSameCaptureIsRejected(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),1250);
        s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1300);
        assertThrows(IllegalArgumentException.class,()->s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"REVG","image/jpeg",1400));
    }
    @Test void timeoutPreservesQuestionAndRejectsLatePhoto(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);var cmd=s.pendingCommand(1200,1);
        assertNull(s.tick(1200+NovaFocusState.SNAPSHOT_TIMEOUT_MS));assertEquals("질문",s.view(16300).questionText());assertEquals("WAITING",s.view(16300).phase());assertEquals("snapshot_timeout",s.view(16300).reason());assertFalse(s.inFlight());
        assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",16300));s.input(u("b","다음 질문"),17100);assertNull(s.tick(18300));var next=s.pendingCommand(18300,1);assertNotNull(next);assertNotEquals(cmd.captureId(),next.captureId());assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",18400));
    }

    @Test void claimIsIdempotentAndScopedToPendingCapture(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        assertEquals(NovaFocusState.CLAIM_REJECTED,s.claimSnapshot(cmd.requestId(),"wrong-capture",1200));
        assertEquals(NovaFocusState.CLAIM_REJECTED,s.claimSnapshot("wrong-request",cmd.captureId(),1200));
        // claim 전에 도착한 결과는 거부된다.
        assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1250));
        assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),1250));
        assertEquals(NovaFocusState.CLAIM_JOINED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),1300));
        assertTrue(s.pendingCommand(1300,1).claimed());
        s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1400);
        assertEquals(NovaFocusState.CLAIM_REJECTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),1400));
    }
    @Test void claimAfterServerDeadlineIsRejected(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        assertEquals(NovaFocusState.CLAIM_REJECTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),1200+NovaFocusState.SNAPSHOT_TIMEOUT_MS));
    }
    @Test void disableDuringPendingPromotesTextOnlyAndDropsLateImage(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        s.configure(settings(false,"FOLD_REAR"),1300);
        assertNull(s.pendingCommand(1300,1));
        var request=s.tick(1300);assertNotNull(request);assertNull(request.imageBase64());
        assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1400));
    }
    @Test void acceptedImageIsDroppedWhenSettingTurnsOff(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),1250);
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1300));
        // 수락 뒤 OFF여도 미전송 이미지는 버리고 같은 질문을 사진 없이 진행한다.
        s.configure(settings(false,"FOLD_REAR"),1350);
        var request=s.tick(1350);assertNotNull(request);assertNull(request.imageBase64());assertNull(request.imageMediaType());
    }
    @Test void sourceChangeInvalidatesCaptureAndWaitsForNewPhoto(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);var first=s.pendingCommand(1200,1);assertEquals("FOLD_REAR",first.source());s.configure(settings(true,"META_GLASSES"),1300);
        assertNull(s.pendingCommand(1300,1));assertNull(s.tick(1300));assertEquals("질문",s.view(1300).questionText());assertEquals("snapshot_failed",s.view(1300).reason());assertFalse(s.inFlight());assertEquals(NovaFocusState.CLAIM_REJECTED,s.claimSnapshot(first.requestId(),first.captureId(),1300));assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(first.requestId(),first.captureId(),"QUJD","image/jpeg",1400));
        s.input(u("retry","새 사진 질문"),1500);assertNull(s.tick(2700));var next=s.pendingCommand(2700,1);assertNotNull(next);assertEquals("META_GLASSES",next.source());assertNotEquals(first.captureId(),next.captureId());
    }

    @Test void typedQuestionAlsoGoesThroughSnapshot(){
        var s=state(true);s.open(0,"fold");s.typed("r1","질문",0);
        assertNull(s.tick(1200));assertEquals("SNAPSHOT",s.view(1200).phase());
        var cmd=s.pendingCommand(1200,1);assertNotNull(cmd);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),1250);
        s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/png",1300);
        var request=s.tick(1300);assertNotNull(request);assertEquals("image/png",request.imageMediaType());
    }
    @Test void closeInvalidatesPendingCapture(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);s.close("user_closed");
        assertNull(s.pendingCommand(1300,1));
        assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1300));
        assertEquals(NovaFocusState.CLAIM_REJECTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),1300));
    }
    @Test void failReportFromProducerPreservesQuestion(){
        var s=state(true);s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);var cmd=s.pendingCommand(1200,1);assertTrue(s.failSnapshot(cmd.requestId(),cmd.captureId(),"permission_denied",1300));assertEquals("permission_denied",s.view(1300).reason());assertEquals("질문",s.view(1300).questionText());assertNull(s.tick(1300));assertEquals("WAITING",s.view(1300).phase());assertFalse(s.inFlight());assertFalse(s.failSnapshot(cmd.requestId(),cmd.captureId(),"permission_denied",1400));
    }
    static NovaFocusState dual(){return state(true,"DUAL");}
    @Test void dualCommandListsBothSourcesAndClaimsPerSource(){
        var s=dual();s.open(0,"fold");s.input(u("a","질문"),0);assertNull(s.tick(1200));
        var cmd=s.pendingCommand(1200,1);assertNotNull(cmd);assertEquals("DUAL",cmd.source());
        assertEquals(java.util.List.of("phone","watch"),cmd.sources());assertTrue(cmd.claimedSources().isEmpty());
        assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),"phone",1250));
        assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),"watch",1250));
        assertEquals(NovaFocusState.CLAIM_JOINED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),"phone",1260));
        assertEquals(NovaFocusState.CLAIM_REJECTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),"glasses",1270));
        assertTrue(s.pendingCommand(1300,1).claimed());
        assertTrue(s.pendingCommand(1300,1).claimedSources().containsAll(java.util.List.of("phone","watch")));
    }
    @Test void dualTwoImagesIssueOneRequestWithSourceKeys(){
        var s=dual();s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),"phone",1250);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),"watch",1250);
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"phone","UEhPTkU=","image/jpeg",1300));
        // 아직 열려 있는 watch 슬롯이 있으면 전화 사진만으로는 발행하지 않는다.
        assertNull(s.tick(1400));
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"watch","V0FUQ0g=","image/jpeg",1400));
        var request=s.tick(1500);assertNotNull(request);
        assertEquals(2,request.images().size());
        assertEquals("phone",request.images().get(0).source());assertEquals("UEhPTkU=",request.images().get(0).imageBase64());
        assertEquals("watch",request.images().get(1).source());assertEquals("V0FUQ0g=",request.images().get(1).imageBase64());
        assertEquals("UEhPTkU=",request.imageBase64());assertEquals("image/jpeg",request.imageMediaType());
    }
    @Test void dualUnclaimedSourceDropsAtClaimWindow(){
        var s=dual();s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),"phone",1250);
        s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"phone","UEhPTkU=","image/jpeg",1300);
        // watch claim 창(DUAL_CLAIM_WINDOW_MS) 전에는 기다린다.
        assertNull(s.tick(3000));
        var request=s.tick(1200+NovaFocusState.DUAL_CLAIM_WINDOW_MS);
        assertNotNull(request);assertEquals(1,request.images().size());
        assertEquals("phone",request.images().get(0).source());assertEquals("UEhPTkU=",request.imageBase64());
    }
    @Test void dualBothSourcesFailWaitsForPhotoRetry(){
        var s=dual();s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);var cmd=s.pendingCommand(1200,1);s.claimSnapshot(cmd.requestId(),cmd.captureId(),"phone",1250);s.claimSnapshot(cmd.requestId(),cmd.captureId(),"watch",1250);assertTrue(s.failSnapshot(cmd.requestId(),cmd.captureId(),"phone","permission_denied",1300));assertNull(s.tick(1300));assertTrue(s.failSnapshot(cmd.requestId(),cmd.captureId(),"watch","camera_unavailable",1400));assertNull(s.tick(1500));assertEquals("질문",s.view(1500).questionText());assertEquals("WAITING",s.view(1500).phase());assertFalse(s.inFlight());assertNull(s.pendingCommand(1500,1));
    }

    @Test void dualNoClaimWaitsForPhotoRetry(){
        var s=dual();s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);assertNull(s.tick(1200+NovaFocusState.DUAL_CLAIM_WINDOW_MS));assertEquals("snapshot_timeout",s.view(5300).reason());assertEquals("질문",s.view(5300).questionText());assertEquals("WAITING",s.view(5300).phase());assertFalse(s.inFlight());
    }

    @Test void dualResultWithoutClaimIsRejected(){
        var s=dual();s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        assertEquals(NovaFocusState.SNAPSHOT_STALE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"watch","V0FUQ0g=","image/jpeg",1300));
    }
    @Test void dualSameSourceDuplicateIsIdempotent(){
        var s=dual();s.open(0,"fold");s.input(u("a","질문"),0);s.tick(1200);
        var cmd=s.pendingCommand(1200,1);
        s.claimSnapshot(cmd.requestId(),cmd.captureId(),"phone",1250);
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"phone","UEhPTkU=","image/jpeg",1300));
        assertEquals(NovaFocusState.SNAPSHOT_DUPLICATE,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"phone","UEhPTkU=","image/jpeg",1400));
    }
    @Test void verdictBothUsableStripsMarkers(){
        var v=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_USABLE: phone | 선명\nSNAPSHOT_USABLE: watch | 선명\n답 본문");
        assertFalse(v.allUnusable());assertTrue(v.markerSeen());
        assertEquals(java.util.List.of("phone","watch"),v.usable());assertEquals("답 본문",v.body());
    }
    @Test void verdictPhoneOnly(){
        var v=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_USABLE: phone | 선명\nSNAPSHOT_UNUSABLE: watch | 검정 화면\n답 본문");
        assertFalse(v.allUnusable());assertEquals(java.util.List.of("phone"),v.usable());assertEquals("답 본문",v.body());
    }
    @Test void verdictWatchOnly(){
        var v=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_UNUSABLE: phone | 뚜껑 닫힘\nSNAPSHOT_USABLE: watch | 선명\n답 본문");
        assertFalse(v.allUnusable());assertEquals(java.util.List.of("watch"),v.usable());assertEquals("답 본문",v.body());
    }
    @Test void verdictAllUnusableBareMarker(){
        var v=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_UNUSABLE");
        assertTrue(v.allUnusable());assertTrue(v.markerSeen());assertEquals(java.util.List.of(),v.usable());
    }
    @Test void verdictAllUnusablePerSource(){
        var v=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_UNUSABLE: phone | 검정\nSNAPSHOT_UNUSABLE: watch | 빈 화면\n");
        assertTrue(v.allUnusable());assertEquals(java.util.List.of(),v.usable());assertEquals("",v.body());
    }
    @Test void verdictAbsentKeepsWholeAnswer(){
        var v=NovaFocusService.parseSnapshotVerdict("일반 답변입니다.");
        assertFalse(v.markerSeen());assertFalse(v.allUnusable());assertEquals("일반 답변입니다.",v.body());
    }
    @Test void snapshotInstructionUsesOrdinalMarkersNotDeviceLabels(){
        var t=NovaFocusService.snapshotInstruction(java.util.List.of(
            new NovaFocusState.SnapImage("phone","a","image/jpeg"),new NovaFocusState.SnapImage("watch","b","image/jpeg")));
        // 장치 라벨은 프롬프트에 넣지 않는다 — 판정 번호는 첨부 순서로 매핑한다.
        assertTrue(t.contains("사진 2장"));assertFalse(t.contains("phone"));assertFalse(t.contains("watch"));
        assertTrue(t.contains("SNAPSHOT_USABLE"));assertTrue(t.contains("SNAPSHOT_UNUSABLE"));
    }
    @Test void verdictNumberMarkersMapToAttachmentOrderSources(){
        var images=java.util.List.of(new NovaFocusState.SnapImage("phone","a","image/jpeg"),new NovaFocusState.SnapImage("watch","b","image/jpeg"));
        var v=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_USABLE: 1 | 선명\nSNAPSHOT_UNUSABLE: 2 | 검정\n본문",images);
        assertEquals(java.util.List.of("phone"),v.usable());assertFalse(v.allUnusable());assertEquals("본문",v.body());
    }
}
