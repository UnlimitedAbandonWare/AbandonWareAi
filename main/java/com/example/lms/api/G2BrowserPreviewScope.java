package com.example.lms.api;

import com.example.lms.api.even.G2OwnerTokenIngress;
import jakarta.servlet.http.HttpServletRequest;

/** A public preview selector only narrows the existing request identity. */
final class G2BrowserPreviewScope {
    static final String HEADER = "X-Awx-Chat-Surface";
    static final String VALUE = "g2-preview";
    private static final String PREFIX = VALUE + ":";

    private G2BrowserPreviewScope() {}

    static boolean requested(HttpServletRequest request, String path) {
        return VALUE.equals(request.getHeader(HEADER)) && ("/api/chat/stream".equals(path)
                || (G2OwnerTokenIngress.PATH.equals(path) && G2OwnerTokenIngress.verifiedCredentialId(request) == null));
    }

    static String ownerKey(String clientOwnerKey) {
        return PREFIX + clientOwnerKey;
    }

    static boolean owns(String ownerKey) {
        return ownerKey != null && ownerKey.startsWith(PREFIX);
    }
}
