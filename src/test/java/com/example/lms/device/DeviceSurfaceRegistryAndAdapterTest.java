package com.example.lms.device;

import com.example.lms.dto.ChatRequestDto;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.mock.web.MockHttpServletRequest;

import java.util.List;
import java.util.Map;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Focused contract tests for {@link DeviceSurfaceRegistry} request resolution and
 * {@link DeviceSurfaceAdapter} inbound/outbound defaults across the five bundled surfaces.
 */
class DeviceSurfaceRegistryAndAdapterTest {

    private final DeviceSurfaceRegistry registry = DeviceSurfaceRegistry.defaultRegistry();

    // ---------- registry composition ----------

    @Test
    void defaultRegistryOrdersAllFiveAdaptersByPriority() {
        assertEquals(List.of(
                        "meta-rayban-display",
                        "smartphone-dabark",
                        "even-g2",
                        "wearable-generic",
                        "web-chat"),
                registry.adapters().stream().map(a -> a.profile().surfaceId()).toList());
    }

    @Test
    void emptyDiscoveredAdapterListFallsBackToBundledDefaults() {
        DeviceSurfaceRegistry fallback = new DeviceSurfaceRegistry(List.of());
        assertEquals(5, fallback.adapters().size());
        assertTrue(fallback.findById("web-chat").isPresent());
    }

    @Test
    void findByIdNormalizesCaseAndWhitespace() {
        assertEquals("meta-rayban-display",
                registry.findById("  Meta-RayBan-Display ").orElseThrow().profile().surfaceId());
        assertTrue(registry.findById("WEB-CHAT").isPresent());
        assertTrue(registry.findById("missing-surface").isEmpty());
        assertTrue(registry.findById(null).isEmpty());
    }

    @Test
    void lowerPriorityNumberWinsAndTiesBreakBySurfaceId() {
        DeviceSurfaceRegistry custom = new DeviceSurfaceRegistry(List.of(
                stubAdapter("zz-tie", 10),
                stubAdapter("aa-tie", 10),
                stubAdapter("mm-first", 5)));
        assertEquals(List.of("mm-first", "aa-tie", "zz-tie"),
                custom.adapters().stream().map(a -> a.profile().surfaceId()).toList());
        // every stub matches -> the sorted head wins
        assertEquals("mm-first",
                custom.resolve(new MockHttpServletRequest()).profile().surfaceId());

        DeviceSurfaceRegistry tied = new DeviceSurfaceRegistry(List.of(
                stubAdapter("zz-tie", 10),
                stubAdapter("aa-tie", 10)));
        assertEquals("aa-tie",
                tied.resolve(new MockHttpServletRequest()).profile().surfaceId());
    }

    // ---------- resolve() signal precedence ----------

