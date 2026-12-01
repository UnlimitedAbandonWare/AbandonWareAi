package com.example.lms.g2.agent;

/**
 * t369u contract (Grok, 2026-11-10 KST): one piece of evidence for an Even Realities G2 agent answer.
 * source = "web" (Brave via the configured provider) or "graph" (graph RAG). Never carries secrets.
 */
public record G2Evidence(String source, String title, String url, String snippet, double score) {
    public G2Evidence {
        source = source == null ? "unknown" : source;
        title = title == null ? "" : title;
        url = url == null ? "" : url;
        snippet = snippet == null ? "" : snippet;
    }
}