package com.example.lms.service;

import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.regex.Pattern;

/** Finds exact attachment excerpts for narrowly structured attachment-only requests. */
final class AttachmentFieldSubset {
    private static final String NO_SEARCH_ATTACHMENT =
            "(?:(?:외부|웹|인터넷)\\h*)?검색\\h*없이\\h+첨부(?:\\h*(?:파일|문서|자료|메모))?"
                    + "(?:에서(?:만)?|만\\h+(?:보고|참고해서))";
    private static final String MISSING_FIELD_INSTRUCTION =
            "(?:\\h*(?:적혀\\h*있지\\h*않은|기재되지\\h*않은|없는)\\h*항목은\\h*"
                    + "(?:없다고|미기재라고)\\h*(?:말해|적어|알려)\\h*(?:줘|주세요)[.?!]?)?";
    private static final Pattern KOREAN_REQUEST = Pattern.compile(
            "\\A(?:" + NO_SEARCH_ATTACHMENT + "|첨부(?:\\h*파일|\\h+(?:문서|메모))?(?:만\\h+(?:보고|참고해서)|에서만))\\h+"
                    + "(.+?)(?:을|를)\\h+(?:알려|말해|찾아)\\h*(?:줘|주세요)[.?!]?" + MISSING_FIELD_INSTRUCTION + "\\z");
    private static final Pattern ENGLISH_REQUEST = Pattern.compile(
            "(?i)\\A(?:from|using)\\h+(?:the\\h+)?attachment\\h+only,?\\h+"
                    + "(?:please\\h+)?(?:give me|tell me|list)\\h+(?:the\\h+)?(.+?)[.?!]?\\z");
    private static final Pattern KOREAN_SEPARATOR = Pattern.compile("(?:와|과)\\h+|\\h+(?:및|그리고)\\h+|\\h*,\\h*");
    private static final Pattern ENGLISH_SEPARATOR = Pattern.compile("(?i)\\h*,?\\h+and\\h+(?:the\\h+)?");
    private static final Pattern LABEL = Pattern.compile("\\p{L}[\\p{L}\\p{N}]{1,19}(?: [\\p{L}\\p{N}]{1,20}){0,2}");
    private static final String VALUE = "[\\p{L}\\p{N}][\\p{L}\\p{M}\\p{N} \\t,.%+()°/–−\\-]{0,99}";
    private static final Pattern MARKER = Pattern.compile("D[1-9]\\d*");

    private static final Pattern KOREAN_NOTICE_REQUEST = Pattern.compile(
            "\\A(?:" + NO_SEARCH_ATTACHMENT + "|(?:첨부(?:\\h*(?:파일|문서|자료|메모))?|(?:올린|붙인|첨부한|보낸|제공한)\\h+"
                    + "(?:(?:한|두|세|네|[1-5]개(?:의)?)\\h+)?(?:안내문|문장|파일|문서|본문|메모|내용|자료|텍스트))"
                    + "(?:만\\h+(?:보고|참고(?:로|해서)|써서|사용해서|근거로)|에서만))\\h+"
                    + "(.+?)(?:을|를)\\h+(?:각각\\h+)?(?:알려|말해|찾아)\\h*(?:줘|주세요)[.?!]?"
                    + MISSING_FIELD_INSTRUCTION + "\\z");
    private static final Pattern ENGLISH_NOTICE_SEPARATOR = Pattern.compile("(?i)\\h*,\\h*(?:and\\h+)?|\\h+and\\h+");
    private static final Pattern NOTICE_CITATION = Pattern.compile("\\[D[1-9]\\d*\\]");
    private static final Pattern NOTICE_ANSWER_SEPARATOR = Pattern.compile("\\R+|(?<=[.!?。！？])\\h+|[,，]\\h+");
    private static final String NOTICE_TIME = "(?:(?:오전|오후)\\h*)?\\d{1,2}시(?:\\h*\\d{1,2}분)?";
    private static final Pattern NOTICE_SCALAR = Pattern.compile(
            "(?iu)(?:(?:\\d{4}년\\h*)?\\d{1,2}월\\h*\\d{1,2}일"
                    + "(?:\\h+" + NOTICE_TIME + ")?|" + NOTICE_TIME
                    + "|\\d{1,2}:\\d{2}(?:\\h*[ap]m)?|[+-]?\\d+(?:[.,]\\d+)*(?:\\h*[%°\\p{L}]{1,8})?"
                    + "|무료|미정|미공개|없음|free|unknown|unavailable|not specified)");

    private static final Pattern OPENING_FIELD = Pattern.compile(
            "(?:문을\\h+)?여는\\h+(?:날|날짜)|(?<kind>개장|개관|개점)(?:일|\\h+날짜)");
    private static final Pattern OPENING_STATEMENT = Pattern.compile(
            "\\A\\p{L}{1,24}(?:\\h+\\p{L}{1,24}){0,7}(?:은|는|이|가)\\h+(?:\\d{4}년\\h+)?"
                    + "(?:[1-9]|1[0-2])월\\h+(?:[1-9]|[12]\\d|3[01])일(?:에)?\\h+"
                    + "(?:문을\\h+(?:연다|엽니다)|(?<kind>개장|개관|개점)(?:한다|합니다))[.。]?\\z");
    private static final Pattern DURATION_FIELD = Pattern.compile("최대\\h+(\\p{L}{2,20})\\h+시간");

