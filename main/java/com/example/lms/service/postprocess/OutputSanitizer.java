package com.example.lms.service.postprocess;

import com.example.lms.trace.SafeRedactor;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic answer cleanup with redacted fail-soft diagnostics.
 */
public final class OutputSanitizer {

    public static final String MISSING_BODY_NOTICE = "응답 본문을 확보하지 못했습니다. 잠시 후 다시 시도해 주세요.";
    private static final System.Logger LOG = System.getLogger(OutputSanitizer.class.getName());
    private static final String TRACE_MARKER = "<!-- NOVA_TRACE_INJECTED -->";
    private static final String BLANK_FALLBACK =
            "The answer body was blank. Please retry the request.";
    private static final String DIAGNOSTICS_REMOVED_FALLBACK =
            "The answer body was removed while cleaning diagnostics. Please retry the request.";
    private static final String PROSE_POST_SANITIZE_MARKER = "prose_post_sanitize";
    private static final Pattern BRACKET_ANNOTATION_PATTERN = Pattern.compile(
            "(?:\\[(?:V|W|D)\\d{1,4}\\s*:\\s*(?:[^\\[\\]\\r\\n]|\\[[^\\[\\]\\r\\n]{0,512}\\]){1,4000}\\]"
                    + "|\\[(?:NO_EVIDENCE|TRACE|DIAG|DIAGNOSTIC|INTERNAL|DEBUG|VERIFIER|FACT_CHECK|CLAIM_CHECK)"
                    + "(?:\\s*:\\s*(?:[^\\[\\]\\r\\n]|\\[[^\\[\\]\\r\\n]{0,512}\\]){0,4000})?\\])(?!\\()");
    private static final Pattern BLOCKQUOTE_PREFIX_PATTERN = Pattern.compile("^(?: {0,3}> ?)* {0,3}");
    private static final Pattern DUPLICATE_BLANK_LINES = Pattern.compile("(\\r?\\n)(?:[ \\t]*\\r?\\n){2,}");
    private static final Pattern EMPTY_BULLET_ONLY_LINE = Pattern.compile("^[ \\t]*(?:[-*•])?[ \\t]*$");

    public static boolean isMissingBodyNotice(String content) {
        if (content == null) return false;
        String text = content.strip();
        return MISSING_BODY_NOTICE.equals(text) || BLANK_FALLBACK.equals(text)
                || DIAGNOSTICS_REMOVED_FALLBACK.equals(text);
    }
    private static final String[] CUT_MARKERS = new String[] {
            TRACE_MARKER,
            "TRACE_JSON",
            "TRACE_HTML",
            "SearchTrace{",
            "SearchTrace(",
            "SearchTrace:",
            "StageSnapshot",
            "SoakProbe",
            "nightmare:state"
    };

    /** Keep the marker lookahead and an unfinished sentence private during Focus streaming. */
    public int streamingDiagnosticStart(String content) {
        Cut cut = cutAtFirstMarker(content);
        return cut.applied() ? cut.cleaned().length() : -1;
    }
    public String streamingPrefix(String content, int diagnosticStart) {
        int lookahead = java.util.Arrays.stream(CUT_MARKERS).mapToInt(String::length).max().orElse(0);
        int limit = diagnosticStart >= 0 ? diagnosticStart : Math.max(0, content.length()-lookahead);
        String candidate = content.substring(0, Math.min(8000, Math.min(content.length(), limit)));
        var endings = java.util.regex.Pattern.compile("[.!?。！？](?=\\s)").matcher(candidate);
        int end = 0; while (endings.find()) end = endings.end();
        String prefix = candidate.substring(0, end);
        return prefix.isBlank() ? "" : prefix;
    }

