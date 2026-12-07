package com.example.lms.api.even;

import com.example.lms.g2.agent.cli.G2DataRedactor;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectReader;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.time.Clock;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.regex.Pattern;
import org.apache.commons.codec.digest.DigestUtils;

/** Private, credential-scoped draft history. No model, signal registration, or agent dispatch. */
public final class G2VoiceDraft {
    private static final String SCHEMA = "awx.g2.voice-drafts.v1";
    private static final long RETRY_MS = Duration.ofSeconds(90).toMillis();
    private static final long FOLLOW_UP_MS = Duration.ofMinutes(10).toMillis();
    private static final int MAX_DRAFTS = 128;
    private static final int MAX_BYTES = 1024 * 1024;
    private static final Pattern WAKE = Pattern.compile("^(?:hey\\s*even|헤이\\s*이븐)[\\s,.!?。]*",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern SPOKEN_SECRET_LABEL = Pattern.compile(
            "(?i)\\b(api|access|refresh|owner|auth|client)\\s+(key|token|secret)(?=\\s*[:=])");
    private static final Pattern KOREAN_SECRET_LABEL = Pattern.compile(
            "(?i)(?:비밀번호|패스워드|(?:접속\\s*)?토큰|API\\s*키)\\s*[:=]");
    private static final Pattern CREATE = Pattern.compile(
            "^([^\\n.,!?。\"“”]{0,48}?)\\s*(?:개발\\s*)?지시서\\s*"
                    + "(?:작성\\s*해|만들어)\\s*(?:줘|주세요|주십시오)(?=$|[\\s,.!?。])");
    private static final Pattern FOLLOW_UP = Pattern.compile(
            "^(방금|이전|아까)\\s*(?:그\\s*)?지시서(?:에|를|에서)?\\s+.+?"
                    + "(추가\\s*해|덧붙여|정정\\s*해|수정\\s*해|바꿔)(?:\\s*(?:줘|주세요))?[.!?。\\s]*$",
            Pattern.DOTALL);

    public enum Operation { NEW, ADD, CORRECT }
    public record Intent(Operation operation, String target, boolean needsReview, boolean latestDraft) {}
    public record Turn(Operation operation, String text, long atMillis) {}
    public record Draft(String id, String target, boolean reviewRequired, List<Turn> turns) {
        private Turn latest() { return turns.get(turns.size() - 1); }
    }
    public record Ledger(String schemaVersion, List<Draft> drafts) {}

    public static final class Rejected extends IOException {
        private Rejected(String reason) { super(reason); }
    }

    private final ObjectMapper json;
    private final ObjectReader reader;
    private final Clock clock;
    private final String directory;

    public G2VoiceDraft(ObjectMapper json, Clock clock, String directory) {
        this.json = json;
        this.reader = json.readerFor(Ledger.class)
                .with(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        this.clock = clock;
        this.directory = directory;
    }

    public static Intent classify(String transcript) {
        String command = WAKE.matcher(transcript.strip()).replaceFirst("");
        var followUp = FOLLOW_UP.matcher(command);
        if (followUp.matches()) {
            boolean add = followUp.group(2).startsWith("추가") || followUp.group(2).equals("덧붙여");
            return new Intent(add ? Operation.ADD : Operation.CORRECT, "review", !add,
                    "방금".equals(followUp.group(1)));
        }
        var create = CREATE.matcher(command);
        if (!create.find()) return null;
        String heading = create.group(1).toLowerCase(java.util.Locale.ROOT).replaceAll("\\s+", "");
        String target = "review";
        if (heading.matches("(?:(?:코덱스|codex)(?:데스크톱|데스크탑|desktop)?)+")) target = "codex";
        if (heading.matches("(?:(?:안티그래비티|antigravity)(?:데스크톱|데스크탑|desktop)?)+")) target = "agy";
        String body = command.substring(create.end()).replaceFirst("^[\\s,.!?。]+", "");
        return new Intent(Operation.NEW, target, "review".equals(target) || body.isBlank(), false);
    }

    /** One bounded ledger per verified credential, updated atomically under an OS lock. */
    public synchronized Draft save(String credentialId, String transcript, Intent intent) throws IOException {
        String credentialCheck = SPOKEN_SECRET_LABEL.matcher(transcript).replaceAll("$1_$2");
        credentialCheck = KOREAN_SECRET_LABEL.matcher(credentialCheck).replaceAll("password:");
        if (G2DataRedactor.sensitive(transcript) || !credentialCheck.equals(SafeRedactor.redact(credentialCheck)))
            throw new Rejected("voice_draft_sensitive_text");
        if (directory == null || directory.isBlank()) throw new IOException("voice_draft_store_unavailable");
        Path root = Path.of(directory);
        if (!root.isAbsolute() || !root.equals(root.normalize()) || root.toUri().getHost() != null)
            throw new IOException("voice_draft_store_unavailable");
        G2OwnerTokenHashStore.checkPath(root);
        if (!Files.isDirectory(root, LinkOption.NOFOLLOW_LINKS) || !G2OwnerTokenHashStore.isOwnerPrivate(root))
            throw new IOException("voice_draft_store_unavailable");
        Path file = root.resolve(DigestUtils.sha256Hex(credentialId) + ".json");
        Path lock = root.resolve(file.getFileName() + ".lock");
        G2OwnerTokenHashStore.checkPath(lock);
        try (FileChannel channel = FileChannel.open(lock, StandardOpenOption.CREATE,
                StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS);
                var held = channel.tryLock()) {
            if (held == null) throw new IOException("voice_draft_store_busy");
            return update(file, transcript, intent);
        }
    }

    private Draft update(Path file, String transcript, Intent intent) throws IOException {
        List<Draft> drafts = read(file);
        long now = clock.millis();
        Draft latest = drafts.isEmpty() ? null : drafts.get(drafts.size() - 1);
        boolean followUp = intent.operation() != Operation.NEW;
        boolean ambiguousRetry = false;
        for (int i = drafts.size() - 1; i >= 0; i--) {
            Draft draft = drafts.get(i);
            boolean retry = draft.turns().stream().anyMatch(turn -> recent(now, turn.atMillis(), RETRY_MS)
                    && intent.operation() == turn.operation() && transcript.equals(turn.text()));
            if (!retry) continue;
            if (draft == latest || !followUp) return draft;
            ambiguousRetry = true;
        }
        Turn turn = new Turn(intent.operation(), transcript, now);
        Draft result;
        if (intent.latestDraft() && !ambiguousRetry && latest != null
                && recent(now, latest.latest().atMillis(), FOLLOW_UP_MS)) {
            var revised = new ArrayList<>(latest.turns());
            revised.add(turn);
            result = new Draft(latest.id(), latest.target(), latest.reviewRequired() || intent.needsReview(), revised);
            drafts.set(drafts.size() - 1, result);
        } else {
            if (drafts.size() >= MAX_DRAFTS) throw new IOException("voice_draft_store_full");
            result = new Draft(UUID.randomUUID().toString().replace("-", "").substring(0, 24),
                    intent.target(), followUp || intent.needsReview(), List.of(turn));
            drafts.add(result);
        }
        publish(file, new Ledger(SCHEMA, drafts));
        return result;
    }

    private static boolean recent(long now, long then, long window) {
        return then <= now && now - then <= window;
    }

    private List<Draft> read(Path file) throws IOException {
        G2OwnerTokenHashStore.checkPath(file);
        if (!Files.exists(file, LinkOption.NOFOLLOW_LINKS)) return new ArrayList<>();
        if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS) || !G2OwnerTokenHashStore.isOwnerPrivate(file))
            throw new IOException("voice_draft_store_unavailable");
        try (var input = Files.newInputStream(file, LinkOption.NOFOLLOW_LINKS)) {
            byte[] bytes = input.readNBytes(MAX_BYTES + 1);
            if (bytes.length > MAX_BYTES) throw new IOException("voice_draft_store_full");
            Ledger ledger = reader.readValue(bytes);
            if (ledger == null || !SCHEMA.equals(ledger.schemaVersion()) || ledger.drafts() == null
                    || ledger.drafts().size() > MAX_DRAFTS) throw new IOException("voice_draft_store_invalid");
            return new ArrayList<>(ledger.drafts());
        }
    }

    private void publish(Path file, Ledger ledger) throws IOException {
        byte[] bytes = json.writeValueAsBytes(ledger);
        if (bytes.length > MAX_BYTES) throw new IOException("voice_draft_store_full");
        Path staged = Files.createTempFile(file.getParent(), ".g2-voice-", ".tmp");
        try {
            G2OwnerTokenHashStore.restrictOwner(staged);
            try (FileChannel channel = FileChannel.open(staged, StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS)) {
                ByteBuffer content = ByteBuffer.wrap(bytes);
                while (content.hasRemaining()) channel.write(content);
                channel.force(true);
            }
            G2OwnerTokenHashStore.checkPath(file);
            Files.move(staged, file, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            try { Files.deleteIfExists(staged); }
            catch (IOException ignored) { /* Cleanup cannot invalidate an already published draft. */ }
        }
    }
}
