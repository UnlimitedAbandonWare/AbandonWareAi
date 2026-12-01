package com.example.lms.assist;

import ai.abandonware.nova.config.LlmRouterProperties;
import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import com.example.lms.llm.gateway.*;
import com.example.lms.service.rag.orchestrator.UnifiedRagOrchestrator;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** API cue 카드의 detailPages 계약: <=120cp 페이지가 첫 페이지(헤드)부터 채워져 렌즈가 꼬리 유지 폴백으로 머리를 잃지 않아야 한다. */
class ConversateApiCueServiceDetailPagesTest {
    final LlmRouterProperties props=new LlmRouterProperties();
    final MockEnvironment env=new MockEnvironment().withProperty("FIXTURE_KEY","synthetic-configured-key");
    final LlmRouterAspect router=mock(LlmRouterAspect.class);
    final HybridLlmGatewayProbeService eligibility=mock(HybridLlmGatewayProbeService.class);
    final UnifiedRagOrchestrator retrieval=mock(UnifiedRagOrchestrator.class);
    final List<String> calls=new ArrayList<>();
    ConversateApiCueService service(){return new ConversateApiCueService(props,eligibility,router,retrieval,env);}
    void route(String key,int quality,boolean gate){
        var cfg=new LlmRouterProperties.ModelConfig();cfg.setEnabled(true);cfg.setProvider("openai");cfg.setStage("chat");cfg.setName("model-"+key);cfg.setCredentialEnv("FIXTURE_KEY");cfg.setBaseUrl("https://example.org/v1");props.getModels().put(key,cfg);
        env.withProperty("conversate.cue.routes."+key+".gate",String.valueOf(gate)).withProperty("conversate.cue.routes."+key+".quality",String.valueOf(quality))
                .withProperty("conversate.cue.routes."+key+".input-usd-per-million","0.75")
                .withProperty("conversate.cue.routes."+key+".output-usd-per-million","4.5");
        when(eligibility.evaluate(eq(key),same(cfg),eq("chat"))).thenReturn(RoutingEligibility.eligible(key,"openai",cfg.getName(),"chat",100,false,Map.of()));
    }
    void respond(String json){
        when(router.apiAttempt(anyString(),anyInt(),anyInt(),any())).thenAnswer(call->{calls.add(call.getArgument(0));
            ChatModel model=mock(ChatModel.class);when(model.chat(anyList())).thenAnswer(chat->ChatResponse.builder().aiMessage(AiMessage.from(json)).build());return model;});
    }
    /** 1100cp 생성 목표를 넘는 모델 오버슈트 구간(<=1180cp 카드 상한 안)의 한국어 단일 줄 큐 본문. */
    static String longCueText(){
        String text="보조 카드 본문입니다. ".repeat(88).strip();
        assertTrue(text.codePointCount(0,text.length())>LensDisplayPrefs.MAX_TARGET_CHARS);
        assertTrue(text.codePointCount(0,text.length())<=ConversateSessionService.HINT_TEXT_MAX);
        return text;
    }
    static void assertHeadFirstPages(ConversateAnswerPipeline.Outcome result,String text){
        assertNotNull(result.card());
        var pages=result.card().detailPages();
        assertFalse(pages.isEmpty(),"API cue card must carry detailPages so the lens never falls back to a tail-kept hint field");
        assertTrue(pages.size()>1,"1133cp overshoot must split into multiple <=120cp pages");
        assertTrue(pages.size()<=128);
        assertTrue(pages.stream().allMatch(p->p.codePointCount(0,p.length())<=120));
        assertEquals(text,String.join("",pages),"join(detailPages) must reconstruct the full answer head-first");
        assertEquals(pages.get(0),result.card().text(),"the hint field carries the head page, never the tail");
        assertTrue(pages.get(0).startsWith(text.substring(0,8)));
    }
    @Test void apiCueCardCarriesHeadFirstDetailPages(){
        route("cheap",1,true);
        String text=longCueText();
        respond("{\"text\":\""+text+"\",\"evidenceIds\":[]}");
        var result=service().answer("하이젠베르크 불확정성 원리가 뭐야?",List.of(),List.of(),true);
        assertEquals("API_CUE",result.reason());
        assertHeadFirstPages(result,text);
    }
    @Test void directOpenAiCardCarriesHeadFirstDetailPages(){
        route("openai",1,true);props.getModels().get("openai").setBaseUrl("https://api.openai.com/v1");
        String text=longCueText();
        respond("{\"text\":\""+text+"\",\"evidenceIds\":[]}");
        var support=mock(ConversateLocalCardGenerator.class);var service=service();
        org.springframework.test.util.ReflectionTestUtils.setField(service,"localSupport",support);
        var result=service.answerDirectOpenAi("어떻게 설명할까요?",UUID.randomUUID().toString());
        assertEquals("OPENAI_DIRECT_OK",result.reason());
        assertHeadFirstPages(result,text);
        verifyNoInteractions(retrieval,support);
    }
}
