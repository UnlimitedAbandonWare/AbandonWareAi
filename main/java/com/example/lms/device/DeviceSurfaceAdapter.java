package com.example.lms.device;

import com.example.lms.dto.ChatRequestDto;
import jakarta.servlet.http.HttpServletRequest;

/**
 * Extensible SPI allowing web chat, smart glasses, smartphones, and future wearables
 * to plug into the shared ChatService/RAG/Memory/Tool pipeline without separate backends.
 */
public interface DeviceSurfaceAdapter {

    DeviceSurfaceProfile profile();

    /** Lower priority wins when multiple adapters could match a request. */
    default int priority() {
        return 100;
    }

    boolean matches(HttpServletRequest request, String explicitSurfaceId);

    /**
     * Applies surface defaults to a mutable request copy (never elevating privilege,
     * touching auth headers, or mutating web settings snapshots).
     */
    default ChatRequestDto adaptInboundRequest(ChatRequestDto inbound) {
        if (inbound == null) {
            return null;
        }
        DeviceSurfaceProfile p = profile();
        if (inbound.getUseRag() == null && p.prefersRag()) {
            inbound.setUseRag(Boolean.TRUE);
        }
        if (inbound.getResponseLength() == null || inbound.getResponseLength().isBlank()) {
            inbound.setResponseLength(p.maxPreferredChars() > 0 && p.maxPreferredChars() <= 300
                    ? "short" : "standard");
        }
        return inbound;
    }

    /** Formats an already-generated response for the surface's physical display limits. */
    default String adaptOutboundText(String rawAnswer) {
        return DeviceSurfaceSupport.formatForProfile(rawAnswer, profile());
    }
}
