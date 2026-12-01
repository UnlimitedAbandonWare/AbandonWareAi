package com.example.lms.service.rag.fusion;

import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.net.URI;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Canonical dedupe key for a retrieved document URL. URL variants of the same
 * document (utm_* / fbclid / gclid tracking params, http vs https, leading
 * "www.", trailing slashes, #fragment, host case, query order) collapse to a
 * single key so hybrid merge spends top-k slots on distinct documents.
 * Input without a usable URL falls back to a stable text hash.
 */
public final class UrlCanonicalKey {

    private UrlCanonicalKey() {
    }

    private static final Set<String> TRACKING_PARAMS = Set.of(
            "fbclid", "gclid", "dclid", "msclkid", "gbraid", "wbraid",
            "mc_cid", "mc_eid", "igshid", "yclid", "twclid", "spm",
            "ref_src", "ref_url", "_hsenc", "_hsmi", "_openstat",
            "hsctatracking", "vero_id", "wickedid", "li_fat_id",
            "s_cid", "oly_enc_id", "oly_anon_id", "zanpid", "si");

    // First metadata key holding a URL-looking value wins ("source" included;
    // non-URL values like provider names are rejected by looksLikeUrl).
    private static final List<String> URL_METADATA_KEYS = List.of(
            "url", "uri", "sourceurl", "source_url", "link", "href",
            "canonical", "permalink", "source");

    /**
     * Canonical key for a URL string: "url:host[:port]/path[?sorted params]".
     * Non-URL input (or unparseable) yields "txt:&lt;sha256&gt;"; null/blank
     * yields "".
     */
    public static String of(String raw) {
        if (raw == null) {
            return "";
        }
        String s = raw.trim();
        if (s.isEmpty()) {
            return "";
        }
        if (!looksLikeUrl(s)) {
            return "txt:" + sha256Hex(s);
        }
        try {
            URI uri = new URI(s.contains("://") ? s : "https://" + s);
            String host = uri.getHost();
            if (host == null) {
                return "txt:" + sha256Hex(s);
            }
            host = host.toLowerCase(Locale.ROOT);
            if (host.startsWith("www.")) {
                host = host.substring(4);
            }
            StringBuilder key = new StringBuilder("url:").append(host);
            if (uri.getPort() >= 0) {
                key.append(':').append(uri.getPort());
            }
            String path = uri.getRawPath();
            if (path != null) {
                while (path.endsWith("/")) {
                    path = path.substring(0, path.length() - 1);
                }
                key.append(path);
            }
            String query = canonicalQuery(uri.getRawQuery());
            if (query != null && !query.isEmpty()) {
                key.append('?').append(query);
            }
            return key.toString();
        } catch (Exception e) {
            return "txt:" + sha256Hex(s);
        }
    }

    /** Key for a retrieved Content: URL metadata when URL-like, else text hash. */
    public static String ofContent(Content c) {
        if (c == null) {
            return "";
        }
        TextSegment seg = c.textSegment();
        if (seg != null && seg.metadata() != null) {
            for (String key : URL_METADATA_KEYS) {
                try {
                    String v = seg.metadata().getString(key);
                    if (v != null && looksLikeUrl(v.trim())) {
                        return of(v);
                    }
                } catch (Exception ignore) {
                    // fail-soft: try next metadata key
                System.getLogger(UrlCanonicalKey.class.getName()).log(System.Logger.Level.DEBUG,"url metadata key read failed; trying next key",ignore);}
            }
        }
        String text = (seg != null && seg.text() != null) ? seg.text() : String.valueOf(c);
        return "txt:" + sha256Hex(text);
    }

    /**
     * Order-preserving dedupe set: first Content per canonical key wins.
     * Usable wherever a Set&lt;Content&gt; merge previously relied on
     * Content.equals; addAll dispatches through the overridden add.
     */
    public static LinkedHashSet<Content> newContentDedupeSet() {
        return new LinkedHashSet<Content>() {
            private static final long serialVersionUID = 1L;
            private final Set<String> seen = new HashSet<>();

            @Override
            public boolean add(Content c) {
                if (c == null || !seen.add(ofContent(c))) {
                    return false;
                }
                return super.add(c);
            }
        };
    }

    private static boolean looksLikeUrl(String s) {
        int schemeEnd = s.indexOf("://");
        if (schemeEnd > 0 && schemeEnd <= 10) {
            return s.substring(0, schemeEnd).matches("[a-zA-Z][a-zA-Z0-9+.-]*");
        }
        if (s.indexOf(' ') >= 0 || s.indexOf('\t') >= 0 || s.indexOf('\n') >= 0) {
            return false;
        }
        int end = s.length();
        for (char stop : new char[] { '/', '?', '#', ':' }) {
            int i = s.indexOf(stop);
            if (i >= 0 && i < end) {
                end = i;
            }
        }
        String hostPart = s.substring(0, end);
        int dot = hostPart.lastIndexOf('.');
        return dot > 0
                && dot < hostPart.length() - 2
                && hostPart.matches("[a-zA-Z0-9.-]+")
                && hostPart.substring(dot + 1).matches("[a-zA-Z]{2,}");
    }

    private static String canonicalQuery(String rawQuery) {
        if (rawQuery == null || rawQuery.isEmpty()) {
            return null;
        }
        List<String> kept = new ArrayList<>();
        for (String pair : rawQuery.split("&")) {
            if (pair.isEmpty()) {
                continue;
            }
            int eq = pair.indexOf('=');
            String name = (eq >= 0) ? pair.substring(0, eq) : pair;
            String lower = name.toLowerCase(Locale.ROOT);
            if (lower.startsWith("utm_") || TRACKING_PARAMS.contains(lower)) {
                continue;
            }
            kept.add(lower + ((eq >= 0) ? pair.substring(eq) : ""));
        }
        if (kept.isEmpty()) {
            return null;
        }
        Collections.sort(kept);
        return String.join("&", kept);
    }

    private static String sha256Hex(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] d = md.digest(s.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(d.length * 2);
            for (byte b : d) {
                sb.append(Character.forDigit((b >> 4) & 0xF, 16));
                sb.append(Character.forDigit(b & 0xF, 16));
            }
            return sb.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            return Integer.toHexString(s.hashCode());
        }
    }
}
