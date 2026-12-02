package com.example.lms.service.rag.graph.reasoning;

import java.time.DateTimeException;
import java.time.LocalDate;
import java.util.HashSet;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Conservative explicit calendar-date extraction for textual relation reasoning. */
public final class RelationEventTime {
    private static final Pattern ISO_CANDIDATE = Pattern.compile(
            "(?<![\\d-])(\\d{4})-(\\d{1,2})-(\\d{1,2})(?![\\d-])");
    private static final Pattern KOREAN_DATE = Pattern.compile(
            "(?<!\\d)(\\d{4})\\s*년\\s*(\\d{1,2})\\s*월\\s*(\\d{1,2})\\s*일(?!\\d)");
    private static final Pattern MONTH_DAY = Pattern.compile(
            "(?<!\\d)(\\d{1,2})\\s*월\\s*(\\d{1,2})\\s*일(?!\\d)");
    private static final Pattern ENGLISH_APPROXIMATE = Pattern.compile(
            "(?iu)\\b(?:about|around|approximately|approx\\.?|circa|roughly|nearly|almost)\\b|"
                    + "\\b(?:or\\s+so|give\\s+or\\s+take)\\b");
    private static final Pattern KOREAN_APPROXIMATE = Pattern.compile(
            "(?:대략|무렵|전후|쯤)|(?:^|\\s)약(?=\\s*\\d)|(?:\\d|일)\\s*경(?=\\s|$|[.,;:!?)\\]])");

    private RelationEventTime() {
    }

    public static Optional<LocalDate> explicitDate(String text) {
        if (text == null || text.isBlank()
                || ENGLISH_APPROXIMATE.matcher(text).find()
                || KOREAN_APPROXIMATE.matcher(text).find()) {
            return Optional.empty();
        }

        Set<LocalDate> dates = new HashSet<>();
        boolean rejected = false;
        Matcher iso = ISO_CANDIDATE.matcher(text);
        while (iso.find()) {
            if (iso.group(2).length() != 2 || iso.group(3).length() != 2) {
                rejected = true;
            } else {
                rejected |= !addValidDate(dates, iso.group(1), iso.group(2), iso.group(3));
            }
        }

        Matcher korean = KOREAN_DATE.matcher(text);
        while (korean.find()) {
            rejected |= !addValidDate(dates, korean.group(1), korean.group(2), korean.group(3));
        }

        Matcher monthDay = MONTH_DAY.matcher(text);
        while (monthDay.find()) {
            if (!hasKoreanYearPrefix(text, monthDay.start())) {
                rejected = true;
            }
        }

        if (rejected || dates.size() != 1) {
            return Optional.empty();
        }
        return Optional.of(dates.iterator().next());
    }

    private static boolean addValidDate(Set<LocalDate> dates, String year, String month, String day) {
        try {
            dates.add(LocalDate.of(Integer.parseInt(year), Integer.parseInt(month), Integer.parseInt(day)));
            return true;
        } catch (DateTimeException | NumberFormatException invalid) {
            return false;
        }
    }

    private static boolean hasKoreanYearPrefix(String text, int monthStart) {
        int cursor = monthStart;
        while (cursor > 0 && Character.isWhitespace(text.charAt(cursor - 1))) {
            cursor--;
        }
        if (cursor == 0 || text.charAt(cursor - 1) != '년') {
            return false;
        }
        cursor--;
        while (cursor > 0 && Character.isWhitespace(text.charAt(cursor - 1))) {
            cursor--;
        }
        int end = cursor;
        while (cursor > 0 && Character.isDigit(text.charAt(cursor - 1))) {
            cursor--;
        }
        return end - cursor == 4 && (cursor == 0 || !Character.isDigit(text.charAt(cursor - 1)));
    }
}