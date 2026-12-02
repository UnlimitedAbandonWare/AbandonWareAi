package com.example.lms.api;

import com.example.lms.api.even.G2OwnerTokenIngress;
import com.example.lms.domain.ChatSession;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mockStatic;

class G2BrowserPreviewScopeTest {
    @Test
    void namespacesSeparateMainPreviewAndDifferentBrowsers() {
        String browser = "12345678-1234-1234-1234-123456789012";
        String preview = G2BrowserPreviewScope.ownerKey(browser);
        var mainTurn = new ChatSession("main", browser, "ANON");
        var previewTurn = new ChatSession("preview", preview, "ANON");

        assertThat(ChatSessionAccessGuard.canAccess(mainTurn, "anonymousUser", preview)).isFalse();
        assertThat(ChatSessionAccessGuard.canAccess(previewTurn, "anonymousUser", browser)).isFalse();
        assertThat(ChatSessionAccessGuard.canAccess(previewTurn, "anonymousUser",
                G2BrowserPreviewScope.ownerKey("another-browser"))).isFalse();
        assertThat(ChatSessionAccessGuard.canAccess(previewTurn, "anonymousUser", preview)).isTrue();
    }

    @Test
    void selectorLimitsChatOnlyAndPreservesAdmissionFingerprintIsolation() {
        var request = new MockHttpServletRequest("POST", "/api/chat/stream");
        var ordinary = SemanticRequestFingerprint.request(request, "/api/chat/stream", "fixture");
        request.addHeader(G2BrowserPreviewScope.HEADER, G2BrowserPreviewScope.VALUE);
        assertThat(G2BrowserPreviewScope.requested(request, "/api/chat/stream")).isTrue();
        assertThat(G2BrowserPreviewScope.requested(request, "/api/chat")).isFalse();
        assertThat(SemanticRequestFingerprint.request(request, "/api/chat/stream", "fixture")).isNotEqualTo(ordinary);
        assertThat(G2BrowserPreviewScope.requested(request, "/api/chat/sync")).isTrue();

        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(request)).thenReturn("fixture-credential");
            assertThat(G2BrowserPreviewScope.requested(request, "/api/chat/sync")).isFalse();
        }
    }
}
