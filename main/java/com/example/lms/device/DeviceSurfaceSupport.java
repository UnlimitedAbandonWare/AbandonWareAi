package com.example.lms.device;

import com.example.lms.g2.agent.G2CitationFormatter;
import jakarta.servlet.http.HttpServletRequest;

import java.util.List;
import java.util.Locale;

/**
 * Shared request-matching and bounded display formatting helpers across all DeviceSurfaceAdapter implementations.
 */
final class DeviceSurfaceSupport {
    static final String SURFACE_HEADER = "X-Awx-Surface";
    static final String AGENT_HEADER = "X-OpenClaw-Agent-Id";
    static final String NATIVE_ATTR = "com.example.lms.api.NativeSyncChatRepresentation.requested";

    private DeviceSurfaceSupport() {
    }

    static String explicitSurfaceId(HttpServletRequest request) {
        if (request == null) {
            return "";
        }
        String header = request.getHeader(SURFACE_HEADER);
        if (header != null && !header.isBlank()) {
            return normalizeId(header);
        }
        String param = request.getParameter("surface");
        return param == null ? "" : normalizeId(param);
    }

    static String normalizeId(String raw) {
        return raw == null ? "" : raw.trim().toLowerCase(Locale.ROOT);
    }

    static String servletPath(HttpServletRequest request) {
        if (request == null) {
            return "";
        }
        String uri = request.getRequestURI();
        return uri == null ? "" : uri.trim().toLowerCase(Locale.ROOT);
    }

    static String formatForProfile(String rawAnswer, DeviceSurfaceProfile profile) {
        if (rawAnswer == null) {
            return "";
        }
        String text = rawAnswer.strip();
        if (text.isEmpty() || profile == null) {
            return text;
        }
        if (!profile.allowUrls() && profile.maxPreferredChars() > 0 && profile.maxPreferredLines() > 0) {
            return G2CitationFormatter.format(text, List.of(),
                    profile.maxPreferredChars(), profile.maxPreferredLines());
        }
        int maxChars = profile.maxPreferredChars();
        if (maxChars > 0 && text.length() > maxChars) {
            int cut = Math.max(1, maxChars - 3);
            return text.substring(0, cut).stripTrailing() + "...";
        }
        return text;
    }
}
