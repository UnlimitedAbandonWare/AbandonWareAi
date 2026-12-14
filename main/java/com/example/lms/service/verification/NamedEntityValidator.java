// src/main/java/com/example/lms/service/verification/NamedEntityValidator.java
package com.example.lms.service.verification;

import com.example.lms.search.TraceStore;
import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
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
    private static final Pattern TEX_EXPRESSION = Pattern.compile(
            "(?<!\\\\)(?:\\\\[(][^\\r\\n]{1,512}?\\\\[)]|\\\\\\[[^\\r\\n]{1,512}?\\\\\\]|\\$[^$\\r\\n]{1,512}\\$)");
    private static final Pattern TEX_GREEK_OPERATOR = Pattern.compile(
            "(?<!\\\\)\\\\(?:Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Upsilon|Phi|Psi|Omega)"
                    + "(?=\\h+[a-z](?![\\p{L}\\p{N}_])|\\h*\\{[a-z]\\})");
    private static final Pattern LATIN_PROPER_ENTITY = Pattern.compile(
            "(?<![\\p{L}\\p{N}_])(?<name>[A-Z][\\p{Ll}\\p{N}]*(?:[·+&#'’-][\\p{L}\\p{N}]+)*"
                    + "(?:\\h+[A-Z][\\p{Ll}\\p{N}]*(?:[·+&#'’-][\\p{L}\\p{N}]+)*){0,3}"
                    + "|[A-Z0-9][A-Z0-9_+&#'’\\-.]{1,29}(?!\\.\\d))(?![\\p{L}\\p{N}_])");
    private static final Pattern KOREAN_PARTICLE_ENTITY = Pattern.compile(
            "(?<![\\p{L}\\p{N}_])(?<name>[\\p{L}\\p{N}_][\\p{L}\\p{N}_·+&#'’-]{1,29}?)"
                    + "(?=(?<particle>이랑|랑|으로|보다|처럼|에서|에게|한테|은|는|이|가|을|를|과|와|로|의)"
                    + "(?![\\p{L}\\p{N}_]))");
    private static final Pattern ANSWER_CITATION_SYNTAX = Pattern.compile(
            "(?<![\\\\`])(?:\\[W[1-9][0-9]{0,3}\\](?:\\(https?://[^\\s()]+\\)|(?!\\())"
                    + "|\\[[DV][1-9][0-9]{0,3}\\](?!\\())"
                    + "(?=\\h*(?:\\[[WVD][1-9]|[|.,;:!?（(。！？]|\\R|\\z))");
    private static final String DOTTED_VERSION = "[vV]?\\d+\\.\\d+(?:\\.\\d+)*";
    private static final Pattern VERSION_VALUE = Pattern.compile(DOTTED_VERSION);
    private static final String KOREAN_COPULA = "입니다|이다|이에요|예요";
    private static final String VERSION_OR_BRANCH = DOTTED_VERSION + "(?:\\.\\h*[xX])?";
    private static final Pattern VERSION_BRANCH_VALUE = Pattern.compile(VERSION_OR_BRANCH);
    private static final String VERSION_LABEL_PRODUCT = "(?:[A-Za-z][A-Za-z0-9_-]*\\h+){0,5}";
    private static final String VERSION_LABEL_MARKUP = "`{1,2}|\\*{1,2}";
    private static final Pattern VERSION_LINE_VALUES = Pattern.compile("\\h+" + versionLineAtom("firstMarkup")
            + "(?:\\h*(?:또는|와|과|[,/])\\h*" + versionLineAtom("nextMarkup") + "){0,3}"
            + "(?=(?:" + KOREAN_COPULA + ")(?![\\p{L}\\p{N}])|[!?]|\\.(?![\\p{L}\\p{N}])|\\h*(?:\\R|\\z))");
    private static final Pattern VERSION_LABEL_PREFIX = Pattern.compile(
            "(?<![\\p{L}\\p{N}])" + DOTTED_VERSION + "(?:\\.\\h*[xX])?\\h+$");
    private static final Pattern VERSION_LABEL_VALUE = Pattern.compile("\\h+(?:"
            + VERSION_LABEL_PRODUCT + DOTTED_VERSION
            + "|" + VERSION_LABEL_PRODUCT + "(?<valueMarkup>" + VERSION_LABEL_MARKUP + ")" + DOTTED_VERSION + "\\k<valueMarkup>"
            + "|(?<fullMarkup>" + VERSION_LABEL_MARKUP + ")" + VERSION_LABEL_PRODUCT + DOTTED_VERSION + "\\k<fullMarkup>)"
            + "(?:\\h+\\(공식\\h+(?:발표|문서|릴리스\\h+노트)\\))?"
            + "(?=(?:\\h+버전)?(?:" + KOREAN_COPULA + ")(?![\\p{L}\\p{N}])"
            + "|(?:로|으로)\\h+(?:공개|발표|출시)되었(?:습니다|어요|다)(?![\\p{L}\\p{N}])"
            + "|\\.(?!\\d)|[!?]|\\h*(?:\\R|\\z))");
    private static final Pattern ENTITY_EDGE_PUNCTUATION = Pattern.compile(
            "^[\\s\"'“”‘’`\\[\\](),.;:!?]+|[\\s\"'“”‘’`\\[\\](),.;:!?]+$");
    private static final Pattern VERBISH_ENDING = Pattern.compile(
            "(?:합니다|입니다|습니다|해요|해줘|주세요|돼요|되어|이에요|예요|하다|된다|있다|없다|같다|싶다|"
                    + "보이다|들리다|가능하다|필요하다|때문이다)$");
    private static final Set<String> ENTITY_STOPWORDS = Set.of(
            "answer", "evidence", "source", "sources", "question", "user", "assistant", "comparison",
            "compare", "compared", "versus", "vs", "the", "and", "or", "which", "what", "who", "when",
            "where", "how", "why", "true", "false", "yes", "no", "this", "that", "these", "those",
            "there", "their", "with", "without", "from", "into", "about", "because", "based", "according",
            "답변", "근거", "출처", "질문", "사용자", "비교", "결과", "정보", "내용", "설명", "이유", "기능",
            "방법", "추천", "조합", "파티", "캐릭터", "무기", "빌드", "성능", "속도", "가격", "비용", "요금", "수수료", "단가", "품질",
            "안정성", "정확도", "효율", "배터리", "무게", "크기", "사양", "스펙", "버전", "모델", "제품", "기기",
            "장치", "시스템", "서비스", "서버", "코드", "데이터", "문서", "파일", "프로젝트", "세션", "작업",
            // Measurement and attribution labels carry particles without naming an entity.
            "센서", "간격", "주기", "샘플링", "길이", "높이", "횟수", "단위", "수치", "인용", "문장", "원문",
            "테스트", "검증", "확인", "지원", "발표", "업그레이드", "사람", "누구", "무엇", "어디", "언제", "어떻게", "왜", "다음", "먼저",
            "또한", "그리고", "하지만", "때문", "경우", "부분", "정도", "항목", "기준", "관점", "현재", "최근",
            "최신", "오늘", "여기", "저기", "그것", "이것", "저것", "전자", "후자", "중", "둘", "두", "하나",
            "가지", "개", "쪽", "위", "아래", "앞", "뒤", "동안");

    private static final Pattern STRICT_TECHNICAL_CODE_OR_VERSION = Pattern.compile(
            "(?:^\\d+\\.\\d+(?:\\.\\d+)*(?:\\.[xX])?$|^[vV]\\d+\\.\\d+(?:\\.\\d+)*(?:\\.[xX])?$"
                    + "|.*[-_].*|.*\\d.*)");
    private static final Pattern HANGUL_CHAR = Pattern.compile("\\p{IsHangul}");
    private static final Pattern ASCII_LETTER = Pattern.compile("[A-Za-z]");
    private static final Set<String> KOREAN_VERSION_LABELS = Set.of("라인", "릴리스", "패치");
    private static final Set<String> ENGLISH_PROSE_TITLE_STOPWORDS = Set.of(
            "for", "in", "on", "at", "by", "to", "of", "as", "if", "it", "its", "is", "are", "was", "were",
            "be", "been", "being", "an", "or", "not", "but", "so", "yet", "nor", "no", "yes", "all", "any",
            "some", "each", "every", "both", "few", "more", "most", "other", "such", "own", "same", "than",
            "too", "very", "just", "only", "now", "then", "here", "there", "when", "where", "why", "how",
            "what", "which", "who", "whom", "whose", "while", "during", "before", "after", "above", "below",
            "between", "under", "over", "through", "into", "out", "about", "against", "within", "without",
            "however", "therefore", "moreover", "furthermore", "additionally", "meanwhile", "consequently",
            "nevertheless", "nonetheless", "specifically", "especially", "generally", "typically", "usually",
            "actually", "basically", "essentially", "instead", "otherwise", "although", "though", "because",
            "since", "unless", "until", "whether", "example", "examples", "note", "notes", "summary",
            "conclusion", "overview", "step", "steps", "first", "second", "third", "finally", "key",
            "feature", "features", "benefit", "benefits", "issue", "issues", "problem", "problems",
            "result", "results", "value", "values", "type", "types", "method", "methods", "function",
            "functions", "system", "systems", "model", "models", "data", "code", "file", "files",
            "line", "lines", "list", "lists", "case", "cases", "part", "parts", "way", "ways",
            "time", "times", "use", "uses", "used", "using", "make", "makes", "made", "take", "takes",
            "give", "gives", "given", "find", "found", "show", "shows", "shown", "help", "helps",
            "keep", "keeps", "return", "returns", "returned", "check", "checks", "checked");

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
        var intent = QueryIntentSignals.analyze(claimText(text));
        var entities = answerModels(intent);
        entities.addAll(comparisonEntities(intent));
        entities.addAll(properNounEntities(intent.normalizedQuery(), true));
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
        return findUnsupportedEntities(answer, evidence, false);
    }

    private List<String> findUnsupportedEntities(String answer, List<String> evidence, boolean trace) {
        LinkedHashSet<String> missing = new LinkedHashSet<>();
        if (answer == null || answer.isBlank()) {
            return List.of();
        }
        var intent = QueryIntentSignals.analyze(claimText(answer));
        var models = answerModels(intent);
        var operands = comparisonEntities(intent);
        var properNouns = properNounEntities(intent.normalizedQuery(), true);
        if (models.isEmpty() && operands.isEmpty() && properNouns.isEmpty()) {
            if (trace) traceEntityCheck(0, 0, 0, missing);
            return List.of();
        }
        List<String> excerpts = normalizedEvidence(evidence);
        if (!models.isEmpty()) {
            var known = new HashSet<String>();
            for (String excerpt : excerpts) {
                modelEntities(excerpt, true).forEach(entity -> known.add(modelKey(entity)));
            }
            models.stream().filter(entity -> !known.contains(modelKey(entity)))
                    .forEach(entity -> addMissing(missing, entity));
        }
        for (String entity : operands) {
            if (!containsEntity(models, entity) && !containsName(excerpts, entity)) {
                addMissing(missing, entity);
            }
        }
        for (String entity : properNouns) {
            if (!containsEntity(models, entity) && !containsEntity(operands, entity)
                    && !containsName(excerpts, entity)) {
                addMissing(missing, entity);
            }
        }
        if (trace) {
            Set<String> checked = new HashSet<>();
            models.forEach(entity -> checked.add(entityKey(entity)));
            operands.forEach(entity -> checked.add(entityKey(entity)));
            properNouns.forEach(entity -> checked.add(entityKey(entity)));
            traceEntityCheck(checked.size(), checked.size() - missing.size(), excerpts.size(), missing);
        }
        return new ArrayList<>(missing);
    }

    private static String claimText(String answer) {
        // Citation binding checks the original answer. Citation markers are not names.
        return answer == null ? null : ANSWER_CITATION_SYNTAX.matcher(answer).replaceAll(" ");
    }

    private static void traceEntityCheck(int checked, int matched, int evidenceInputs, Set<String> missing) {
        // These are fixed grammar labels. Unmatched names can originate in private input or model text.
        List<String> labels = missing.stream().map(name -> switch (name) {
            case "패치" -> "patch_label";
            case "릴리스" -> "release_label";
            case "계열", "라인" -> "branch_label";
            default -> "redacted";
        }).distinct().toList();
        String result = (missing.isEmpty() ? "matched" : "missing_in_evidence") + ":"
                + Math.min(checked, 999) + ":" + Math.min(matched, 999) + ":" + Math.min(evidenceInputs, 999)
                + ":" + (labels.isEmpty() ? "none" : String.join("_", labels));
        String firstKey = "factVerifier.entityCheck.first";
        if (TraceStore.get(firstKey) == null) TraceStore.put(firstKey, result);
        TraceStore.put("factVerifier.entityCheck.last", result);
    }

    /**
     * Finds unsupported entities using the requesting question as an additional contract.
     * Requested comparison operands must be visible in retrieved evidence, and an unrequested
     * proper noun occupying their comparison or substitution position is itself unsupported.
     */
    public List<String> findUnsupportedEntities(String question, String answer, List<String> evidence) {
        LinkedHashSet<String> missing = new LinkedHashSet<>(findUnsupportedEntities(answer, evidence));
        List<String> requested = requestedComparisonOperands(question);
        if (requested.isEmpty()) {
            return new ArrayList<>(missing);
        }
        List<String> excerpts = normalizedEvidence(evidence);
        LinkedHashSet<String> missingRequested = new LinkedHashSet<>();
        for (String operand : requested) {
            if (!containsName(excerpts, operand)) {
                missingRequested.add(operand);
                addMissing(missing, operand);
            }
        }
        if (!missingRequested.isEmpty()) {
            for (String substitute : substitutionCandidates(question, answer, excerpts, requested)) {
                addMissing(missing, substitute);
            }
        }
        return new ArrayList<>(missing);
    }

    public List<String> findUnsupportedEntitiesForRequest(String question, String answer, List<String> evidence) {
        return findUnsupportedEntities(question, answer, evidence);
    }

    private static List<String> requestedComparisonOperands(String question) {
        if (question == null || question.isBlank()) {
            return List.of();
        }
        return comparisonEntities(QueryIntentSignals.analyze(question));
    }

    private static Set<String> substitutionCandidates(
            String question,
            String answer,
            List<String> excerpts,
            List<String> requested) {
        LinkedHashSet<String> substitutes = new LinkedHashSet<>();
        if (answer != null && !answer.isBlank()) {
            String claim = claimText(answer);
            collectMismatchedComparisonOperands(comparisonEntities(QueryIntentSignals.analyze(claim)), requested, substitutes);
            explicitSubstitutionCandidates(claim, question, requested, substitutes);
            for (String candidate : properNounEntities(claim, true)) {
                if (!containsEntity(requested, candidate) && !mentionedInText(question, candidate)) {
                    addMissing(substitutes, candidate);
                }
            }
        }
        for (String excerpt : excerpts) {
            collectMismatchedComparisonOperands(comparisonEntities(QueryIntentSignals.analyze(excerpt)), requested, substitutes);
        }
        return substitutes;
    }

    private static void collectMismatchedComparisonOperands(
            List<String> candidateOperands,
            List<String> requested,
            Set<String> substitutes) {
        if (candidateOperands == null || candidateOperands.size() < 2) {
            return;
        }
        for (String candidate : candidateOperands) {
            if (!containsEntity(requested, candidate) && isPlausibleEntityCandidate(candidate)) {
                addMissing(substitutes, candidate);
            }
        }
    }

    private static void explicitSubstitutionCandidates(
            String answer,
            String question,
            List<String> requested,
            Set<String> substitutes) {
        for (String operand : requested) {
            if (operand == null || operand.isBlank()) {
                continue;
            }
            String quoted = Pattern.quote(operand.strip());
            Matcher parenthetical = Pattern.compile(
                    "(?iu)" + WORD_START + quoted + "\\s*[（(](?<alias>[^)）]{1,80})[)）]")
                    .matcher(answer);
            while (parenthetical.find()) {
                addExplicitSubstitute(parenthetical.group("alias"), question, requested, substitutes);
            }
            Matcher replacement = Pattern.compile(
                    "(?iu)" + WORD_START + quoted
                            + "\\s*(?:라고\\s+하셨지만|대신|instead\\s+of|rather\\s+than)\\s*"
                            + "(?<alias>[\\p{L}\\p{N}_][\\p{L}\\p{N}_·+&#'’-]{0,39})")
                    .matcher(answer);
            while (replacement.find()) {
                addExplicitSubstitute(replacement.group("alias"), question, requested, substitutes);
            }
        }
    }

    private static void addExplicitSubstitute(
            String rawCandidate,
            String question,
            List<String> requested,
            Set<String> substitutes) {
        String candidate = cleanEntityCandidate(rawCandidate);
        if (isPlausibleEntityCandidate(candidate) && !containsEntity(requested, candidate)
                && !mentionedInText(question, candidate)) {
            addMissing(substitutes, candidate);
        }
    }

    private static Set<String> properNounEntities(String text, boolean includeKoreanParticleNames) {
        LinkedHashSet<String> entities = new LinkedHashSet<>();
        if (text == null || text.isBlank()) {
            return entities;
        }
        // A TeX symbol before a variable is not a name. Keep operands, names and the original claim intact.
        if (text.indexOf('\\') >= 0) {
            text = TEX_EXPRESSION.matcher(text).replaceAll(math ->
                    Matcher.quoteReplacement(TEX_GREEK_OPERATOR.matcher(math.group()).replaceAll(" ")));
        }
        Matcher latin = LATIN_PROPER_ENTITY.matcher(text);
        while (latin.find()) {
            addPlausibleEntity(entities, latin.group("name"));
        }
        if (includeKoreanParticleNames) {
            Matcher korean = KOREAN_PARTICLE_ENTITY.matcher(text);
            while (korean.find()) {
                String candidate = korean.group("name");
                // Recognize known common nouns used as a 하다 modifier, e.g. 확인하는.
                if ("는".equals(korean.group("particle")) && candidate.endsWith("하")
                        && ENTITY_STOPWORDS.contains(candidate.substring(0, candidate.length() - 1))) {
                    continue;
                }
                if (!addVersionFromLabel(text, korean, entities)) addPlausibleEntity(entities, candidate);
            }
        }
        return entities;
    }

    private static String versionLineAtom(String markupGroup) {
        return VERSION_LABEL_PRODUCT + "(?:" + VERSION_OR_BRANCH
                + "|(?<" + markupGroup + ">" + VERSION_LABEL_MARKUP + ")" + VERSION_LABEL_PRODUCT
                + VERSION_OR_BRANCH + "\\k<" + markupGroup + ">)";
    }

    private static boolean addVersionFromLabel(String text, Matcher label, Set<String> entities) {
        String name = label.group("name");
        if ("라인".equals(name) || "계열".equals(name)) {
            if (VERSION_LABEL_PREFIX.matcher(text).region(Math.max(0, label.start() - 40), label.start()).find()) {
                return true;
            }
            var branches = VERSION_LINE_VALUES.matcher(text).region(label.end("particle"), text.length());
            if (!branches.lookingAt()) return false;
            VERSION_BRANCH_VALUE.matcher(branches.group()).results()
                    .forEach(version -> addPlausibleEntity(entities, MODEL_SPACING.matcher(version.group()).replaceAll("")));
            return true;
        }
        if (!"릴리스".equals(name) && !"패치".equals(name)) return false;
        var assertion = VERSION_LABEL_VALUE.matcher(text).region(label.end("particle"), text.length());
        if (!assertion.lookingAt()) return false;
        // Treat the grammatical label as metadata while still checking the concrete version value.
        var version = VERSION_VALUE.matcher(assertion.group());
        if (version.find()) addPlausibleEntity(entities, version.group());
        return true;
    }

    private static void addPlausibleEntity(Set<String> entities, String rawCandidate) {
        String candidate = cleanEntityCandidate(rawCandidate);
        if (isPlausibleEntityCandidate(candidate)) {
            entities.add(candidate);
        }
    }

    private static String cleanEntityCandidate(String rawCandidate) {
        if (rawCandidate == null) {
            return "";
        }
        return ENTITY_EDGE_PUNCTUATION.matcher(rawCandidate.strip()).replaceAll("").strip();
    }

    private static boolean isPlausibleEntityCandidate(String candidate) {
        if (candidate == null || candidate.isBlank()) {
            return false;
        }
        String compact = entityKey(candidate);
        if (compact.length() < 2 || compact.length() > 40 || compact.matches("\\p{N}+")) {
            return false;
        }
        String lower = candidate.toLowerCase(Locale.ROOT).strip();
        return !ENTITY_STOPWORDS.contains(lower)
                && !ENTITY_STOPWORDS.contains(compact)
                && !VERBISH_ENDING.matcher(compact).find();
    }

    private static boolean mentionedInText(String text, String entity) {
        String compactText = entityKey(text);
        String compactEntity = entityKey(entity);
        return !compactText.isEmpty() && !compactEntity.isEmpty() && compactText.contains(compactEntity);
    }

    private static boolean containsEntity(Collection<String> entities, String entity) {
        if (entities == null || entity == null) {
            return false;
        }
        String key = entityKey(entity);
        for (String candidate : entities) {
            if (entityKey(candidate).equals(key)) {
                return true;
            }
        }
        return false;
    }

    private static String entityKey(String entity) {
        return entity == null ? "" : MODEL_SPACING.matcher(entity).replaceAll("").toLowerCase(Locale.ROOT);
    }

    private static void addMissing(Set<String> missing, String entity) {
        String candidate = cleanEntityCandidate(entity);
        if (!candidate.isBlank() && !containsEntity(missing, candidate)) {
            missing.add(candidate);
        }
    }

    private static List<String> normalizedEvidence(List<String> evidence) {
        return evidence == null ? List.of() : evidence.stream()
                .filter(Objects::nonNull)
                .map(text -> KoreanQueryNormalizer.normalize(text).normalized())
                .toList();
    }

    private static boolean containsName(List<String> excerpts, String name) {
        String value = Pattern.quote(name);
        String boundary = WORD_END;
        if (VERSION_BRANCH_VALUE.matcher(name).matches()) {
            String version = Character.toLowerCase(name.charAt(0)) == 'v' ? name.substring(1) : name;
            value = version.toLowerCase(Locale.ROOT).endsWith(".x")
                    ? "v?" + Pattern.quote(version.substring(0, version.length() - 2)) + "\\.\\h*x"
                    : "v?" + Pattern.quote(version);
            boundary = "(?![.+-][\\p{L}\\p{N}])(?:(?=(?:" + KOREAN_COPULA
                    + ")(?![\\p{L}\\p{N}_]))|" + WORD_END + ")";
        }
        var mention = Pattern.compile("(?iu)" + WORD_START + value + boundary);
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
        List<String> missing = findUnsupportedEntities(answer, evidence, true);
        return new ValidationResult(!missing.isEmpty(), missing);
    }

    public ValidationResult validateAnswerEntities(String question, String answer, List<String> evidence) {
        List<String> missing = findUnsupportedEntities(question, answer, evidence);
        return new ValidationResult(!missing.isEmpty(), missing);
    }

    public ValidationResult validateAnswerEntitiesAgainstRequest(String question, String answer, List<String> evidence) {
        return validateAnswerEntities(question, answer, evidence);
    }

    /**
     * Filters raw lexical mismatches before FactVerifierService rejects an ordinary answer early,
     * keeping high-signal model IDs, versions, comparison operands, structured codes, and proper nouns
     * while avoiding false rejections on ordinary Korean particle nouns and prose function words.
     */
    public static List<String> filterVerifierBlockingEntities(String question, String answer, List<String> missingEntities) {
        if (missingEntities == null || missingEntities.isEmpty()) {
            return List.of();
        }
        var answerIntent = QueryIntentSignals.analyze(claimText(answer));
        var models = answerModels(answerIntent);
        var requestedOperands = requestedComparisonOperands(question);
        var answerOperands = comparisonEntities(answerIntent);
        boolean hasComparisonContext = !requestedOperands.isEmpty() || !answerOperands.isEmpty()
                || (question != null && question.matches("(?iu).*\\b(?:compare|versus|vs)\\b.*|.*비교.*"));
        var kept = new LinkedHashSet<String>();
        for (String raw : missingEntities) {
            String candidate = cleanEntityCandidate(raw);
            if (candidate.isBlank()) {
                continue;
            }
            if (containsEntity(models, candidate)
                    || VERSION_BRANCH_VALUE.matcher(candidate).matches()
                    || VERSION_VALUE.matcher(candidate).matches()
                    || KOREAN_VERSION_LABELS.contains(candidate)
                    || containsEntity(answerOperands, candidate)
                    || containsEntity(requestedOperands, candidate)) {
                kept.add(candidate);
                continue;
            }
            if (STRICT_TECHNICAL_CODE_OR_VERSION.matcher(candidate).matches()
                    || (!HANGUL_CHAR.matcher(candidate).find() && ASCII_LETTER.matcher(candidate).find())) {
                String lower = candidate.toLowerCase(Locale.ROOT);
                if (!hasComparisonContext && ENGLISH_PROSE_TITLE_STOPWORDS.contains(lower)) {
                    continue;
                }
                if (!hasComparisonContext && question != null && mentionedInText(question, candidate)) {
                    continue;
                }
                kept.add(candidate);
            }
        }
        return new ArrayList<>(kept);
    }
}
