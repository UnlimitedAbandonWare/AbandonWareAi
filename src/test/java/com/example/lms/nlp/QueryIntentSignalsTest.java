package com.example.lms.nlp;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class QueryIntentSignalsTest {

    @ParameterizedTest
    @CsvSource({
            "HTTP와 HTTPS의 차이를 쉽게 설명해 줘.,true",
            "직류와 교류의 차이점을 설명해 주세요.,true",
            "캐시와 쿠키의 차이를 간단히 설명해줘,true",
            "최신 버전과 구버전의 차이를 설명해 줘,false",
            "A와 B의 가격 차이를 쉽게 설명해 줘,false",
            "오늘과 어제의 환율 차이를 설명해 줘,false",
            "A와 B의 사양 차이를 설명해 줘,false",
            "A와 B 중에 가격만 비교해 줘,false"
    })
    void explanatoryContrastsAreConceptsUnlessTheyNeedExternalFacts(String query, boolean expected) {
        assertEquals(expected, QueryIntentSignals.analyze(query).hasTimelessDefinitionCue());
    }

    @Test
    void treatsAnUnqualifiedPriceDifferenceAsAStandaloneComparison() {
        for (var operands : List.of(List.of("폴드6", "폴드7"), List.of("폴드 6", "폴드 7"),
                List.of("Galaxy Z Fold6", "Galaxy Z Fold7"))) {
            String question = operands.get(0) + "과 " + operands.get(1) + "의 가격 차이를 말해봐";
            var intent = QueryIntentSignals.analyze(question);
            assertEquals(operands, intent.comparisonOperands(), question);
            assertTrue(intent.hasExternalComparisonCue(), question);
            assertTrue(intent.comparisonOnly(), question);
            assertFalse(QueryIntentSignals.analyze(question + ". 그리고 출시일도 알려줘.").comparisonOnly());
        }
    }

    @Test
    void retainsBothProductNamesInParallelKoreanWebSearchPriceQuestions() {
        for (String question : List.of(
                "OpenAI Responses API의 현재 Standard 웹 검색과 Anthropic Claude API 웹 검색은 각각 1,000회당 얼마야? 각 서비스의 공식 가격 또는 웹 검색 문서를 해당 주장 옆에 인용해 줘.",
                "OpenAI Responses API와 Anthropic Claude API의 웹 검색 공식 가격을 비교해 줘.")) {
            var intent = QueryIntentSignals.analyze(question);
            assertEquals(List.of("OpenAI Responses API", "Anthropic Claude API"), intent.comparisonOperands(), question);
            assertTrue(intent.hasExternalComparisonCue(), question);
            assertFalse(intent.comparisonOnly(), question);
        }
        assertFalse(QueryIntentSignals.analyze(
                "OpenAI Responses API의 웹 검색은 1,000회당 얼마야?").hasExternalComparisonCue());
        assertFalse(QueryIntentSignals.analyze(
                "“OpenAI와 Anthropic의 웹 검색 공식 가격을 비교해 줘”라고 적어 줘.").hasExternalComparisonCue());
        assertFalse(QueryIntentSignals.analyze(
                "OpenAI와 Anthropic의 웹 검색 가격은 비교하지 말고 OpenAI 가격만 알려줘.").hasExternalComparisonCue());
        assertFalse(QueryIntentSignals.analyze(
                "OpenAI와 Anthropic의 웹 검색은 각각 1,000회당 얼마야? `local fixture` 기준.").hasExternalComparisonCue());
    }

    @Test
    void distinguishesBroadComparisonCuesFromFullyConsumedPairs() {
        var cue = QueryIntentSignals.analyze("뭐가 더 세냐?");
        assertTrue(cue.comparisonCue());
        assertFalse(cue.comparisonDetected());
        assertFalse(cue.comparisonOnly());

        var alias = QueryIntentSignals.analyze("EntityA (Alias) vs EntityB");
        assertEquals(List.of("EntityA", "EntityB"), alias.comparisonOperands());
        assertTrue(alias.comparisonOnly());
        assertTrue(QueryIntentSignals.analyze("아틀라스랑 보레알 중 누가 더 세냐？").comparisonOnly());
        assertTrue(QueryIntentSignals.analyze("아틀라스가 세냐？ 보레알이 세냐？").comparisonOnly());

        assertFalse(QueryIntentSignals.analyze("비교하지 마. 날씨 알려줘.").comparisonCue());
        assertFalse(QueryIntentSignals.analyze("“EntityA vs EntityB 비교”라고 적어 줘.").comparisonCue());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "아틀라스가 세냐? 보레알이 세냐? 날씨 알려줘.",
            "아틀라스가 세냐 보레알이 세냐 날씨 알려줘",
            "아틀라스보다 보레알이 세냐 날씨 알려줘",
            "아틀라스가 세냐, 보레알이 세냐, 보레알이 세냐?",
            "EntityA vs EntityB compare and show the weather",
            "EntityA vs EntityB weather tomorrow"
    })
    void refusesComparisonOnlyWhenTextRemains(String query) {
        var result = QueryIntentSignals.analyze(query);
        assertTrue(result.comparisonCue(), query);
        assertFalse(result.comparisonOnly(), query);
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "Maple vs Cedar 비교하지 말고 Alder vs Birch 중 누가 더 강해?",
            "Maple과 Cedar 비교할 필요 없고 Alder 대 Birch 가운데 뭐가 더 좋아?",
            "Maple과 Cedar 비교할 필요 없고 Alder vs Birch",
            "Maple과 Cedar 비교하지 않아도 돼. 대신 Alder와 Birch 차이 알려줘",
            "Maple과 Cedar 비교하지 않아도 돼 대신에 Alder와 Birch 비교좀",
            "Maple과 Cedar 비교하지 마. 반면 Alder와 Birch 차이좀요",
            "Maple과 Cedar 비교하지 마. 반면에 Alder와 Birch 비교해줘요",
            "Maple과 Cedar 비교하지 마. 그 대신 Alder vs Birch",
            "Maple과 Cedar 비교하지 마. 차라리 Alder랑 Birch 중에 뭐가 더 나아?",
            "Maple과 Cedar 비교하지 마. 오히려 Alder랑 Birch중머가더조음"
    })
    void extractsAnAffirmativeComparisonAfterCancellation(String raw) {
        var result = QueryIntentSignals.analyze(raw);
        assertTrue(result.hasNegationOrException());
        assertTrue(result.comparisonDetected());
        assertEquals(List.of("Alder", "Birch"), result.comparisonOperands());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "with cold cache", "without DNS", "under memory pressure", "during peak load",
            "at low power", "in production", "on bare metal", "for mobile clients",
            "via a local proxy", "using TLS", "over slow links", "across multiple regions"
    })
    void extractsTrailingEnglishPrepositionalConditions(String condition) {
        var result = QueryIntentSignals.analyze("Libra vs Cygnus " + condition);
        assertTrue(result.comparisonDetected());
        assertEquals(condition, result.conditionQualifier());
        assertEquals(List.of("Libra", "Cygnus"), result.comparisonOperands());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "Libra (Scales-1) (천칭자리) vs Cygnus (Swan-2) (백조자리)",
            "Libra(Scales (Old))(Alternate) 대 Cygnus (Swan)(백조자리)",
            "Libra (Scales) (Alternate) compared with Cygnus(Swan)(Alternate)"
    })
    void preservesAdjacentAndNestedAliasesOnlyInNormalizedText(String raw) {
        var result = QueryIntentSignals.analyze(raw);
        assertTrue(result.comparisonDetected());
        assertEquals(List.of("Libra", "Cygnus"), result.comparisonOperands());
        assertEquals(raw + ".", result.normalizedQuery());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "하고 Cygnus 비교좀요", "하고 Cygnus 비교좀", "하고 Cygnus 비교해줘요",
            "하고 Cygnus 차이좀요", "하고 Cygnus 차이점좀 알려줘",
            "랑 Cygnus중머가더조음", "랑 Cygnus중뭐가더좋음", "랑 Cygnus중누가더셈",
            "랑 Cygnus중뭐가더나음", "랑 Cygnus 중에 뭐가 더 나아?",
            "랑 Cygnus 중에서 누가 더 유리해?", "랑 Cygnus 중 어느 쪽이 더 좋아?",
            "랑 Cygnus 사이에서 뭐가 더 좋아?", "랑 Cygnus 가운데 누가 더 강해?",
            " vs Cygnus 중에 뭐가 더 나아?"
    })
    void isolatesOperandsFromAttachedRequestsAndChoiceTails(String pairTail) {
        var result = QueryIntentSignals.analyze("Libra" + pairTail);
        assertTrue(result.comparisonDetected());
        assertEquals(List.of("Libra", "Cygnus"), result.comparisonOperands());
        assertNull(result.domain());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "만약 전원이 꺼진 상태라면", "연결이 유선이라면", "가용 시간이 두 시간이면",
            "만일 예산이 늘어난다면", "전원이 차단된 경우에는", "최대 전압이 제한된 조건에서",
            "동일한 구성을 쓸 수 있으면"
    })
    void extractsEntireKoreanConditionalLeadIn(String condition) {
        var result = QueryIntentSignals.analyze(condition + ", Libra와 Cygnus를 비교해 줘");
        assertTrue(result.hypotheticalOrQuoted());
        assertTrue(result.comparisonDetected());
        assertEquals(condition, result.conditionQualifier());
        assertEquals(List.of("Libra", "Cygnus"), result.comparisonOperands());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "한국 라면 vs 군만두|한국 라면",
            "컵라면 대 군만두|컵라면",
            "컵라면, 군만두 중 뭐가 더 나아?|컵라면"
    })
    void keepsNounsWithConditionalLookingEndingsAsOperands(String raw, String left) {
        var result = QueryIntentSignals.analyze(raw);
        assertFalse(result.hypotheticalOrQuoted());
        assertEquals("", result.conditionQualifier());
        assertEquals(List.of(left, "군만두"), result.comparisonOperands());
    }

    @Test
    void doesNotTreatAChoiceMarkerAsASecondOperand() {
        var result = QueryIntentSignals.analyze("군만두 중에 뭐가 더 나아?");
        assertFalse(result.comparisonDetected());
        assertTrue(result.comparisonOperands().isEmpty());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "예외적으로 대기 노드는 제외하고|와 Cygnus를 비교해 줘",
            "낡은 스위치를 빼고|' vs Cygnus'",
            "예비 장치를 말고,|랑 Cygnus 중 누가 더 유리해?"
    })
    void stripsLeadingExceptionBeforeTheComparison(String exception, String pairTail) {
        var result = QueryIntentSignals.analyze(exception + " Libra" + pairTail);
        assertTrue(result.hasNegationOrException());
        assertTrue(result.comparisonDetected());
        assertEquals(List.of("Libra", "Cygnus"), result.comparisonOperands());
    }

    @ParameterizedTest
    @ValueSource(strings = {"제외하고", "빼고", "말고", "고려하고", "포함하고", "무시하고"})
    void excludesVerbEndingsFromTheListOfConjunctions(String verb) {
        var result = QueryIntentSignals.analyze("한 기준을 " + verb + " Libra를 비교해 줘");
        assertFalse(result.comparisonDetected());
        assertTrue(result.comparisonOperands().isEmpty());
    }

    @Test
    void keepsMultilineQuoteOpaqueToComparisonRecencyAndSpecialInput() {
        String quote = "\"오늘 Libra vs Cygnus？\r\n내일 v3.1.4 유지.\"";
        String raw = "인용 " + quote + " 요약해 줘";
        var result = QueryIntentSignals.analyze(raw);
        assertEquals(raw + ".", result.normalizedQuery());
        assertTrue(result.hypotheticalOrQuoted());
        assertFalse(result.comparisonDetected());
        assertFalse(result.hasRecencyCue());
        assertFalse(result.hasSpecialInput());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "Python vs Java under high concurrency|under high concurrency|Python|Java",
            "루비 vs 자바 with low memory|with low memory|루비|자바",
            "Swift versus Kotlin at scale|at scale|Swift|Kotlin",
            "Compare Hazelcast and Redis during peak load|during peak load|Hazelcast|Redis",
            "In production, Compare Rust and Go|In production|Rust|Go",
            "로터스랑 주니퍼 with TLS enabled 속도 비교해줘|with TLS enabled|로터스|주니퍼",
            "Is DuckDB faster than SQLite under read-heavy traffic?|under read-heavy traffic|DuckDB|SQLite",
            "Atlas vs Boreal with a 2.5 ms budget|with a 2.5 ms budget|Atlas|Boreal"
    })
    void extractsEnglishPrepositionalConditionsAcrossComparisonForms(
            String raw, String condition, String left, String right) {
        var result = QueryIntentSignals.analyze(raw);

        assertAll(
                () -> assertEquals(condition, result.conditionQualifier()),
                () -> assertTrue(result.comparisonDetected()),
                () -> assertEquals(List.of(left, right), result.entities()),
                () -> assertEquals(result.entities(), result.comparisonOperands())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "오로라가 빠르냐? 습도가 높아?",
            "모터가 강해? 실내 밝기가 높아?",
            "제이드가 세냐, 창고 온도가 낮아?",
            "기성 제품을 주문했다. 재고가 어느 정도 많아?",
            "케이블이 빠르냐? 별도로 배터리가 싸냐?"
    })
    void rejectsUnlinkedFactualQuestions(String raw) {
        var result = QueryIntentSignals.analyze(raw);

        assertFalse(result.comparisonDetected());
        assertTrue(result.entities().isEmpty());
        assertTrue(result.comparisonOperands().isEmpty());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "오로라 vs 솔라 비교할 필요 없어",
            "Atlas vs Boreal 비교를 할 필요는 없습니다",
            "노바랑 오리온 비교하는 건 필요 없어요",
            "이리스 vs 주노 비교하지 마",
            "오팔 vs 비취 비교 안 해도 돼",
            "비교 말고 사파이어 vs 토파즈 각각 설명해 줘",
            "오로라 vs 솔라 안 비교해도 돼"
    })
    void recognizesComparisonCancellationMorphology(String raw) {
        var result = QueryIntentSignals.analyze(raw);

        assertTrue(result.hasNegationOrException());
        assertFalse(result.comparisonDetected());
        assertTrue(result.entities().isEmpty());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "오로라랑 솔라는 비교할 필요 없고 노바랑 오리온 비교해 줘|노바|오리온",
            "소나무와 버드나무 비교하지 마, 단풍나무와 은행나무 비교해 줘|단풍나무|은행나무",
            "오팔 vs 비취 비교 안 해도 돼. 사파이어 vs 토파즈 비교해 줘|사파이어|토파즈",
            "이리스랑 주노 비교하지 말고 로터스랑 주니퍼 비교해 줘|로터스|주니퍼",
            "이리스 vs 주노 비교할 필요 없지만 로터스와 주니퍼의 차이 알려줘|로터스|주니퍼",
            "오팔랑 비취는 비교하지 말고 사파이어랑 토파즈 중 누가 더 강해?|사파이어|토파즈",
            "오로라와 솔라는 비교할 필요 없고 노바가 오리온보다 빨라?|노바|오리온",
            "Don't compare Atlas and Boreal. Is Cirrus faster than Delta?|Cirrus|Delta",
            "Don't compare Atlas and Boreal, instead compare Cirrus and Delta|Cirrus|Delta"
    })
    void cancellationLeavesTheAffirmativeClauseInScope(String raw, String left, String right) {
        var result = QueryIntentSignals.analyze(raw);

        assertTrue(result.hasNegationOrException());
        assertTrue(result.comparisonDetected());
        assertEquals(List.of(left, right), result.entities());
        assertEquals(result.entities(), result.comparisonOperands());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "Aurora (Polar Light) vs Solara (Sun Light)|Aurora|Solara",
            "오로라 (Aurora)와 솔라 (Solara)는 비교해 줘|오로라|솔라",
            "Compare Atlas (North, v1.0.1 (stable)) and Boreal (Cold Wind)|Atlas|Boreal",
            "오로라 (Aurora)가 세냐? 솔라 (Solara)는 강해?|오로라|솔라",
            "소나무 (Pine)가 버드나무 (Willow)보다 높아?|소나무|버드나무",
            "C++ (Cpp) compared with C# (C Sharp)|C++|C#",
            "Hound vs Alice in Wonderland|Hound|Alice in Wonderland"
    })
    void aliasesKeepCanonicalOperandNames(String raw, String left, String right) {
        var result = QueryIntentSignals.analyze(raw);

        assertTrue(result.comparisonDetected());
        assertEquals(List.of(left, right), result.entities());
        assertEquals(result.entities(), result.comparisonOperands());
        assertEquals(KoreanQueryNormalizer.normalize(raw).normalized(), result.normalizedQuery());
    }

    @ParameterizedTest
    @ValueSource(strings = {"최근에는", "요즘에는", "현재는", "오늘도", "최신으로", "최근부터", "오늘까지"})
    void recognizesRecencyWithProductiveParticleSuffixes(String cue) {
        assertTrue(QueryIntentSignals.analyze(cue + " 어떤 변화가 있나요?").hasRecencyCue());
    }

    @ParameterizedTest
    @ValueSource(strings = {"최신형 제품", "오늘날 사례", "최근접 알고리즘", "인용문 \"최근에는\""})
    void recencyRequiresAnIndependentStemOrParticle(String raw) {
        assertFalse(QueryIntentSignals.analyze(raw).hasRecencyCue());
    }

    @Test
    void deduplicatesParticleVariantsAlongsideADistinctSubject() {
        var result = QueryIntentSignals.analyze("오로라가 세냐? 오로라도 강해? 솔라가 세냐?");

        assertTrue(result.comparisonDetected());
        assertEquals(List.of("오로라", "솔라"), result.entities());
        assertEquals(result.entities(), result.comparisonOperands());
    }

    @ParameterizedTest
    @ValueSource(strings = {"오로라 vs 오로라도", "오로라만 세냐? 오로라 세냐?", "오로라 (Aurora) vs 오로라 (Polar Light)"})
    void equivalentOperandsDoNotFormAPublicComparison(String raw) {
        var result = QueryIntentSignals.analyze(raw);

        assertFalse(result.comparisonDetected());
        assertTrue(result.entities().isEmpty());
        assertEquals(result.entities(), result.comparisonOperands());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "원신에서 스커크가 세냐, 베스나가 세냐?|스커크|베스나",
            "스커크랑 베스나 중 누가 더 강해?|스커크|베스나",
            "스커크 vs 베스나|스커크|베스나",
            "스커크하고 베스나 성능 비교해 줘.|스커크|베스나",
            "스커크 베스나 누가 더 쌤|스커크|베스나",
            "Python vs Java|Python|Java",
            "갤럭시 S25랑 아이폰 16 중 뭐가 더 낫냐|갤럭시 S25|아이폰 16",
            "A가 좋냐 B가 우세하냐|A|B",
            "A, B 어느 쪽이 유리하냐?|A|B",
            "'제이드가 쎄냐，\n누리가 강하냐'|제이드|누리",
            "'제이드\n누리 어느 쪽이 유리해'|제이드|누리",
            "카누 Pro하고 메이플 2 성능 비교해줘|카누 Pro|메이플 2",
            "렌즈 A와 렌즈 B의 차이점 알려줘|렌즈 A|렌즈 B",
            "A보다 B가 더 강해?|A|B",
            "A가 B보다 빨라?|A|B",
            "Compare MacBook Pro and Dell XPS|MacBook Pro|Dell XPS",
            "C++ vs. C#|C++|C#",
            "What is the difference between Mercury and Venus?|Mercury|Venus",
            "Is Linux faster than Windows?|Linux|Windows",
            "Python or Java, which is better?|Python|Java",
            "Which is better, Python or Java?|Python|Java",
            "Python 3.12 versus Java 21|Python 3.12|Java 21"
    })
    void detectsStructuralComparisonsAndPreservesEntityNames(String raw, String left, String right) {
        var result = QueryIntentSignals.analyze(raw);

        assertAll(
                () -> assertEquals(raw, result.rawQuery()),
                () -> assertEquals(KoreanQueryNormalizer.normalize(raw).normalized(), result.normalizedQuery()),
                () -> assertTrue(result.comparisonDetected()),
                () -> assertEquals(List.of(left, right), result.entities())
        );
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "책상이나 소파 중 어느 쪽이 더 무거워?|책상|소파",
            "제습기나 공기청정기 중 어느 쪽이 더 조용해?|제습기|공기청정기",
            "걷거나 달리기 중 어느 쪽이 더 효과적이야?|걷|달리기",
            "선풍기또는 에어컨 중 어느 쪽이 더 조용해?|선풍기|에어컨",
            "기차혹은 버스 가운데 어느 쪽이 더 빨라?|기차|버스",
            "바나나 또는 아로니아 중 어느 쪽이 더 달아?|바나나|아로니아",
            "기차 혹은 버스 중 어느 쪽이 더 빨라?|기차|버스",
            "하나나 루나 중 누가 더 강해?|하나|루나",
            "김유나와 오하나 중 누가 더 강해?|김유나|오하나",
            "김유나 vs 오하나|김유나|오하나"
    })
    void extractsDisjunctiveChoicesAndPreservesNounsEndingInNa(String raw, String left, String right) {
        var result = QueryIntentSignals.analyze(raw);

        assertTrue(result.comparisonDetected());
        assertEquals(List.of(left, right), result.comparisonOperands());
    }

    @ParameterizedTest
    @ValueSource(strings = {"바나나 사용법을 알려줘", "김유나를 찾아줘", "루나 비교해줘", "바나나 어느 쪽이 더 달아?"})
    void doesNotTreatStandaloneNounSuffixAsAChoiceJoin(String raw) {
        var result = QueryIntentSignals.analyze(raw);

        assertFalse(result.comparisonDetected());
        assertTrue(result.comparisonOperands().isEmpty());
    }

    @Test
    void reportsDomainAndComparisonAxes() {
        var strength = QueryIntentSignals.analyze("원신에서 스커크가 세냐, 베스나가 세냐?");
        var performance = QueryIntentSignals.analyze("스커크하고 베스나 성능 비교해 줘.");
        var configured = QueryIntentSignals.analyze("전투 기준으로 A와 B 설정 비교해 줘");

        assertAll(
                () -> assertEquals("원신", strength.domain()),
                () -> assertEquals(List.of("강함"), strength.comparisonAxes()),
                () -> assertTrue(strength.compound()),
                () -> assertNull(performance.domain()),
                () -> assertEquals(List.of("성능"), performance.comparisonAxes()),
                () -> assertFalse(performance.compound()),
                () -> assertEquals("전투 기준으로", configured.conditionQualifier()),
                () -> assertEquals(List.of("A", "B"), configured.entities()),
                () -> assertEquals(List.of("전투", "설정"), configured.comparisonAxes())
        );
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "특정 조건에서는 원신에서는 루멘 vs 베스나|특정 조건에서는|원신",
            "고부하 상황에서는, 몬스터 헌터에서 루멘 vs 베스나|고부하 상황에서는|몬스터 헌터",
            "원신에서는 특정 조건에서는 루멘 vs 베스나|특정 조건에서는|원신",
            "몬스터 헌터에서 고부하 상황에서는 루멘 vs 베스나|고부하 상황에서는|몬스터 헌터"
    })
    void keepsDomainAndKoreanQualifierSeparateInEitherOrder(String raw, String condition, String domain) {
        var result = QueryIntentSignals.analyze(raw);
        assertAll(
                () -> assertEquals(condition, result.conditionQualifier()),
                () -> assertEquals(domain, result.domain()),
                () -> assertEquals(List.of("루멘", "베스나"), result.entities())
        );
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "Python vs Java under heavy load|under heavy load",
            "Is Python faster than Java in production?|in production",
            "Compare Python and Java at low latency|at low latency"
    })
    void extractsTrailingEnglishConditionWithoutChangingEntities(String raw, String condition) {
        var result = QueryIntentSignals.analyze(raw);
        assertAll(
                () -> assertEquals(condition, result.conditionQualifier()),
                () -> assertTrue(result.comparisonDetected()),
                () -> assertEquals(List.of("Python", "Java"), result.entities())
        );
    }

    @Test
    void resolvesChoiceIntentWithoutInventingReferencedNames() {
        var choice = QueryIntentSignals.analyze("둘 중 어느 캐릭터가 더 좋아?");
        var conditioned = QueryIntentSignals.analyze("특정 조건에서는 둘 중 누가 유리해?");

        assertAll(
                () -> assertTrue(choice.comparisonDetected()),
                () -> assertTrue(choice.hasCoreference()),
                () -> assertTrue(choice.entities().isEmpty()),
                () -> assertTrue(conditioned.comparisonDetected()),
                () -> assertTrue(conditioned.hasCoreference()),
                () -> assertEquals("특정 조건에서는", conditioned.conditionQualifier()),
                () -> assertEquals(List.of("유리"), conditioned.comparisonAxes())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "원신에서 스커크가 뭐야?",
            "스커크 세냐?",
            "원신에서 스커크가 세냐, 오늘 날씨 어때?",
            "스커크와 베스나 함께 써도 돼?",
            "새로운 모델 누가 담당해?",
            "인용 \"Python vs Java\" 유지",
            "인용 “A가 세냐？\nB가 세냐？” 유지",
            "A 세냐? A 세냐?"
    })
    void doesNotInferComparisonFromOneEntityOrQuotedAndUnrelatedText(String raw) {
        var result = QueryIntentSignals.analyze(raw);

        assertFalse(result.comparisonDetected());
        assertTrue(result.entities().isEmpty());
    }

    @ParameterizedTest
    @ValueSource(strings = {"루멘도", "루멘만", "루멘까지", "루멘조차", "루멘은", "루멘이", "루미는", "루미가"})
    void deduplicatesSubjectsWithAdditiveAndGrammaticalParticles(String marked) {
        String bare = marked.startsWith("루멘") ? "루멘" : "루미";
        var parallel = QueryIntentSignals.analyze(bare + " 세냐? " + marked + " 세냐?");
        var explicit = QueryIntentSignals.analyze(bare + " vs " + marked);
        assertAll(
                () -> assertFalse(parallel.comparisonDetected()),
                () -> assertTrue(parallel.entities().isEmpty()),
                () -> assertFalse(explicit.comparisonDetected()),
                () -> assertTrue(explicit.entities().isEmpty())
        );
    }

    @Test
    void extractsDistinctParallelSubjectsWithoutTheirParticles() {
        var result = QueryIntentSignals.analyze("루멘도 세냐? 베스나만 강해?");
        assertTrue(result.comparisonDetected());
        assertEquals(List.of("루멘", "베스나"), result.entities());
    }

    @Test
    void preservesExplicitEntityNamesWithParticleLikeFinalSyllables() {
        var result = QueryIntentSignals.analyze("한국 vs 인도");
        assertTrue(result.comparisonDetected());
        assertEquals(List.of("한국", "인도"), result.entities());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "루멘이 세냐? 오늘 날씨가 좋아?",
            "루멘이 세냐? 날씨가 좋아?",
            "루멘이 강해? 서울 날씨가 좋아?",
            "루멘이 세냐? 오늘 날씨 알려줘"
    })
    void doesNotUseIndependentWeatherRequestsAsComparisonSubjects(String raw) {
        var result = QueryIntentSignals.analyze(raw);
        assertAll(
                () -> assertFalse(result.comparisonDetected()),
                () -> assertTrue(result.entities().isEmpty()),
                () -> assertTrue(result.compound())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "스커크 말고 베스나 설명해줘",
            "스커크와 베스나 비교하지 말고 스커크만 알려줘",
            "A하고 B 비교하지 마세요",
            "Don't compare A and B; explain C",
            "Do not compare Python and Java"
    })
    void detectsNegationWithoutTurningCancelledComparisonsIntoRequests(String raw) {
        var result = QueryIntentSignals.analyze(raw);

        assertTrue(result.hasNegationOrException());
        assertFalse(result.comparisonDetected());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "루멘 vs 베스나 비교 안 해도 돼",
            "루멘 vs 베스나 비교하지 말고 루멘만 설명해 줘",
            "루멘 vs 베스나 비교는 빼고 각각 설명해 줘",
            "비교 말고 루멘 vs 베스나 각각 설명해 줘",
            "don't compare Python vs Java",
            "Python vs Java without comparing them",
            "no comparison between Python vs Java",
            "루멘 vs 베스나? 비교 안 해도 돼"
    })
    void explicitComparisonNegationSuppressesNamedPair(String raw) {
        var result = QueryIntentSignals.analyze(raw);
        assertAll(
                () -> assertTrue(result.hasNegationOrException()),
                () -> assertFalse(result.comparisonDetected()),
                () -> assertTrue(result.entities().isEmpty())
        );
    }

    @Test
    void cancellationDoesNotSuppressAnIndependentComparison() {
        var result = QueryIntentSignals.analyze("A와 B 비교하지 말고 C와 D 비교해 줘");

        assertAll(
                () -> assertTrue(result.hasNegationOrException()),
                () -> assertTrue(result.comparisonDetected()),
                () -> assertEquals(List.of("C", "D"), result.entities())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {"그거 알려줘", "저거 설명해줘", "아까 말한 것", "전자와 후자", "둘 중 하나", "the former"})
    void recognizesCoreference(String raw) {
        assertTrue(QueryIntentSignals.analyze(raw).hasCoreference());
    }

    @ParameterizedTest
    @ValueSource(strings = {"현재는", "오늘", "최근", "최신", "latest", "current", "today"})
    void recognizesRecency(String raw) {
        assertTrue(QueryIntentSignals.analyze(raw).hasRecencyCue());
    }

    @Test
    void flagsHypotheticalsAndSeparatelyRecognizesMultipleRequests() {
        var hypothesis = QueryIntentSignals.analyze("만약 고부하 조건에서는 둘 중 누가 유리해?");
        var compound = QueryIntentSignals.analyze("원신에서 스커크가 세냐, 오늘 날씨 어때?");

        assertAll(
                () -> assertTrue(hypothesis.hypotheticalOrQuoted()),
                () -> assertTrue(hypothesis.comparisonDetected()),
                () -> assertEquals("고부하 조건에서는", hypothesis.conditionQualifier()),
                () -> assertTrue(compound.compound()),
                () -> assertTrue(compound.hasRecencyCue()),
                () -> assertFalse(compound.comparisonDetected())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "https://example.com/v1.0.1",
            "C:\\project\\Sample.java",
            "src/main/Sample.java",
            "v1.0.1",
            "3.14ms",
            "600x600",
            "`compare(A, B)`",
            "```java\ncompare(A, B);\n```"
    })
    void recognizesSpecialInputWithoutInterpretingItAsARequest(String raw) {
        var result = QueryIntentSignals.analyze(raw);

        assertTrue(result.hasSpecialInput());
        assertFalse(result.comparisonDetected());
    }

    @Test
    void quotedTextIsOpaqueToRecencyNegationAndCoreference() {
        var result = QueryIntentSignals.analyze("인용 ‘그거 아니라고 말고 latest’ 확인");

        assertAll(
                () -> assertTrue(result.hypotheticalOrQuoted()),
                () -> assertFalse(result.hasSpecialInput()),
                () -> assertFalse(result.hasRecencyCue()),
                () -> assertFalse(result.hasNegationOrException()),
                () -> assertFalse(result.hasCoreference())
        );
    }

    @Test
    void resultIsDeterministicAndCollectionsAreImmutable() {
        String raw = "Python vs Java 성능 비교";
        var result = QueryIntentSignals.analyze(raw);

        assertAll(
                () -> assertEquals(result, QueryIntentSignals.analyze(raw)),
                () -> assertThrows(UnsupportedOperationException.class, () -> result.entities().add("Ruby")),
                () -> assertThrows(UnsupportedOperationException.class, () -> result.comparisonAxes().add("비용"))
        );
    }

    @Test
    void nullAndBlankAreSafe() {
        var nullResult = QueryIntentSignals.analyze(null);
        var blank = QueryIntentSignals.analyze(" \r\n\t");

        assertAll(
                () -> assertNull(nullResult.rawQuery()),
                () -> assertEquals("", nullResult.normalizedQuery()),
                () -> assertEquals(" \r\n\t", blank.rawQuery()),
                () -> assertEquals("", blank.normalizedQuery()),
                () -> assertFalse(blank.comparisonDetected()),
                () -> assertEquals(List.of(), blank.entities())
        );
    }
}
