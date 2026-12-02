package com.example.lms.g2.agent.cli;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.ByteArrayOutputStream;
import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** Runs bounded CLI children without a shell or server-secret environment inheritance.
 * Each turn owns an initially empty directory; concurrent turns never share files.
 */
@Component
public final class CliProcessRunner {
    static final int OUTPUT_LIMIT_BYTES = 64 * 1024;
    private static final Set<String> ENVIRONMENT_NAMES = Set.of("PATH", "SYSTEMROOT", "WINDIR",
            "TEMP", "TMP", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
            "PROGRAMFILES", "PROGRAMFILES(X86)");
    private final Path workRoot;
    private final int outputLimitBytes;
    private final Set<Path> ownedWorkspaces = ConcurrentHashMap.newKeySet();

    /** The configured root contains only disposable, per-attempt working directories. */
    @Autowired
    public CliProcessRunner(@Value("${awx.g2.agent.cli.workdir:var/g2-agent/cli-work}") String workdir) {
        this(Path.of(workdir), OUTPUT_LIMIT_BYTES);
    }

    CliProcessRunner(Path workRoot, int outputLimitBytes) {
        this.workRoot = workRoot.toAbsolutePath().normalize();
        if (outputLimitBytes < 1) throw new IllegalArgumentException("output_limit_positive_required");
        this.outputLimitBytes = outputLimitBytes;
    }

    /** Creates an empty turn directory, refusing links and a repository as the configured root. */
    public Workspace workspace() throws BackendFailure {
        try {
            for (Path p = workRoot; p != null; p = p.getParent()) {
                if (Files.isSymbolicLink(p)) throw new IOException("linked_workdir");
            }
            if (Files.exists(workRoot.resolve(".git")) || Files.exists(workRoot.resolve("AGENTS.md"))) {
                throw new IOException("repository_workdir");
            }
            Files.createDirectories(workRoot);
            Path directory = Files.createTempDirectory(workRoot, "turn-");
            ownedWorkspaces.add(directory);
            return new Workspace(directory);
        } catch (IOException | SecurityException e) {
            throw failure(BackendFailure.Kind.UNAVAILABLE, "cli_workdir_unavailable", null);
        }
    }

    /** Captures merged UTF-8 output while draining overflow; timeout includes bounded cleanup. */
    public Result run(Workspace workspace, List<String> arguments, String input, Duration timeout)
            throws BackendFailure {
        return run(workspace, arguments, input, timeout, Map.of());
    }

    /** Adapter-owned overrides never come from the inherited server environment. */
    public Result run(Workspace workspace, List<String> arguments, String input, Duration timeout,
            Map<String, String> overrides) throws BackendFailure {
        return run(workspace, arguments, input, timeout, overrides, List.of());
    }

    /** Exchanges a bounded number of lines over a task-owned CLI's stdio. */
    public Result runHandshake(Workspace workspace, List<String> arguments, List<LineExchange> exchanges,
            Duration timeout, Map<String, String> overrides) throws BackendFailure {
        if (exchanges.isEmpty() || exchanges.size() > 4) throw new IllegalArgumentException("cli_invalid_handshake");
        return run(workspace, arguments, null, timeout, overrides, List.copyOf(exchanges));
    }

