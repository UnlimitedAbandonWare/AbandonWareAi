package com.example.lms.api.even;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.JsonGenerator;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonToken;
import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.core.StreamReadFeature;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileSystems;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryFlag;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclEntryType;
import java.nio.file.attribute.AclFileAttributeView;
import java.nio.file.attribute.BasicFileAttributes;
import java.nio.file.attribute.PosixFileAttributeView;
import java.nio.file.attribute.PosixFilePermission;
import java.nio.file.attribute.UserPrincipal;
import java.nio.file.attribute.UserPrincipalLookupService;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.EnumSet;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;

/**
 * Optional, hash-only snapshot of the single active G2 credential.
 *
 * <p>Not a Spring bean and not an authentication registry. The state owner must
 * separately authorize restoration and serialize all durable/state transitions.
 * Methods synchronize one instance only; multiple JVM writers are unsupported.
 * Filesystem errors have fixed messages without parser text or nested causes.
 */
final class G2OwnerTokenHashStore {
    static final Path DEFAULT_FILE = Path.of("var", "g2-owner", "credentials.json");
    private static final int MAX_BYTES = 4096;
    private static final LinkOption[] NO_LINKS = {LinkOption.NOFOLLOW_LINKS};
    private static final JsonFactory JSON = JsonFactory.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .streamReadConstraints(StreamReadConstraints.builder().maxNestingDepth(2)
                    .maxStringLength(256).maxNumberLength(20).build()).build();
    /** One fixed line per protection rejection; paths, owners and ACL content stay out of logs. */
    private static final org.slf4j.Logger LOG =
            org.slf4j.LoggerFactory.getLogger("awx.g2.owner-token.store");

    /** Exactly the four persistable fields; expiry is absolute, never refreshed. */
    record Entry(String tokenHash, String credentialId, Instant expiresAt, String scope) {
        Entry {
            if (!validHash(tokenHash) || credentialId == null
                    || !credentialId.matches("g2c_[A-Za-z0-9_-]{1,200}")
                    || expiresAt == null || !G2LocalOwnerTokenState.SCOPE.equals(scope)) {
                throw new IllegalArgumentException("Invalid G2 credential snapshot");
            }
            try {
                if (expiresAt.toEpochMilli() <= 0) throw new ArithmeticException();
            } catch (ArithmeticException invalid) {
                throw new IllegalArgumentException("Invalid G2 credential snapshot");
            }
        }

        @Override public String toString() { return "Entry[redacted]"; }
    }

    private final Path file;
    private final Clock clock;

    /** Selects the private default location without creating or reading it. */
    G2OwnerTokenHashStore() { this(DEFAULT_FILE, Clock.systemUTC()); }

    /** Path and clock are explicit so tests never access real credentials. */
    G2OwnerTokenHashStore(Path file, Clock clock) {
        this.file = Objects.requireNonNull(file).toAbsolutePath().normalize();
        this.clock = Objects.requireNonNull(clock);
        if (this.file.getParent() == null) throw new IllegalArgumentException("Invalid store path");
    }

    /**
     * Loads at most one active snapshot; missing files return empty.
     * Expired entries are atomically replaced by an empty snapshot. Invalid,
     * unreadable, linked or not owner-private files throw IOException, never
     * an authorization result.
     */
    synchronized Optional<Entry> load() throws IOException {
        try {
            checkPath();
            if (!Files.exists(file, NO_LINKS)) return Optional.empty();
            if (!Files.isRegularFile(file, NO_LINKS)) throw new IOException();
            verifyOwnerPrivate(file);
            byte[] bytes;
            try (var input = Files.newInputStream(file, LinkOption.NOFOLLOW_LINKS)) {
                bytes = input.readNBytes(MAX_BYTES + 1);
            }
            if (bytes.length > MAX_BYTES) throw new IOException();
            Optional<Entry> entry = parse(bytes);
            if (entry.isPresent() && !clock.instant().isBefore(entry.get().expiresAt())) {
                writeSnapshot(Optional.empty());
                return Optional.empty();
            }
            return entry;
        } catch (IOException | RuntimeException invalid) {
            throw new IOException("G2 credential store could not be loaded");
        }
    }

