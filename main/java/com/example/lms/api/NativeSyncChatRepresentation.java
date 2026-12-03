package com.example.lms.api;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.api.even.EvenAgentChatContract;
import com.example.lms.api.even.G2OwnerTokenIngress;
import com.example.lms.device.DeviceSurfaceAdapter;
import com.example.lms.device.DeviceSurfaceKind;
import com.example.lms.device.DeviceSurfaceRegistry;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatResponseDto;
import com.example.lms.g2.agent.G2AgentAnswerPipeline;
import com.example.lms.g2.agent.cli.G2ConversationManager;
import com.example.lms.g2.agent.cli.G2ConversationMemory;
import com.example.lms.service.ChatResult;
import com.fasterxml.jackson.annotation.JsonValue;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.JsonToken;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectReader;
import dev.langchain4j.model.output.FinishReason;
import dev.langchain4j.model.output.TokenUsage;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.MethodParameter;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpInputMessage;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.RequestBodyAdviceAdapter;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Type;
import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** Adapts a bounded JSON representation at the existing synchronous MVC boundary. */
@ControllerAdvice(assignableTypes = ChatApiController.class)
public final class NativeSyncChatRepresentation extends RequestBodyAdviceAdapter {
    static final String AGENT_ID_HEADER = "X-OpenClaw-Agent-Id";
    private static final String NATIVE_REQUEST = NativeSyncChatRepresentation.class.getName() + ".requested";
    private static final String G2_PIPELINE = NativeSyncChatRepresentation.class.getName() + ".g2Pipeline";
    private static final String G2_MANAGER = NativeSyncChatRepresentation.class.getName() + ".g2Manager";
    private static volatile DeviceSurfaceRegistry sharedSurfaceRegistry = DeviceSurfaceRegistry.defaultRegistry();
    private final ObjectMapper json;
    private final ObjectReader strictRequest;
    private final ObjectProvider<G2AgentAnswerPipeline> g2Pipeline;
    private final ObjectProvider<G2ConversationManager> g2Manager;

    public NativeSyncChatRepresentation(ObjectMapper json) {
        this(json, null);
    }

    /** Keep grounding optional for legacy MVC fixtures and select it only after verified G2 ingress. */
    public NativeSyncChatRepresentation(ObjectMapper json, ObjectProvider<G2AgentAnswerPipeline> g2Pipeline) {
        this(json, g2Pipeline, null);
    }