    public Result sanitize(String content) {
        if (content == null || content.isBlank()) {
            return new Result(BLANK_FALLBACK, true, "blank_content", null, 0L, null);
        }

        Cut cut = cutAtFirstMarker(content);
        String base = cut.applied()
                ? (cut.cleaned() == null ? "" : cut.cleaned().trim())
                : content;
        if (cut.applied() && base.isBlank()) {
            long removedChars = Math.max(0L, content.length());
            return new Result(
                    DIAGNOSTICS_REMOVED_FALLBACK,
                    true,
                    "diagnostics_removed_empty",
                    cut.marker(),
                    removedChars,
                    cut.removedHash());
        }

        String proseCleaned = postSanitizeProse(base);
        boolean proseChanged = !proseCleaned.equals(base);
        if (!cut.applied() && !proseChanged) {
            return new Result(content, false, "none", null, 0L, null);
        }

        String cleaned = cut.applied() ? proseCleaned.trim() : proseCleaned;
        String reasonCode = "diagnostics_removed";
        if (cleaned.isBlank()) {
            cleaned = DIAGNOSTICS_REMOVED_FALLBACK;
            reasonCode = "diagnostics_removed_empty";
        }
        String marker = cut.applied() ? cut.marker() : PROSE_POST_SANITIZE_MARKER;
        String removedHash = cut.applied()
                ? cut.removedHash()
                : sha1Hex(SafeRedactor.redact(clip(content, 2_048)));
        long removedChars = Math.max(0L, content.length() - cleaned.length());
        return new Result(
                cleaned,
                true,
                reasonCode,
                marker,
                removedChars,
                removedHash);
    }

    private static Cut cutAtFirstMarker(String content) {
        int bestIndex = -1;
        String bestMarker = null;
        for (String marker : CUT_MARKERS) {
            int index = findMarkerIndex(content, marker);
            if (index >= 0 && (bestIndex < 0 || index < bestIndex)) {
                bestIndex = index;
                bestMarker = marker;
            }
        }
        if (bestIndex < 0 || bestMarker == null) {
            return Cut.noop();
        }

        int afterMarker = Math.min(content.length(), bestIndex + bestMarker.length());
        String prefix = content.substring(0, bestIndex);
        boolean headMarker = prefix.isBlank();
        String cleaned = headMarker ? "" : prefix;
        String removed = headMarker ? content : content.substring(bestIndex);
        String removedHash = sha1Hex(SafeRedactor.redact(clip(removed, 2_048)));
        String markerLabel = headMarker ? bestMarker + ":head" : bestMarker;
        return new Cut(true, markerLabel, cleaned, removedHash);
    }

    private static int findMarkerIndex(String content, String marker) {
        if (TRACE_MARKER.equals(marker)) {
            return content.indexOf(marker);
        }
        int from = 0;
        while (from < content.length()) {
            int index = content.indexOf(marker, from);
            if (index < 0) {
                return -1;
            }
            if (isLineStartMarker(content, index)
                    && hasDiagnosticPayloadShape(content, index + marker.length())) {
                return index;
            }
            from = index + marker.length();
        }
        return -1;
    }

    private static boolean isLineStartMarker(String content, int index) {
        int cursor = index - 1;
        while (cursor >= 0) {
            char value = content.charAt(cursor);
            if (value == '\n' || value == '\r') {
                return true;
            }
            if (!Character.isWhitespace(value)) {
                return false;
            }
            cursor--;
        }
        return true;
    }

    private static boolean hasDiagnosticPayloadShape(String content, int afterMarker) {
        int cursor = afterMarker;
        while (cursor < content.length()
                && Character.isWhitespace(content.charAt(cursor))
                && content.charAt(cursor) != '\n'
                && content.charAt(cursor) != '\r') {
            cursor++;
        }
        if (cursor >= content.length()
                || content.charAt(cursor) == '\n'
                || content.charAt(cursor) == '\r') {
            return true;
        }
        char value = content.charAt(cursor);
        return value == '{'
                || value == '['
                || value == '('
                || value == ':'
                || value == '='
                || value == '"'
                || value == '\'';
    }

