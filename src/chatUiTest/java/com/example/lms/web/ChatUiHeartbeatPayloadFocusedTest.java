package com.example.lms.web;

import com.example.lms.debug.buildinfo.AwxBuildTag;
import org.junit.jupiter.api.Test;

import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class ChatUiHeartbeatPayloadFocusedTest {

    @Test
    @SuppressWarnings("unchecked")
    void exposesRuntimeReleaseMatchingAwxBuildTagAcrossVariants() {
        Map<String, Object> ok = ChatUiHeartbeatPayload.from(Map.of("status", "OK"));
        Map<String, Object> aged = ChatUiHeartbeatPayload.withAge(ok, 1250L);
        Map<String, Object> down = ChatUiHeartbeatPayload.disabled("probe_unavailable");

        for (Map<String, Object> payload : new Map[] { ok, aged, down }) {
            assertThat(payload).containsKey("runtimeRelease");
            Map<String, Object> release = (Map<String, Object>) payload.get("runtimeRelease");
            assertThat(release.get("buildId")).isEqualTo(AwxBuildTag.buildId());
            assertThat(release.get("tag")).isEqualTo(AwxBuildTag.tag());
            assertThat(String.valueOf(release.get("classpathKind")))
                    .isIn("jar", "classes-dir");
            assertThat(release).doesNotContainKeys("prompt", "rawQuery", "secret", "token");
        }
    }
}
