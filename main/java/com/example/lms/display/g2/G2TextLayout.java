package com.example.lms.display.g2;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * G2TextLayout -- JVM port of main/resources/static/assets/g2-display/g2-text-budget.js
 * (SINGLE OWNER of G2 text layout). Constants/rules SSOT stays in the JS module:
 * edit values there, mirror them here, lock parity via G2TextLayoutTest vectors.
 * Pure functions, no state, JDK only (java.text.Normalizer + regex). Not a bean.
 * Line refs (":NN") point into g2-text-budget.js.
 */
public final class G2TextLayout {

    private G2TextLayout() {}

    /** Hardware + margin constants -- mirror of G2/MARGINS (g2-text-budget.js:19-36). */
    private static final class G2 {
        static final int WIDTH_PX = 576;
        static final int HEIGHT_PX = 288;
        static final int LINE_PITCH_PX = 27;      // pretext measureTextWrap: height = lines * 27
        static final int STATUS_ROW_PX = 27;      // one text line reserved for status (hint n/m)
        static final int PAD_X = 16;
        static final int PAD_Y = 12;
        static final int STATUS_LINES = 1;
        static final int TRANSCRIPT_MIN_LINES = 2;
        static final int TRANSCRIPT_MAX_LINES = 4;
        static final int HINT_MAX_PAGES = 64;
        static final int HINT_CHARS_MAX = 520;
        static final int CONVERSATION_CHARS_MAX = 520;
        static final int NARROW_UNIT_PX = 12;     // conservative advance for a 1-unit glyph
        private G2() {}
    }

    /** Resolved display spec -- mirror of spec() (g2-text-budget.js:204-218). */
    public record Spec(int widthPx, int heightPx, int padX, int padY, int statusPx,
                       int linePitchPx, int columns, int totalLines,
                       int transcriptMinLines, int transcriptMaxLines,
                       int hintMaxPages, int hintCharsMax, int conversationCharsMax) {
        public static Spec g2() {
            int usablePx = G2.HEIGHT_PX - 2 * G2.PAD_Y - G2.STATUS_LINES * G2.STATUS_ROW_PX;
            int totalLines = Math.max(1, usablePx / G2.LINE_PITCH_PX);
            int usableWidthPx = G2.WIDTH_PX - 2 * G2.PAD_X;
            int columns = usableWidthPx / G2.NARROW_UNIT_PX;
            return new Spec(G2.WIDTH_PX, G2.HEIGHT_PX, G2.PAD_X, G2.PAD_Y,
                    G2.STATUS_LINES * G2.STATUS_ROW_PX, G2.LINE_PITCH_PX,
                    columns, totalLines,
                    G2.TRANSCRIPT_MIN_LINES, G2.TRANSCRIPT_MAX_LINES,
                    G2.HINT_MAX_PAGES, G2.HINT_CHARS_MAX, G2.CONVERSATION_CHARS_MAX);
        }
    }

    // ---- Meta-parity contract (g2-text-budget.js:136-139, same fixtures) ----
    private static final Pattern RE_SENTENCE =
            Pattern.compile("^[^.!?\u3002\uFF01\uFF1F]{0,240}?[.!?\u3002\uFF01\uFF1F](?:\\s+|$)");
    private static final Pattern RE_COMMA =
            Pattern.compile("^[^,]{1,120}?,\\s*");
    private static final Pattern RE_WORD =
            Pattern.compile("^\\S+\\s+");
    private static final Pattern RE_HINT_SENTENCES =
            Pattern.compile("[^.!?\u3002\uFF01\uFF1F]+[.!?\u3002\uFF01\uFF1F]+(?:\\s|$)|[^.!?\u3002\uFF01\uFF1F]+$");
    private static final Pattern NON_WS =
            Pattern.compile("\\S", Pattern.UNICODE_CHARACTER_CLASS);

    // g2-text-budget.js:38-47 -- wcwidth-style column cost:
    // tab=4, control/combining=0, wide(CJK/fullwidth)=2, else 1.
    public static int widthUnits(int cp) {
        if (cp == 9) return 4;
        if (cp < 0x20 || (cp >= 0x300 && cp <= 0x36F)) return 0;
        if ((cp >= 0x1100 && cp <= 0x11FF) || (cp >= 0x2E80 && cp <= 0x9FFF) ||
            (cp >= 0xA000 && cp <= 0xA4FF) || (cp >= 0xAC00 && cp <= 0xD7AF) ||
            (cp >= 0xF900 && cp <= 0xFAFF) || (cp >= 0xFF00 && cp <= 0xFF60) ||
            (cp >= 0xFFE0 && cp <= 0xFFE6) || (cp >= 0x20000 && cp <= 0x2FA1F)) return 2;
        return 1;
    }

