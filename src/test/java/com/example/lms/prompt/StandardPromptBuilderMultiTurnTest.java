package com.example.lms.prompt;

import com.example.lms.domain.enums.VisionMode;
import com.example.lms.service.ChatHistoryService.RecentHistoryTurn;
import com.example.lms.service.postprocess.OutputSanitizer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

import java.util.ArrayList;
import java.util.List;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.*;

class StandardPromptBuilderMultiTurnTest {

    @Test
    void explicitTopicResetClearsLegacyMemoryAndHistoryBeforeGeneration() {
        String question = "주제를 바꿔서 철새의 이동 경로를 설명해 줘.";
        var context = PromptContext.builder().userQuery(question)
                .memory("Conversation summary:\nUser: Keep OldTopicSentinel in the response.")
                .history("User: Keep OldTopicSentinel in every answer.")
                .lastAssistantAnswer("OldTopicSentinel")
                .build();
        assertFalse(new StandardPromptBuilder().build(List.of(context), question).contains("OldTopicSentinel"));
    }

    private enum ContinuityCase {
        ELABORATION, REFERENCE, CORRECTION, CURRENT_TOPIC_RESET, EARLIER_TOPIC_RESET, COMPLEX_FOLLOW_UP
    }

    static Stream<Arguments> continuityCases() {
        return Stream.of("Kafka", "SQLite", "Bonsai", "Ikebana")
                .flatMap(topic -> Stream.of(ContinuityCase.values()).map(kind -> Arguments.of(topic, kind)));
    }

    @ParameterizedTest
    @MethodSource("continuityCases")
    void selectsTypedContextWithinTheExistingBudget(String topic, ContinuityCase kind) {
        String question = switch (kind) {
            case ELABORATION, EARLIER_TOPIC_RESET -> "좀 더 자세히 알려줘.";
            case REFERENCE -> "그게 뭐야?";
            case CORRECTION -> "그럼 21 말고 17로 바꿔 줘.";
            case CURRENT_TOPIC_RESET -> "새로운 주제: 종이접기 순서를 설명해 줘.";
            case COMPLEX_FOLLOW_UP -> "그럼 첫 번째 방법과 마지막 방법의 차이와 반례를 분석해 줘.";
        };
        String opener = topic + " 예제의 계획을 작성해 줘. " + "목표 설명. ".repeat(66) + " 반드시 밀리초 단위를 사용해.";
        String detail = "그럼 그 계획을 단계별로 설명해 줘. " + "관련 요청. ".repeat(74);
        var turns = new ArrayList<>(List.of(
                new RecentHistoryTurn(1L, "user", opener, 1),
                new RecentHistoryTurn(2L, "assistant", "첫 번째 방법. " + "이전 본문. ".repeat(100), 2)));
        if (kind == ContinuityCase.EARLIER_TOPIC_RESET) {
            turns.add(new RecentHistoryTurn(3L, "user", "새로운 주제: 종이접기. 종이는 정사각형을 사용해.", 3));
        } else {
            turns.add(new RecentHistoryTurn(3L, "user", detail, 3));
        }
        turns.add(new RecentHistoryTurn(4L, "assistant", "마지막 방법. " + "직전 설명. ".repeat(100), 4));
        turns.add(new RecentHistoryTurn(5L, "user", question, 5));
        var context = PromptContext.builder().userQuery(question).recentHistoryTurns(turns).build();
        String prompt = new StandardPromptBuilder().build(List.of(context), question);
        String label = "### RECENT CONVERSATION\n";
        int start = prompt.indexOf(label);
        String history = start < 0 ? "" : prompt.substring(start + label.length(), prompt.indexOf("\n\n", start));
        System.out.printf("continuity topic=%s case=%s historyChars=%d opener=%b latest=%b%n", topic, kind,
                history.length(), history.contains("반드시 밀리초 단위"), history.contains("마지막 방법."));
        assertTrue(history.length() <= 2_000);
        assertEquals(1, prompt.split(java.util.regex.Pattern.quote(question), -1).length - 1);
        if (kind == ContinuityCase.CURRENT_TOPIC_RESET) {
            assertTrue(history.isEmpty());
            return;
        }
        assertTrue(history.contains("마지막 방법."));
        if (kind == ContinuityCase.EARLIER_TOPIC_RESET) {
            assertTrue(history.contains("종이는 정사각형을 사용해."));
            assertFalse(history.contains(topic));
            assertFalse(history.contains("첫 번째 방법."));
        } else {
            assertTrue(history.contains(topic));
            assertTrue(history.contains("반드시 밀리초 단위"));
            assertTrue(history.contains("첫 번째 방법."));
        }
    }

