package com.example.lms.assist;

import java.time.Clock;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/**
 * Fold relay subscriber contract (meta/receiver.js createReceiver:76): a caption
 * over 2048 code points — 16385 when rolling — contract-drops the whole event.
 * The relay must tail-bound what it fans out ("…"+tail) instead of emitting an
 * event its own subscribers reject.
 */
class DisplayRelayCaptionContractTest {
    private static final String CH="test-0123456789abcdef";
    private static int cp(String s){return s.codePointCount(0,s.length());}

    private static DisplayRelay fanout(DisplayContentView.Transcript caption){
        var relay=new DisplayRelay(Clock.systemUTC());
        var p=relay.activate(CH,"owner","c".repeat(32),"assist");
        assertTrue(relay.publish(CH,p,caption,null));
        return relay;
    }

    @Test void nonRollingOverContractCaptionIsTailKeptWithEllipsis(){
        String text="앞부분"+"한".repeat(2988)+"마지막 답변 끝.";
        assertEquals(3000,cp(text));
        var event=fanout(new DisplayContentView.Transcript("u1",1,true,text,System.currentTimeMillis()+60000)).poll(CH,"s".repeat(32));
        var out=event.caption().text();
        assertTrue(cp(out)<=2048,"relay caption must fit the 2048 subscriber contract, got "+cp(out));
        assertTrue(out.startsWith("\u2026"),"trimmed caption must carry the continuation cue");
        assertTrue(out.endsWith("마지막 답변 끝."),"the tail is what must survive");
    }

    @Test void underCapCaptionPassesUntouched(){
        String text="짧은 전사 "+"한".repeat(2000);
        var event=fanout(new DisplayContentView.Transcript("u1",1,true,text,System.currentTimeMillis()+60000)).poll(CH,"s".repeat(32));
        assertEquals(text,event.caption().text());
        assertFalse(event.caption().text().startsWith("\u2026"));
    }

    @Test void rollingCaptionKeepsWiderBudget(){
        String text="한".repeat(3000);
        var event=fanout(new DisplayContentView.Transcript("u1",1,true,text,ConversateSessionService.ROLLING_EXPIRY)).poll(CH,"s".repeat(32));
        assertEquals(3000,cp(event.caption().text()),"rolling captions keep the 16385 budget");
    }

    @Test void rollingOverWiderCapTrimsToTail(){
        String text="앞"+"한".repeat(17000)+"끝";
        var event=fanout(new DisplayContentView.Transcript("u1",1,true,text,ConversateSessionService.ROLLING_EXPIRY)).poll(CH,"s".repeat(32));
        var out=event.caption().text();
        assertTrue(cp(out)<=16385,"rolling relay caption must fit the 16385 contract, got "+cp(out));
        assertTrue(out.startsWith("\u2026"));
        assertTrue(out.endsWith("끝"));
    }
}