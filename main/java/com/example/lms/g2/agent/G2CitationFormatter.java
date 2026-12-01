package com.example.lms.g2.agent;

import com.example.lms.display.g2.G2TextLayout;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * G2CitationFormatter -- LLM 답변을 Even Realities G2 에이전트용 안경 텍스트로 변환한다
 * (t369u d-citation-format, 사용자 출력 규칙 t370u).
 * 출력 계약: 핵심 답만. http(s):// URL, 베어 도메인, 마크다운 링크, [n] 인용 마커,
 * 출처/Sources 블록은 전부 제거한다. 결과는 최대 MAX_LINES 줄, maxChars
 * 코드포인트(기본 DEFAULT_MAX_CHARS) 이하이며 문단 순서(핵심 우선)를 유지한다.
 * used(근거 목록)는 렌더링에 쓰지 않고 citedCount() 내부 집계 전용이다.
 * 순수 함수, JDK only, 빈 아님. 줄 폭 규칙은 G2TextLayout(단일 소유)을 재사용한다.
 */
public final class G2CitationFormatter {

    private G2CitationFormatter() {}

    /** format() 기본 코드포인트 상한. */
    public static final int DEFAULT_MAX_CHARS = 600;
    /** 출력 최대 줄 수. 물리적인 G2 줄 폭은 그대로 유지한다. */
    public static final int MAX_LINES = 10;
    /** 줄 폭: G2TextLayout 단일 소유 스펙의 columns(CJK=2 units). */
    private static final int WRAP_COLS = G2TextLayout.Spec.g2().columns();

    // [text](url) -> text, ![alt](url) -> alt. 베어 URL 제거보다 먼저 돌린다.
    private static final Pattern RE_MD_LINK =
            Pattern.compile("!?\\[([^\\]]*)\\]\\([^)]*\\)");
    // 임의 스킴의 오토링크와 URL 토큰. 알 수 없는 스킴도 렌즈에 노출하지 않는다.
    private static final Pattern RE_AUTOLINK =
            Pattern.compile("(?i)<\\s*(?:[a-z][a-z0-9+.-]*://|mailto:|tel:|www\\.)[^>]*>");
    private static final Pattern RE_URL =
            Pattern.compile("(?i)(?:[a-z][a-z0-9+.-]*://|mailto:|tel:|www\\.)\\S*");
    // TLD 목록에 의존하지 않는다. 파일명처럼 보이는 도메인 토큰도 렌즈에서 제거한다.
    // 숫자 버전은 유지하고 Unicode/IDN·punycode·비표준 점 구분자도 처리한다.
    private static final String DOMAIN =
            "(?:[\\p{L}\\p{N}](?:[\\p{L}\\p{N}-]*[\\p{L}\\p{N}])?[.。．｡])+"
            + "[\\p{L}](?:[\\p{L}\\p{N}-]*[\\p{L}\\p{N}])?";
    private static final Pattern RE_BARE_DOMAIN =
            Pattern.compile("(?iu)(?<![\\p{L}\\p{N}_-])" + DOMAIN
                    + "(?![\\p{L}\\p{N}_-])(?::\\d{1,5})?(?:[/#?]\\S*)?");
    // URL/도메인 꼬리에 딸린 문장부호는 되돌려 준다("see x.com/a." -> "see .").
    private static final Pattern RE_PUNCT_TAIL =
            Pattern.compile("[.,!?;:'\")\\]}]+$");
    // [n] 인용 마커(반각/전각).
    private static final Pattern RE_CITE_MARK =
            Pattern.compile("\\[\\d{1,3}\\]|【\\d{1,3}】");
    // citedCount()에서 번호를 읽을 때 쓰는 캡처 버전.
    private static final Pattern RE_CITE_NUM =
            Pattern.compile("\\[(\\d{1,3})\\]|【(\\d{1,3})】");
    // 출처 헤더 줄: "출처:", "Sources:" 등 + 본문, 또는 키워드만 있는 줄.
    // 본문 흔한 "근거:"는 내용상 위험이 커서 제외했다(추정 기록은 보고서에).
    private static final Pattern RE_SOURCE_HEAD = Pattern.compile(
            "(?i)^(?:출처|참조|sources?|references?|source\\s+list)\\s*[:：–—-]");
    private static final Pattern RE_SOURCE_BARE = Pattern.compile(
            "(?i)^(?:출처|참조|sources?|references?)[.。]?$");
    // 출처 블록 안에서만 버리는 리스트 항목 시작("- ", "1. ", "[1] ", "1: ").
    private static final Pattern RE_LIST_ITEM = Pattern.compile(
            "^(?:[-*+•·▪]\\s+|\\d{1,2}[.)]\\s+|\\[\\d{1,3}\\]\\s*|\\d{1,2}:\\s+)");
    // URL/도메인만으로 된 줄(리스트 마커 없는 출처 항목). matches() 전용.
    private static final Pattern RE_ONLY_LINK = Pattern.compile(
            "(?i)(?:(?:https?://|www\\.)\\S+|" + DOMAIN + "(?:/\\S*)?)[.,;:!?)]*");
    // 줄 중간의 "(출처: x)" 또는 "출처: x" ~ 줄 끝 인용 꼬리.
    private static final Pattern RE_INLINE_SOURCE = Pattern.compile(
            "(?i)\\s*[(\\[]?\\s*(?:출처|참조|sources?|references?)\\s*[:：][^)\\]\\n]*[)\\]]?");
    // 줄 앞 마크다운: 제목 '#', 인용 '>', 리스트 불릿/번호 (G2HudTextFormatter 규칙).
    private static final Pattern RE_MD_LINE_PREFIX = Pattern.compile(
            "(?m)^[\\t ]*(?:#{1,6}[\\t ]*|>+[\\t ]?|(?:[-*+]|\\d+[.)])[\\t ]+)");
    // 출처 판정 전 제목/강조를 정리하되 목록 표식과 인용 번호는 판정까지 보존한다.
    private static final Pattern RE_MD_HEADING = Pattern.compile("(?m)^[\\t ]*(?:#{1,6}[\\t ]*|>+[\\t ]?)");
    private static final Pattern RE_MD_EMPHASIS = Pattern.compile("\\*{2,}|_{2,}|~~|(?<=\\S)[*_]|[*_](?=\\S)");
    // 펜스 코드블록(내용 버림)과 외톨 백틱.
    private static final Pattern RE_MD_FENCE =
            Pattern.compile("```[\\s\\S]*?```|`");
    private static final Pattern RE_TABLE_PIPE = Pattern.compile("\\|");
    // 빈 괄호 잔여물 "( )".
    private static final Pattern RE_EMPTY_PARENS = Pattern.compile("\\(\\s*\\)");
    // 강조/취소 마커와 링크 처리 뒤 남은 괄호 잔여물 (G2HudTextFormatter 규칙).
    private static final Pattern RE_MD_NOISE = Pattern.compile("[*_~\\[\\]]+");
    // 이모지 제거 — G2HudTextFormatter.RE_EMOJI와 동일 범위(렌즈 폰트에 글리프 없음).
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
    // 제거 뒤 뜬 문장부호("단어 .") 정리.
    private static final Pattern RE_FLOAT_PUNCT =
            Pattern.compile("\\s+([.!?,;:\\u3002\\uFF01\\uFF1F])");

