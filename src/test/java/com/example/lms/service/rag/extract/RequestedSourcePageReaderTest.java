package com.example.lms.service.rag.extract;

import static org.junit.jupiter.api.Assertions.*;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.URI;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import java.util.zip.GZIPOutputStream;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Protocol;
import okhttp3.Response;
import okhttp3.ResponseBody;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class RequestedSourcePageReaderTest {
    @Test
    void versionedMethodSelectsPublisherDetailBeforeTheSummaryIsClipped() throws IOException {
        String query = "Java 17 Stream.toList()가 돌려준 객체의 변경 제약을 공식 문서에서 확인해 줘.";
        var url = URI.create("https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/stream/Stream.html");
        var source = RequestedSourceUrl.verificationSource(query);
        assertNotNull(source);
        assertTrue(source.matches(url.toString()));
        String detail = RequestedSourceUrl.requestedDetail(url, query);
        assertEquals("toList()", detail);
        var page = "<main>" + "x".repeat(13000) + "<section class='detail' id='toList()'>"
                + "<div class='member-signature'><span class='element-name'>toList</span></div>"
                + "<div class='block'>Synthetic declaration.</div></section></main>";
        var reader = htmlFixture(page, true);
        assertTrue(reader.read(url, 2000, detail).passage().contains("Synthetic declaration."));
        assertEquals("count()", RequestedSourceUrl.requestedDetail(url, query.replace("toList", "count")));
        assertNull(RequestedSourceUrl.verificationSource(query + " Java 21과 비교해."));
        assertNull(RequestedSourceUrl.verificationSource(query + " IntStream.sum()도 확인해."));
        assertNull(RequestedSourceUrl.verificationSource(query.replace("Stream", "ThirdPartyStream")));
        assertNull(RequestedSourceUrl.verificationSource(query.replace("공식 문서", "메모")));
        assertNull(RequestedSourceUrl.verificationSource(query + " https://example.org/"));
        assertNotNull(RequestedSourceUrl.verificationSource(query.replace("Stream.toList", "IntStream.sum")));
    }

    @Test
    void directReadSelectsOnlyTheRequestedClassAndAffirmativeSingleLocator() {
        URI source = URI.create("https://docs.example.org/api/List.html");
        String question = source + " 이 문서의 List.copyOf 설명을 직접 읽어 줘.";
        assertEquals(source, RequestedSourceUrl.fromQuery(question));
        assertEquals("copyOf", RequestedSourceUrl.requestedMember(source, question));
        assertNull(RequestedSourceUrl.requestedMember(source, question.replace("List.copyOf", "Set.copyOf")));
        assertNull(RequestedSourceUrl.fromQuery(question.replace("읽어 줘", "읽지 마세요")));
        assertNull(RequestedSourceUrl.fromQuery(source + " 이 문서의 List.copyOf 설명을 언급했어요."));
        assertNull(RequestedSourceUrl.fromQuery(question + " https://docs.example.org/api/Set.html"));
    }

    @Test
    void explicitSignatureMustIdentifyOneVisibleDeclarationBeforeClipping() throws IOException {
        URI source = URI.create("https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/Deque.html");
        String detail = "<section class='detail' id='offerLast(E)'><div class='member-signature'>"
                + "<span class='element-name'>offerLast</span></div><div class='block'>Appends once.</div></section>";
        String data = "<main>Summary for offerLast() " + "x".repeat(13000) + detail + "</main>";
        String question = " 이 공식 문서에서 Deque.offerLast의 반환값을 확인해 줘.";
        String missing = RequestedSourceUrl.requestedDetail(source, source + "#offerLast()" + question);
        assertEquals("offerLast()", missing);
        assertNull(htmlFixture(data, false).read(source, 1000, missing).passage());
        String exact = RequestedSourceUrl.requestedDetail(source, source + "#offerLast%28E%29" + question);
        assertEquals("offerLast(E)", exact);
        assertEquals("offerLast", RequestedSourceUrl.requestedDetail(source, source + question));
        assertNull(htmlFixture(data.replace("<main>", "<main hidden>"), false)
                .read(source, 1000, "offerLast(E)").passage());
        assertNull(htmlFixture(data.replace(detail, detail + detail), false)
                .read(source, 1000, "offerLast(E)").passage());
        var overloaded = data.replace(detail, detail + detail.replace("Last(E)", "Last()").replace("once", "twice"));
        assertEquals("offerLast Appends once.",
                htmlFixture(overloaded, true).read(source, 1000, exact).passage());
        assertNull(fixture(200, "text/plain", "offerLast(E) returns true", new AtomicReference<>())
                .read(source, 1000, "offerLast(E)").passage());
    }

    @Test
    void uniqueVisibleMethodDetailPrecedesClippingButAmbiguousMethodsKeepTheDefaultWindow() throws IOException {
        URI source = URI.create("https://docs.example.org/api/Buffer.html");
        String prefix = "<main>Summary reset " + "x".repeat(13000);
        String detail = "<section class='detail' id='reset(int)'><div class='member-signature'>"
                + "<span class='element-name'>reset</span></div><div class='block'>Clears buffered data.</div></section>";
        var reader = htmlFixture(prefix + detail + "</main>", true);
        assertEquals(12000, reader.read(source, 1000).passage().length());
        assertEquals("reset Clears buffered data.", reader.read(source, 1000, "reset").passage());
        String overloaded = prefix + detail + detail.replace("reset(int)", "reset(long)") + "</main>";
        assertFalse(htmlFixture(overloaded, false).read(source, 1000, "reset").passage().contains("Clears"));
        String hidden = prefix + "<div hidden>" + detail + "</div></main>";
        assertFalse(htmlFixture(hidden, false).read(source, 1000, "reset").passage().contains("Clears"));
    }

    @Test
    void selectsTheExplicitGithubRepositoryInAKoreanFollowUp() {
        String repository = "https://github.com/example/project";
        String request = " 저장소 링크를 참고해서 공개 구조와 확인 가능한 한계를 구분해 설명해 줘.";
        assertEquals(URI.create(repository), RequestedSourceUrl.fromQuery("그리고 " + repository + request));
        assertEquals(URI.create(repository), RequestedSourceUrl.fromQuery(repository + request));
        assertEquals(URI.create(repository), RequestedSourceUrl.fromQuery("read " + repository));
        assertNull(RequestedSourceUrl.fromQuery("그리고 " + repository + " 저장소 링크를 참고하지 말고 설명해 줘."));
        assertNull(RequestedSourceUrl.fromQuery("그리고 https://example.org/docs" + request));
        assertNull(RequestedSourceUrl.fromQuery("그리고 " + repository + " https://github.com/example/other" + request));
    }

    @Test
    void selectsASingleExplicitOriginalForAKoreanQuestion() {
        String source = "https://spring.io/blog/2025/06/19/spring-boot-3-3-13-available-now/";
        String question = "Spring Boot 3.3.x 오픈소스 지원을 마무리한 릴리스 버전과 그 발표에서 권장한 업그레이드 라인을 알려 주세요.";
        assertEquals(URI.create(source), RequestedSourceUrl.fromQuery(
                source + " 원문을 참고해서 다음 질문에 답해 줘. " + question));
        assertNull(RequestedSourceUrl.fromQuery(source + " 원문을 참고하지 말고 다음 질문에 답해 줘. " + question));
        assertNull(RequestedSourceUrl.fromQuery(source + " 원문을 참고해서 다음 질문에 답해 줘. " + question
                + " https://example.org/second"));
        assertNull(RequestedSourceUrl.fromQuery(source + "https://example.org/second"
                + " 원문을 참고해서 다음 질문에 답해 줘. " + question));
        assertNull(RequestedSourceUrl.fromQuery(source + " 원문을 참고해서 다음 질문에 답해 줘. ..."));
        assertNull(RequestedSourceUrl.fromQuery("http://localhost/private 원문을 참고해서 다음 질문에 답해 줘. " + question));
        assertNull(RequestedSourceUrl.fromQuery("링크가 이거야. " + source
                + " 원문을 참고해서 다음 질문에 답해 줘. " + question));
    }

    @Test
    void selectsATrailingUrlWhenTheQuestionExplicitlyRequestsThatOriginal() {
        String nasa = "https://spaceplace.nasa.gov/blue-sky/en/";
        String request = "NASA Space Place의 공식 글에서 하늘이 파란 이유를 찾아 한국어로 설명하고 ";
        assertEquals(URI.create(nasa), RequestedSourceUrl.fromQuery(request + "이 원문을 인용해 줘. " + nasa));
        assertEquals(URI.create("https://example.org/article"), RequestedSourceUrl.fromQuery(
                "핵심 주장을 정리하고 이 원문을 본문에 인용해 주세요. https://example.org/article"));
        assertNull(RequestedSourceUrl.fromQuery(request + "이 원문을 인용하지 말아 줘. " + nasa));
        assertNull(RequestedSourceUrl.fromQuery("이 링크를 열지 말고 이 원문을 인용해 줘. " + nasa));
        assertNull(RequestedSourceUrl.fromQuery("예전에 본 원문 주소가 이거야. " + nasa));
        assertNull(RequestedSourceUrl.fromQuery(request + "이 원문을 인용해 줘. " + nasa + " https://example.org/other"));
        assertNull(RequestedSourceUrl.fromQuery("이 원문을 인용해 줘. http://localhost/article"));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "외부 사이트에 접속하지 말고",
            "그 웹페이지에 접근하지 마세요.",
            "그 링크에서 문서를 가져오지 말고"
    })
    void respectsExplicitAccessDenialBeforeATrailingCitationRequest(String denial) {
        assertNull(RequestedSourceUrl.fromQuery(denial + " 이 원문을 인용해 줘. https://example.org/article"));
    }

    @Test
    void readsRepositoryDefaultReadmeAndBindsItsActualLocator() {
        var seen = new AtomicReference<String>();
        var reader = fixture(200, "application/json", """
                {"name":"README.md","encoding":"base64","content":"RmFjdHVhbCBib2R5Lg==",
                 "html_url":"https://github.com/example/project/blob/trunk/README.md"}
                """, seen);
        var result = reader.read(URI.create("https://github.com/example/project"), 1000);
        assertEquals("https://api.github.com/repos/example/project/readme", seen.get());
        assertEquals(RequestedSourcePageReader.Outcome.FETCHED, result.outcome());
        assertEquals("https://github.com/example/project/blob/trunk/README.md", result.locator().toString());
        assertEquals("Factual body.", result.passage());
    }

    @Test
    void readsTheSelectedBlobAsRawTextAndCitesTheBlob() {
        var seen = new AtomicReference<String>();
        var locator = URI.create("https://github.com/example/project/blob/release/guide/Notes.md");
        var result = fixture(200, "text/plain", "# Original notes\nOriginal wording.", seen).read(locator, 1000);
        assertEquals("https://raw.githubusercontent.com/example/project/release/guide/Notes.md", seen.get());
        assertEquals(locator, result.locator());
        assertEquals("# Original notes\nOriginal wording.", result.passage());
    }

    @Test
    void extractsTheVisibleOfficialDocumentAndRetainsItsLocator() {
        var locator = URI.create("https://docs.example.org/guide");
        var result = fixture(200, "text/html", """
                <title>Official guide</title><nav>Navigation</nav>
                <main><article><h1>Guide</h1><p>Bound fact.</p><p hidden>Hidden data.</p></article></main>
                """, new AtomicReference<>()).read(locator, 1000);
        assertEquals(locator, result.locator());
        assertEquals("Official guide", result.title());
        assertEquals("Guide Bound fact.", result.passage());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void extractsFactsFromLargerHtmlWithinItsMediaBudget(boolean compressed) throws IOException {
        var locator = URI.create("https://docs.example.org/spring-release");
        String html = "<title></title><meta name='og:title' content='Spring Boot 3.3.13'><script>" + "x".repeat(396_000)
                + "</script><main><article><h1>Spring Boot 3.3.13</h1><time>June 19, 2025</time>"
                + "<p>Upgrade to Spring Boot 3.4.x or 3.5.x.</p></article></main>";

        var result = htmlFixture(html, compressed).read(locator, 1000);

        assertEquals(RequestedSourcePageReader.Outcome.FETCHED, result.outcome());
        assertEquals(locator, result.locator());
        assertEquals("Spring Boot 3.3.13", result.title());
        assertEquals("Spring Boot 3.3.13 June 19, 2025 Upgrade to Spring Boot 3.4.x or 3.5.x.", result.passage());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void rejectsHtmlBeyondTheWireOrDecodedBudget(boolean compressed) throws IOException {
        String html = "<main>This prefix must never become evidence.</main><script>" + "x".repeat(512 * 1024)
                + "</script>";

        var result = htmlFixture(html, compressed).read(URI.create("https://docs.example.org/guide"), 1000);

        assertEquals(RequestedSourcePageReader.Outcome.RESPONSE_TOO_LARGE, result.outcome());
        assertNull(result.locator());
        assertNull(result.passage());
        assertEquals(1, result.attempts());
    }

    @Test
    void rejectsAnAmbiguousListOfContentEncodings() {
        var client = new OkHttpClient.Builder().addInterceptor(chain -> new Response.Builder()
                .request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
                .header("Content-Type", "text/html")
                .addHeader("Content-Encoding", "br").addHeader("Content-Encoding", "identity")
                .body(ResponseBody.create("<main>Ambiguous encoding.</main>", MediaType.get("text/html")))
                .build()).build();

        var result = new RequestedSourcePageReader(client).read(URI.create("https://docs.example.org/guide"), 1000);

        assertEquals(RequestedSourcePageReader.Outcome.UNSUPPORTED_CONTENT, result.outcome());
        assertNull(result.locator());
        assertNull(result.passage());
    }

    @Test
    void failuresNeverReturnEvidence() {
        var locator = URI.create("https://docs.example.org/guide");
        for (var entry : List.of(401, 403, 404, 429)) {
            var result = fixture(entry, "text/plain", "secondary page", new AtomicReference<>()).read(locator, 1000);
            assertNotEquals(RequestedSourcePageReader.Outcome.FETCHED, result.outcome());
            assertNull(result.passage());
            assertEquals(1, result.attempts());
        }
        var oversized = fixture(200, "text/plain", "a".repeat(256 * 1024 + 1), new AtomicReference<>()).read(locator, 1000);
        assertEquals(RequestedSourcePageReader.Outcome.RESPONSE_TOO_LARGE, oversized.outcome());
    }

    @Test
    void validatesTheAddressesGivenToTheConnectionAndRestrictsRedirects() throws Exception {
        var publicIp = InetAddress.getByAddress(new byte[]{8, 8, 8, 8});
        assertEquals(List.of(publicIp), RequestedSourcePageReader.publicAddresses(List.of(publicIp)));
        assertThrows(UnknownHostException.class, () -> RequestedSourcePageReader.publicAddresses(
                List.of(publicIp, InetAddress.getLoopbackAddress())));
        URI original = URI.create("https://docs.example.org/guide");
        assertEquals(URI.create("https://docs.example.org/guide/"), RequestedSourcePageReader.redirectTarget(original, "/guide/"));
        assertNull(RequestedSourcePageReader.redirectTarget(original, "https://example.net/other"));
        assertNull(RequestedSourcePageReader.redirectTarget(original, "http://docs.example.org/guide"));
    }

    private static RequestedSourcePageReader fixture(int status, String type, String body, AtomicReference<String> seen) {
        return fixture(status, type, body.getBytes(StandardCharsets.UTF_8), null, seen);
    }

    private static RequestedSourcePageReader htmlFixture(String html, boolean compressed) throws IOException {
        byte[] body = html.getBytes(StandardCharsets.UTF_8);
        if (!compressed) return fixture(200, "text/html", body, null, new AtomicReference<>());
        var output = new ByteArrayOutputStream();
        try (var gzip = new GZIPOutputStream(output)) {
            gzip.write(body);
        }
        return fixture(200, "text/html", output.toByteArray(), "gzip", new AtomicReference<>());
    }

    private static RequestedSourcePageReader fixture(int status, String type, byte[] body, String contentEncoding,
            AtomicReference<String> seen) {
        var client = new OkHttpClient.Builder().addInterceptor(chain -> {
            seen.set(chain.request().url().toString());
            var builder = new Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                    .code(status).message("fixture").header("Content-Type", type)
                    .body(ResponseBody.create(body, MediaType.get(type)));
            if (contentEncoding != null) builder.header("Content-Encoding", contentEncoding);
            return builder.build();
        }).build();
        return new RequestedSourcePageReader(client);
    }
}
