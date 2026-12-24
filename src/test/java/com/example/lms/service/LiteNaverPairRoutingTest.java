package com.example.lms.service;

import com.example.lms.search.TraceStore;
import com.example.lms.service.search.NaverCredentialBridge;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.test.util.ReflectionTestUtils;

import java.net.URI;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;

class LiteNaverPairRoutingTest {
    private static final Set<String> HUB_HEADERS = Set.of("X-NCP-APIGW-API-KEY-ID", "X-NCP-APIGW-API-KEY");
    private static final Set<String> LEGACY_HEADERS = Set.of("X-Naver-Client-Id", "X-Naver-Client-Secret");

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void autoPrefersCompleteHubPairWithTheHubPathAndHeaders() {
        assertRoute(service("auto", "hub-id", "hub-secret", "legacy-id", "legacy-secret"),
                true, "/search/v1/webkr", HUB_HEADERS);
    }

    @Test
    void eitherMissingHubHalfLetsAutoUseACompleteLegacyPair() {
        assertRoute(service("auto", "hub-id", "", "legacy-id", "legacy-secret"),
                false, "/v1/search/webkr.json", LEGACY_HEADERS);
        assertRoute(service("auto", "", "hub-secret", "legacy-id", "legacy-secret"),
                false, "/v1/search/webkr.json", LEGACY_HEADERS);
    }

    @Test
    void forcedLegacyUsesLegacyPathAndHeadersEvenWithACompleteHubPair() {
        assertRoute(service("openapi", "hub-id", "hub-secret", "legacy-id", "legacy-secret"),
                false, "/v1/search/webkr.json", LEGACY_HEADERS);
    }

    @Test
    void forcedHubCannotBorrowFromACompleteLegacyPair() {
        assertDisabled(service("apihub", "hub-id", "", "legacy-id", "legacy-secret"),
                true, "missing_naver_apihub_credentials");
        assertDisabled(service("apihub", "", "hub-secret", "legacy-id", "legacy-secret"),
                true, "missing_naver_apihub_credentials");
    }

    @Test
    void forcedLegacyCannotBorrowFromACompleteHubPair() {
        assertDisabled(service("openapi", "hub-id", "hub-secret", "legacy-id", ""),
                false, "missing_naver_client_credentials");
        assertDisabled(service("openapi", "hub-id", "hub-secret", "", "legacy-secret"),
                false, "missing_naver_client_credentials");
    }

    @Test
    void autoCannotCombineHalvesAcrossCredentialFamilies() {
        assertDisabled(service("auto", "hub-id", "", "", "legacy-secret"),
                false, "missing_naver_client_credentials");
        assertDisabled(service("auto", "", "hub-secret", "legacy-id", ""),
                false, "missing_naver_client_credentials");
    }

    private static NaverSearchService service(String mode, String hubId, String hubSecret,
            String legacyId, String legacySecret) {
        var naver = mock(NaverSearchService.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(naver, "searchProvider", mode);
        ReflectionTestUtils.setField(naver, "apiHubClientId", hubId);
        ReflectionTestUtils.setField(naver, "apiHubClientSecret", hubSecret);
        ReflectionTestUtils.setField(naver, "apiHubBaseUrl", "https://naver-hub.invalid");
        ReflectionTestUtils.setField(naver, "openApiBaseUrl", "https://naver-legacy.invalid");
        ReflectionTestUtils.setField(naver, "keyCursor", new AtomicLong());
        var legacyPairs = NaverCredentialBridge.bridgeClientCredentials(legacyId, legacySecret).isEmpty()
                ? List.of() : List.of(new NaverCredentialBridge.Credential(legacyId, legacySecret));
        ReflectionTestUtils.setField(naver, "naverKeys", legacyPairs);
        return naver;
    }

    private static void assertRoute(NaverSearchService naver, boolean hub, String path, Set<String> names) {
        assertEquals(hub, Boolean.TRUE.equals(ReflectionTestUtils.invokeMethod(naver, "useApiHub")));
        assertTrue(Boolean.TRUE.equals(ReflectionTestUtils.invokeMethod(naver, "hasCreds")));
        assertEquals(path, ((URI) ReflectionTestUtils.invokeMethod(naver, "buildWebkrUri", "fixture", 2)).getPath());
        NaverCredentialBridge.Credential credential = ReflectionTestUtils.invokeMethod(naver, "nextKey");
        assertNotNull(credential);
        var headers = new HttpHeaders();
        HUB_HEADERS.forEach(name -> headers.add(name, "fixture"));
        LEGACY_HEADERS.forEach(name -> headers.add(name, "fixture"));
        ReflectionTestUtils.invokeMethod(naver, "applySearchHeaders", headers, credential);
        assertEquals(names, headers.keySet());
    }

    private static void assertDisabled(NaverSearchService naver, boolean hub, String reason) {
        assertEquals(hub, Boolean.TRUE.equals(ReflectionTestUtils.invokeMethod(naver, "useApiHub")));
        assertFalse(Boolean.TRUE.equals(ReflectionTestUtils.invokeMethod(naver, "hasCreds")));
        assertEquals(reason, TraceStore.get("web.naver.disabledReason"));
        assertNull(ReflectionTestUtils.invokeMethod(naver, "nextKey"));
    }
}
