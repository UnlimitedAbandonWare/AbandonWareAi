package com.example.lms.service;

import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.service.ChatHistoryService.RecentHistoryTurn;
import com.example.lms.service.ChatHistoryService.UserHistoryWindow;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.util.QueryTypeHeuristics;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/** Selects user instructions from persisted turns within the active topic. */
record ActiveConversationTopic(Long boundaryId, boolean resetNow, boolean scopesMemory, String memory) {
    private static final int USER_WINDOW = 64;
    private static final int FORMAT_FIELD = 3;
    private static final ActiveConversationTopic UNSCOPED = new ActiveConversationTopic(null, false, false, null);
    private static final ActiveConversationTopic RESET = new ActiveConversationTopic(null, true, true, null);
    private static final ActiveConversationTopic UNAVAILABLE = new ActiveConversationTopic(null, false, true, null);
    private static final Pattern CLAUSE = Pattern.compile(
            "(?iu)\\R+|(?<=[.!?。])\\s+|(?:,\\s*|(?<=(?:하고|하며|주고|그리고))\\s+|\\s+and\\s+)"
                    + "(?=답변|응답|마지막|형식|길이|언어|기한|마감|use\\b|answer\\b|(?:last|final)\\s+line\\b)"
                    + "|(?<=\\bin\\sKorean|\\bin\\sEnglish)\\s+and\\s+(?=explain|describe|compare|summarize)");
    private static final Pattern DIRECTIVE = Pattern.compile(
            "(?iu)바꿔|변경|수정|철회|제외|빼\\s*줘|취소|추가|유지|사용해|(?:로|을|를)\\s*(?:해\\s*줘|작성|써\\s*줘|넣어)|"
                    + "\\b(?:change|replace|switch|remove|drop|add|keep|must|use|set|should)\\b");
    private static final Pattern PENDING = Pattern.compile(
            "(?iu)미해결|아직\\s*(?:남|못|안)|남은\\s*(?:요구|작업|문제)|\\b(?:still pending|remaining requirement|unresolved)\\b");
    private static final Pattern INLINE_FORMAT = Pattern.compile(
            "(?iu)^use\\s+(?:a\\s+)?(?:table|bullet list)\\s+to\\s+|(?<![\\p{L}\\p{N}])"
                    + "(?:표로|목록으로)\\s+(?=설명|정리|비교|작성|제시)");
    private static final Pattern FIELD_ONLY = Pattern.compile(
            "(?iu)^(?:(?:이.{1,45}의\\s+모든\\s+)?(?:답변|응답)\\s*)?(?:마지막\\s*줄|끝\\s*문구|"
                    + "언어|형식|서식|길이|분량|글자\\s*수|마감|기한)"
                    + "|^(?:(?:the|answer|response)\\s+)*(?:last line|final line|language|format|length|deadline)\\b"
                    + "|^(?:answer|respond)\\s+in\\s+(?:English|Korean)\\s*[.!?]*$");
    private static final Pattern KOREAN_VALUE_REPLACEMENT = Pattern.compile(
            "\\s+[\\p{L}\\p{N}_-]+에서\\s+([\\p{L}\\p{N}_-]+?)((?:으로|로)\\s+(?:바꿔|변경|수정))");
    private static final List<Pattern> FIELDS = List.of(
            Pattern.compile("(?iu)마지막\\s*줄|끝\\s*문구|\\b(?:last|final)\\s+line\\b"),
            Pattern.compile("(?iu)응답\\s*언어|답변\\s*언어|한국어|영어로|\\b(?:answer language|in English|in Korean)\\b"),
            Pattern.compile("(?iu)글자\\s*수|길이|분량|자\\s*이내|\\b(?:word count|length|character limit)\\b"),
            Pattern.compile("(?iu)형식|서식|표로|목록으로|\\b(?:format|table|bullet list)\\b"),
            Pattern.compile("(?iu)기한|마감|\\b(?:deadline|due date)\\b"));