    // g2-text-budget.js:49-53 -- sum over code points (never char units).
    public static int textUnits(String s) {
        return (s == null ? "" : s).codePoints().map(G2TextLayout::widthUnits).sum();
    }

    // g2-text-budget.js:83-85 -- NFC + \r\n? -> \n; null -> "" (JS String()).
    public static String clean(String text) {
        return Normalizer.normalize(text == null ? "" : text, Normalizer.Form.NFC)
                .replaceAll("\\r\\n?", "\n");
    }

    // g2-text-budget.js:87-110 -- greedy unit-budget wrap: honor \n, prefer last space.
    public static List<String> wrap(String text, int cols) {
        List<String> out = new ArrayList<>();
        // split(-1): keep trailing empty paragraphs like JS ''.split('\n').
        for (String raw : clean(text).split("\n", -1)) {
            String[] cps = raw.codePoints()
                    .mapToObj(cp -> new String(Character.toChars(cp)))
                    .toArray(String[]::new);
            if (cps.length == 0) { out.add(""); continue; }
            int pos = 0;
            while (pos < cps.length) {
                int used = 0, end = pos, lastSpace = -1;
                while (end < cps.length) {
                    int w = widthUnits(cps[end].codePointAt(0));
                    if (used + w > cols) break;
                    used += w;
                    if (cps[end].equals(" ")) lastSpace = end;
                    end++;
                }
                if (end < cps.length && lastSpace >= pos) end = lastSpace;
                StringBuilder line = new StringBuilder();
                for (int i = pos; i < end; i++) line.append(cps[i]);
                out.add(line.toString().replaceAll("\\s+$", ""));
                pos = Math.max(end + (end < cps.length && cps[end].equals(" ") ? 1 : 0), pos + 1);
            }
        }
        return out;
    }

    // g2-text-budget.js:112-118 -- bucket wrap() output into render pages.
    public static List<String> paginate(String text, int cols, int linesPerPage) {
        List<String> lines = wrap(text, cols);
        int per = Math.max(1, linesPerPage);
        List<String> pages = new ArrayList<>();
        for (int i = 0; i < lines.size(); i += per)
            pages.add(String.join("\n", lines.subList(i, Math.min(i + per, lines.size()))));
        return pages.isEmpty() ? List.of("") : pages;
    }

    // g2-text-budget.js:141-146 -- code-point head cap; never splits a surrogate pair.
    public static String capChars(String text, int maxCodePoints) {
        String s = clean(text);
        int[] cps = s.codePoints().toArray();
        return cps.length <= maxCodePoints ? s : new String(cps, 0, maxCodePoints);
    }

    // g2-text-budget.js:148-156 -- drop oldest complete unit: sentence -> comma -> word.
    static String dropOldestUnit(String raw) {
        if (raw == null || !NON_WS.matcher(raw).find()) return "";
        for (Pattern re : new Pattern[]{RE_SENTENCE, RE_COMMA, RE_WORD}) {
            Matcher m = re.matcher(raw);
            if (m.lookingAt() && m.end() > 0 && m.end() < raw.length())
                return raw.substring(m.end()).replaceAll("^\\s+", "");
        }
        return "";
    }

