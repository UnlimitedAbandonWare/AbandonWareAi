package com.example.lms.agent.search;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.env.MockEnvironment;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;

import static org.junit.jupiter.api.Assertions.*;

class CliSearchBridgePathResolutionTest {

    @Test
    void resolvesRelativeScriptAgainstConfiguredProjectRoot(@TempDir Path tempDir) throws Exception {
        Path scriptsDir = Files.createDirectories(tempDir.resolve("scripts"));
        Path worker = Files.writeString(scriptsDir.resolve("custom_worker.py"), "print('{}')\n");

        MockEnvironment env = new MockEnvironment()
                .withProperty("awx.project-root", tempDir.toString())
                .withProperty("gemini.search.cli-script", "scripts/custom_worker.py");
        CliSearchBridge bridge = new CliSearchBridge(env);

        assertEquals(worker.toAbsolutePath().normalize(), bridge.resolveScriptPath());
    }

    @Test
    void missingConfiguredScriptFailsSoftWithoutProcessLaunch(@TempDir Path tempDir) {
        MockEnvironment env = new MockEnvironment()
                .withProperty("gemini.search.cli-fallback.enabled", "true")
                .withProperty("awx.project-root", tempDir.toString())
                .withProperty("gemini.search.cli-script", "scripts/nonexistent_worker.py");
        CliSearchBridge bridge = new CliSearchBridge(env);

        var answer = bridge.search("query", "gemini-2.5-flash", Duration.ofSeconds(3));
        assertFalse(answer.attempted());
        assertEquals("cli_script_missing", answer.result().reasonCode());
    }
}