    private static String postSanitizeProse(String text) {
        if (text == null || text.isEmpty()) {
            return text;
        }
        StringBuilder out = new StringBuilder(text.length());
        StringBuilder proseChunk = new StringBuilder();
        boolean atDocStart = true;
        char openFenceChar = 0;
        int openFenceLen = 0;
        int pos = 0;
        int len = text.length();
        while (pos < len) {
            int lineEnd = pos;
            while (lineEnd < len && text.charAt(lineEnd) != '\n' && text.charAt(lineEnd) != '\r') {
                lineEnd++;
            }
            int nextPos = lineEnd;
            if (lineEnd < len) {
                if (text.charAt(lineEnd) == '\r' && lineEnd + 1 < len && text.charAt(lineEnd + 1) == '\n') {
                    nextPos = lineEnd + 2;
                } else {
                    nextPos = lineEnd + 1;
                }
            }
            String line = text.substring(pos, lineEnd);
            String lineWithEnding = text.substring(pos, nextPos);
            String stripped = stripBlockquoteAndIndent(line);

            if (openFenceChar != 0) {
                out.append(lineWithEnding);
                if (isClosingFence(stripped, openFenceChar, openFenceLen)) {
                    openFenceChar = 0;
                    openFenceLen = 0;
                }
            } else {
                FenceOpening opening = parseOpeningFence(stripped);
                if (opening != null) {
                    if (!proseChunk.isEmpty()) {
                        out.append(cleanNonFencedChunk(proseChunk.toString(), atDocStart, false));
                        proseChunk.setLength(0);
                    }
                    atDocStart = false;
                    out.append(lineWithEnding);
                    openFenceChar = opening.fenceChar;
                    openFenceLen = opening.length;
                } else {
                    proseChunk.append(lineWithEnding);
                }
            }
            pos = nextPos;
        }
        if (!proseChunk.isEmpty()) {
            out.append(cleanNonFencedChunk(proseChunk.toString(), atDocStart, true));
        }
        return out.toString();
    }

    private static String stripBlockquoteAndIndent(String line) {
        Matcher m = BLOCKQUOTE_PREFIX_PATTERN.matcher(line);
        return m.find() ? line.substring(m.end()) : line;
    }

    private static FenceOpening parseOpeningFence(String stripped) {
        if (stripped.length() < 3) {
            return null;
        }
        char ch = stripped.charAt(0);
        if (ch != '`' && ch != '~') {
            return null;
        }
        int run = 0;
        while (run < stripped.length() && stripped.charAt(run) == ch) {
            run++;
        }
        if (run < 3) {
            return null;
        }
        if (ch == '`' && stripped.indexOf('`', run) >= 0) {
            return null;
        }
        return new FenceOpening(ch, run);
    }

    private static boolean isClosingFence(String stripped, char fenceChar, int minLen) {
        if (stripped.length() < minLen || stripped.charAt(0) != fenceChar) {
            return false;
        }
        int run = 0;
        while (run < stripped.length() && stripped.charAt(run) == fenceChar) {
            run++;
        }
        if (run < minLen) {
            return false;
        }
        for (int i = run; i < stripped.length(); i++) {
            if (!Character.isWhitespace(stripped.charAt(i))) {
                return false;
            }
        }
        return true;
    }

    private static String cleanNonFencedChunk(String chunk, boolean trimStart, boolean trimEnd) {
        if (chunk.indexOf('`') < 0 && chunk.indexOf('[') < 0 && chunk.indexOf('<') < 0
                && !DUPLICATE_BLANK_LINES.matcher(chunk).find()) {
            return chunk;
        }

        List<Span> removals = findRemovableSpans(chunk);
        String result = removals.isEmpty() ? chunk : applyRemovals(chunk, removals);
        Matcher blankMatcher = DUPLICATE_BLANK_LINES.matcher(result);
        if (blankMatcher.find()) {
            String lineBreak = result.contains("\r\n") ? "\r\n" : "\n";
            result = blankMatcher.replaceAll(lineBreak + lineBreak);
        }
        if (!removals.isEmpty()) {
            result = trimBlankEdgeLines(result, trimStart, trimEnd);
        }
        return result;
    }

