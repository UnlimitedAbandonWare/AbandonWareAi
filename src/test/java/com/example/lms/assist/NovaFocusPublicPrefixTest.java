package com.example.lms.assist;

import com.example.lms.learning.gemini.GeminiGateway;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic Display public-boundary fixtures; never credentials or model calls. */
class NovaFocusPublicPrefixTest {
    private static final String CORE = "A useful answer sentence.";
    private static final List<String> SURFACES = List.of("fold", "lens");
    private static NovaFocusState.View view(String body, boolean complete) {
        return new NovaFocusState.View("server", "activation", "turn", 7, 2, true,
            complete ? "ANSWER_READY" : "THINKING", "", "question", body, "fold", complete ? "receipt" : "", 0, "",
            NovaFocusSettings.defaults().effectivePresentation(), false, false, 400, null, complete);
    }
    @Test void ordinaryUserSentenceRemainsExactOnBothSurfaces() {
        for (var surface : SURFACES) assertEquals(CORE, view(CORE, false).forTarget(surface).answerText());
    }
    @Test void urlNeverAppearsOnEitherPublicSurface() {
        for (var surface : SURFACES) for (boolean complete : new boolean[]{false,true}) {
            String shown = view(CORE+" See https://example.invalid/reference. More useful text.", complete).forTarget(surface).answerText();
            assertFalse(shown.contains("https://"), surface); assertFalse(shown.contains("example.invalid"), surface);
            assertTrue(shown.startsWith(CORE), surface);
        }
    }
    @Test void inlineDiagnosticEnvelopeCannotEnterPublicPrefix() {
        for (var surface : SURFACES) for (boolean complete : new boolean[]{false,true}) {
            String shown = view(CORE+" TRACE_JSON:{\"detail\":\"SYNTHETIC_DIAGNOSTIC\"}. More text.", complete).forTarget(surface).answerText();
            assertEquals(CORE, shown, surface);
        }
    }
    @Test void syntheticPrivateMetadataCannotEnterPublicAnswer() throws Exception {
        // Normal structured fixture construction; no real secret is read or stored.
        String metadata = new ObjectMapper().writeValueAsString(Map.of("token", "SYNTHETIC_PRIVATE_VALUE"));
        for (var surface : SURFACES) for (boolean complete : new boolean[]{false,true}) {
            String shown = view(CORE+" "+metadata+". More text.", complete).forTarget(surface).answerText();
            assertFalse(shown.contains("SYNTHETIC_PRIVATE_VALUE"), surface); assertTrue(shown.startsWith(CORE), surface);
        }
    }
    @Test void reasoningAndSearchSnippetEnvelopesStayPrivate() {
        for (var tail : List.of("<think>SYNTHETIC_REASONING. Hidden.</think>", "search_snippet: SYNTHETIC_RETRIEVAL. Hidden."))
            for (var surface : SURFACES) for (boolean complete : new boolean[]{false,true})
                assertEquals(CORE, view(CORE+" "+tail, complete).forTarget(surface).answerText(), surface);
    }
    @Test void everyCharacterBoundaryIsSafeAndAppendOnlyThroughFinal() throws Exception {
        String metadata = new ObjectMapper().writeValueAsString(Map.of("token", "SYNTHETIC_PRIVATE_VALUE"));
        for (String raw : List.of(CORE+" See https://example.invalid/source. Second useful sentence.",
                CORE+" TRACE_JSON:{\"detail\":\"SYNTHETIC_DIAGNOSTIC\"}. Hidden.", CORE+" "+metadata+". Hidden.",
                CORE+" <think>SYNTHETIC_REASONING. Hidden.</think>", CORE+" search_snippet: SYNTHETIC_RETRIEVAL. Hidden.")) {
            for (var surface : SURFACES) {
                String previous="";
                for (int i=0;i<=raw.length();i++) {
                    String shown=view(raw.substring(0,i),false).forTarget(surface).answerText();
                    assertFalse(shown.contains("SYNTHETIC"), surface+" split="+i);
                    assertFalse(shown.contains("https"), surface+" split="+i);
                    assertTrue(shown.startsWith(previous), surface+" split="+i); previous=shown;
                }
                assertTrue(view(raw,true).forTarget(surface).answerText().startsWith(previous));
            }
        }
    }
    @Test void publicProjectionPreservesIdentityAndPartialFinalReceiptSemantics() {
        var partial=view(CORE,false);
        for(var surface:SURFACES){var shown=partial.forTarget(surface);assertFalse(shown.answerComplete());assertTrue(shown.answerPrefixStable());
            assertEquals(partial.answerVersion(),shown.answerVersion());assertEquals(partial.activationId(),shown.activationId());
            assertTrue(shown.renderReceiptTicket()==null||shown.renderReceiptTicket().isEmpty());}
        assertEquals("receipt",view(CORE,true).forTarget("fold").renderReceiptTicket());
        assertNull(view(CORE,true).forTarget("lens").renderReceiptTicket());
    }
    @Test void canonicalGroundingRemainsInternalWhileBothPublicViewsAreCoreOnly() {
        String raw=CORE+"\nSources:\nhttps://example.invalid/source";
        var metadata=new GeminiGateway.GroundingMetadata(List.of("synthetic lookup"),List.of(),List.of(),new GeminiGateway.SearchEntryPoint("<div>synthetic entrypoint</div>"));
        var grounded=new GeminiGateway.GroundedAnswer(raw,"synthetic-model",metadata,List.of(raw),true);
        var outcome=new NovaFocusAnswer.ModelOutcome("selected","route","model",false,"none","synthetic provider detail");
        var internal=new NovaFocusState.View("server","activation","turn",7,2,true,"ANSWER_READY","","question",raw,"fold","receipt",0,"",
            NovaFocusSettings.defaults().effectivePresentation(),false,false,400,grounded,true,outcome,null,null);
        for(var surface:SURFACES){var shown=internal.forTarget(surface);assertEquals(CORE,shown.answerText());assertNull(shown.grounding());assertNull(shown.modelOutcome());assertNull(shown.originalError());}
        assertSame(grounded,internal.grounding());assertSame(outcome,internal.modelOutcome());assertEquals(raw,internal.answerText());
    }
    @Test void structuredSearchSnippetAndCodeUrlsStayPrivate() throws Exception {
        String snippet=new ObjectMapper().writeValueAsString(Map.of("search_snippet","SYNTHETIC_RETRIEVAL"));
        for(var surface:SURFACES){
            assertEquals(CORE,view(CORE+" "+snippet+". Hidden.",true).forTarget(surface).answerText());
            String shown=view(CORE+" `https://example.invalid/code`",true).forTarget(surface).answerText();
            assertFalse(shown.contains("https"));assertFalse(shown.contains("example.invalid"));
            assertFalse(view("https://example.invalid/only",true).forTarget(surface).answerText().contains("휴대폰"));
        }
    }
    @Test void completedLineWithoutPunctuationIsProgressiveAndUnicodePriceStaysExact() {
        for(var surface:SURFACES){
            assertEquals("첫 핵심 줄\n",view("첫 핵심 줄\n다음 줄 작성 중",false).forTarget(surface).answerText());
            String text="가격은 12,900원입니다. 추가 확인이 필요합니다. 👨‍👩‍👧‍👦";
            assertEquals(text,view(text,true).forTarget(surface).answerText());
        }
    }
    private static NovaFocusState state(){
        var d=NovaFocusSettings.defaults();
        return new NovaFocusState("server",new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation()));
    }
    @Test void exactRunUserDeltaCanPublishSafeCoreBeforeFinalWithoutChangingCanonicalPrefix() throws Exception {
        var state=state();state.open(0,"fold");state.typed("manual","question",0);var request=state.tick(1200);assertNotNull(request);state.accepted(request,"turn");
        var registry=new com.example.lms.service.chat.ChatRunRegistry();
        org.springframework.test.util.ReflectionTestUtils.setField(registry,"replayCapacity",16);
        var run=registry.beginOrJoin(987651L).context();
        String raw=CORE+" See https://example.invalid/source. "+"More useful text. ".repeat(8);
        try(var binding=com.example.lms.service.chat.ChatRunExecutionContext.bind(run)){
            run.installFoldTextConsumer(prefix->state.foldPartial(request,"turn",prefix));
            try(var permit=run.permitFoldStreaming(true);var stage=com.example.lms.service.chat.ChatRunExecutionContext.bindProviderTextStage("chat_draft")){
                var output=com.example.lms.service.chat.ChatRunExecutionContext.providerTextConsumer();assertNotNull(output);output.accept(raw);
                String early=state.view(1300).forTarget("fold").answerText();assertTrue(early.startsWith(CORE));assertFalse(early.contains("https"));assertFalse(state.view(1300).answerComplete());
                long version=state.view(1300).answerVersion();run.requireFoldPrefix(raw);state.answer(request,"turn",raw,"receipt",1400);
                assertEquals(version,state.view(1400).answerVersion());assertEquals(raw,state.view(1400).answerText());assertTrue(state.view(1400).forTarget("fold").answerText().startsWith(early));
                state.close("user_closed");output.accept("Late text. "+"x".repeat(50));assertEquals("",state.view(1500).forTarget("fold").answerText());
            }
        }finally{org.springframework.test.util.ReflectionTestUtils.invokeMethod(registry,"shutdown");}
    }
    @Test void realFastVisionCallbackReachesSafePublicStateBeforeSyntheticProviderCompletion(){
        var state=state();state.open(0,"fold");state.typed("manual","question",0);var request=state.tick(1200);assertNotNull(request);state.accepted(request,"turn");
        var env=new org.springframework.mock.env.MockEnvironment().withProperty("GEMINI_API_KEY","test-fixture-key-0000000000000000");
        var vision=new FastVisionService(env,null);var completed=new java.util.concurrent.atomic.AtomicBoolean(false);var prefixes=new ArrayList<String>();
        String body=CORE+"\nSee https://example.invalid/source.\nSecond useful sentence.";
        vision.invoker((model,messages,out)->{
            out.delta(CORE+"\n");assertFalse(prefixes.isEmpty());assertFalse(completed.get());
            out.delta("See https://example.invalid/source.\n");out.delta("Second useful sentence.");
            completed.set(true);out.complete(dev.langchain4j.model.chat.response.ChatResponse.builder().aiMessage(dev.langchain4j.data.message.AiMessage.from(body)).build());
        });
        vision.answerImage("synthetic image question","aW1hZ2U=","image/png",()->true,prefix->{
            assertFalse(completed.get());state.foldPartial(request,"turn",prefix);String shown=state.view(1300).forTarget("fold").answerText();
            assertTrue(shown.startsWith(CORE));assertFalse(shown.contains("https"));assertFalse(state.view(1300).answerComplete());prefixes.add(shown);
        });
        assertTrue(completed.get());assertFalse(prefixes.isEmpty());state.answer(request,"turn",body,"receipt",1400);
        assertTrue(state.view(1400).forTarget("fold").answerText().startsWith(prefixes.get(prefixes.size()-1)));
    }
    @Test void rawViewJsonUsesPublicProjectionAndRetainsOnlyInternalCanonicalMetadata() {
        var json=new ObjectMapper();String raw=CORE+" https://example.invalid/source. TRACE_JSON:{\"detail\":\"SYNTHETIC_DIAGNOSTIC\"}.";
        var metadata=new GeminiGateway.GroundingMetadata(List.of("synthetic lookup"),List.of(),List.of(),new GeminiGateway.SearchEntryPoint("<div>synthetic entrypoint</div>"));
        var grounded=new GeminiGateway.GroundedAnswer(raw,"synthetic-model",metadata,List.of(raw),true);
        var outcome=new NovaFocusAnswer.ModelOutcome("selected","route","model",false,"none","synthetic provider detail");
        var internal=new NovaFocusState.View("server","activation","turn",7,2,true,"ANSWER_READY","","question",raw,"fold","receipt",0,"",
            NovaFocusSettings.defaults().effectivePresentation(),false,false,400,grounded,true,outcome,null,null);
        var wire=json.valueToTree(internal);assertEquals(CORE,wire.path("answerText").asText());
        assertFalse(wire.hasNonNull("grounding"));assertFalse(wire.hasNonNull("originalError"));assertFalse(wire.hasNonNull("effectiveRoute"));
        assertEquals(raw,internal.answerText());assertSame(grounded,internal.grounding());assertSame(outcome,internal.modelOutcome());
        var partial=view("첫 핵심 줄\n다음 줄 작성 중",false);var projected=partial.forTarget("fold");
        assertEquals(projected.answerText(),json.valueToTree(projected).path("answerText").asText());
        assertEquals(partial.forTarget("fold").answerText(),json.valueToTree(partial).path("answerText").asText());
    }
}
