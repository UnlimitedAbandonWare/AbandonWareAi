package com.example.lms.search;

import com.example.lms.nlp.KoreanQueryNormalizer;
import org.apache.lucene.analysis.ko.KoreanTokenizer;
import org.apache.lucene.analysis.ko.POS;
import org.apache.lucene.analysis.ko.tokenattributes.PartOfSpeechAttribute;
import org.apache.lucene.analysis.tokenattributes.OffsetAttribute;
import org.springframework.stereotype.Component;
import java.io.IOException;
import java.io.StringReader;
import java.util.List;
import java.util.regex.Pattern;




/**
 * A utility component that trims polite suffixes, leading descriptors and
 * excessive spacing from user provided queries.  In addition, simple
 * stop-word pruning is applied on a per token basis.  This centralised
 * cleaning helper allows disparate parts of the system to share a single
 * normalisation algorithm which reduces duplicated logic and makes it
 * easier to evolve stopword lists or regular expressions in one place.
 */
@Component
public class NoiseClipper {

    /**
     * Korean stop words that are removed when appearing as separate tokens.
     * The list is intentionally left small; additional terms can be added
     * as needed by the project.  See README for guidance on editing.
     */
    private static final List<String> STOPWORDS_KO = List.of(
            /* 예: "및", "그리고", "요", "주세요" 등 */
    );

    /** Pattern matching polite or filler phrases at the end of a query. */
    private static final Pattern TRAILING = Pattern.compile(
            "(알려줘|설명해줘|정리해줘|뭐지\\??|뭐야\\??|뭐냐\\??|뭐죠\\??|뭔가요\\??|누구냐\\??|누구야\\??|누구예요\\??|누구인가요\\??|누군가요\\??|무엇이냐\\??|어떤\\s*곳(?:이야|인가요|이니|이냐)?\\??|어디(?:야|냐|인가요|지)?\\??|좀\\s*찾아와|입니다)(?:\\s*[.?!])?\\s*$");
    /** Pattern matching labels at the beginning of a query (e.g. "검색어:"). */
    private static final Pattern LEADING  = Pattern.compile(
            "^(검색어\\s*:\\s*|질문\\s*:\\s*|Q\\s*:\\s*)", Pattern.CASE_INSENSITIVE);
    /** Pattern matching two or more consecutive whitespace characters. */
    private static final Pattern MULTISPC = Pattern.compile("\\s{2,}");
    /** Pattern matching "X이/가 뭐야/누구냐/어떤 곳..." queries to extract the entity anchor. */
    private static final Pattern ENTITY_WHAT = Pattern.compile(
            "^\\s*(.+?)(이|가)\\s*(?:어떤\\s*곳(?:이야|인가요|이니|이냐)?|뭐(?:야|냐|지|예요|에요|니|죠)?|뭔가요|무엇(?:이야|이냐|인가요|인지|입니까)?|어디(?:야|냐|인가요|지)?|누구(?:야|냐|니|예요|에요|지|인지|인가요|입니까)?|누군가요)\\s*[?？.!！。]*\\s*$");
    private static final Pattern HANGUL_ENDING = Pattern.compile("(?<!\\S)[가-힣]+[이가]$");
    /** ASCII/유니코드 따옴표 제거용 패턴: “ ” ‘ ’ ` ´ " ' */
    private static final Pattern QUOTE_CHARS =
            Pattern.compile("[\\u201C\\u201D\\u2018\\u2019\\u0060\\u00B4\"']");


    /**
     * Clean a raw user query by trimming, removing known leading/trailing
     * decorators, normalising whitespace, stripping common quote characters
     * and pruning stop words.  If the input is {@code null} or blank an
     * empty string is returned.
     *
     * @param raw the original query
     * @return a cleaned version of the query
     */
    public String clip(String raw) {
        if (raw == null || raw.isBlank()) {
            return "";
        }
        KoreanQueryNormalizer.NormalizedQuery normalized = KoreanQueryNormalizer.normalize(raw);
        String s = normalized.normalized().strip();
        if (s.isEmpty()) {
            return "";
        }
        QueryHygieneFilter.MaskedText masked = QueryHygieneFilter.maskProtectedSpans(s, normalized.protectedSpans());
        String work = masked.text();
        // Remove labels like "검색어:" at the front
        work = LEADING.matcher(work).replaceAll("");
        // Special-case: "X이/가 뭐야/어떤 곳..." 형태면 엔티티(X)만 추출
        var em = ENTITY_WHAT.matcher(work);
        if (em.matches() && hasSubjectParticle(work.substring(0, em.end(2)))) {
            work = em.group(1).strip();
        }
        // Remove polite suffixes or trailing filler words
        work = TRAILING.matcher(work).replaceAll("");
        // Collapse repeated whitespace
        work = MULTISPC.matcher(work).replaceAll(" ");
        // Remove common quotes (ASCII  Unicode quotes)
        work = QUOTE_CHARS.matcher(work).replaceAll("");
        // Simple stop word pruning: split on whitespace and drop tokens that match
        String[] tokens = work.split("\\s+");
        StringBuilder out = new StringBuilder();
        for (String tok : tokens) {
            boolean isStop = false;
            for (String sw : STOPWORDS_KO) {
                if (sw.equalsIgnoreCase(tok)) {
                    isStop = true;
                    break;
                }
            }
            if (!isStop) {
                if (out.length() > 0) out.append(' ');
                out.append(tok);
            }
        }
        return QueryHygieneFilter.restoreProtectedSpans(out.toString().trim(), masked.tokensByPlaceholder());
    }

    private static boolean hasSubjectParticle(String anchor) {
        var match = HANGUL_ENDING.matcher(anchor);
        if (!match.find()) return true;

        String word = match.group();
        try (var tokens = new KoreanTokenizer()) {
            tokens.setReader(new StringReader(word));
            var pos = tokens.addAttribute(PartOfSpeechAttribute.class);
            var offset = tokens.addAttribute(OffsetAttribute.class);
            boolean particle = false;
            tokens.reset();
            while (tokens.incrementToken()) {
                if (offset.startOffset() == word.length() - 1 && offset.endOffset() == word.length()
                        && pos.getLeftPOS() == POS.Tag.J && pos.getRightPOS() == POS.Tag.J) {
                    particle = true;
                }
            }
            tokens.end();
            return particle;
        } catch (IOException ignored) {
            return false;
        }
    }
}
