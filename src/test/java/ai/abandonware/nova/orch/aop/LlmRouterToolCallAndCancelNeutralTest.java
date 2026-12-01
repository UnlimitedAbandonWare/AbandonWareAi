package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.config.LlmRouterProperties;
import ai.abandonware.nova.orch.router.LlmRouterBandit;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmGatewayException;
import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import dev.langchain4j.agent.tool.ToolExecutionRequest;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class LlmRouterToolCallAndCancelNeutralTest {

    private static ChatRequest sampleRequest() {
        return ChatRequest.builder().messages(UserMessage.from("hi")).build();
    }

    @Test
    void recordingChatModelTreatsToolCallOnlyResponseAsSuccess() {
        LlmRouterBandit bandit = new LlmRouterBandit(new LlmRouterProperties());
        ToolExecutionRequest toolReq = ToolExecutionRequest.builder()
                .id("call_1")
                .name("web_search")
                .arguments("{\"q\":\"test\"}")
                .build();
        ChatResponse response = ChatResponse.builder().aiMessage(AiMessage.from(toolReq)).build();
        ChatModel delegate = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                return response;
            }
        };

        List<LlmFailureClass> failures = new ArrayList<>();
        List<LlmFailureClass> incidents = new ArrayList<>();
        LlmRouterAspect.RecordingChatModel recording = new LlmRouterAspect.RecordingChatModel(
                delegate, bandit, "route-tool", new LlmGatewayFailureClassifier());
        recording.setOnFailure(failures::add);
        recording.setIncidentReporter((ok, fc) -> {
            if (!ok) {
                incidents.add(fc);
            }
        });

        ChatResponse actual = recording.doChat(sampleRequest());
        assertEquals(response, actual);
        long[] stats = bandit.armSnapshot("route-tool");
        assertEquals(1L, stats[0]);
        assertEquals(1L, stats[1]);
        assertEquals(0L, stats[2]);
        assertEquals(List.of(), failures);
        assertEquals(List.of(), incidents);
    }

    @Test
    void auxBeanCooldownGuardTreatsToolCallOnlyResponseAsSuccess() {
        ToolExecutionRequest toolReq = ToolExecutionRequest.builder()
                .id("call_aux")
                .name("extract")
                .arguments("{}")
                .build();
        ChatResponse response = ChatResponse.builder().aiMessage(AiMessage.from(toolReq)).build();
        ChatModel delegate = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                return response;
            }
        };
        ModelRuntimeHealthTracker healthTracker = mock(ModelRuntimeHealthTracker.class);
        when(healthTracker.activeAuxBeanCooldown("auxBean", "openai", "gpt-test"))
                .thenReturn(Optional.empty());

        LlmRouterAspect.AuxBeanCooldownGuardChatModel guard = new LlmRouterAspect.AuxBeanCooldownGuardChatModel(
                delegate, healthTracker, new LlmGatewayFailureClassifier(), "auxBean", "openai", "gpt-test");

        assertEquals(response, guard.doChat(sampleRequest()));
        verify(healthTracker).recordAuxBeanOutcome("auxBean", "openai", "gpt-test", true, LlmFailureClass.NONE);
    }

    @Test
    void recordingChatModelStillMarksBlankNonToolResponseAsUnknownFailure() {
        LlmRouterBandit bandit = new LlmRouterBandit(new LlmRouterProperties());
        ChatResponse blank = ChatResponse.builder().aiMessage(AiMessage.from("   ")).build();
        ChatModel delegate = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                return blank;
            }
        };

        List<LlmFailureClass> failures = new ArrayList<>();
        LlmRouterAspect.RecordingChatModel recording = new LlmRouterAspect.RecordingChatModel(
                delegate, bandit, "route-blank", new LlmGatewayFailureClassifier());
        recording.setOnFailure(failures::add);

        recording.doChat(sampleRequest());
        long[] stats = bandit.armSnapshot("route-blank");
        assertEquals(1L, stats[0]);
        assertEquals(0L, stats[1]);
        assertEquals(List.of(LlmFailureClass.UNKNOWN), failures);
    }

    @Test
    void cancelledNeutralDoesNotPenalizeBanditPullsOrProviderCallbacks() {
        LlmRouterBandit bandit = new LlmRouterBandit(new LlmRouterProperties());
        ChatModel delegate = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                throw new LlmGatewayException(
                        "Client disconnected", LlmFailureClass.CANCELLED_NEUTRAL, "client_cancelled");
            }
        };

        List<LlmFailureClass> failures = new ArrayList<>();
        List<LlmFailureClass> incidents = new ArrayList<>();
        LlmRouterAspect.RecordingChatModel recording = new LlmRouterAspect.RecordingChatModel(
                delegate, bandit, "route-cancel", new LlmGatewayFailureClassifier());
        recording.setOnFailure(failures::add);
        recording.setIncidentReporter((ok, fc) -> incidents.add(fc));

        assertThrows(LlmGatewayException.class, () -> recording.doChat(sampleRequest()));
        long[] stats = bandit.armSnapshot("route-cancel");
        assertEquals(0L, stats[0]);
        assertEquals(0L, stats[1]);
        assertEquals(0L, stats[2]);
        assertEquals(List.of(), failures);
        assertEquals(List.of(), incidents);
    }
}
