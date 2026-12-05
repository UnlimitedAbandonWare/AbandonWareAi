package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

/**
 * Optional bounded bridge to the existing Gemini search worker; disabled by default.
 * <p>SearchFallbackChain reserves spend first. Each process has private output files,
 * a fixed script path, explicit model and one-call brief cap; no shell is involved.
 */
@Component
public class CliSearchBridge {
    private final Environment env;
    private final ObjectMapper mapper = new ObjectMapper();

    public CliSearchBridge(Environment env) { this.env = env; }
    public boolean enabled() { return env.getProperty("gemini.search.cli-fallback.enabled", Boolean.class, false); }

    Path resolveScriptPath() {
        String configured = env.getProperty("gemini.search.cli-script", "scripts/gemini_search_worker.py");
        Path candidate = Path.of(configured == null || configured.isBlank()
                ? "scripts/gemini_search_worker.py"
                : configured.trim());
        if (!candidate.isAbsolute()) {
            String rootProp = env.getProperty("awx.project-root", "");
            if (rootProp != null && !rootProp.isBlank()) {
                candidate = Path.of(rootProp.trim()).resolve(candidate);
            }
        }
        return candidate.toAbsolutePath().normalize();
    }

    /** Launch at most one worker; never print captured output or error text. */
    public SearchFallbackChain.Answer search(String query, String model, Duration budget) {
        if (!enabled()) return SearchFallbackChain.Answer.failed("cli_disabled", false, false);
        if (budget == null || budget.toMillis() < 1000 || model == null || model.isBlank())
            return SearchFallbackChain.Answer.failed("cli_budget_or_model", false, false);
        Process process = null;
        Path stdout = null, stderr = null;
        try {
            Path script = resolveScriptPath();
            if (!Files.isRegularFile(script) || Files.isSymbolicLink(script))
                return SearchFallbackChain.Answer.failed("cli_script_missing", false, false);
            stdout = Files.createTempFile("gemini-search-", ".json");
            stderr = Files.createTempFile("gemini-search-", ".log");
            int seconds = (int) Math.max(1, Math.min(40, budget.toSeconds() - 1));
            var command = List.of(env.getProperty("gemini.search.cli-python", "python"), "-B", script.toString(),
                    "search", query, "--model", model, "--timeout", Integer.toString(seconds),
                    "--brief-id", "product-" + UUID.randomUUID(), "--brief-cap", "1", "--max-chars", "16000");
            process = new ProcessBuilder(command).redirectOutput(stdout.toFile()).redirectError(stderr.toFile()).start();
            if (!process.waitFor(Math.max(1, budget.toMillis() - 100), TimeUnit.MILLISECONDS))
                return SearchFallbackChain.Answer.failed("cli_timeout", true, true);
            if (Files.size(stdout) > 65_536) return SearchFallbackChain.Answer.failed("cli_output_limit", true, true);
            return parse(Files.readString(stdout), model);
        } catch (InterruptedException cancelled) {
            Thread.currentThread().interrupt();
            return SearchFallbackChain.Answer.failed("cli_cancelled", process != null, true);
        } catch (Exception unavailable) {
            // fail-soft: capture files may contain private data; diagnostics use only a fixed reason.
            return SearchFallbackChain.Answer.failed("cli_unavailable", process != null, true);
        } finally {
            if (process != null && process.isAlive()) {
                process.destroyForcibly();
                try { process.waitFor(1, TimeUnit.SECONDS); }
                catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
            }
            delete(stdout);
            delete(stderr);
        }
    }

    SearchFallbackChain.Answer parse(String json, String model) {
        try {
            var card = mapper.readTree(json);
            var tokens = card.path("usage");
            // Cached cards carry historical tokens; only an observed dispatch may settle spend.
            boolean attempted = !card.path("callsUsed").isIntegralNumber() || card.path("callsUsed").asLong() != 0;
            boolean knownUsage = attempted && java.util.stream.Stream.of("promptTokenCount", "candidatesTokenCount",
                    "thoughtsTokenCount").allMatch(key -> tokens.path(key).isIntegralNumber()
                    && tokens.path(key).canConvertToLong() && tokens.path(key).asLong() >= 0);
            var usage = knownUsage ? new GeminiSearchSpendGovernor.Usage(
                    tokens.path("promptTokenCount").asLong(), tokens.path("candidatesTokenCount").asLong(),
                    tokens.path("thoughtsTokenCount").asLong()) : null;
            List<Citation> citations = new ArrayList<>();
            for (var source : card.path("sources")) {
                String url = source.path("uri").asText("");
                if (SearchFallbackChain.safeUrl(url) && citations.size() < 8)
                    citations.add(new Citation(source.path("title").asText(""), url, "gemini-cli"));
            }
            boolean grounded = "GROUNDED_OK".equals(card.path("verdict").asText())
                    && "STOP".equals(card.path("finishReason").asText()) && !citations.isEmpty();
            if (!grounded || card.path("answer").asText("").isBlank())
                return new SearchFallbackChain.Answer(AgentResult.failed("gemini-search", "cli_not_grounded", 0),
                        usage, attempted, true);
            return new SearchFallbackChain.Answer(new AgentResult("gemini-search", "OK",
                    card.path("answer").asText(), citations, "gemini-cli", model, 0,
                    attempted ? "cli_grounded" : "cli_cached", Map.of("groundingObserved", true)),
                    usage, attempted, false);
        } catch (Exception invalid) { return SearchFallbackChain.Answer.failed("cli_invalid_card", true, true); }
    }

    private static void delete(Path path) {
        if (path == null) return;
        try { Files.deleteIfExists(path); }
        catch (Exception unavailable) {
            System.getLogger(CliSearchBridge.class.getName()).log(System.Logger.Level.WARNING,
                    "[AWX][api-spend] provider=gemini reasonCode=cli_temp_cleanup_unconfirmed");
        }
    }
}
