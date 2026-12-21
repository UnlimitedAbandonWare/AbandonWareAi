package com.example.lms.service;

import com.example.lms.prompt.PromptContext;
import java.util.List;
import java.util.regex.Pattern;

/** Recognizes output directives in the original request, before retrieval rewrites. */
final class ChatWorkflowOutputContract {
    private ChatWorkflowOutputContract() {}

    private static final Pattern QUOTED = Pattern.compile(
            "(?s)```.*?```|~~~.*?~~~|`[^`]*`|\"[^\"]*\"|“[^”]*”|‘[^’]*’|'[^'\\n]*'");
    // Exact JSON/code/numeric/token contracts remain owned by ExactOutputContractGuard.
    private static final Pattern SHAPE = Pattern.compile(
            "(?iu)(?:한\\s*(?:줄|문장)(?:로|만)?|두\\s*문장(?:으로|만)?|2\\s*문장(?:으로|만)?"
            + "|\\d+\\s*(?:자|글자)(?:\\s*(?:이내|내외|내|이하|정도|로|만|제한)|(?=\\s*[.!?]?\\s*$))"
            + "|(?:in|with)\\s+(?:one\\s+(?:line|sentence)|two\\s+sentences)"
            + "|\\b(?:one\\s+line|two\\s+sentences)\\b"
            + "|(?:under|within|at\\s+most|exactly)\\s+\\d+\\s+characters"
            + "|\\d+\\s+characters\\s+(?:or\\s+less|only))");
    private static final Pattern DIRECTIVE = Pattern.compile(
            "(?iu)(?:답(?:변)?|응답|출력|작성|써\\s*줘|말해|정리|요약|알려|설명해|반환|제시"
            + "|\\b(?:answer|reply|respond|return|output|print|write|summari[sz]e|explain)\\b)");
    private static final Pattern SOURCE = Pattern.compile(
            "(?iu)^(?:>|참고\\s*자료\\s*[:：]|원문\\s*[:：]|source\\s*[:：]|example\\s*[:：]|예시\\s*[:：])");
    private static final Pattern DESCRIPTION = Pattern.compile(
            "(?iu)\\b(?:returns|contains|says|said|is|are)\\b|(?:라고|라는|문구|예시|원문)");
    private static final Pattern NEGATED = Pattern.compile(
            "(?iu)\\b(?:do\\s+not|don't|never)\\b|하지\\s*말(?:고|아|라|아줘|아주세요)");
    private static final Pattern SELECTED_QUOTED_FORMAT = Pattern.compile(
            "(?iu)^\\s*(?:please\\s+)?(?:reply|respond|answer|return|output)\\s+(?:in|with)\\s+"
            + "(?:the\\s+)?format\\s+[\"“]([^\"”\\r\\n]+)[\"”]");

    static boolean suppressesExpansion(String originalQuestion) {
        if (originalQuestion == null || originalQuestion.isBlank()) return false;
        if (selectsQuotedFormat(originalQuestion)) return true;
        String outsideQuotes = QUOTED.matcher(originalQuestion).replaceAll(" ");
        for (String line : outsideQuotes.split("\\R")) {
            String text = line.strip();
            if (SOURCE.matcher(text).find()) continue;
            for (String sentence : text.split("(?<=[.!?。])\\s+")) {
                for (String clause : sentence.split("[,;；]|(?<=말고)")) {
                    if (NEGATED.matcher(clause).find()) continue;
                    boolean exact = com.example.lms.service.answer.ExactOutputContractGuard.suppressesExpansion(clause);
                    boolean shape = exact || SHAPE.matcher(clause).find();
                    if (!shape) continue;
                    if (DIRECTIVE.matcher(clause).find() || isBareShape(clause)) return true;
                    // Preserve bare contracts; descriptive source prose is not an instruction.
                    if (exact && !DESCRIPTION.matcher(clause).find()) return true;
                }
            }
        }
        return false;
    }

    private static boolean selectsQuotedFormat(String question) {
        String outsideFences = QUOTED.matcher(question).replaceAll(match -> {
            String value = match.group();
            return java.util.regex.Matcher.quoteReplacement(
                    value.startsWith("```") || value.startsWith("~~~") ? " " : value);
        });
        for (String line : outsideFences.split("\\R")) {
            if (SOURCE.matcher(line.strip()).find()) continue;
            for (String clause : line.split("[,;；]|(?<=말고)")) {
                if (NEGATED.matcher(clause).find()) continue;
                var selected = SELECTED_QUOTED_FORMAT.matcher(clause);
                if (selected.find() && com.example.lms.service.answer.ExactOutputContractGuard
                        .suppressesExpansion(selected.group(1))) return true;
            }
        }
        return false;
    }

    private static boolean isBareShape(String sentence) {
        String remainder = SHAPE.matcher(sentence).replaceAll("")
                .replaceAll("(?iu)\\bplease\\b|만|으로|로|[.!?。]", "").strip();
        return remainder.isEmpty();
    }

    static PromptContext apply(PromptContext context, String originalQuestion) {
        return apply(context, suppressesExpansion(originalQuestion));
    }

    static PromptContext apply(PromptContext context, boolean constrained) {
        if (!constrained) return context;
        // Only optional length/outline defaults change. Evidence, guard and privacy stay intact.
        return context.toBuilder().verbosityHint("brief").minWordCount(0).sectionSpec(List.of()).build();
    }

    static boolean allowsLengthPolicy(PromptContext context) {
        return context.minWordCount() != null && context.minWordCount() > 0;
    }
}
