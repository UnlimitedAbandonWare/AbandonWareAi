package com.example.lms.g2.agent.cli;

import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/** Discards raw process output after matching; exception messages are fixed safe identifiers. */
public final class G2FailureClassifier {
    private static final List<Rule> RULES = List.of(
            // Frozen d11 real-string catalog, plus the existing adapter compatibility cases.
            rule(BackendFailure.Kind.USAGE_LIMIT, "groq_tpm_exhausted|rate_limit_cooldown|tpm_exhausted|usage.?limit|rate.?limit|quota|\\b429\\b|too.?many.?requests?|exceeded.*(quota|limit|rate)|insufficient_quota|credits?.*(exhaust|balance|zero)"),
            rule(BackendFailure.Kind.AUTH, "not logged into Antigravity|auto-denied.*allow-rule.*permissions\\.allow|error getting token source|not.?(logged|signed).?in|unauthoriz|\\b40[13]\\b|forbidden|expired.*(token|session|credential)|token.*expired|refresh.*(fail|denied)|access.?denied|permission.*denied|login.?(required|expired)|authentication (failed|expired|required)"),
            rule(BackendFailure.Kind.TIMEOUT, "TIMEOUT(_DONE)?_STOP_UNCONFIRMED|interruptionReason.*timeout|fallback=generation_timeout|timed?.?out|timeout|deadline.?exceeded|gateway.?timeout|\\b504\\b"),
            rule(BackendFailure.Kind.SHUTDOWN, "\"status\":\\s*\"interrupted\"|STOP_UNCONFIRMED|shutdown|shutting.?down|terminated|killed|SIGKILL|SIGTERM|no thread with id|retired|discontinued|model.{0,40}(not found|unavailable)|service unavailable|\\b50[023]\\b"),
            rule(BackendFailure.Kind.UNAVAILABLE, "fetch failed|connection.?refus|ECONNREFUSED|database has been closed \\[\\d+-\\d+\\]|MVStoreException|service.?unavailable|\\b50[0-3]\\b|bad.?gateway|overloaded|network.?err|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|socket.?hang|DNS|TLS.*(fail|error)|certificate|not found|no such file|cannot (spawn|start)|unavailable"),
            rule(BackendFailure.Kind.OTHER, "codex_core::tools::router: error=|post-edit-lint.*UnicodeDecodeError|apply_patch verification failed|exec_command failed: CreateProcess|collab spawn failed: no thread with id|os error 206|invalid model selection|has no .* effort|Failed to resolve GeminiDir|Unable to start git event watcher|NativeCommandError|python.exe : Traceback|child\\.ps1:\\d+ char:\\d+|bad_request|fallback=generation_unconfirmed|BINDING_REQUIRED|BINDING_MISMATCH|HTTP_DENIED|model.?not.?found|does.?not.?exist|discontinu|deprecat|sunset|Traceback \\(most recent call last\\)|panic|fatal|Exception"));

    private G2FailureClassifier() { }

    /** Only caller-verified error events and stderr are diagnostics; successful answer text is excluded. */
    public static BackendFailure classify(Integer exitCode, String structuredErrors, String stderr) {
        if (exitCode != null && exitCode == 0)
            return new BackendFailure(BackendFailure.Kind.BAD_OUTPUT, "g2_backend_bad_output", 0);
        String text = bounded(structuredErrors) + "\n" + bounded(stderr);
        BackendFailure.Kind kind = exitCode != null && (exitCode == 124 || exitCode == 137)
                ? BackendFailure.Kind.TIMEOUT : null;
        if (kind == null && exitCode != null) {
            if (exitCode == 429) kind = BackendFailure.Kind.USAGE_LIMIT;
            else if (exitCode == 401 || exitCode == 403) kind = BackendFailure.Kind.AUTH;
        }
        if (kind == null) for (Rule rule : RULES) if (rule.pattern.matcher(text).find()) {
            kind = rule.kind;
            break;
        }
        if (kind == null) kind = exitCode != null && exitCode == 0
                ? BackendFailure.Kind.BAD_OUTPUT : BackendFailure.Kind.OTHER;
        return new BackendFailure(kind, "g2_backend_" + kind.name().toLowerCase(Locale.ROOT), exitCode);
    }

    /** Extracts only explicit structured error events, never assistant/message payloads. */
    static String structuredErrors(String stdout) {
        StringBuilder errors = new StringBuilder();
        var json = new com.fasterxml.jackson.databind.ObjectMapper();
        for (String line : bounded(stdout).split("\\R")) {
            if (!line.stripLeading().startsWith("{")) continue;
            try {
                var event = json.readTree(line);
                String type = event.path("type").asText();
                if ("error".equals(type) || "turn.failed".equals(type)) errors.append(event).append('\n');
            } catch (com.fasterxml.jackson.core.JsonProcessingException ignored) { /* not a structured error event. */ }
        }
        return errors.toString();
    }

    private static String bounded(String value) {
        return value == null ? "" : value.substring(0, Math.min(16_384, value.length()));
    }

    private static Rule rule(BackendFailure.Kind kind, String regex) {
        return new Rule(kind, Pattern.compile(regex, Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE));
    }

    private record Rule(BackendFailure.Kind kind, Pattern pattern) { }
}
