package com.example.lms.assist;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/**
 * DisplayConversateController.shortLensText (꼬리 유지 트림: 코드포인트 기준, "…" 접두, 클램프 [24,1400]) 경계 고정.
 * 대상이 private static 이라 리플렉션으로 호출한다 — 제품 가시성 변경 없이 동작만 고정하는 최소 경로.
 */
class DisplayConversateTrimBoundaryTest {
    private static Method trim;

    @BeforeAll
    static void resolve() throws Exception {
        trim=DisplayConversateController.class.getDeclaredMethod("shortLensText",String.class,int.class);
        trim.setAccessible(true);
    }

    private static String call(String value,int maxChars){
        try{return (String)trim.invoke(null,value,maxChars);}
        catch(InvocationTargetException e){throw new AssertionError(e.getCause());}
        catch(ReflectiveOperationException e){throw new AssertionError(e);}
    }

    private static int cp(String s){return s.codePointCount(0,s.length());}

    private static boolean hasUnpairedSurrogate(String s){
        for(int i=0;i<s.length();i++){
            char c=s.charAt(i);
            if(Character.isHighSurrogate(c)){
                if(i+1>=s.length()||!Character.isLowSurrogate(s.charAt(i+1)))return true;
                i++;
            }else if(Character.isLowSurrogate(c))return true;
        }
        return false;
    }

    @Test void nullReturnsEmpty(){
        assertEquals("",call(null,1400));
    }

    @Test void blankReturnsEmpty(){
        assertEquals("",call("   \n\t  ",1400));
    }

    @Test void whitespaceCollapsesToSingleSpace(){
        assertEquals("a b c d",call("  a   b\n\tc\rd  ",1400));
    }

    @Test void collapseBeforeCountCanAvoidTrim(){
        String in="a"+" ".repeat(1500)+"b";
        String out=call(in,1400);
        assertEquals("a b",out);
        assertFalse(out.startsWith("\u2026"));
    }

    @Test void underMaxReturnedUnchanged(){
        String in="short answer tail";
        assertEquals(in,call(in,1400));
    }

    @Test void exactlyMaxReturnedUnchangedNoEllipsis(){
        String in="가".repeat(1400);
        String out=call(in,1400);
        assertEquals(in,out);
        assertFalse(out.startsWith("\u2026"));
    }

    @Test void maxPlusOneTrimsToEllipsisPlusTail(){
        String in="b".repeat(1400)+"Z";
        String out=call(in,1400);
        assertEquals(1400,cp(out));
        assertTrue(out.startsWith("\u2026"));
        assertTrue(out.endsWith("Z"));
    }

    @Test void korean1500KeepsAnswerEnd(){
        String in="한".repeat(1496)+"끝입니다";
        String out=call(in,1400);
        assertEquals(1400,cp(out));
        assertTrue(out.startsWith("\u2026"));
        assertTrue(out.endsWith("끝입니다"));
    }

    @Test void emojiSurrogatePairAtCutIsNotSplit(){
        String in="l".repeat(2)+"\uD83D\uDE00"+"m".repeat(1398);
        String out=call(in,1400);
        assertEquals(1400,cp(out));
        assertTrue(out.startsWith("\u2026\uD83D\uDE00"));
        assertFalse(hasUnpairedSurrogate(out));
        assertTrue(out.endsWith("m"));
    }

    @Test void emojiDroppedAcrossCutLeavesNoHalfSurrogate(){
        String in="\uD83D\uDE00"+"n".repeat(1401);
        String out=call(in,1400);
        assertEquals(1400,cp(out));
        assertFalse(hasUnpairedSurrogate(out));
        assertTrue(out.endsWith("n"));
    }

    @Test void maxCharsBelow24ClampsTo24(){
        String in="x".repeat(100);
        String out=call(in,1);
        assertEquals(24,cp(out));
        assertTrue(out.startsWith("\u2026"));
        assertTrue(out.endsWith("x"));
    }

    @Test void maxCharsAbove1400ClampsTo1400(){
        String in="y".repeat(2000);
        String out=call(in,2000);
        assertEquals(1400,cp(out));
        assertTrue(out.startsWith("\u2026"));
        assertTrue(out.endsWith("y"));
    }

    @Test void resultNeverExceedsMaxInCodePoints(){
        for(int max:new int[]{24,100,1400}){
            String in="한😀z ".repeat(1200);
            assertTrue(cp(call(in,max))<=max);
        }
    }

    @Test void ellipsisOnlyWhenTrimmed(){
        assertFalse(call("plain",1400).startsWith("\u2026"));
        assertTrue(call("p".repeat(1401),1400).startsWith("\u2026"));
    }

    @Test void answerEndAlwaysKept(){
        String in="q".repeat(1399)+"문장 끝.";
        String out=call(in,1400);
        assertTrue(out.endsWith("문장 끝."));
    }
}
