package com.example.lms.debug.buildinfo;

import org.springframework.boot.actuate.info.Info;
import org.springframework.boot.actuate.info.InfoContributor;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.net.URL;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * [AWX][dbgiso-A] Contributes an "awx" section to /actuator/info so every agent can
 * see which build/worktree produced the running JVM without reading logs.
 */
@Component
public class AwxBuildInfoContributor implements InfoContributor {

    @Override
    public void contribute(Info.Builder builder) {
        Map<String, Object> awx = new LinkedHashMap<>();
        awx.put("buildId", AwxBuildTag.buildId());
        awx.put("tag", AwxBuildTag.tag());
        awx.put("worktree", AwxBuildTag.get("awx.worktree", "unknown"));
        awx.put("agent", AwxBuildTag.get("awx.agent", "main"));
        awx.put("buildHost", AwxBuildTag.get("awx.build.host", "unknown"));
        awx.put("pid", ProcessHandle.current().pid());
        awx.put("jvmStartedAt",
                Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime()).toString());
        awx.put("classpathKind", classpathKind());
        builder.withDetail("awx", awx);
    }

    private static String classpathKind() {
        URL self = AwxBuildTag.class.getResource("AwxBuildTag.class");
        return self != null && "jar".equals(self.getProtocol()) ? "jar" : "classes-dir";
    }
}