    private AttachmentFieldSubset() {
    }

    // The caller must supply every sentence from one complete, current attachment.
    // The two-statement path requires a distinct opening and explicitly bounded duration.
    static Optional<Match> find(String query, List<String> completeAttachmentSentences) {
        if (query == null || query.length() > 160
                || completeAttachmentSentences == null || completeAttachmentSentences.isEmpty()
                || completeAttachmentSentences.size() > 3
                || completeAttachmentSentences.stream().anyMatch(java.util.Objects::isNull)) {
            return Optional.empty();
        }
        if (completeAttachmentSentences.size() == 2) {
            var pair = findTypedPair(query, completeAttachmentSentences);
            if (pair.isPresent()) return pair;
        }
        var koreanRequest = KOREAN_REQUEST.matcher(query.strip());
        boolean korean = koreanRequest.matches();
        var request = korean ? koreanRequest : ENGLISH_REQUEST.matcher(query.strip());
        if (!korean && !request.matches()) {
            return Optional.empty();
        }

        var separator = korean ? KOREAN_SEPARATOR : ENGLISH_SEPARATOR;
        String[] fields = separator.split(request.group(1), -1);
        if (fields.length != 2 || !LABEL.matcher(fields[0]).matches() || !LABEL.matcher(fields[1]).matches()
                || fields[0].equalsIgnoreCase(fields[1])) {
            return Optional.empty();
        }

        if (completeAttachmentSentences.size() > 1) {
            return korean ? findRecordField(fields, completeAttachmentSentences) : Optional.empty();
        }
        String sentence = completeAttachmentSentences.get(0).strip();
        for (int index = 0; index < fields.length; index++) {
            String supported = fields[index];
            String unconfirmed = fields[1 - index];
            if (isLabeledFact(sentence, supported)
                    && !sentence.toLowerCase(Locale.ROOT).contains(unconfirmed.toLowerCase(Locale.ROOT))) {
                return Optional.of(new Match(supported, List.of(sentence), List.of(unconfirmed), korean));
            }
        }
        return Optional.empty();
    }

    // A short record can have a title and one unrelated descriptor. Never drop arbitrary prose,
    // another record, a correction or an instruction while looking for an extractable value.
    private static final Pattern RECORD_TITLE = Pattern.compile("[가-힣 ]{0,18}(?:확인서|신청서|안내문|안내|메모|내역서|준비|일정)");
    private static final Pattern DESCRIPTOR = Pattern.compile(
            "(?:품목|품명|상품명|장소|운송 수단|분류)\\h*[:：]\\h*[가-힣A-Za-z0-9 ]{1,24}");

    private static Optional<Match> findRecordField(String[] fields, List<String> lines) {
        String title = lines.get(0).strip();
        if (!RECORD_TITLE.matcher(title).matches() || Arrays.stream(fields).anyMatch(title::contains)) return Optional.empty();
        for (int index = 0; index < fields.length; index++) {
            String supported = fields[index];
            String missing = fields[1 - index];
            String matched = null;
            for (int i = 1; i < lines.size(); i++) {
                String line = lines.get(i).strip();
                if (line.contains(missing)) {
                    matched = null;
                    break;
                }
                if (hasNoticeScalar(line, supported) && isLabeledFact(line, supported)) {
                    if (matched != null) return Optional.empty();
                    matched = line;
                } else if (line.contains(supported) || !DESCRIPTOR.matcher(line).matches()) {
                    matched = null;
                    break;
                }
            }
            if (matched != null) return Optional.of(new Match(supported, List.of(matched), List.of(missing), true));
        }
        return Optional.empty();
    }

    private static Optional<Match> findTypedPair(String query, List<String> completeAttachmentSentences) {
        var request = KOREAN_NOTICE_REQUEST.matcher(query.strip());
        if (!request.matches()) {
            return Optional.empty();
        }
        var fields = Arrays.stream(KOREAN_SEPARATOR.split(request.group(1), -1)).map(String::strip).toList();
        if (fields.size() != 3 || fields.stream().distinct().count() != 3
                || fields.stream().anyMatch(field -> !LABEL.matcher(field).matches())) {
            return Optional.empty();
        }

        var openings = fields.stream().filter(field -> OPENING_FIELD.matcher(field).matches()).toList();
        var durations = fields.stream().filter(field -> DURATION_FIELD.matcher(field).matches()).toList();
        if (openings.size() != 1 || durations.size() != 1) {
            return Optional.empty();
        }
        String opening = openings.get(0);
        String duration = durations.get(0);
        String unconfirmed = fields.stream().filter(field -> !field.equals(opening) && !field.equals(duration))
                .findFirst().orElseThrow();
        var sentences = completeAttachmentSentences.stream().map(String::strip).toList();
        if (sentences.stream().anyMatch(sentence -> sentence.length() > 160 || sentence.contains(unconfirmed))) {
            return Optional.empty();
        }

        var durationLabel = DURATION_FIELD.matcher(duration);
        if (!durationLabel.matches()) {
            return Optional.empty();
        }
        var maximum = Pattern.compile("\\A" + Pattern.quote(durationLabel.group(1))
                + "(?:은|는|이|가)\\h+최대\\h+[1-9]\\d{0,2}(?:\\.\\d{1,2})?\\h*(?:시간|분|초)"
                + "(?:이다|입니다)[.。]?\\z");
        boolean firstOpening = isOpeningOfKind(sentences.get(0), opening);
        boolean secondOpening = isOpeningOfKind(sentences.get(1), opening);
        if (firstOpening == secondOpening || !maximum.matcher(sentences.get(firstOpening ? 1 : 0)).matches()) {
            return Optional.empty();
        }
        return Optional.of(new Match(duration, sentences, List.of(unconfirmed), true));
    }

