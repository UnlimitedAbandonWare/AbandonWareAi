// src/main/java/com/example/lms/service/verification/NamedEntityValidator.java
package com.example.lms.service.verification;

import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

import org.springframework.stereotype.Component;


/**
 * A simple validator that extracts named entities from an answer and
 * verifies that those entities appear in the provided evidence.
 *
 * Candidates come from established model identifiers and explicit comparison
 * operands. Each candidate must match within an individual evidence excerpt.
 */
@Component
public class NamedEntityValidator {

    private static final String WORD_START = "(?<![\\p{L}\\p{N}_])";
    // Attached grammatical particles can follow an exact name, but name extensions cannot.
    private static final String WORD_END =
            "(?=(?:으로|에서|에게|부터|까지|보다|처럼|이라도|은|는|이|가|을|를|의|에|도|와|과|로|만)?"
                    + "(?![\\p{L}\\p{N}_]))";
    private static final Pattern EVIDENCE_MODEL_END = Pattern.compile(WORD_END);
    private static final Pattern MODEL_SPACING = Pattern.compile("\\s+");
    private static final List<Pattern> MODEL_IDENTIFIERS = List.of(
            modelPattern("\\bSnapdragon\\s*\\d+[A-Z]*" + WORD_END),
            modelPattern("\\bExynos\\s*\\d+[A-Z]*" + WORD_END),
            modelPattern("\\bA\\d+\\s*Bionic" + WORD_END),
            modelPattern("\\bCore\\s+Ultra\\s*\\d+" + WORD_END),
            modelPattern("\\bRyzen\\s+[3579]\\s+\\d{3,5}[A-Z]?" + WORD_END),
            modelPattern("스냅드래곤\\s*\\d+"),
            modelPattern("엑시노스\\s*\\d+"),
            modelPattern("바이오닉\\s*\\d+"));

    public static class ValidationResult {
        private final boolean entityMismatch;
        private final List<String> missingEntities;

        public ValidationResult(boolean entityMismatch, List<String> missingEntities) {
            this.entityMismatch = entityMismatch;
            this.missingEntities = missingEntities == null ? List.of() : missingEntities;
        }

        /** Returns true if any entities in the answer are not present in the evidence. */
        public boolean isEntityMismatch() {
            return entityMismatch;
        }

        /** Returns a list of entities that were not found in the evidence. */
        public List<String> getMissingEntities() {
            return missingEntities;
        }
    }

    public List<String> extractEntities(String text) {
        var intent = QueryIntentSignals.analyze(text);
        var entities = answerModels(intent);
        entities.addAll(comparisonEntities(intent));
        return new ArrayList<>(entities);
    }

    private static Set<String> answerModels(QueryIntentSignals.IntentSignalResult intent) {
        var models = modelEntities(intent.normalizedQuery(), false);
        if (intent.rawQuery() != null && !intent.rawQuery().equals(intent.normalizedQuery())) {
            var keys = new HashSet<String>();
            models.forEach(entity -> keys.add(modelKey(entity)));
            modelEntities(intent.rawQuery(), false).stream()
                    .filter(entity -> keys.add(modelKey(entity)))
                    .forEach(models::add);
        }
        return models;
    }

    private static Set<String> modelEntities(String text, boolean evidence) {
        var entities = new LinkedHashSet<String>();
        var boundary = EVIDENCE_MODEL_END.matcher(text);
        for (Pattern pattern : MODEL_IDENTIFIERS) {
            var matcher = pattern.matcher(text);
            while (matcher.find()) {
                if (!evidence || boundary.region(matcher.end(), text.length()).lookingAt()) {
                    entities.add(matcher.group());
                }
            }
        }
        return entities;
    }

    private static List<String> comparisonEntities(QueryIntentSignals.IntentSignalResult intent) {
        // A multiword comparison can have identified operands without consuming the entire text.
        return intent.comparisonDetected() && !intent.hypotheticalOrQuoted() && !intent.hasSpecialInput()
                ? intent.comparisonOperands() : List.of();
    }

    private static Pattern modelPattern(String identifier) {
        return Pattern.compile("(?i)" + identifier);
    }

    private static String modelKey(String entity) {
        return MODEL_SPACING.matcher(entity).replaceAll("").toLowerCase(Locale.ROOT);
    }

    /**
     * Finds all entities that appear in the answer but not in the provided evidence.
     *
     * @param answer   the answer text to check
     * @param evidence a collection of evidence strings; each may be a snippet or
     *                   aggregated context used to support the answer
     * @return a list of unsupported entities
     */
    public List<String> findUnsupportedEntities(String answer, List<String> evidence) {
        List<String> missing = new ArrayList<>();
        if (answer == null || answer.isBlank()) {
            return missing;
        }
        var intent = QueryIntentSignals.analyze(answer);
        var models = answerModels(intent);
        var operands = comparisonEntities(intent);
        if (models.isEmpty() && operands.isEmpty()) {
            return missing;
        }
        List<String> excerpts = evidence == null ? List.of() : evidence.stream()
                .filter(Objects::nonNull)
                .map(text -> KoreanQueryNormalizer.normalize(text).normalized())
                .toList();
        if (!models.isEmpty()) {
            var known = new HashSet<String>();
            for (String excerpt : excerpts) {
                modelEntities(excerpt, true).forEach(entity -> known.add(modelKey(entity)));
            }
            models.stream().filter(entity -> !known.contains(modelKey(entity))).forEach(missing::add);
        }
        for (String entity : operands) {
            if (!models.contains(entity) && !containsName(excerpts, entity)) {
                missing.add(entity);
            }
        }
        return missing;
    }

    private static boolean containsName(List<String> excerpts, String name) {
        var mention = Pattern.compile("(?iu)" + WORD_START + Pattern.quote(name) + WORD_END);
        return excerpts.stream().anyMatch(excerpt -> mention.matcher(excerpt).find());
    }

    /**
     * Validates that all extracted entities from the answer are present in the evidence.
     *
     * @param answer   the answer text to validate
     * @param evidence a collection of evidence strings
     * @return a ValidationResult with mismatch flag and missing entities list
     */
    public ValidationResult validateAnswerEntities(String answer, List<String> evidence) {
        List<String> missing = findUnsupportedEntities(answer, evidence);
        return new ValidationResult(!missing.isEmpty(), missing);
    }
}
