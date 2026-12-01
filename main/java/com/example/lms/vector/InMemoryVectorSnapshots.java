package com.example.lms.vector;

import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.channels.Channels;
import java.nio.channels.FileChannel;
import java.nio.channels.OverlappingFileLockException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;

/** Graceful-restart snapshots for local vector writers. */
@Component
public final class InMemoryVectorSnapshots implements AutoCloseable {
    private static final Logger log = LoggerFactory.getLogger(InMemoryVectorSnapshots.class);
    private static final int MAX_SNAPSHOT_BYTES = 128 * 1024 * 1024;
    private static final String FORMAT = "awx-vector-memory-v1";
    private final String directory;
    private final EmbeddingFingerprint fingerprint;
    private final Map<String, OpenSnapshot> stores = new HashMap<>();

    public InMemoryVectorSnapshots(@Value("${vector.memory.snapshot-dir:}") String directory,
                                   EmbeddingFingerprint fingerprint) {
        this.directory = directory == null ? "" : directory.strip();
        this.fingerprint = fingerprint;
    }

    public synchronized InMemoryEmbeddingStore<TextSegment> open(
            String scope, InMemoryEmbeddingStore<TextSegment> empty) {
        if (directory.isEmpty() || fingerprint == null) {
            return empty;
        }
        if (!scope.matches("[a-z][a-z-]{0,31}")) {
            throw new IllegalArgumentException("Invalid local vector scope");
        }
        OpenSnapshot existing = stores.get(scope);
        if (existing != null) {
            return existing.store();
        }
        try {
            String identity = digest(FORMAT + "\n" + scope + "\n" + fingerprint.fingerprint());
            Path root = Files.createDirectories(Path.of(directory).toAbsolutePath().normalize());
            Path file = root.resolve(scope + "-" + identity + ".snapshot");
            FileChannel owner = openOwner(root.resolve(scope + "-" + identity + ".lock"));
            if (owner == null) {
                log.warn("[vector-snapshot] scope={} state=writer_in_use", scope);
                return empty;
            }
            var snapshot = new OpenSnapshot(file, identity, owner, restore(file, identity, empty));
            stores.put(scope, snapshot);
            return snapshot.store();
        } catch (IOException | RuntimeException unavailable) {
            log.warn("[vector-snapshot] scope={} state=unavailable errorType={}",
                    scope, unavailable.getClass().getSimpleName());
            return empty;
        }
    }

    private static FileChannel openOwner(Path lockFile) throws IOException {
        FileChannel channel = FileChannel.open(lockFile, StandardOpenOption.CREATE,
                StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS);
        boolean owned = false;
        try {
            owned = channel.tryLock() != null;
            return owned ? channel : null;
        } catch (OverlappingFileLockException busy) {
            return null;
        } finally {
            if (!owned) {
                channel.close();
            }
        }
    }

    private static InMemoryEmbeddingStore<TextSegment> restore(
            Path path, String identity, InMemoryEmbeddingStore<TextSegment> fallback) {
        if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS)) {
            return fallback;
        }
        try (var input = new DataInputStream(Files.newInputStream(path, LinkOption.NOFOLLOW_LINKS))) {
            if (Files.size(path) > MAX_SNAPSHOT_BYTES || !identity.equals(input.readUTF())) {
                return fallback;
            }
            byte[] payload = input.readNBytes(MAX_SNAPSHOT_BYTES + 1);
            if (payload.length > MAX_SNAPSHOT_BYTES) {
                return fallback;
            }
            var restored = InMemoryEmbeddingStore.fromJson(new String(payload, StandardCharsets.UTF_8));
            return restored == null ? fallback : restored;
        } catch (IOException | RuntimeException corrupt) {
            log.warn("[vector-snapshot] state=restore_failed errorType={}", corrupt.getClass().getSimpleName());
            return fallback;
        }
    }

    @Override
    @PreDestroy
    public synchronized void close() {
        stores.forEach((scope, snapshot) -> {
            try (FileChannel owner = snapshot.owner()) {
                save(snapshot);
            } catch (IOException | RuntimeException unavailable) {
                log.warn("[vector-snapshot] scope={} state=save_failed errorType={}",
                        scope, unavailable.getClass().getSimpleName());
            }
        });
        stores.clear();
    }

    private static void save(OpenSnapshot snapshot) throws IOException {
        byte[] payload = snapshot.store().serializeToJson().getBytes(StandardCharsets.UTF_8);
        if (payload.length > MAX_SNAPSHOT_BYTES - 128) {
            throw new IOException("snapshot_size_limit");
        }
        Path temporary = Files.createTempFile(snapshot.file().getParent(), "vector-snapshot-", ".tmp");
        try {
            try (var channel = FileChannel.open(temporary, StandardOpenOption.WRITE);
                 OutputStream raw = Channels.newOutputStream(channel);
                 var output = new DataOutputStream(raw)) {
                output.writeUTF(snapshot.identity());
                output.write(payload);
                output.flush();
                channel.force(true);
            }
            Files.move(temporary, snapshot.file(), StandardCopyOption.ATOMIC_MOVE,
                    StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(temporary);
        }
    }

    private static String digest(String identity) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(identity.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IllegalStateException(unavailable);
        }
    }

    private record OpenSnapshot(Path file, String identity, FileChannel owner,
                                InMemoryEmbeddingStore<TextSegment> store) {}
}