    /**
     * 답변을 안경 텍스트로. used는 출력에 반영하지 않는다(내부 집계 전용 파라미터).
     * maxChars <= 0 이면 DEFAULT_MAX_CHARS. null/정리 후 빈 입력은 ""를 돌려준다.
     */
    public static String format(String answer, List<G2Evidence> used, int maxChars) {
        return format(answer, used, maxChars, MAX_LINES);
    }

    /** 설정한 문자·줄 예산 안에서 완결 문장 또는 온전한 표시 줄 경계까지 보존한다. */
    public static String format(String answer, List<G2Evidence> used, int maxChars, int maxLines) {
        if (answer == null) return "";
        int cap = maxChars > 0 ? maxChars : DEFAULT_MAX_CHARS;
        String s = G2TextLayout.clean(answer);          // NFC + CRLF -> LF
        s = RE_MD_FENCE.matcher(s).replaceAll(" ");
        s = RE_MD_LINK.matcher(s).replaceAll("$1");
        s = RE_MD_HEADING.matcher(s).replaceAll("");
        s = RE_MD_EMPHASIS.matcher(s).replaceAll("");
        s = dropSourceBlocks(s);
        s = RE_AUTOLINK.matcher(s).replaceAll(" ");
        s = stripTokens(s, RE_URL);
        s = stripTokens(s, RE_BARE_DOMAIN);
        s = RE_CITE_MARK.matcher(s).replaceAll("");
        s = RE_INLINE_SOURCE.matcher(s).replaceAll("");
        s = RE_MD_LINE_PREFIX.matcher(s).replaceAll("");
        s = RE_TABLE_PIPE.matcher(s).replaceAll(" ");
        s = RE_EMPTY_PARENS.matcher(s).replaceAll("");
        s = RE_MD_NOISE.matcher(s).replaceAll("");
        s = RE_EMOJI.matcher(s).replaceAll("");
        s = RE_FLOAT_PUNCT.matcher(s).replaceAll("$1");
        List<String> paragraphs = new ArrayList<>();
        for (String line : s.split("\n", -1)) {
            String t = line.replaceAll("\\s+", " ").strip();
            if (!t.isEmpty()) paragraphs.add(t);
        }
        if (paragraphs.isEmpty()) return "";
        return fit(paragraphs, cap, Math.max(1, Math.min(MAX_LINES, maxLines)));
    }

