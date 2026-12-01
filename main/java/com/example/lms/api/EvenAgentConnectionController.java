package com.example.lms.api;

import com.example.lms.device.DeviceSurfaceGatewayService;
import java.util.Map;
import java.util.Objects;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class EvenAgentConnectionController {
    private final DeviceSurfaceGatewayService deviceGateway;

    public EvenAgentConnectionController() {
        this(new DeviceSurfaceGatewayService());
    }

    @Autowired
    public EvenAgentConnectionController(DeviceSurfaceGatewayService deviceGateway) {
        this.deviceGateway = Objects.requireNonNullElseGet(deviceGateway, DeviceSurfaceGatewayService::new);
    }

    @GetMapping(value = "/api/public/g2/even-agent-connection", produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> connection() {
        return deviceGateway.evenConnectionPayload();
    }
}
