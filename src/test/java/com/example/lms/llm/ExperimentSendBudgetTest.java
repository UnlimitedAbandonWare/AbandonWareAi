package com.example.lms.llm;

import ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.data.message.UserMessage;
import java.net.InetSocketAddress;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static java.nio.charset.StandardCharsets.UTF_8;
import static org.junit.jupiter.api.Assertions.*;

class ExperimentSendBudgetTest {
    private static final String RUN = "DEMO1-DOT-QUERY-MIX-20261218";
    private static final String PREFIX = "awx.experiment.";
    private static final String OLD = "{\"kind\":\"generation\",\"run\":\"" + RUN + "\"}\n";
    @TempDir Path dir;
    private Path ledger;
    private HttpServer server;
    private String url;
    private final AtomicInteger received = new AtomicInteger();
    private final CountDownLatch entered = new CountDownLatch(1), release = new CountDownLatch(1);
    private volatile int first;
    private volatile boolean delayed;

    private static void bind(Path ledger) {
        System.setProperty(PREFIX + "run", RUN);
        System.setProperty(PREFIX + "limit", "25");
        System.setProperty(PREFIX + "usage", ledger.toAbsolutePath().toString());
    }

    @BeforeEach void setup() throws Exception {
        ledger = Files.createFile(dir.resolve("usage.jsonl"));
        bind(ledger);
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/responses", e -> {
            try (e) {
                e.getRequestBody().readAllBytes();
                int n = received.incrementAndGet();
                entered.countDown();
                if (delayed) try { release.await(8, TimeUnit.SECONDS); }
                catch (InterruptedException ex) { Thread.currentThread().interrupt(); }
                int status = n == 1 && first > 0 ? first : 200;
                String body = status == 200
                    ? "event: response.output_text.delta\ndata: {\"type\":\"response.output_text.delta\",\"delta\":\"ok\"}\n\n"
                    + "event: response.completed\ndata: {\"type\":\"response.completed\",\"response\":{\"status\":\"completed\"}}\n\n"
                    : "{\"error\":{\"code\":\"unsupported_parameter\",\"param\":\"text.verbosity\"}}";
                e.getResponseHeaders().add("Content-Type", status == 200 ? "text/event-stream" : "application/json");
                e.sendResponseHeaders(status, body.getBytes(UTF_8).length);
                e.getResponseBody().write(body.getBytes(UTF_8));
            }
        });
        server.start();
        url = "http://127.0.0.1:" + server.getAddress().getPort() + "/v1";
    }

    @AfterEach void close() {
        release.countDown();
        server.stop(0);
        for (String key : List.of("run", "limit", "usage")) System.clearProperty(PREFIX + key);
    }

    private static boolean invoke(String url) {
        if (!url.matches("http://127\\.0\\.0\\.1:\\d+/v1")) throw new IllegalArgumentException();
        try {
            var client = new OpenAiResponsesChatModel(url, "gpt-6.2-sol", 6000L,
                    () -> "synthetic-oauth-bearer", ignored -> {}, "brief");
            return client.chat(List.of(UserMessage.from("fixture"))).aiMessage().text().equals("ok");
        } catch (RuntimeException ex) { return false; }
    }

    private long used() throws Exception {
        return Files.readAllLines(ledger).stream().filter(x -> x.contains("\"kind\":\"generation\"")).count();
    }

    @ParameterizedTest @ValueSource(ints = {25, 27})
    void zeroRemaining(int used) throws Exception {
        Files.writeString(ledger, OLD.repeat(used));
        assertFalse(invoke(url));
        assertEquals(0, received.get());
        assertEquals(used, used());
    }

    @Test void lastSlotAndThenNoMore() throws Exception {
        Files.writeString(ledger, OLD.repeat(24));
        assertTrue(invoke(url));
        assertFalse(invoke(url));
        assertEquals(1, received.get());
        assertEquals(25, used());
    }

    @ParameterizedTest @ValueSource(ints = {23, 24})
    void optionRetryNeedsAnotherSlot(int initial) throws Exception {
        Files.writeString(ledger, OLD.repeat(initial));
        first = 400;
        boolean success = invoke(url);
        assertEquals(25 - initial, received.get());
        assertEquals(initial == 23, success);
        assertEquals(25, used());
        assertTrue(Files.readString(ledger).contains("\"retry\":true"));
    }

    @ParameterizedTest @ValueSource(ints = {401, 403, 429})
    void stopSurvivesNewClient(int status) throws Exception {
        first = status;
        assertFalse(invoke(url));
        assertFalse(invoke(url));
        assertEquals(1, received.get());
        assertEquals(1, used());
    }

    @Test void cannotSwitchLedgerOrUseNonOAuthClient() throws Exception {
        var client = new OpenAiResponsesChatModel(url, "gpt-6.2-sol", 3000L, () -> "synthetic-oauth-bearer");
        System.setProperty(PREFIX + "usage", dir.resolve("other.jsonl").toString());
        assertThrows(IllegalStateException.class, () -> client.chat(List.of(UserMessage.from("fixture"))));
        bind(ledger);
        var other = new OpenAiResponsesChatModel(url, "fixture-only", "fixture", 3000L);
        assertThrows(IllegalStateException.class, () -> other.chat(List.of(UserMessage.from("fixture"))));
        assertEquals(0, received.get());
        assertEquals(0, used());
    }

    @Test void disabledModePreservesNormalClient() throws Exception {
        for (String key : List.of("run", "limit", "usage")) System.clearProperty(PREFIX + key);
        assertTrue(invoke(url));
        assertEquals(1, received.get());
        assertEquals(0, used());
    }

    @Test void twoThreadsShareOneRemainingSlot() throws Exception {
        Files.writeString(ledger, OLD.repeat(24));
        var pool = Executors.newFixedThreadPool(2);
        var start = new CyclicBarrier(2);
        Callable<Boolean> call = () -> { start.await(); return invoke(url); };
        try {
            var results = pool.invokeAll(List.of(call, call));
            assertEquals(1, received.get());
            assertNotEquals(results.get(0).get(), results.get(1).get());
            assertEquals(25, used());
        } finally { pool.shutdownNow(); }
    }

    @Test void cancelledInFlightIsNotRefunded() throws Exception {
        Files.writeString(ledger, OLD.repeat(24));
        delayed = true;
        var pool = Executors.newSingleThreadExecutor();
        try {
            var f = pool.submit(() -> invoke(url));
            assertTrue(entered.await(5, TimeUnit.SECONDS));
            assertTrue(f.cancel(true));
            pool.shutdown();
            assertTrue(pool.awaitTermination(3, TimeUnit.SECONDS));
            release.countDown();
            assertFalse(invoke(url));
            assertEquals(1, received.get());
            assertEquals(25, used());
            assertTrue(Files.readString(ledger).contains("uncertain"));
        } finally { release.countDown(); pool.shutdownNow(); }
    }

    @Test void malformedOrMissingLedgerIsClosed() throws Exception {
        Files.writeString(ledger, "{\"run\":");
        assertFalse(invoke(url));
        Files.delete(ledger);
        assertFalse(invoke(url));
        assertFalse(Files.exists(ledger));
        assertEquals(0, received.get());
    }

    @Test void twoJvmsShareOneRemainingSlot() throws Exception {
        Files.writeString(ledger, OLD.repeat(24));
        String file = System.getProperty("probe.cp.file");
        String cp = file == null ? System.getProperty("java.class.path") : Files.readString(Path.of(file));
        Path args = Files.writeString(dir.resolve("cp.args"), "-cp \"" + cp.replace('\\','/') + "\"\n");
        var pb = new ProcessBuilder(Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                "@" + args, getClass().getName(), ledger.toString(), url);
        pb.redirectErrorStream(true).redirectOutput(ProcessBuilder.Redirect.DISCARD);
        Process a = pb.start(), b = pb.start();
        try {
            assertTrue(a.waitFor(30, TimeUnit.SECONDS) && b.waitFor(30, TimeUnit.SECONDS));
            assertEquals(1, received.get());
            assertEquals(3, a.exitValue() + b.exitValue());
            assertEquals(25, used());
        } finally {
            if (a.isAlive()) a.destroyForcibly();
            if (b.isAlive()) b.destroyForcibly();
        }
    }

    public static void main(String[] args) throws Exception {
        Path ledger = Path.of(args[0]);
        bind(ledger);
        Path barrier = ledger.resolveSibling("ready");
        try { Files.createFile(barrier); }
        catch (java.nio.file.FileAlreadyExistsException e) { Files.createFile(ledger.resolveSibling("go")); }
        for (int i = 0; i < 500 && !Files.exists(ledger.resolveSibling("go")); i++) Thread.sleep(10);
        if (!Files.exists(ledger.resolveSibling("go"))) throw new IllegalStateException();
        System.exit(invoke(args[1]) ? 0 : 3);
    }
}
