package com.example.lms.device;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * Immutable capability descriptor for a client surface attached to the core /chat backend.
 * Zero credentials or per-user secrets belong in a profile.
 */
public record DeviceSurfaceProfile(
        String surfaceId,
        DeviceSurfaceKind kind,
        String displayName,
        String transport,
        String endpointPath,
        boolean primarySurface,
        boolean prefersRag,
        boolean prefersPersistentMemory,
        boolean prefersTools,
        boolean supportsStreaming,
        boolean supportsRichMarkdown,
        boolean allowUrls,
        int maxPreferredChars,
        int maxPreferredLines,
        List<String> capabilities
) {
    public DeviceSurfaceProfile {
        surfaceId = Objects.requireNonNull(surfaceId, "surfaceId");
        kind = Objects.requireNonNull(kind, "kind");
        displayName = Objects.requireNonNull(displayName, "displayName");
        transport = Objects.requireNonNull(transport, "transport");
        endpointPath = Objects.requireNonNull(endpointPath, "endpointPath");
        capabilities = capabilities == null ? List.of() : List.copyOf(capabilities);
    }

    /** Returns a redacted, JSON-safe projection for public discovery APIs. */
    public Map<String, Object> toPublicMap() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("surfaceId", surfaceId);
        out.put("kind", kind.id());
        out.put("displayName", displayName);
        out.put("transport", transport);
        out.put("endpointPath", endpointPath);
        out.put("primarySurface", primarySurface);
        out.put("prefersRag", prefersRag);
        out.put("prefersPersistentMemory", prefersPersistentMemory);
        out.put("prefersTools", prefersTools);
        out.put("supportsStreaming", supportsStreaming);
        out.put("supportsRichMarkdown", supportsRichMarkdown);
        out.put("allowUrls", allowUrls);
        out.put("maxPreferredChars", maxPreferredChars);
        out.put("maxPreferredLines", maxPreferredLines);
        out.put("capabilities", capabilities);
        return Collections.unmodifiableMap(out);
    }
}