    /** Optional providers preserve standalone MVC fixtures while production uses credential-scoped memory. */
    @Autowired
    public NativeSyncChatRepresentation(ObjectMapper json, ObjectProvider<G2AgentAnswerPipeline> g2Pipeline,
            ObjectProvider<G2ConversationManager> g2Manager) {
        this.json = json;
        this.g2Pipeline = g2Pipeline;
        this.g2Manager = g2Manager;
        this.strictRequest = json.readerFor(new TypeReference<Map<String, Object>>() {})
                .with(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    }

    @Autowired(required = false)
    void setDeviceSurfaceRegistry(DeviceSurfaceRegistry registry) {
        if (registry != null) {
            sharedSurfaceRegistry = registry;
        }
    }

    @Override
    public boolean supports(MethodParameter parameter, Type targetType,
            Class<? extends HttpMessageConverter<?>> converterType) {
        return parameter.getContainingClass() == ChatApiController.class
                && parameter.getMethod() != null && "chatSync".equals(parameter.getMethod().getName())
                && targetType == ChatRequestDto.class
                && MappingJackson2HttpMessageConverter.class.isAssignableFrom(converterType);
    }

    @Override
    public HttpInputMessage beforeBodyRead(HttpInputMessage input, MethodParameter parameter, Type targetType,
            Class<? extends HttpMessageConverter<?>> converterType) throws IOException {
        if (!(RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes servlet)
                || !Boolean.TRUE.equals(servlet.getRequest().getAttribute("public.request.budget.ingressComplete"))) {
            return input;
        }

        byte[] original = input.getBody().readAllBytes();
        if (!hasMessages(original)) {
            return replay(input.getHeaders(), original);
        }

        HttpServletRequest request = servlet.getRequest();
        try {
            Map<String, Object> fields = strictRequest.readValue(original);
            canonicalizeNativeText(fields);
            var projection = EvenAgentChatContract.toRequest(fields);
            if (!projection.history().isEmpty()) {
                throw invalidRequest(request);
            }
            byte[] projected = json.writeValueAsBytes(Map.of("message", projection.message(), "polish", false));
            HttpHeaders headers = new HttpHeaders();
            headers.putAll(input.getHeaders());
            MediaType contentType = headers.getContentType();
            headers.setContentType(new MediaType(contentType == null ? MediaType.APPLICATION_JSON : contentType,
                    StandardCharsets.UTF_8));
            headers.setContentLength(projected.length);
            request.setAttribute(NATIVE_REQUEST, Boolean.TRUE);
            if (G2OwnerTokenIngress.verifiedCredentialId(request) != null && g2Pipeline != null) {
                G2AgentAnswerPipeline pipeline = g2Pipeline.getIfAvailable();
                if (pipeline != null && pipeline.isEnabled()) {
                    request.setAttribute(G2_PIPELINE, pipeline);
                    G2ConversationManager manager = g2Manager == null ? null : g2Manager.getIfAvailable();
                    if (manager != null) request.setAttribute(G2_MANAGER, manager);
                }
            }
            return replay(headers, projected);
        } catch (EvenAgentChatContract.ContractException | JsonProcessingException invalid) {
            throw invalidRequest(request);
        }
    }

    private static void canonicalizeNativeText(Map<String, Object> fields) {
        if (fields.get("model") instanceof String label) {
            fields.put("model", canonicalText(label));
        }
        if (fields.get("messages") instanceof List<?> messages && messages.size() == 1
                && messages.get(0) instanceof Map<?, ?> message && message.size() == 2
                && "user".equals(message.get("role")) && message.get("content") instanceof String text) {
            fields.put("messages", List.of(Map.of("role", "user", "content", canonicalText(text))));
        }
    }

    // Keep these two Native text values aligned with SemanticRequestFingerprint.
    private static String canonicalText(String text) {
        return Normalizer.normalize(text.replace("\r\n", "\n"), Normalizer.Form.NFC);
    }

    private boolean hasMessages(byte[] original) throws IOException {
        try (JsonParser parser = json.getFactory().createParser(original)) {
            if (parser.nextToken() != JsonToken.START_OBJECT) {
                return false;
            }
            while (parser.nextToken() == JsonToken.FIELD_NAME) {
                if ("messages".equals(parser.currentName())) {
                    return true;
                }
                parser.nextToken();
                parser.skipChildren();
            }
        } catch (JsonProcessingException malformed) {
            // Preserve the normal converter's handling of an unrecognized malformed body.
            return false;
        }
        return false;
    }

    private static HttpInputMessage replay(HttpHeaders headers, byte[] bytes) {
        return new HttpInputMessage() {
            private final InputStream body = new ByteArrayInputStream(bytes);
            @Override public InputStream getBody() { return body; }
            @Override public HttpHeaders getHeaders() { return headers; }
        };
    }

    private static NativeRejection invalidRequest(HttpServletRequest request) {
        ChatGenerationAdmissionFilter.retireBeforeDispatch(request);
        return new NativeRejection(HttpStatus.BAD_REQUEST, "invalid_native_chat_request");
    }

    static final class NativeRejection extends ResponseStatusException {
        NativeRejection(HttpStatus status, String reason) {
            super(status, reason);
        }
    }

    static boolean isDabark(HttpServletRequest request) {
        return "dabark".equals(request.getHeader(AGENT_ID_HEADER));
    }

    static boolean requested(HttpServletRequest request) {
        return Boolean.TRUE.equals(request.getAttribute(NATIVE_REQUEST));
    }

    /** Invoke only after the controller's existing owner/session/budget/admission checks. */
    static ChatResponseDto grounded(HttpServletRequest request, ChatRequestDto dto, String username, String ownerKey) {
        String credentialId = G2OwnerTokenIngress.verifiedCredentialId(request);
        boolean dabark = isDabark(request);
        if (credentialId == null && !dabark) return null;
        if (credentialId == null) {
            ChatGenerationAdmissionFilter.retireBeforeDispatch(request);
            throw new NativeRejection(HttpStatus.FORBIDDEN, "native_credential_required");
        }
        var agents = request.getHeaders(AGENT_ID_HEADER);
        if (agents != null && agents.hasMoreElements()) {
            agents.nextElement();
            if (agents.hasMoreElements()) throw invalidRequest(request);
        }
        if (!requested(request)) throw invalidRequest(request);
        if (!(request.getAttribute(G2_PIPELINE) instanceof G2AgentAnswerPipeline pipeline) || !pipeline.isEnabled()) {
            ChatGenerationAdmissionFilter.retireBeforeDispatch(request);
            throw new NativeRejection(HttpStatus.SERVICE_UNAVAILABLE, "native_completion_unavailable");
        }
        // Reconstruct from the native projection so web chat's captured settings cannot enter generation.
        ChatRequestDto effective = ChatRequestDto.builder().message(dto.getMessage()).polish(false).build();
        ChatRequestDto asrGated = pipeline.correctAsrEntities(effective); // asrfix-20261112: proper-noun gate before search
        if (asrGated != null) effective = asrGated;
        effective.bindVerifiedRequestOwner(com.example.lms.service.AttachmentOwnerIdentity.forActor(username, ownerKey));
        TimeBudget previous = TimeBudgetContext.get();
        G2AgentAnswerPipeline.Result answer;
        try {
            // Even omits this header; grounding needs its bounded 24s answer window.
            if (request.getHeader("X-Budget-Ms") == null) TimeBudgetContext.set(new TimeBudget(24_000L));
            if (request.getAttribute(G2_MANAGER) instanceof G2ConversationManager manager) {
                var managed = manager.answer(G2ConversationMemory.sessionKey(credentialId, dabark), effective);
                answer = new G2AgentAnswerPipeline.Result(managed.content(), managed.usedEvidenceIds(), Map.of(), Map.of(),
                        managed.fallbackReason(), managed.model());
            } else {
                DeviceSurfaceRegistry registry = sharedSurfaceRegistry != null
                        ? sharedSurfaceRegistry : DeviceSurfaceRegistry.defaultRegistry();
                DeviceSurfaceAdapter surface = registry.resolve(request);
                if (surface.profile().kind() != DeviceSurfaceKind.EVEN_G2) {
                    G2AgentAnswerPipeline.Result surfaced = pipeline.answer(effective, surface.profile());
                    answer = surfaced != null ? surfaced : pipeline.answer(effective);
                } else {
                    answer = pipeline.answer(effective);
                }
            }
        } finally {
            if (previous == null) TimeBudgetContext.clear(); else TimeBudgetContext.set(previous);
        }
        String model = answer.modelUsed() == null || answer.modelUsed().isBlank() ? "unknown" : answer.modelUsed();
        var response = new ChatResponseDto(answer.content(), dto.getSessionId(), model,
                !answer.usedEvidenceIds().isEmpty());
        if (!"none".equals(answer.fallbackReason()) || "unknown".equalsIgnoreCase(model)) {
            return response;
        }
        var metadata = new EvenAgentChatContract.ResponseMetadata("chatcmpl_" + UUID.randomUUID(),
                Instant.now().getEpochSecond(), model);
        return new Completion(response, EvenAgentChatContract.toResponse(
                EvenAgentChatContract.CompletionState.COMPLETED, answer.content(), null, metadata));
    }

    static ChatResponseDto completed(ChatResponseDto response, ChatResult.ProviderCompletion receipt) {
        if (receipt == null || receipt.finishReason() != FinishReason.STOP
                || "unknown".equalsIgnoreCase(receipt.observedModel())) {
            return response;
        }
        var metadata = new EvenAgentChatContract.ResponseMetadata("chatcmpl_" + UUID.randomUUID(),
                Instant.now().getEpochSecond(), receipt.observedModel());
        try {
            var envelope = EvenAgentChatContract.toResponse(EvenAgentChatContract.CompletionState.COMPLETED,
                    response.getContent(), usage(receipt.usage()), metadata);
            return new Completion(response, envelope);
        } catch (EvenAgentChatContract.ContractException unrepresentable) {
            return response;
        }
    }

    /** Use the identity already returned by the native contract; unrepresentable native output has no effect. */
    static String acceptedEventId(ChatResponseDto response, boolean nativeResponse, String legacyEventId) {
        if (response instanceof Completion completion) {
            Object id = completion.envelope().get("id");
            return id instanceof String value ? value : null;
        }
        return nativeResponse ? null : legacyEventId;
    }

    private static EvenAgentChatContract.Usage usage(TokenUsage usage) {
        if (usage == null) {
            return null;
        }
        Integer input = usage.inputTokenCount();
        Integer output = usage.outputTokenCount();
        Integer total = usage.totalTokenCount();
        if (input == null || output == null || total == null || input < 0 || output < 0
                || (long) input + output != total) {
            return null;
        }
        return new EvenAgentChatContract.Usage(input, output, total);
    }

    static final class Completion extends ChatResponseDto {
        private final Map<String, Object> envelope;

        private Completion(ChatResponseDto legacy, Map<String, Object> envelope) {
            super(legacy.getContent(), legacy.getSessionId(), legacy.getModelUsed(), legacy.isRagUsed());
            withAnswerPersistence(legacy.getAnswerPersistence());
            this.envelope = envelope;
        }

        @JsonValue
        public Map<String, Object> envelope() {
            return envelope;
        }
    }
}
