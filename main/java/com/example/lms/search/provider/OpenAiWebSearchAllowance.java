package com.example.lms.search.provider;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;

import static java.nio.file.StandardOpenOption.CREATE;
import static java.nio.file.StandardOpenOption.READ;
import static java.nio.file.StandardOpenOption.WRITE;

@Component
class OpenAiWebSearchAllowance {
    // Reserve the uncached standard-rate ceiling (128k search context, 768 output, one tool call),
    // rounded up. An ambiguous response or timeout can still incur charges, so reservations stay.
    private static final int RESERVATION_CENTS = 10;
    private final Clock clock;
    private final String ledgerFile;
    private final String verifiedUntil;
    private final int approvedCents;

    @org.springframework.beans.factory.annotation.Autowired
    OpenAiWebSearchAllowance(
            @Value("${gpt-search.openai.allowance-file:}") String ledgerFile,
            @Value("${gpt-search.openai.verified-until:}") String verifiedUntil,
            @Value("${gpt-search.openai.approved-cents:0}") int approvedCents) {
        this(Clock.systemUTC(), ledgerFile, verifiedUntil, approvedCents);
    }

    OpenAiWebSearchAllowance(Clock clock, String ledgerFile, String verifiedUntil, int approvedCents) {
        this.clock = clock;
        this.ledgerFile = ledgerFile;
        this.verifiedUntil = verifiedUntil;
        this.approvedCents = approvedCents;
    }

    synchronized boolean reserve() {
        if (ledgerFile.isBlank() || approvedCents < RESERVATION_CENTS) return false;
        try {
            Instant expiry = Instant.parse(verifiedUntil);
            if (!clock.instant().isBefore(expiry)) return false;
            Path path = Path.of(ledgerFile);
            if (!path.isAbsolute()) return false;
            try (var channel = FileChannel.open(path, CREATE, READ, WRITE);
                 var lock = channel.tryLock()) {
                if (lock == null || !clock.instant().isBefore(expiry)) return false;
                return appendReservation(channel);
            }
        } catch (IOException | RuntimeException unavailable) {
            return false;
        }
    }

    private boolean appendReservation(FileChannel channel) throws IOException {
        long count = channel.size();
        if (count >= approvedCents / RESERVATION_CENTS) return false;
        // Each durable byte is one reservation. Reject an unexpected byte instead of resetting usage.
        var history = ByteBuffer.allocate(4096);
        long validated = 0;
        while (validated < count) {
            history.clear();
            int read = channel.read(history);
            if (read <= 0) return false;
            validated += read;
            history.flip();
            while (history.hasRemaining()) if (history.get() != 1) return false;
        }
        channel.position(count);
        if (channel.write(ByteBuffer.wrap(new byte[]{1})) != 1) return false;
        channel.force(true);
        return true;
    }
}