    private static List<Span> findRemovableSpans(String chunk) {
        List<Span> removals = new ArrayList<>();
        int len = chunk.length();
        int i = 0;
        while (i < len) {
            char ch = chunk.charAt(i);
            if (ch == '\\' && i + 1 < len) {
                char next = chunk.charAt(i + 1);
                if (next == '(' || next == '[') {
                    String closeToken = next == '(' ? "\\)" : "\\]";
                    int close = findUnescapedInlineToken(chunk, closeToken, i + 2);
                    if (close >= 0) {
                        i = close + 2;
                        continue;
                    }
                }
                i += 2;
                continue;
            }
            if (ch == '`') {
                int runEnd = i;
                while (runEnd < len && chunk.charAt(runEnd) == '`') {
                    runEnd++;
                }
                int runLen = runEnd - i;
                int closeStart = findMatchingBacktickRun(chunk, runEnd, runLen);
                if (runLen == 2) {
                    if (closeStart > runEnd && isValidDoubleBacktickSpan(chunk.substring(runEnd, closeStart))) {
                        i = closeStart + 2;
                        continue;
                    }
                    removals.add(new Span(i, runEnd));
                    i = runEnd;
                    continue;
                }
                if (closeStart > runEnd) {
                    i = closeStart + runLen;
                    continue;
                }
                i = runEnd;
                continue;
            }
            if (ch == '$') {
                if (i + 1 < len && chunk.charAt(i + 1) == '$') {
                    int close = findUnescapedInlineToken(chunk, "$$", i + 2);
                    if (close >= 0) {
                        i = close + 2;
                        continue;
                    }
                } else if (i + 1 < len && !Character.isWhitespace(chunk.charAt(i + 1))) {
                    int close = findInlineSingleDollarEnd(chunk, i + 1);
                    if (close > i + 1) {
                        i = close + 1;
                        continue;
                    }
                }
                i++;
                continue;
            }
            if ((ch == 'h' || ch == 'H')
                    && (chunk.regionMatches(true, i, "https://", 0, 8)
                            || chunk.regionMatches(true, i, "http://", 0, 7))) {
                i = scanUrlEnd(chunk, i);
                continue;
            }
            if (ch == '[') {
                Matcher m = BRACKET_ANNOTATION_PATTERN.matcher(chunk);
                m.region(i, len);
                if (m.lookingAt()) {
                    removals.add(new Span(m.start(), m.end()));
                    i = m.end();
                    continue;
                }
            }
            if (ch == '<') {
                String closeTag = matchingReasoningCloseTag(chunk, i);
                if (closeTag != null) {
                    int closeIdx = indexOfIgnoreCase(chunk, closeTag, i);
                    int endIdx = closeIdx >= 0 ? closeIdx + closeTag.length() : len;
                    removals.add(new Span(i, endIdx));
                    i = endIdx;
                    continue;
                }
            }
            i++;
        }
        return removals;
    }

    private static String matchingReasoningCloseTag(String text, int idx) {
        for (String tag : new String[] { "<think", "<reasoning" }) {
            if (text.regionMatches(true, idx, tag, 0, tag.length())) {
                int after = idx + tag.length();
                if (after >= text.length() || text.charAt(after) == '>'
                        || Character.isWhitespace(text.charAt(after))) {
                    return "<think".equals(tag) ? "</think>" : "</reasoning>";
                }
            }
        }
        return null;
    }

    private static int indexOfIgnoreCase(String haystack, String needle, int from) {
        int max = haystack.length() - needle.length();
        for (int i = from; i <= max; i++) {
            if (haystack.regionMatches(true, i, needle, 0, needle.length())) {
                return i;
            }
        }
        return -1;
    }

    private static int findUnescapedInlineToken(String text, String token, int from) {
        int len = text.length();
        int tokLen = token.length();
        for (int i = from; i <= len - tokLen; i++) {
            if (text.charAt(i) == '\n' && i + 1 < len && text.charAt(i + 1) == '\n') {
                return -1;
            }
            if (text.charAt(i) == '\r' && i + 3 < len && text.charAt(i + 1) == '\n'
                    && text.charAt(i + 2) == '\r' && text.charAt(i + 3) == '\n') {
                return -1;
            }
            if (text.startsWith(token, i) && !isEscaped(text, i)) {
                return i;
            }
        }
        return -1;
    }

    private static int findInlineSingleDollarEnd(String text, int from) {
        int len = text.length();
        for (int i = from; i < len; i++) {
            char c = text.charAt(i);
            if (c == '\n' || c == '\r') {
                return -1;
            }
            if (c == '$' && !isEscaped(text, i)
                    && (i + 1 >= len || (text.charAt(i + 1) != '$' && !Character.isDigit(text.charAt(i + 1))))
                    && !Character.isWhitespace(text.charAt(i - 1))) {
                return i;
            }
        }
        return -1;
    }

