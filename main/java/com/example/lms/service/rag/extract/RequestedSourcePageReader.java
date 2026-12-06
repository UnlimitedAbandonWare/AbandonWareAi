package com.example.lms.service.rag.extract;

import com.example.lms.service.chat.ChatRunExecutionContext;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.InetAddress;
import java.net.Proxy;
import java.net.URI;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;
import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.Dns;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import org.jsoup.Jsoup;

/** Reads user-selected public documents with a cumulative deadline and no ambient authentication. */
final class RequestedSourcePageReader {
    private static final int MAX_BYTES = 256 * 1024;
    private static final int MAX_PASSAGE_CHARS = 12_000;
    private static final int MAX_REDIRECTS = 3;
    private static final Pattern REPO = Pattern.compile("/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?");
    private static final Pattern BLOB = Pattern.compile("(/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/blob/(.+)");
    private static final ObjectMapper JSON = new ObjectMapper();

    private final OkHttpClient client;

    RequestedSourcePageReader() {
        this(new OkHttpClient.Builder().proxy(Proxy.NO_PROXY)
                .dns(host -> publicAddresses(Dns.SYSTEM.lookup(host)))
                .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).build());
    }

    RequestedSourcePageReader(OkHttpClient client) {
        this.client = client;
    }

    enum Outcome {
        FETCHED, NOT_FOUND, AUTH_OR_ACCESS, RATE_LIMIT, TIMEOUT, NETWORK_ERROR,
        POLICY_BLOCKED, RESPONSE_TOO_LARGE, UNSUPPORTED_CONTENT, EMPTY_DOCUMENT, HTTP_ERROR
    }

    record Result(Outcome outcome, URI locator, String title, String passage, int attempts) {}
    private record Hop(int status, String location, String mediaType, byte[] body, boolean oversized) {}

    Result read(URI selected, int timeoutMs) {
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs);
        URI target = selected;
        String repository = null;
        if ("github.com".equals(selected.getHost()) && selected.getRawQuery() == null) {
            var repo = REPO.matcher(selected.getRawPath());
            var file = BLOB.matcher(selected.getRawPath());
            if (repo.matches() && !repo.group(1).startsWith(".") && !repo.group(2).startsWith(".")) {
                repository = "/" + repo.group(1) + "/" + repo.group(2);
                target = URI.create("https://api.github.com/repos" + repository + "/readme");
            } else if (file.matches()) {
                target = URI.create("https://raw.githubusercontent.com" + file.group(1) + "/" + file.group(2));
            }
        }
        int attempts = 0;
        try {
            for (int redirects = 0; redirects <= MAX_REDIRECTS; redirects++) {
                ChatRunExecutionContext.throwIfCancelled();
                long remaining = TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime());
                if (remaining <= 0) return failed(Outcome.TIMEOUT, attempts);
                attempts++;
                Hop hop = get(target, remaining);
                ChatRunExecutionContext.throwIfCancelled();
                if (hop.status() < 300 || hop.status() >= 400) {
                    return decode(selected, repository, hop, attempts);
                }
                if (hop.location() == null || redirects == MAX_REDIRECTS) break;
                target = redirectTarget(target, hop.location());
                if (target == null) break;
            }
            return failed(Outcome.POLICY_BLOCKED, attempts);
        } catch (TimeoutException e) {
            return failed(Outcome.TIMEOUT, attempts);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            ChatRunExecutionContext.throwIfCancelled();
            return failed(Outcome.TIMEOUT, attempts);
        } catch (ExecutionException e) {
            Throwable cause = e.getCause();
            return failed(cause instanceof BlockedAddressException ? Outcome.POLICY_BLOCKED
                    : cause instanceof java.io.InterruptedIOException ? Outcome.TIMEOUT : Outcome.NETWORK_ERROR, attempts);
        }
    }

    static URI redirectTarget(URI current, String location) {
        try {
            URI target = RequestedSourceUrl.publicLocator(current.resolve(location).toString());
            if (target == null || !current.getHost().equals(target.getHost())
                    || ("https".equals(current.getScheme()) && !"https".equals(target.getScheme()))) return null;
            return target;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    private Hop get(URI target, long remainingMs) throws InterruptedException, ExecutionException, TimeoutException {
        var request = new Request.Builder().url(target.toASCIIString())
                .header("User-Agent", "AbandonWareAi-public-document-reader").build();
        var call = client.newCall(request);
        call.timeout().timeout(remainingMs, TimeUnit.MILLISECONDS);
        var received = new CompletableFuture<Hop>();
        call.enqueue(new Callback() {
            @Override public void onFailure(Call ignored, IOException failure) {
                received.completeExceptionally(failure);
            }

            @Override public void onResponse(Call ignored, Response response) {
                try (response) {
                    var body = response.body();
                    int status = response.code();
                    boolean readBody = status >= 200 && status < 300 && body != null;
                    boolean oversized = readBody && body.contentLength() > MAX_BYTES;
                    byte[] bytes = readBody && !oversized ? body.byteStream().readNBytes(MAX_BYTES + 1) : new byte[0];
                    received.complete(new Hop(status, response.header("Location"), response.header("Content-Type", ""),
                            bytes, oversized || bytes.length > MAX_BYTES));
                } catch (IOException failure) {
                    received.completeExceptionally(failure);
                }
            }
        });
        try {
            return received.get(remainingMs, TimeUnit.MILLISECONDS);
        } finally {
            if (!received.isDone()) call.cancel();
        }
    }

    private static Result decode(URI selected, String repository, Hop hop, int attempts) {
        Outcome error = httpFailure(hop.status());
        if (error != null) return failed(error, attempts);
        if (hop.oversized()) return failed(Outcome.RESPONSE_TOO_LARGE, attempts);
        if (repository != null) return decodeReadme(repository, hop, attempts);
        String media = hop.mediaType().split(";", 2)[0].strip().toLowerCase(Locale.ROOT);
        String passage = new String(hop.body(), StandardCharsets.UTF_8);
        String title = null;
        if (media.equals("text/html") || media.equals("application/xhtml+xml")) {
            var doc = Jsoup.parse(passage);
            title = doc.title();
            passage = PageContentScraper.extractBodyText(doc);
        } else if (!media.startsWith("text/") && !media.equals("application/json")) {
            return failed(Outcome.UNSUPPORTED_CONTENT, attempts);
        }
        return document(selected, title, passage, attempts);
    }

    private static Result decodeReadme(String repository, Hop hop, int attempts) {
        try {
            var json = JSON.readTree(hop.body());
            URI locator = RequestedSourceUrl.publicLocator(json.path("html_url").asText());
            if (locator == null || !"github.com".equals(locator.getHost()) || !"https".equals(locator.getScheme())
                    || !locator.getRawPath().toLowerCase(Locale.ROOT)
                            .startsWith(repository.toLowerCase(Locale.ROOT) + "/blob/")
                    || !"base64".equals(json.path("encoding").asText())) {
                return failed(Outcome.EMPTY_DOCUMENT, attempts);
            }
            byte[] bytes = Base64.getMimeDecoder().decode(json.path("content").asText());
            return document(locator, json.path("name").asText(), new String(bytes, StandardCharsets.UTF_8), attempts);
        } catch (IOException | RuntimeException failure) {
            return failed(Outcome.EMPTY_DOCUMENT, attempts);
        }
    }

    private static Result document(URI locator, String title, String passage, int attempts) {
        String text = passage.replaceAll("[\\p{Cc}&&[^\\r\\n\\t]]", "").strip();
        if (text.isBlank()) return failed(Outcome.EMPTY_DOCUMENT, attempts);
        int end = text.offsetByCodePoints(0, Math.min(MAX_PASSAGE_CHARS, text.codePointCount(0, text.length())));
        return new Result(Outcome.FETCHED, locator, title, text.substring(0, end), attempts);
    }

    private static Outcome httpFailure(int status) {
        return switch (status) {
            case 401, 403 -> Outcome.AUTH_OR_ACCESS;
            case 404, 410 -> Outcome.NOT_FOUND;
            case 408, 504 -> Outcome.TIMEOUT;
            case 429 -> Outcome.RATE_LIMIT;
            default -> status >= 200 && status < 300 ? null : Outcome.HTTP_ERROR;
        };
    }

    private static Result failed(Outcome outcome, int attempts) {
        return new Result(outcome, null, null, null, attempts);
    }

    // The checked addresses are returned directly to OkHttp's connect path. TLS still uses the original hostname.
    static List<InetAddress> publicAddresses(List<InetAddress> addresses) throws UnknownHostException {
        if (addresses.isEmpty() || addresses.stream().anyMatch(RequestedSourcePageReader::restrictedAddress)) {
            throw new BlockedAddressException();
        }
        return List.copyOf(addresses);
    }

    private static boolean restrictedAddress(InetAddress address) {
        if (address.isAnyLocalAddress() || address.isLoopbackAddress() || address.isLinkLocalAddress()
                || address.isSiteLocalAddress() || address.isMulticastAddress()) return true;
        byte[] bytes = address.getAddress();
        int first = bytes[0] & 255;
        int second = bytes[1] & 255;
        int third = bytes[2] & 255;
        if (bytes.length == 4) {
            return first == 0 || first >= 224 || (first == 100 && second >= 64 && second <= 127)
                    || (first == 192 && second == 0 && (third == 0 || third == 2))
                    || (first == 192 && second == 88 && third == 99)
                    || (first == 198 && (second == 18 || second == 19 || second == 51 && third == 100))
                    || (first == 203 && second == 0 && third == 113);
        }
        return (first & 0xe0) != 0x20 || (first == 0x20 && second == 0x02)
                || (first == 0x20 && second == 0x01 && (third <= 1 || (third == 0x0d && (bytes[3] & 255) == 0xb8)));
    }

    private static final class BlockedAddressException extends UnknownHostException {
        private BlockedAddressException() { super("non_public_destination"); }
    }
}
