package com.example.lms.assist;

import ai.abandonware.nova.config.LlmRouterProperties;
import com.example.lms.api.PublicChatAdmissionGuard;
import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.*;
import com.example.lms.service.chat.ChatRunRegistry;
import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** AUTO preselection failure (unconfigured primary provider) must not end the turn
 *  OUTCOME_UNKNOWN when routing allows a configured fallback: the fallback list runs,
 *  no requested id is invented, and the result is marked isFallback with the
 *  preselection reason code. */
class NovaFocusAutoFallbackRoutingTest {
    @Test void autoPreselectionFailureRunsAllowedFallbacks() throws Exception {
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        ReflectionTestUtils.setField(runs,"replayCapacity",32);ReflectionTestUtils.setField(runs,"ttlSeconds",60);
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        String PRIMARY="llmrouter.gemini-pro",SECONDARY="llmrouter.gemini-cue",MODEL="fixture-secondary-model";
        var inventory=List.of(
            new ChatModelCatalogService.Choice(PRIMARY,"gemini","gemini-pro",MODEL,"unavailable",false,"model_unavailable","test","server_catalog"),
            new ChatModelCatalogService.Choice(SECONDARY,"gemini","gemini-cue",MODEL,"configured",true,"","test","server_catalog"));
        var catalog=mock(ChatModelCatalogService.class,CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(catalog,"inventoryObserved",true);ReflectionTestUtils.setField(catalog,"cached",inventory);
        doAnswer(c->inventory).when(catalog).choices(nullable(String.class));
        ReflectionTestUtils.setField(adapter,"modelCatalog",catalog);ReflectionTestUtils.setField(adapter,"unknownWebEnabled",false);
        var router=new LlmRouterProperties();router.getModels().clear();
        for(String id:List.of(PRIMARY,SECONDARY)){var cfg=new LlmRouterProperties.ModelConfig();cfg.setEnabled(true);cfg.setProvider("gemini");cfg.setName(MODEL);cfg.setFallbackOnly(id.equals(SECONDARY));router.getModels().put(id.substring("llmrouter.".length()),cfg);}
        ReflectionTestUtils.setField(adapter,"routerConfig",router);ReflectionTestUtils.setField(adapter,"focusDefaultModel",PRIMARY);
        when(chat.continueChat(any(),isNull(),any())).thenReturn(ChatResult.of("fallback answer",MODEL,false));
        var routing=new NovaFocusSettings.Routing(NovaFocusSettings.ExecutionTarget.API_ONLY,true,List.of(SECONDARY));
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),
            new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.AUTO,null,routing),0);
        try{
            var result=adapter.answerResult(7L,"auto fallback question",null,null,memory,null,()->true);
            assertEquals("fallback answer",result.text());
            var outcome=result.modelOutcome();
            assertEquals("AUTO",outcome.requestedSelectionMode());
            assertNull(outcome.requestedModel());
            assertTrue(outcome.isFallback());
            assertEquals(SECONDARY,outcome.effectiveRoute());
            assertEquals("provider_not_configured",outcome.reasonCode());
            var captor=org.mockito.ArgumentCaptor.forClass(ChatRequestDto.class);
            verify(chat).continueChat(captor.capture(),isNull(),any());
            assertEquals(SECONDARY,captor.getValue().getModel());
            assertTrue(captor.getValue().isStrictModelSelection());
        }finally{ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
}
