package ai.abandonware.nova.orch.router;

import ai.abandonware.nova.config.LlmRouterProperties;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmGatewayException;
import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.apache.catalina.connector.ClientAbortException;
import org.junit.jupiter.api.Test;
import org.springframework.web.context.request.async.AsyncRequestNotUsableException;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CancellationException;
import java.util.function.BiConsumer;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class LlmRouterNeutralCancelIsolationTest {

    private final LlmGatewayFailureClassifier classifier = new LlmGatewayFailureClassifier();

    private static ChatRequest sampleRequest() {
        return ChatRequest.builder().messages(UserMessage.from("hi")).build();
    }

    @Test
    void cancellationClientDisconnectAndPostResponseClosureClassifyAsNeutral() {
        assertNeutral(new CancellationException("user cancelled"));
        assertNeutral(new RuntimeException(new AsyncRequestNotUsableException("SSE client disconnected")));
        assertNeutral(new RuntimeException(new ClientAbortException(new IOException("Broken pipe"))));
        assertNeutral(new UncheckedIOException(new IOException("connection reset")));
        assertNeutral(new IllegalStateException("post-response stream closed"));
        assertNeutral(new IllegalStateException("Stream closed"));
    }

    @Test
    void explicitGatewayFailureClassOutranksNestedDisconnect() {
        LlmGatewayException gateway = new LlmGatewayException(
                "provider terminal", LlmFailureClass.PROVIDER_ERROR, "provider_error");
        gateway.initCause(new ClientAbortException("Broken pipe"));

        assertEquals(LlmFailureClass.PROVIDER_ERROR, classifier.classify(gateway));
    }

    @Test
    void providerHttpFailuresKeepTheirClassifications() {
        assertEquals(LlmFailureClass.RATE_LIMIT_COOLDOWN,
                classifier.classify(new HttpException(429, "too many requests")));
        assertEquals(LlmFailureClass.AUTH_MISSING,
                classifier.classify(new HttpException(401, "unauthorized")));
        assertEquals(LlmFailureClass.HEALTH_DOWN,
                classifier.classify(new HttpException(500, "upstream server error")));
        assertEquals(LlmFailureClass.STREAM_ERROR,
                classifier.classify(new IllegalStateException("upstream stream error")));
        assertFalse(LlmGatewayFailureClassifier.isCancellation(new HttpException(429, "too many requests")));
    }

    @Test
    void directBanditNeutralSkipsPullsAndCooldownWhileRealFailuresRecord() {
        LlmRouterBandit bandit = new LlmRouterBandit(new LlmRouterProperties());

        bandit.recordOutcome("neutral", false, 10L, LlmFailureClass.CANCELLED_NEUTRAL, 30_000L);
        assertArrayEquals(new long[]{0L, 0L, 0L}, bandit.armSnapshot("neutral"));
        assertFalse(bandit.isServerCoolingDown("neutral"));

        bandit.recordOutcome("rate", false, 10L, LlmFailureClass.RATE_LIMIT_COOLDOWN, 30_000L);
        long[] rate = bandit.armSnapshot("rate");
        assertEquals(1L, rate[0]);
        assertEquals(0L, rate[1]);
        assertTrue(rate[2] > 0L);
        assertTrue(bandit.isServerCoolingDown("rate"));

        bandit.recordOutcome("auth", false, 10L, LlmFailureClass.AUTH_MISSING);
        long[] auth = bandit.armSnapshot("auth");
        assertEquals(1L, auth[0]);
        assertEquals(0L, auth[1]);
        assertTrue(auth[2] > 0L);
        assertTrue(bandit.isAuthDemoted("auth"));

        bandit.recordOutcome("health", false, 10L, LlmFailureClass.HEALTH_DOWN);
        long[] health = bandit.armSnapshot("health");
        assertEquals(1L, health[0]);
        assertEquals(0L, health[1]);
        assertTrue(health[2] > 0L);
    }

    @Test
    void recordingChatModelNeutralDisconnectDoesNotPenalizeBanditIncidentsOrCooldowns() {
        LlmRouterBandit bandit = new LlmRouterBandit(new LlmRouterProperties());
        ModelRuntimeHealthTracker tracker = new ModelRuntimeHealthTracker();
        ChatModel delegate = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                throw new RuntimeException(new ClientAbortException(new IOException("Broken pipe")));
            }
        };
        ChatModel recording = recordingChatModel(delegate, bandit, "route-neutral", tracker);
        List<LlmFailureClass> failures = new ArrayList<>();
        List<LlmFailureClass> incidents = new ArrayList<>();
        wireCallbacks(recording, failures::add, (ok, failureClass) -> incidents.add(failureClass));

        assertThrows(RuntimeException.class, () -> recording.doChat(sampleRequest()));
        assertArrayEquals(new long[]{0L, 0L, 0L}, bandit.armSnapshot("route-neutral"));
        assertEquals(List.of(), failures);
        assertEquals(List.of(), incidents);
        assertTrue(tracker.activeProviderCooldown("openai", "gpt-test").isEmpty());
    }

    @Test
    void recordingChatModelRealHttpFailuresStillRecordBanditIncidentsAndCooldowns() {
        assertHttpFailureRecorded(429, LlmFailureClass.RATE_LIMIT_COOLDOWN, true);
        assertHttpFailureRecorded(401, LlmFailureClass.AUTH_MISSING, true);
        assertHttpFailureRecorded(500, LlmFailureClass.HEALTH_DOWN, false);
    }

    private void assertNeutral(Throwable failure) {
        assertEquals(LlmFailureClass.CANCELLED_NEUTRAL, classifier.classify(failure));
        assertTrue(LlmGatewayFailureClassifier.isCancellation(failure));
        assertTrue(LlmGatewayFailureClassifier.isClientDisconnect(failure)
                || failure instanceof CancellationException);
    }

    private static void assertHttpFailureRecorded(
            int status,
            LlmFailureClass expectedClass,
            boolean expectProviderCooldown) {
        LlmRouterBandit bandit = new LlmRouterBandit(new LlmRouterProperties());
        ModelRuntimeHealthTracker tracker = new ModelRuntimeHealthTracker();
        ChatModel delegate = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                throw new HttpException(status, "scripted HTTP " + status);
            }
        };
        String key = "route-http-" + status;
        ChatModel recording = recordingChatModel(delegate, bandit, key, tracker);
        List<LlmFailureClass> failures = new ArrayList<>();
        List<LlmFailureClass> incidents = new ArrayList<>();
        wireCallbacks(recording, failures::add, (ok, failureClass) -> incidents.add(failureClass));

        assertThrows(HttpException.class, () -> recording.doChat(sampleRequest()));
        long[] stats = bandit.armSnapshot(key);
        assertEquals(1L, stats[0]);
        assertEquals(0L, stats[1]);
        assertTrue(stats[2] > 0L);
        assertEquals(List.of(expectedClass), failures);
        assertEquals(List.of(expectedClass), incidents);
        assertEquals(expectProviderCooldown, tracker.activeProviderCooldown("openai", "gpt-test").isPresent());
    }

    private static ChatModel recordingChatModel(
            ChatModel delegate,
            LlmRouterBandit bandit,
            String key,
            ModelRuntimeHealthTracker tracker) {
        try {
            Class<?> type = Class.forName("ai.abandonware.nova.orch.aop.LlmRouterAspect$RecordingChatModel");
            Constructor<?> constructor = type.getDeclaredConstructor(
                    ChatModel.class,
                    LlmRouterBandit.class,
                    String.class,
                    LlmGatewayFailureClassifier.class,
                    ModelRuntimeHealthTracker.class,
                    LlmRouterProperties.ModelConfig.class);
            constructor.setAccessible(true);
            return (ChatModel) constructor.newInstance(
                    delegate, bandit, key, new LlmGatewayFailureClassifier(), tracker, cloudConfig());
        } catch (ReflectiveOperationException ex) {
            throw new IllegalStateException(ex);
        }
    }

    private static void wireCallbacks(
            ChatModel recording,
            Consumer<LlmFailureClass> onFailure,
            BiConsumer<Boolean, LlmFailureClass> incidentReporter) {
        try {
            Method setOnFailure = recording.getClass().getDeclaredMethod("setOnFailure", Consumer.class);
            setOnFailure.setAccessible(true);
            setOnFailure.invoke(recording, onFailure);
            Method setIncidentReporter = recording.getClass().getDeclaredMethod("setIncidentReporter", BiConsumer.class);
            setIncidentReporter.setAccessible(true);
            setIncidentReporter.invoke(recording, incidentReporter);
        } catch (ReflectiveOperationException ex) {
            throw new IllegalStateException(ex);
        }
    }

    private static LlmRouterProperties.ModelConfig cloudConfig() {
        LlmRouterProperties.ModelConfig cfg = new LlmRouterProperties.ModelConfig();
        cfg.setEnabled(true);
        cfg.setProvider("openai");
        cfg.setName("gpt-test");
        cfg.setBaseUrl("https://api.openai.com/v1");
        cfg.setWeight(1.0d);
        return cfg;
    }
}