    @Test
    void explicitHeaderIdWinsOverPathSignal() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRequestURI("/api/display/conversate");
        request.addHeader(DeviceSurfaceSupport.SURFACE_HEADER, " EVEN-G2 ");
        assertEquals("even-g2", registry.resolve(request).profile().surfaceId());
    }

    @Test
    void headerTakesPrecedenceOverSurfaceParameter() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setParameter("surface", "dabark");
        request.addHeader(DeviceSurfaceSupport.SURFACE_HEADER, "even-g2");
        assertEquals("even-g2", registry.resolve(request).profile().surfaceId());
    }

    @Test
    void surfaceParameterIsUsedWhenHeaderAbsent() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setParameter("surface", "dabark");
        assertEquals("smartphone-dabark", registry.resolve(request).profile().surfaceId());
    }

    @ParameterizedTest(name = "alias {0} -> {1}")
    @MethodSource("explicitAliases")
    void explicitAliasesResolveThroughAdapterMatch(String alias, String expectedId) {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.addHeader(DeviceSurfaceSupport.SURFACE_HEADER, alias);
        assertEquals(expectedId, registry.resolve(request).profile().surfaceId());
    }

    private static Stream<Arguments> explicitAliases() {
        return Stream.of(
                Arguments.of("chat", "web-chat"),
                Arguments.of("web", "web-chat"),
                Arguments.of("mrbd", "meta-rayban-display"),
                Arguments.of("meta-display", "meta-rayban-display"),
                Arguments.of("dabark", "smartphone-dabark"),
                Arguments.of("smartphone", "smartphone-dabark"),
                Arguments.of("g2", "even-g2"),
                Arguments.of("wearable", "wearable-generic"),
                Arguments.of("ai-glasses", "wearable-generic"));
    }

    @ParameterizedTest(name = "{0} -> {1}")
    @MethodSource("pathSignals")
    void pathSignalsResolveToMatchingAdapter(String uri, String expectedId) {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRequestURI(uri);
        assertEquals(expectedId, registry.resolve(request).profile().surfaceId());
    }

    private static Stream<Arguments> pathSignals() {
        return Stream.of(
                Arguments.of("/api/display/conversate", "meta-rayban-display"),
                Arguments.of("/api/meta/status", "meta-rayban-display"),
                Arguments.of("/api/public/g2/events", "even-g2"),
                Arguments.of("/api/chat", "web-chat"),
                Arguments.of("/api/chat/sync", "web-chat"),
                Arguments.of("/chat", "web-chat"),
                Arguments.of("/api/unrelated", "web-chat"));
    }

    @Test
    void nativeSyncAttributeRoutesChatRequestToEvenG2() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRequestURI("/api/chat");
        request.setAttribute(DeviceSurfaceSupport.NATIVE_ATTR, Boolean.TRUE);
        assertEquals("even-g2", registry.resolve(request).profile().surfaceId());
    }

    @Test
    void dabarkAgentHeaderRoutesToSmartphone() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRequestURI("/api/chat");
        request.addHeader(DeviceSurfaceSupport.AGENT_HEADER, "DaBark");
        assertEquals("smartphone-dabark", registry.resolve(request).profile().surfaceId());
    }

    @Test
    void unmatchedUnknownExplicitAndNullRequestsFallBackToWebChat() {
        assertEquals("web-chat",
                registry.resolve(new MockHttpServletRequest()).profile().surfaceId());

        MockHttpServletRequest unknown = new MockHttpServletRequest();
        unknown.addHeader(DeviceSurfaceSupport.SURFACE_HEADER, "unknown-surface");
        assertEquals("web-chat", registry.resolve(unknown).profile().surfaceId());

        assertEquals("web-chat", registry.resolve(null).profile().surfaceId());
    }

    // ---------- adaptInboundRequest ----------

    @ParameterizedTest(name = "{0} inbound -> short+RAG")
    @MethodSource("compactDisplayAdapters")
    void compactDisplaysDefaultInboundToShortAndRag(DeviceSurfaceAdapter adapter) {
        ChatRequestDto inbound = new ChatRequestDto();
        adapter.adaptInboundRequest(inbound);
        assertEquals(Boolean.TRUE, inbound.getUseRag());
        assertEquals("short", inbound.getResponseLength());
    }

    private static Stream<Arguments> compactDisplayAdapters() {
        return Stream.of(
                Arguments.of(new MetaRaybanDisplaySurfaceAdapter()),
                Arguments.of(new EvenG2SurfaceAdapter()));
    }

    @ParameterizedTest(name = "{0} inbound -> standard+RAG")
    @MethodSource("roomierAdapters")
    void roomierSurfacesDefaultInboundToStandardAndRag(DeviceSurfaceAdapter adapter) {
        ChatRequestDto inbound = new ChatRequestDto();
        adapter.adaptInboundRequest(inbound);
        assertEquals(Boolean.TRUE, inbound.getUseRag());
        assertEquals("standard", inbound.getResponseLength());
    }

    private static Stream<Arguments> roomierAdapters() {
        return Stream.of(
                Arguments.of(new SmartphoneDabarkSurfaceAdapter()),
                Arguments.of(new GenericWearableSurfaceAdapter()),
                Arguments.of(new WebChatSurfaceAdapter()));
    }

    @Test
    void adaptInboundPreservesCallerSuppliedValues() {
        ChatRequestDto inbound = new ChatRequestDto();
        inbound.setUseRag(Boolean.FALSE);
        inbound.setResponseLength("long");
        new EvenG2SurfaceAdapter().adaptInboundRequest(inbound);
        assertEquals(Boolean.FALSE, inbound.getUseRag());
        assertEquals("long", inbound.getResponseLength());
    }

    @Test
    void adaptInboundTreatsBlankLengthAsUnsetAndNullAsNull() {
        ChatRequestDto inbound = new ChatRequestDto();
        inbound.setResponseLength("   ");
        new MetaRaybanDisplaySurfaceAdapter().adaptInboundRequest(inbound);
        assertEquals("short", inbound.getResponseLength());

        assertNull(new EvenG2SurfaceAdapter().adaptInboundRequest(null));
    }

    // ---------- adaptOutboundText ----------

    @ParameterizedTest(name = "{0} strips URLs")
    @MethodSource("zeroUrlAdapters")
    void zeroUrlSurfacesStripUrlsDomainsAndCitationMarkers(DeviceSurfaceAdapter adapter) {
        String raw = "핵심 답입니다. 자세한 내용은 https://example.com/docs [1] 그리고 example.org 참고.";
        String out = adapter.adaptOutboundText(raw);
        assertFalse(out.contains("http"), out);
        assertFalse(out.contains("example.com"), out);
        assertFalse(out.contains("example.org"), out);
        assertFalse(out.contains("[1]"), out);
        assertFalse(out.isBlank());
    }

    private static Stream<Arguments> zeroUrlAdapters() {
        return Stream.of(
                Arguments.of(new MetaRaybanDisplaySurfaceAdapter()),
                Arguments.of(new EvenG2SurfaceAdapter()),
                Arguments.of(new GenericWearableSurfaceAdapter()));
    }

    @ParameterizedTest(name = "{0} bounds output to {1} chars / {2} lines")
    @MethodSource("boundedAdapters")
    void zeroUrlSurfacesBoundOutputToCharAndLineBudget(
            DeviceSurfaceAdapter adapter, int maxChars, int maxLines) {
        String raw = "완결된 문장입니다. ".repeat(120);
        String out = adapter.adaptOutboundText(raw);
        assertFalse(out.isBlank());
        assertTrue(out.codePointCount(0, out.length()) <= maxChars,
                () -> "codepoints=" + out.codePointCount(0, out.length()));
        assertTrue(out.lines().count() <= maxLines, () -> "lines=" + out.lines().count());
    }

    private static Stream<Arguments> boundedAdapters() {
        return Stream.of(
                Arguments.of(new MetaRaybanDisplaySurfaceAdapter(), 280, 8),
                Arguments.of(new EvenG2SurfaceAdapter(), 250, 10),
                Arguments.of(new GenericWearableSurfaceAdapter(), 400, 12));
    }

    @Test
    void webChatOutboundKeepsTextAndUrlsIntact() {
        WebChatSurfaceAdapter adapter = new WebChatSurfaceAdapter();
        assertEquals("keep https://example.com link",
                adapter.adaptOutboundText("  keep https://example.com link  "));
        assertEquals("", adapter.adaptOutboundText(null));
        assertEquals("", adapter.adaptOutboundText("   "));
    }

    @Test
    void dabarkOutboundKeepsUrlsButTruncatesBeyond1600Chars() {
        SmartphoneDabarkSurfaceAdapter adapter = new SmartphoneDabarkSurfaceAdapter();
        String withUrl = "링크 https://example.com 유지";
        assertEquals(withUrl, adapter.adaptOutboundText(withUrl));

        String out = adapter.adaptOutboundText("가".repeat(2000));
        assertTrue(out.endsWith("..."));
        assertTrue(out.length() <= 1600, "length=" + out.length());
        assertTrue(out.startsWith("가가"));
    }

    @Test
    void nonG2ZeroUrlAdaptersPreserveJavaIdentifiersAndReach12LinesWhileAssistDisplayResolvesMrbd() {
        String twelveLinesWithCode = java.util.stream.IntStream.rangeClosed(1, 12)
                .mapToObj(i -> "Line " + i + ": Objects.equals(a, b) via https://example.com/doc [1]")
                .collect(java.util.stream.Collectors.joining("\n"));
        String genericOut = new GenericWearableSurfaceAdapter().adaptOutboundText(twelveLinesWithCode);
        assertFalse(genericOut.contains("https://"));
        assertFalse(genericOut.contains("example.com"));
        assertFalse(genericOut.contains("[1]"));
        assertTrue(genericOut.contains("Objects.equals(a, b)"), genericOut);
        assertEquals(12, genericOut.lines().count(), "Generic wearable must reach 12 lines instead of G2's 10-line cap");

        MockHttpServletRequest assistReq = new MockHttpServletRequest("POST", "/api/assist/display/input");
        assertEquals(DeviceSurfaceKind.META_RAYBAN_DISPLAY,
                DeviceSurfaceRegistry.defaultRegistry().resolve(assistReq).profile().kind());
    }

    // ---------- profile contract ----------

    @Test
    void profilesExposeRedactedUnmodifiablePublicMaps() {
        DeviceSurfaceProfile meta = new MetaRaybanDisplaySurfaceAdapter().profile();
        Map<String, Object> view = meta.toPublicMap();
        assertEquals("meta-rayban-display", view.get("surfaceId"));
        assertEquals("meta-rayban-display", view.get("kind"));
        assertEquals(Boolean.FALSE, view.get("allowUrls"));
        assertEquals(280, view.get("maxPreferredChars"));
        assertThrows(UnsupportedOperationException.class, () -> view.put("injected", true));
        assertFalse(view.keySet().stream()
                .map(String::toLowerCase)
                .anyMatch(k -> k.contains("token") || k.contains("secret") || k.contains("key")));
    }

    @Test
    void surfaceKindLookupMatchesIdAndEnumName() {
        assertEquals(DeviceSurfaceKind.EVEN_G2, DeviceSurfaceKind.fromId("even-g2").orElseThrow());
        assertEquals(DeviceSurfaceKind.EVEN_G2, DeviceSurfaceKind.fromId("EVEN_G2").orElseThrow());
        assertTrue(DeviceSurfaceKind.fromId("not-a-surface").isEmpty());
        assertTrue(DeviceSurfaceKind.fromId(null).isEmpty());
    }

    @Test
    void gatewayPublicCatalogExposesCanonicalRedactedHubLinks() {
        DeviceSurfaceGatewayService gateway = new DeviceSurfaceGatewayService();
        Map<String, Object> catalog = gateway.publicCatalog();
        assertEquals("awx.device-surfaces.v1", catalog.get("schemaVersion"));
        assertEquals("/chat", catalog.get("primaryEndpoint"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> links = (List<Map<String, Object>>) catalog.get("hubLinks");
        assertEquals(11, links.size());
        List<String> ids = links.stream().map(m -> String.valueOf(m.get("id"))).toList();
        assertTrue(ids.containsAll(List.of(
                "mrbd-fold6-main",
                "mrbd-lens-settings",
                "fold6-companion",
                "mrbd-receiver-preview",
                "mrbd-conversate",
                "even-g2-connect",
                "even-g2-test",
                "even-g2-hub",
                "even-g2-draft",
                "dabark-voice",
                "services-overview")));
        for (Map<String, Object> link : links) {
            String href = String.valueOf(link.get("href"));
            assertTrue(href.startsWith("/"), "Same-origin path expected: " + href);
            assertFalse(String.valueOf(link.get("implementationState")).isBlank());
            assertFalse(link.keySet().stream()
                    .map(String::toLowerCase)
                    .anyMatch(k -> k.contains("token") || k.contains("secret") || k.contains("key")));
        }
    }

    // ---------- helpers ----------

    private static DeviceSurfaceAdapter stubAdapter(String surfaceId, int priority) {
        DeviceSurfaceProfile profile = new DeviceSurfaceProfile(
                surfaceId, DeviceSurfaceKind.WEARABLE_GENERIC, surfaceId, "test", "/test",
                false, false, false, false, false, false, false, 0, 0, List.of());
        return new DeviceSurfaceAdapter() {
            @Override
            public DeviceSurfaceProfile profile() {
                return profile;
            }

            @Override
            public int priority() {
                return priority;
            }

            @Override
            public boolean matches(HttpServletRequest request, String explicitSurfaceId) {
                return true;
            }
        };
    }
}
