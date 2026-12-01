package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import java.util.*;

/** 루나 텔레프롬프터(개발자 설정, 기본 OFF): 설정 검증·왕복, 음성 열기·토글·닫기, 노바/데빈 전환, 중복 억제. */
class NovaFocusLunaTeleprompterTest {
    static List<NovaFocusSettings.LunaScript> two(){
        return List.of(new NovaFocusSettings.LunaScript("첫째","첫 문단입니다.\n\n이어지는 문단."),
            new NovaFocusSettings.LunaScript("둘째","두 번째 대본 본문."));
    }
    static NovaFocusSettings make(boolean focusEnabled,Boolean luna,String word,List<NovaFocusSettings.LunaScript> scripts){
        var d=NovaFocusSettings.defaults();
        return new NovaFocusSettings(focusEnabled,d.wakeWord(),1200,20000,8000,d.presentation(),false,false,null,null,null,null,null,null,null,null,null,null,null,null,null,luna,word,scripts);
    }
    static NovaFocusState state(boolean focusEnabled,Boolean luna){return new NovaFocusState("server",make(focusEnabled,luna,null,two()));}
    static ConversateQuestionPolicy.Utterance u(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,0,true,text);}
    static ConversateQuestionPolicy.Utterance partial(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,0,false,text);}

    // 기본값: 기능 OFF(null), 호출어 "루나", 빈 대본. 옛 JSON(필드 없음)은 그대로 OFF.
    @Test void defaultsOffAndLegacyJsonStaysOff() throws Exception {
        var d=NovaFocusSettings.defaults();
        assertNull(d.lunaEnabled());assertFalse(d.lunaEnabledOrDefault());
        assertEquals("루나",d.lunaWordOrDefault());assertTrue(d.lunaScriptsOrDefault().isEmpty());
        assertNull(new NovaFocusState("server",d).view(0).luna(),"lunaEnabled=false면 View.luna 블록이 없다");
        var json=NovaFocusModelSelectionTest.JSON.writeValueAsString(make(true,true,null,two()));
        assertTrue(json.contains("\"lunaEnabled\":true"));
        var node=(com.fasterxml.jackson.databind.node.ObjectNode)NovaFocusModelSelectionTest.JSON.readTree(json);
        node.remove("lunaEnabled");node.remove("lunaWord");node.remove("lunaScripts");
        var legacy=NovaFocusModelSelectionTest.JSON.treeToValue(node,NovaFocusSettings.class);
        assertFalse(legacy.lunaEnabledOrDefault());assertTrue(legacy.lunaScriptsOrDefault().isEmpty());
        assertEquals("루나",legacy.lunaWordOrDefault());
    }

    // 호출어 검증: 공백·16자 초과·제어문자·다른 호출어와 중복은 invalid_nova_luna_word.
    @Test void lunaWordValidation(){
        var scripts=two();
        for(String bad:new String[]{"","   "}){
            var ex=assertThrows(IllegalArgumentException.class,()->make(true,true,bad,scripts));assertEquals("invalid_nova_luna_word",ex.getMessage());}
        for(String bad:new String[]{"가".repeat(17),"루\u0007나","노바","데빈","클린"}){
            var ex=assertThrows(IllegalArgumentException.class,()->make(true,true,bad,scripts));assertEquals("invalid_nova_luna_word",ex.getMessage(),bad);}
    }

    // 옛 페이로드(루나 필드 없음)로 저장된 호출어 '루나'와의 충돌은 디코딩을 깨지 않고,
    // 기능을 켜는 저장에서만 invalid_nova_luna_word로 거절한다.
    @Test void legacyCollidingWakeWordDoesNotBrick(){
        var d=NovaFocusSettings.defaults();
        var stored=new NovaFocusSettings(true,"루나",1200,20000,8000,d.presentation(),false,false,null,null,null,null,null,null,null,null,null,null,null,null,null,null,null,null);
        assertFalse(stored.lunaEnabledOrDefault());assertEquals("루나",stored.lunaWordOrDefault());
        var ex=assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings(true,"루나",1200,20000,8000,d.presentation(),false,false,null,null,null,null,null,null,null,null,null,null,null,null,null,true,null,null));
        assertEquals("invalid_nova_luna_word",ex.getMessage());
    }

    // 대본 검증: 개수·제목·본문·합계 상한과 제어문자는 invalid_nova_luna_scripts.
    @Test void lunaScriptsValidation(){
        var many=new ArrayList<NovaFocusSettings.LunaScript>();
        for(int i=0;i<11;i++)many.add(new NovaFocusSettings.LunaScript("t"+i,"x"));
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->make(true,true,null,many)).getMessage());
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings.LunaScript("","x")).getMessage());
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings.LunaScript("   ","x")).getMessage());
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings.LunaScript("가".repeat(41),"x")).getMessage());
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings.LunaScript("t","x".repeat(4001))).getMessage());
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings.LunaScript("t","a\u0007b")).getMessage());
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings.LunaScript(null,"x")).getMessage());
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->new NovaFocusSettings.LunaScript("t",null)).getMessage());
        var loose=Arrays.asList(new NovaFocusSettings.LunaScript("a","b"),null);
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->make(true,true,null,loose)).getMessage());
        var big=new ArrayList<NovaFocusSettings.LunaScript>();
        for(int i=0;i<6;i++)big.add(new NovaFocusSettings.LunaScript("가".repeat(40),"나".repeat(4000)));
        assertEquals("invalid_nova_luna_scripts",assertThrows(IllegalArgumentException.class,()->make(true,true,null,big)).getMessage(),"합계 20000자 초과");
        var round=new NovaFocusSettings.LunaScript("  제목  ","본문\r\n줄");
        assertEquals("제목",round.title());assertEquals("본문\n줄",round.text());
    }

    // (a) OFF: '루나' 발화는 소비되지 않고 상태·버전은 그대로다.
    @Test void lunaOffIgnoresWord(){
        var s=state(true,false);long v=s.view(0).stateVersion();
        assertFalse(s.input(u("l1","루나"),100));
        assertNull(s.view(200).luna());assertEquals(v,s.view(200).stateVersion());
    }

    // (b) ON: '루나' 단독 확정 발화 → 텔레프롬프터만 열리고 focus는 열리지 않는다.
    @Test void lunaWordOpensTeleprompter(){
        var s=state(true,true);
        assertTrue(s.input(u("l1","루나"),100));
        var luna=s.view(200).luna();assertNotNull(luna);assertTrue(luna.active());
        assertEquals(0,luna.scriptIndex());assertEquals(2,luna.scriptCount());
        assertEquals("첫째",luna.title());assertEquals("첫 문단입니다.\n\n이어지는 문단.",luna.text());
        assertEquals(List.of("첫째","둘째"),luna.titles());
        assertFalse(s.view(200).active());assertEquals("ARMED",s.view(200).phase());
        assertTrue(s.view(200).forTarget("lens").luna().active(),"lens 투영에도 같은 블록");
        assertTrue(s.view(200).forTarget("fold").luna().active());
    }

    // (b2) focus 음성이 꺼져 있어도 lunaEnabled만으로 루나는 동작한다.
    @Test void lunaWorksWhileFocusDisabled(){
        var s=state(false,true);
        assertTrue(s.input(u("l1","루나"),50));
        assertTrue(s.view(60).luna().active());assertFalse(s.view(60).active());
    }

    // (c) 텔레프롬프터 중 '노바' 호출 → focus 열기 + 루나 닫힘(화면 전환).
    @Test void novaWakeDuringLunaClosesTeleprompter(){
        var s=state(true,true);s.input(u("l1","루나"),100);
        assertTrue(s.input(u("n1","노바 지금 뭐 해"),200));
        var v=s.view(300);assertTrue(v.active());assertFalse(v.luna().active());
    }

    // (d) 텔레프롬프터 중 '데빈' 호출 → CAMERA 열기 + 루나 닫힘.
    @Test void cameraWakeDuringLunaClosesTeleprompter(){
        var s=state(true,true);s.input(u("l1","루나"),100);
        assertTrue(s.input(u("d1","데빈"),200));
        var v=s.view(300);assertTrue(v.active());assertFalse(v.luna().active());
        assertEquals("CAMERA",s.diagnostics().get("wakeKind"));
    }

    // (e) 텔레프롬프터 중 '클린' 단독 → 루나만 닫힘(focus 상태 변화 없음).
    @Test void exitWordClosesOnlyLuna(){
        var s=state(true,true);s.input(u("l1","루나"),100);
        assertTrue(s.input(u("x1","클린"),200));
        var v=s.view(300);assertFalse(v.luna().active());assertFalse(v.active());assertEquals("ARMED",v.phase());
    }

    // (f) '루나' 재발화 = 토글 닫힘, 한 번 더 = 다시 열림. '루나 끄기/닫아'도 닫힘.
    @Test void lunaWordTogglesAndOffPhrasesClose(){
        var s=state(true,true);
        s.input(u("l1","루나"),100);assertTrue(s.view(110).luna().active());
        s.input(u("l2","루나"),200);assertTrue(s.view(210).luna().active());
        s.input(u("l3","루나"),300);assertTrue(s.view(310).luna().active());
        for(String phrase:new String[]{"루나 끄기","루나 닫아","루나 끄기."}){
            var t=state(true,true);t.input(u("l1","루나"),10);
            assertTrue(t.input(u("l2",phrase),20));
            assertFalse(t.view(30).luna().active(),phrase);
        }
    }

    // (g) 비확정(partial) '루나'는 열지 않는다 — 확정 발화에서만 토글.
    @Test void partialLunaDoesNotOpen(){
        var s=state(true,true);
        assertFalse(s.input(partial("l1","루나"),100));
        assertFalse(s.view(110).luna().active());
        assertTrue(s.input(u("l1","루나"),200));
        assertTrue(s.view(210).luna().active());
    }

    // (h) 같은 전달이 DUPLICATE로 다시 와도 재토글하지 않는다.
    @Test void duplicateLunaUtteranceDoesNotToggle(){
        var s=state(true,true);
        assertTrue(s.input(u("l1","루나"),100));assertTrue(s.view(110).luna().active());
        assertFalse(s.input(u("l1","루나"),200));
        assertTrue(s.view(210).luna().active(),"재생으로 다시 닫히지 않는다");
    }

    // focus 활성 중 '루나'는 텔레프롬프터가 아니라 질문 텍스트다.
    @Test void ordinaryLunaMentionDuringActiveFocusIsQuestionText(){
        var s=state(true,true);s.open(0,"fold");
        assertTrue(s.input(u("q1","루나 이야기를 설명해 줘"),100));
        var v=s.view(200);assertTrue(v.active());
        assertEquals("루나 이야기를 설명해 줘",v.draftText());
        assertFalse(v.luna().active(),"focus 활성 중에는 텔레프롬프터를 열지 않는다");
    }

    // 서버 쪽 lunaSelect: 인덱스 반영·범위 밖 무시. close()는 루나도 함께 닫는다.
    @Test void lunaSelectBoundsAndFocusCloseClearsLuna(){
        var s=state(true,true);s.input(u("l1","루나"),10);
        s.lunaSelect(1,20);var luna=s.view(30).luna();
        assertEquals(1,luna.scriptIndex());assertEquals("둘째",luna.title());assertEquals("두 번째 대본 본문.",luna.text());
        s.lunaSelect(9,40);assertEquals(1,s.view(50).luna().scriptIndex(),"범위 밖은 무시");
        s.lunaSelect(-1,60);assertEquals(1,s.view(70).luna().scriptIndex());
        s.close("user_closed");assertFalse(s.view(80).luna().active());
    }

    // lunaEnabled를 끄는 설정 적용은 열린 텔레프롬프터를 즉시 닫는다.
    @Test void disablingLunaClosesTeleprompter(){
        var s=state(true,true);s.input(u("l1","루나"),10);assertTrue(s.view(20).luna().active());
        s.configure(make(true,false,null,two()));
        assertNull(s.view(30).luna(),"기능 OFF로 블록이 사라진다");
    }

    // 대본이 없으면 빈 상태로 열린다(안내 문구는 안경이 그린다 — 서버는 count 0만 보낸다).
    @Test void lunaOpensEmptyWhenNoScripts(){
        var s=new NovaFocusState("server",make(true,true,null,List.of()));
        s.input(u("l1","루나"),10);
        var luna=s.view(20).luna();assertTrue(luna.active());
        assertEquals(0,luna.scriptCount());assertNull(luna.title());assertNull(luna.text());
    }
    @Test void storedLunaSelectionRestoresFreshStateAndClampsAfterScriptListShrinks() throws Exception{
        var mapper=new com.fasterxml.jackson.databind.ObjectMapper();
        var node=(com.fasterxml.jackson.databind.node.ObjectNode)mapper.valueToTree(make(true,true,null,two()));
        node.put("lunaScriptIndex",1);
        var chosen=mapper.treeToValue(node,NovaFocusSettings.class);assertEquals(Integer.valueOf(1),chosen.lunaScriptIndex());
        var fresh=new NovaFocusState("synthetic-server",chosen);
        assertEquals(1,fresh.view(0).luna().scriptIndex());fresh.lunaOpen(10);
        assertEquals(two().get(1).title(),fresh.view(20).luna().title());
        fresh.configure(make(true,true,null,List.of()));
        assertEquals(0,fresh.view(30).luna().scriptIndex());assertEquals(0,fresh.view(30).luna().scriptCount());
        assertNull(make(true,true,null,two()).lunaScriptIndex(),"legacy constructors preserve nullable absence");
        node.put("lunaScriptIndex",9);
        var bounded=new NovaFocusState("synthetic-server",mapper.treeToValue(node,NovaFocusSettings.class));
        assertEquals(1,bounded.view(0).luna().scriptIndex());
        node.put("lunaScriptIndex",-1);
        assertThrows(Exception.class,()->mapper.treeToValue(node,NovaFocusSettings.class));
    }

}