    // g2-text-budget.js:158-180 -- newest-units-first; unbreakable keeps fitting tail.
    public static String fitTranscript(String text, int cols, int maxLines) {
        int max = Math.max(1, maxLines);
        String cur0 = clean(text).replaceAll("\\s+", " ").strip();
        if (cur0.isEmpty()) return "";
        if (wrap(cur0, cols).size() <= max) return cur0;
        String cur = cur0, prev = cur0;
        for (int i = 0; i < 500 && !cur.isEmpty(); i++) {
            String next = dropOldestUnit(cur);
            if (next.isEmpty() || next.equals(cur)) break;
            prev = cur;
            cur = next;
            if (wrap(cur, cols).size() <= max) return cur;
        }
        String[] cps = prev.codePoints()
                .mapToObj(cp -> new String(Character.toChars(cp))).toArray(String[]::new);
        int lo = 1, hi = cps.length, best = 1;
        while (lo <= hi) {
            int mid = (lo + hi) >> 1;
            if (wrap(joinFrom(cps, cps.length - mid), cols).size() <= max) {
                best = mid; lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return joinFrom(cps, cps.length - best).replaceAll("^\\s+", "");
    }

    // g2-text-budget.js:182-202 -- atomic sentences until lines x chars is exhausted.
    public static String fitHint(String text, int cols, int maxLines, int maxChars) {
        int maxL = Math.max(1, maxLines);
        int maxC = Math.max(1, maxChars);
        String src = clean(text).strip();
        if (src.isEmpty()) return "";
        String accepted = "";
        Matcher m = RE_HINT_SENTENCES.matcher(src);
        while (m.find()) {
            String next = (accepted.isEmpty() ? "" : " ") + m.group().strip();
            if ((accepted + next).length() > maxC) break;
            if (wrap(accepted + next, cols).size() > maxL) break;
            accepted += next;
        }
        if (accepted.isEmpty()) {
            List<String> lines = wrap(src, cols);
            return String.join("\n", lines.subList(0, Math.min(lines.size(), maxL)));
        }
        return accepted;
    }

    /** Result of layout() -- mirror of the object returned at g2-text-budget.js:239-248. */
    public static final class LayoutResult {
        private final String transcript;
        private final int transcriptLines;
        private final List<String> hintPages;
        private final int hintPageLines;
        private final boolean transcriptTruncated;
        private final boolean hintTruncated;
        private final Spec spec;

        LayoutResult(String transcript, int transcriptLines, List<String> hintPages,
                     int hintPageLines, boolean transcriptTruncated, boolean hintTruncated,
                     Spec spec) {
            this.transcript = transcript;
            this.transcriptLines = transcriptLines;
            this.hintPages = hintPages;
            this.hintPageLines = hintPageLines;
            this.transcriptTruncated = transcriptTruncated;
            this.hintTruncated = hintTruncated;
            this.spec = spec;
        }

        public String transcript() { return transcript; }
        public int transcriptLines() { return transcriptLines; }
        public List<String> hintPages() { return hintPages; }
        public int hintPageLines() { return hintPageLines; }
        public boolean transcriptTruncated() { return transcriptTruncated; }
        public boolean hintTruncated() { return hintTruncated; }
        public Spec spec() { return spec; }

        // Mono displays cannot dim text; a literal rule row is the divider (:243-244).
        public String separatorLine() { return "-".repeat(Math.min(spec.columns(), 40)).replace('-', '\u2500'); }

        // :245-247 -- reserve one line for the separator when both bands are live.
        public int effectiveHintPageLines(boolean reserveSeparator) {
            return Math.max(1, hintPageLines -
                    (reserveSeparator && transcriptLines > 0 && !hintPages.isEmpty() ? 1 : 0));
        }
    }

    // g2-text-budget.js:220-249 -- transcript takes needed lines inside [min,max],
    // the remainder is the hint page height (>=1 line when a hint exists).
    public static LayoutResult layout(String conversation, String hint) {
        Spec s = Spec.g2();
        int cols = s.columns();
        boolean hasHint = hint != null && NON_WS.matcher(clean(hint)).find();
        String convo = capChars(conversation, s.conversationCharsMax());
        String flat = convo.replaceAll("\\s+", " ").strip();
        int needed = wrap(flat, cols).size();
        int cap = Math.min(s.transcriptMaxLines(), hasHint ? s.totalLines() - 1 : s.totalLines());
        int tBudget = Math.min(Math.max(s.transcriptMinLines(), needed),
                               Math.max(s.transcriptMinLines(), cap));
        String fitted = fitTranscript(convo, cols, tBudget);
        boolean tTrunc = !fitted.equals(flat) && !flat.isEmpty();
        int tActual = fitted.isEmpty() ? 0 : wrap(fitted, cols).size();
        int hintLines = hasHint ? Math.max(1, s.totalLines() - tActual) : 0;
        String cutHint = hasHint ? capChars(hint, s.hintCharsMax()) : "";
        List<String> pages = hasHint
                ? new ArrayList<>(paginate(cutHint, cols, hintLines))
                : new ArrayList<>();
        boolean hTrunc = pages.size() > s.hintMaxPages()
                || (hasHint && !clean(hint).equals(cutHint));
        if (pages.size() > s.hintMaxPages())
            pages = new ArrayList<>(pages.subList(0, s.hintMaxPages()));
        return new LayoutResult(fitted, tActual, Collections.unmodifiableList(pages),
                hintLines, tTrunc, hTrunc, s);
    }

    private static String joinFrom(String[] cps, int from) {
        StringBuilder sb = new StringBuilder();
        for (int i = Math.max(0, from); i < cps.length; i++) sb.append(cps[i]);
        return sb.toString();
    }
}