    private static boolean isEscaped(String text, int index) {
        int backslashes = 0;
        for (int i = index - 1; i >= 0 && text.charAt(i) == '\\'; i--) {
            backslashes++;
        }
        return (backslashes & 1) == 1;
    }

    private static int findMatchingBacktickRun(String text, int from, int runLen) {
        int len = text.length();
        int i = from;
        while (i < len) {
            char c = text.charAt(i);
            if (c == '\n' || c == '\r') {
                int next = (c == '\r' && i + 1 < len && text.charAt(i + 1) == '\n') ? i + 2 : i + 1;
                int scan = next;
                while (scan < len && (text.charAt(scan) == ' ' || text.charAt(scan) == '\t')) {
                    scan++;
                }
                if (scan < len && (text.charAt(scan) == '\n' || text.charAt(scan) == '\r')) {
                    return -1;
                }
            }
            if (c == '`') {
                int end = i;
                while (end < len && text.charAt(end) == '`') {
                    end++;
                }
                if (end - i == runLen) {
                    return i;
                }
                i = end;
            } else {
                i++;
            }
        }
        return -1;
    }

    private static boolean isValidDoubleBacktickSpan(String interior) {
        return interior != null && !interior.isBlank();
    }

    private static int scanUrlEnd(String text, int start) {
        int len = text.length();
        int parenDepth = 0;
        int i = start;
        while (i < len) {
            char c = text.charAt(i);
            if (Character.isWhitespace(c) || c == '<' || c == '>' || c == '"' || c == '\'') {
                break;
            }
            if (c == '(') {
                parenDepth++;
            } else if (c == ')') {
                if (parenDepth == 0) {
                    break;
                }
                parenDepth--;
            }
            i++;
        }
        return i;
    }

    private static String applyRemovals(String chunk, List<Span> removals) {
        StringBuilder out = new StringBuilder(chunk.length());
        int cursor = 0;
        for (Span span : removals) {
            out.append(chunk, cursor, span.start);
            int rightCursor = span.end;
            char nextNonSpace = peekSameLineNonSpace(chunk, rightCursor);
            if (isClosingPunctuation(nextNonSpace) || nextNonSpace == '\0') {
                trimTrailingSpacesOnCurrentLine(out);
            }
            if (isAtCurrentLineIndent(out)) {
                while (rightCursor < chunk.length() && isHorizontalSpace(chunk.charAt(rightCursor))) {
                    rightCursor++;
                }
            } else if (endsWithHorizontalSpace(out)) {
                while (rightCursor < chunk.length() && isHorizontalSpace(chunk.charAt(rightCursor))) {
                    rightCursor++;
                }
            }
            cursor = rightCursor;
        }
        out.append(chunk, cursor, chunk.length());

        // Collapse lines that became empty bullets/whitespace solely because of removals.
        return dropEmptiedAnnotationLines(chunk, out.toString(), removals);
    }

    private static String dropEmptiedAnnotationLines(String original, String modified, List<Span> removals) {
        String[] origLines = original.split("\n", -1);
        String[] modLines = modified.split("\n", -1);
        if (origLines.length != modLines.length) {
            return modified;
        }
        List<String> keptLines = new ArrayList<>(modLines.length);
        for (int i = 0; i < modLines.length; i++) {
            String line = modLines[i];
            boolean cr = line.endsWith("\r");
            String bare = cr ? line.substring(0, line.length() - 1) : line;
            String origBare = origLines[i].endsWith("\r")
                    ? origLines[i].substring(0, origLines[i].length() - 1)
                    : origLines[i];
            if (!bare.equals(origBare) && EMPTY_BULLET_ONLY_LINE.matcher(bare).matches()) {
                continue;
            }
            if (!bare.equals(origBare)) {
                bare = trimTrailingHorizontalSpace(bare);
            }
            keptLines.add(cr ? bare + "\r" : bare);
        }
        return String.join("\n", keptLines);
    }