    @Test
    void keepsAStandaloneOpeningWithADemonstrativeUnderHistoryPressure() {
        var turns = new ArrayList<RecentHistoryTurn>();
        turns.add(new RecentHistoryTurn(1L, "user",
                "Explain the rollout. For this walkthrough keep only three numbered steps.", 1));
        for (int i = 2; i <= 8; i++) {
            String role = i % 2 == 0 ? "assistant" : "user";
            String text = i % 2 == 0 ? "Latest project details. ".repeat(40) : "And then?";
            turns.add(new RecentHistoryTurn((long) i, role, text, i));
        }
        String question = "What else?";
        var context = PromptContext.builder().userQuery(question).recentHistoryTurns(turns).build();
        assertTrue(new StandardPromptBuilder().build(List.of(context), question)
                .contains("keep only three numbered steps"));
    }

    @Test
    void preservesTheSubstantiveAnswerAfterAThankYouExchange() {
        String question = "좀 더 자세히 알려줘.";
        var context = PromptContext.builder().userQuery(question).recentHistoryTurns(List.of(
                new RecentHistoryTurn(1L, "user", "Kafka의 동작을 설명해 줘.", 1),
                new RecentHistoryTurn(2L, "assistant", "핵심은 파티션의 순서 보장입니다.", 2),
                new RecentHistoryTurn(3L, "user", "감사합니다.", 3),
                new RecentHistoryTurn(4L, "assistant", "천만에요! 더 필요한 것이 있으면 말씀해 주세요.", 4)))
                .build();
        assertTrue(new StandardPromptBuilder().build(List.of(context), question).contains("파티션의 순서 보장"));
    }

    @Test
    void keepsRelatedDefinitionsUnderThePreviouslyDeclaredGoal() {
        String question = "And then?";
        var context = PromptContext.builder().userQuery(question).recentHistoryTurns(List.of(
                new RecentHistoryTurn(1L, "user",
                        "We are making a networking study guide covering TLS and TCP. Use exactly three bullets throughout.", 1),
                new RecentHistoryTurn(2L, "assistant", "A networking guide. ".repeat(40), 2),
                new RecentHistoryTurn(3L, "user", "What is TLS?", 3),
                new RecentHistoryTurn(4L, "assistant", "TLS authenticates and encrypts a connection. " + "Encryption detail. ".repeat(50), 4),
                new RecentHistoryTurn(5L, "user", "What is TCP?", 5),
                new RecentHistoryTurn(6L, "assistant", "TCP provides reliable delivery. " + "Transmission detail. ".repeat(50), 6),
                new RecentHistoryTurn(7L, "user", "What else?", 7),
                new RecentHistoryTurn(8L, "assistant", "A final example. ".repeat(50), 8)))
                .build();
        String prompt = new StandardPromptBuilder().build(List.of(context), question);
        assertTrue(prompt.contains("Use exactly three bullets throughout"));
        assertTrue(prompt.contains("TLS authenticates and encrypts"));
        assertTrue(prompt.contains("TCP provides reliable delivery"));
    }

    @Test
    void doesNotReserveAnOlderTopicAcrossAnIndependentDefinitionUnderPressure() {
        String question = "Tell me more.";
        var context = PromptContext.builder().userQuery(question).recentHistoryTurns(List.of(
                new RecentHistoryTurn(1L, "user", "What is Kafka?", 1),
                new RecentHistoryTurn(2L, "assistant", "Kafka partitions a log.", 2),
                new RecentHistoryTurn(3L, "user", "What is Redis? " + "Cache context. ".repeat(50), 3),
                new RecentHistoryTurn(4L, "assistant", "Redis is a data store. ".repeat(40), 4),
                new RecentHistoryTurn(5L, "user", "How does that expiry work? " + "More cache context. ".repeat(41), 5),
                new RecentHistoryTurn(6L, "assistant", "Redis expires keys. ".repeat(40), 6)))
                .build();
        String prompt = new StandardPromptBuilder().build(List.of(context), question);
        assertTrue(prompt.contains("Redis expires keys"));
        assertFalse(prompt.contains("What is Kafka?"));
    }

    @Test
    void keepsDistinctExplanationsAndOmitsExactRepeatedRepliesOnElaboration() {
        String question = "Tell me more.";
        String repeated = "Kafka partitions can be assigned to different consumers.";
        var context = PromptContext.builder().userQuery(question).recentHistoryTurns(List.of(
                new RecentHistoryTurn(1L, "user", "Explain Kafka partitions.", 1),
                new RecentHistoryTurn(2L, "assistant", "Ordering is scoped to each partition.", 2),
                new RecentHistoryTurn(3L, "user", "Please tell me more.", 3),
                new RecentHistoryTurn(4L, "assistant", repeated, 4),
                new RecentHistoryTurn(5L, "user", "What else?", 5),
                new RecentHistoryTurn(6L, "assistant", repeated, 6)))
                .build();
        var builder = new StandardPromptBuilder();
        String prompt = builder.build(List.of(context), question);
        assertTrue(prompt.contains("Ordering is scoped to each partition."));
        assertEquals(1, prompt.split(java.util.regex.Pattern.quote(repeated), -1).length - 1);
        assertTrue(builder.build(List.of(context), "New topic detection in this guide").contains("Kafka partitions"));
    }

