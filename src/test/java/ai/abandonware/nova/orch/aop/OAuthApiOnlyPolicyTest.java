package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.config.LlmRouterProperties;
import ai.abandonware.nova.config.NovaModelGuardProperties;
import com.example.lms.llm.RequestedModelSelection;
import com.example.lms.llm.gateway.*;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatPreferenceService;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.model.chat.response.ChatResponseMetadata;
import org.aspectj.lang.ProceedingJoinPoint;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Synthetic selection/inference only: no credential files, network or local model. */
class OAuthApiOnlyPolicyTest {
    static final String OAUTH = "chatgpt-oauth:fixture-model";
    static final String OWNER = "a".repeat(64);
    @AfterEach void clear() { TraceStore.clear(); }

    @Test void explicitPolicyCanBeSavedWithoutChangingStrict() {
        assertEquals("oauth_api", ChatPreferenceService.validate(Map.of("modelSelectionMode","oauth_api")).get("modelSelectionMode"));
        assertEquals("strict", ChatPreferenceService.validate(Map.of("modelSelectionMode","strict")).get("modelSelectionMode"));
    }
    @Test void explicitPolicyMovesRejectedOAuthToExactlyOneApi() throws Throwable {
        Fixture f = new Fixture(); f.allow();
        ChatModel wrapped = f.construct(false);
        assertEquals("API_OK", wrapped.chat(List.of(UserMessage.from("synthetic"))).aiMessage().text());
        assertEquals(1,f.oauthCalls.get()); assertEquals(1,f.apiCalls.get()); assertEquals(0,f.localCalls.get());
        assertTrue(RequestedModelSelection.matches(OAUTH));
        assertEquals(1,TraceStore.get("llm.gateway.fallback.count"));
        assertEquals("oauth_api_only",TraceStore.get("llm.gateway.fallback.policy"));
    }
    @Test void constructionRejectionCanUseApiWithoutCallingOAuth() throws Throwable {
        Fixture f = new Fixture(); f.allow();
        ChatModel wrapped = assertDoesNotThrow(() -> f.construct(true));
        assertEquals("API_OK",wrapped.chat(List.of(UserMessage.from("synthetic"))).aiMessage().text());
        assertEquals(0,f.oauthCalls.get()); assertEquals(1,f.apiCalls.get()); assertEquals(0,f.localCalls.get());
    }
    @Test void strictOAuthNeverUsesTheNewPolicy() throws Throwable {
        Fixture f = new Fixture();
        ChatModel selected=f.construct(false);
        assertThrows(LlmResponseTerminalException.class,()->selected.chat(List.of(UserMessage.from("synthetic"))));
        assertEquals(1,f.oauthCalls.get()); assertEquals(0,f.apiCalls.get());
    }
    @Test void successKeepsTheSelectedOAuthAndNeverConstructsApi() throws Throwable {
        Fixture f=new Fixture(); f.allow(); f.oauthFailure=null;
        assertEquals("OAUTH_OK",f.construct(false).chat(List.of(UserMessage.from("synthetic"))).aiMessage().text());
        assertEquals(1,f.oauthCalls.get()); assertEquals(0,f.apiCalls.get());
    }
    @Test void failedApiDoesNotRetryOrTryLocal() throws Throwable {
        Fixture f=new Fixture(); f.allow(); f.apiFailure=new dev.langchain4j.exception.HttpException(401,"synthetic");
        ChatModel wrapped=f.construct(false);
        assertThrows(RuntimeException.class,()->wrapped.chat(List.of(UserMessage.from("synthetic"))));
        assertEquals(1,f.oauthCalls.get()); assertEquals(1,f.apiCalls.get()); assertEquals(0,f.localCalls.get());
    }
    @Test void noEligibleApiPreservesFailureAndDoesNotTryLocal() throws Throwable {
        Fixture f=new Fixture(); f.allow(); f.props.getModels().remove("api-fixture");
        ChatModel wrapped=f.construct(false);
        assertThrows(RuntimeException.class,()->wrapped.chat(List.of(UserMessage.from("synthetic"))));
        assertEquals(1,f.oauthCalls.get()); assertEquals(0,f.apiCalls.get()); assertEquals(0,f.localCalls.get());
    }
    @Test void partialCancellationAndUnknownExecutionNeverMoveToApi() throws Throwable {
        for(String reason:List.of("chatgpt_oauth_read_stall","chatgpt_oauth_cancelled","chatgpt_oauth_request_failed")) {
            Fixture f=new Fixture(); f.allow();
            f.oauthFailure=new LlmResponseTerminalException(reason,LlmFailureClass.TIMEOUT_SOFT,
                    reason.equals("chatgpt_oauth_read_stall")?"partial":null,null,"failed",null,null);
            ChatModel wrapped=f.construct(false);
            assertThrows(RuntimeException.class,()->wrapped.chat(List.of(UserMessage.from("synthetic"))));
            assertEquals(0,f.apiCalls.get(),reason); assertEquals(0,f.localCalls.get(),reason);
            TraceStore.clear();
        }
    }
    @Test void newRequestClearsTheExplicitPolicy() {
        Fixture f=new Fixture(); f.allow(); RequestedModelSelection.begin(OAUTH,OWNER);
        assertNotEquals(Boolean.TRUE,TraceStore.get("chat.internal.exactModelSelection.oauthApiOnly"));
    }
    @Test void apiSelectionCannotInheritAnOAuthPolicy() throws Throwable {
        Fixture f=new Fixture(); f.allow(); RequestedModelSelection.begin("llmrouter.api-fixture",OWNER);
        assertNotEquals(Boolean.TRUE,TraceStore.get("chat.internal.exactModelSelection.oauthApiOnly"));
    }
    static ChatResponse answer(String text,String model) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text))
                .metadata(ChatResponseMetadata.builder().modelName(model).build()).build();
    }
    static class Fixture {
        final AtomicInteger oauthCalls=new AtomicInteger(),apiCalls=new AtomicInteger(),localCalls=new AtomicInteger();
        RuntimeException oauthFailure=new LlmResponseTerminalException("chatgpt_oauth_http_401",
                LlmFailureClass.AUTH_MISSING,null,null,"failed",null,null);
        RuntimeException apiFailure;
        final LlmRouterProperties props=new LlmRouterProperties();
        final HybridLlmGatewayProbeService gateway=mock(HybridLlmGatewayProbeService.class);
        final TestAspect aspect;
        Fixture() {
            TraceStore.clear(); RequestedModelSelection.begin(OAUTH,OWNER);
            props.setEnabled(true);
            var api=new LlmRouterProperties.ModelConfig();api.setEnabled(true);api.setProvider("openai");
            api.setName("fixture-api");api.setStage("chat");api.setBaseUrl("https://api.example.invalid/v1");
            var local=new LlmRouterProperties.ModelConfig();local.setEnabled(true);local.setProvider("ollama");
            local.setName("synthetic-local");local.setStage("chat");local.setBaseUrl("http://127.0.0.1:11434/v1");
            props.setModels(new LinkedHashMap<>(Map.of("api-fixture",api,"local-fixture",local)));
            var eligible=mock(RoutingEligibility.class);when(eligible.eligible()).thenReturn(true);
            when(gateway.evaluate(anyString(),any(),anyString())).thenReturn(eligible);
            var env=new MockEnvironment().withProperty("llmrouter.api-first.enabled","true")
                    .withProperty("llmrouter.api-first.route-order","api-fixture,local-fixture");
            aspect=new TestAspect(env,props,gateway,this);
        }
        void allow() { TraceStore.putInternal("chat.internal.exactModelSelection.oauthApiOnly",true); }
        ChatModel construct(boolean reject) throws Throwable {
            ProceedingJoinPoint pjp=mock(ProceedingJoinPoint.class);
            when(pjp.getArgs()).thenReturn(new Object[]{OAUTH,0.3,null,null,null,128,5,0});
            if(reject) when(pjp.proceed()).thenThrow(oauthFailure);
            else when(pjp.proceed()).thenReturn(new ChatModel() {
                public ChatResponse doChat(ChatRequest request) {
                    oauthCalls.incrementAndGet();if(oauthFailure!=null)throw oauthFailure;return answer("OAUTH_OK",OAUTH);
                }
            });
            return (ChatModel)aspect.aroundLcWithTimeout(pjp);
        }
    }
    static class TestAspect extends LlmRouterAspect {
        final Fixture f;
        TestAspect(MockEnvironment env,LlmRouterProperties props,HybridLlmGatewayProbeService gateway,Fixture f) {
            super(env,props,null,new NovaModelGuardProperties(),null,gateway,null,new LlmGatewayFailureClassifier());this.f=f;
        }
        // A real production virtual call must reach this synthetic provider boundary.
        public ChatModel apiAttempt(String key,int timeout,int max,dev.langchain4j.model.chat.request.json.JsonSchema schema,boolean cue) {
            assertEquals("api-fixture",key);assertFalse(cue);
            return new ChatModel() {
                public ChatResponse doChat(ChatRequest request) {
                    f.apiCalls.incrementAndGet();if(f.apiFailure!=null)throw f.apiFailure;return answer("API_OK","fixture-api");
                }
            };
        }
    }
}

