package com.example.lms.rulebreaker;

import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

record RuleBreakerRunView(String runId, String status, boolean finished, String mode, String startedAt,
                          String problem, Object solVerified, Branch finalVerification, String answer,
                          List<Iteration> iterations) {
    private static final List<String> ROLES = List.of("positive", "neutral", "negative");
    private static final Set<String> RUN_ERRORS = Set.of("queue_full", "queue_wait_timeout", "interrupted",
            "final_verify_unavailable", "final_verify_sol_not_performed");
    private static final Set<String> FAILURES = Set.of("model_refusal", "rb_policy_block", "local_gatekeeper_denied",
            "missing_env_key", "provider_auth_denied", "provider_rate_limited", "json_format_error",
            "os_permission_error", "gpu_resource_block", "test_failure", "budget_exceeded");
    private static final Pattern RESOURCE_FAILURE = Pattern.compile("gpu_resource_block:([a-z0-9_]+)");
    private static final Set<String> RESOURCE_REASONS = Set.of("gpu_probe_unavailable", "windows_commit_headroom",
            "physical_ram_headroom", "vram_headroom", "vram_with_competing_11434", "model_weight_unavailable",
            "model_residency_probe_unavailable", "competing_11434_probe_unavailable", "invalid_vram_budget",
            "invalid_context", "invalid_weight_estimate", "gguf_size_unavailable");

    static RuleBreakerRunView from(JsonNode root) {
        var steps = new ArrayList<Iteration>();
        String answer = "";
        for (var entry : root.path("iterations")) {
            steps.add(iteration(entry));
            String plan = entry.path("neutral").path("parsed").path("plan").asText();
            if (!plan.isBlank()) {
                answer = SafeRedactor.redact(plan.substring(0, Math.min(8_000, plan.length())));
            }
        }
        var verified = root.path("solVerified");
        var finalVerification = branch("final", root.path("finalVerify"));
        String status = root.path("status").asText("error");
        boolean finished = !root.path("finishedAt").asText("").isBlank();
        // The engine can provisionally set accepted while its independent SOL check is in progress.
        if (!finished && "accepted".equals(status)) {
            status = "verifying";
        }
        boolean realSol = finalVerification != null && finalVerification.ok() && finalVerification.parsed() &&
                "codex-oauth".equals(finalVerification.provider()) &&
                finalVerification.model().matches("(?i)gpt-6\\.2-sol(?:@[a-z]+)?");
        return new RuleBreakerRunView(root.path("runId").asText(), status, finished,
                root.path("task").path("mode").asText(), root.path("startedAt").asText(),
                problem(root), verified.isBoolean() ? verified.asBoolean() && realSol : verified.asText("not_run"),
                finalVerification,
                answer, List.copyOf(steps));
    }

    private static String problem(JsonNode root) {
        String error = root.path("error").asText();
        String category = root.path("failureCategory").asText();
        if (RUN_ERRORS.contains(error)) {
            return error;
        }
        if (error.startsWith("final_verify_critical:")) return "final_verify_critical";
        return FAILURES.contains(category) ? category : (error.isBlank() ? "" : "engine_error");
    }

    private static Iteration iteration(JsonNode entry) {
        var branches = new ArrayList<Branch>();
        for (String role : ROLES) {
            var result = branch(role, entry.path(role));
            if (result != null) branches.add(result);
        }
        var verdict = entry.path("verdict");
        var evidence = new ArrayList<Check>();
        for (var item : verdict.path("evidence")) {
            var exit = item.path("exitCode");
            var paths = new ArrayList<String>();
            if ("static".equals(item.path("kind").asText()) && item.path("appliedPaths").isArray()) {
                for (var applied : item.path("appliedPaths")) {
                    String path = applied.asText();
                    if (paths.size() >= 50) break;
                    if (applied.isTextual() && safePath(path)) paths.add(path);
                }
            }
            evidence.add(new Check(item.path("kind").asText(), item.path("ok").asBoolean(),
                    exit.isIntegralNumber() ? exit.asInt() : null, List.copyOf(paths)));
        }
        var score = verdict.path("score");
        return new Iteration(entry.path("n").asInt(), branches, verdict.path("decision").asText(),
                score.isNumber() ? score.asDouble() : null, evidence);
    }

    private static Branch branch(String role, JsonNode node) {
        var llm = node.path("llm");
        if (!llm.isObject()) return null;
        String provider = llm.path("provider").asText();
        if (provider.startsWith("ollama-local-negative")) provider = "ollama-local-negative";
        String error = llm.path("error").asText();
        String parseError = node.path("parseError").asText();
        var resource = RESOURCE_FAILURE.matcher(error);
        String reason = "";
        if (error.contains("no_retry") || error.contains("auth_or_rate")) reason = "provider_no_replay";
        else if (error.contains("codex_not_chatgpt_login")) reason = "provider_auth_denied";
        else if (resource.find() && RESOURCE_REASONS.contains(resource.group(1))) reason = resource.group(1);
        else if (llm.path("ok").asBoolean() && !parseError.isBlank()) reason = "json_format_error";
        var parsed = node.path("parsed");
        boolean valid = parseError.isBlank() && ("final".equals(role) ? validFinalRisks(parsed.path("risks")) : parsed.isObject());
        return new Branch(role, SafeRedactor.redact(provider), SafeRedactor.redact(llm.path("model").asText()),
                llm.path("ok").asBoolean(), valid,
                llm.path("latencyMs").asLong(), reason);
    }

    private static boolean validFinalRisks(JsonNode risks) {
        if (!risks.isArray()) return false;
        for (var risk : risks) {
            var evidence = risk.path("evidence");
            var repro = risk.path("repro");
            if (!risk.path("id").isTextual() || risk.path("id").asText().isBlank() ||
                    !risk.path("claim").isTextual() || risk.path("claim").asText().isBlank() ||
                    !Set.of("low", "med", "high", "critical").contains(risk.path("severity").asText()) ||
                    !(evidence.isTextual() || evidence.isNull() || evidence.isMissingNode()) ||
                    !(repro.isTextual() || repro.isNull() || repro.isMissingNode())) return false;
        }
        return true;
    }

    private static boolean safePath(String path) {
        if (path.isBlank() || path.length() > 240 || path.contains(":") || path.contains("\\") ||
                path.chars().anyMatch(Character::isISOControl) || !SafeRedactor.redact(path).equals(path)) return false;
        for (String part : path.split("/", -1)) {
            String name = part.toLowerCase(java.util.Locale.ROOT);
            if (name.isBlank() || name.equals(".") || name.equals("..") || name.startsWith(".env") ||
                    name.equals("auth.json") || name.equals(".secrets") || name.endsWith(".pem") ||
                    name.endsWith(".key")) return false;
        }
        return true;
    }

    record Branch(String role, String provider, String model, boolean ok, boolean parsed, long elapsedMs, String reason) {}
    record Check(String kind, boolean ok, Integer exitCode, List<String> appliedPaths) {}
    record Iteration(int number, List<Branch> branches, String decision, Double score, List<Check> evidence) {}
}
