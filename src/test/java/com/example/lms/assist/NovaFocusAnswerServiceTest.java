package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.llm.ModelSelectionException;
import com.example.lms.service.*;
import com.example.lms.service.chat.*;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class NovaFocusAnswerServiceTest {
    @Test void nullRoomGuestUsesRealAdapterWithoutSessionRegistryOrPersistentContext()throws Exception {
        var chat=mock(ChatService.class);var runs=spy(new ChatRunRegistry());
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
                new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"fixed-fixture"),0,400,false,false);
        when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{
            ChatRequestDto request=call.getArgument(0);ChatConversationContext context=call.getArgument(2);
            assertNull(request.getSessionId());assertEquals("EPHEMERAL",request.getMemoryMode());assertFalse(request.isUseRag());
            assertNull(ChatRunExecutionContext.current());assertFalse(ChatRunExecutionContext.isAcceptedExecution());
            assertTrue(context.present());assertTrue(context.memoryText().isEmpty());
            return ChatResult.of("Synthetic guest answer.","fixed-fixture",false);
        });
        try{
            assertEquals("Synthetic guest answer.",adapter.answer(null,"Synthetic guest question",memory));
            assertDoesNotThrow(()->adapter.cancel(null));
            verify(chat).continueChat(any(),isNull(),any());verifyNoInteractions(runs);
            assertNull(ChatRunExecutionContext.current());assertFalse(ChatRunExecutionContext.isAcceptedExecution());
            assertTrue(((Map<?,?>)ReflectionTestUtils.getField(adapter,"active")).isEmpty());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void simultaneousNullRoomGuestsRemainIndependentInActualAdapter()throws Exception {
        var chat=mock(ChatService.class);var runs=spy(new ChatRunRegistry());
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
                new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"fixed-fixture"),0,400,false,false);
        var ready=new CountDownLatch(2);var pool=Executors.newFixedThreadPool(2);
        when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{
            ChatRequestDto request=call.getArgument(0);assertNull(request.getSessionId());assertNull(ChatRunExecutionContext.current());
            ready.countDown();assertTrue(ready.await(2,TimeUnit.SECONDS));
            return ChatResult.of("Answer for "+request.getMessage(),"fixed-fixture",false);
        });
        try{
            var a=pool.submit(()->adapter.answer(null,"guest-a",memory));var b=pool.submit(()->adapter.answer(null,"guest-b",memory));
            assertEquals("Answer for guest-a",a.get(5,TimeUnit.SECONDS));assertEquals("Answer for guest-b",b.get(5,TimeUnit.SECONDS));
            verifyNoInteractions(runs);verify(chat,times(2)).continueChat(any(),isNull(),any());
        }finally{pool.shutdownNow();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void nullRoomRetainsFiniteBudgetAndRejectsAnInheritedUserRun()throws Exception {
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
                new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"fixed-fixture"),0,400,false,false);
        var previous=com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{
            assertFalse(ChatRunExecutionContext.isAcceptedExecution());assertTrue(ChatRunExecutionContext.capRequestWait(10000)<=5000);
            return ChatResult.of("Synthetic guest answer.","fixed-fixture",false);
        });
        try{
            var budget=new com.abandonware.ai.addons.budget.TimeBudget(5000);
            com.abandonware.ai.addons.budget.TimeBudgetContext.set(budget);
            assertEquals("Synthetic guest answer.",adapter.answer(null,"Synthetic",memory));
            assertSame(budget,com.abandonware.ai.addons.budget.TimeBudgetContext.get());
            com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(1000));
            assertEquals("focus_budget_exhausted",assertThrows(CancellationException.class,
                    ()->adapter.answer(null,"insufficient budget",memory)).getMessage());
            var existing=runs.beginOrJoin(73L).context();
            try(var binding=ChatRunExecutionContext.bind(existing)){
                var failure=assertThrows(IllegalStateException.class,()->adapter.answer(null,"not inherited",memory));
                assertEquals("focus_run_scope_conflict",failure.getMessage());assertSame(existing,ChatRunExecutionContext.current());
            }
            verify(chat,times(1)).continueChat(any(),isNull(),any());
        }finally{if(previous==null)com.abandonware.ai.addons.budget.TimeBudgetContext.clear();else com.abandonware.ai.addons.budget.TimeBudgetContext.set(previous);ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"HP Reverb G2 specs?","Ray-Ban Meta specs?","Meta Ray-Ban Display specs?"})
    void confirmedProductQuestionAndOldContextReachWorkflowWithoutCorrectionOrSearchPermission(String question) throws Exception {
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("Synthetic answer, unverified.","fixed-fixture",false));
        var old=new NovaFocusHistoryService.Pair(1,"old","COMPLETE","Even Realities G2?","Old memory, unverified.");
        var memory=new NovaFocusHistoryService.Context(List.of(old),"",List.of(),List.of(),
                new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"fixed-fixture"),4,400,false,false);
        try {
            adapter.answer(7L,question,memory);
            var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
            var context=org.mockito.ArgumentCaptor.forClass(ChatConversationContext.class);
            verify(chat).continueChat(request.capture(),isNull(),context.capture());
            assertEquals(question,request.getValue().getMessage());assertNull(request.getValue().getSessionId());
            assertTrue(context.getValue().present());assertTrue(context.getValue().interpretationHistory().stream()
                    .anyMatch(line->line.contains("Even Realities G2")));
            assertFalse(request.getValue().isUseWebSearch());assertFalse(context.getValue().focusGoogleSearchAllowed());
            assertEquals(com.example.lms.gptsearch.dto.SearchMode.OFF,request.getValue().getSearchMode());
            assertEquals("fixed-fixture",request.getValue().getModel());
        } finally {ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"completed","changed","failed"})
    void publishedFixedOAuthPrefixNeverStartsUnknownWebRetryOrAcceptsRevision(String outcome) throws Exception {
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        var seen=new java.util.concurrent.CopyOnWriteArrayList<String>();
        when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{
            ChatRequestDto request=call.getArgument(0);
            assertEquals("chatgpt-oauth:gpt-5.6-luna",request.getModel());assertTrue(request.isStrictModelSelection());
            assertEquals("FACT",request.getMode());assertEquals(Boolean.FALSE,request.getPolish());
            assertFalse(request.isUseWebSearch());assertFalse(request.isUseRag());
            var run=ChatRunExecutionContext.current();
            try(var permit=run.permitFoldStreaming(true);var stage=ChatRunExecutionContext.bindProviderTextStage("chat_draft")){
                ChatRunExecutionContext.providerTextConsumer().accept("모르겠습니다. "+"x".repeat(40));
            }
            if(outcome.equals("failed"))throw new ModelSelectionException("backend_unavailable");
            return ChatResult.of(outcome.equals("changed")?"다른 답변입니다.":"모르겠습니다.","gpt-5.6-luna",false);
        });
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"chatgpt-oauth:gpt-5.6-luna"),4,400,false,true);
        try{
            if(outcome.equals("completed"))assertEquals("모르겠습니다.",adapter.answerResult(9755L,"일반 질문",null,null,memory,null,()->true,seen::add).text());
            else assertThrows(RuntimeException.class,()->adapter.answerResult(9755L,"일반 질문",null,null,memory,null,()->true,seen::add));
            assertEquals(List.of("모르겠습니다."),seen);verify(chat,times(1)).continueChat(any(),isNull(),any());
            if(!outcome.equals("failed"))assertEquals(0L,((Number)NovaFocusAnswerService.diagnosticTrace().get("focus.selection.fallbackCount")).longValue());
            assertTrue(((Number)NovaFocusAnswerService.diagnosticTrace().get("focus.stream.publishedChars")).intValue()>0);
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void explicitOnAllowsSelectedModelToChooseSearchWithoutForcingGenericRetrieval() throws Exception {
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("안녕하세요","gemini-fixture",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"gemini-fixture"),4,400,false,true);
        try {
            assertEquals("안녕하세요",adapter.answer(7L,"안녕?",memory));
            var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);var context=org.mockito.ArgumentCaptor.forClass(ChatConversationContext.class);
            verify(chat).continueChat(request.capture(),isNull(),context.capture());
            assertFalse(request.getValue().isUseWebSearch());assertTrue(context.getValue().focusGoogleSearchAllowed());
            assertEquals("gemini-fixture",request.getValue().getModel());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void selectedGeminiGroundingKeepsOriginalAndPermissionInInternalContext() throws Exception {
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        String original="원문 그대로";
        var metadata=new com.example.lms.learning.gemini.GeminiGateway.GroundingMetadata(List.of("query"),List.of(
            new com.example.lms.learning.gemini.GeminiGateway.GroundingChunk(new com.example.lms.learning.gemini.GeminiGateway.WebSource("https://example.com/source","Source"))),
            List.of(new com.example.lms.learning.gemini.GeminiGateway.GroundingSupport(new com.example.lms.learning.gemini.GeminiGateway.Segment(0,0,16,original),List.of(0),List.of())),
            new com.example.lms.learning.gemini.GeminiGateway.SearchEntryPoint("<div>Suggestions</div>"));
        var grounding=new com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer(original,"gemini-selected-fixture",metadata,List.of(original),true);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(new ChatResult(original,"gemini-selected-fixture",false,Set.of(),List.of(),grounding));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"gemini-selected-fixture"),4,400,false,true);
        try {
            var result=adapter.answerResult(7L,"최신 공식 자료를 웹에서 찾아줘",null,null,memory,null,()->true);
            assertEquals(original,result.text());assertSame(grounding,result.grounding());
            var context=org.mockito.ArgumentCaptor.forClass(ChatConversationContext.class);
            var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);verify(chat).continueChat(request.capture(),isNull(),context.capture());
            assertTrue(context.getValue().focusGoogleSearchAllowed());assertEquals("gemini-selected-fixture",request.getValue().getModel());
            assertTrue(request.getValue().isStrictModelSelection());
            when(chat.continueChat(any(),isNull(),any())).thenReturn(new ChatResult("changed body","gemini-selected-fixture",false,Set.of(),List.of(),grounding));
            var held=assertThrows(IllegalStateException.class,()->adapter.answerResult(7L,"웹에서 찾아줘",null,null,memory,null,()->true));
            assertEquals("focus_grounding_publication_held",held.getMessage());
        } finally {ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void explicitSearchOffBlocksInitialJevAndUnknownRetryWithoutChangingFixedModel() throws Exception {
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var requests=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var calls=new java.util.concurrent.atomic.AtomicInteger();
        var advisor=new JevDecisionAdvisor(new MockEnvironment().withProperty("demo.jev.mode","on").withProperty("demo.jev.free-window-end","2999-01-01T00:00:00Z"),java.time.Clock.systemUTC(),
            req->{calls.incrementAndGet();return new JevDecisionAdvisor.EvalResponse(200,JevDecisionAdvisor.Verdict.WEB,null,null);},name->"fixture-key");
        ReflectionTestUtils.setField(adapter,"jevAdvisor",advisor);ReflectionTestUtils.setField(adapter,"webAggressiveEnabled",true);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("모르겠습니다","pinned-model",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"pinned-model"),3,400,false,false);
        try {
            assertEquals("모르겠습니다",adapter.answer(7L,"최신 공식 자료를 웹에서 찾아줘",memory));
            verify(chat,times(1)).continueChat(requests.capture(),isNull(),any());assertEquals(0,calls.get());
            assertFalse(requests.getValue().isUseWebSearch());assertEquals(0,requests.getValue().getWebTopK());
            assertEquals(com.example.lms.gptsearch.dto.SearchMode.OFF,requests.getValue().getSearchMode());
            assertEquals("pinned-model",requests.getValue().getModel());assertTrue(requests.getValue().isStrictModelSelection());
            assertEquals("off",NovaFocusAnswerService.diagnosticTrace().get("focus.search.groundingStatus"));
            clearInvocations(chat);assertThrows(CancellationException.class,()->adapter.answer(7L,"late",memory,()->false));verifyNoInteractions(chat);
        } finally {advisor.close();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void publicAutoEvidenceAndExactCancellationKeepHistoryOutOfPublicDto() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(new NovaFocusHistoryService.Pair(1,"t","COMPLETED","이름은?","별빛")),"",List.of());
        try{
            assertEquals("합성 응답",adapter.answer(7L,"아까 정한 이름은?",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertFalse(request.getValue().isUseWebSearch());assertFalse(request.getValue().isUseRag());
            assertNull(request.getValue().getSessionId());assertEquals("EPHEMERAL",request.getValue().getMemoryMode());
            clearInvocations(chat);
            adapter.answer(7L,"공식 자료를 찾아 확인해줘",memory);
            verify(chat).continueChat(request.capture(),isNull(),any());assertTrue(request.getValue().isUseWebSearch());assertFalse(request.getValue().isUseRag());
            clearInvocations(chat);
            assertThrows(CancellationException.class,()->adapter.answer(7L,"closed",memory,()->false));verifyNoInteractions(chat);
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));ChatRunExecutionContext.throwIfCancelled();return ChatResult.of("late","recording",false);});
            var executor=Executors.newSingleThreadExecutor();
            try{var future=executor.submit(()->adapter.answer(7L,"질문",memory));assertTrue(entered.await(3,TimeUnit.SECONDS));adapter.cancel(7L);release.countDown();
                assertThrows(ExecutionException.class,()->future.get(3,TimeUnit.SECONDS));assertNull(ChatRunExecutionContext.current());
            }finally{release.countDown();executor.shutdownNow();}
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void jevVerdictReachesFocusTraceAndSteersSearchModeOnly() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var env=new MockEnvironment().withProperty("demo.jev.mode","on").withProperty("demo.jev.free-window-end","2999-01-01T00:00:00Z");
        var count=new java.util.concurrent.atomic.AtomicInteger();
        var advisor=new JevDecisionAdvisor(env,java.time.Clock.systemUTC(),
            req->{count.incrementAndGet();return new JevDecisionAdvisor.EvalResponse(200,JevDecisionAdvisor.Verdict.RECENT_ONLY,null,null);},name->"fixture-key");
        ReflectionTestUtils.setField(adapter,"jevAdvisor",advisor);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            // 공식 자료를 찾아 확인해줘 wants web deterministically; a RECENT_ONLY verdict narrows it off.
            assertEquals("합성 응답",adapter.answer(7L,"공식 자료를 찾아 확인해줘",memory));
            assertEquals(1,count.get(),"one confirmed question = at most one evaluate call");
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertFalse(request.getValue().isUseWebSearch());
            var trace=NovaFocusAnswerService.diagnosticTrace();
            assertEquals("RECENT_ONLY",trace.get("focus.jev.decision"));assertEquals("ok",trace.get("focus.jev.reasonCode"));
            assertEquals(true,trace.get("focus.jev.applied"));assertEquals("on",trace.get("focus.jev.mode"));
            assertNotEquals(trace.get("focus.jev.decision"),trace.get("focus.selection.mode"),"model selection and Jev verdict stay separate");
        }finally{advisor.close();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void jevShadowLeavesWebDecisionAndMarksDefer() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var env=new MockEnvironment().withProperty("demo.jev.mode","shadow").withProperty("demo.jev.free-window-end","2999-01-01T00:00:00Z");
        var count=new java.util.concurrent.atomic.AtomicInteger();
        var advisor=new JevDecisionAdvisor(env,java.time.Clock.systemUTC(),
            req->{count.incrementAndGet();return new JevDecisionAdvisor.EvalResponse(200,JevDecisionAdvisor.Verdict.RECENT_ONLY,null,null);},name->"fixture-key");
        ReflectionTestUtils.setField(adapter,"jevAdvisor",advisor);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals("합성 응답",adapter.answer(7L,"공식 자료를 찾아 확인해줘",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertTrue(request.getValue().isUseWebSearch(),"SHADOW never changes the deterministic route");
            var trace=NovaFocusAnswerService.diagnosticTrace();
            assertEquals("defer",trace.get("focus.jev.decision"));assertEquals("shadow",trace.get("focus.jev.reasonCode"));
            assertEquals(false,trace.get("focus.jev.applied"));assertEquals("shadow",trace.get("focus.jev.mode"));
        }finally{advisor.close();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void jevOffAndMissingAdvisorBothDefer() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var count=new java.util.concurrent.atomic.AtomicInteger();
        var env=new MockEnvironment();
        var advisor=new JevDecisionAdvisor(env,java.time.Clock.systemUTC(),
            req->{count.incrementAndGet();return new JevDecisionAdvisor.EvalResponse(200,JevDecisionAdvisor.Verdict.WEB,null,null);},name->"fixture-key");
        ReflectionTestUtils.setField(adapter,"jevAdvisor",advisor);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals("합성 응답",adapter.answer(7L,"공식 자료를 찾아 확인해줘",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertTrue(request.getValue().isUseWebSearch());
            assertEquals(0,count.get(),"OFF mode must not call the Gateway");
            var trace=NovaFocusAnswerService.diagnosticTrace();
            assertEquals("off",trace.get("focus.jev.decision"));assertEquals("disabled",trace.get("focus.jev.reasonCode"));
        }finally{advisor.close();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void imageQuestionCarriesExactlyOneImageAndSnapshotSource() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("보이는 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals("보이는 응답",adapter.answer(7L,"이거 뭐야?","QUJD","image/jpeg",memory,null,()->true));
            verify(chat).continueChat(request.capture(),isNull(),any());
            var dto=request.getValue();
            assertEquals("QUJD",dto.getImageBase64());assertEquals("image/jpeg",dto.getImageMediaType());
            assertEquals("focus_snapshot",dto.getSnapshotSource());
            assertFalse(dto.isUseWebSearch());assertFalse(dto.isUseRag());assertEquals(0,dto.getWebTopK());
            assertEquals("EPHEMERAL",dto.getMemoryMode());assertNull(dto.getSessionId());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void visionUnavailableFallsBackToSameQuestionWithoutImageOnce() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        when(chat.continueChat(any(),isNull(),any()))
            .thenReturn(ChatResult.of("evidence_needed: vision_model_unavailable","vision:unavailable",false))
            .thenReturn(ChatResult.of("텍스트 응답","text-model",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            var answer=adapter.answer(7L,"이거 뭐야?","QUJD","image/jpeg",memory,null,()->true);
            assertTrue(answer.startsWith("사진 분석 모델이 준비되지 않아"));assertTrue(answer.contains("텍스트 응답"));
            verify(chat,times(2)).continueChat(request.capture(),isNull(),any());
            var calls=request.getAllValues();
            assertEquals("QUJD",calls.get(0).getImageBase64());assertEquals("focus_snapshot",calls.get(0).getSnapshotSource());
            assertNull(calls.get(1).getImageBase64());assertNull(calls.get(1).getSnapshotSource());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void unknownAnswerTriggersOneBoundedWebRetryOnSameRequest() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        when(chat.continueChat(any(),isNull(),any()))
            .thenAnswer(call->{com.example.lms.search.TraceStore.clear();return ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false);})
            .thenAnswer(call->{com.example.lms.search.TraceStore.clear();return ChatResult.of("웹 근거 응답","recording",false);});
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals("웹 근거 응답",adapter.answer(7L,"2026년 춘계 회의 일정이 언제야?",memory));
            verify(chat,times(2)).continueChat(request.capture(),isNull(),any());
            var calls=request.getAllValues();
            assertFalse(calls.get(0).isUseWebSearch());assertTrue(calls.get(1).isUseWebSearch());
            assertEquals(com.example.lms.gptsearch.dto.SearchMode.AUTO,calls.get(1).getSearchMode());
            assertTrue(calls.get(1).getRetrievalRequestIntent().webSearch());
            assertFalse(calls.get(1).getRetrievalRequestIntent().rag());
            assertNull(calls.get(1).getSessionId());assertEquals("EPHEMERAL",calls.get(1).getMemoryMode());
            var trace=NovaFocusAnswerService.diagnosticTrace();
            assertEquals("EXPLICIT_UNKNOWN",trace.get("focus.unknown.trigger"));
            assertEquals("GENERAL",trace.get("focus.unknown.mode"));
            assertEquals(true,trace.get("focus.unknown.webRetry"));assertEquals("replaced",trace.get("focus.unknown.outcome"));
            assertEquals("allowed",trace.get("focus.unknown.reason"));
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void blankAnswerRetriesOnceThenStillThrowsEmpty(){
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{com.example.lms.search.TraceStore.clear();return ChatResult.of("","recording",false);});
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            var failure=assertThrows(IllegalStateException.class,()->adapter.answer(7L,"모르는 것을 알려 줘",memory));
            assertEquals("focus_empty_answer",failure.getMessage());
            verify(chat,times(2)).continueChat(any(),isNull(),any());
            var trace=NovaFocusAnswerService.diagnosticTrace();
            assertEquals("EMPTY_ANSWER",trace.get("focus.unknown.trigger"));
            assertEquals(true,trace.get("focus.unknown.webRetry"));
            assertEquals("GENERAL",trace.get("focus.unknown.mode"));assertEquals("allowed",trace.get("focus.unknown.reason"));
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void failedUnknownWebRetryKeepsTheOriginalDecisionAfterWorkflowClear(){
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var calls=new java.util.concurrent.atomic.AtomicInteger();
        when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{
            com.example.lms.search.TraceStore.clear();
            if(calls.incrementAndGet()==1)return ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false);
            throw new IllegalArgumentException("synthetic_retry_failure");
        });
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            var failure=assertThrows(IllegalArgumentException.class,()->adapter.answer(7L,"합성 일정 확인",memory));
            assertEquals("synthetic_retry_failure",failure.getMessage());assertEquals(2,calls.get());
            var trace=NovaFocusAnswerService.diagnosticTrace();
            assertEquals("EXPLICIT_UNKNOWN",trace.get("focus.unknown.trigger"));assertEquals("GENERAL",trace.get("focus.unknown.mode"));
            assertEquals(true,trace.get("focus.unknown.webRetry"));assertEquals("allowed",trace.get("focus.unknown.reason"));
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void unknownWebDisabledNeverRetries(){
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        ReflectionTestUtils.setField(adapter,"unknownWebEnabled",false);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals("충분한 증거를 찾지 못했습니다.",adapter.answer(7L,"모르는 것을 알려 줘",memory));
            verify(chat,times(1)).continueChat(any(),isNull(),any());
            assertEquals("disabled",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void ownerWebOnUnknownNarrowsButNeverWidensTheGlobalSwitch(){
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            // webOnUnknown=false: 전역 스위치가 켜져 있어도 이 프로필에서는 재시도하지 않는다.
            var off=new FocusMemoryScope("a".repeat(64),1,1,1,false,new NovaFocusSettings.Memory(null,null,null,null,false));
            assertEquals("충분한 증거를 찾지 못했습니다.",adapter.answer(7L,"모르는 것을 알려 줘",memory,off,()->true));
            verify(chat,times(1)).continueChat(any(),isNull(),any());
            assertEquals("disabled",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
            // webOnUnknown=true + 전역 OFF: 소유자 플래그가 전역 스위치를 넓히지 못한다.
            ReflectionTestUtils.setField(adapter,"unknownWebEnabled",false);
            var on=new FocusMemoryScope("b".repeat(64),1,1,1,false,new NovaFocusSettings.Memory(null,null,null,null,true));
            assertEquals("충분한 증거를 찾지 못했습니다.",adapter.answer(8L,"모르는 것을 알려 줘",memory,on,()->true));
            verify(chat,times(2)).continueChat(any(),isNull(),any());
            assertEquals("disabled",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void webAlreadyAttemptedNeverRetriesAgain(){
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            // 공식 자료를 찾아 확인해줘 turns web on deterministically; an unknown answer stays a single pass.
            assertEquals("충분한 증거를 찾지 못했습니다.",adapter.answer(7L,"공식 자료를 찾아 확인해줘",memory));
            verify(chat,times(1)).continueChat(any(),isNull(),any());
            assertEquals("web_already_attempted",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void imageRequestAndRecentOnlyVerdictNeverRetryWeb() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            adapter.answer(7L,"이거 뭐야?","QUJD","image/jpeg",memory,null,()->true);
            verify(chat,times(1)).continueChat(any(),isNull(),any());
            assertEquals("request_web_off",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
            clearInvocations(chat);
            var env=new MockEnvironment().withProperty("demo.jev.mode","on").withProperty("demo.jev.free-window-end","2999-01-01T00:00:00Z");
            var advisor=new JevDecisionAdvisor(env,java.time.Clock.systemUTC(),
                req->new JevDecisionAdvisor.EvalResponse(200,JevDecisionAdvisor.Verdict.RECENT_ONLY,null,null),name->"fixture-key");
            ReflectionTestUtils.setField(adapter,"jevAdvisor",advisor);
            try{
                assertEquals("충분한 증거를 찾지 못했습니다.",adapter.answer(7L,"모르는 것을 알려 줘",memory));
                verify(chat,times(1)).continueChat(any(),isNull(),any());
                assertEquals("recent_only_precedence",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
            }finally{advisor.close();}
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void scopedRagVerdictNeedsExplicitFlagForUnknownWeb() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var env=new MockEnvironment().withProperty("demo.jev.mode","on").withProperty("demo.jev.free-window-end","2999-01-01T00:00:00Z");
        var advisor=new JevDecisionAdvisor(env,java.time.Clock.systemUTC(),
            req->new JevDecisionAdvisor.EvalResponse(200,JevDecisionAdvisor.Verdict.SCOPED_RAG,null,null),name->"fixture-key");
        ReflectionTestUtils.setField(adapter,"jevAdvisor",advisor);
        when(chat.continueChat(any(),isNull(),any()))
            .thenReturn(ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false))
            .thenReturn(ChatResult.of("충분한 증거를 찾지 못했습니다.","recording",false))
            .thenReturn(ChatResult.of("범위 내 근거 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            adapter.answer(7L,"모르는 것을 알려 줘",memory);
            verify(chat,times(1)).continueChat(any(),isNull(),any());
            assertEquals("scoped_rag_precedence",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
            clearInvocations(chat);
            ReflectionTestUtils.setField(adapter,"scopedWebEnabled",true);
            assertEquals("범위 내 근거 응답",adapter.answer(7L,"다른 모르는 질문",memory));
            verify(chat,times(2)).continueChat(request.capture(),isNull(),any());
            assertTrue(request.getAllValues().get(1).isUseWebSearch());
            assertEquals("scoped_flag",NovaFocusAnswerService.diagnosticTrace().get("focus.unknown.reason"));
        }finally{advisor.close();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void aggressiveAutoTurnsGeneralKnowledgeQuestionOnAndPrefersConfiguredWebModel() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        ReflectionTestUtils.setField(adapter,"webAggressiveEnabled",true);
        ReflectionTestUtils.setField(adapter,"webModel","llmrouter.gemini-pro");
        var catalog=mock(ChatModelCatalogService.class);
        when(catalog.resolve("llmrouter.gemini-pro")).thenReturn(Optional.of(
            new ChatModelCatalogService.Choice("llmrouter.gemini-pro","gemini","gemini-pro","gemini-3.8-flash",
                "configured",true,"","release","server_catalog")));
        ReflectionTestUtils.setField(adapter,"modelCatalog",catalog);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","gemini-3.8-flash",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            // 지식 질문: 공격적 AUTO가 웹서치를 추론하고 설정된 API 라우트를 소프트 선호한다.
            assertEquals("합성 응답",adapter.answer(7L,"광합성이 뭐야?",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            var dto=request.getValue();
            assertTrue(dto.isUseWebSearch());
            assertEquals(com.example.lms.gptsearch.dto.SearchMode.AUTO,dto.getSearchMode());
            assertEquals("llmrouter.gemini-pro",dto.getModel());assertFalse(dto.isStrictModelSelection());
            clearInvocations(chat);
            // 순수 인사는 웹서치로 올라가지 않는다.
            assertEquals("합성 응답",adapter.answer(7L,"안녕",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertFalse(request.getValue().isUseWebSearch());assertNull(request.getValue().getModel());
            clearInvocations(chat);
            // 세션 회상 질문은 공격적 AUTO 아래에서도 로컬에 머문다.
            assertEquals("합성 응답",adapter.answer(7L,"방금 내가 뭐라고 했어?",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertFalse(request.getValue().isUseWebSearch(),"session-context questions stay local under aggressive auto");
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void fixedGeneralQuestionWithWebEnabledSkipsAdvisorAndGenericRetrieval() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        var count=new java.util.concurrent.atomic.AtomicInteger();
        var env=new MockEnvironment().withProperty("demo.jev.mode","on").withProperty("demo.jev.free-window-end","2999-01-01T00:00:00Z");
        var advisor=new JevDecisionAdvisor(env,java.time.Clock.systemUTC(),
            req->{count.incrementAndGet();return new JevDecisionAdvisor.EvalResponse(200,JevDecisionAdvisor.Verdict.WEB,null,null);},name->"fixture-key");
        ReflectionTestUtils.setField(adapter,"jevAdvisor",advisor);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("광합성은 빛으로 양분을 만드는 과정입니다.","recording",false));
        try{
            for(String id:List.of("gpt-5.6-luna","chatgpt-oauth:gpt-5.6-luna")){
                var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
                    new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,id),7,400,false,true);
                adapter.answer(7L,"광합성이 뭐야?",memory);
                var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
                var context=org.mockito.ArgumentCaptor.forClass(com.example.lms.service.ChatConversationContext.class);
                verify(chat).continueChat(request.capture(),isNull(),context.capture());
                assertEquals(0,count.get(),"a fixed general answer must not await an auxiliary model");
                assertEquals(id,request.getValue().getModel());assertTrue(request.getValue().isStrictModelSelection());
                assertFalse(request.getValue().isUseWebSearch());assertFalse(request.getValue().isUseRag());
                assertTrue(context.getValue().focusGoogleSearchAllowed(),"preserve the explicit native-search permission contract");
                clearInvocations(chat);
            }
        }finally{advisor.close();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void defaultPolicyKeepsGeneralQuestionLocalAndUnpinned() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals("합성 응답",adapter.answer(7L,"광합성이 뭐야?",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertFalse(request.getValue().isUseWebSearch());assertNull(request.getValue().getModel());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void webOriginalIsKeptForFoldAndOnlyLensProjectionRemovesLinks() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        var longAnswer="## 요약\n- [공지](https://example.com/a) 기준 **중요** 내용입니다. "
            +"가나다라마바사아자차카타파하".repeat(25)+("\n짧은 줄").repeat(10);
        var meta=new com.example.lms.dto.RagEvidenceMetadata("W1","web","공지","https://www.naver.com/news/1",
            null,null,null,1,0.9,"provider");
        var meta2=new com.example.lms.dto.RagEvidenceMetadata("W2","web","검색","https://google.com/search/2",
            null,null,null,2,0.8,"provider");
        when(chat.continueChat(any(),isNull(),any()))
            .thenReturn(ChatResult.of(longAnswer,"recording",false,Set.of(),List.of(meta,meta2)));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            var answer=adapter.answer(7L,"공식 자료를 찾아 확인해줘",memory);
            assertFalse(answer.contains("표시 길이를 넘었습니다"));assertFalse(answer.contains("전체 답변은 Fold에서"));
            assertTrue(answer.contains("가나다라마바사아자차카타파하"),"overflow keeps the generated answer instead of a notice");
            assertEquals(longAnswer,answer,"the display projection must not rewrite the Fold answer");
            var lens=NovaFocusAnswerService.lensText(answer,true);
            assertFalse(lens.contains("]("));assertFalse(lens.contains("https"));
            assertTrue(lens.contains("공지 기준 중요 내용입니다."));
            clearInvocations(chat);
            // Evidence가 없으면 접미사도 없다; 길이 초과도 안내문이 아닌 원문이 유지된다.
            when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of(longAnswer,"recording",false));
            answer=adapter.answer(8L,"공식 자료를 다시 확인해줘",memory);
            assertTrue(answer.contains("가나다라마바사아자차카타파하"));
            assertFalse(answer.contains("표시 길이를 넘었습니다"));
            assertEquals(longAnswer,answer);
            assertFalse(answer.contains("[출처:"));
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void overBudgetDisplayKeepsTheGeneratedAnswerInsteadOfANotice(){
        // 길이 초과 답변은 원문이 보존된다 — 안경 표시는 receiver.js 페이징과 생성 시 길이 설정이 담당한다.
        String longText="가나다라마바사아자차카타파하".repeat(20);
        assertEquals(longText,NovaFocusAnswerService.boundDisplay(longText,10));
        assertEquals("a\nb",NovaFocusAnswerService.boundDisplay("a\r\nb",1));
        assertNull(NovaFocusAnswerService.boundDisplay(null,5));
        assertFalse(NovaFocusAnswerService.boundDisplay(longText,10).contains("Fold에서 확인"));
    }
    @Test void nonWebAnswersAreNotCompacted() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        var longAnswer="가나다라마바사아자차카타파하".repeat(40);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of(longAnswer,"recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals(longAnswer,adapter.answer(7L,"아까 정한 이름은?",memory));
            verify(chat,times(1)).continueChat(any(),isNull(),any());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void profileAutoDefaultUsesAdmittedFlashLiteAndPreservesExplicitChoices() throws Exception {
        var yaml=new org.springframework.beans.factory.config.YamlPropertiesFactoryBean();
        yaml.setResources(new org.springframework.core.io.ClassPathResource("application-meta-display.yml"));
        String configured=yaml.getObject().getProperty("conversate.focus.default-model");
        var env=new org.springframework.mock.env.MockEnvironment().withProperty("focus.default",configured);
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        var catalog=mock(ChatModelCatalogService.class);
        for(String id:List.of("llmrouter.gemini-cue","llmrouter.gemini-pro"))
            when(catalog.resolve(id)).thenReturn(Optional.of(new ChatModelCatalogService.Choice(
                id,"gemini",id.substring("llmrouter.".length()),"fixture-model","configured",true,"","release","server_catalog")));
        ReflectionTestUtils.setField(adapter,"modelCatalog",catalog);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("Synthetic answer","fixture-model",false));
        var routing=new NovaFocusSettings.Routing(NovaFocusSettings.ExecutionTarget.AUTO,false,List.of());
        try {
            for(int scenario=0;scenario<3;scenario++) {
                if(scenario==1)env.setProperty("CONVERSATE_FOCUS_DEFAULT_MODEL","llmrouter.gemini-pro");
                ReflectionTestUtils.setField(adapter,"focusDefaultModel",env.getProperty("focus.default"));
                var selection=new NovaFocusSettings.AnswerSelection(scenario==2?NovaFocusSettings.AnswerSelection.Mode.FIXED:
                    NovaFocusSettings.AnswerSelection.Mode.AUTO,scenario==2?"llmrouter.gemini-pro":null,routing);
                var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),selection,0);
                adapter.answer(7L,"Synthetic question",memory);
                var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
                verify(chat).continueChat(request.capture(),isNull(),any());
                assertEquals(scenario==0?"llmrouter.gemini-cue":"llmrouter.gemini-pro",request.getValue().getModel());
                assertTrue(request.getValue().isStrictModelSelection());
                clearInvocations(chat);
            }
        } finally { ReflectionTestUtils.invokeMethod(runs,"shutdown"); }
    }
    @Test void autoRoutingPrefersConfiguredFocusDefaultModelWhenSelectable() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        ReflectionTestUtils.setField(adapter,"focusDefaultModel","llmrouter.gemini-pro");
        ReflectionTestUtils.setField(adapter,"defaultModel","gemma4:26b");
        var catalog=mock(ChatModelCatalogService.class);
        when(catalog.resolve("llmrouter.gemini-pro")).thenReturn(Optional.of(
            new ChatModelCatalogService.Choice("llmrouter.gemini-pro","gemini","gemini-pro","gemini-3.8-flash",
                "configured",true,"","release","server_catalog")));
        when(catalog.resolve("gemma4:26b")).thenReturn(Optional.of(
            new ChatModelCatalogService.Choice("gemma4:26b","Ollama","local-default","gemma4:26b",
                "configured",true,"","release","server_catalog")));
        ReflectionTestUtils.setField(adapter,"modelCatalog",catalog);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","gemini-3.8-flash",false));
        var routing=new NovaFocusSettings.Routing(NovaFocusSettings.ExecutionTarget.AUTO,false,List.of());
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.AUTO,null,routing),0);
        try{
            var result=adapter.answerResult(7L,"아까 정한 이름은?",null,null,memory,null,()->true);
            assertEquals("합성 응답",result.text());
            assertEquals("AUTO",new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(result.modelOutcome()).path("requestedSelectionMode").asText());
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertEquals("llmrouter.gemini-pro",request.getValue().getModel());
            assertTrue(request.getValue().isStrictModelSelection());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void autoRoutingFallsBackToApiDefaultWhenFocusDefaultUnavailable() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        ReflectionTestUtils.setField(adapter,"defaultModel","chatgpt-oauth:gpt-5.6-luna");
        var catalog=mock(ChatModelCatalogService.class);
        when(catalog.resolve("chatgpt-oauth:gpt-5.6-luna")).thenReturn(Optional.of(
            new ChatModelCatalogService.Choice("chatgpt-oauth:gpt-5.6-luna","chatgpt_oauth","oauth","gpt-5.6-luna",
                "configured",true,"","release","server_catalog")));
        ReflectionTestUtils.setField(adapter,"modelCatalog",catalog);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","gpt-5.6-luna",false));
        var routing=new NovaFocusSettings.Routing(NovaFocusSettings.ExecutionTarget.AUTO,false,List.of());
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.AUTO,null,routing),0);
        try{
            // AUTO excludes local routes; an admitted API default follows an unavailable soft preference.
            ReflectionTestUtils.setField(adapter,"focusDefaultModel","llmrouter.ghost");
            assertEquals("합성 응답",adapter.answer(7L,"아까 정한 이름은?",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertEquals("chatgpt-oauth:gpt-5.6-luna",request.getValue().getModel());
            clearInvocations(chat);
            // 선택 불가 라우트(자격·허용목록 미충족)도 우선순위를 얻지 못한다.
            ReflectionTestUtils.setField(adapter,"focusDefaultModel","llmrouter.gemini-pro");
            when(catalog.resolve("llmrouter.gemini-pro")).thenReturn(Optional.of(
                new ChatModelCatalogService.Choice("llmrouter.gemini-pro","gemini","gemini-pro","gemini-3.8-flash",
                    "remote_selection_disabled",false,"remote_selection_disabled","release","server_catalog")));
            assertEquals("합성 응답",adapter.answer(7L,"아까 정한 이름은?",memory));
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertEquals("chatgpt-oauth:gpt-5.6-luna",request.getValue().getModel());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void fixedModeIgnoresFocusDefaultModel() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        ReflectionTestUtils.setField(adapter,"focusDefaultModel","llmrouter.gemini-pro");
        var catalog=mock(ChatModelCatalogService.class);
        when(catalog.resolve("pinned-model")).thenReturn(Optional.of(
            new ChatModelCatalogService.Choice("pinned-model","chatgpt_oauth","oauth","pinned-model",
                "configured",true,"","release","server_catalog")));
        ReflectionTestUtils.setField(adapter,"modelCatalog",catalog);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("합성 응답","pinned-model",false));
        var routing=new NovaFocusSettings.Routing(NovaFocusSettings.ExecutionTarget.AUTO,false,List.of());
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"pinned-model",routing),0);
        try{
            var result=adapter.answerResult(7L,"아까 정한 이름은?",null,null,memory,null,()->true);
            assertEquals("합성 응답",result.text());
            assertEquals("FIXED",new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(result.modelOutcome()).path("requestedSelectionMode").asText());
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertEquals("pinned-model",request.getValue().getModel());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void serverDefaultEnabledArmsNewOwnersOnlyWhenFlagged() throws Exception{
        var history=new NovaFocusHistoryService(mock(org.springframework.transaction.PlatformTransactionManager.class),
            new com.fasterxml.jackson.databind.ObjectMapper(),mock(com.example.lms.service.ChatHistoryService.class));
        NovaFocusSettings off=ReflectionTestUtils.invokeMethod(history,"serverDefaults");
        assertFalse(off.enabled());
        ReflectionTestUtils.setField(history,"defaultEnabled",true);
        NovaFocusSettings on=ReflectionTestUtils.invokeMethod(history,"serverDefaults");
        assertTrue(on.enabled());
        assertFalse(on.recallEnabled());assertTrue(on.rememberFactsEnabled());
    }
    @Test void multiImageTurnKeepsBothImagesOnTheExistingDtoPath() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var fast=mock(FastVisionService.class);
        ReflectionTestUtils.setField(adapter,"fastVision",fast);
        when(fast.answerImage(any(),any(),any(),any(),any())).thenReturn(new NovaFocusAnswer.Result("fast 답변",null,null));
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("두 장 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            var result=adapter.answerResultImages(7L,"두 사진 비교해줘",
                List.of(new NovaFocusState.SnapImage("phone","QQ==","image/jpeg"),
                    new NovaFocusState.SnapImage("watch","Qg==","image/png")),
                memory,null,()->true,null);
            assertEquals("두 장 응답",result.text());
            verify(fast,never()).answerImage(any(),any(),any(),any(),any());
            verify(chat).continueChat(request.capture(),isNull(),any());
            var dto=request.getValue();
            assertEquals("QQ==",dto.getImageBase64());assertEquals("image/jpeg",dto.getImageMediaType());
            assertEquals("focus_snapshot",dto.getSnapshotSource());
            assertNotNull(dto.getImages());assertEquals(2,dto.getImages().size());
            assertEquals("phone",dto.getImages().get(0).source());
            assertEquals("QQ==",dto.getImages().get(0).imageBase64());
            assertEquals("image/jpeg",dto.getImages().get(0).imageMediaType());
            assertEquals("watch",dto.getImages().get(1).source());
            assertEquals("Qg==",dto.getImages().get(1).imageBase64());
            assertEquals("image/png",dto.getImages().get(1).imageMediaType());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void threeValidImagesKeepOnlyTheFirstTwoOnTheDtoPath() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var fast=mock(FastVisionService.class);
        ReflectionTestUtils.setField(adapter,"fastVision",fast);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("두 장 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            adapter.answerResultImages(7L,"세 사진",
                List.of(new NovaFocusState.SnapImage("a","QQ==","image/jpeg"),
                    new NovaFocusState.SnapImage("b","Qg==","image/png"),
                    new NovaFocusState.SnapImage("c","Qw==","image/webp")),
                memory,null,()->true,null);
            verify(fast,never()).answerImage(any(),any(),any(),any(),any());
            verify(chat).continueChat(request.capture(),isNull(),any());
            var dto=request.getValue();
            assertNotNull(dto.getImages());assertEquals(2,dto.getImages().size(),"existing contract keeps at most two images");
            assertEquals("a",dto.getImages().get(0).source());assertEquals("b",dto.getImages().get(1).source());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void nullAndBlankImagesAreFilteredBeforeTheCountCheck() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        var fast=mock(FastVisionService.class);
        ReflectionTestUtils.setField(adapter,"fastVision",fast);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("두 장 응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            adapter.answerResultImages(7L,"두 사진",
                java.util.Arrays.asList(null,new NovaFocusState.SnapImage("a","QQ==","image/jpeg"),
                    new NovaFocusState.SnapImage("blank","  ","image/jpeg"),
                    new NovaFocusState.SnapImage("b","Qg==","image/png")),
                memory,null,()->true,null);
            verify(fast,never()).answerImage(any(),any(),any(),any(),any());
            verify(chat).continueChat(request.capture(),isNull(),any());
            var dto=request.getValue();
            assertNotNull(dto.getImages());assertEquals(2,dto.getImages().size());
            assertEquals("a",dto.getImages().get(0).source());assertEquals("b",dto.getImages().get(1).source());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void singleImageStillUsesFastPathFromDirectAndListCalls() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        var fast=mock(FastVisionService.class);
        ReflectionTestUtils.setField(adapter,"fastVision",fast);
        when(fast.answerImage(any(),any(),any(),any(),any())).thenReturn(new NovaFocusAnswer.Result("fast 답변",null,null));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertEquals("fast 답변",adapter.answer(7L,"이거 뭐야?","QQ==","image/jpeg",memory,null,()->true));
            assertEquals("fast 답변",adapter.answerResultImages(8L,"이거 뭐야?",
                List.of(new NovaFocusState.SnapImage("phone","Qg==","image/png")),memory,null,()->true,null).text());
            var captor=org.mockito.ArgumentCaptor.forClass(String.class);
            verify(fast,times(2)).answerImage(any(),captor.capture(),captor.capture(),any(),any());
            assertEquals(List.of("QQ==","image/jpeg","Qg==","image/png"),captor.getAllValues());
            verifyNoInteractions(chat);
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void multiImageControlsStayOnTheAdapterPath() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);var request=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("응답","recording",false));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        var images=List.of(new NovaFocusState.SnapImage("a","QQ==","image/jpeg"),new NovaFocusState.SnapImage("b","Qg==","image/png"));
        try{
            adapter.answerResultImages(7L,"텍스트만",List.of(),memory,null,()->true,null);
            verify(chat).continueChat(any(),isNull(),any());
            clearInvocations(chat);
            var fast=mock(FastVisionService.class);
            ReflectionTestUtils.setField(adapter,"fastVision",fast);ReflectionTestUtils.setField(adapter,"visionMode","tool");
            adapter.answerResultImages(8L,"tool 모드",images,memory,null,()->true,null);
            verify(chat).continueChat(request.capture(),isNull(),any());
            assertNotNull(request.getValue().getImages());assertEquals(2,request.getValue().getImages().size());
            verify(fast,never()).answerImage(any(),any(),any(),any(),any());
            clearInvocations(chat);
            var plain=new NovaFocusAnswerService(chat,budgets,runs);
            plain.answerResultImages(9L,"fast 없음",images,memory,null,()->true,null);
            verify(chat).continueChat(any(),isNull(),any());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void cancelledMultiImageTurnCallsNeitherFastNorChat() throws Exception{
        var chat=mock(ChatService.class);var budgets=mock(PublicRequestBudgetGuard.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,budgets,runs);
        var fast=mock(FastVisionService.class);
        ReflectionTestUtils.setField(adapter,"fastVision",fast);
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of());
        try{
            assertThrows(java.util.concurrent.CancellationException.class,
                ()->adapter.answerResultImages(7L,"취소",
                    List.of(new NovaFocusState.SnapImage("a","QQ==","image/jpeg"),
                        new NovaFocusState.SnapImage("b","Qg==","image/png")),
                    memory,null,()->false,null));
            verify(fast,never()).answerImage(any(),any(),any(),any(),any());
            verifyNoInteractions(chat);
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void boundedFocusAnswerDoesNotInvokeGenericMinimumWordExpansion() throws Exception {
        assertFocusExpansionCalls(80,1,0);
    }
    @Test void legacyUnboundedFocusAnswerKeepsGenericMinimumWordExpansion() throws Exception {
        assertFocusExpansionCalls(null,2,1);
    }
    private void assertFocusExpansionCalls(Integer length,int expectedModelCalls,int expectedExpansionCalls) throws Exception {
        String answer="맑은 낮의 하늘은 공기가 햇빛의 파란빛을 더 많이 산란시켜 파랗게 보입니다.";
        var model=mock(dev.langchain4j.model.chat.ChatModel.class);
        var messages=new ArrayList<List<dev.langchain4j.data.message.ChatMessage>>();
        when(model.chat(anyList())).thenAnswer(call->{
            messages.add(List.copyOf(call.<List<dev.langchain4j.data.message.ChatMessage>>getArgument(0)));
            return dev.langchain4j.model.chat.response.ChatResponse.builder()
                .aiMessage(dev.langchain4j.data.message.AiMessage.from(answer)).build();
        });
        var modelRouter=mock(com.example.lms.service.routing.ModelRouter.class);
        when(modelRouter.route(anyString(),nullable(String.class),anyString(),anyInt(),anyString())).thenReturn(model);
        when(modelRouter.routeMain(anyString(),nullable(String.class),anyString(),anyInt(),anyString(),anyString(),anyBoolean())).thenReturn(model);
        when(modelRouter.resolveModelName(model)).thenReturn("focus-recording-fake");
        var subjectResolver=mock(com.example.lms.service.subject.SubjectResolver.class);
        when(subjectResolver.analyze(anyString(),anyList(),any())).thenReturn(
            com.example.lms.service.subject.SubjectAnalysis.builder()
                .category(com.example.lms.service.subject.SubjectCategory.GENERAL).build());
        var detector=mock(com.example.lms.service.rag.detector.UniversalDomainDetector.class);
        when(detector.detect(anyString(),any())).thenReturn("GENERAL");
        var preprocessor=mock(com.example.lms.service.rag.pre.QueryContextPreprocessor.class);
        when(preprocessor.getInteractionRules(anyString())).thenReturn(Map.of());
        var verbosity=new com.example.lms.service.verbosity.VerbosityDetector();
        ReflectionTestUtils.setField(verbosity,"minBrief",120);
        ReflectionTestUtils.setField(verbosity,"minStd",250);
        ReflectionTestUtils.setField(verbosity,"tokBrief",800);
        ReflectionTestUtils.setField(verbosity,"tokStd",1000);
        var expander=spy(new com.example.lms.service.answer.AnswerExpanderService(new com.example.lms.prompt.StandardPromptBuilder()));
        var workflow=mock(ChatWorkflow.class,CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow,"interactionPolicyMode","off");
        ReflectionTestUtils.setField(workflow,"queryDomainClassifier",new com.example.lms.nlp.QueryDomainClassifier());
        ReflectionTestUtils.setField(workflow,"guardProfileProps",new com.example.lms.guard.GuardProfileProps());
        ReflectionTestUtils.setField(workflow,"subjectResolver",subjectResolver);
        ReflectionTestUtils.setField(workflow,"domainDetector",detector);
        ReflectionTestUtils.setField(workflow,"domainStrategyFactory",new com.example.lms.service.strategy.DomainStrategyFactory());
        ReflectionTestUtils.setField(workflow,"verbosityDetector",verbosity);
        ReflectionTestUtils.setField(workflow,"sectionSpecGenerator",new com.example.lms.service.verbosity.SectionSpecGenerator());
        ReflectionTestUtils.setField(workflow,"qcPreprocessor",preprocessor);
        ReflectionTestUtils.setField(workflow,"evidenceAwareGuard",mock(com.example.lms.service.guard.EvidenceAwareGuard.class));
        ReflectionTestUtils.setField(workflow,"promptBuilder",new com.example.lms.prompt.StandardPromptBuilder());
        ReflectionTestUtils.setField(workflow,"modelRouter",modelRouter);
        ReflectionTestUtils.setField(workflow,"lengthVerifier",new com.example.lms.service.answer.LengthVerifierService());
        ReflectionTestUtils.setField(workflow,"verifier",mock(FactVerifierService.class));
        ReflectionTestUtils.setField(workflow,"answerExpander",expander);
        ReflectionTestUtils.setField(workflow,"ensembleFinalAnswerService",mock(com.example.lms.ensemble.EnsembleFinalAnswerService.class));
        ReflectionTestUtils.setField(workflow,"finalAnswerPostProcessor",new com.example.lms.service.postprocess.FinalAnswerPostProcessor(
            new com.example.lms.service.postprocess.OutputSanitizer()));
        ReflectionTestUtils.setField(workflow,"chatUsageLedger",new com.example.lms.debug.ai.ChatUsageLedger());
        ReflectionTestUtils.setField(workflow,"llmProvider","local");
        ReflectionTestUtils.setField(workflow,"defaultModel","focus-recording-fake");
        ReflectionTestUtils.setField(workflow,"llmTimeoutSeconds",2);
        ReflectionTestUtils.setField(workflow,"requestedModelTimeoutSeconds",2);
        ReflectionTestUtils.setField(workflow,"llmMaxAttempts",0);
        ReflectionTestUtils.setField(workflow,"llmBackoffMs",0L);
        ReflectionTestUtils.setField(workflow,"llmRetryMaxTotalMs",5000L);
        ReflectionTestUtils.setField(workflow,"llmFastBailoutMinTimeoutHitsWithEvidence",10);
        var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(new ChatService(workflow),mock(PublicRequestBudgetGuard.class),runs);
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.AUTO,null),0,length,false,false);
        try {
            assertEquals(answer,adapter.answer(7L,"맑은 날 하늘이 파랗게 보이는 이유는?",memory));
            verify(model,times(expectedModelCalls)).chat(anyList());
            verify(expander,times(expectedExpansionCalls)).expandWithLc(anyString(),any(),same(model));
            if(length!=null)assertTrue(messages.get(0).stream()
                .filter(dev.langchain4j.data.message.SystemMessage.class::isInstance)
                .map(m->((dev.langchain4j.data.message.SystemMessage)m).text())
                .anyMatch(t->t.contains("DISPLAY FOCUS OUTPUT")&&t.contains("길이 맞춤 padding 금지")));
        } finally {
            ReflectionTestUtils.invokeMethod(runs,"shutdown");
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

}
