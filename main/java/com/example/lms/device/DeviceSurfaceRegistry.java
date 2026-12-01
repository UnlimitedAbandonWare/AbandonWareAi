package com.example.lms.device;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Central registry of external and web client surface adapters backed by the core /chat service.
 * Additional Spring @Component DeviceSurfaceAdapter beans are discovered automatically.
 */
@Component
public class DeviceSurfaceRegistry {
    private static final DeviceSurfaceRegistry DEFAULT_INSTANCE = new DeviceSurfaceRegistry(List.of(
            new WebChatSurfaceAdapter(),
            new MetaRaybanDisplaySurfaceAdapter(),
            new SmartphoneDabarkSurfaceAdapter(),
            new EvenG2SurfaceAdapter(),
            new GenericWearableSurfaceAdapter()));

    private final List<DeviceSurfaceAdapter> adapters;
    private final Map<String, DeviceSurfaceAdapter> byId;
    private final DeviceSurfaceAdapter defaultAdapter;

    @Autowired
    public DeviceSurfaceRegistry(List<DeviceSurfaceAdapter> discoveredAdapters) {
        List<DeviceSurfaceAdapter> sorted = new ArrayList<>();
        if (discoveredAdapters != null) {
            sorted.addAll(discoveredAdapters);
        }
        if (sorted.isEmpty()) {
            sorted.addAll(DEFAULT_INSTANCE.adapters());
        }
        sorted.sort(Comparator.comparingInt(DeviceSurfaceAdapter::priority)
                .thenComparing(a -> a.profile().surfaceId()));
        Map<String, DeviceSurfaceAdapter> index = new LinkedHashMap<>();
        for (DeviceSurfaceAdapter adapter : sorted) {
            index.putIfAbsent(DeviceSurfaceSupport.normalizeId(adapter.profile().surfaceId()), adapter);
        }
        this.adapters = List.copyOf(sorted);
        this.byId = Map.copyOf(index);
        this.defaultAdapter = index.getOrDefault("web-chat", this.adapters.get(0));
    }

    public static DeviceSurfaceRegistry defaultRegistry() {
        return DEFAULT_INSTANCE;
    }

    public List<DeviceSurfaceAdapter> adapters() {
        return adapters;
    }

    public List<DeviceSurfaceProfile> profiles() {
        return adapters.stream().map(DeviceSurfaceAdapter::profile).toList();
    }

    public Optional<DeviceSurfaceAdapter> findById(String surfaceId) {
        String key = DeviceSurfaceSupport.normalizeId(surfaceId);
        return Optional.ofNullable(byId.get(key));
    }

    public DeviceSurfaceAdapter resolve(HttpServletRequest request) {
        String explicit = DeviceSurfaceSupport.explicitSurfaceId(request);
        if (!explicit.isEmpty()) {
            DeviceSurfaceAdapter direct = byId.get(explicit);
            if (direct != null) {
                return direct;
            }
        }
        for (DeviceSurfaceAdapter adapter : adapters) {
            if (adapter.matches(request, explicit)) {
                return adapter;
            }
        }
        return defaultAdapter;
    }
}
