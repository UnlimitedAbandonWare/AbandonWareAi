package com.example.lms.api.even;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;

/** t376u fingerprint-only audit: one JSON line per event in var/g2-owner/audit.jsonl. Never throws; never sees the raw token. */
public final class G2OwnerTokenAudit {
    private static final long ROTATE_BYTES = 1_048_576L;
    private static volatile Path file = Path.of("var", "g2-owner", "audit.jsonl");
    private G2OwnerTokenAudit() {}
    static void useFileForTest(Path p) { file = p; }
    public static synchronized void record(String event, String credentialId, String tokenFingerprint12, String outcome) {
        try {
            Path target = file;
            Path parent = target.toAbsolutePath().getParent();
            if (parent != null) Files.createDirectories(parent);
            if (Files.exists(target) && Files.size(target) > ROTATE_BYTES)
                Files.move(target, target.resolveSibling(target.getFileName() + ".1"), StandardCopyOption.REPLACE_EXISTING);
            String line = "{\"event\":\"" + safe(event) + "\",\"credentialId\":\"" + safe(credentialId) + "\",\"fp12\":\""
                    + safe(tokenFingerprint12) + "\",\"outcome\":\"" + safe(outcome) + "\",\"epochMs\":" + System.currentTimeMillis() + "}\n";
            Files.writeString(target, line, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (Exception | Error ignored) {
            // Audit must never break issuance.
        }
    }
    /** Allowlist: ids/fingerprints/enum words only; anything else is replaced, so no token-shaped value can be written. */
    private static String safe(String v) {
        if (v == null) return "";
        String s = v.length() > 64 ? v.substring(0, 64) : v;
        return s.matches("[A-Za-z0-9_-]*") && !s.startsWith("awxe_") ? s : "redacted";
    }
}