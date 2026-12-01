package com.example.lms.dto;

import java.util.List;
import java.util.Map;

/** Display-only client declaration. No ownership, permission, routing or physical-device authority. */
public final class ClientSurfaceProvenance {
    public static final String KEY = "clientSurfaceProvenance";
    private ClientSurfaceProvenance() {}

    public static Map<String,Object> declaredG2() {
        return Map.of("version",1,"basis","client_declared","scope","session_contains_tagged_request",
                "labels",List.of("EVEN_G2"));
    }
    public static Map<String,Object> project(Object raw) {
        if (!(raw instanceof Map<?,?> value) || !Integer.valueOf(1).equals(value.get("version"))
                || !"client_declared".equals(value.get("basis"))
                || !"session_contains_tagged_request".equals(value.get("scope"))
                || !List.of("EVEN_G2").equals(value.get("labels"))) return Map.of();
        return declaredG2();
    }
    /** Call only after reading the current row under the existing storage lock. */
    public static void preserve(Map<String,Object> current, Map<String,Object> incoming) {
        var existing = project(current.get(KEY));
        if (!existing.isEmpty()) incoming.put(KEY,existing);
    }
}