    private static boolean isOpeningOfKind(String sentence, String field) {
        var label = OPENING_FIELD.matcher(field);
        var statement = OPENING_STATEMENT.matcher(sentence);
        if (!label.matches() || !statement.matches()) {
            return false;
        }
        return label.group("kind") == null || statement.group("kind") == null
                || label.group("kind").equals(statement.group("kind"));
    }


    /**
     * Labels missing fields in a structured reply after the caller has authorized its attachment evidence.
     * A prose fragment may address a field indirectly, so any unrecognized clause suppresses the notice.
     */
    static String unconfirmedNotice(String query, String answer) {
        if (query == null || query.length() > 160 || answer == null || answer.length() > 1_200) {
            return "";
        }
        var koreanRequest = KOREAN_NOTICE_REQUEST.matcher(query.strip());
        boolean korean = koreanRequest.matches();
        var request = korean ? koreanRequest : ENGLISH_REQUEST.matcher(query.strip());
        if (!korean && !request.matches()) {
            return "";
        }
        var separator = korean ? KOREAN_SEPARATOR : ENGLISH_NOTICE_SEPARATOR;
        var fields = Arrays.stream(separator.split(request.group(1), -1)).map(String::strip).toList();
        if (fields.size() < 2 || fields.size() > 5 || fields.stream().anyMatch(field -> !LABEL.matcher(field).matches())
                || fields.stream().map(field -> field.toLowerCase(Locale.ROOT)).distinct().count() != fields.size()) {
            return "";
        }

        var remaining = new LinkedHashSet<>(fields);
        String content = NOTICE_CITATION.matcher(answer).replaceAll("").replace("**", "").strip();
        for (String clause : NOTICE_ANSWER_SEPARATOR.split(content)) {
            String line = clause.strip().replaceFirst("^(?:[-*+]\\h+|\\d{1,2}[.)]\\h+)", "");
            if (line.isBlank()) {
                continue;
            }
            var answered = fields.stream().filter(field -> hasNoticeScalar(line, field)).findFirst();
            if (answered.isEmpty() || !remaining.remove(answered.get())) {
                return "";
            }
        }
        if (remaining.isEmpty() || remaining.size() == fields.size()) {
            return "";
        }
        String missing = String.join(", ", remaining);
        return korean ? missing + " 항목은 이 첨부에서 확인하지 못했습니다."
                : "Could not confirm " + missing + " from this attachment.";
    }

    private static boolean hasNoticeScalar(String line, String field) {
        String separator = "(?:\\h*[:：]\\h*|(?:은|는|이|가)\\h+|\\h+(?:is|are)\\h+)";
        var label = Pattern.compile("(?iu)\\A" + Pattern.quote(field) + separator).matcher(line);
        if (!label.lookingAt()) {
            return false;
        }
        String value = line.substring(label.end()).strip()
                .replaceFirst("[.!?。！？]\\z", "").replaceFirst("(?:입니다|이에요|예요|이다)\\z", "").strip();
        return NOTICE_SCALAR.matcher(value).matches();
    }


    private static boolean isLabeledFact(String sentence, String field) {
        if (sentence.length() > 160) {
            return false;
        }
        String delimiter = "(?:\\h*[:：]\\h*|(?:은|는|이|가)\\h+|\\h+(?:is|are)\\h+)";
        return Pattern.compile("(?iu)\\A" + Pattern.quote(field) + delimiter + VALUE + "\\z").matcher(sentence).matches();
    }

    record Match(String supportedField, List<String> sourceSentences, List<String> unconfirmedFields, boolean korean) {
        Match {
            sourceSentences = List.copyOf(sourceSentences);
        }

        String sourceSentence() {
            return String.join(" ", sourceSentences);
        }
        // Format only after the caller has verified all exact rendered sentences and obtained their current citation.
        String answer(String marker) {
            if (marker == null || !MARKER.matcher(marker).matches()) {
                return "";
            }
            String field = unconfirmedFields.get(0);
            String notice = korean
                    ? field + " 항목은 이 첨부에서 확인하지 못했습니다."
                    : "Could not confirm " + field + " from this attachment.";
            return "“" + sourceSentence() + "” [" + marker + "]\n\n" + notice;
        }
    }
}

