package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class NovaFocusStateTest {
    /** Lifecycle fixtures acknowledge actual output before the next model turn. */
    static void presented(NovaFocusState s,long now){var v=s.view(now);assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"first_visible",now));assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"presentation_done",now));}
    @Test void selectedThreeAndFiveSecondHoldRetainsAnswerWithoutDelayingQuietQuestions() {
        for(int hold: new int[]{3000,5000}){
            var s=heldState(hold,20000);s.open(0,"fold");s.input(u("first",0,true,"첫 질문"),0);
            var first=s.tick(1200);s.accepted(first,"turn");s.answer(first,"turn","읽는 답변","ticket",1300);
            s.input(u("next",0,false,"다음"),1350);s.input(u("next",1,true,"다음 질문"),1400);
            s.receipt("server",first.activationId(),"turn",1,"ticket","first_visible",1400);
            assertNull(s.tick(1450));
            s.receipt("server",first.activationId(),"turn",1,"ticket","presentation_done",1500);
            assertNull(s.tick(1700),"early voice handoff, hold="+hold);
            assertThrows(IllegalArgumentException.class,()->s.typed("manual","덮어쓰기",1800));
            assertNull(s.tick(2599));var next=s.tick(2600);assertNotNull(next);assertEquals("다음 질문",next.question());
            s.input(u("extra",0,true,"추가 질문"),2800);
            assertEquals(1,s.diagnostics().get("bufferedQuestions"));
            assertFalse(s.receipt("server",first.activationId(),"turn",1,"ticket","presentation_done",3000));
            long deadline=1500+hold;assertNull(s.tick(deadline-1));
            assertEquals("읽는 답변",s.view(deadline-1).answerText());assertEquals(1,s.view(deadline-1).answerVersion());
            assertEquals(hold,s.view(deadline-1).presentation().tailHoldMs());assertTrue(s.accepts(next));
            assertEquals("",s.view(deadline-1).draftText());assertEquals(1,s.diagnostics().get("bufferedQuestions"));
            s.accepted(next,"next-turn");s.answer(next,"next-turn","next-answer","next-ticket",deadline);presented(s,deadline);
            var extra=s.tick(deadline+1);assertNotNull(extra);assertEquals("추가 질문",extra.question());
            assertNotEquals(next.requestId(),extra.requestId());assertFalse(s.accepts(next));
            s.accepted(extra,"extra-turn");s.answer(extra,"extra-turn","extra-answer","extra-ticket",deadline+1);
            assertNull(s.tick(deadline+2));assertEquals(0,s.diagnostics().get("bufferedQuestions"));
        }
    }
    @Test void holdFreezesWithAcceptedQuestionAndStillRequiresFinalQuiet() {
        var s=heldState(3000,20000);s.open(0,"fold");s.input(u("first",0,true,"질문"),0);
        var first=s.tick(1200);s.accepted(first,"turn");s.answer(first,"turn","답변","ticket",1300);
        s.configure(heldState(5000,20000).settings,1400);
        s.receipt("server",first.activationId(),"turn",1,"ticket","first_visible",1400);
        s.receipt("server",first.activationId(),"turn",1,"ticket","presentation_done",1500);
        assertEquals(3000,s.view(1500).presentation().tailHoldMs());
        s.input(u("next",0,false,"부분"),2000);assertNull(s.tick(4300));
        s.input(u("next",1,true,"확정 질문"),4400);assertNull(s.tick(4500));assertNull(s.tick(5599));
        var next=s.tick(5600);assertNotNull(next);assertEquals("확정 질문",next.question());
        assertEquals(3000,s.view(5600).presentation().tailHoldMs());assertEquals("turn",s.view(5600).turnId());
        s.accepted(next,"next-turn");s.answer(next,"next-turn","next-answer","next-ticket",5601);
        assertEquals(5000,s.view(5601).presentation().tailHoldMs());assertEquals("next-turn",s.view(5601).turnId());
        assertEquals("next-answer",s.view(5601).answerText());assertNull(s.tick(5602));
    }
    @Test void shortIdleKeepsFocusAndAnswerButStopAndOldReceiptRemainImmediate() {
        var idle=heldState(15000,5000);idle.open(0,"fold");idle.input(u("first",0,true,"질문"),0);
        var first=idle.tick(1200);idle.accepted(first,"turn");idle.answer(first,"turn","답변","ticket",1300);
        idle.receipt("server",first.activationId(),"turn",1,"ticket","first_visible",1400);
        idle.receipt("server",first.activationId(),"turn",1,"ticket","presentation_done",1500);
        assertNull(idle.tick(6500));assertTrue(idle.active());assertEquals("답변",idle.view(16499).answerText());
        assertNull(idle.tick(16499));assertTrue(idle.active());idle.tick(16500);
        assertTrue(idle.active());assertEquals("idle_timeout",idle.view(16500).reason());
        assertEquals(0,idle.view(16500).idleRemainingMs());assertFalse(idle.inFlight());assertNull(idle.pendingCommand(16500,0));
        idle.input(u("after-idle",0,true,"next question"),16501);assertNull(idle.tick(17700));assertNotNull(idle.tick(17701));
        var stop=heldState(5000,20000);stop.open(0,"fold");stop.input(u("first",0,true,"질문"),0);
        var old=stop.tick(1200);stop.accepted(old,"turn");stop.answer(old,"turn","답변","ticket",1300);
        stop.receipt("server",old.activationId(),"turn",1,"ticket","first_visible",1400);
        stop.receipt("server",old.activationId(),"turn",1,"ticket","presentation_done",1500);
        stop.close("user_closed");assertFalse(stop.active());assertEquals("",stop.view(1501).answerText());
        stop.open(1600,"fold");assertFalse(stop.receipt("server",old.activationId(),"turn",1,"ticket","presentation_done",1700));
        stop.input(u("fresh",0,true,"새 질문"),1600);assertNotNull(stop.tick(2800));
    }
    private NovaFocusState heldState(int hold,int idle){
        var d=NovaFocusSettings.defaults();var p=d.presentation();
        return new NovaFocusState("server",new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),idle,d.wakeListenTimeoutMs(),
            new NovaFocusSettings.Presentation(p.sequentialTextEnabled(),p.charIntervalMs(),p.maxVisibleLines(),p.autoFadeEnabled(),hold,p.fadeMs())));
    }
    @Test void manualAndVoiceQuestionsKeepSeparateIdentityAndWaitForQuietAndCapacity() {
        for(boolean capacity: new boolean[]{true,false}){
            var s=heldState(5000,20000);s.open(0,"fold");s.input(u("first",0,true,"질문"),0);
            var first=s.tick(1200);s.accepted(first,"turn");s.answer(first,"turn","읽는 답변","ticket",1300);
            s.receipt("server",first.activationId(),"turn",1,"ticket","first_visible",1400);
            s.receipt("server",first.activationId(),"turn",1,"ticket","presentation_done",1500);
            s.typed("manual","수동 질문",1600);assertNull(s.tick(1601,capacity));
            assertEquals("PRESENTING",s.view(1601).phase());assertEquals("읽는 답변",s.view(1601).answerText());
            if(!capacity){assertNull(s.tick(2800,false));assertFalse(s.inFlight());assertEquals("LISTENING",s.view(2800).phase());}
            s.input(u("voice",0,true,"합치면 안 되는 음성"),2801);
            assertEquals(2,s.diagnostics().get("bufferedQuestions"));assertEquals("합치면 안 되는 음성",s.view(2801).draftText());
            assertNull(s.tick(2802,false));assertFalse(s.inFlight());
            var manual=s.tick(2802,true);assertNotNull(manual);assertEquals("수동 질문",manual.question());
            assertEquals(NovaFocusState.typedRequestId("manual"),manual.requestId());assertNull(s.tick(2803));
            s.accepted(manual,"manual-turn");s.answer(manual,"manual-turn","manual-answer","manual-ticket",2803);presented(s,2803);
            assertNull(s.tick(4000));var voice=s.tick(4001);assertNotNull(voice);assertEquals("합치면 안 되는 음성",voice.question());
            assertNotEquals(manual.requestId(),voice.requestId());assertFalse(s.accepts(manual));
            s.accepted(voice,"voice-turn");s.answer(voice,"voice-turn","voice-answer","voice-ticket",4002);
            assertNull(s.tick(4003));assertEquals(0,s.diagnostics().get("bufferedQuestions"));
        }
    }
    @Test void autoSelectionMetadataStaysInternalAndBothPublicSurfacesStayCoreOnly() throws Exception {
        var json=new com.fasterxml.jackson.databind.ObjectMapper();
        var legacy=new NovaFocusAnswer.ModelOutcome("fixture-primary","fixture-route","fixture-model",false,"none",null);
        assertEquals("fixture-primary",legacy.requestedModel());assertFalse(legacy.isFallback());
        assertTrue(json.valueToTree(legacy).path("requestedSelectionMode").isMissingNode()||json.valueToTree(legacy).path("requestedSelectionMode").isNull());
        var outcome=json.readValue("{\"requestedSelectionMode\":\"AUTO\",\"effectiveRoute\":\"fixture-route\",\"effectiveModel\":\"fixture-model\",\"isFallback\":true,\"reasonCode\":\"backend_timeout\"}",NovaFocusAnswer.ModelOutcome.class);
        var s=state(true);s.open(0,"fold");s.input(u("auto",0,true,"합성 질문"),0);var request=s.tick(1200);s.accepted(request,"auto-turn");
        String source="https://fixture.invalid/auto",original="합성 응답.\n출처:\n- "+source+"\nTRACE_JSON:{\"detail\":\"AUTO_INTERNAL_DIAGNOSTIC\"}";
        s.answer(request,"auto-turn",original,"ticket",1300,null,outcome);
        var internal=s.view(1300);assertSame(outcome,internal.modelOutcome());assertEquals("AUTO",internal.requestedSelectionMode());
        assertEquals("fixture-route",internal.effectiveRoute());assertEquals("fixture-model",internal.effectiveModel());assertTrue(internal.isFallback());
        assertEquals("backend_timeout",internal.fallbackReasonCode());assertEquals(original,internal.answerText());
        assertMainEvidencePreserved("합성 응답.",source,null);
        assertDisplayCoreOnly(internal,"합성 응답.","AUTO_INTERNAL_DIAGNOSTIC","fixture-route","fixture-model","backend_timeout");
        s.close("user_closed");assertNull(s.view(1400).modelOutcome());assertDisplayCoreOnly(s.view(1400),"");
    }

    @Test void fallbackOutcomeStaysInternalAndStaleCompletionCannotRestoreIt() {
        var s=state(true);s.open(0,"fold");s.input(u("one",0,true,"첫 질문"),0);var first=s.tick(1200);s.accepted(first,"first");
        var outcome=new NovaFocusAnswer.ModelOutcome("fixture-primary","llmrouter.gemini-cue","gemini-3.5-flash-lite",true,"backend_timeout","ModelSelectionException");
        String source="https://fixture.invalid/fallback",original="대체 응답.\n출처:\n- "+source+"\nTRACE_JSON:{\"detail\":\"FALLBACK_INTERNAL_DIAGNOSTIC\"}";
        s.answer(first,"first",original,"ticket",1300,null,outcome);
        var internal=s.view(1300);assertSame(outcome,internal.modelOutcome());assertTrue(internal.isFallback());assertEquals("backend_timeout",internal.fallbackReasonCode());
        assertEquals("ModelSelectionException",internal.originalError());assertEquals(original,internal.answerText());
        assertMainEvidencePreserved("대체 응답.",source,null);
        assertDisplayCoreOnly(internal,"대체 응답.","FALLBACK_INTERNAL_DIAGNOSTIC","backend_timeout","ModelSelectionException","llmrouter.gemini-cue");
        s.close("user_closed");s.open(2000,"fold");s.input(u("two",0,true,"다음 질문"),2000);var next=s.tick(3200);s.accepted(next,"next");
        s.answer(first,"first","늦은 대체","old-ticket",3300,null,outcome);assertNull(s.view(3300).modelOutcome());assertEquals("",s.view(3300).answerText());
        assertDisplayCoreOnly(s.view(3300),"");
        var normal=new NovaFocusAnswer.ModelOutcome("llmrouter.gemini-cue","llmrouter.gemini-cue","gemini-3.5-flash-lite",false,"none",null);
        s.answer(next,"next","정상 응답","new-ticket",3400,null,normal);
        assertSame(normal,s.view(3400).modelOutcome());assertFalse(s.view(3400).isFallback());assertNull(s.view(3400).originalError());
        assertEquals("정상 응답",s.view(3400).answerText());assertDisplayCoreOnly(s.view(3400),"정상 응답");
    }

    @Test void threeSecondShortQuestionUsesCorrectedFinalOnceWithoutEightSecondOrLengthMinimum() {
        var s=state(true);s.open(0,"fold");
        s.input(u("current",0,false,"Even G2?"),100);
        assertNull(s.tick(1800));
        s.input(u("current",1,true,"HP Reverb G2?"),1800);
        assertNull(s.tick(2999));
        var request=s.tick(3000);assertNotNull(request);
        assertEquals("HP Reverb G2?",request.question());
        s.input(u("current",1,true,"HP Reverb G2?"),3100);
        assertNull(s.tick(4300));assertTrue(s.accepts(request));
    }

    @Test void recentPartialInputSurvivesListeningDeadlineWithoutSubmittingUnconfirmedText() {
        var s=state(true);s.open(0,"fold");
        s.input(u("ongoing",0,false,"부분 질문"),7000);
        assertNull(s.tick(8001));assertTrue(s.active());assertEquals("LISTENING",s.view(8001).phase());
        s.input(u("ongoing",1,false,"부분 질문 계속"),9000);
        assertNull(s.tick(16001));assertTrue(s.active());
        assertNull(s.tick(69001));assertTrue(s.active());assertEquals("input_unconfirmed",s.view(69001).reason());
        assertEquals("WAITING",s.view(69001).phase());assertEquals("",s.view(69001).draftText());
        assertEquals(0,s.diagnostics().get("bufferedQuestions"));assertFalse(s.inFlight());assertNull(s.pendingCommand(69001,0));
        assertNull(s.tick(69002));s.input(u("after-timeout",0,true,"confirmed question"),69003);
        assertNull(s.tick(70202));assertNotNull(s.tick(70203));
    }
    @Test void closeReasonIsPublishedInStateJsonAndContainsNoDraft() {
        var s=state(true);s.open(0,"fold");s.close("wake_no_question");
        var wire=new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(s.view(1));
        assertFalse(wire.path("active").asBoolean());assertEquals("wake_no_question",wire.path("reason").asText());
        assertEquals("",wire.path("draftText").asText());assertEquals("",wire.path("answerText").asText());
    }
    @Test void userCloseAndRecoverableProviderFailurePublishDistinctReasons() {
        var user=state(true);user.open(0,"fold");user.close("user_closed");
        var error=state(true);error.input(u("failure",0,true,"노바 질문"),0);var request=error.tick(1200);
        error.accepted(request,"turn");error.failed(request,"focus_answer_unavailable");
        assertEquals("user_closed",user.view(1300).reason());assertEquals("focus_answer_unavailable",error.view(1300).reason());
        assertFalse(user.active());assertTrue(error.active());assertNotEquals(user.view(1300).reason(),error.view(1300).reason());
        assertEquals("WAITING",error.view(1300).phase());assertFalse(error.inFlight());assertNull(error.pendingCommand(1300,0));
        error.answer(request,"turn","late","old-ticket",1301);assertEquals("",error.view(1301).answerText());
        error.input(u("recovery",0,true,"next question"),1302);assertNull(error.tick(2501));assertNotNull(error.tick(2502));
    }
    @Test void reasoningFreezesWithModelBeforeSnapshotAndNextQuestionUsesNewSetting() throws Exception {
        var mapper=new com.fasterxml.jackson.databind.ObjectMapper();
        var node=(com.fasterxml.jackson.databind.node.ObjectNode)mapper.valueToTree(NovaFocusSettings.defaults());
        node.put("enabled",true);node.put("reasoningPreset","FAST");
        node.set("snapshot",mapper.valueToTree(new NovaFocusSettings.Snapshot(true,"FOLD_REAR")));
        var s=new NovaFocusState("server",mapper.treeToValue(node,NovaFocusSettings.class));s.open(0,"lens");
        s.input(u("freeze",0,true,"질문"),0);assertNull(s.tick(1200,true,1));
        node.put("reasoningPreset","DEEP");s.configure(mapper.treeToValue(node,NovaFocusSettings.class),1201);
        var firstPhoto=s.pendingCommand(1201,1);assertNotNull(firstPhoto);assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(firstPhoto.requestId(),firstPhoto.captureId(),1300));assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(firstPhoto.requestId(),firstPhoto.captureId(),"QUJD","image/jpeg",1400));
        var frozen=s.tick(1500,true,2);assertNotNull(frozen);assertEquals("QUJD",frozen.imageBase64());
        assertEquals("FAST",mapper.valueToTree(frozen).path("reasoningPreset").asText());
        assertEquals(1,frozen.settingsVersion());
        s.close("user_closed");s.open(20001,"lens");s.input(u("next",0,true,"다음 질문"),20002);
        assertNull(s.tick(21202,true,2));var secondPhoto=s.pendingCommand(21202,2);assertNotNull(secondPhoto);assertEquals(NovaFocusState.CLAIM_GRANTED,s.claimSnapshot(secondPhoto.requestId(),secondPhoto.captureId(),21210));assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,s.acceptSnapshot(secondPhoto.requestId(),secondPhoto.captureId(),"REVG","image/jpeg",21220));var next=s.tick(21230,true,2);assertNotNull(next);assertEquals("REVG",next.imageBase64());
        assertEquals("DEEP",mapper.valueToTree(next).path("reasoningPreset").asText());
        assertEquals(frozen.answerSelection(),next.answerSelection());
    }
    @Test void safePartialReachesLensAndFinalVersionStaysStable() {
        var s=state(true);s.input(u("partial",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");
        org.springframework.test.util.ReflectionTestUtils.invokeMethod(s,"foldPartial",r,"turn","첫 문장입니다.");
        var early=s.view(1300);assertEquals("THINKING",early.phase());
        assertEquals("첫 문장입니다.",early.forTarget("fold").answerText());
        assertEquals("첫 문장입니다.",early.forTarget("lens").answerText());assertEquals("",early.renderReceiptTicket());
        var wire=new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(early.forTarget("fold"));
        assertFalse(wire.path("answerComplete").booleanValue());assertTrue(wire.path("answerPrefixStable").booleanValue());
        assertEquals("첫 문장입니다.",new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(early.forTarget("lens")).path("answerText").asText());
        long reserved=early.answerVersion();
        s.answer(r,"turn","첫 문장입니다. 다음 문장입니다.","ticket",1400);
        assertEquals(reserved,s.view(1400).answerVersion());
        assertEquals("첫 문장입니다. 다음 문장입니다.",s.view(1400).forTarget("lens").answerText());
    }
    @Test void bothPublicSurfacesProjectLabelsWhileInternalAndMainKeepSources() {
        var s=state(true);s.open(0,"lens");s.input(u("links",0,true,"노바 공식 사이트는?"),0);var r=s.tick(1200);s.accepted(r,"turn");
        String original="검색 중...\n공식 안내는 [스프링 문서](https://docs.spring.io/security)입니다.\n주소: https://example.org/help\n출처:\n- https://example.org/a\n- https://example.org/b";
        s.answer(r,"turn",original,"ticket",1300);
        assertEquals(original,s.view(1300).answerText());assertTrue(s.view(1300).answerText().contains("https://docs.spring.io/security"));
        assertMainEvidencePreserved("공식 안내는 스프링 문서입니다.","https://docs.spring.io/security",null);
        assertDisplayCoreOnly(s.view(1300),"공식 안내는 스프링 문서입니다.","출처","검색 중","docs.spring.io","example.org");
        assertEquals("ticket",s.view(1300).forTarget("lens").renderReceiptTicket());
    }
    @Test void splitLinkPartialNeverFlashesAndProjectionOnlyAppends() {
        var s=state(true);s.input(u("split",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");
        String previous="";
        for(String raw:java.util.List.of("첫 답입니다. [공식", "첫 답입니다. [공식 문서](htt", "첫 답입니다. [공식 문서](https://example.org)", "첫 답입니다. [공식 문서](https://example.org) 참고하세요.")) {
            s.foldPartial(r,"turn",raw);
            String visible=s.view(1300).forTarget("lens").answerText();
            assertTrue(visible.startsWith(previous),visible);assertFalse(visible.contains("htt"));assertFalse(visible.contains("["));
            previous=visible;
        }
        s.answer(r,"turn","첫 답입니다. [공식 문서](https://example.org) 참고하세요.","ticket",1400);
        assertTrue(s.view(1400).forTarget("lens").answerText().startsWith(previous));
        assertTrue(s.view(1400).forTarget("lens").answerText().contains("공식 문서 참고하세요."));
        s.close("user_closed");assertEquals("",s.view(1500).forTarget("lens").answerText());
    }
    @Test void urlOnlyFinalHasShortSafeNotice() {
        var s=state(true);s.input(u("url-only",0,true,"노바 주소는?"),0);var r=s.tick(1200);s.accepted(r,"turn");
        s.answer(r,"turn","https://example.org","ticket",1300);
        String lens=s.view(1300).forTarget("lens").answerText();assertFalse(lens.isBlank());assertFalse(lens.contains("https"));
    }
    @Test void markdownPartialsKeepThePublishedPrefixWhenFormattingCloses() {
        var s=state(true);s.input(u("bold",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");
        s.foldPartial(r,"turn","**중요합니다.");
        String first=s.view(1300).forTarget("lens").answerText();assertEquals("중요합니다.",first);
        s.foldPartial(r,"turn","**중요합니다.** 다음");
        assertEquals(first,s.view(1350).forTarget("lens").answerText());
        s.answer(r,"turn","**중요합니다.** 다음입니다.","ticket",1400);
        assertTrue(s.view(1400).forTarget("lens").answerText().startsWith(first));
    }
    @Test void literalBracketAndProseAfterSourceListRemainUseful() {
        String original="권장 입력은 [0, 1 범위입니다. 끝값 1은 제외하세요.\n출처:\n- [공식 문서](https://example.org)\n다음 단계는 설정을 저장하세요.";
        String lens=NovaFocusAnswerService.lensText(original,true);
        assertTrue(lens.contains("[0, 1 범위입니다. 끝값 1은 제외하세요."));
        assertTrue(lens.contains("다음 단계는 설정을 저장하세요."));
        assertFalse(lens.contains("https"));assertFalse(lens.contains("공식 문서"));
        assertEquals("출처가 없는 주장은 믿지 마세요.",NovaFocusAnswerService.lensText("출처가 없는 주장은 믿지 마세요.",true));
        assertEquals("공식 문서를 참고하세요.",NovaFocusAnswerService.lensText("[공식 문서][docs]를 참고하세요.\n[docs]: https://example.org",true));
    }
    @Test void comparisonsRemainProseWhileActualHtmlAndAutolinksDisappear() {
        assertEquals("조건은 x < 5이고 y > 2입니다.",NovaFocusAnswerService.lensText("조건은 x < 5이고 y > 2입니다.",true));
        assertEquals("공식 안내를 확인하세요.",NovaFocusAnswerService.lensText("<b>공식 안내</b>를 확인하세요. <https://example.org>",true));
    }
    @Test void stalePartialAndFailedStreamCannotPublishOrComplete() {
        var s=state(true);s.input(u("partial-fail",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");
        org.springframework.test.util.ReflectionTestUtils.invokeMethod(s,"foldPartial",r,"wrong-turn","잘못된 문장입니다.");
        assertEquals("",s.view(1300).forTarget("fold").answerText());
        org.springframework.test.util.ReflectionTestUtils.invokeMethod(s,"foldPartial",r,"turn","첫 문장입니다.");
        s.failed(r,"focus_stream_failed");
        org.springframework.test.util.ReflectionTestUtils.invokeMethod(s,"foldPartial",r,"turn","늦게 온 문장입니다.");
        assertEquals("",s.view(1400).forTarget("fold").answerText());assertTrue(s.active());
        assertEquals("focus_stream_failed",s.view(1400).reason());assertEquals("WAITING",s.view(1400).phase());
        assertFalse(s.inFlight());assertNull(s.pendingCommand(1400,0));assertFalse(s.accepts(r));
        assertFalse(s.receipt("server",r.activationId(),"turn",s.view(1400).answerVersion(),"ticket","presentation_done",1500));
        s.answer(r,"turn","late-answer","ticket",1600);assertEquals("",s.view(1600).answerText());
        s.input(u("after-stream-failure",0,true,"next question"),1601);assertNull(s.tick(2800));assertNotNull(s.tick(2801));
    }
    @Test void groundedOriginalStaysInternalAndMainWhileBothPublicSurfacesKeepCoreAndRejectLateCompletion(){
        var s=state(true);s.input(u("ground",0,true,"노바 질문"),0);var request=s.tick(1200);s.accepted(request,"turn");
        String source="https://fixture.invalid/grounded",header="원문 핵심입니다.\n[공식 문서]("+source+")\n",tail="원문".repeat(5000),original=header+tail;
        var metadata=new com.example.lms.learning.gemini.GeminiGateway.GroundingMetadata(java.util.List.of("query"),java.util.List.of(),java.util.List.of(),
            new com.example.lms.learning.gemini.GeminiGateway.SearchEntryPoint("<div>Suggestions</div>"));
        var grounded=new com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer(original,"gemini-fixture",metadata,java.util.List.of(original),true);
        s.answer(request,"turn",original,"receipt",1300,grounded);
        var internal=s.view(1300);assertSame(grounded,internal.grounding());assertEquals(original,internal.grounding().originalText());assertSame(metadata,internal.grounding().metadata());
        assertEquals(original.substring(0,8000),internal.answerText());assertEquals(8000,internal.answerText().length());
        assertMainEvidencePreserved("원문 핵심입니다.",source,grounded);
        assertDisplayCoreOnly(internal,"원문 핵심입니다.\n공식 문서\n"+tail.substring(0,8000-header.length()),"Suggestions","gemini-fixture","fixture.invalid","query");
        var phone=internal.forTarget("fold");assertTrue(phone.answerText().contains("원문 핵심입니다."));assertNull(phone.grounding());
        assertEquals("fold",phone.renderTarget());assertEquals("receipt",phone.renderReceiptTicket());
        var lens=internal.forTarget("lens");assertNull(lens.grounding());assertNull(lens.renderReceiptTicket());assertEquals(phone.answerText(),lens.answerText());
        s.close("user_closed");s.answer(request,"turn",original,"late",1400,grounded);
        assertNull(s.view(1400).grounding());assertEquals("",s.view(1400).answerText());assertFalse(s.active());assertDisplayCoreOnly(s.view(1400),"");
    }
    private static void assertDisplayCoreOnly(NovaFocusState.View internal,String expected,String... privateValues){
        var json=new com.fasterxml.jackson.databind.ObjectMapper();
        var wires=new java.util.ArrayList<com.fasterxml.jackson.databind.JsonNode>();wires.add(json.valueToTree(internal));
        for(String surface:java.util.List.of("fold","lens")){
            var view=internal.forTarget(surface);assertEquals(expected,view.answerText(),surface);assertNull(view.grounding(),surface);assertNull(view.modelOutcome(),surface);
            assertEquals(internal.activationId(),view.activationId());assertEquals(internal.turnId(),view.turnId());assertEquals(internal.answerVersion(),view.answerVersion());
            wires.add(json.valueToTree(view));
        }
        for(var wire:wires){
            assertEquals(expected,wire.path("answerText").asText());
            for(String field:java.util.List.of("grounding","modelOutcome","requestedModel","requestedSelectionMode","effectiveModel","effectiveRoute","isFallback","fallbackReasonCode","originalError"))assertFalse(wire.has(field),field);
            String visible=wire.toString();for(String forbidden:java.util.List.of("https://","http://","www.","TRACE_JSON","TRACE_HTML"))assertFalse(visible.contains(forbidden),forbidden);
            for(String forbidden:privateValues)assertFalse(visible.contains(forbidden),forbidden);
        }
    }
    private static void assertMainEvidencePreserved(String core,String source,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding){
        var citation=new com.example.lms.dto.RagEvidenceMetadata("W1","WEB","공식 문서",source,null,null,null,1,0.9,"fixture");
        var main=new com.example.lms.service.ChatResult(core+"\n"+source,"fixture-main-model",true,java.util.Set.of(source),java.util.List.of(citation),grounding);
        assertEquals(core+"\n"+source,main.content());assertEquals(java.util.Set.of(source),main.evidence());assertSame(citation,main.evidenceMetadata().get(0));assertSame(grounding,main.grounding());
        var json=new com.fasterxml.jackson.databind.ObjectMapper();var wire=json.valueToTree(main);
        assertTrue(wire.path("content").asText().contains(source));assertEquals(source,wire.path("evidenceMetadata").get(0).path("source").asText());assertEquals("fixture-main-model",wire.path("modelUsed").asText());
        var token=com.example.lms.dto.ChatStreamEvent.token(main.content());assertEquals(main.content(),token.data());assertTrue(json.valueToTree(token).path("data").asText().contains(source));
        var evidence=com.example.lms.dto.ChatStreamEvent.evidence(main.evidenceMetadata());assertEquals(source,json.valueToTree(evidence).path("evidence").get(0).path("source").asText());
    }
    @Test void acceptedQuestionFreezesSearchSettingUntilNextQuestion() throws Exception {
        var mapper=new com.fasterxml.jackson.databind.ObjectMapper();
        var node=(com.fasterxml.jackson.databind.node.ObjectNode)mapper.valueToTree(NovaFocusSettings.defaults());
        node.put("enabled",true);node.put("webSearchEnabled",false);
        var s=new NovaFocusState("server",mapper.treeToValue(node,NovaFocusSettings.class));
        s.input(u("search",0,true,"노바 공식 자료를 찾아줘"),0);var request=s.tick(1200);
        node.put("webSearchEnabled",true);s.settings=mapper.treeToValue(node,NovaFocusSettings.class);
        assertFalse(mapper.valueToTree(request).path("webSearchEnabled").booleanValue());
        assertTrue(mapper.valueToTree(request).hasNonNull("webSearchEnabled"));
    }
    @Test void audioEpochDropsOnlyUnconfirmedPartsAndSeparatesReusedAsrIds(){
        var s=state(true);s.sourceNamespace("assist:1");
        s.input(u("a",0,true,"노바 first"),0);s.input(u("b",0,false,"unfinished"),10);
        s.sourceNamespace("assist:2");assertEquals("first",s.view(20).draftText());
        s.input(u("a",0,true,"second"),30);
        var request=s.tick(1230);assertNotNull(request);assertEquals("first second",request.question());
    }
    @Test void audioEpochCannotCarryAnUnconfirmedWakeIntoNextSegment(){
        var s=state(true);s.sourceNamespace("assist:1");s.input(u("a",0,false,"노바 draft"),0);
        s.sourceNamespace("assist:2");assertFalse(s.active());
        assertFalse(s.input(u("a",0,true,"unrelated"),100));assertNull(s.tick(5000));
    }
    @Test void audioEpochOldRequestCannotCancelNextTurnInSameActivation(){
        var s=state(true);s.sourceNamespace("assist:1");s.input(u("a",0,true,"노바 first"),0);
        var first=s.tick(1200);s.accepted(first,"first");s.answer(first,"first","answer","ticket",1300);
        s.receipt("server",first.activationId(),"first",1,"ticket","first_visible",1400);
        s.receipt("server",first.activationId(),"first",1,"ticket","presentation_done",1500);
        s.sourceNamespace("assist:2");s.input(u("a",0,true,"second"),1600);
        long deadline=1500+s.view(1500).presentation().tailHoldMs();
        assertNull(s.tick(2799));assertNull(s.tick(2800,false));var second=s.tick(2800,true);
        assertNotNull(second);assertTrue(s.accepts(second));assertFalse(s.accepts(first));assertNotEquals(first.requestId(),second.requestId());
        assertNull(s.tick(deadline-1));assertEquals("answer",s.view(deadline-1).answerText());assertEquals("first",s.view(deadline-1).questionText());
        assertTrue(s.accepts(second));s.failed(first,"late_failure");assertTrue(s.accepts(second));
    }
    @Test void failedQuestionSurvivesNextConfirmationWithRetryAffordance(){
        var s=state(true);var json=new com.fasterxml.jackson.databind.ObjectMapper();
        s.input(u("a",0,true,"노바 실패한 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");
        s.failed(r,"focus_answer_unavailable");
        var first=json.valueToTree(s.view(1300));
        assertEquals("실패한 질문",first.path("questionText").asText());assertEquals("focus_answer_unavailable",first.path("reason").asText());
        assertTrue(first.path("failedQuestionText").isMissingNode()||first.path("failedQuestionText").isNull());
        s.input(u("b",0,true,"다음 질문"),1400);var next=s.tick(2600);
        assertNotNull(next);assertEquals("다음 질문",next.question());
        var view=json.valueToTree(s.view(2600));
        assertEquals("다음 질문",view.path("questionText").asText());
        assertEquals("실패한 질문",view.path("failedQuestionText").asText());
        assertTrue(view.path("failedQuestionRetryable").asBoolean());
        s.accepted(next,"next-turn");s.answer(next,"next-turn","답변","ticket",2700);
        var done=json.valueToTree(s.view(2700));
        assertTrue(done.path("failedQuestionText").isMissingNode()||done.path("failedQuestionText").isNull());
        presented(s,2701);s.input(u("c",0,true,"셋째 질문"),2800);var third=s.tick(4000);s.accepted(third,"third-turn");
        s.failed(third,"model_unavailable");
        s.input(u("d",0,true,"넷째 질문"),4100);var fourth=s.tick(5300);
        assertNotNull(fourth);
        var again=json.valueToTree(s.view(5300));
        assertEquals("셋째 질문",again.path("failedQuestionText").asText());
        assertTrue(again.path("failedQuestionRetryable").asBoolean());
    }
    NovaFocusState state(boolean enabled){var d=NovaFocusSettings.defaults();return new NovaFocusState("server",new NovaFocusSettings(enabled,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation()));}
    ConversateQuestionPolicy.Utterance u(String id,int revision,boolean fin,String text){return new ConversateQuestionPolicy.Utterance(id,id,revision,fin,text);}
    @Test void disabledVoiceDoesNotActivateButManualOpenWorks(){
        var s=state(false);assertFalse(s.input(u("a",0,true,"노바 설명해줘"),0));assertFalse(s.active());s.open(1,"fold");assertTrue(s.active());
        s.input(u("b",0,true,"두 번째 질문"),2);assertNotNull(s.tick(1202));
    }
    @Test void interimWakeCanRetractAndQuietNeverFinalizesInterim(){
        var s=state(true);s.input(u("a",0,false,"노바"),0);assertEquals("WAKE_PREVIEW",s.view(0).phase());
        s.input(u("a",1,false,"노바카인"),100);assertFalse(s.active());assertNull(s.tick(4000));
        s.input(u("b",0,false,"노바 원리를 설명해줘"),5000);assertNull(s.tick(7000));
        s.input(u("b",1,true,"노바 원리를 설명해줘"),7100);assertNull(s.tick(8200));assertEquals("원리를 설명해줘",s.tick(8300).question());
        assertNull(s.tick(9000));
    }
    @Test void finalCharacterReceiptStartsIdleOnceAndIdleKeepsCompletedAnswerAndFocus(){
        var s=state(true);s.input(u("a",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");s.answer(r,"turn","가".repeat(600),"receipt",2000);
        assertTrue(s.receipt("server",r.activationId(),"turn",1,"receipt","first_visible",2200));
        assertNull(s.tick(24000));assertTrue(s.active());assertEquals(0,s.view(24000).idleRemainingMs());
        assertTrue(s.receipt("server",r.activationId(),"turn",1,"receipt","presentation_done",51000));
        assertEquals(20000,s.view(51000).idleRemainingMs());
        s.receipt("server",r.activationId(),"turn",1,"receipt","presentation_done",60000);assertEquals(11000,s.view(60000).idleRemainingMs());
        s.tick(71000);assertTrue(s.active());assertEquals("idle_timeout",s.view(71000).reason());
        assertEquals(0,s.view(71000).idleRemainingMs());assertEquals(600,s.view(71000).answerText().length());
        assertFalse(s.inFlight());assertNull(s.pendingCommand(71000,0));
        s.receipt("server",r.activationId(),"turn",1,"receipt","presentation_done",71001);assertEquals(0,s.view(71001).idleRemainingMs());
        s.input(u("after-idle",0,true,"next question"),71002);assertNull(s.tick(72201));assertNotNull(s.tick(72202));
    }
    @Test void clippedProjectionPreservesUnicodeAndPointsToFullDurableHistory(){
        var s=state(false);s.open(0,"fold");s.typed("r","question",0);var request=s.tick(1200);s.accepted(request,"turn");
        s.answer(request,"turn","😀".repeat(8001),"ticket",1300);
        var view=s.view(1300);assertEquals(8000,view.answerText().codePointCount(0,view.answerText().length()));
        assertTrue(view.answerTruncated());assertTrue(view.hasMoreOnFold());assertTrue(view.forTarget("lens").hasMoreOnFold());
    }
    @Test void lateCompletionAndStaleReceiptsCannotReopen(){
        var s=state(true);s.input(u("a",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");s.close("closed");
        s.answer(r,"turn","late","ticket",2000);assertFalse(s.active());assertFalse(s.receipt("server",r.activationId(),"turn",1,"ticket","presentation_done",3000));
        assertFalse(s.input(u("a",0,true,"노바 질문"),4000));assertFalse(s.active());
    }
    @Test void nextQuestionWaitsForQuietAndCapacityAndNewPositionCanRepeatText(){
        var s=state(true);s.input(u("a",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");
        s.input(u("b",0,false,"질문"),1500);s.input(u("b",1,true,"질문"),1600);assertNull(s.tick(3000));
        s.answer(r,"turn","답변","ticket",3100);s.receipt("server",r.activationId(),"turn",1,"ticket","first_visible",3200);
        assertNull(s.tick(3200,false));assertNull(s.tick(3200,true),"first visible is not output complete");assertTrue(s.receipt("server",r.activationId(),"turn",1,"ticket","presentation_done",3201));var next=s.tick(3202,true);assertNotNull(next);assertEquals("질문",next.question());
        assertNotEquals(r.requestId(),next.requestId());assertFalse(s.accepts(r));
        assertFalse(s.receipt("server",r.activationId(),"turn",1,"ticket","presentation_done",4000));
        long deadline=4000+s.view(4000).presentation().tailHoldMs();assertNull(s.tick(deadline-1));
        assertEquals("답변",s.view(deadline-1).answerText());assertEquals("turn",s.view(deadline-1).turnId());
        s.accepted(next,"next-turn");s.answer(next,"next-turn","next-answer","next-ticket",deadline);
        assertNull(s.tick(deadline+1));assertEquals("next-answer",s.view(deadline+1).answerText());
    }
    @Test void typedRequestIdentitySurvivesServerAndActivationChange(){
        var first=state(false);first.sourceNamespace("old-capture");first.open(0,"fold");first.typed("request-1","question",0);var a=first.tick(1200);
        var second=state(false);second.sourceNamespace("new-capture");second.open(0,"fold");second.typed("request-1","question",0);var b=second.tick(1200);
        assertEquals(a.requestId(),b.requestId());assertNotEquals(a.activationId(),b.activationId());
        assertEquals(NovaFocusState.typedRequestId("request-1"),a.requestId());
    }
    @Test void rejectedManualOverflowDoesNotConsumeItsRetryIdentity(){
        var s=state(false);s.open(0,"fold");s.typed("first","first question",0);
        var full=assertThrows(IllegalArgumentException.class,()->s.typed("retry","next question",10));
        assertEquals("focus_next_question_full",full.getMessage());
        var first=s.tick(1200);assertEquals("first question",first.question());s.accepted(first,"turn");
        s.typed("retry","next question",1300);assertEquals("",s.view(1300).draftText());assertEquals(1,s.diagnostics().get("bufferedQuestions"));
        s.answer(first,"turn","answer","ticket",1400);
        s.receipt("server",first.activationId(),"turn",1,"ticket","first_visible",1500);
        s.receipt("server",first.activationId(),"turn",1,"ticket","presentation_done",2600);
        var next=s.tick(2601);assertNotNull(next);assertEquals(NovaFocusState.typedRequestId("retry"),next.requestId());
    }
    @Test void threeCompletedQuestionsDrainOnceAndFourthIsExplicitlyDeferred(){
        var s=state(true);s.input(u("a",0,true,"노바 질문"),0);var r=s.tick(1200);s.accepted(r,"turn");
        s.input(u("b",0,true,"다음 질문"),1300);s.input(u("c",0,true,"추가 질문"),2600);
        assertEquals("",s.view(2600).draftText());assertEquals(2,s.diagnostics().get("bufferedQuestions"));
        assertEquals(new java.util.HashSet<>(java.util.List.of("active","phase","stateVersion","answerVersion","bufferedQuestions","snapshotPending","captureAttempts","capturesCompleted","duplicateSuppressed","captureGrants","textFallbacks","wakeKind","snapshot.trigger","snapshot.outcome","snapshot.sources","snapshot.claimed","snapshot.accepted","snapshot.failed")),s.diagnostics().keySet());
        for(String key:java.util.List.of("snapshot.sources","snapshot.claimed","snapshot.accepted","snapshot.failed"))
            assertEquals(java.util.List.of(),s.diagnostics().get(key),"no snapshot source data in the text-only queue");
        s.answer(r,"turn","답변","ticket",2700);s.receipt("server",r.activationId(),"turn",1,"ticket","first_visible",2800);
        s.receipt("server",r.activationId(),"turn",1,"ticket","presentation_done",3000);
        s.input(u("d",0,true,"third queued"),3801);s.input(u("overflow",0,true,"fourth queued"),5002);
        assertEquals(3,s.diagnostics().get("bufferedQuestions"));assertEquals("focus_next_question_full",s.view(5002).reason());
        long deadline=3000+s.view(3000).presentation().tailHoldMs();assertNull(s.tick(deadline-1,false));
        assertEquals("답변",s.view(deadline-1).answerText());assertEquals("third queued",s.view(deadline-1).draftText());
        var ids=new java.util.HashSet<String>();String[] expected=new String[]{"다음 질문","추가 질문","third queued"};
        for(int index=0;index<expected.length;index++){
            var next=s.tick(deadline+index);assertNotNull(next);assertEquals(expected[index],next.question());assertTrue(ids.add(next.requestId()));
            assertNull(s.tick(deadline+index));s.accepted(next,"queued-"+index);s.answer(next,"queued-"+index,"answer-"+index,"ticket-"+index,deadline+index);presented(s,deadline+index);
        }
        assertEquals(3,ids.size());assertEquals(0,s.diagnostics().get("bufferedQuestions"));assertNull(s.tick(deadline+3));
        s.input(u("b",0,true,"다음 질문"),deadline+4);assertNull(s.tick(deadline+1204));
    }
    @Test void sameCaptureFinalReplayIsStableButNewCaptureCanReuseAsrCounter(){
        var a=state(true);a.sourceNamespace("capture:1");a.input(u("asr-1",0,true,"노바 질문"),0);var first=a.tick(1200);
        var b=state(true);b.sourceNamespace("capture:1");b.input(u("asr-1",0,true,"노바 질문"),0);assertEquals(first.requestId(),b.tick(1200).requestId());
        var c=state(true);c.sourceNamespace("capture:2");c.input(u("asr-1",0,true,"노바 질문"),0);assertNotEquals(first.requestId(),c.tick(1200).requestId());
        a.close("capture_changed");a.sourceNamespace("capture:1");
        assertFalse(a.input(u("asr-1",0,true,"노바 질문"),2000));
        a.sourceNamespace("capture:2");assertTrue(a.input(u("asr-1",0,true,"노바 새로운 질문"),3000));
        var next=a.tick(4200);assertNotNull(next);assertNotEquals(first.requestId(),next.requestId());
        assertEquals("새로운 질문",next.question());
    }
}
