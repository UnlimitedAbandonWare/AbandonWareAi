package com.example.lms.nlp;

import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.QueryHygieneFilter;
import com.example.lms.search.TraceStore;
import com.example.lms.search.TypoNormalizer;
import com.example.lms.search.policy.SearchPolicyEngine;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.rag.EvidenceAnswerComposer;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.util.QueryTypeHeuristics;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;

import java.io.IOException;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class KoreanNlpMetamorphicRegressionTest {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private static final Set<String> CATEGORIES = Set.of(
            "punctuation", "comparatives", "colloquial-asr", "typos-spacing-loanwords", "synonyms",
            "entities-aliases", "ko-en-mixed", "compound-conditional", "multi-turn-coreference",
            "negation-hypothetical-quoted-exception", "recency-local-guards", "special-inputs");
    private static final Set<String> KINDS = Set.of("normal", "equivalent", "counterexample", "boundary");

    private final SearchDecisionService search = new SearchDecisionService();
    private final SearchPolicyEngine policy = new SearchPolicyEngine();
    private final EvidenceAnswerComposer composer = new EvidenceAnswerComposer();

    @Test
    void standaloneCompanyQuestionsPreserveTheNamedSubject() {
        Map.ofEntries(
                Map.entry("그런데 누리 베노트가 어떤 회사야?", "누리 베노트"),
                Map.entry("누리 베노트가 어떤 회사야?", "누리 베노트"),
                Map.entry("누리베노트가 어떤 회사야?", "누리베노트"),
                Map.entry("그런데 누리베노트는 어떤 회사인가요?", "누리베노트"),
                Map.entry("누리베노트가 뭐야?", "누리베노트"),
                Map.entry("그런데 누리베노트가 뭐야?", "누리베노트"),
                Map.entry("예시 홀딩스는 어떤 회사야?", "예시 홀딩스"),
                Map.entry("다온솔루션은 어떤 회사야?", "다온솔루션"),
                Map.entry("그런데, 7Q Labs는 무슨 회사인가요?", "7Q Labs"),
                Map.entry("늘 봄이는 어떤 회사입니까?", "늘 봄이"),
                Map.entry("푸른하는가는 무슨 회사인가요?", "푸른하는가"),
                Map.entry("주식회사 루노테는 어떤 회사야?", "주식회사 루노테"),
                Map.entry("노하고솔루션은 어떤 회사야?", "노하고솔루션"),
                Map.entry("인사내컴퍼니는 어떤 회사야?", "인사내컴퍼니"),
                Map.entry("블루 은은 어떤 회사야?", "블루 은"),
                Map.entry("헬리오 느는는 어떤 회사야?", "헬리오 느는"))
                .forEach((query, name) -> assertEquals(name, QueryTypeHeuristics.currentDefinitionSubject(query), query));
    }

    @Test
    void contextualOrCompoundCompanyQuestionsDoNotResolveToAnExternalName() {
        for (String query : List.of("우리 회사는 어떤 회사야?", "첨부 문서에서 본 회사는 어떤 회사야?",
                "누리베노트와 예시솔루션 비교해 줘", "그 회사는 어떤 회사야?", "위 예시에서 어떤 회사가 더 좋아?",
                "누리베노트 채용 공고를 검색해 줘", "비공개 프로젝트 회사는 무슨 회사인가요?",
                "그런데 해당 업체는 무슨 회사예요?", "기사에서 읽은 아틀라스는 무슨 회사야?",
                "A와 B는 어떤 회사야?", "최근 아틀라스는 어떤 회사야?", "예시 사내 TF는 어떤 회사야?")) {
            assertEquals(null, QueryTypeHeuristics.unqualifiedDefinitionName(query), query);
            assertEquals(null, QueryTypeHeuristics.currentDefinitionSubject(query), query);
        }
    }

    @Test
    void companyIdentityExcludesCoordinatedNamesDocumentAttributionAndBareLabels() {
        for (String query : List.of("가온하고 누리는 어떤 회사야?", "가온 하고 누리는 어떤 회사야?",
                "사내 문서에 따르면 누리는 어떤 회사야?", "다만 내부 자료에 따르면 누리는 어떤 회사야?",
                "문서에 따르면 누리는 어떤 회사야?", "자료에 따르면 누리는 어떤 회사야?",
                "보고서에 따르면 누리는 어떤 회사야?", "주식회사는 어떤 회사야?", "대표는 어떤 회사야?",
                "CEO는 어떤 회사야?", "협력사는 어떤 회사야?")) {
            assertNull(QueryTypeHeuristics.companyDefinitionSubject(query), query);
            assertNull(QueryTypeHeuristics.unqualifiedDefinitionName(query), query);
            assertNull(QueryTypeHeuristics.currentDefinitionSubject(query), query);
        }
    }

    @Test
    void everyCorpusAndHoldoutCaseSatisfiesItsOfflineContract() throws IOException {
        Dataset corpus = read("korean-nlp-metamorphic-corpus.json");
        Dataset holdout = read("korean-nlp-holdout-eval.json");
        verifyDataset(corpus, "corpus", 320, 380);
        verifyDataset(holdout, "holdout", 60, Integer.MAX_VALUE);
        assertTrue(Collections.disjoint(corpus.cases().stream().map(Fixture::id).toList(),
                holdout.cases().stream().map(Fixture::id).toList()), "fixture IDs must be split-disjoint");
        assertTrue(Collections.disjoint(queryKeys(corpus), queryKeys(holdout)),
                "queries must be split-disjoint after Unicode, whitespace and case normalization");
        assertTrue(Collections.disjoint(groupKeys(corpus), groupKeys(holdout)), "group IDs must be split-disjoint");
        assertNotNull(holdout.novelEntities());
        assertFalse(holdout.novelEntities().isEmpty());
        for (String entity : holdout.novelEntities()) {
            assertTrue(containsEntity(holdout, entity), () -> "unused holdout entity " + entity);
            assertFalse(containsEntity(corpus, entity), () -> "holdout entity leaked into corpus " + entity);
        }

        Eval corpusResult = evaluate(corpus);
        Eval holdoutResult = evaluate(holdout);
        System.out.println("CORPUS_METRICS: " + corpusResult.metrics()
                + " | HOLDOUT_METRICS: " + holdoutResult.metrics());
        assertAll(
                () -> assertEquals(corpus.cases().size(), corpusResult.passed(), corpusResult.failures().toString()),
                () -> assertEquals(holdout.cases().size(), holdoutResult.passed(), holdoutResult.failures().toString()));
    }

    private static Dataset read(String file) throws IOException {
        try (var input = KoreanNlpMetamorphicRegressionTest.class.getResourceAsStream("/nlp/" + file)) {
            assertNotNull(input, file);
            return JSON.readValue(input, Dataset.class);
        }
    }

    private static void verifyDataset(Dataset dataset, String split, int minimum, int maximum) {
        assertEquals(1, dataset.schemaVersion());
        assertEquals(split, dataset.split());
        List<Fixture> cases = dataset.cases();
        assertTrue(cases.size() >= minimum && cases.size() <= maximum, split + " size");
        assertEquals(CATEGORIES, cases.stream().map(Fixture::category).collect(Collectors.toSet()));
        assertEquals(KINDS, cases.stream().map(Fixture::kind).collect(Collectors.toSet()));
        Set<String> ids = new HashSet<>();
        for (Fixture fixture : cases) {
            assertNotNull(fixture.query(), fixture.id());
            assertTrue(ids.add(fixture.id()), () -> "duplicate ID " + fixture.id());
            assertFalse(fixture.expect().isEmpty(), () -> "missing assertions for " + fixture.id());
            if (fixture.group() != null) {
                assertTrue(fixture.expect().containsKey("operands") || fixture.expect().containsKey("carry"),
                        fixture.id() + " needs comparison operands or an expected carry subject");
            }
        }
        var groups = cases.stream().filter(f -> f.group() != null).collect(Collectors.groupingBy(Fixture::group));
        assertFalse(groups.isEmpty(), split + " equivalence groups");
        groups.forEach((group, members) -> assertTrue(members.stream().map(Fixture::query).distinct().count() >= 2,
                group + " needs at least two distinct queries"));
    }

    private Eval evaluate(Dataset dataset) {
        var observations = new HashMap<String, List<?>>();
        for (Fixture fixture : dataset.cases()) {
            if (fixture.group() != null || fixture.differsFrom() != null) {
                observations.put(fixture.id(), semanticSignature(fixture));
            }
        }
        for (Fixture fixture : dataset.cases()) {
            if (fixture.differsFrom() != null && !observations.containsKey(fixture.differsFrom())) {
                Fixture baseline = dataset.cases().stream().filter(f -> f.id().equals(fixture.differsFrom()))
                        .findFirst().orElseThrow(() -> new AssertionError(fixture.id() + " missing contrast baseline"));
                observations.put(baseline.id(), semanticSignature(baseline));
            }
        }

        var counts = new TreeMap<String, Integer>();
        var failures = new ArrayList<String>();
        var groupAnchors = new HashMap<String, List<?>>();
        int contrasts = 0;
        for (Fixture fixture : dataset.cases()) {
            counts.merge(fixture.category(), 1, Integer::sum);
            if (fixture.differsFrom() != null) contrasts++;
            try {
                verifyCase(fixture, observations, groupAnchors);
            } catch (AssertionError failure) {
                failures.add(fixture.id() + " " + failure.getMessage());
            } finally {
                TraceStore.clear();
            }
        }
        return new Eval(dataset.cases().size(), counts, groupKeys(dataset).size(), contrasts, failures);
    }

    private void verifyCase(Fixture fixture, Map<String, List<?>> observations, Map<String, List<?>> groupAnchors) {
        String query = fixture.query();
        var normalized = KoreanQueryNormalizer.normalize(query);
        var intent = QueryIntentSignals.analyze(query);
        assertAll(fixture.id(), fixture.expect().entrySet().stream().map(assertion -> (Executable) () ->
                verifyField(fixture, normalized, intent, assertion.getKey(), assertion.getValue())));
        List<?> signature = observations.get(fixture.id());
        if (fixture.group() != null) {
            List<?> first = groupAnchors.putIfAbsent(fixture.group(), signature);
            if (first != null) assertEquals(first, signature, "metamorphic group " + fixture.group());
        }
        if (fixture.differsFrom() != null) {
            assertNotEquals(observations.get(fixture.differsFrom()), signature,
                    "semantic contrast with " + fixture.differsFrom());
        }
    }

    private void verifyField(Fixture fixture, KoreanQueryNormalizer.NormalizedQuery normalized,
                             QueryIntentSignals.IntentSignalResult intent, String key, JsonNode expected) {
        String query = fixture.query();
        Object actual = switch (key) {
            case "comparison" -> intent.comparisonDetected();
            case "comparisonOnly" -> intent.comparisonOnly();
            case "operands" -> intent.comparisonOperands();
            case "condition" -> intent.conditionQualifier();
            case "compound" -> intent.compound();
            case "negation" -> intent.hasNegationOrException();
            case "quotedOrHypothetical" -> intent.hypotheticalOrQuoted();
            case "recency" -> intent.hasRecencyCue();
            case "special" -> intent.hasSpecialInput();
            case "protected" -> List.copyOf(normalized.protectedSpans().values());
            case "protectedCount" -> normalized.protectedSpans().size();
            case "normalized" -> normalized.normalized();
            case "normalizedContains" -> observedSubstrings(normalized.normalized(), expected);
            case "typoContains" -> observedSubstrings(TypoNormalizer.normalizeDeterministically(query), expected);
            case "hygieneContains" -> observedSubstrings(String.join(" ", sanitize(query)), expected);
            case "hygieneSize" -> sanitize(query).size();
            case "definitional" -> QueryTypeHeuristics.isDefinitional(normalized.normalized());
            case "alias" -> FollowUpTopicCarryoverHelper.resolveSessionAlias(fixture.history(), query);
            case "aliasQuery" -> FollowUpTopicCarryoverHelper.sessionAliasSearchQuery(query,
                    FollowUpTopicCarryoverHelper.resolveSessionAlias(fixture.history(), query));
            case "followUp" -> FollowUpTopicCarryoverHelper.isFollowUpQuery(query);
            case "topicReset" -> FollowUpTopicCarryoverHelper.startsNewTopic(normalized.normalized());
            case "carry" -> FollowUpTopicCarryoverHelper.extractTopicFromHistory(fixture.history(), query);
            case "evidenceSearch" -> SearchDecisionService.hasExplicitEvidenceSearchIntent(query);
            case "publicSearch" -> search.decideForPublicChat(query, 5).shouldSearch();
            case "searchOff" -> search.decide(query, SearchMode.OFF, null, 5).shouldSearch();
            case "policy" -> policy.decide(query, fixture.meta()).mode().name();
            case "expands" -> SelfAskSearchBudget.needsExpansion(query, List.of());
            case "abstains" -> EvidenceAnswerComposer.isNoRelevantEvidenceAnswer(
                    composer.compose(query, List.of(), true));
            default -> throw new AssertionError("unknown assertion field " + key);
        };
        assertEquals(expected, (JsonNode) JSON.valueToTree(actual), key);
    }

    private static List<?> semanticSignature(Fixture fixture) {
        if (fixture.expect().containsKey("carry")) {
            String carry = FollowUpTopicCarryoverHelper.extractTopicFromHistory(fixture.history(), fixture.query());
            return List.of(FollowUpTopicCarryoverHelper.isFollowUpQuery(fixture.query()),
                    carry == null ? "" : carry);
        }
        var intent = QueryIntentSignals.analyze(fixture.query());
        return List.of(intent.comparisonDetected(), intent.comparisonOnly(),
                intent.comparisonOperands(), intent.conditionQualifier(), intent.hasNegationOrException());
    }

    private static List<String> sanitize(String query) {
        return QueryHygieneFilter.sanitize(List.of(query), 1, 0.80);
    }

    private static List<String> observedSubstrings(String text, JsonNode expected) {
        var present = new ArrayList<String>();
        for (JsonNode term : expected) {
            if (text.contains(term.asText())) present.add(term.asText());
        }
        return present;
    }

    private static Set<String> queryKeys(Dataset dataset) {
        return dataset.cases().stream().map(Fixture::query)
                .map(query -> Normalizer.normalize(query, Normalizer.Form.NFKC)
                        .strip().replaceAll("\\s+", " ").toLowerCase(Locale.ROOT))
                .collect(Collectors.toSet());
    }

    private static Set<String> groupKeys(Dataset dataset) {
        return dataset.cases().stream().map(Fixture::group).filter(java.util.Objects::nonNull)
                .collect(Collectors.toSet());
    }

    private static boolean containsEntity(Dataset dataset, String entity) {
        return dataset.cases().stream().anyMatch(fixture -> fixture.query().contains(entity)
                || fixture.history().stream().anyMatch(turn -> turn.contains(entity)));
    }

    record Dataset(int schemaVersion, String split, List<String> novelEntities, List<Fixture> cases) {}

    record Fixture(String id, String category, String kind, String query, String group, String differsFrom,
                   List<String> history, Map<String, Object> meta, Map<String, JsonNode> expect) {
        Fixture {
            history = history == null ? List.of() : List.copyOf(history);
            meta = meta == null ? Map.of() : Map.copyOf(meta);
            expect = Collections.unmodifiableMap(new LinkedHashMap<>(expect));
        }
    }

    record Eval(int total, Map<String, Integer> categories, int groups, int contrasts, List<String> failures) {
        int passed() {
            return total - failures.size();
        }

        String metrics() {
            return "%d/%d passed categories=%d groups=%d contrasts=%d".formatted(
                    passed(), total, categories.size(), groups, contrasts);
        }
    }
}
