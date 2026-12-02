package com.example.lms.llm;

import java.net.URI;
import java.util.List;

/**
 * Normalizes OpenAI-compatible base URLs.
 *
 * <p>Preserves provider and reverse-proxy prefixes. Host-only compatibility
 * endpoints retain the established /v1 default; known endpoint suffixes are removed.</p>
 */
public final class OpenAiCompatBaseUrl {

    private OpenAiCompatBaseUrl() {
    }

    public static boolean isRetiredGroq(String route, String provider, String baseUrl) {
        if ("groq".equalsIgnoreCase(provider == null ? null : provider.strip())) return true;
        if (route != null) {
            String key = route.strip().toLowerCase(java.util.Locale.ROOT);
            if (key.startsWith("llmrouter.")) key = key.substring("llmrouter.".length());
            if ("api3".equals(key) || "groq-gate".equals(key) || "groq".equals(key)
                    || key.startsWith("groq:") || key.startsWith("groq/")) return true;
        }
        if (baseUrl == null) return false;
        try {
            String host = URI.create(baseUrl.strip()).getHost();
            if (host == null) return false;
            host = host.toLowerCase(java.util.Locale.ROOT);
            if (host.endsWith(".")) host = host.substring(0, host.length() - 1);
            return "groq.com".equals(host) || host.endsWith(".groq.com");
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    /**
     * @return sanitized baseUrl or empty string if input is null/blank
     */
    public static String sanitize(String baseUrl) {
        if (baseUrl == null) {
            return "";
        }
        String s = baseUrl.trim();
        if (s.isEmpty()) {
            return "";
        }
        if (isRetiredGroq(null, null, s)) throw new IllegalArgumentException("provider_retired");

        try {
            URI uri = URI.create(s);
            if (!("http".equalsIgnoreCase(uri.getScheme()) || "https".equalsIgnoreCase(uri.getScheme()))
                    || uri.getHost() == null || uri.getRawUserInfo() != null
                    || uri.getRawQuery() != null || uri.getRawFragment() != null) {
                throw new IllegalArgumentException();
            }
            String path = uri.getRawPath();
            while (path.endsWith("/")) path = path.substring(0, path.length() - 1);
            for (String suffix : List.of("/chat/completions", "/responses", "/embeddings", "/completions")) {
                if (path.endsWith(suffix)) {
                    path = path.substring(0, path.length() - suffix.length());
                    break;
                }
            }
            if (path.isEmpty()) path = "/v1";
            return uri.getScheme() + "://" + uri.getRawAuthority() + path;
        } catch (IllegalArgumentException invalid) {
            // Do not echo a URL that may contain credentials or private query values.
            throw new IllegalArgumentException("invalid_openai_compatible_base_url");
        }
    }
}
