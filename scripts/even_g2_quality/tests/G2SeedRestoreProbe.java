package com.example.lms.api.even;

import java.io.IOException;
import java.nio.file.Path;
import java.time.Clock;

/** Offline harness contract probe; never emits a credential or its complete hash. */
public final class G2SeedRestoreProbe {
    private G2SeedRestoreProbe() {}

    /** Loads the harness snapshot through the unchanged production security check. */
    public static void main(String[] args) throws Exception {
        var store = new G2OwnerTokenHashStore(Path.of(args[0]), Clock.systemUTC());
        if ("reject".equals(args[1])) {
            try {
                store.load();
                throw new AssertionError("foreign ACL accepted");
            } catch (IOException expected) {
                System.out.println("{\"foreignRejected\":true}");
            }
            return;
        }
        var entry = store.load().orElseThrow(() -> new AssertionError("snapshot not restored"));
        boolean matches = "g2c_even3_quality".equals(entry.credentialId())
                && "POST /api/chat/sync".equals(entry.scope())
                && entry.expiresAt().toEpochMilli() == 253402300799000L;
        if (!matches) throw new AssertionError("snapshot schema mismatch");
        System.out.println("{\"restored\":true,\"entryMatches\":true}");
    }
}
