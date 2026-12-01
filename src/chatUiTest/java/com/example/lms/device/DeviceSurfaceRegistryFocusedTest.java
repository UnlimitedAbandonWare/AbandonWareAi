package com.example.lms.device;

import com.example.lms.api.EvenAgentConnectionController;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class DeviceSurfaceRegistryFocusedTest {

    @Test
    void defaultRegistryResolvesWebMetaDisplayDabarkG2AndWearableSurfaces() {
        DeviceSurfaceRegistry registry = DeviceSurfaceRegistry.defaultRegistry();

        MockHttpServletRequest web = new MockHttpServletRequest("POST", "/api/chat");
        assertThat(registry.resolve(web).profile().kind()).isEqualTo(DeviceSurfaceKind.WEB_CHAT);

        MockHttpServletRequest display = new MockHttpServletRequest("POST", "/api/display/conversate");
        assertThat(registry.resolve(display).profile().kind()).isEqualTo(DeviceSurfaceKind.META_RAYBAN_DISPLAY);

        MockHttpServletRequest dabark = new MockHttpServletRequest("POST", "/api/chat/sync");
        dabark.addHeader("X-OpenClaw-Agent-Id", "dabark");
        assertThat(registry.resolve(dabark).profile().kind()).isEqualTo(DeviceSurfaceKind.SMARTPHONE_DABARK);

        MockHttpServletRequest g2 = new MockHttpServletRequest("POST", "/api/chat/sync");
        g2.setAttribute("com.example.lms.api.NativeSyncChatRepresentation.requested", Boolean.TRUE);
        assertThat(registry.resolve(g2).profile().kind()).isEqualTo(DeviceSurfaceKind.EVEN_G2);

        MockHttpServletRequest generic = new MockHttpServletRequest("POST", "/api/chat/sync");
        generic.addHeader("X-Awx-Surface", "wearable-generic");
        assertThat(registry.resolve(generic).profile().kind()).isEqualTo(DeviceSurfaceKind.WEARABLE_GENERIC);
    }

    @Test
    void customWearableAdapterPlugsIntoRegistryAndReusesCoreChatService() {
        DeviceSurfaceProfile ringProfile = new DeviceSurfaceProfile(
                "ai-ring-v1",
                DeviceSurfaceKind.WEARABLE_GENERIC,
                "Smart AI Ring",
                "http-sync-json",
                "/api/chat/sync",
                false,
                true,
                true,
                true,
                false,
                false,
                false,
                160,
                4,
                List.of("rag", "voice-short"));
        DeviceSurfaceAdapter customRing = new DeviceSurfaceAdapter() {
            @Override
            public DeviceSurfaceProfile profile() {
                return ringProfile;
            }

            @Override
            public int priority() {
                return 5;
            }

            @Override
            public boolean matches(HttpServletRequest request, String explicitSurfaceId) {
                return "ai-ring-v1".equals(explicitSurfaceId);
            }
        };

        var registry = new DeviceSurfaceRegistry(List.of(new WebChatSurfaceAdapter(), customRing));
        var beans = new StaticListableBeanFactory();
        ChatService chatService = mock(ChatService.class);
        when(chatService.continueChat(any(ChatRequestDto.class))).thenAnswer(inv -> {
            ChatRequestDto dto = inv.getArgument(0);
            assertThat(dto.getUseRag()).isTrue();
            return ChatResult.of("Ring response line with URL https://example.com removed for tiny HUD display cleanly.", "gpt-test", true);
        });
        beans.addBean("chatService", chatService);
        var gateway = new DeviceSurfaceGatewayService(registry, beans.getBeanProvider(ChatService.class));

        MockHttpServletRequest req = new MockHttpServletRequest("POST", "/api/chat/sync");
        req.addHeader("X-Awx-Surface", "ai-ring-v1");
        DeviceSurfaceAdapter resolved = gateway.resolve(req);
        assertThat(resolved.profile().surfaceId()).isEqualTo("ai-ring-v1");

        var dto = ChatRequestDto.builder().message("status?").build();
        var reply = gateway.dispatchViaCoreChat(dto, resolved);
        assertThat(reply).isPresent();
        assertThat(reply.get().getContent()).doesNotContain("https://");
        assertThat(reply.get().getContent().length()).isLessThanOrEqualTo(160);
    }

    @Test
    void controllersExposePublicSurfaceCatalogAndLegacyG2ConnectionFields() {
        var gateway = new DeviceSurfaceGatewayService();
        var controller = new DeviceSurfaceController(gateway);
        var catalog = controller.surfaces();
        assertThat(catalog.get("primarySurface")).isEqualTo("web-chat");
        assertThat(catalog.get("primaryEndpoint")).isEqualTo("/chat");
        assertThat(catalog.get("surfaceCount")).isEqualTo(5);

        assertThat(controller.surface("even-g2").get("surfaceId")).isEqualTo("even-g2");
        assertThrows(ResponseStatusException.class, () -> controller.surface("nonexistent"));

        var g2Conn = new EvenAgentConnectionController(gateway).connection();
        assertThat(g2Conn)
                .containsEntry("schemaVersion", "awx.g2.even-agent-connection.v1")
                .containsEntry("endpointPath", "/api/chat/sync")
                .containsEntry("settingsPath", "/assets/g2-agent/index.html")
                .containsEntry("suggestedName", "AbandonWare AI")
                .containsEntry("answerBudgetMs", 24000)
                .containsEntry("primaryChatPath", "/chat");
    }
}
