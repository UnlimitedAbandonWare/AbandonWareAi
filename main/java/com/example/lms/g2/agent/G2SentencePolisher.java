package com.example.lms.g2.agent;

import com.example.lms.display.g2.G2TextLayout;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Conservative, thread-safe G2 output correction without provider calls.
 * <p>The existing formatter owns sanitizing, physical wrapping and sentence-boundary fitting.
 * Rules only change whitespace, adjacent repetition and terminal punctuation, never names or facts.</p>
 */
public final class G2SentencePolisher {
    private static final Logger log = LoggerFactory.getLogger(G2SentencePolisher.class);
    private static final Pattern SPACE = Pattern.compile("\\s+", Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern UNIT_SPACE = Pattern.compile(
            "(?<=\\d)\\h+(?=(?:kg|km|cm|mm|mL|ml|MHz|GHz|GB|MB|%|도|개|원|명|분|초)(?![A-Za-z]))");
    private static final Pattern SENTENCE_BREAK = Pattern.compile("(?<=[.!?。！？])\\s+");
    // Java regex matches supplementary characters by codepoint rather than isolated surrogate halves.
    private static final Pattern SUPPLEMENTARY_EMOJI = Pattern.compile("[\\x{1F000}-\\x{1FAFF}]");
    private static final Pattern TERMINAL = Pattern.compile("[.!?。！？…][\\\"'’”)]*$");

    private G2SentencePolisher() {}

    /**
     * Format using the existing G2 layout and optional deterministic correction.
     * @param answer nullable model text; no new text is generated
     * @param mode off/shadow/on, with unknown or null modes treated as shadow
     * @param maxChars codepoint ceiling, with nonpositive values using the existing default
     * @param maxLines line ceiling, clamped by the existing formatter
     * @return formatted text; shadow/off are byte-identical to the existing formatter
     */
    public static String format(String answer, String mode, int maxChars, int maxLines) {
        String baseline = G2CitationFormatter.format(answer, List.of(), maxChars, maxLines);
        String selected = mode == null ? "shadow" : mode.strip().toLowerCase(Locale.ROOT);
        if ("off".equals(selected) || baseline.isBlank()) return baseline;
        // Sanitize before joining lines so source blocks never become answer prose.
        String clean = G2CitationFormatter.format(SUPPLEMENTARY_EMOJI.matcher(answer).replaceAll(""), List.of(),
                Math.max(G2CitationFormatter.DEFAULT_MAX_CHARS, answer.length()), G2CitationFormatter.MAX_LINES);
        String candidate = correct(clean);
        String polished = G2CitationFormatter.format(candidate, List.of(), maxChars, maxLines);
        if (!polished.isBlank() && !TERMINAL.matcher(polished).find())
            polished = markClipped(polished, maxChars);
        if (!"on".equals(selected)) {
            log.debug("[AWX][g2-polish] mode=shadow changed={} beforeChars={} afterChars={}",
                    !baseline.equals(polished), baseline.length(), polished.length());
            return baseline;
        }
        return polished;
    }

    private static String correct(String text) {
        String joined = UNIT_SPACE.matcher(SPACE.matcher(text).replaceAll(" ").strip()).replaceAll("");
        var sentences = new ArrayList<String>();
        for (String sentence : SENTENCE_BREAK.split(joined)) {
            if (sentences.isEmpty() || !sentences.get(sentences.size() - 1).equals(sentence))
                sentences.add(sentence);
        }
        String result = String.join(" ", sentences);
        // A visible fragment stays visibly incomplete; never invent its missing words.
        if (!result.isBlank() && !TERMINAL.matcher(result).find())
            result += result.endsWith("요") || result.endsWith("다") || result.endsWith("죠") ? "." : "…";
        return result;
    }

    private static String markClipped(String text, int maxChars) {
        int cap = maxChars > 0 ? maxChars : G2CitationFormatter.DEFAULT_MAX_CHARS;
        int columns = G2TextLayout.Spec.g2().columns();
        String kept = text.stripTrailing();
        while (!kept.isEmpty() && (kept.codePointCount(0, kept.length()) + 1 > cap
                || G2TextLayout.textUnits(kept.substring(kept.lastIndexOf('\n') + 1)) + 1 > columns))
            kept = kept.substring(0, kept.offsetByCodePoints(kept.length(), -1)).stripTrailing();
        return kept + "…";
    }
}