    /** format(answer, used, DEFAULT_MAX_CHARS) 축약형. */
    public static String format(String answer, List<G2Evidence> used) {
        return format(answer, used, DEFAULT_MAX_CHARS);
    }

    /**
     * 답변 안 [n] 마커가 가리키는 근거 수(1..used.size() 범위, 중복 제외).
     * 출력 텍스트와 무관한 내부 집계 전용이다.
     */
    public static int citedCount(String answer, List<G2Evidence> used) {
        if (answer == null || used == null || used.isEmpty()) return 0;
        int limit = used.size();
        Set<Integer> seen = new HashSet<>();
        Matcher m = RE_CITE_NUM.matcher(answer);
        while (m.find()) {
            String g = m.group(1) != null ? m.group(1) : m.group(2);
            int idx;
            try {
                idx = Integer.parseInt(g);
            } catch (NumberFormatException e) {
                continue;
            }
            if (idx >= 1 && idx <= limit) seen.add(idx);
        }
        return seen.size();
    }

    // "출처:"/"Sources:" 헤더 줄과 바로 뒤따르는 인용 목록(불릿·번호·링크 단독 줄)을
    // 통째로 버린다. 빈 줄이 나오면 블록 종료 — 빈 줄 뒤 목록은 새 내용으로 본다.
    private static String dropSourceBlocks(String s) {
        StringBuilder keep = new StringBuilder(s.length());
        boolean inBlock = false;
        boolean sourceSection = false;
        for (String line : s.split("\n", -1)) {
            String t = line.strip();
            String heading = RE_MD_LINE_PREFIX.matcher(t).replaceAll("");
            if (RE_SOURCE_HEAD.matcher(heading).find() || RE_SOURCE_BARE.matcher(heading).matches()) {
                inBlock = true;
                sourceSection = RE_SOURCE_HEAD.matcher(heading).replaceFirst("").isBlank()
                        || RE_SOURCE_BARE.matcher(heading).matches();
                continue;
            }
            if (inBlock) {
                if (t.isEmpty()) {
                    inBlock = false;
                    continue;
                }
                if (sourceSection || RE_LIST_ITEM.matcher(t).find() || RE_ONLY_LINK.matcher(t).matches()) continue;
                inBlock = false;
            }
            keep.append(line).append('\n');
        }
        return keep.toString();
    }

    // URL/도메인 토큰을 지우되 꼬리 문장부호는 문장에 되돌린다.
    private static String stripTokens(String s, Pattern p) {
        Matcher m = p.matcher(s);
        StringBuffer sb = new StringBuffer();
        while (m.find()) {
            Matcher tail = RE_PUNCT_TAIL.matcher(m.group());
            m.appendReplacement(sb, Matcher.quoteReplacement(
                    tail.find() ? " " + tail.group() : " "));
        }
        m.appendTail(sb);
        return sb.toString();
    }

    // 문단 순서(핵심 우선)를 지켜 G2 폭으로 재래핑한 뒤 MAX_LINES·maxChars 안에서 자른다.
    private static String fit(List<String> paragraphs, int maxChars, int maxLines) {
        List<String> lines = new ArrayList<>();
        for (String p : paragraphs) lines.addAll(G2TextLayout.wrap(p, Math.min(WRAP_COLS, maxChars)));
        StringBuilder out = new StringBuilder();
        int kept = 0, usedCp = 0;
        for (String line : lines) {
            if (kept >= maxLines) break;
            int sep = kept > 0 ? 1 : 0;
            int len = line.codePointCount(0, line.length());
            if (usedCp + sep + len > maxChars) break;
            if (sep == 1) out.append('\n');
            out.append(line);
            usedCp += sep + len;
            kept++;
        }
        if (kept < lines.size()) {
            // Rewrapping must not leave half of a later sentence when a complete one already fits.
            Matcher boundary = Pattern.compile("[.!?。！？](?=\\s|$)").matcher(out);
            int end = -1;
            while (boundary.find()) end = boundary.end();
            if (end > 0) return out.substring(0, end).strip();
        }
        return out.toString();
    }
}
