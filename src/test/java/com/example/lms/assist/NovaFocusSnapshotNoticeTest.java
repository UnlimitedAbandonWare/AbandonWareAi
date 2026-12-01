package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Opaque request identity stays current even while an older answer is retained. */
class NovaFocusSnapshotNoticeTest {
    static NovaFocusState state(){return NovaFocusCameraRevisionTest.state(false);}
    static String id(NovaFocusState.View view){try{return (String)view.getClass().getDeclaredMethod("requestId").invoke(view);}catch(NoSuchMethodException missing){return null;}catch(ReflectiveOperationException bad){throw new AssertionError(bad);}}
    static NovaFocusState.Request prior(NovaFocusState s){NovaFocusCameraRevisionTest.say(s,"prior",1,"prior question",0);var r=s.tick(1200);assertNotNull(r);s.accepted(r,"prior-turn");s.answer(r,"prior-turn","prior answer","ticket-prior",1300);return r;}
    static NovaFocusState.Command photo(NovaFocusState s){NovaFocusCameraRevisionTest.say(s,"photo",1,"데빈 photo question",2000);assertNull(s.tick(3200));var c=s.pendingCommand(3200,1);assertNotNull(c);return c;}
    static NovaFocusState.Request fallback(NovaFocusState s,NovaFocusState.Command c){assertTrue(s.failSnapshot(c.requestId(),c.captureId(),"permission_denied",3201));var r=s.tick(3202);assertNotNull(r);assertNull(r.imageBase64());return r;}

    @Test void beforeQuestionAndAfterCloseIdentityIsEmpty(){
        var s=state();assertEquals("",id(s.view(0)));prior(s);s.close("closed");assertEquals("",id(s.view(1400)));
    }
    @Test void snapshotViewHasNewRequestEvenWithPreviousAnswerRetained(){
        var s=state();var p=prior(s);var c=photo(s);var v=s.view(3200);
        assertEquals("prior answer",v.answerText());assertEquals("prior-turn",v.turnId());assertNotEquals(p.requestId(),c.requestId());assertEquals(c.requestId(),id(v));
    }
    @Test void failedPhotoAndFallbackProgressAndCompleteKeepOneRequestIdentity(){
        var s=state();prior(s);var c=photo(s);var r=fallback(s,c);assertEquals(c.requestId(),id(s.view(3202)));
        s.accepted(r,"photo-turn");s.foldPartial(r,"photo-turn","partial answer");assertEquals(c.requestId(),id(s.view(3210)));
        s.answer(r,"photo-turn","partial answer complete","ticket-photo",3220);assertEquals(c.requestId(),id(s.view(3220)));
    }
    @Test void failedFallbackClearsIdentityAndNextCameraQuestionCannotReuseIt(){
        var s=state();prior(s);var c=photo(s);var r=fallback(s,c);s.accepted(r,"photo-turn");s.failed(r,"backend_timeout");
        assertEquals("prior-turn",s.view(3300).turnId());assertEquals("",id(s.view(3300)));
        NovaFocusCameraRevisionTest.say(s,"ordinary",1,"ordinary after both failures",3400);assertNull(s.tick(4600));var next=s.pendingQuestion();assertNotNull(next);assertNotNull(s.pendingCommand(4600,1));assertNotEquals(c.captureId(),s.pendingCommand(4600,1).captureId());
        assertNotEquals(c.requestId(),next.requestId());assertEquals(next.requestId(),id(s.view(4600)));assertEquals("prior answer",s.view(4600).answerText());
    }
    @Test void targetProjectionPreservesOpaqueRequestIdentity(){
        var s=state();prior(s);var c=photo(s);assertEquals(c.requestId(),id(s.view(3200).forTarget("fold")));
    }
    @Test void suspensionDropsSnapshotRequestIdentity(){
        var s=state();prior(s);photo(s);s.suspend("producer_changed");assertEquals("",id(s.view(3300)));
    }
}
