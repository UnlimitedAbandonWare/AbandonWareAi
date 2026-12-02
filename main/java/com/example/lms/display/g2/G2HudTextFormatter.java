package com.example.lms.display.g2;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * G2HudTextFormatter -- LLM answer -> ultra-concise HUD text for the
 * Even Realities G2 (576x288 mono-green Micro-LED). The built-in font has no
 * emoji glyphs (they render as [ ] boxes) and the narrow FOV makes URLs,
 * markdown links and long sentences actively harm readability, so answers are
 * stripped to flat plain text before layout. Pure functions, JDK only, not a
 * bean. Line wrap/pagination stays in G2TextLayout (single owner); this class
 * only produces the clean input string.
 */
public final class G2HudTextFormatter {

    private G2HudTextFormatter() {}

    /** Returned when filtering leaves nothing displayable. */
    public static final String DEFAULT_TEXT = "No displayable text.";
    /** Ultra-concise cap: at most this many sentences are kept. */
    public static final int MAX_SENTENCES = 3;
    /** Hard code-point cap on the returned HUD text. */
    public static final int MAX_CHARS = 140;

    // [text](url) -> text, ![alt](url) -> alt. Runs before bare-URL removal.
    private static final Pattern RE_MD_LINK =
            Pattern.compile("!?\\[([^\\]]*)\\]\\([^)]*\\)");
    // <http://...> autolinks carry no HUD value.
    private static final Pattern RE_AUTOLINK =
            Pattern.compile("(?i)<\\s*(?:https?://|www\\.)[^>]*>");
    // Bare URL token; trailing sentence punctuation is re-attached by
    // removeUrls() via RE_URL_TAIL instead of being eaten with the URL.
    private static final Pattern RE_URL =
            Pattern.compile("(?i)(?:https?://|www\\.)\\S+");
    private static final Pattern RE_URL_TAIL =
            Pattern.compile("[.,!?;:'\")\\]}]+$");
    // Emoji + pictographs: supplementary-plane surrogate pairs (covers flags,
    // skin tones, tag sequences), BMP misc symbols/dingbats plus the common
    // emoji-presentation singles, VS-15/16, ZWJ, keycap mark, and any leftover
    // unpaired surrogate that could never render.
    private static final Pattern RE_EMOJI = Pattern.compile(
            "[\\uD83C-\\uDBFF][\\uDC00-\\uDFFF]" +
            "|[\\u2600-\\u27BF]" +
            "|[\\u00A9\\u00AE\\u203C\\u2049\\u2122\\u2139\\u2194-\\u2199" +
            "\\u21A9-\\u21AA\\u231A-\\u231B\\u2328\\u23CF\\u23E9-\\u23F3" +
            "\\u23F8-\\u23FA\\u24C2\\u25AA-\\u25FE\\u2934-\\u2935" +
            "\\u2B05-\\u2B07\\u2B1B-\\u2B1C\\u2B50\\u2B55\\u3030\\u303D" +
            "\\u3297\\u3299\\uFE00-\\uFE0F]" +
            "|[\\u200D\\u20E3]" +
            "|[\\uD800-\\uDFFF]");
    // Fenced code block (content dropped) or a lone backtick.
    private static final Pattern RE_MD_FENCE =
            Pattern.compile("```[\\s\\S]*?```|`");
    // Line-leading markdown: ATX '#', blockquote '>', list bullet/number.
    private static final Pattern RE_MD_LINE_PREFIX = Pattern.compile(
            "(?m)^\\s*(?:#{1,6}\\s+|>+\\s?|(?:[-*+]|\\d+[.)])\\s+)");
    // Emphasis/strike markers and stray brackets left after link handling.
    private static final Pattern RE_MD_NOISE = Pattern.compile("[*_~\\[\\]]+");
    private static final Pattern RE_TABLE_PIPE = Pattern.compile("\\|");
    // Sentence boundaries: same terminator set as G2TextLayout.RE_HINT_SENTENCES,
    // but CJK terminators need no trailing-space check (CJK sentences are
    // unspaced) while ASCII .!? keeps the \s|$ guard to protect "1.2"-style
    // decimals. Trailing terminator-less fragment is the second alternative.
    private static final Pattern RE_SENTENCE = Pattern.compile(
            "[^.!?\\u3002\\uFF01\\uFF1F]+(?:[\\u3002\\uFF01\\uFF1F]+|[.!?]+(?:\\s|$))" +
            "|[^.!?\\u3002\\uFF01\\uFF1F]+$");
    // Floating punctuation left behind by URL/emoji removal ("word .").
    private static final Pattern RE_FLOAT_PUNCT =
            Pattern.compile("\\s+([.!?,;:\\u3002\\uFF01\\uFF1F])");
    private static final Pattern NON_WS =
            Pattern.compile("\\S", Pattern.UNICODE_CHARACTER_CLASS);

    /**
     * Clean an LLM answer for the G2 HUD: drop emoji, URLs and markdown noise,
     * collapse whitespace to one line, keep at most MAX_SENTENCES sentences and
     * MAX_CHARS code points. Returns DEFAULT_TEXT when nothing displayable
     * remains (null, blank, emoji-only or URL-only input).
     */
    public static String cleanForHud(String text) {
        if (text == null || !NON_WS.matcher(text).find()) return DEFAULT_TEXT;
        String s = G2TextLayout.clean(text);              // NFC + CRLF -> LF
        s = RE_MD_FENCE.matcher(s).replaceAll(" ");
        s = RE_MD_LINK.matcher(s).replaceAll("$1");
        s = RE_AUTOLINK.matcher(s).replaceAll(" ");
        s = removeUrls(s);
        s = RE_MD_LINE_PREFIX.matcher(s).replaceAll("");
        s = RE_TABLE_PIPE.matcher(s).replaceAll(" ");
        s = RE_MD_NOISE.matcher(s).replaceAll("");
        s = RE_EMOJI.matcher(s).replaceAll("");
        s = s.replaceAll("\\s+", " ").strip();
        s = RE_FLOAT_PUNCT.matcher(s).replaceAll("$1");
        if (s.isEmpty()) return DEFAULT_TEXT;
        s = compress(s);
        return s.isEmpty() ? DEFAULT_TEXT : s;
    }

    // Drop each URL token but give trailing sentence punctuation back to the
    // sentence ("see https://x/a." -> "see ." -> later "see.").
    private static String removeUrls(String s) {
        Matcher m = RE_URL.matcher(s);
        StringBuffer sb = new StringBuffer();
        while (m.find()) {
            Matcher tail = RE_URL_TAIL.matcher(m.group());
            m.appendReplacement(sb, Matcher.quoteReplacement(
                    tail.find() ? " " + tail.group() : " "));
        }
        m.appendTail(sb);
        return sb.toString();
    }

    // Keep whole sentences until MAX_SENTENCES or the MAX_CHARS budget runs out;
    // a first sentence that alone overflows falls back to a hard code-point cap.
    private static String compress(String s) {
        Matcher m = RE_SENTENCE.matcher(s);
        StringBuilder acc = new StringBuilder();
        int kept = 0;
        while (m.find() && kept < MAX_SENTENCES) {
            String sent = m.group().strip();
            if (sent.isEmpty()) continue;
            int need = sent.length() + (acc.length() > 0 ? 1 : 0);
            if (acc.length() + need > MAX_CHARS) break;
            if (acc.length() > 0) acc.append(' ');
            acc.append(sent);
            kept++;
        }
        String out = acc.length() > 0 ? acc.toString() : s;
        return G2TextLayout.capChars(out, MAX_CHARS);
    }
}
