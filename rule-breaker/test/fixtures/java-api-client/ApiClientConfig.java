import java.io.IOException;
import java.io.Reader;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Properties;
import java.util.regex.Pattern;

public record ApiClientConfig(URI endpoint, Duration timeout, String key) {
    private static final Pattern RESPONSE = Pattern.compile("\\s*\\{\\s*\"id\"\\s*:\\s*(\\d+)\\s*}\\s*");

    public static ApiClientConfig load(Path file) throws IOException {
        Properties properties = new Properties();
        try (Reader reader = Files.newBufferedReader(file)) {
            properties.load(reader);
        }
        URI endpoint;
        Duration timeout;
        try {
            endpoint = URI.create(properties.getProperty("api.base-url", ""));
            if (!"http".equals(endpoint.getScheme()) || endpoint.getHost() == null) {
                throw new IllegalArgumentException("invalid endpoint");
            }
            timeout = Duration.ofMillis(Long.parseLong(properties.getProperty("api.timeout.ms", "")));
            if (timeout.isZero() || timeout.isNegative()) throw new IllegalArgumentException("invalid timeout");
        } catch (IllegalArgumentException error) {
            throw new IllegalArgumentException("invalid_api_config", error);
        }
        String key = System.getenv("EXAMPLE_API_KEY");
        if (key == null || key.isBlank()) throw new IllegalStateException("missing_env_key");
        return new ApiClientConfig(endpoint, timeout, key);
    }

    public record Request(int id) {
        public Request {
            if (id <= 0) throw new IllegalArgumentException("invalid_request_dto");
        }
    }

    public record Response(int id) {}

    public Response fetch(Request dto) throws IOException, InterruptedException {
        HttpRequest request = HttpRequest.newBuilder(endpoint)
            .timeout(timeout)
            .header("Content-Type", "application/json")
            .header("X-Example-Key", key)
            .POST(HttpRequest.BodyPublishers.ofString("{\"id\":" + dto.id() + "}"))
            .build();
        HttpClient client = HttpClient.newBuilder().connectTimeout(timeout).build();
        HttpResponse<String> response = client.send(request, HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() != 200) throw new IOException("http_error:" + response.statusCode());
        var match = RESPONSE.matcher(response.body());
        if (!match.matches() || !Integer.toString(dto.id()).equals(match.group(1))) {
            throw new IOException("invalid_response_dto");
        }
        return new Response(dto.id());
    }
}