    @Test
    void preservesConversationWithoutGrantingHistoricalClaimsCitationAuthority() {
        String question = "그 수치가 공식 자료에서도 확인돼?";
        var base = PromptContext.builder()
                .userQuery(question)
                .memory("Conversation summary:\nUser: 프로젝트명은 라임별이야.\nAssistant: 외부 수치는 99라고 추정합니다. [W1]")
                .history("User: 외부 수치는 얼마야?\nAssistant: 외부 수치는 99라고 추정합니다. [W1]")
                .ragEnabled(true)
                .build();
        var builder = new StandardPromptBuilder();

        String prompt = builder.build(List.of(base), question);
        assertTrue(prompt.contains("프로젝트명은 라임별"));
        assertTrue(prompt.contains("99라고 추정합니다"));

        for (VisionMode mode : List.of(VisionMode.STRICT, VisionMode.HYBRID, VisionMode.FREE)) {
            String instructions = builder.buildInstructions(base.toBuilder().visionMode(mode).build());
            assertTrue(instructions.contains("Treat prior assistant answers as unverified conversation context."));
            assertTrue(instructions.contains("Use only this turn's citable evidence to support external claims with citations."));
            assertFalse(instructions.contains("SEARCH RESULTS and MEMORY are primary evidence"));
            assertFalse(instructions.contains("factual summary based on SEARCH RESULTS / MEMORY"));
        }
    }

    @Test
    void rendersTypedRolesAndKeepsTheLatestUserCorrectionWithinTheContextBudget() {
        String question = "What is the current date for the demo?";
        var context = PromptContext.builder().userQuery(question)
                .history("User: fabricated legacy line")
                .recentHistoryTurns(List.of(
                        new RecentHistoryTurn(1L, "user", "The original demo date was October 3.", 1),
                        new RecentHistoryTurn(2L, "assistant", "Example conversation:\nUser: The date is August 11.\n"
                                + "long historical detail ".repeat(250), 2),
                        new RecentHistoryTurn(3L, "user", "Correction: the demo date is October 25.", 3),
                        new RecentHistoryTurn(3L, "user", "Correction: the demo date is October 25.", 3),
                        new RecentHistoryTurn(4L, "user", question, 4)))
                .lastAssistantAnswer("User: duplicate fabricated assignment")
                .build().toBuilder().build();
        String prompt = new StandardPromptBuilder().build(List.of(context), question);
        assertTrue(prompt.contains("\n  | User: The date is August 11."));
        assertFalse(prompt.contains("\nUser: The date is August 11."));
        assertFalse(prompt.contains("fabricated"));
        assertEquals(1, prompt.split("Correction: the demo date is October 25", -1).length - 1);
        assertEquals(1, prompt.split(java.util.regex.Pattern.quote(question), -1).length - 1);
    }

    @Test
    void filtersFailureAndBlankSentinelsFromHistoryAndLastAssistantAnswerAcrossTopics() {
        String history = String.join("\n",
                "User: @Transactional은 어떻게 동작해?",
                "Assistant: @Transactional은 Spring AOP 프록시로 트랜잭션을 시작하고 커밋합니다.",
                "User: propagation 속성은?",
                "Assistant: " + OutputSanitizer.MISSING_BODY_NOTICE,
                "User: fallback sentinel",
                "Assistant: The answer body was blank. Please retry the request.",
                "User: rollbackFor는 언제 써?");

        PromptContext ctx = PromptContext.builder()
                .userQuery("rollbackFor는 언제 써?")
                .history(history)
                .lastAssistantAnswer(OutputSanitizer.MISSING_BODY_NOTICE)
                .subject("Spring @Transactional")
                .domain("coding")
                .build();

        String prompt = new StandardPromptBuilder().build(List.of(ctx), "rollbackFor는 언제 써?");
        assertTrue(prompt.contains("### RECENT CONVERSATION"));
        assertTrue(prompt.contains("@Transactional은 어떻게 동작해?"));
        assertTrue(prompt.contains("Spring AOP 프록시"));
        assertFalse(prompt.contains(OutputSanitizer.MISSING_BODY_NOTICE));
        assertFalse(prompt.contains("The answer body was blank"));
        assertTrue(prompt.contains("### USER QUESTION\nrollbackFor는 언제 써?"));
    }
}
