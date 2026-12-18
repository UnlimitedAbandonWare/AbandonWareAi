package ai.abandonware.nova.orch.llm;

import com.example.lms.service.chat.ChatRunExecutionContext;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.UUID;

/** Opt-in for isolated experiments. The generation row is irreversible, even on lost acknowledgements. */
final class ExperimentSendBudget {
    private static final String PREFIX = "awx.experiment.";
    private static final ObjectMapper JSON = new ObjectMapper();
    private final Path usage;
    private final String run;
    private final int limit;
    private final String request, role;
    private final String call = UUID.randomUUID().toString();

    private final java.util.function.BooleanSupplier cancelled;
    record Settings(String run, String usage, String limit) {}
    static Settings settings() {
        var run = System.getProperty(PREFIX + "run");
        var usage = System.getProperty(PREFIX + "usage");
        var limit = System.getProperty(PREFIX + "limit");
        return run == null && usage == null && limit == null ? null : new Settings(run, usage, limit);
    }

    ExperimentSendBudget(Settings config, String requestHash, String purpose) {
        run = config.run();
        usage = Path.of(config.usage());
        limit = Integer.parseInt(config.limit());
        if (!usage.isAbsolute() || !run.matches("[A-Za-z0-9._-]{1,128}") || limit <= 0)
            throw new IllegalStateException("experiment_budget_configuration");
        var context = ChatRunExecutionContext.current();
        var deadline = ChatRunExecutionContext.requestDeadline();
        var budget = com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        cancelled = () -> Thread.currentThread().isInterrupted()
                || (context != null && context.isCancellationRequested())
                || (deadline != null && (deadline.cancelled() || deadline.expired()))
                || (budget != null && (budget.cancelled() || budget.remainingMillis() <= 0));
        request = context != null ? context.redactedRunIdentity() : requestHash == null ? "unknown" : requestHash;
        role = StackWalker.getInstance().walk(frames -> frames.map(f -> switch (f.getClassName()
                .substring(f.getClassName().lastIndexOf('.') + 1)) {
            case "QueryDisambiguationService" -> "disambiguation";
            case "KeywordSelectionService" -> "keyword";
            case "QueryTransformer" -> "transform";
            case "FactVerifier", "ClaimVerifier" -> "verification";
            default -> "";
        }).filter(s -> !s.isEmpty()).findFirst().orElse(purpose));
    }

    Attempt attempt(boolean retry) { return new Attempt(retry); }

    final class Attempt {
        private final boolean retry;
        private final String id = UUID.randomUUID().toString();
        private boolean reserved, finished;
        private int status;

        Attempt(boolean retry) { this.retry = retry; }

        synchronized void dispatch() {
            if (finished || reserved || Thread.currentThread().isInterrupted())
                throw new IllegalStateException("experiment_dispatch_closed");
            append(this, "reserved");
            reserved = true;
        }

        synchronized void headers(int code) {
            status = code;
            append(this, "response");
        }

        synchronized void finish(boolean complete, boolean failed) {
            if (finished) return;
            finished = true;
            if (reserved) append(this, complete ? "completed" : failed && status != 0 ? "error" : "uncertain");
        }
    }

    // FileLock coordinates processes. Java throws on overlapping locks in the same JVM.
    private void append(Attempt attempt, String event) {
        synchronized (ExperimentSendBudget.class) {
            try (var channel = FileChannel.open(usage, StandardOpenOption.READ, StandardOpenOption.WRITE,
                    LinkOption.NOFOLLOW_LINKS); var lock = channel.lock()) {
                boolean reserve = "reserved".equals(event);
                String blocked = reserve ? blockReason(channel) : null;
                if (reserve && blocked == null && cancelled.getAsBoolean()) blocked = "blocked_cancelled";
                var row = new LinkedHashMap<String, Object>();
                row.put("ts", Instant.now().toString());
                row.put("run", run);
                row.put("kind", reserve && blocked == null ? "generation" : "transport");
                row.put("code", blocked == null ? event : blocked);
                row.put("requestHash", request);
                row.put("role", role);
                row.put("call", call);
                row.put("attempt", attempt.id);
                row.put("retry", attempt.retry);
                if (attempt.status != 0) row.put("status", attempt.status);
                // One critical section orders dispatch against stops from other clients.
                String lines = JSON.writeValueAsString(row) + "\n";
                if (reserve && blocked == null) {
                    row.put("kind", "transport");
                    row.put("code", "dispatch");
                    lines += JSON.writeValueAsString(row) + "\n";
                }
                var data = ByteBuffer.wrap(lines.getBytes(java.nio.charset.StandardCharsets.UTF_8));
                channel.position(channel.size());
                while (data.hasRemaining()) channel.write(data);
                channel.force(true);
                if (blocked != null) throw new IllegalStateException(blocked);
            } catch (IOException failure) {
                throw new IllegalStateException("experiment_ledger_unavailable");
            }
        }
    }

    private String blockReason(FileChannel channel) throws IOException {
        long used = 0;
        // Do not close the channel via its stream while the lock is held.
        var reader = new java.io.BufferedReader(java.nio.channels.Channels.newReader(channel,
                java.nio.charset.StandardCharsets.UTF_8));
        for (String line; (line = reader.readLine()) != null;) {
            if (line.isBlank()) continue;
            var row = JSON.reader().with(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
                    .readTree(line);
            if (row == null || !row.isObject()) throw new IOException();
            if (!run.equals(row.path("run").asText())) continue;
            int status = row.path("status").asInt(row.path("code").asInt());
            if (status == 401 || status == 403 || status == 429) return "blocked_provider";
            String kind = row.path("kind").asText("");
            if (kind.isBlank() || "generation".equals(kind)) used++;
        }
        if (channel.size() > 0) {
            var last = ByteBuffer.allocate(1);
            if (channel.read(last, channel.size() - 1) != 1 || last.get(0) != '\n') throw new IOException();
        }
        return used >= limit ? "blocked_limit" : null;
    }
}
