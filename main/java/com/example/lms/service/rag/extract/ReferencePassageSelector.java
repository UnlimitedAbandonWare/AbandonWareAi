package com.example.lms.service.rag.extract;

import org.jsoup.nodes.Document;
import org.jsoup.nodes.Element;

import java.text.BreakIterator;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

/** Selects complete passages under the exact symbol in a structured reference page. */
final class ReferencePassageSelector {
    private static final Pattern SUBJECT = Pattern.compile(
            "(?<![\\p{L}\\p{N}_.])[A-Za-z_]\\w{0,39}(?:\\.[A-Za-z_]\\w{0,39}){1,3}(?![\\p{L}\\p{N}_]|\\.[A-Za-z_])");
    private static final Pattern WORD = Pattern.compile("[\\p{L}\\p{N}_]{3,}");
    private static final Pattern SENTENCE_END = Pattern.compile("[.!?。！？][\"'”’»）)\\]]*$");
    private static final String EXCLUDED = "nav, aside, footer, blockquote, script, style, noscript, [hidden], [aria-hidden=true], "
            + "[role=navigation], [role=complementary]";
    private static final String HEADINGS = "h1, h2, h3, h4, h5, h6";
    private static final Set<String> QUESTION_WORDS = Set.of(
            "and", "the", "how", "what", "which", "when", "where", "why", "does", "with", "from", "for",
            "will", "would", "this", "that", "about", "explain", "describe", "please", "official", "documentation");
    private static final int MAX_QUERY_CHARS = 360;
    private static final int MAX_PARAGRAPHS = 12;
    private static final int MAX_BLOCK_CHARS = 1600;
    private static final int MAX_PASSAGE_CHARS = 400;

    private ReferencePassageSelector() {}

    static String subject(String question) {
        if (question == null || question.length() > MAX_QUERY_CHARS) return null;
        var matches = SUBJECT.matcher(question);
        if (!matches.find()) return null;
        String first = matches.group();
        while (matches.find()) {
            if (!first.equals(matches.group())) return null;
        }
        return first;
    }

    static Optional<List<String>> select(Document doc, String question, String subject) {
        var main = doc.selectFirst("main, [role=main], article");
        if (main != null && !visible(main)) return Optional.empty();
        var body = main == null ? doc.body() : main;
        if (body == null) return Optional.empty();
        var root = body.clone();
        root.select(EXCLUDED).remove();

        var definitions = root.select("dt[id]").stream()
                .filter(d -> SUBJECT.matcher(d.id()).matches())
                .filter(d -> d.nextElementSibling() != null && d.nextElementSibling().is("dd")).toList();
        var headings = root.select(HEADINGS).stream()
                .filter(h -> SUBJECT.matcher(h.id()).matches()
                        || h.select("code").stream().anyMatch(c -> SUBJECT.matcher(c.text()).matches()))
                .toList();
        if (definitions.isEmpty() && headings.isEmpty()) return Optional.empty();

        var anchors = words(question);
        anchors.removeAll(words(subject));
        anchors.removeAll(QUESTION_WORDS);
        if (anchors.size() < 2) return Optional.of(List.of());

        String title = doc.title();
        String headingContext = (title.isBlank() || title.length() > 100) ? subject : title + "\n" + subject;
        var candidates = new ArrayList<Candidate>();
        definitions.stream().filter(h -> subject.equals(h.id())).limit(2)
                .forEach(h -> collect(h.nextElementSibling().children(), headingContext, anchors, candidates));
        headings.stream()
                .filter(h -> subject.equals(h.id()) || h.select("code").stream().anyMatch(c -> subject.equals(c.text())))
                .limit(2).forEach(h -> collect(h.nextElementSiblings(), headingContext, anchors, candidates));

        return Optional.of(candidates.stream()
                .sorted(Comparator.comparingInt(Candidate::queryMatches).reversed()
                        .thenComparingInt(c -> c.text().length()))
                .map(Candidate::text).distinct().limit(12).toList());
    }

    private static void collect(Iterable<Element> scope, String context, Set<String> anchors, List<Candidate> out) {
        String previousTail = null;
        int paragraphs = 0;
        for (Element block : scope) {
            if (block.is(HEADINGS) || block.is("dl, section, article")) break;
            if (!block.is("p") || !visible(block)) {
                previousTail = null;
                continue;
            }
            if (++paragraphs > MAX_PARAGRAPHS) break;
            String paragraph = block.text();
            if (paragraph.length() > MAX_BLOCK_CHARS) {
                previousTail = null;
                continue;
            }
            List<String> sentences = sentences(paragraph);
            for (int i = 0; i < sentences.size(); i++) {
                String sentence = sentences.get(i);
                if (SENTENCE_END.matcher(sentence).find()) {
                    add(context, sentence, anchors, out);
                    if (previousTail != null) {
                        add(context, previousTail + (i == 0 ? "\n" : " ") + sentence, anchors, out);
                    }
                    previousTail = sentence;
                } else {
                    previousTail = null;
                }
            }
            if (sentences.isEmpty()) previousTail = null;
        }
    }

    private static boolean visible(Element element) {
        return element.closest(EXCLUDED) == null;
    }

    private static Set<String> words(String text) {
        var result = new HashSet<String>();
        WORD.matcher(text.toLowerCase(Locale.ROOT)).results().forEach(match -> result.add(match.group()));
        return result;
    }

    private static List<String> sentences(String paragraph) {
        var boundaries = BreakIterator.getSentenceInstance(Locale.ROOT);
        boundaries.setText(paragraph);
        var result = new ArrayList<String>();
        for (int start = boundaries.first(), end = boundaries.next(); end != BreakIterator.DONE;
             start = end, end = boundaries.next()) {
            result.add(paragraph.substring(start, end).strip());
        }
        return result;
    }

    private static void add(String context, String body, Set<String> anchors, List<Candidate> out) {
        if (context.length() + body.length() + 1 > MAX_PASSAGE_CHARS) return;
        Set<String> actualWords = words(body);
        int count = (int) anchors.stream().filter(actualWords::contains).count();
        if (count >= 2) out.add(new Candidate(context + "\n" + body, count));
    }

    private record Candidate(String text, int queryMatches) {}
}
