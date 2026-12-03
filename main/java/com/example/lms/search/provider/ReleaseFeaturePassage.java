package com.example.lms.search.provider;

import com.example.lms.service.rag.RagEvidenceAttributionService;

import java.text.BreakIterator;
import java.util.Locale;
import java.util.Set;
import java.util.regex.MatchResult;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

/** Retains a complete, status-bearing passage from a single release document. */
public final class ReleaseFeaturePassage {
    private static final Pattern RELEASE_NOTES = Pattern.compile(
            "(?iu)\\brelease[-_/ ]+notes\\b|\\bchangelog\\b|릴리스\\s*노트");
    private static final Pattern RELEASE_ANNOUNCEMENT = Pattern.compile("(?iu)is[-_ ]now[-_ ]available|정식\\s*출시");
    private static final Pattern READY = Pattern.compile(
            "(?iu)\\b(?:production[- ]ready|generally available)\\b|정식\\s*(?:지원|전환)");
    private static final Pattern PREVIEW = Pattern.compile(
            "(?iu)\\b(?:experimental|preview|beta|early access)\\b|실험적|프리뷰|베타");
    private static final Pattern TERM = Pattern.compile("[\\p{L}]{5,}");
    private static final Set<String> GENERAL_TERMS = Set.of("available", "release", "production", "preview",
            "experimental", "version", "features", "latest", "support", "ready", "includes", "software");

    private ReleaseFeaturePassage() { }

    public static boolean requestsReleaseNotes(String query) {
        return query != null && RELEASE_NOTES.matcher(query).find();
    }

    public static boolean isReleaseDocument(String locator) {
        return requestsReleaseNotes(locator) || locator != null && RELEASE_ANNOUNCEMENT.matcher(locator).find();
    }

    public static String select(String text, String relatedText) {
        if (text == null || text.isBlank()) return "";
        var topics = relatedText == null ? Set.<String>of() : TERM.matcher(relatedText.toLowerCase(Locale.ROOT)).results()
                .map(MatchResult::group).filter(word -> !GENERAL_TERMS.contains(word)).collect(Collectors.toSet());
        if (relatedText != null && topics.isEmpty()) return "";

        var boundaries = BreakIterator.getSentenceInstance(Locale.ROOT);
        boundaries.setText(text);
        String preview = "";
        int start = boundaries.first();
        for (int end = boundaries.next(); end != BreakIterator.DONE; end = boundaries.next()) {
            String sentence = text.substring(start, end).strip();
            start = end;
            // The prompt keeps the last 255 characters. A complete sentence must fit.
            if (sentence.length() < 40 || sentence.length() > 235 || !sentence.matches("(?s).*[.!?。！？]$")
                    || sentence.contains("…") || sentence.contains("...")) continue;
            if (!sentence.equals(RagEvidenceAttributionService.stripEvidenceDirectives(sentence))) continue;
            if (!topics.isEmpty() && TERM.matcher(sentence.toLowerCase(Locale.ROOT)).results()
                    .map(MatchResult::group).noneMatch(topics::contains)) continue;
            if (READY.matcher(sentence).find()) return sentence;
            if (preview.isEmpty() && PREVIEW.matcher(sentence).find()) preview = sentence;
        }
        return preview;
    }
}