    private Result run(Workspace workspace, List<String> arguments, String input, Duration timeout,
            Map<String, String> overrides, List<LineExchange> exchanges) throws BackendFailure {
        long started = System.nanoTime();
        long budget = timeout.toNanos();
        if (budget <= 0) throw failure(BackendFailure.Kind.TIMEOUT, "cli_deadline", null);
        long deadline = started + budget;
        long executionDeadline = deadline - Math.min(TimeUnit.MILLISECONDS.toNanos(100), budget / 10);
        List<String> command = List.copyOf(arguments);
        if (!ownedWorkspaces.contains(workspace.path()) || command.isEmpty()
                || !Path.of(command.get(0)).isAbsolute()) {
            throw failure(BackendFailure.Kind.UNAVAILABLE, "cli_invalid_command", null);
        }
        var workers = Executors.newFixedThreadPool(3, task -> {
            Thread thread = new Thread(task, "g2-cli-io");
            thread.setDaemon(true);
            return thread;
        });
        Set<ProcessHandle> owned = new LinkedHashSet<>();
        Process process = null;
        try {
            ProcessBuilder builder = new ProcessBuilder(transportArguments(command)).directory(workspace.path().toFile());
            Map<String, String> environment = safeEnvironment(builder.environment(), overrides);
            builder.environment().clear();
            builder.environment().putAll(environment);
            process = builder.start();
            owned.add(process.toHandle());
            Process child = process;
            Future<Capture> output = workers.submit(() -> exchanges.isEmpty()
                    ? capture(child.getInputStream(), outputLimitBytes) : handshake(child, exchanges, outputLimitBytes));
            Future<Capture> error = workers.submit(() -> capture(child.getErrorStream(), outputLimitBytes));
            Future<?> writer = exchanges.isEmpty() ? workers.submit(() -> {
                try (var stdin = child.getOutputStream()) {
                    if (input != null) stdin.write(input.getBytes(StandardCharsets.UTF_8));
                } catch (IOException ignored) {
                    // A CLI may exit before consuming stdin; its exit/output remains authoritative.
                }
            }) : java.util.concurrent.CompletableFuture.completedFuture(null);
            waitForExit(process, owned, executionDeadline);
            stopTree(owned, deadline);
            Capture captured = output.get(remaining(deadline), TimeUnit.NANOSECONDS);
            Capture diagnostics = error.get(remaining(deadline), TimeUnit.NANOSECONDS);
            writer.get(remaining(deadline), TimeUnit.NANOSECONDS);
            return new Result(process.exitValue(), captured.text(), captured.truncated() || diagnostics.truncated(),
                    TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started), diagnostics.text());
        } catch (TimeoutException e) {
            throw failure(BackendFailure.Kind.TIMEOUT, "cli_deadline", null);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw failure(BackendFailure.Kind.TIMEOUT, "cli_interrupted", null);
        } catch (IOException | SecurityException e) {
            throw failure(BackendFailure.Kind.UNAVAILABLE, "cli_spawn_unavailable", null);
        } catch (ExecutionException e) {
            throw failure(BackendFailure.Kind.BAD_OUTPUT, "cli_output_unreadable", null);
        } finally {
            if (process != null) {
                rememberDescendants(process.toHandle(), owned);
                stopTree(owned, deadline);
                closeStreams(process);
            }
            workers.shutdownNow();
        }
    }

    private static void waitForExit(Process process, Set<ProcessHandle> owned, long deadline)
            throws InterruptedException, TimeoutException {
        do {
            rememberDescendants(process.toHandle(), owned);
            if (process.waitFor(Math.min(remaining(deadline), TimeUnit.MILLISECONDS.toNanos(10)),
                    TimeUnit.NANOSECONDS)) return;
        } while (true);
    }

    private static void rememberDescendants(ProcessHandle parent, Set<ProcessHandle> owned) {
        try (var descendants = parent.descendants()) {
            descendants.forEach(owned::add);
        }
    }

    private static void stopTree(Set<ProcessHandle> owned, long deadline) {
        for (ProcessHandle parent : List.copyOf(owned)) rememberDescendants(parent, owned);
        List<ProcessHandle> reverse = new ArrayList<>(owned);
        java.util.Collections.reverse(reverse);
        for (ProcessHandle handle : reverse) if (handle.isAlive()) handle.destroyForcibly();
        for (ProcessHandle handle : reverse) {
            if (!handle.isAlive()) continue;
            try {
                handle.onExit().get(Math.max(1, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            } catch (ExecutionException | TimeoutException ignored) {
                // Signals have already been sent to every observed owned process.
            }
        }
    }

    private static long remaining(long deadline) throws TimeoutException {
        long nanos = deadline - System.nanoTime();
        if (nanos <= 0) throw new TimeoutException();
        return nanos;
    }

    private static Capture capture(InputStream stream, int limit) throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        boolean truncated = false;
        for (int count; (count = stream.read(chunk)) != -1;) {
            int keep = Math.min(count, limit - bytes.size());
            bytes.write(chunk, 0, keep);
            truncated |= keep < count;
        }
        return new Capture(bytes.toString(StandardCharsets.UTF_8), truncated);
    }

    private static Capture handshake(Process child, List<LineExchange> exchanges, int limit) throws IOException {
        String last = "";
        int read = 0;
        try (var input = new BufferedInputStream(child.getInputStream()); var output = child.getOutputStream()) {
            for (LineExchange exchange : exchanges) {
                output.write((exchange.request() + "\n").getBytes(StandardCharsets.UTF_8));
                output.flush();
                while (true) {
                    var line = new ByteArrayOutputStream();
                    int next;
                    while ((next = input.read()) != -1 && next != '\n') {
                        if (++read > limit) return new Capture("", true);
                        line.write(next);
                    }
                    if (next == -1) return new Capture("", false);
                    if (++read > limit) return new Capture("", true);
                    last = line.toString(StandardCharsets.UTF_8);
                    if (exchange.acceptsReply().test(last)) break;
                }
            }
        }
        return new Capture(last, false);
    }

    public record LineExchange(String request, java.util.function.Predicate<String> acceptsReply) { }

    static Map<String, String> safeEnvironment(Map<String, String> inherited) {
        return safeEnvironment(inherited, Map.of());
    }

    static Map<String, String> safeEnvironment(Map<String, String> inherited, Map<String, String> overrides) {
        Map<String, String> safe = new java.util.HashMap<>();
        inherited.forEach((key, value) -> {
            if (ENVIRONMENT_NAMES.contains(key.toUpperCase(Locale.ROOT))) safe.put(key, value);
        });
        overrides.forEach((key, value) -> {
            if (!"CODEX_HOME".equals(key) || value == null || !Path.of(value).isAbsolute())
                throw new IllegalArgumentException("cli_environment_override_denied");
            safe.put(key, value);
        });
        return safe;
    }

    Path isolatedHome(String backend) { return workRoot.resolveSibling("cli-home").resolve(backend); }

    // Windows ProcessBuilder otherwise loses embedded quotes in unquoted arguments. These are
    // CRT transport quotes, not a shell command; keep the executable as a separate absolute path.
    private static List<String> transportArguments(List<String> arguments) {
        if (!System.getProperty("os.name").startsWith("Windows")) return arguments;
        List<String> encoded = new ArrayList<>();
        encoded.add(arguments.get(0));
        for (String argument : arguments.subList(1, arguments.size())) {
            StringBuilder value = new StringBuilder("\"");
            int backslashes = 0;
            for (char c : argument.toCharArray()) {
                if (c == '\\') { backslashes++; continue; }
                value.append("\\".repeat(c == '"' ? backslashes * 2 + 1 : backslashes));
                value.append(c);
                backslashes = 0;
            }
            value.append("\\".repeat(backslashes * 2)).append('"');
            encoded.add(value.toString());
        }
        return encoded;
    }

    private static void closeStreams(Process process) {
        try { process.getOutputStream().close(); } catch (IOException ignored) { }
        try { process.getInputStream().close(); } catch (IOException ignored) { }
        try { process.getErrorStream().close(); } catch (IOException ignored) { }
    }

    static BackendFailure failure(BackendFailure.Kind kind, String safeMessage, Integer exitCode) {
        return new BackendFailure(kind, safeMessage, exitCode);
    }

    /** Reads an authoritative answer file with the same byte cap as stdout. */
    String readAnswer(Path file) throws BackendFailure {
        try {
            if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS)) {
                throw failure(BackendFailure.Kind.BAD_OUTPUT, "cli_answer_missing", 0);
            }
            try (InputStream input = Files.newInputStream(file)) {
                byte[] bytes = input.readNBytes(outputLimitBytes + 1);
                if (bytes.length > outputLimitBytes) {
                    throw failure(BackendFailure.Kind.BAD_OUTPUT, "cli_answer_too_large", 0);
                }
                return new String(bytes, StandardCharsets.UTF_8);
            }
        } catch (IOException e) {
            throw failure(BackendFailure.Kind.BAD_OUTPUT, "cli_answer_unreadable", 0);
        }
    }

    /** A subprocess result contains private transient text; callers must never log the record. */
    public record Result(int exitCode, String output, boolean truncated, long elapsedMs, String stderr) {
        public Result(int exitCode, String output, boolean truncated, long elapsedMs) {
            this(exitCode, output, truncated, elapsedMs, "");
        }
        @Override public String toString() {
            return "CliResult[exitCode=" + exitCode + ",truncated=" + truncated + ",elapsedMs=" + elapsedMs + "]";
        }
    }

    private record Capture(String text, boolean truncated) { }

    /** Task-owned directory; close deletes only this runner's directory without following links. */
    public final class Workspace implements AutoCloseable {
        private final Path directory;

        private Workspace(Path directory) { this.directory = directory; }
        public Path path() { return directory; }

        @Override public void close() {
            if (!ownedWorkspaces.remove(directory)) return;
            try (var files = Files.walk(directory)) {
                for (Path file : files.sorted(Comparator.reverseOrder()).toList()) Files.deleteIfExists(file);
            } catch (IOException ignored) {
                // A failed cleanup never grants permission to touch another directory.
            }
        }
    }
}
