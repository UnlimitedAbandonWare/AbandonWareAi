package com.example.lms.service;

import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Pure literal answers for the workflow's direct-response path. */
public final class DeterministicLiteralAnswers {

    private static final Pattern KOREAN_NUMBER_ONLY_SUBTRACTION = Pattern.compile(
            "([+-]?\\d{1,9})\\s*에서\\s*([+-]?\\d{1,9})\\s*(?:을|를)\\s*빼면\\s*"
                    + "얼마(?:인가요|입니까|예요|야)?[?!.]*\\s*숫자\\s*만\\s*"
                    + "(?:답|말해)\\s*(?:해\\s*)?(?:주세요|줘)[?!.]*");

    private DeterministicLiteralAnswers() {
    }

    static String numberOnlyArithmetic(String text) {
        if (text == null || text.isBlank()) {
            return null;
        }
        String lower = text.toLowerCase(Locale.ROOT);
        boolean numberOnly = text.contains("\uC22B\uC790\uB9CC")
                || lower.contains("number only")
                || lower.contains("only the number")
                || Pattern.compile("\uACC4\uC0B0\\s*\uACB0\uACFC\uB9CC\\s*(?:\uC368|\uC801\uC5B4|\uC54C\uB824|\uB2F5\uD574)\\s*(?:\uC8FC\uC138\uC694|\uC918)")
                        .matcher(text).find();
        boolean numberOnlyNegated = Pattern.compile(
                "\\b(?:(?:do\\s+not|don't|dont)\\s+(?:answer|respond|give)(?:\\s+with)?\\s+"
                        + "|not\\s+)(?:only\\s+the\\s+number|number\\s+only)\\b")
                .matcher(lower)
                .find();
        boolean arithmeticQuestion = text.contains("\uC5BC\uB9C8")
                || text.contains("\uACC4\uC0B0")
                || lower.contains("what is")
                || lower.contains("calculate");
        if (numberOnlyNegated) {
            return null;
        }
        Matcher subtraction = KOREAN_NUMBER_ONLY_SUBTRACTION.matcher(text.strip());
        if (subtraction.matches()) {
            long left = Long.parseLong(subtraction.group(1));
            long right = Long.parseLong(subtraction.group(2));
            return Long.toString(left - right);
        }
        Matcher matcher = Pattern.compile(
                "(?<![\\p{L}\\p{N}.,+\\-*/^%\\u00d7xX])"
                + "([+-]?\\d{1,9})\\s*([+\\u00d7xX*]|\\uB354\\uD558\\uAE30|\\uACF1\\uD558\\uAE30)\\s*([+-]?\\d{1,9})"
                        + "(?![\\p{N}A-Za-z+\\-*/^%\\u00d7xX]|[.,]\\d)")
                .matcher(text);
        if (!matcher.find()) {
            return null;
        }
        String beforeExpression = text.substring(0, matcher.start());
        String afterExpression = text.substring(matcher.end());
        String operator = matcher.group(2);
        boolean addition = "+".equals(operator) || "\uB354\uD558\uAE30".equals(operator);
        boolean standaloneAddition = addition && beforeExpression.isBlank()
                && afterExpression.strip().matches("(?:=\\s*)?[?!.]*");
        if (!standaloneAddition && !(numberOnly && arithmeticQuestion)) {
            return null;
        }
        boolean chainedBefore = Pattern.compile(
                "[\\d)]\\s*[+\\-*/^%\\u00d7xX]\\s*\\(*\\s*$")
                .matcher(beforeExpression)
                .find();
        boolean chainedAfter = Pattern.compile(
                "^\\s*\\)*\\s*[+\\-*/^%\\u00d7xX]\\s*\\(*\\s*[+\\-]?\\d")
                .matcher(afterExpression)
                .find();
        if (chainedBefore || chainedAfter) {
            return null;
        }
        long left = Long.parseLong(matcher.group(1));
        long right = Long.parseLong(matcher.group(3));
        if (matcher.find()) {
            return null;
        }
        return String.valueOf(addition ? Math.addExact(left, right) : Math.multiplyExact(left, right));
    }
}
