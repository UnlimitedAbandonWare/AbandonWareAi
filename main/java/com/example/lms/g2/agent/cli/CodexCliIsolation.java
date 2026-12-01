package com.example.lms.g2.agent.cli;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Map;

/** Dedicated Codex identity: copy only OAuth auth bytes, never user config/hooks/MCP/session data. */
final class CodexCliIsolation {
    private static final String CONFIG = "approval_policy = \"never\"\n"
            + "sandbox_mode = \"read-only\"\nweb_search = \"disabled\"\nproject_doc_max_bytes = 0\n"
            + "notify = []\ncli_auth_credentials_store = \"file\"\n[mcp_servers]\n[features]\n"
            + "hooks = false\nshell_tool = false\nmulti_agent = false\napps = false\nplugins = false\nview_image = false\n";
    private final Path home;
    private final boolean ready;

    CodexCliIsolation(Path home, Path authSource) {
        this.home = home.toAbsolutePath().normalize();
        boolean prepared = false;
        try {
            rejectLinks(this.home);
            Files.createDirectories(this.home);
            privatePermissions(this.home);
            Path config = this.home.resolve("config.toml");
            if (Files.exists(this.home.resolve("hooks.json"))
                    || (Files.exists(config) && !CONFIG.equals(Files.readString(config))))
                throw new IOException("foreign_cli_config");
            Files.writeString(config, CONFIG);
            privatePermissions(config);
            if (authSource != null) {
                rejectLinks(authSource.toAbsolutePath().normalize());
                Path target = this.home.resolve("auth.json");
                rejectLinks(target);
                if (!Files.isRegularFile(authSource, LinkOption.NOFOLLOW_LINKS))
                    throw new IOException("cli_auth_missing");
                // Opaque local copy is explicitly authorized; no credential content is decoded or logged.
                Files.copy(authSource, target, StandardCopyOption.REPLACE_EXISTING);
                privatePermissions(target);
            }
            prepared = true;
        } catch (IOException | SecurityException unavailable) { /* fail closed; paths never enter diagnostics. */ }
        ready = prepared;
    }

    static CodexCliIsolation production(Path home) {
        String configured = System.getenv("CODEX_HOME");
        Path authHome = configured == null || configured.isBlank()
                ? Path.of(System.getProperty("user.home"), ".codex") : Path.of(configured);
        return new CodexCliIsolation(home, authHome.resolve("auth.json"));
    }

    boolean ready() { return ready; }
    Map<String, String> environment() throws BackendFailure {
        if (!ready) throw CliProcessRunner.failure(BackendFailure.Kind.UNAVAILABLE, "isolation_unavailable", null);
        return Map.of("CODEX_HOME", home.toString());
    }

    private static void rejectLinks(Path path) throws IOException {
        for (Path part = path; part != null; part = part.getParent()) {
            if (Files.isSymbolicLink(part) || (Files.exists(part) && !part.toRealPath().equals(part)))
                throw new IOException("linked_cli_home");
        }
    }

    private static void privatePermissions(Path path) throws IOException {
        var posix = Files.getFileAttributeView(path, java.nio.file.attribute.PosixFileAttributeView.class,
                LinkOption.NOFOLLOW_LINKS);
        if (posix != null) {
            posix.setPermissions(java.nio.file.attribute.PosixFilePermissions.fromString(
                    Files.isDirectory(path) ? "rwx------" : "rw-------"));
            return;
        }
        var acl = Files.getFileAttributeView(path, java.nio.file.attribute.AclFileAttributeView.class,
                LinkOption.NOFOLLOW_LINKS);
        if (acl == null) throw new IOException("private_cli_permissions_unsupported");
        var entry = java.nio.file.attribute.AclEntry.newBuilder()
                .setType(java.nio.file.attribute.AclEntryType.ALLOW).setPrincipal(Files.getOwner(path))
                .setPermissions(java.util.EnumSet.allOf(java.nio.file.attribute.AclEntryPermission.class));
        if (Files.isDirectory(path)) entry.setFlags(java.nio.file.attribute.AclEntryFlag.FILE_INHERIT,
                java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT);
        acl.setAcl(java.util.List.of(entry.build()));
        if (!acl.getAcl().equals(java.util.List.of(entry.build()))) throw new IOException("private_cli_permissions_unconfirmed");
    }
}