    private static String trimBlankEdgeLines(String text, boolean trimStart, boolean trimEnd) {
        int start = 0;
        int len = text.length();
        while (trimStart && start < len) {
            int lineEnd = start;
            while (lineEnd < len && text.charAt(lineEnd) != '\n' && text.charAt(lineEnd) != '\r') {
                if (!isHorizontalSpace(text.charAt(lineEnd))) {
                    lineEnd = -1;
                    break;
                }
                lineEnd++;
            }
            if (lineEnd < 0 || lineEnd == len) {
                break;
            }
            start = (text.charAt(lineEnd) == '\r' && lineEnd + 1 < len && text.charAt(lineEnd + 1) == '\n')
                    ? lineEnd + 2 : lineEnd + 1;
        }
        int end = len;
        while (trimEnd && end > start) {
            int lineStart = end;
            while (lineStart > start && text.charAt(lineStart - 1) != '\n' && text.charAt(lineStart - 1) != '\r') {
                if (!isHorizontalSpace(text.charAt(lineStart - 1))) {
                    lineStart = -1;
                    break;
                }
                lineStart--;
            }
            if (lineStart < 0) {
                break;
            }
            int prev = lineStart;
            if (prev > start && text.charAt(prev - 1) == '\n') {
                prev--;
                if (prev > start && text.charAt(prev - 1) == '\r') {
                    prev--;
                }
                end = prev;
            } else if (prev > start && text.charAt(prev - 1) == '\r') {
                end = prev - 1;
            } else {
                break;
            }
        }
        return text.substring(start, end);
    }

    private static char peekSameLineNonSpace(String text, int index) {
        for (int i = index; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c == '\n' || c == '\r') {
                return '\0';
            }
            if (!isHorizontalSpace(c)) {
                return c;
            }
        }
        return '\0';
    }

    private static boolean isClosingPunctuation(char c) {
        return c == '.' || c == ',' || c == '!' || c == '?' || c == ';' || c == ':'
                || c == ')' || c == ']' || c == '」' || c == '』' || c == '》' || c == '〉' || c == '】';
    }

    private static boolean isHorizontalSpace(char c) {
        return c == ' ' || c == '\t';
    }

    private static void trimTrailingSpacesOnCurrentLine(StringBuilder sb) {
        int i = sb.length();
        while (i > 0) {
            char c = sb.charAt(i - 1);
            if (c == '\n' || c == '\r' || !isHorizontalSpace(c)) {
                break;
            }
            i--;
        }
        if (i < sb.length()) {
            sb.setLength(i);
        }
    }

    private static boolean isAtCurrentLineIndent(StringBuilder sb) {
        for (int i = sb.length() - 1; i >= 0; i--) {
            char c = sb.charAt(i);
            if (c == '\n' || c == '\r') {
                return true;
            }
            if (!isHorizontalSpace(c)) {
                return false;
            }
        }
        return true;
    }

    private static boolean endsWithHorizontalSpace(StringBuilder sb) {
        return !sb.isEmpty() && isHorizontalSpace(sb.charAt(sb.length() - 1));
    }

    private static String trimTrailingHorizontalSpace(String line) {
        int end = line.length();
        while (end > 0 && isHorizontalSpace(line.charAt(end - 1))) {
            end--;
        }
        return end == line.length() ? line : line.substring(0, end);
    }

    private record FenceOpening(char fenceChar, int length) {
    }

    private record Span(int start, int end) {
    }

    private static String clip(String value, int maxLength) {
        if (value == null || value.length() <= maxLength) {
            return value;
        }
        return value.substring(0, maxLength);
    }

    private static String sha1Hex(String value) {
        if (value == null) {
            return null;
        }
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-1");
            return HexFormat.of().formatHex(digest.digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception failure) {
            LOG.log(System.Logger.Level.DEBUG,
                    "Output sanitizer hash unavailable valueLength={0} errorType={1}",
                    value.length(), failure.getClass().getSimpleName());
            return null;
        }
    }

    public record Result(
            String content,
            boolean changed,
            String reasonCode,
            String marker,
            long removedChars,
            String removedHash) {
    }

    private record Cut(boolean applied, String marker, String cleaned, String removedHash) {
        private static Cut noop() {
            return new Cut(false, null, null, null);
        }
    }
}
