package com.example.lms.assist;

import ai.abandonware.nova.config.LlmRouterProperties;
import com.example.lms.api.*;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.*;
import com.example.lms.service.chat.ChatRunRegistry;
import com.fasterxml.jackson.databind.*;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class NovaFocusModelSelectionTest {
    static final ObjectMapper JSON=new ObjectMapper().configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES,false);
    static NovaFocusSettings settings(String model,boolean snapshot) throws Exception {
        var tree=JSON.valueToTree(NovaFocusSettings.defaults());
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree).put("enabled",true);
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree).set("answerSelection",JSON.readTree(
            "{\"mode\":\"FIXED\",\"modelId\":\""+model+"\"}"));
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree).set("snapshot",JSON.readTree(
            "{\"enabled\":"+snapshot+",\"source\":\"FOLD_REAR\"}"));
        return JSON.treeToValue(tree,NovaFocusSettings.class);
    }
    static NovaFocusSettings routedSettings(String model,String target,boolean fallback,List<String> ids) throws Exception {
        var tree=JSON.valueToTree(NovaFocusSettings.defaults());
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree).put("enabled",true);
        var selected=JSON.createObjectNode().put("mode","FIXED").put("modelId",model);
        var routing=selected.putObject("routing").put("executionTarget",target).put("fallbackAllowed",fallback);
        routing.set("allowedFallbackIds",JSON.valueToTree(ids));
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree).set("answerSelection",selected);
        ((com.fasterxml.jackson.databind.node.ObjectNode)tree).set("snapshot",JSON.readTree(
            "{\"enabled\":false,\"source\":\"FOLD_REAR\"}"));
        return JSON.treeToValue(tree,NovaFocusSettings.class);
    }
    @Test void fixedSelectionSurvivesSettingsSerialization() throws Exception {
        var selected=settings("fixture-model-a",false);
        assertEquals("fixture-model-a",JSON.valueToTree(selected).path("answerSelection").path("modelId").asText());
    }
    @Test void acceptedQuestionCarriesExactSelectedModelToChatDto() throws Exception {
        try(var f=new Fixture(settings("fixture-model-a",false))){
            f.ask();f.time.now=1200;f.focus.maintain();
            var request=f.completed();
            assertEquals("fixture-model-a",request.getModel());
            assertTrue(request.isStrictModelSelection(),"fixed choice must reach existing strict catalog/router");
        }
    }
    @Test void settingsChangeDuringPhotoWaitCannotChangeAcceptedQuestionModel() throws Exception {
        try(var f=new Fixture(settings("fixture-model-a",true))){
            f.ask();f.time.now=1200;f.focus.maintain();
            assertEquals("SNAPSHOT",f.focus.view(f.owner,f.id,1).phase());
            var changed=settings("fixture-model-b",true);
            when(f.history.settings(f.owner,"live",1,changed)).thenReturn(new NovaFocusHistoryService.Settings(2,changed));
            f.focus.configure(f.owner,f.id,1,1,changed);
            f.time.now=16201;f.focus.maintain();
            assertEquals("fixture-model-a",f.completed().getModel(),"photo wait must retain question-time model");
        }
    }
    @Test void storedFixedUnselectableWithoutFallbackSubstitutesRoutedCandidateOnce() throws Exception {
        try(var f=new Fixture(routedSettings("chatgpt-oauth:gpt-5.6-luna","API_ONLY",false,List.of()),true)){
            f.ask();f.time.now=1200;f.focus.maintain();
            var request=f.completed();
            assertEquals("llmrouter.api-b",request.getModel(),"stored FIXED model is catalog-unselectable pre-call: substitute once via focusDefault->default->router weight");
            assertTrue(request.isStrictModelSelection());
            var answerModel=answerDiagnostics(f);
            assertEquals("fixed_model_unselectable",answerModel.get("focus.selection.fallbackReason"));
        }
    }
    @Test void storedFixedUnselectableWithoutAnyCandidateKeepsPrecallModelUnavailable() throws Exception {
        try(var f=new Fixture(routedSettings("chatgpt-oauth:gpt-5.6-absent","API_ONLY",false,List.of()),true)){
            f.router.setModels(Map.of());
            f.ask();f.time.now=1200;f.focus.maintain();
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(4);
            NovaFocusState.View view;
            do{view=f.focus.view(f.owner,f.id,1);Thread.sleep(5);}
            while(System.nanoTime()<deadline&&(view==null||!"focus_answer_unavailable".equals(view.reason())));
            assertEquals("focus_answer_unavailable",view.reason(),"no eligible substitute must keep the pre-call model_unavailable failure");
            assertTrue(f.requests.isEmpty(),"unselectable FIXED must fail before any provider call");
        }
    }
    @SuppressWarnings("unchecked") static Map<String,Object> answerDiagnostics(Fixture f){
        var diagnostics=f.focus.diagnostics(f.owner,f.id,1);
        var model=(Map<String,Object>)diagnostics.get("answerModel");
        assertNotNull(model,"answer diagnostics must be captured before TraceStore is cleared");
        return model;
    }
    static final class Time extends Clock {
        volatile long now;
        public ZoneId getZone(){return ZoneOffset.UTC;}
        public Clock withZone(ZoneId z){return this;}
        public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    static final class Fixture implements AutoCloseable {
        final String owner="a".repeat(64),id="selection-fixture";
        final Time time=new Time();
        final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);
        final NovaFocusService focus;
        final ChatRunRegistry runs=new ChatRunRegistry();
        final List<ChatRequestDto> requests=new CopyOnWriteArrayList<>();
        final ChatModelCatalogService catalog=mock(ChatModelCatalogService.class);
        final LlmRouterProperties router=new LlmRouterProperties();
        final Map<String,ChatModelCatalogService.Choice> choices=new LinkedHashMap<>();
        Fixture(NovaFocusSettings settings){this(settings,false);}
        Fixture(NovaFocusSettings settings,boolean routed){
            when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(1,settings));
            when(history.open(anyString(),anyString())).thenReturn(7L);
            var sequence=new AtomicInteger();
            when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenAnswer(c->
                new NovaFocusHistoryService.Accepted("turn-"+sequence.incrementAndGet(),7L,"ACCEPTED",true));
            when(history.terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString())).thenReturn(true);
            var chat=mock(ChatService.class);
            when(chat.continueChat(any(),isNull(),any())).thenAnswer(c->{requests.add(c.getArgument(0));return ChatResult.of("합성 응답","fixture-model-a",false);});
            ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
            var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
            if(routed){
                choices.put("llmrouter.api-b",new ChatModelCatalogService.Choice("llmrouter.api-b","openrouter","api-b","fixture-api-b","configured",true,"","unknown","server_catalog"));
                choices.put("chatgpt-oauth:gpt-5.6-luna",new ChatModelCatalogService.Choice("chatgpt-oauth:gpt-5.6-luna","chatgpt_oauth","chatgpt-oauth","gpt-5.6-luna","demoted",false,"demoted","unknown","server_catalog"));
                when(catalog.resolve(anyString())).thenAnswer(c->Optional.ofNullable(choices.get(c.getArgument(0))));
                when(catalog.failureCode(any())).thenReturn("model_unavailable");
                when(catalog.failureCode(isNull())).thenReturn("model_unavailable");
                var apiB=new LlmRouterProperties.ModelConfig();apiB.setProvider("openrouter");apiB.setName("fixture-api-b");apiB.setWeight(2);
                router.setModels(Map.of("api-b",apiB));
                ReflectionTestUtils.setField(adapter,"modelCatalog",catalog);
                ReflectionTestUtils.setField(adapter,"routerConfig",router);
            }
            @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
            when(provider.getIfAvailable()).thenReturn(adapter);
            focus=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time);
            focus.attach(owner,"live",id,1);
        }
        void ask(){focus.open(owner,id,1,"fold");focus.input(owner,id,1,UUID.randomUUID().toString(),"합성 모델 선택 질문");}
        ChatRequestDto completed() throws Exception {
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(4);
            while(System.nanoTime()<deadline){
                if(!requests.isEmpty()&&"ANSWER_READY".equals(focus.view(owner,id,1).phase())
                    &&!Boolean.TRUE.equals(focus.diagnostics(owner,id,1).get("busy")))return requests.get(0);
                Thread.sleep(5);
            }
            throw new AssertionError("focus answer did not complete");
        }
        public void close(){focus.close();ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
}

