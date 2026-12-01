package com.example.lms.device;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.util.Map;
import java.util.Objects;

/**
 * Redacted discovery endpoint for external AI glasses, smartphones, and wearable adapters
 * connected to the shared core /chat service.
 */
@RestController
@RequestMapping("/api/public/devices")
public class DeviceSurfaceController {
    private final DeviceSurfaceGatewayService gatewayService;

    @Autowired
    public DeviceSurfaceController(DeviceSurfaceGatewayService gatewayService) {
        this.gatewayService = Objects.requireNonNullElseGet(gatewayService, DeviceSurfaceGatewayService::new);
    }

    @GetMapping(value = "/surfaces", produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> surfaces() {
        return gatewayService.publicCatalog();
    }

    @GetMapping(value = "/surfaces/{surfaceId}", produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> surface(@PathVariable String surfaceId) {
        return gatewayService.publicSurface(surfaceId)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "unknown_device_surface"));
    }
}