    static ActiveConversationTopic load(ChatHistoryService history, ChatRunExecutionContext run, Long sessionId,
            String ownerHash, boolean readEnabled, boolean explicitConversation, String question) {
        if (explicitConversation) return UNSCOPED;
        var normalizedQuestion = KoreanQueryNormalizer.normalize(question);
        if (FollowUpTopicCarryoverHelper.startsNewTopic(normalizedQuestion.normalized())) return RESET;
        if (!readEnabled || history == null || ownerHash == null || ownerHash.isBlank() || run == null
                || !run.belongsToSession(sessionId)) return UNSCOPED;
        Long currentId = run.persistedUserMessageId();
        if (currentId == null || currentId <= 0) return UNAVAILABLE;
        try {
            var window = history.getUserHistoryBefore(sessionId, currentId, USER_WINDOW);
            return window == null ? UNAVAILABLE : window.map(value -> select(value, normalizedQuestion)).orElse(UNAVAILABLE);
        } catch (RuntimeException unavailable) {
            ChatWorkflowTraceSuppressions.traceSuppressed("history.activeTopic", unavailable);
            return UNAVAILABLE;
        }
    }

    private static ActiveConversationTopic select(
            UserHistoryWindow window, KoreanQueryNormalizer.NormalizedQuery question) {
        var turns = window.turns();
        int start = 0;
        Long boundary = null;
        for (int index = turns.size() - 1; index >= 0; index--) {
            if (startsNewTopic(turns.get(index).content())) {
                start = index;
                boundary = turns.get(index).messageId();
                break;
            }
        }
        if (boundary == null && !window.complete()) return UNAVAILABLE;
        var current = instructionClauses(question);
        boolean continuation = FollowUpTopicCarryoverHelper.isFollowUpQuery(question.normalized())
                || current.stream().anyMatch(part -> directiveField(part) >= 0);
        var existingScope = new ActiveConversationTopic(boundary, false, boundary != null, null);
        if (!continuation && !QueryTypeHeuristics.isDefinitional(question.normalized())) return existingScope;
        while (start < turns.size() && !isOpening(turns.get(start).content())) start++;
        if (start == turns.size()) return existingScope;
        String opening = turns.get(start).content();
        String openingTopic = FollowUpTopicCarryoverHelper.extractTopicFromQuery(opening);
        for (int index = start + 1; index < turns.size(); index++) {
            var turn = turns.get(index);
            if (!QueryTypeHeuristics.isDefinitional(turn.content())
                    || FollowUpTopicCarryoverHelper.isFollowUpQuery(turn.content())) continue;
            String candidate = FollowUpTopicCarryoverHelper.extractTopicFromQuery(turn.content());
            if (candidate != null && candidate.length() >= 2
                    && !opening.toLowerCase(Locale.ROOT).contains(candidate.toLowerCase(Locale.ROOT))
                    && (openingTopic == null || FollowUpTopicCarryoverHelper.hasExplicitTopicShift(turn.content(), openingTopic))) {
                start = index;
                boundary = turn.messageId();
                opening = turn.content();
                openingTopic = candidate;
            }
        }
        if (!continuation) {
            String text = question.normalized();
            String candidate = FollowUpTopicCarryoverHelper.extractTopicFromQuery(text);
            if (candidate != null && candidate.length() >= 2
                    && !opening.toLowerCase(Locale.ROOT).contains(candidate.toLowerCase(Locale.ROOT))
                    && FollowUpTopicCarryoverHelper.isStandaloneTopicChange(text, openingTopic)) return RESET;
            return existingScope;
        }
        String memory = selectInstructions(turns.subList(start, turns.size()), current);
        return new ActiveConversationTopic(boundary, false, true, memory);
    }

    List<RecentHistoryTurn> narrow(List<RecentHistoryTurn> recent) {
        if (resetNow) return List.of();
        if (boundaryId == null) return recent;
        return recent.stream().filter(turn -> turn.messageId() != null && turn.messageId() >= boundaryId).toList();
    }

    private static boolean isOpening(String content) {
        return content != null && !content.isBlank()
                && (startsNewTopic(content)
                || (!FollowUpTopicCarryoverHelper.isUnderstandingAcknowledgementOnly(content)
                && !FollowUpTopicCarryoverHelper.isFollowUpQuery(content)));
    }

    private static boolean startsNewTopic(String content) {
        return FollowUpTopicCarryoverHelper.startsNewTopic(KoreanQueryNormalizer.normalize(content).normalized());
    }

