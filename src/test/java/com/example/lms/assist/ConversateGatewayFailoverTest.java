package com.example.lms.assist;

import ai.abandonware.nova.config.*;
import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import ai.abandonware.nova.orch.router.LlmRouterBandit;
import com.example.lms.guard.KeyResolver;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.llm.gateway.*;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.mock.env.MockEnvironment;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ConversateGatewayFailoverTest {
    @Test void nativeCardFailureUsesRegisteredApisAndSameEvidenceBeforeTheExistingVerifier() throws Exception {
        String text="미개봉 제품은 7일 이내 환불이 가능합니다.";
        var json=new ObjectMapper();String answer=ConversateLocalCardGeneratorTest.compactReply(text,"[\"e1\"]","[]");
        var received=new ArrayList<String>();
        // Explicit API-first replay contract; the device-loss first-API contract stays separate below.
        try(var local=server("/api/chat",500,"{\"error\":\"unavailable\"}",received);
            var a=server("/v1/chat/completions",503,"{\"error\":\"unavailable\"}",received);
            var b=server("/v1/chat/completions",200,json.writeValueAsString(Map.of("choices",List.of(Map.of("message",Map.of("role","assistant","content",answer))))),received);
            var context=new AnnotationConfigApplicationContext()){
            var env=new MockEnvironment().withProperty("conversate.enabled","true").withProperty("llmrouter.enabled","true")
                    .withProperty("llmrouter.api-first.enabled","true").withProperty("llmrouter.api-first.route-order","cloud-a,cloud-b")
                    .withProperty("GROQ_API_KEY","synthetic-registered-key")
                    .withProperty("llm.api-key","ollama").withProperty("FIXTURE_API_KEY","synthetic-registered-key")
                    .withProperty("OPENAI_API_KEY","synthetic-registered-key");
            context.setEnvironment(env);
            var props=new LlmRouterProperties();
            var primary=route("local","qwen3:fixture",local.base());primary.setFallbackKey("cloud-a");primary.setDeviceRole("rtx3090");
            var first=route("openai","cloud-a",a.base());first.setFallbackKey("cloud-b");
            props.setModels(new LinkedHashMap<>(Map.of("local",primary,"cloud-a",first,"cloud-b",route("groq","cloud-b",b.base()))));
            var policy=new LlmGatewayProperties();policy.setEnforcement(LlmGatewayProperties.Enforcement.ENFORCE);
            policy.getLocalDeviceFailover().setEnabled(true);policy.getLocalDeviceFailover().setEnforcement(LlmGatewayProperties.Enforcement.ENFORCE);
            policy.getCloud().setEnabled(true);policy.getCloud().setRouteKey("cloud-a");
            var tracker=new ModelRuntimeHealthTracker();var probe=new HybridLlmGatewayProbeService(policy,tracker,null,new LlmRouteScorer(),env);
            org.springframework.test.util.ReflectionTestUtils.setField(probe,"groqFreeTierGuard",mock(com.example.lms.agent.GroqFreeTierGuard.class));
            @SuppressWarnings("unchecked") ObjectProvider<KeyResolver> keys=mock(ObjectProvider.class);
            var guard=new NovaModelGuardProperties();guard.setEnabled(false);
            var router=new LlmRouterAspect(env,props,new LlmRouterBandit(props),guard,keys,probe,null,new LlmGatewayFailureClassifier(),tracker,null);
            context.registerBean(LlmRouterAspect.class,()->router);
            context.registerBean(ConversateLocalCardGenerator.class,()->new ConversateLocalCardGenerator(true,local.base(),"qwen3:fixture",4000));
            context.refresh();
            var result=context.getBean(ConversateLocalCardGenerator.class).generate("환불 조건은?",ConversateLocalCardGeneratorTest.EVIDENCE,true,1000);
            assertEquals("GENERATED",result.reason(),"reason attempts="+result.attempts()+" calls="+local.calls.get()+","+a.calls.get()+","+b.calls.get()
                    +" fbSkip="+TraceStore.get("llm.gateway.fallback.skippedReason"));assertEquals(text,result.card().text());assertEquals(List.of("doc-1"),result.card().sourceIds());
            assertEquals(3,result.attempts());assertEquals(1,local.calls.get());assertEquals(1,a.calls.get());assertEquals(1,b.calls.get());
            assertEquals(3,received.size());var original=json.readTree(received.get(0)).path("messages");
            assertEquals(original,json.readTree(received.get(1)).path("messages"));assertEquals(original,json.readTree(received.get(2)).path("messages"));
            assertFalse(TraceStore.getAll().toString().contains(text));
        }finally{TraceStore.clear();}
    }
    @Test void deviceFailureUsesFirstRegisteredApiWithSameEvidence() throws Exception {
        String text="미개봉 제품은 7일 이내 환불이 가능합니다.";
        var json=new ObjectMapper();String answer=ConversateLocalCardGeneratorTest.compactReply(text,"[\"e1\"]","[]");
        var received=new ArrayList<String>();
        try(var local=server("/api/chat",500,"{\"error\":\"GPU is lost\"}",received);
            var a=server("/v1/chat/completions",200,json.writeValueAsString(Map.of("choices",List.of(Map.of("message",Map.of("role","assistant","content",answer))))),received);
            var b=server("/v1/chat/completions",200,json.writeValueAsString(Map.of("choices",List.of(Map.of("message",Map.of("role","assistant","content",answer))))),received);
            var context=new AnnotationConfigApplicationContext()){
            var env=new MockEnvironment().withProperty("conversate.enabled","true").withProperty("llmrouter.enabled","true")
                    .withProperty("llmrouter.api-first.enabled","false")
                    .withProperty("llm.api-key","ollama").withProperty("FIXTURE_API_KEY","synthetic-registered-key")
                    .withProperty("OPENAI_API_KEY","synthetic-registered-key");
            context.setEnvironment(env);
            var props=new LlmRouterProperties();
            var primary=route("local","qwen3:fixture",local.base());primary.setFallbackKey("cloud-a");primary.setDeviceRole("rtx3090");
            var first=route("openai","cloud-a",a.base());first.setFallbackKey("cloud-b");
            props.setModels(new LinkedHashMap<>(Map.of("local",primary,"cloud-a",first,"cloud-b",route("openai","cloud-b",b.base()))));
            var policy=new LlmGatewayProperties();policy.setEnforcement(LlmGatewayProperties.Enforcement.ENFORCE);
            policy.getLocalDeviceFailover().setEnabled(true);policy.getLocalDeviceFailover().setEnforcement(LlmGatewayProperties.Enforcement.ENFORCE);
            policy.getCloud().setEnabled(true);policy.getCloud().setRouteKey("cloud-a");
            var tracker=new ModelRuntimeHealthTracker();var probe=new HybridLlmGatewayProbeService(policy,tracker,null,new LlmRouteScorer(),env);
            @SuppressWarnings("unchecked") ObjectProvider<KeyResolver> keys=mock(ObjectProvider.class);
            var guard=new NovaModelGuardProperties();guard.setEnabled(false);
            var router=new LlmRouterAspect(env,props,new LlmRouterBandit(props),guard,keys,probe,null,new LlmGatewayFailureClassifier(),tracker,null);
            context.registerBean(LlmRouterAspect.class,()->router);
            context.registerBean(ConversateLocalCardGenerator.class,()->new ConversateLocalCardGenerator(true,local.base(),"qwen3:fixture",4000));
            context.refresh();
            var result=context.getBean(ConversateLocalCardGenerator.class).generate("환불 조건은?",ConversateLocalCardGeneratorTest.EVIDENCE,true,1000);
            assertEquals("GENERATED",result.reason(),"reason attempts="+result.attempts()+" calls="+local.calls.get()+","+a.calls.get()+","+b.calls.get()
                    +" fbSkip="+TraceStore.get("llm.gateway.fallback.skippedReason"));assertEquals(text,result.card().text());assertEquals(List.of("doc-1"),result.card().sourceIds());
            assertEquals(2,result.attempts());assertEquals(1,local.calls.get());assertEquals(1,a.calls.get());assertEquals(0,b.calls.get());
            assertEquals(2,received.size());var original=json.readTree(received.get(0)).path("messages");
            assertEquals(original,json.readTree(received.get(1)).path("messages"));
            System.out.println("GWFO_FIRST_API attempts="+result.attempts()+" calls="+local.calls.get()+","+a.calls.get()+","+b.calls.get()+" messagesEqual=true reason="+result.reason());
            assertFalse(TraceStore.getAll().toString().contains(text));
        }finally{TraceStore.clear();}
    }
    @Test void deviceFailureDoesNotReplayFirstApiTerminalErrors() {
        for (int status : List.of(401,403,429,503)) {
            var failure=org.springframework.web.reactive.function.client.WebClientResponseException.create(
                    status,"synthetic",null,new byte[0],StandardCharsets.UTF_8);
            assertBoundedFailure(new LlmGatewayException("Device lost",LlmFailureClass.GPU_DEVICE_LOST,"local_endpoint_open"),
                    failure,"local","openai",1);
        }
        assertBoundedFailure(new LlmGatewayException("Device lost",LlmFailureClass.GPU_DEVICE_LOST,"local_endpoint_open"),
                new java.util.concurrent.CancellationException("synthetic cancellation"),"local","openai",1);
    }

    @Test void cancellationBeforeFallbackMakesNoAdditionalCalls() {
        assertBoundedFailure(new java.util.concurrent.CancellationException("synthetic cancellation"),
                new IllegalStateException("must not run"),"local","openai",0);
    }

    @Test void deviceEscapeKeepsOtherProviderOrderTransitionsBlocked() {
        assertBoundedFailure(new LlmGatewayException("Missing",LlmFailureClass.MODEL_MISSING,"model_missing"),
                new IllegalStateException("must not run"),"local","openai",0);
        assertBoundedFailure(new LlmGatewayException("Device lost",LlmFailureClass.GPU_DEVICE_LOST,"local_endpoint_open"),
                new IllegalStateException("must not run"),"gemini","openai",0);
        assertBoundedFailure(new LlmGatewayException("Device lost",LlmFailureClass.GPU_DEVICE_LOST,"local_endpoint_open"),
                new IllegalStateException("must not run"),"local","ollama_3090",0);
    }

    @Test void genericLocal5xxWithoutApiFirstDoesNotReplay() {
        for(int status:List.of(500,502,503,504)) {
            assertBoundedFailure(httpFailure(status),new IllegalStateException("must not run"),"local","openai",0);
        }
    }

    @Test void apiFirstLocalReplayStopsOnNon503ApiErrors() {
        for(int status:List.of(401,403,429,500,502,504)) {
            assertApiFirstLocalStop(httpFailure(500),httpFailure(status),"openai","groq",1);
        }
        var quota=new LlmGatewayException("synthetic quota",LlmFailureClass.RATE_LIMIT_COOLDOWN,"insufficient_quota");
        quota.initCause(httpFailure(503));
        assertApiFirstLocalStop(httpFailure(500),quota,"openai","groq",1);
    }

    @Test void apiFirstLocalReplayRejectsNon500AndOutputFences() {
        for(int status:List.of(502,503,504)) {
            assertApiFirstLocalStop(httpFailure(status),httpFailure(503),"openai","groq",0);
        }
        for(String reason:List.of("tool_side_effect_started","stream_error_after_partial","timeout_after_partial",
                "provider_execution_uncertain","blank_response")) {
            var failure=new LlmGatewayException("synthetic fence",LlmFailureClass.HEALTH_DOWN,reason);
            failure.initCause(httpFailure(500));
            assertApiFirstLocalStop(failure,httpFailure(503),"openai","groq",0);
            var apiFailure=new LlmGatewayException("synthetic fence",LlmFailureClass.HEALTH_DOWN,reason);
            apiFailure.initCause(httpFailure(503));
            assertApiFirstLocalStop(httpFailure(500),apiFailure,"openai","groq",1);
        }
        assertApiFirstLocalStop(new java.util.concurrent.CancellationException("synthetic cancellation"),
                httpFailure(503),"openai","groq",0);
    }

    @Test void apiFirstLocalReplayKeepsSameProviderBackwardAndUnknownRoutesBlocked() {
        assertApiFirstLocalStop(httpFailure(500),httpFailure(503),"openai","openai",1);
        assertApiFirstLocalStop(httpFailure(500),httpFailure(503),"gemini","openai",1);
        assertApiFirstLocalStop(httpFailure(500),httpFailure(503),"unregistered","groq",0);
    }

    private static RuntimeException httpFailure(int status) {
        return org.springframework.web.reactive.function.client.WebClientResponseException.create(
                status,"synthetic",null,new byte[0],StandardCharsets.UTF_8);
    }

    private static void assertApiFirstLocalStop(RuntimeException primaryFailure,RuntimeException apiFailure,
            String apiProvider,String extraProvider,int expectedApiCalls) {
        var primaryCalls=new AtomicInteger();var apiCalls=new AtomicInteger();var extraCalls=new AtomicInteger();
        dev.langchain4j.model.chat.ChatModel primary=new dev.langchain4j.model.chat.ChatModel(){
            public dev.langchain4j.model.chat.response.ChatResponse chat(List<dev.langchain4j.data.message.ChatMessage> messages){
                primaryCalls.incrementAndGet();throw primaryFailure;
            }};
        dev.langchain4j.model.chat.ChatModel api=new dev.langchain4j.model.chat.ChatModel(){
            public dev.langchain4j.model.chat.response.ChatResponse chat(List<dev.langchain4j.data.message.ChatMessage> messages){
                apiCalls.incrementAndGet();throw apiFailure;
            }};
        dev.langchain4j.model.chat.ChatModel extra=new dev.langchain4j.model.chat.ChatModel(){
            public dev.langchain4j.model.chat.response.ChatResponse chat(List<dev.langchain4j.data.message.ChatMessage> messages){
                extraCalls.incrementAndGet();throw new AssertionError("Unexpected replay");
            }};
        var gateway=new FallbackAwareChatModel(primary,(failure,used)->
                !used.contains("cloud-a")?new FallbackAwareChatModel.ResolvedFallback(api,"cloud-a",null):
                !used.contains("cloud-b")?new FallbackAwareChatModel.ResolvedFallback(extra,"cloud-b",null):null,
                new LlmGatewayFailureClassifier(),null,"local",null,null,null,2)
                .withApiFirstPolicy()
                .withRouteProviderLookup(key->key.equals("local")?"local":key.equals("cloud-a")?apiProvider:extraProvider)
                .withFallbackProviderOrder(List.of("openai","gemini","groq","ollama_3090"));
        try {
            assertThrows(RuntimeException.class,()->gateway.chat(List.of(dev.langchain4j.data.message.UserMessage.from("synthetic input"))));
            assertEquals(1,primaryCalls.get());assertEquals(expectedApiCalls,apiCalls.get());assertEquals(0,extraCalls.get());
        } finally {TraceStore.clear();}
    }

    private static void assertBoundedFailure(RuntimeException primaryFailure, RuntimeException apiFailure,
            String fromProvider, String toProvider, int expectedApiCalls) {
        var primaryCalls=new AtomicInteger();var apiCalls=new AtomicInteger();var extraCalls=new AtomicInteger();
        var inputs=new ArrayList<List<dev.langchain4j.data.message.ChatMessage>>();
        dev.langchain4j.model.chat.ChatModel primary=new dev.langchain4j.model.chat.ChatModel(){
            public dev.langchain4j.model.chat.response.ChatResponse chat(List<dev.langchain4j.data.message.ChatMessage> messages){
                primaryCalls.incrementAndGet();inputs.add(messages);throw primaryFailure;
            }};
        dev.langchain4j.model.chat.ChatModel api=new dev.langchain4j.model.chat.ChatModel(){
            public dev.langchain4j.model.chat.response.ChatResponse chat(List<dev.langchain4j.data.message.ChatMessage> messages){
                apiCalls.incrementAndGet();inputs.add(messages);throw apiFailure;
            }};
        dev.langchain4j.model.chat.ChatModel extra=new dev.langchain4j.model.chat.ChatModel(){
            public dev.langchain4j.model.chat.response.ChatResponse chat(List<dev.langchain4j.data.message.ChatMessage> messages){
                extraCalls.incrementAndGet();throw new AssertionError("Unexpected extra API call");
            }};
        var gateway=new FallbackAwareChatModel(primary,(failure,used)->
                !used.contains("cloud-a")?new FallbackAwareChatModel.ResolvedFallback(api,"cloud-a",null):
                !used.contains("cloud-b")?new FallbackAwareChatModel.ResolvedFallback(extra,"cloud-b",null):null,
                new LlmGatewayFailureClassifier(),null,"primary",null,null,null,2)
                .withRouteProviderLookup(key->key.equals("primary")?fromProvider:toProvider)
                .withFallbackProviderOrder(List.of("openai","gemini","groq","ollama_3090"));
        try {
            assertThrows(RuntimeException.class,()->gateway.chat(List.of(dev.langchain4j.data.message.UserMessage.from("synthetic input"))));
            assertEquals(1,primaryCalls.get());assertEquals(expectedApiCalls,apiCalls.get());assertEquals(0,extraCalls.get());
            if(expectedApiCalls==1)assertEquals(inputs.get(0),inputs.get(1));
            System.out.println("GWFO_STOP from="+fromProvider+" to="+toProvider+" failure="+new LlmGatewayFailureClassifier().classify(apiFailure)
                    +" calls="+primaryCalls.get()+","+apiCalls.get()+","+extraCalls.get());
        } finally {TraceStore.clear();}
    }

    private static LlmRouterProperties.ModelConfig route(String provider,String model,String url){
        var cfg=new LlmRouterProperties.ModelConfig();cfg.setEnabled(true);cfg.setProvider(provider);cfg.setName(model);cfg.setBaseUrl(url);cfg.setStage("chat");
        if(!provider.equals("local"))cfg.setCredentialEnv("FIXTURE_API_KEY");return cfg;
    }
    private static Server server(String path,int status,String response,List<String> requests) throws Exception {
        var http=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);var calls=new AtomicInteger();
        http.createContext(path,e->{calls.incrementAndGet();requests.add(new String(e.getRequestBody().readAllBytes(),StandardCharsets.UTF_8));
            byte[] data=response.getBytes(StandardCharsets.UTF_8);e.getResponseHeaders().set("Content-Type","application/json");e.sendResponseHeaders(status,data.length);e.getResponseBody().write(data);e.close();});
        http.start();return new Server(http,calls);
    }
    private record Server(HttpServer http,AtomicInteger calls) implements AutoCloseable {
        String base(){return "http://127.0.0.1:"+http.getAddress().getPort()+"/v1";}
        public void close(){http.stop(0);}
    }
}
