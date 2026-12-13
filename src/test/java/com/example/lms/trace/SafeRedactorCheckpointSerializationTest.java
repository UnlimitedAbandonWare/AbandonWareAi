package com.example.lms.trace;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.ObjectInputStream;
import java.io.ObjectOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertSame;

class SafeRedactorCheckpointSerializationTest {

    @Test
    void graphCheckpointRetainsOnlyTheTrustedDiagnosticSummary() throws Exception {
        String raw = "synthetic checkpoint sentence reserved for the serialization regression";
        Object summary = SafeRedactor.diagnosticValue("rawPrompt", raw);

        byte[] checkpoint = serialize(summary);
        Object restored = deserialize(checkpoint);

        assertFalse(new String(checkpoint, StandardCharsets.ISO_8859_1).contains(raw));
        assertEquals(summary.getClass(), restored.getClass());
        assertEquals(summary, restored);
        assertSame(restored, SafeRedactor.diagnosticValue("rawPrompt", restored));
        var ordinaryMap = Map.of("present", true, "len", 1, "hash12", "0123456789ab");
        assertNotSame(ordinaryMap, SafeRedactor.diagnosticValue("rawPrompt", ordinaryMap));
    }

    @Test
    void graphCheckpointRetainsTheHostWithoutTheSourcePathOrQuery() throws Exception {
        String source = "https://example.org/synthetic-private-path?detail=synthetic-query-value";
        Object summary = SafeRedactor.diagnosticValue("sourceUrl", source);

        byte[] checkpoint = serialize(summary);
        Object restored = deserialize(checkpoint);

        String checkpointText = new String(checkpoint, StandardCharsets.ISO_8859_1);
        assertFalse(checkpointText.contains("synthetic-private-path"));
        assertFalse(checkpointText.contains("synthetic-query-value"));
        assertEquals("example.org", ((Map<?, ?>) restored).get("host"));
        assertEquals(summary, restored);
        assertSame(restored, SafeRedactor.diagnosticValue("sourceUrl", restored));
    }

    private static byte[] serialize(Object summary) throws Exception {
        var bytes = new ByteArrayOutputStream();
        try (var output = new ObjectOutputStream(bytes)) {
            output.writeObject(summary);
        }
        return bytes.toByteArray();
    }

    private static Object deserialize(byte[] data) throws Exception {
        try (var input = new ObjectInputStream(new ByteArrayInputStream(data))) {
            return input.readObject();
        }
    }
}