    /** Replaces the whole singleton snapshot; no previous credential is retained. */
    synchronized void save(Entry entry) throws IOException {
        Objects.requireNonNull(entry);
        if (!clock.instant().isBefore(entry.expiresAt())) {
            throw new IllegalArgumentException("G2 credential snapshot has expired");
        }
        writeSnapshot(Optional.of(entry));
    }

    /**
     * Writes an empty snapshot only for the matching credential ID. A delayed
     * revoke of an older credential must not remove its replacement.
     * Authorization belongs to State; possession of an ID grants no authority.
     */
    synchronized boolean revoke(String credentialId) throws IOException {
        Optional<Entry> current = load();
        if (current.isEmpty() || !current.get().credentialId().equals(credentialId)) return false;
        writeSnapshot(Optional.empty());
        return true;
    }

    /** SHA-256 of UTF-8 input, encoded as canonical unpadded Base64URL. */
    static String hashToken(String token) {
        if (token == null || token.isEmpty() || token.length() > 256) {
            throw new IllegalArgumentException("Invalid G2 token input");
        }
        byte[] bytes = token.getBytes(StandardCharsets.UTF_8);
        try {
            return Base64.getUrlEncoder().withoutPadding()
                    .encodeToString(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IllegalStateException("SHA-256 unavailable");
        } finally {
            Arrays.fill(bytes, (byte) 0);
        }
    }

    private static boolean validHash(String value) {
        if (value == null || !value.matches("[A-Za-z0-9_-]{43}")) return false;
        byte[] bytes = Base64.getUrlDecoder().decode(value);
        return bytes.length == 32 && Base64.getUrlEncoder().withoutPadding().encodeToString(bytes).equals(value);
    }

    private static Optional<Entry> parse(byte[] bytes) throws IOException {
        try (JsonParser parser = JSON.createParser(bytes)) {
            if (parser.nextToken() != JsonToken.START_ARRAY) throw new IOException();
            JsonToken next = parser.nextToken();
            if (next == JsonToken.END_ARRAY) {
                if (parser.nextToken() != null) throw new IOException();
                return Optional.empty();
            }
            if (next != JsonToken.START_OBJECT) throw new IOException();
            Entry entry = readEntry(parser);
            if (parser.nextToken() != JsonToken.END_ARRAY || parser.nextToken() != null) throw new IOException();
            return Optional.of(entry);
        }
    }

    private static Entry readEntry(JsonParser parser) throws IOException {
        String hash = null, id = null, scope = null;
        Instant expiry = null;
        int fields = 0;
        while (parser.nextToken() != JsonToken.END_OBJECT) {
            if (parser.currentToken() != JsonToken.FIELD_NAME || ++fields > 4) throw new IOException();
            String name = parser.currentName();
            JsonToken value = parser.nextToken();
            if ("expiresAt".equals(name)) {
                if (value != JsonToken.VALUE_NUMBER_INT) throw new IOException();
                expiry = Instant.ofEpochMilli(parser.getLongValue());
            } else {
                if (value != JsonToken.VALUE_STRING) throw new IOException();
                switch (name) {
                    case "tokenHash" -> hash = parser.getText();
                    case "credentialId" -> id = parser.getText();
                    case "scope" -> scope = parser.getText();
                    default -> throw new IOException();
                }
            }
        }
        if (fields != 4) throw new IOException();
        return new Entry(hash, id, expiry, scope);
    }

    private static byte[] encode(Optional<Entry> entry) throws IOException {
        var bytes = new ByteArrayOutputStream();
        try (JsonGenerator json = JSON.createGenerator(bytes)) {
            json.writeStartArray();
            if (entry.isPresent()) {
                Entry value = entry.get();
                json.writeStartObject();
                json.writeStringField("tokenHash", value.tokenHash());
                json.writeStringField("credentialId", value.credentialId());
                json.writeNumberField("expiresAt", value.expiresAt().toEpochMilli());
                json.writeStringField("scope", value.scope());
                json.writeEndObject();
            }
            json.writeEndArray();
        }
        return bytes.toByteArray();
    }

    private void writeSnapshot(Optional<Entry> entry) throws IOException {
        Path temporary = null;
        try {
            checkPath();
            Path parent = file.getParent();
            Files.createDirectories(parent);
            checkPath();
            restrictOwner(parent);
            temporary = Files.createTempFile(parent, ".g2-hash-", ".tmp");
            restrictOwner(temporary);
            byte[] bytes = encode(entry);
            try (FileChannel channel = FileChannel.open(temporary, StandardOpenOption.WRITE,
                    StandardOpenOption.TRUNCATE_EXISTING, LinkOption.NOFOLLOW_LINKS)) {
                ByteBuffer buffer = ByteBuffer.wrap(bytes);
                while (buffer.hasRemaining()) channel.write(buffer);
                channel.force(true);
            }
            checkPath();
            // No non-atomic fallback: a failed replacement must not truncate the old snapshot.
            Files.move(temporary, file, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            temporary = null;
        } catch (IOException | RuntimeException failure) {
            throw new IOException("G2 credential store could not be saved");
        } finally {
            if (temporary != null) {
                try { Files.deleteIfExists(temporary); }
                catch (IOException | RuntimeException ignored) { /* Best-effort cleanup, no sensitive cause. */ }
            }
        }
    }

    private void checkPath() throws IOException {
        checkPath(file);
    }

    static void checkPath(Path path) throws IOException {
        Path current = path.getRoot();
        for (Path part : path) {
            current = current.resolve(part);
            if (!Files.exists(current, NO_LINKS)) continue;
            BasicFileAttributes attributes = Files.readAttributes(current, BasicFileAttributes.class, NO_LINKS);
            if (attributes.isSymbolicLink() || attributes.isOther()) throw new IOException();
        }
    }

    /**
     * Owner-only protection is a write precondition, not a best effort: when no
     * supported view exists or an update fails, the whole write fails so the
     * snapshot is never persisted readable by other principals.
     */
    static void restrictOwner(Path path) throws IOException {
        var posix = Files.getFileAttributeView(path, PosixFileAttributeView.class, NO_LINKS);
        var acl = Files.getFileAttributeView(path, AclFileAttributeView.class, NO_LINKS);
        if (posix == null && acl == null) throw new IOException();
        if (posix != null) {
            var permissions = EnumSet.of(PosixFilePermission.OWNER_READ, PosixFilePermission.OWNER_WRITE);
            if (Files.isDirectory(path, NO_LINKS)) permissions.add(PosixFilePermission.OWNER_EXECUTE);
            posix.setPermissions(permissions);
        }
        if (acl != null) {
            var owner = Files.getOwner(path, NO_LINKS);
            var principals = new ArrayList<UserPrincipal>();
            principals.add(owner);
            UserPrincipal observed = processOwner(path);
            if (!observed.equals(owner)) principals.add(observed);
            boolean directory = Files.isDirectory(path, NO_LINKS);
            var rules = new ArrayList<AclEntry>();
            for (UserPrincipal principal : principals) {
                var entry = AclEntry.newBuilder().setType(AclEntryType.ALLOW).setPrincipal(principal)
                        .setPermissions(EnumSet.allOf(AclEntryPermission.class));
                if (directory) {
                    entry.setFlags(AclEntryFlag.FILE_INHERIT, AclEntryFlag.DIRECTORY_INHERIT);
                }
                rules.add(entry.build());
            }
            acl.setAcl(rules);
        }
    }

    /**
     * A snapshot may participate in authorization only while it stays private
     * to the running owner: POSIX mode must carry no group/other bits and every
     * DACL entry must be an owner ALLOW rule. A permissive, denied or
     * unverifiable protection state rejects the file before it is read.
     */
    private static void verifyOwnerPrivate(Path path) throws IOException {
        boolean ownerPrivate;
        try {
            ownerPrivate = isOwnerPrivate(path);
        } catch (IOException | RuntimeException failure) {
            ownerPrivate = false;
        }
        if (!ownerPrivate) {
            LOG.warn("G2 credential snapshot rejected: file protection is not owner-private");
            throw new IOException();
        }
    }

    static boolean isOwnerPrivate(Path path) throws IOException {
        var posix = Files.getFileAttributeView(path, PosixFileAttributeView.class, NO_LINKS);
        var acl = Files.getFileAttributeView(path, AclFileAttributeView.class, NO_LINKS);
        if (posix == null && acl == null) return false;
        UserPrincipal processOwner = null;
        if (posix != null) {
            var attributes = posix.readAttributes();
            for (PosixFilePermission permission : attributes.permissions()) {
                if (!permission.name().startsWith("OWNER_")) return false;
            }
            processOwner = processOwner(path);
            if (!attributes.owner().equals(processOwner)) return false;
        }
        if (acl != null) {
            var owner = Files.getOwner(path, NO_LINKS);
            if (processOwner == null) processOwner = processOwner(path);
            UserPrincipal currentUser = currentUserPrincipal();
            var trusted = new LinkedHashSet<UserPrincipal>();
            trusted.add(processOwner);
            if (currentUser != null) trusted.add(currentUser);
            if (owner.equals(processOwner) || owner.equals(currentUser)
                    || isElevatedServicePrincipalName(owner.getName())) {
                trusted.add(owner);
            }
            if (!trusted.contains(owner)) return false;
            var rules = acl.getAcl();
            if (rules.isEmpty()) return false;
            for (AclEntry rule : rules) {
                if (rule.type() != AclEntryType.ALLOW || !trusted.contains(rule.principal())) return false;
            }
        }
        return true;
    }

    /**
     * Well-known elevated Windows principals trusted to own a snapshot even when
     * they are not the process owner: BUILTIN\Administrators (S-1-5-32-544) and
     * NT AUTHORITY\SYSTEM (S-1-5-18). SID-resolved canonical names cover
     * localized equivalents; the BUILTIN\ or NT AUTHORITY\ prefixed trailing
     * part match is the fallback. Everyone, Users and foreign accounts reject.
     */
    static boolean isElevatedServicePrincipalName(String name) {
        if (name == null) return false;
        String trimmed = name.trim();
        if (trimmed.isEmpty()) return false;
        for (String resolved : resolvedServicePrincipalNames()) {
            if (resolved.equalsIgnoreCase(trimmed)) return true;
        }
        int separator = trimmed.lastIndexOf('\\');
        String prefix = separator >= 0 ? trimmed.substring(0, separator) : "";
        String tail = separator >= 0 ? trimmed.substring(separator + 1) : trimmed;
        if (!prefix.isEmpty() && !prefix.equalsIgnoreCase("BUILTIN")
                && !prefix.equalsIgnoreCase("NT AUTHORITY")) return false;
        return tail.equalsIgnoreCase("Administrators") || tail.equalsIgnoreCase("SYSTEM");
    }

    /** Canonical names of the trusted service SIDs, resolved once per JVM. */
    private static volatile Set<String> resolvedServiceNames;

    private static Set<String> resolvedServicePrincipalNames() {
        Set<String> cached = resolvedServiceNames;
        if (cached != null) return cached;
        var names = new HashSet<String>();
        try {
            UserPrincipalLookupService lookup = FileSystems.getDefault().getUserPrincipalLookupService();
            for (String sid : List.of("S-1-5-32-544", "S-1-5-18")) {
                try {
                    names.add(lookup.lookupPrincipalByName(sid).getName());
                } catch (IOException | RuntimeException unresolved) {
                    // Literal-name matching in the caller is the fallback.
                }
            }
        } catch (RuntimeException unsupported) {
            // No Windows principal provider: literal matching still applies.
        }
        resolvedServiceNames = Set.copyOf(names);
        return resolvedServiceNames;
    }

    /**
     * The interactive account behind user.name; an elevated JVM keeps it while
     * its new files are owned by Administrators. Null when unresolvable.
     */
    private static UserPrincipal currentUserPrincipal() {
        try {
            String name = System.getProperty("user.name");
            if (name == null || name.isBlank()) return null;
            return FileSystems.getDefault().getUserPrincipalLookupService().lookupPrincipalByName(name);
        } catch (IOException | RuntimeException unavailable) {
            return null;
        }
    }

    /** The process principal is observed, never name-parsed, so name formats cannot lie. */
    private static UserPrincipal processOwner(Path path) throws IOException {
        Path probe = null;
        try {
            probe = Files.createTempFile(path.getParent(), ".g2-owner-", ".tmp");
            return Files.getOwner(probe, NO_LINKS);
        } finally {
            if (probe != null) {
                try { Files.deleteIfExists(probe); }
                catch (IOException | RuntimeException ignored) { /* Best-effort probe cleanup. */ }
            }
        }
    }
}
