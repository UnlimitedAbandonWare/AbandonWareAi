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
        out.put("hubLinks", hubLinks());
        return Collections.unmodifiableMap(out);
    }

    /**
     * Canonical, secret-free web navigation links exposed from the main /chat Device & Glasses Hub.
     * Separates server/web readiness from physical glasses/phone hardware connection state.
     */
    public List<Map<String, Object>> hubLinks() {
        return List.of(
                hubLink("mrbd-fold6-main", "meta-rayban-display", "mrbd",
                        "Meta Ray-Ban Display · Fold6 메인 제어",
                        "/assets/display/index.html", "web_ready", true),
                hubLink("mrbd-lens-settings", "meta-rayban-display", "mrbd",
                        "MRBD 안경 표시 · 줄예산 설정",
                        "/assets/display/index.html#lens-display", "web_ready", true),
                hubLink("fold6-companion", "meta-rayban-display", "mrbd",
                        "Galaxy Z Fold6 간소화 수음 · 페어링",
                        "/assets/display/companion.html", "web_ready", true),
                hubLink("mrbd-receiver-preview", "meta-rayban-display", "mrbd",
                        "MRBD 600×600 수신 화면 미리보기",
                        "/assets/display/meta/index.html?preview=1", "preview_ready", true),
                hubLink("mrbd-conversate", "meta-rayban-display", "mrbd",
                        "Conversate 실시간 대화 보조 (로그인 필요)",
                        "/conversate", "auth_required", true),
                hubLink("even-g2-connect", "even-g2", "even-g2",
                        "Even G2 메인 연결 · 토큰 · 연결 테스트",
                        "/assets/g2-connect/index.html", "agent_sync_ready", true),
                hubLink("even-g2-test", "even-g2", "even-g2",
                        "Even G2 테스트 · 양안 576×288 가상 렌즈",
                        "/assets/g2-display/index.html?mode=browser", "simulator_ready", false),
                hubLink("even-g2-hub", "even-g2", "even-g2",
                        "Even G2 무로그인 질문 웹앱 허브",
                        "/assets/g2-hub/index.html?hangul=bitmap#source=g2", "web_ready_sdk_optional", true),
                hubLink("even-g2-draft", "even-g2", "even-g2",
                        "Even G2 에이전트 연결 프로필 초안",
                        "/assets/g2-agent/index.html", "local_draft_only", true),
                hubLink("dabark-voice", "smartphone-dabark", "companion",
                        "다바크 (Dabark) 스마트폰 음성 대화",
                        "/assets/dabark/index.html", "web_ready", false),
                hubLink("services-overview", "web-chat", "companion",
                        "AbandonWare AI 서비스 개요 홈",
                        "/assets/services/index.html", "web_ready", false)
        );
    }

    private static Map<String, Object> hubLink(
            String id,
            String surfaceId,
            String group,
            String label,
            String href,
            String implementationState,
            boolean hardwareRequiredForDeviceDisplay
    ) {
        Map<String, Object> item = new LinkedHashMap<>();
        item.put("id", id);
        item.put("surfaceId", surfaceId);
        item.put("group", group);
        item.put("label", label);
        item.put("href", href);
        item.put("implementationState", implementationState);
        item.put("hardwareRequiredForDeviceDisplay", hardwareRequiredForDeviceDisplay);
        return Collections.unmodifiableMap(item);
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
