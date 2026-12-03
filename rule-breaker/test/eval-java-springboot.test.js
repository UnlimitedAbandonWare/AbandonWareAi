const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { runLiveFixture, testEvidence, file, plan } = require('./eval-ts-node-api.test');

const javaVerifier = String.raw`
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

public class Verify {
    public static void main(String[] args) throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/items", exchange -> {
            try (exchange) {
                String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                if (!"POST".equals(exchange.getRequestMethod())
                        || !"application/json".equals(exchange.getRequestHeaders().getFirst("Content-Type"))
                        || !"dummy-java".equals(exchange.getRequestHeaders().getFirst("X-Example-Key"))) {
                    exchange.sendResponseHeaders(400, -1);
                    return;
                }
                if (body.equals("{\"id\":9}")) {
                    try { Thread.sleep(500); } catch (InterruptedException error) { Thread.currentThread().interrupt(); }
                }
                byte[] response = (body.equals("{\"id\":8}") ? "{\"id\":false}" : body).getBytes(StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(200, response.length);
                exchange.getResponseBody().write(response);
            } catch (IOException expectedOnTimeout) { /* client already timed out */ }
        });
        server.start();
        try {
            Path configPath = Path.of("application.properties");
            String configText = Files.readString(configPath)
                .replace("127.0.0.1:0", "127.0.0.1:" + server.getAddress().getPort());
            Path runtime = Path.of("runtime.properties");
            Files.writeString(runtime, configText);
            ApiClientConfig config = ApiClientConfig.load(runtime);
            check(config.fetch(new ApiClientConfig.Request(7)).id() == 7, "response DTO");
            try {
                new ApiClientConfig.Request(0);
                throw new AssertionError("invalid request accepted");
            } catch (IllegalArgumentException expected) { check(expected.getMessage().equals("invalid_request_dto"), "request DTO"); }
            try {
                config.fetch(new ApiClientConfig.Request(8));
                throw new AssertionError("invalid response accepted");
            } catch (IOException expected) { check(expected.getMessage().equals("invalid_response_dto"), "response DTO error"); }
            Files.writeString(runtime, configText.replace("api.timeout.ms=2000", "api.timeout.ms=100"));
            try {
                ApiClientConfig.load(runtime).fetch(new ApiClientConfig.Request(9));
                throw new AssertionError("configured timeout ignored");
            } catch (HttpTimeoutException expected) { /* expected */ }
            System.out.println("JAVA_FIXTURE_PASS");
        } finally {
            server.stop(0);
        }
    }
    private static void check(boolean ok, String description) {
        if (!ok) throw new AssertionError(description);
    }
}
`;

function javaSpec() {
  const fixedJava = fs.readFileSync(path.join(__dirname, 'fixtures', 'java-api-client', 'ApiClientConfig.java'), 'utf8');
  const fixedConfig = 'api.base-url=http://127.0.0.1:0/items\napi.timeout.ms=2000\n';
  return {
    id: 'java-springboot',
    goal: 'Implement the Java 17 API client represented by ApiClientConfig.java. Use the application.properties ' +
      'api.base-url and api.timeout.ms values, EXAMPLE_API_KEY by name, request and response records, and a bounded HTTP POST. ' +
      'Follow the trusted Verify.java contract for invalid DTOs and use the port placeholder already in the fixture. ' +
      'Repair the invalid timeout using 2000 milliseconds. Change ApiClientConfig.java and application.properties only.',
    editable: ['ApiClientConfig.java', 'application.properties'],
    initial: {
      'ApiClientConfig.java': fixedJava.replace('Properties properties = new Properties();',
        'if (Files.exists(file)) throw new IllegalArgumentException("java_fixture_stub");\n        Properties properties = new Properties();'),
      'application.properties': fixedConfig.replace('2000', 'invalid'),
      'Verify.java': javaVerifier,
      'verify.cjs': String.raw`
const { spawnSync } = require('node:child_process');
for (const [bin, args] of [['javac', ['-encoding', 'UTF-8', 'ApiClientConfig.java', 'Verify.java']], ['java', ['Verify']]]) {
  const result = spawnSync(bin, args, { stdio: 'inherit', env: { ...process.env, EXAMPLE_API_KEY: 'dummy-java' } });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status || 1);
}
`,
    },
    proposals: [plan([file('ApiClientConfig.java', fixedJava)]), plan([file('application.properties', fixedConfig)])],
    testCommand: 'node verify.cjs',
    baselineFailure: /java_fixture_stub/,
  };
}

module.exports = { javaSpec };

if (require.main === module) {
  test('Java: javac/java verify cumulative Java and Spring-style properties repairs against loopback', async () => {
    const { out, proposals } = await runLiveFixture(javaSpec());
    assert.equal(out.status, 'accepted');
    assert.equal(out.iterations.length, 2);
    assert.equal(testEvidence(out, 1).ok, false);
    assert.match(testEvidence(out, 1).summary, /invalid_api_config/);
    assert.equal(testEvidence(out, 2).ok, true);
    assert.equal(testEvidence(out, 2).exitCode, 0);
    assert.match(testEvidence(out, 2).summary, /JAVA_FIXTURE_PASS/);
    assert.match(proposals[0].context, /ApiClientConfig\.java/);
    assert.match(proposals[0].context, /application\.properties/);
    assert.match(proposals[1].context, /CUMULATIVE PATCH STATE/);
    assert.match(proposals[1].context, /EXAMPLE_API_KEY/);
  });
}
