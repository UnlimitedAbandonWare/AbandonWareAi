package com.example.lms.device;

import com.example.lms.g2.agent.G2CitationFormatter;
import jakarta.servlet.http.HttpServletRequest;

import java.util.List;
import java.util.Locale;

/**
 * Shared request-matching and bounded display formatting helpers across all DeviceSurfaceAdapter implementations.
 */
final class DeviceSurfaceSupport {
    static final String SURFACE_HEADER = "X-Awx-Surface";
    static final String AGENT_HEADER = "X-OpenClaw-Agent-Id";
    static final String NATIVE_ATTR = "com.example.lms.api.NativeSyncChatRepresentation.requested";

    private DeviceSurfaceSupport() {
    }

    static String explicitSurfaceId(HttpServletRequest request) {
        if (request == null) {
            return "";
        }
        String header = request.getHeader(SURFACE_HEADER);
        if (header != null && !header.isBlank()) {
            return normalizeId(header);
        }
        String param = request.getParameter("surface");
        return param == null ? "" : normalizeId(param);
    }

    static String normalizeId(String raw) {
        return raw == null ? "" : raw.trim().toLowerCase(Locale.ROOT);
    }

    static String servletPath(HttpServletRequest request) {
        if (request == null) {
            return "";
        }
        String uri = request.getRequestURI();
        return uri == null ? "" : uri.trim().toLowerCase(Locale.ROOT);
    }

    private static final java.util.regex.Pattern RE_MD_LINK =
            java.util.regex.Pattern.compile("!?\\[([^\\]]*)\\]\\([^)]*\\)");
    private static final java.util.regex.Pattern RE_AUTOLINK =
            java.util.regex.Pattern.compile("(?i)<\\s*(?:[a-z][a-z0-9+.-]*://|mailto:|tel:|www\\.)[^>]*>");
    private static final java.util.regex.Pattern RE_URL =
            java.util.regex.Pattern.compile("(?i)(?:[a-z][a-z0-9+.-]*://|mailto:|tel:|www\\.)\\S*");
    private static final java.util.regex.Pattern RE_TLD_DOMAIN = java.util.regex.Pattern.compile(
            "(?iu)(?<![\\p{L}\\p{N}_.-])(?:[\\p{L}\\p{N}](?:[\\p{L}\\p{N}-]*[\\p{L}\\p{N}])?\\.)+"
                    + "(?:com|org|net|edu|gov|mil|int|io|ai|kr|co|dev|app|gg|me|info|biz|xyz|tech|cloud|uk|jp|de|fr|ca|au|us)"
                    + "(?![\\p{L}\\p{N}_-])(?::\\d{1,5})?(?:[/#?]\\S*)?");
    private static final java.util.regex.Pattern RE_CITE_MARK =
            java.util.regex.Pattern.compile("\\[\\d{1,3}\\]|【\\d{1,3}】");
    private static final java.util.regex.Pattern RE_INLINE_SOURCE = java.util.regex.Pattern.compile(
            "(?im)^\\s*(?:출처|참조|sources?|references?)\\s*[:：].*$");
    private static final java.util.regex.Pattern RE_FLOAT_PUNCT =
            java.util.regex.Pattern.compile("[ \\t]+([.!?,;:\\u3002\\uFF01\\uFF1F])");

    static String formatForProfile(String rawAnswer, DeviceSurfaceProfile profile) {
        if (rawAnswer == null) {
            return "";
        }
        String text = rawAnswer.strip();
        if (text.isEmpty() || profile == null) {
            return text;
        }
        if (profile.kind() == DeviceSurfaceKind.EVEN_G2
                && !profile.allowUrls() && profile.maxPreferredChars() > 0 && profile.maxPreferredLines() > 0) {
            return G2CitationFormatter.format(text, List.of(),
                    profile.maxPreferredChars(), profile.maxPreferredLines());
        }
        if (!profile.allowUrls()) {
            text = stripZeroUrlTokensPreservingCode(text);
        }
        text = clampLines(text, profile.maxPreferredLines());
        text = clampCodePoints(text, profile.maxPreferredChars());
        return text;
    }

    private static String stripZeroUrlTokensPreservingCode(String input) {
        String s = input.replace("\r\n", "\n").replace('\r', '\n');
        s = RE_MD_LINK.matcher(s).replaceAll("$1");
        s = RE_AUTOLINK.matcher(s).replaceAll(" ");
        s = RE_URL.matcher(s).replaceAll("");
        s = RE_TLD_DOMAIN.matcher(s).replaceAll("");
        s = RE_CITE_MARK.matcher(s).replaceAll("");
        s = RE_INLINE_SOURCE.matcher(s).replaceAll("");
        s = RE_FLOAT_PUNCT.matcher(s).replaceAll("$1");
        java.util.List<String> kept = new java.util.ArrayList<>();
        boolean inFence = false;
        for (String line : s.split("\n", -1)) {
            String trimmed = line.strip();
            if (trimmed.startsWith("```")) {
                inFence = !inFence;
                kept.add(trimmed);
                continue;
            }
            String cleaned = inFence ? line.stripTrailing() : line.replaceAll("[ \\t]{2,}", " ").strip();
            if (!cleaned.isEmpty()) {
                kept.add(cleaned);
            }
        }
        return String.join("\n", kept).strip();
    }

    static String clampLines(String text, int maxLines) {
        if (text == null || text.isEmpty() || maxLines <= 0) {
            return text == null ? "" : text;
        }
        String[] lines = text.replace("\r\n", "\n").replace('\r', '\n').split("\n", -1);
        if (lines.length <= maxLines) {
            return text;
        }
        return String.join("\n", java.util.Arrays.copyOf(lines, maxLines)).stripTrailing();
    }

    static String clampCodePoints(String text, int maxChars) {
        if (text == null || text.isEmpty() || maxChars <= 0) {
            return text == null ? "" : text;
        }
        int cpCount = text.codePointCount(0, text.length());
        if (cpCount <= maxChars) {
            return text;
        }
        int keepCp = Math.max(1, maxChars - 3);
        int endIdx = text.offsetByCodePoints(0, Math.min(keepCp, cpCount));
        return text.substring(0, endIdx).stripTrailing() + "...";
    }
}
