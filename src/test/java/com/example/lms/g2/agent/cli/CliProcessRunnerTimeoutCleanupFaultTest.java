package com.example.lms.g2.agent.cli;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.Timeout;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.api.parallel.Isolated;

import java.io.IOException;
import java.net.URISyntaxException;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import static java.nio.file.StandardCopyOption.ATOMIC_MOVE;
import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

@Isolated("Observes the runner's JVM-wide I/O thread names")
@Timeout(25)
class CliProcessRunnerTimeoutCleanupFaultTest {
    private static final Path PID_FILE = Path.of("child.pid");
    private static final Path CHILD_ARTIFACT = Path.of("scratch", "partial.txt");

    @TempDir
    Path workRoot;

    @Test
    void timeoutDestroysChildAndReclaimsReadersAndWorkspace() throws Exception {
        assertCleanup(Duration.ofSeconds(5), false, "cli_deadline");
    }

    @Test
    void cancellationDestroysChildAndReclaimsReadersAndWorkspace() throws Exception {
        assertCleanup(Duration.ofSeconds(30), true, "cli_interrupted");
    }

    private void assertCleanup(Duration timeout, boolean cancel, String reason) throws Exception {
        List<String> command = childCommand();
        var runner = new CliProcessRunner(workRoot, CliProcessRunner.OUTPUT_LIMIT_BYTES);
        var workspace = runner.workspace();
        Set<Thread> baseline = Thread.getAllStackTraces().keySet();
        var outcome = new FutureTask<>(() -> {
            try (workspace) {
                return assertThrows(BackendFailure.class, () -> runner.run(workspace, command, null, timeout));
            }
        });
        var invocation = new Thread(outcome, "cli-cleanup-test-invocation");
        invocation.setDaemon(true);
        invocation.start();

        ProcessHandle child = null;
        try {
            child = awaitChild(workspace.path(), outcome);
            List<Thread> readers = awaitReaders(baseline, outcome);
            assertTrue(child.isAlive(), "The fault child must be running before timeout or cancellation");
            assertTrue(Files.isRegularFile(workspace.path().resolve(CHILD_ARTIFACT)),
                    "The child must have created the nested artifact");

            if (cancel) invocation.interrupt();
            BackendFailure failure = outcome.get(8, TimeUnit.SECONDS);
            ProcessHandle observedChild = child;
            assertAll(
                    () -> assertEquals(BackendFailure.Kind.TIMEOUT, failure.kind()),
                    () -> assertEquals(reason, failure.getMessage()),
                    () -> assertChildExited(observedChild),
                    () -> assertReadersStopped(readers),
                    this::assertWorkspaceRemoved);
        } finally {
            // Reap only the test child if an assertion exposes a runner cleanup regression.
            if (invocation.isAlive()) invocation.interrupt();
            if (child == null) child = findChild(workspace.path()).orElse(null);
            if (child != null && child.isAlive()) child.destroyForcibly();
            invocation.join(3_000);
        }
    }

    private static ProcessHandle awaitChild(Path workspace, FutureTask<?> outcome) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(4);
        while (!outcome.isDone() && System.nanoTime() < deadline) {
            var child = findChild(workspace);
            if (child.isPresent()) return child.get();
            Thread.sleep(10);
        }
        return fail("The fault child did not publish a live PID before the invocation ended or startup timed out");
    }

    private static Optional<ProcessHandle> findChild(Path workspace) throws IOException {
        try {
            return ProcessHandle.of(Long.parseLong(Files.readString(workspace.resolve(PID_FILE))));
        } catch (NoSuchFileException absent) {
            return Optional.empty();
        }
    }

    private static List<Thread> awaitReaders(Set<Thread> baseline, FutureTask<?> outcome) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(4);
        while (!outcome.isDone() && System.nanoTime() < deadline) {
            List<Thread> readers = Thread.getAllStackTraces().entrySet().stream()
                    .filter(entry -> !baseline.contains(entry.getKey()) && "g2-cli-io".equals(entry.getKey().getName()))
                    .filter(entry -> Arrays.stream(entry.getValue()).anyMatch(frame ->
                            CliProcessRunner.class.getName().equals(frame.getClassName())
                                    && "capture".equals(frame.getMethodName())))
                    .map(Map.Entry::getKey)
                    .toList();
            if (readers.size() == 2) return readers;
            Thread.sleep(10);
        }
        return fail("Did not observe both the stdout and stderr readers before cleanup");
    }

    private static void assertChildExited(ProcessHandle child) throws Exception {
        try {
            child.onExit().get(2, TimeUnit.SECONDS);
        } catch (TimeoutException e) {
            fail("CLI child PID " + child.pid() + " survived cleanup", e);
        }
        assertFalse(child.isAlive(), "CLI child must be dead");
    }

    private static void assertReadersStopped(List<Thread> readers) throws InterruptedException {
        for (Thread reader : readers) {
            reader.join(2_000);
        }
        List<Long> surviving = readers.stream().filter(Thread::isAlive).map(Thread::getId).toList();
        assertTrue(surviving.isEmpty(), () -> "CLI pipe reader threads survived cleanup: " + surviving);
    }

    private void assertWorkspaceRemoved() throws IOException {
        try (var entries = Files.list(workRoot)) {
            assertEquals(List.of(), entries.map(Path::getFileName).toList(),
                    "Closing the CLI workspace must leave no turn directories or temporary files");
        }
    }

    private static List<String> childCommand() throws URISyntaxException {
        String java = System.getProperty("os.name").startsWith("Windows") ? "java.exe" : "java";
        Path executable = Path.of(System.getProperty("java.home"), "bin", java);
        Path classes = Path.of(HangingChild.class.getProtectionDomain().getCodeSource().getLocation().toURI());
        return List.of(executable.toString(), "-cp", classes.toString(), HangingChild.class.getName());
    }

    public static final class HangingChild {
        public static void main(String[] args) throws Exception {
            ProcessHandle parent = ProcessHandle.current().parent().orElseThrow();
            Files.createDirectories(CHILD_ARTIFACT.getParent());
            Files.writeString(CHILD_ARTIFACT, "incomplete child output");
            System.out.println("stdout open");
            System.err.println("stderr open");
            Path pending = Files.writeString(Path.of("child.pid.pending"), Long.toString(ProcessHandle.current().pid()));
            Files.move(pending, PID_FILE, ATOMIC_MOVE);
            // Hang for the lifetime of the test JVM, even after stdin closes.
            parent.onExit().get();
        }
    }
}
