package com.example.lms.assist;

import java.text.Normalizer;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * Local cue-kind classifier for the Talk Cue Lane (spec:
 * docs/research/TALK-CUE-LANE-SPEC-20261018.md). Pure function: clock and
 * shown-state are injected, no static mutable state, not a Spring bean.
 * Input is a final utterance already admitted by ConversateQuestionPolicy.
 * Priority ANSWER > TERM > NEXT; one cue at a time; same-kind cooldown 8s.
 */
public final class ConversateCueKind {
    public enum Kind { ANSWER, TERM, NEXT, NONE }

    public static final int MIN_QUESTION_CHARS = 6;
    public static final long KIND_COOLDOWN_MS = 8000;
    public static final long TERM_REPEAT_MS = 600000;
    public static final long NEXT_GAP_MS = 6000;
    public static final int NEXT_MIN_FINALS = 3;
    /** A pause this long means the conversation ended; NEXT no longer applies. */
    public static final long NEXT_SILENCE_LIMIT_MS = 30000;

    // Aliases of ConversateQuestionPolicy's patterns — single source; recompiling forks the judgment.
    static final Pattern QUESTION = ConversateQuestionPolicy.QUESTION;
    static final Pattern BACKCHANNEL = ConversateQuestionPolicy.ACKNOWLEDGEMENT;
    private static final Pattern ACRONYM = Pattern.compile("\\b[A-Z][A-Z0-9]{1,9}\\b");

    private ConversateCueKind() {}

    /**
     * @param text final utterance text (partial utterances are filtered upstream)
     * @param recentFinals recent final utterances, oldest first, excluding {@code text}
     * @param lastShownByKind last show time (ms) per kind; read-only here
     * @param seenTerms term -> last show time (ms); read-only here
     * @param nowMs injected clock
     * @param gapSinceLastFinalMs silence since the previous final utterance
     */
    public static Kind classify(String text, List<String> recentFinals,
                                Map<Kind, Long> lastShownByKind, Map<String, Long> seenTerms,
                                long nowMs, long gapSinceLastFinalMs) {
        if (text == null) return Kind.NONE;
        String t = Normalizer.normalize(text, Normalizer.Form.NFC).strip().replaceAll("\\s+", " ");
        if (t.isEmpty() || BACKCHANNEL.matcher(t).matches()) return Kind.NONE;
        if (recentFinals == null) recentFinals = List.of();
        if (lastShownByKind == null) lastShownByKind = Map.of();
        if (seenTerms == null) seenTerms = Map.of();

        Kind candidate;
        if (QUESTION.matcher(t).find()) {
            candidate = t.length() >= MIN_QUESTION_CHARS ? Kind.ANSWER : Kind.NONE;
        } else {
            String term = firstAcronym(t);
            if (term != null && !shownWithin(seenTerms.get(term), nowMs, TERM_REPEAT_MS)) {
                candidate = Kind.TERM;
            } else if (sameTopicChain(t, recentFinals)
                    && gapSinceLastFinalMs >= NEXT_GAP_MS && gapSinceLastFinalMs < NEXT_SILENCE_LIMIT_MS) {
                candidate = Kind.NEXT;
            } else {
                candidate = Kind.NONE;
            }
        }
        if (candidate != Kind.NONE && shownWithin(lastShownByKind.get(candidate), nowMs, KIND_COOLDOWN_MS)) {
            return Kind.NONE;
        }
        return candidate;
    }

    private static String firstAcronym(String t) {
        var m = ACRONYM.matcher(t);
        return m.find() ? m.group() : null;
    }

    /** The last NEXT_MIN_FINALS finals (recent tail + current text) share one topic. */
    private static boolean sameTopicChain(String text, List<String> recentFinals) {
        var tail = recentFinals.stream().filter(s -> s != null)
                .filter(s -> !s.startsWith("[assistant cue]") && !s.startsWith("[User-selected TXT background;"))
                .toList();
        if (tail.size() < NEXT_MIN_FINALS - 1) return false;
        String prior = tail.get(tail.size() - 1).strip();
        if (prior.isEmpty() || ConversateQuestionPolicy.lexicalTopicShift(text, prior, false)) return false;
        for (int i = tail.size() - 2, lo = tail.size() - (NEXT_MIN_FINALS - 1); i >= lo; i--) {
            String cur = tail.get(i).strip(), next = tail.get(i + 1).strip();
            if (cur.isEmpty() || next.isEmpty() || ConversateQuestionPolicy.lexicalTopicShift(next, cur, false)) {
                return false;
            }
        }
        return true;
    }

    private static boolean shownWithin(Long lastMs, long nowMs, long window) {
        return lastMs != null && nowMs - lastMs < window;
    }
}
