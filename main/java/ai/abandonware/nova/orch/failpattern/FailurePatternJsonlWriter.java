package ai.abandonware.nova.orch.failpattern;

import ai.abandonware.nova.config.NovaFailurePatternProperties;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.BufferedWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Append failure-pattern events as JSONL.
 *
 * <p>Designed to be safe:
 * <ul>
 *     <li>best-effort (exceptions swallowed)</li>
 *     <li>stores hash-only message diagnostics</li>
 * </ul>
 */
public final class FailurePatternJsonlWriter {

    private static final Path DEFAULT_PATTERN_PATH = Path.of("logs", "failure-pattern.jsonl");
    private static final Path DEFAULT_DOT_FEED_PATH = Path.of("data", "agent-handoff", "API_FAIL_FOR_DOT.jsonl");

    private final ObjectMapper om;
    private final Path path;
    private final Path dotFeedPath;
    private final boolean enabled;
    private final Object dotFeedLock = new Object();

    public FailurePatternJsonlWriter(ObjectMapper om, NovaFailurePatternProperties props) {
        this(om, props, resolveDefaultDotFeedPath(Path.of(props.getJsonl().getPath())));
    }

    public FailurePatternJsonlWriter(ObjectMapper om, NovaFailurePatternProperties props, Path dotFeedPath) {
        this.om = om;
        this.path = Path.of(props.getJsonl().getPath());
        this.dotFeedPath = dotFeedPath == null ? resolveDefaultDotFeedPath(this.path) : dotFeedPath;
        this.enabled = props.getJsonl().isWriteEnabled();
    }

    private static Path resolveDefaultDotFeedPath(Path patternPath) {
        String envOverride = System.getProperty("dot.api.fail.feed",
                System.getenv().getOrDefault("DOT_API_FAIL_FEED", ""));
        if (envOverride != null && !envOverride.isBlank()) {
            return Path.of(envOverride.trim());
        }
        if (patternPath != null && !patternPath.normalize().endsWith(DEFAULT_PATTERN_PATH.normalize())) {
            Path parent = patternPath.getParent();
            return parent != null ? parent.resolve("API_FAIL_FOR_DOT.jsonl") : Path.of("API_FAIL_FOR_DOT.jsonl");
        }
        return DEFAULT_DOT_FEED_PATH;
    }

    public void write(FailurePatternEvent evt) {
        if (!enabled || evt == null) {
            return;
        }
        try {
            Path parent = path.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }

            FailurePatternEvent safeEvt = new FailurePatternEvent(
                    evt.tsEpochMillis(),
                    evt.kind(),
                    evt.source(),
                    evt.key(),
                    evt.cooldownMs(),
                    evt.cooldownPolicy(),
                    evt.logger(),
                    evt.level(),
                    messageDiagnostic(evt.message())
            );

            String line = om.writeValueAsString(safeEvt);

            try (BufferedWriter w = Files.newBufferedWriter(
                    path,
                    StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE,
                    StandardOpenOption.WRITE,
                    StandardOpenOption.APPEND)) {
                w.write(line);
                w.newLine();
            }
        } catch (Exception ignored) {
            FailurePatternTrace.traceSkipped("failurePatternJsonl.write", ignored);
        }
    }

    Path path() {
        return path;
    }

    public Path dotFeedPath() {
        return dotFeedPath;
    }

    /**
     * Appends a redacted structured failure or ACK receipt to {@code API_FAIL_FOR_DOT.jsonl}.
     * Local staging sets {@code deliveryState="STAGED_LOCAL_OUTBOX"} and {@code dotReceiptStatus="UNCONFIRMED"}.
     */
    public boolean appendApiFailDotFeed(Map<String, Object> rawRecord) {
        if (!enabled || rawRecord == null || rawRecord.isEmpty()) {
            return false;
        }
        try {
            Map<String, Object> safe = new LinkedHashMap<>();
            for (Map.Entry<String, Object> e : rawRecord.entrySet()) {
                String k = e.getKey();
                if (k == null || k.isBlank()) {
                    continue;
                }
                Object v = e.getValue();
                if (v instanceof Number || v instanceof Boolean) {
                    safe.put(k, v);
                } else if (v instanceof String s) {
                    String sanitized = SafeRedactor.safeMessage(s, 160);
                    safe.put(k, sanitized == null ? "" : sanitized.replace('\n', ' ').replace('\r', ' ').trim());
                }
            }
            safe.putIfAbsent("deliveryState", "STAGED_LOCAL_OUTBOX");
            safe.putIfAbsent("dotReceiptStatus", "UNCONFIRMED");

            Path parent = dotFeedPath.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            String line = om.writeValueAsString(safe);
            synchronized (dotFeedLock) {
                try (BufferedWriter w = Files.newBufferedWriter(
                        dotFeedPath,
                        StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE,
                        StandardOpenOption.WRITE,
                        StandardOpenOption.APPEND)) {
                    w.write(line);
                    w.newLine();
                }
            }
            return true;
        } catch (Exception ignored) {
            FailurePatternTrace.traceSkipped("failurePatternJsonl.appendApiFailDotFeed", ignored);
            return false;
        }
    }

    private static String messageDiagnostic(String s) {
        if (s == null) {
            return null;
        }
        String safePreview = SafeRedactor.safeMessage(s, 128);
        boolean redacted = safePreview != null && !safePreview.equals(s.replace('\n', ' ').replace('\r', ' ').trim());
        String hash = SafeRedactor.hash12(s);
        return "present=true len=" + s.length()
                + " hash12=" + (hash == null ? "" : hash)
                + " redacted=" + redacted;
    }
}
