package com.example.lms.device;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatResponseDto;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;

/**
 * Common gateway facade exposing core /chat, RAG, memory, and tool capabilities
 * to registered devices via modular DeviceSurfaceAdapter implementations.
 */
@Service
public class DeviceSurfaceGatewayService {
    private final DeviceSurfaceRegistry registry;
    private final ObjectProvider<ChatService> chatServiceProvider;

    public DeviceSurfaceGatewayService() {
        this(DeviceSurfaceRegistry.defaultRegistry(), null);
    }

    @Autowired
    public DeviceSurfaceGatewayService(
            DeviceSurfaceRegistry registry,
            ObjectProvider<ChatService> chatServiceProvider
    ) {
        this.registry = Objects.requireNonNullElseGet(registry, DeviceSurfaceRegistry::defaultRegistry);
        this.chatServiceProvider = chatServiceProvider;
    }

    public DeviceSurfaceAdapter resolve(HttpServletRequest request) {
        return registry.resolve(request);
    }

    public Map<String, Object> publicCatalog() {
        List<Map<String, Object>> surfaces = registry.profiles().stream()
                .map(DeviceSurfaceProfile::toPublicMap)
                .toList();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("schemaVersion", "awx.device-surfaces.v1");
        out.put("primarySurface", "web-chat");
        out.put("primaryEndpoint", "/chat");
        out.put("sharedCorePipeline", List.of("chat-service", "rag-hybrid-retriever", "persistent-memory", "agent-tools"));
        out.put("surfaceCount", surfaces.size());
        out.put("surfaces", surfaces);
        return Collections.unmodifiableMap(out);
    }

    public Optional<Map<String, Object>> publicSurface(String surfaceId) {
        return registry.findById(surfaceId)
                .map(adapter -> adapter.profile().toPublicMap());
    }

    /** Preserves existing /api/public/g2/even-agent-connection keys while exposing registered device metadata. */
    public Map<String, Object> evenConnectionPayload() {
        List<String> surfaceIds = registry.profiles().stream()
                .map(DeviceSurfaceProfile::surfaceId)
                .toList();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("schemaVersion", "awx.g2.even-agent-connection.v1");
        out.put("endpointPath", "/api/chat/sync");
        out.put("settingsPath", "/assets/g2-agent/index.html");
        out.put("suggestedName", "AbandonWare AI");
        out.put("groundingSources", List.of("brave", "graph-rag"));
        out.put("answerBudgetMs", 24000);
        out.put("primaryChatPath", "/chat");
        out.put("surfaceCatalogPath", "/api/public/devices/surfaces");
        out.put("supportedSurfaces", surfaceIds);
        return Collections.unmodifiableMap(out);
    }

    /**
     * Routes an inbound request through a resolved surface adapter and the core ChatService pipeline
     * when a surface wants unified direct execution without spinning up a separate device backend.
     */
    public Optional<ChatResponseDto> dispatchViaCoreChat(ChatRequestDto inbound, DeviceSurfaceAdapter adapter) {
        if (inbound == null || chatServiceProvider == null) {
            return Optional.empty();
        }
        ChatService chatService = chatServiceProvider.getIfAvailable();
        if (chatService == null) {
            return Optional.empty();
        }
        DeviceSurfaceAdapter active = adapter != null ? adapter : registry.resolve(null);
        ChatRequestDto adapted = active.adaptInboundRequest(inbound.toBuilder().build());
        ChatResult result = chatService.continueChat(adapted);
        if (result == null) {
            return Optional.empty();
        }
        String formatted = active.adaptOutboundText(result.content());
        String model = result.providerCompletion() != null && result.providerCompletion().observedModel() != null
                ? result.providerCompletion().observedModel() : result.modelUsed();
        return Optional.of(new ChatResponseDto(formatted, adapted.getSessionId(), model, result.ragUsed()));
    }
}