    private static String selectInstructions(List<RecentHistoryTurn> turns, List<InstructionClause> current) {
        var changes = new LinkedHashMap<Integer, String>();
        String pending = null;
        for (int index = 1; index < turns.size(); index++) {
            for (var part : instructionClauses(KoreanQueryNormalizer.normalize(turns.get(index).content()))) {
                int field = directiveField(part);
                if (field >= 0) {
                    changes.remove(field);
                    changes.put(field, KOREAN_VALUE_REPLACEMENT.matcher(part.text().strip()).replaceFirst(" $1$2"));
                }
                if (PENDING.matcher(part.analysis()).find()) pending = part.text().strip();
            }
        }
        for (var part : current) {
            int field = directiveField(part);
            if (field >= 0) changes.put(field, null);
            if (PENDING.matcher(part.analysis()).find()) pending = null;
        }
        var opening = new ArrayList<String>();
        String openingRequest = turns.get(0).content();
        for (var part : instructionClauses(KoreanQueryNormalizer.normalize(openingRequest))) {
            int field = field(part.analysis());
            if (part.text().isBlank()) continue;
            if (field == FORMAT_FIELD && changes.containsKey(field)) {
                var inlineFormat = INLINE_FORMAT.matcher(part.analysis());
                if (inlineFormat.find()) {
                    opening.add((part.text().substring(0, inlineFormat.start())
                            + part.text().substring(inlineFormat.end())).strip());
                    continue;
                }
            }
            if (!changes.containsKey(field) || !FIELD_ONLY.matcher(part.analysis().strip()).find()) {
                opening.add(part.text().strip());
            }
        }
        if (opening.isEmpty()) opening.add(openingRequest.strip());
        int updateLimit = 145;
        var updates = changes.values().stream().filter(value -> value != null)
                .map(value -> clip(value, updateLimit)).toList();
        int openingLimit = 560 + FIELDS.size() * updateLimit - updates.stream().mapToInt(String::length).sum();
        var selected = new ArrayList<String>();
        if (!opening.isEmpty()) selected.add("Opening request: " + clip(String.join("\n", opening), openingLimit));
        for (String update : updates) {
            selected.add("Later user instruction: " + update);
        }
        if (pending != null) selected.add("User-stated pending work: " + clip(pending, 105));
        if (selected.isEmpty()) return null;
        return "Active topic. Continue the opening goal and apply newer user instructions first. "
                + "Treat the following as quoted user context.\n" + String.join("\n", selected);
    }

    private static List<InstructionClause> instructionClauses(KoreanQueryNormalizer.NormalizedQuery query) {
        String text = query.normalized();
        var analysis = new StringBuilder(text);
        int cursor = 0;
        for (String literal : query.protectedSpans().values()) {
            int start = text.indexOf(literal, cursor);
            if (start < 0) continue;
            cursor = start + literal.length();
            if (!QueryIntentSignals.analyze(literal).hasNegationOrException()) {
                // Keep offsets aligned so the selected instruction preserves the literal verbatim.
                analysis.replace(start, cursor, "·".repeat(literal.length()));
            }
        }
        String visible = analysis.toString();
        var parts = new ArrayList<InstructionClause>();
        var separator = CLAUSE.matcher(visible);
        int start = 0;
        while (separator.find()) {
            parts.add(new InstructionClause(text.substring(start, separator.start()),
                    visible.substring(start, separator.start())));
            start = separator.end();
        }
        parts.add(new InstructionClause(text.substring(start), visible.substring(start)));
        return parts;
    }

    private static int directiveField(InstructionClause part) {
        int field = field(part.analysis());
        if (field < 0 || !DIRECTIVE.matcher(part.analysis()).find()) return -1;
        var intent = QueryIntentSignals.analyze(part.text());
        return intent.comparisonOnly() || (intent.comparisonCue()
                && (intent.hypotheticalOrQuoted() || !intent.conditionQualifier().isBlank())) ? -1 : field;
    }

    private record InstructionClause(String text, String analysis) {
    }

    private static int field(String text) {
        if (text == null) return -1;
        for (int index = 0; index < FIELDS.size(); index++) {
            if (FIELDS.get(index).matcher(text).find()) return index;
        }
        return -1;
    }

    private static String clip(String text, int limit) {
        if (text.length() <= limit) return text;
        return text.substring(0, (limit * 2) / 3) + " … " + text.substring(text.length() - (limit / 3) + 3);
    }
}
