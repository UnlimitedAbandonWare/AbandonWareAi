package com.example.lms.g2.agent.cli;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

/** Devin print-mode adapter; production stays unavailable until configuration isolation is verified. */
@Component
public final class DevinCliBackend implements G2CliBackend {
    private final CliProcessRunner runner;
    private final List<String> executable;
    private final String model;
    private final boolean syntheticIsolation;

    /** Uses the desktop-installed Devin binary without inheriting permission-mode overrides. */
    @Autowired
    public DevinCliBackend(CliProcessRunner runner,
            @Value("${awx.g2.agent.cli.devin.model:swe-2-max}") String model,
            @Value("${awx.g2.agent.cli.devin.allow-unisolated:false}") boolean allowUnisolated) {
        this(runner, binary(), model, allowUnisolated);
    }

    public DevinCliBackend(CliProcessRunner runner, String model) { this(runner, model, false); }

    DevinCliBackend(CliProcessRunner runner, List<String> executable, String model) {
        this(runner, executable, model, true);
    }

    private DevinCliBackend(CliProcessRunner runner, List<String> executable, String model, boolean syntheticIsolation) {
        this.runner = runner;
        this.executable = List.copyOf(executable);
        this.model = model;
        this.syntheticIsolation = syntheticIsolation;
    }

    @Override public String id() { return "devin"; }
    @Override public Health probe() { return syntheticIsolation ? CliAnswerSupport.probe(runner, executable, "version")
            : new Health(false, "isolation_unsupported"); }

    /** Fake-executable transport coverage only; production must pass the isolation gate first. */
    @Override public Answer answer(Turn turn, Duration timeout) throws BackendFailure {
        if (!syntheticIsolation) throw CliProcessRunner.failure(BackendFailure.Kind.UNAVAILABLE, "isolation_unsupported", null);
        try (var workspace = runner.workspace()) {
            Path prompt = workspace.path().resolve("prompt.txt");
            Files.writeString(prompt, CliAnswerSupport.prompt(turn), StandardCharsets.UTF_8);
            List<String> command = new ArrayList<>(executable);
            command.addAll(List.of("-p", "--prompt-file", prompt.toString(), "--model", model,
                    "--permission-mode", "auto"));
            var result = runner.run(workspace, command, null, timeout);
            CliAnswerSupport.requireSuccess(result);
            return CliAnswerSupport.answer(result.output(), id(), model, result.elapsedMs());
        } catch (IOException e) {
            throw CliProcessRunner.failure(BackendFailure.Kind.UNAVAILABLE, "cli_prompt_file_unavailable", null);
        }
    }

    private static List<String> binary() {
        String local = System.getenv("LOCALAPPDATA");
        return local == null ? List.of() : List.of(Path.of(local, "Programs", "Devin", "resources", "app",
                "extensions", "windsurf", "devin", "bin", "devin.exe").toString());
    }
}
