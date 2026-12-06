package com.example.lms.rulebreaker;

import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

record RuleBreakerRunView(String runId, String status, boolean finished, String mode, String startedAt,
                          String problem, Object solVerified, Branch finalVerification, String answer,
                          String modelTier, String positiveSummary, String negativeSummary,
                          String counterexampleSummary, String reverseSummary, List<Iteration> iterations) {
    private static final List<String> ROLES = List.of("positive", "neutral", "negative");
    private static final List<String> COUNTEREXAMPLE_KEYS = List.of("counterexample", "counterexamples",
            "counterexampleOut", "counterexamplesOut", "counterexampleOutput");
    private static final List<String> REVERSE_KEYS = List.of("reverse", "reverseOut", "reverseOutput");
    private static final Set<String> AXIS_NAMES = Set.of("positive", "negative", "counterexample", "reverse",
            "causal", "alternative", "cross_verify", "synthesis");
    private static final Set<String> MODEL_TIERS = Set.of("local", "mid", "high");
    private static final Set<String> RUN_ERRORS = Set.of("queue_full", "queue_wait_timeout", "interrupted",
            "final_verify_unavailable", "final_verify_sol_not_performed", "local_provider_required", "run_cancelled",
            "cancel_cleanup_unverified", "cancel_interrupted_cleanup_unverified", "approved_patch_out_of_scope",
            "approved_baseline_unverified", "approved_checker_cleanup_unverified", "model_timeout", "model_error",
            "test_timeout", "repeated_failure_after_correction", "nested_wait_deadlock", "mandatory_safety_limit");
    private static final Set<String> FAILURES = Set.of("model_refusal", "rb_policy_block", "local_gatekeeper_denied",
            "missing_env_key", "provider_auth_denied", "provider_rate_limited", "json_format_error",
            "os_permission_error", "gpu_resource_block", "test_failure", "budget_exceeded");
    private static final Pattern RESOURCE_FAILURE = Pattern.compile("gpu_resource_block:([a-z0-9_]+)");
    private static final Set<String> RESOURCE_REASONS = Set.of("gpu_probe_unavailable", "windows_commit_headroom",
            "physical_ram_headroom", "vram_headroom", "vram_with_competing_11434", "model_weight_unavailable",
            "model_residency_probe_unavailable", "competing_11434_probe_unavailable", "invalid_vram_budget",
            "invalid_context", "invalid_weight_estimate", "gguf_size_unavailable");
    private static final int MAX_AXIS_ITEMS = 8;
    private static final int MAX_SUMMARY_ITEMS = 3;
    private static final int MAX_SUMMARY_LINE = 145;

    static RuleBreakerRunView from(JsonNode root) {
        var steps = new ArrayList<Iteration>();
        var entries = new ArrayList<JsonNode>();
        String answer = "";
        for (var entry : root.path("iterations")) {
            entries.add(entry);
            steps.add(iteration(entry));
            String plan = entry.path("neutral").path("parsed").path("plan").asText();
            if (!plan.isBlank()) {
                answer = SafeRedactor.redact(plan.substring(0, Math.min(8_000, plan.length())));
            }
        }
        if (answer.isBlank() && root.path("answer").isTextual() && !root.path("answer").textValue().isBlank()) {
            String topAnswer = root.path("answer").textValue();
            answer = SafeRedactor.redact(topAnswer.substring(0, Math.min(8_000, topAnswer.length())));
        }
        var verified = root.path("solVerified");
        var rawFinal = root.path("finalVerify");
        var finalVerification = branch("final", rawFinal);
        String status = root.path("status").asText("error");
        boolean finished = root.path("finishedAt").isTextual() && !root.path("finishedAt").textValue().isBlank();
        // The engine can provisionally set accepted while its independent SOL check is in progress.
        if (!finished && "accepted".equals(status)) {
            status = "verifying";
        }
        var rawFinalLlm = rawFinal.path("llm");
        boolean realSol = finished && finalVerification != null && finalVerification.parsed()
                && rawFinalLlm.path("ok").isBoolean() && rawFinalLlm.path("ok").booleanValue()
                && rawFinalLlm.path("provider").isTextual() && "codex-oauth".equals(rawFinalLlm.path("provider").textValue())
                && rawFinalLlm.path("model").isTextual()
                && rawFinalLlm.path("model").textValue().matches("(?i)gpt-6\\.2-sol(?:@[a-z0-9._-]+)?");
        Object solVerdict = verified.isBoolean()
                ? (verified.booleanValue() && realSol)
                : (verified.isTextual() && "local_fallback_only".equals(verified.textValue()) ? "local_fallback_only" : "not_run");
        return new RuleBreakerRunView(root.path("runId").asText(), status, finished,
                root.path("task").path("mode").asText(), root.path("startedAt").asText(),
                problem(root), solVerdict,
                finalVerification, answer, modelTier(root, entries),
                summaryField(root, "positiveSummary", positiveSummary(entries)),
                summaryField(root, "negativeSummary", negativeSummary(entries)),
                summaryField(root, "counterexampleSummary", counterexampleSummary(entries)),
                summaryField(root, "reverseSummary", reverseSummary(entries)), List.copyOf(steps));
    }

    private static String problem(JsonNode root) {
        String error = root.path("error").asText();
        String category = root.path("failureCategory").asText();
        if (FAILURES.contains(category)) {
            return category;
        }
        String receiptReason = firstNonBlank(root, "reason", "failureReason");
        String normalized = canonicalRunReason(receiptReason);
        if (normalized.isBlank()) normalized = canonicalRunReason(error);
        if (!normalized.isBlank()) return normalized;
        if (error.startsWith("final_verify_critical:")) return "final_verify_critical";
        return error.isBlank() ? "" : "engine_error";
    }

    private static String canonicalRunReason(String value) {
        if (value == null || value.isBlank()) return "";
        String reason = value.trim().toLowerCase(Locale.ROOT);
        if (reason.startsWith("final_verify_critical:")) return "final_verify_critical";
        for (String code : RUN_ERRORS) {
            if (reason.equals(code) || reason.startsWith(code + ":")) return code;
        }
        if (reason.equals("provider_auth") || reason.equals("provider_auth_denied") || reason.contains("http 401")
                || reason.contains("http 403") || reason.contains("codex_not_chatgpt_login")) return "provider_auth_denied";
        if (reason.equals("provider_rate_limit") || reason.equals("provider_rate_limited") || reason.contains("http 429")
                || reason.contains("rate_limited")) return "provider_rate_limited";
        if (reason.startsWith("run_budget_exceeded")) return "budget_exceeded";
        if (reason.contains("timeout") || reason.contains("timed out") || reason.contains("aborted")) return "model_timeout";
        return "";
    }

    private static String firstNonBlank(JsonNode root, String first, String second) {
        String value = root.path(first).asText();
        return value.isBlank() ? root.path(second).asText() : value;
    }

    private static Iteration iteration(JsonNode entry) {
        var branches = new ArrayList<Branch>();
        for (String role : ROLES) {
            var result = branch(role, entry.path(role));
            if (result != null) branches.add(result);
        }
        JsonNode counterexampleNode = firstNode(entry, COUNTEREXAMPLE_KEYS);
        var counterexampleBranch = branch("counterexample", counterexampleNode);
        if (counterexampleBranch != null) branches.add(counterexampleBranch);
        JsonNode reverseNode = firstNode(entry, REVERSE_KEYS);
        var reverseBranch = branch("reverse", reverseNode);
        if (reverseBranch != null) branches.add(reverseBranch);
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
                score.isNumber() ? score.asDouble() : null, evidence, axes(entry), tier(entry.path("modelTier")),
                counterexamples(counterexampleNode), reverse(reverseNode));
    }

    private static JsonNode firstNode(JsonNode entry, List<String> keys) {
        if (entry == null || !entry.isObject()) return null;
        for (String key : keys) {
            JsonNode node = entry.get(key);
            if (node != null && !node.isNull() && !node.isMissingNode()) return node;
        }
        return null;
    }

    private static List<String> axes(JsonNode entry) {
        var axes = new ArrayList<String>();
        for (var item : entry.path("axes")) {
            if (!item.isTextual() || axes.size() >= MAX_AXIS_ITEMS) continue;
            String axis = item.asText();
            if (AXIS_NAMES.contains(axis) && !axes.contains(axis)) axes.add(axis);
        }
        return List.copyOf(axes);
    }

    private static String tier(JsonNode node) {
        return node != null && node.isTextual() && MODEL_TIERS.contains(node.asText()) ? node.asText() : null;
    }

    private static String modelTier(JsonNode root, List<JsonNode> entries) {
        String explicit = tier(root.path("modelTier"));
        if (explicit != null) return explicit;
        for (int i = entries.size() - 1; i >= 0; i--) {
            String tier = tier(entries.get(i).path("modelTier"));
            if (tier != null) return tier;
        }
        return null;
    }

    private static List<Counterexample> counterexamples(JsonNode node) {
        var out = new ArrayList<Counterexample>();
        collectCounterexamples(node, out, blockingIds(node), 0);
        return List.copyOf(out);
    }

    private static Set<String> blockingIds(JsonNode node) {
        var blocking = new LinkedHashSet<String>();
        collectBlocking(node, blocking, 0);
        return blocking;
    }

    private static void collectBlocking(JsonNode node, Set<String> blocking, int depth) {
        if (node == null || depth > 2 || !node.isObject()) return;
        JsonNode parsed = node.path("parsed");
        if (parsed.isObject()) {
            collectBlocking(parsed, blocking, depth + 1);
            return;
        }
        for (var id : node.path("blocking")) {
            if (id.isTextual() && !id.asText().isBlank() && blocking.size() < 50) blocking.add(id.asText());
        }
    }

    private static void collectCounterexamples(JsonNode node, List<Counterexample> out, Set<String> blocking, int depth) {
        if (node == null || depth > 3 || out.size() >= MAX_AXIS_ITEMS) return;
        if (node.isArray()) {
            for (var item : node) {
                if (validRisk(item)) out.add(counterexample(item, blocking));
                else collectCounterexamples(item, out, blocking, depth + 1);
                if (out.size() >= MAX_AXIS_ITEMS) return;
            }
            return;
        }
        if (!node.isObject()) return;
        JsonNode parsed = node.path("parsed");
        if (parsed.isObject()) {
            collectCounterexamples(parsed, out, blocking, depth + 1);
            return;
        }
        if (validRisk(node)) {
            out.add(counterexample(node, blocking));
            return;
        }
        for (String field : List.of("risks", "counterexamples")) {
            JsonNode values = node.path(field);
            if (values.isArray()) collectCounterexamples(values, out, blocking, depth + 1);
        }
    }

    private static boolean validCounterexampleOutput(JsonNode node) {
        if (node == null) return false;
        if (node.isArray()) {
            for (var item : node) if (!validRisk(item)) return false;
            return true;
        }
        if (!node.isObject()) return false;
        if (validRisk(node)) return true;
        for (String field : List.of("risks", "counterexamples")) {
            JsonNode values = node.path(field);
            if (values.isArray()) return validCounterexampleOutput(values);
        }
        return false;
    }

    private static boolean validRisk(JsonNode node) {
        if (node == null || !node.isObject()) return false;
        String claim = node.path("claim").asText();
        if (claim.isBlank() && !node.path("condition").asText().isBlank() && !node.path("consequence").asText().isBlank()) {
            claim = node.path("condition").asText() + " " + node.path("consequence").asText();
        }
        return node.path("id").isTextual() && !node.path("id").asText().isBlank() && !claim.isBlank()
                && Set.of("low", "med", "high", "critical").contains(node.path("severity").asText())
                && optionalText(node, "evidence") && optionalText(node, "repro") && optionalText(node, "fix");
    }

    private static boolean optionalText(JsonNode node, String field) {
        JsonNode value = node.path(field);
        return value.isMissingNode() || value.isNull() || value.isTextual();
    }

    private static Counterexample counterexample(JsonNode node, Set<String> blocking) {
        String claim = bounded(node.path("claim").asText(), 500);
        if (claim.isBlank()) {
            claim = bounded((node.path("condition").asText() + " " + node.path("consequence").asText()).trim(), 500);
        }
        String id = bounded(node.path("id").asText(), 96);
        return new Counterexample(id, claim, bounded(node.path("severity").asText(), 24),
                bounded(node.path("repro").asText(""), 500), bounded(node.path("fix").asText(""), 300),
                blocking.contains(id), node.path("evidence").isTextual() && !node.path("evidence").asText().isBlank());
    }

    private static ReverseAnalysis reverse(JsonNode node) {
        if (node == null) return null;
        if (node.isObject() && node.has("parsed") && !node.path("parseError").asText().isBlank()) return null;
        JsonNode parsed = node.isObject() && node.path("parsed").isObject() ? node.path("parsed") : node;
        if (!validReverseOutput(parsed)) return null;
        var causal = new ArrayList<CausalLink>();
        for (var link : parsed.path("causalChain")) {
            if (causal.size() >= MAX_AXIS_ITEMS) break;
            causal.add(new CausalLink(bounded(link.path("cause").asText(), 500), bounded(link.path("effect").asText(), 500),
                    bounded(link.path("evidence").asText(""), 240)));
        }
        var frame = parsed.path("problemReframe");
        return new ReverseAnalysis(stringList(parsed.path("invertedAssumptions")), stringList(parsed.path("sequenceInversion")),
                List.copyOf(causal), new ProblemReframe(bounded(frame.path("original").asText(), 500),
                bounded(frame.path("reframed").asText(), 500)), stringList(parsed.path("alternativePaths")));
    }

    private static boolean validReverseOutput(JsonNode node) {
        if (node == null || !node.isObject()) return false;
        if (!validStringArray(node.path("invertedAssumptions")) || !validStringArray(node.path("sequenceInversion"))
                || !validStringArray(node.path("alternativePaths")) || !node.path("causalChain").isArray()) return false;
        for (var link : node.path("causalChain")) {
            if (!link.isObject() || link.path("cause").asText().isBlank() || link.path("effect").asText().isBlank()
                    || !optionalText(link, "evidence")) return false;
        }
        var frame = node.path("problemReframe");
        return frame.isObject() && frame.path("original").isTextual() && !frame.path("original").asText().isBlank()
                && frame.path("reframed").isTextual() && !frame.path("reframed").asText().isBlank();
    }

    private static boolean validStringArray(JsonNode node) {
        if (!node.isArray()) return false;
        for (var item : node) if (!item.isTextual() || item.asText().isBlank()) return false;
        return true;
    }

    private static List<String> stringList(JsonNode node) {
        var out = new ArrayList<String>();
        for (var item : node) {
            if (out.size() >= MAX_AXIS_ITEMS) break;
            out.add(bounded(item.asText(), 500));
        }
        return List.copyOf(out);
    }

    private static Branch branch(String role, JsonNode node) {
        if (node == null) return null;
        var llm = node.path("llm");
        if (!llm.isObject()) return null;
        String provider = llm.path("provider").asText();
        if (provider.startsWith("ollama-local-negative")) provider = "ollama-local-negative";
        String error = llm.path("error").asText();
        String parseError = node.path("parseError").asText();
        String reason = upstreamReason(error);
        if (reason.isBlank() && llm.path("ok").asBoolean() && !parseError.isBlank()) reason = "json_format_error";
        var parsed = node.path("parsed");
        boolean valid = parseError.isBlank() && validParsed(role, parsed);
        return new Branch(role, bounded(provider, 120), bounded(llm.path("model").asText(), 160),
                llm.path("ok").asBoolean(), valid, llm.path("latencyMs").asLong(), reason);
    }

    private static boolean validParsed(String role, JsonNode parsed) {
        return switch (role) {
            case "final" -> validFinalRisks(parsed.path("risks"));
            case "counterexample" -> validCounterexampleOutput(parsed);
            case "reverse" -> validReverseOutput(parsed);
            default -> parsed.isObject();
        };
    }

    private static String upstreamReason(String error) {
        if (error == null || error.isBlank()) return "";
        String lower = error.toLowerCase(Locale.ROOT);
        var resource = RESOURCE_FAILURE.matcher(error);
        if (resource.find() && RESOURCE_REASONS.contains(resource.group(1))) return resource.group(1);
        if (lower.contains("http 429") || lower.contains("rate_limited") || lower.contains("rate limit")) {
            return "provider_rate_limited";
        }
        if (lower.contains("http 401") || lower.contains("http 403") || lower.contains("codex_not_chatgpt_login")) {
            return "provider_auth_denied";
        }
        if (lower.contains("no_retry") || lower.contains("auth_or_rate")) return "provider_no_replay";
        if (lower.contains("timeout") || lower.contains("timed out") || lower.contains("deadline") || lower.contains("aborted")) {
            return "model_timeout";
        }
        return "";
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

    private static String positiveSummary(List<JsonNode> entries) {
        for (int i = entries.size() - 1; i >= 0; i--) {
            var values = new ArrayList<String>();
            for (var candidate : entries.get(i).path("positive").path("parsed").path("candidates")) {
                if (candidate.path("idea").isTextual()) values.add(candidate.path("idea").asText());
            }
            String summary = summaryLines(values, MAX_SUMMARY_ITEMS);
            if (!summary.isBlank()) return summary;
        }
        return "";
    }

    private static String negativeSummary(List<JsonNode> entries) {
        for (int i = entries.size() - 1; i >= 0; i--) {
            var parsed = entries.get(i).path("negative").path("parsed");
            var values = new ArrayList<String>();
            for (var risk : parsed.path("risks")) if (risk.path("claim").isTextual()) values.add(risk.path("claim").asText());
            for (var id : parsed.path("blocking")) if (id.isTextual()) values.add(id.asText());
            String summary = summaryLines(values, MAX_SUMMARY_ITEMS);
            if (!summary.isBlank()) return summary;
        }
        return "";
    }

    private static String counterexampleSummary(List<JsonNode> entries) {
        List<Counterexample> risks = List.of();
        for (int i = entries.size() - 1; i >= 0; i--) {
            risks = counterexamples(firstNode(entries.get(i), COUNTEREXAMPLE_KEYS));
            if (!risks.isEmpty()) break;
        }
        if (risks.isEmpty()) {
            var fallback = new ArrayList<Counterexample>();
            for (int i = entries.size() - 1; i >= 0 && fallback.isEmpty(); i--) {
                for (var risk : entries.get(i).path("negative").path("parsed").path("risks")) {
                    if (validRisk(risk)) {
                        var projected = counterexample(risk, Set.of());
                        if (!projected.repro().isBlank() || projected.evidenceBacked()) fallback.add(projected);
                    }
                }
            }
            risks = fallback;
        }
        var values = new ArrayList<String>();
        for (var risk : risks) {
            if (!risk.repro().isBlank()) values.add(risk.claim() + "; repro: " + risk.repro());
            else if (risk.evidenceBacked()) values.add(risk.claim() + "; evidence-backed");
            else values.add(risk.claim());
        }
        return summaryLines(values, MAX_SUMMARY_ITEMS);
    }

    private static String reverseSummary(List<JsonNode> entries) {
        for (int i = entries.size() - 1; i >= 0; i--) {
            var reverse = reverse(firstNode(entries.get(i), REVERSE_KEYS));
            if (reverse == null) continue;
            var values = new ArrayList<String>();
            values.addAll(reverse.invertedAssumptions());
            values.addAll(reverse.sequenceInversion());
            for (var link : reverse.causalChain()) values.add(link.cause() + " -> " + link.effect());
            values.add("reframed: " + reverse.problemReframe().reframed());
            values.addAll(reverse.alternativePaths());
            String summary = summaryLines(values, 4);
            if (!summary.isBlank()) return summary;
        }
        return "";
    }

    private static String summaryLines(List<String> values, int maxItems) {
        var lines = new ArrayList<String>();
        for (String value : values) {
            String text = bounded(value, MAX_SUMMARY_LINE);
            if (!text.isBlank()) lines.add("- " + text);
            if (lines.size() >= maxItems) break;
        }
        return String.join("\n", lines);
    }

    private static String summaryField(JsonNode root, String field, String fallback) {
        JsonNode value = root.get(field);
        if (value != null && value.isTextual() && !value.asText().isBlank()) return boundedSummary(value.asText());
        return fallback == null ? "" : fallback;
    }

    private static String boundedSummary(String value) {
        String redacted = SafeRedactor.redact(value);
        var lines = new ArrayList<String>();
        for (String line : redacted.split("\\R")) {
            String text = bounded(line, 180);
            if (!text.isBlank()) lines.add(text);
            if (lines.size() >= 12) break;
        }
        return cap(String.join("\n", lines), 1_200);
    }

    private static String bounded(String raw, int maxCodePoints) {
        if (raw == null) return "";
        String clean = SafeRedactor.redact(raw).replaceAll("[\\p{Cntrl}]+", " ")
                .replaceAll("\\s+", " ").trim();
        return cap(clean, maxCodePoints);
    }

    private static String cap(String value, int maxCodePoints) {
        if (value.codePointCount(0, value.length()) <= maxCodePoints) return value;
        return value.substring(0, value.offsetByCodePoints(0, maxCodePoints));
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
    record Counterexample(String id, String claim, String severity, String repro, String fix, boolean blocking,
                          boolean evidenceBacked) {}
    record CausalLink(String cause, String effect, String evidence) {}
    record ProblemReframe(String original, String reframed) {}
    record ReverseAnalysis(List<String> invertedAssumptions, List<String> sequenceInversion, List<CausalLink> causalChain,
                           ProblemReframe problemReframe, List<String> alternativePaths) {}
    record Iteration(int number, List<Branch> branches, String decision, Double score, List<Check> evidence,
                     List<String> axes, String modelTier, List<Counterexample> counterexamples, ReverseAnalysis reverse) {}
}
