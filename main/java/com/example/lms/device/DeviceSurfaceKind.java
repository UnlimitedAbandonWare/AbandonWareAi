package com.example.lms.device;

import java.util.Locale;
import java.util.Optional;

/**
 * Canonical classification for primary web chat and connected external surfaces
 * that reuse the shared ChatService, RAG, memory, and tool pipelines.
 */
public enum DeviceSurfaceKind {
    WEB_CHAT("web-chat"),
    META_RAYBAN_DISPLAY("meta-rayban-display"),
    EVEN_G2("even-g2"),
    SMARTPHONE_DABARK("smartphone-dabark"),
    WEARABLE_GENERIC("wearable-generic");

    private final String id;

    DeviceSurfaceKind(String id) {
        this.id = id;
    }

    public String id() {
        return id;
    }

    public static Optional<DeviceSurfaceKind> fromId(String raw) {
        if (raw == null || raw.isBlank()) {
            return Optional.empty();
        }
        String normalized = raw.trim().toLowerCase(Locale.ROOT);
        for (DeviceSurfaceKind value : values()) {
            if (value.id.equals(normalized) || value.name().toLowerCase(Locale.ROOT).equals(normalized)) {
                return Optional.of(value);
            }
        }
        return Optional.empty();
    }
}
