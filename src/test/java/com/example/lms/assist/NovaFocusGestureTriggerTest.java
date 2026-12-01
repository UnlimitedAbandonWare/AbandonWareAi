package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import java.time.Clock;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** 안경 손짓 선택창(개발자 설정, 기본 OFF): 설정 왕복·기본값, kind=CAMERA 열기의 첫 질문 한 장 계약, 큐 전달 수명. */
class NovaFocusGestureTriggerTest {
    static NovaFocusSettings base(Boolean gesture){
        var d=NovaFocusSettings.defaults();
        return new NovaFocusSettings(true,d.wakeWord(),1200,20000,8000,d.presentation(),false,false,null,null,null,null,null,null,null,null,null,null,null,null,gesture);
    }
    static NovaFocusState state(Boolean gesture){return new NovaFocusState("server",base(gesture));}
    static ConversateQuestionPolicy.Utterance u(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,0,true,text);}

    // 설정 필드: 기본 꺼짐(null 위임), JSON 왕복, 옛 페이로드(필드 없음) 호환
    @Test void settingDefaultsOffAndRoundTrips() throws Exception {
        var d=NovaFocusSettings.defaults();
        assertNull(d.gestureTriggerEnabled());assertFalse(d.gestureTriggerEnabledOrDefault());
        assertNull(base(null).gestureTriggerEnabled());assertFalse(base(null).gestureTriggerEnabledOrDefault());
        assertTrue(base(true).gestureTriggerEnabledOrDefault());
        var json=NovaFocusModelSelectionTest.JSON.writeValueAsString(base(true));
        assertTrue(json.contains("\"gestureTriggerEnabled\":true"));
        assertTrue(NovaFocusModelSelectionTest.JSON.readValue(json,NovaFocusSettings.class).gestureTriggerEnabledOrDefault());
        var legacy=NovaFocusModelSelectionTest.JSON.readValue(json.replace(",\"gestureTriggerEnabled\":true",""),NovaFocusSettings.class);
        assertNull(legacy.gestureTriggerEnabled());assertFalse(legacy.gestureTriggerEnabledOrDefault());
    }

    // 데빈 선택 → kind=CAMERA 열기: wakeKind=CAMERA, 첫 질문에만 FOLD_REAR 1장, 기존 claim/result 경로
    @Test void cameraKindOpenArmsOneShotRearCapture() throws Exception {
        var s=state(false);
        s.open(0,"fold","CAMERA");
        assertTrue(s.active());assertEquals("CAMERA",s.diagnostics().get("wakeKind"));
        s.input(u("a","이게 뭐야"),100);
        assertNull(s.tick(1300));assertEquals("SNAPSHOT",s.view(1300).phase());
        var cmd=s.pendingCommand(1300,1);assertNotNull(cmd);assertEquals("FOLD_REAR",cmd.source());
        assertEquals("camera_wake",s.diagnostics().get("snapshot.trigger"));
        assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(cmd.requestId(),cmd.captureId(),1350));
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",1400));
        var r=s.tick(1400);assertNotNull(r);assertEquals("QUJD",r.imageBase64());assertEquals("이게 뭐야",r.question());
    }

    // 일반·NOVA 열기는 촬영 없음(불변). 알 수 없는 kind는 거절한다.
    @Test void plainAndNovaKindOpenDoNotCapture() throws Exception {
        for(String kind:new String[]{null,"NOVA"}){
            var s=state(false);s.open(0,"fold",kind);assertTrue(s.active());
            s.input(u("a","질문"),100);
            var r=s.tick(1300);assertNotNull(r);assertNull(r.imageBase64());
            assertNull(s.pendingCommand(1300,1));assertEquals("THINKING",s.view(1300).phase());
            assertEquals("none",s.diagnostics().get("snapshot.trigger"));
        }
        var s=state(false);
        assertThrows(IllegalArgumentException.class,()->s.open(0,"fold","MAGIC"));
        assertThrows(IllegalArgumentException.class,()->s.open(0,"fold","camera")); // 서버 경계는 대문자 종류만 받는다
    }

    // 큐 전달: pick은 TTL 안에만 노출, seq는 단조 증가, enabled는 설정 그대로
    @Test void gestureQueueLifetimeDedupAndGateFlag(){
        var s=state(true);
        assertNull(s.view(0).gesture().pick());assertEquals(0,s.view(0).gesture().seq());assertTrue(s.view(0).gesture().enabled());
        s.queueGesture("devin",100);
        var g=s.view(100).gesture();assertEquals("devin",g.pick());assertEquals(1,g.seq());
        assertNull(s.view(100+NovaFocusState.GESTURE_TTL_MS).gesture().pick(),"expired pick is not delivered");
        assertEquals(1,s.view(100+NovaFocusState.GESTURE_TTL_MS).gesture().seq());
        s.queueGesture("close",200);assertEquals(2,s.view(200).gesture().seq());assertEquals("close",s.view(200).gesture().pick());
        assertThrows(IllegalArgumentException.class,()->s.queueGesture("bogus",300));
        var off=state(false);off.queueGesture("nova",0);
        assertFalse(off.view(0).gesture().enabled(),"OFF 설정이면 enabled=false로만 실린다(실행 게이트는 서비스)");
        assertEquals("nova",off.view(0).gesture().pick());
    }

    // 서비스 게이트: 설정 OFF·잘못된 pick·세션/epoch 불일치는 거절만 하고, ON이면 pick이 생산자 뷰에 실린다.
    @Test void serviceGestureGateRejectsOffAndQueuesOn() throws Exception {
        var history=mock(NovaFocusHistoryService.class);
        var answer=mock(NovaFocusAnswer.class);
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        String owner="a".repeat(64);
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),Clock.systemUTC())){
            service.attach(owner,"live","assist",1);
            assertEquals(Map.of("accepted",false,"reason","gesture_trigger_disabled"),service.gesture(owner,"assist",1,"nova"),"기본 OFF 거절");
            assertEquals(Map.of("accepted",false,"reason","gesture_pick_invalid"),service.gesture(owner,"assist",1,"bogus"));
            assertEquals(Map.of("accepted",false,"reason","focus_unavailable"),service.gesture(owner,"assist",2,"nova"),"epoch 불일치");
            assertEquals(Map.of("accepted",false,"reason","focus_unavailable"),service.gesture("b".repeat(64),"assist",1,"nova"),"외부 owner");
            var onTree=(com.fasterxml.jackson.databind.node.ObjectNode)NovaFocusModelSelectionTest.JSON.valueToTree(NovaFocusSettings.defaults());
            onTree.put("gestureTriggerEnabled",true);
            var on=NovaFocusModelSelectionTest.JSON.treeToValue(onTree,NovaFocusSettings.class);
            when(history.settings(owner,"live",0,on)).thenReturn(new NovaFocusHistoryService.Settings(1,on));
            service.configure(owner,"assist",1,0,on);
            assertEquals(Map.of("accepted",true,"pick","nova"),service.gesture(owner,"assist",1,"nova"));
            var g=service.view(owner,"assist",1).gesture();
            assertEquals("nova",g.pick());assertEquals(1,g.seq());assertTrue(g.enabled());
        }
    }
}
