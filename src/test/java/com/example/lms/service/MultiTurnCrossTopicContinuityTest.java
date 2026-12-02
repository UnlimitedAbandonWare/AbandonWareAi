package com.example.lms.service;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import ai.abandonware.nova.orch.compress.DynamicContextCompressor;
import com.example.lms.domain.ChatMessage;
import com.example.lms.prompt.DisambiguationPromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.search.NoiseClipper;
import com.example.lms.search.TraceStore;
import com.example.lms.service.correction.DomainTermDictionary;
import com.example.lms.service.disambiguation.DisambiguationResult;
import com.example.lms.service.disambiguation.QueryDisambiguationService;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.llm.LlmClient;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.service.rag.handler.MemoryHandler;
import com.example.lms.service.rag.knowledge.UniversalLoreRegistry;
import com.example.lms.service.subject.SubjectAnalysis;
import com.example.lms.service.subject.SubjectCategory;
import com.example.lms.service.subject.SubjectResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.data.domain.PageRequest;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class MultiTurnCrossTopicContinuityTest {

    private static final Long SID = 42L;
    private static final int HISTORY_LIMIT = 8;

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private record TurnScript(String query, String assistantAnswer, String drJson,
                              SubjectCategory expectedCategory, String expectedTarget) {
    }

    @Test
    void genshinGameTopicKeepsCharacterAcrossThreeTurns() {
        // Turn 1 (scoped definitional) and Turn 2 (pairing follow-up idea from the brief)
        // resolve through the deterministic lore/fallback path; Turn 3 is a gear follow-up
        // that must re-anchor on the character named in earlier user turns.
        String q1 = "원신에서 베스나는 누구냐?";
        String a1 = "베스나(Vesna)는 스네즈나야 겨울군 사령관이자 5성 바람 원소 한손검 딜러다.";
        String q2 = "원신에서 베스나와 조화가 좋은 캐릭터는 누구냐?";
        String a2 = "별 확산을 함께 일으키는 조화 파트너로 스커크 계열 보조 딜러가 자주 거론된다.";
        String q3 = "그 캐릭터 무기는 뭐가 좋아?";

        UniversalLoreRegistry lore = new UniversalLoreRegistry();
        lore.loadAll();

        var t1 = lore.resolveCharacterTurn(q1, List.of());
        assertTrue(t1.isPresent());
        assertEquals("베스나", t1.get().name());
        assertFalse(t1.get().followUp());
        assertEquals(q1, t1.get().retrievalQuery(q1));

        var t2 = lore.resolveCharacterTurn(q2, List.of(q1));
        assertTrue(t2.isPresent());
        assertEquals("베스나", t2.get().name());
        assertFalse(t2.get().followUp());

        var t3 = lore.resolveCharacterTurn(q3, List.of(q1, q2));
        assertTrue(t3.isPresent());
        assertEquals("베스나", t3.get().name());
        assertTrue(t3.get().followUp());
        assertEquals("원신 베스나 " + q3, t3.get().retrievalQuery(q3));
        assertTrue(t3.get().recoveryText(q3, "짧은 답", false).orElse("").contains("나비의 우화"));

        // Deterministic disambiguation path: T1/T2 are short definitional queries that
        // bypass the LLM, T3 reaches the (stubbed) model call with history attached.
        String t3Json = drJson("GAME", "베스나", "SPECIFIC_ITEM");
        LlmClient llm = mock(LlmClient.class);
        when(llm.complete(anyString())).thenReturn(t3Json);
        QueryDisambiguationService disambiguation = disambiguationService(llm);
        SubjectResolver resolver = subjectResolver();

        List<String> lines1 = historyLines(List.of());
        SubjectAnalysis s1 = resolver.analyze(q1, lines1, disambiguation.clarify(q1, lines1));
        assertEquals(SubjectCategory.GAMING, s1.getCategory());

        List<String> lines2 = historyLines(List.of(turn(1, "user", q1), turn(2, "assistant", a1)));
        SubjectAnalysis s2 = resolver.analyze(q2, lines2, disambiguation.clarify(q2, lines2));
        assertEquals(SubjectCategory.GAMING, s2.getCategory());

        List<String> lines3 = historyLines(List.of(
                turn(1, "user", q1), turn(2, "assistant", a1),
                turn(3, "user", q2), turn(4, "assistant", a2)));
        DisambiguationResult dr3 = disambiguation.clarify(q3, lines3);
        SubjectAnalysis s3 = resolver.analyze(q3, lines3, dr3);
        assertEquals(SubjectCategory.GAMING, s3.getCategory());
        assertEquals("베스나", s3.getTargetObject());

        ArgumentCaptor<String> promptCaptor = ArgumentCaptor.forClass(String.class);
        verify(llm, times(1)).complete(promptCaptor.capture());
        String disambiguationPrompt = promptCaptor.getValue();
        assertTrue(disambiguationPrompt.contains(q1));
        assertTrue(disambiguationPrompt.contains(q2));

        String memory = memoryBlock(lines3);
        String compressed = compressor().compressMemoryForPrompt(q3, memory);
        assertEquals(memory, compressed);
        assertTrue(compressed.contains(q1));

        String prompt = promptFor(q3, lines3, compressed, a2, s3.getTargetObject(), "Genshin");
        assertPromptCarriesPriorTurns(prompt, q3, q1, q2);
    }

    @Test
    void springBootTopicKeepsCodingCategoryAcrossThreeTurns() {
        String q1 = "@Transactional은 어떻게 동작해?";
        String a1 = "@Transactional은 프록시가 메서드 진입 시 트랜잭션을 열고 반환 시 커밋한다.";
        String q2 = "propagation 속성은 어떻게 설정해?";
        String a2 = "propagation은 REQUIRED, REQUIRES_NEW 등으로 트랜잭션 전파 방식을 정한다.";
        String q3 = "rollbackFor는 언제 써야 해?";

        String target = "Spring @Transactional";
        LlmClient llm = mock(LlmClient.class);
        when(llm.complete(anyString())).thenReturn(
                drJson("DEV_TOPIC", target, "HOW_TO"),
                drJson("DEV_TOPIC", target, "HOW_TO"),
                drJson("DEV_TOPIC", target, "HOW_TO"));
        QueryDisambiguationService disambiguation = disambiguationService(llm);
        SubjectResolver resolver = subjectResolver();

        List<TurnScript> turns = List.of(
                new TurnScript(q1, a1, null, SubjectCategory.CODING, target),
                new TurnScript(q2, a2, null, SubjectCategory.CODING, target),
                new TurnScript(q3, null, null, SubjectCategory.CODING, target));

        List<ChatMessage> rows = new ArrayList<>();
        long id = 1;
        List<String> lines = List.of();
        SubjectAnalysis last = null;
        for (TurnScript turn : turns) {
            DisambiguationResult dr = disambiguation.clarify(turn.query(), lines);
            last = resolver.analyze(turn.query(), lines, dr);
            assertEquals(turn.expectedCategory(), last.getCategory());
            assertEquals(turn.expectedTarget(), last.getTargetObject());
            assertFalse(last.getFocusKeywords().isEmpty());
            if (turn.assistantAnswer() != null) {
                rows.add(turn(id++, "user", turn.query()));
                rows.add(turn(id++, "assistant", turn.assistantAnswer()));
                lines = historyLines(rows);
            }
        }
        assertNotNull(last);

        ArgumentCaptor<String> promptCaptor = ArgumentCaptor.forClass(String.class);
        verify(llm, times(3)).complete(promptCaptor.capture());
        String thirdPrompt = promptCaptor.getAllValues().get(2);
        assertTrue(thirdPrompt.contains(q1));
        assertTrue(thirdPrompt.contains(q2));

        String memory = memoryBlock(lines);
        String compressed = compressor().compressMemoryForPrompt(q3, memory);
        assertTrue(compressed.contains(q1));

        String prompt = promptFor(q3, lines, compressed, a2, target, "Spring");
        assertPromptCarriesPriorTurns(prompt, q3, q1, q2);
    }

    @Test
    void gpuHardwareTopicKeepsProductAcrossThreeTurns() {
        String q1 = "RTX 3090의 TDP는 몇 W야?";
        String a1 = "RTX 3090의 TDP는 약 350W다.";
        String q2 = "그 카드에 맞는 파워 용량은?";
        String a2 = "RTX 3090에는 750W 이상 파워가 권장된다.";
        String q3 = "발열 관리 방법도 알려줘";

        String target = "RTX 3090";
        LlmClient llm = mock(LlmClient.class);
        when(llm.complete(anyString())).thenReturn(
                drJson("ELECTRONICS", target, "SPECIFIC_ITEM"),
                drJson("ELECTRONICS", target, "SPECIFIC_ITEM"),
                drJson("ELECTRONICS", target, "HOW_TO"));
        QueryDisambiguationService disambiguation = disambiguationService(llm);
        SubjectResolver resolver = subjectResolver();

        List<String> lines1 = historyLines(List.of());
        SubjectAnalysis s1 = resolver.analyze(q1, lines1, disambiguation.clarify(q1, lines1));
        assertEquals(SubjectCategory.SHOPPING, s1.getCategory());
        assertEquals(target, s1.getTargetObject());

        List<String> lines2 = historyLines(List.of(turn(1, "user", q1), turn(2, "assistant", a1)));
        SubjectAnalysis s2 = resolver.analyze(q2, lines2, disambiguation.clarify(q2, lines2));
        assertEquals(SubjectCategory.SHOPPING, s2.getCategory());
        assertEquals(target, s2.getTargetObject());

        List<String> lines3 = historyLines(List.of(
                turn(1, "user", q1), turn(2, "assistant", a1),
                turn(3, "user", q2), turn(4, "assistant", a2)));
        SubjectAnalysis s3 = resolver.analyze(q3, lines3, disambiguation.clarify(q3, lines3));
        assertEquals(SubjectCategory.SHOPPING, s3.getCategory());
        assertEquals(target, s3.getTargetObject());

        ArgumentCaptor<String> promptCaptor = ArgumentCaptor.forClass(String.class);
        verify(llm, times(3)).complete(promptCaptor.capture());
        assertTrue(promptCaptor.getAllValues().get(2).contains(q1));

        String memory = memoryBlock(lines3);
        String compressed = compressor().compressMemoryForPrompt(q3, memory);
        assertTrue(compressed.contains("RTX 3090"));

        var composition = compressor().composeForPrompt(q3,
                List.of(content("RTX 3090 권장 파워 750W", "https://example.com/gpu")),
                List.of(content("RTX 3090 TDP 350W", null)));
        assertEquals(1, composition.web().size());
        assertEquals(1, composition.rag().size());
        assertFalse(composition.decision().failSoft());

        String prompt = promptFor(q3, lines3, compressed, a2, target, "GPU");
        assertPromptCarriesPriorTurns(prompt, q3, q1, q2);
    }

    @Test
    void policyTopicKeepsProgramAcrossThreeTurns() {
        String q1 = "국민취업지원제도 신청 자격이 어떻게 돼?";
        String a1 = "국민취업지원제도는 소득과 연령 등 유형별 자격 요건이 있다.";
        String q2 = "월 지원금은 얼마야?";
        String a2 = "유형에 따라 월 50만 원 수준의 구직촉진수당이 지급된다.";
        String q3 = "신청은 어디서 해?";

        String target = "국민취업지원제도";
        LlmClient llm = mock(LlmClient.class);
        when(llm.complete(anyString())).thenReturn(
                drJson("EDUCATION", target, "GENERAL_SEARCH"),
                drJson("EDUCATION", target, "GENERAL_SEARCH"),
                drJson("EDUCATION", target, "HOW_TO"));
        QueryDisambiguationService disambiguation = disambiguationService(llm);
        SubjectResolver resolver = subjectResolver();

        List<String> lines1 = historyLines(List.of());
        SubjectAnalysis s1 = resolver.analyze(q1, lines1, disambiguation.clarify(q1, lines1));
        assertEquals(SubjectCategory.EDUCATION, s1.getCategory());
        assertEquals(target, s1.getTargetObject());

        List<String> lines2 = historyLines(List.of(turn(1, "user", q1), turn(2, "assistant", a1)));
        SubjectAnalysis s2 = resolver.analyze(q2, lines2, disambiguation.clarify(q2, lines2));
        assertEquals(SubjectCategory.EDUCATION, s2.getCategory());
        assertEquals(target, s2.getTargetObject());

        List<String> lines3 = historyLines(List.of(
                turn(1, "user", q1), turn(2, "assistant", a1),
                turn(3, "user", q2), turn(4, "assistant", a2)));
        SubjectAnalysis s3 = resolver.analyze(q3, lines3, disambiguation.clarify(q3, lines3));
        assertEquals(SubjectCategory.EDUCATION, s3.getCategory());
        assertEquals(target, s3.getTargetObject());

        ArgumentCaptor<String> promptCaptor = ArgumentCaptor.forClass(String.class);
        verify(llm, times(3)).complete(promptCaptor.capture());
        assertTrue(promptCaptor.getAllValues().get(2).contains(q1));

        String memory = memoryBlock(lines3);
        String compressed = compressor().compressMemoryForPrompt(q3, memory);
        assertTrue(compressed.contains("국민취업지원제도"));

        String prompt = promptFor(q3, lines3, compressed, a2, target, "Policy");
        assertPromptCarriesPriorTurns(prompt, q3, q1, q2);
    }

    @Test
    void missingBodySentinelInHistoryPreservesTurnOneContext() {
        String q1 = "원신에서 베스나는 누구냐?";
        String a1 = "베스나(Vesna)는 스네즈나야 겨울군 사령관이자 5성 바람 원소 한손검 딜러다.";
        String q2 = "원신에서 베스나와 조화가 좋은 캐릭터는 누구냐?";
        String q3 = "그 캐릭터 무기는 뭐가 좋아?";

        // Newest-first window with the failure sentinel and UI metadata mixed in,
        // mirroring the rows produced when an earlier turn failed to materialize a body.
        List<ChatMessage> newestFirst = List.of(
                turn(6, "assistant", OutputSanitizer.MISSING_BODY_NOTICE),
                turn(5, "system", "?MODEL?sol"),
                turn(4, "user", q2),
                turn(3, "assistant", a1),
                turn(2, "user", q1));
        var repository = mock(ChatMessageRepository.class);
        when(repository.findNewestWindowBySessionId(eq(SID), any(PageRequest.class)))
                .thenReturn(newestFirst);
        var history = new ChatHistoryServiceImpl(null, repository, null, null, null);

        List<String> lines = history.getFormattedRecentHistory(SID, HISTORY_LIMIT);
        assertEquals(3, lines.size());
        assertTrue(lines.stream().noneMatch(line -> line.contains(OutputSanitizer.MISSING_BODY_NOTICE)));
        assertEquals("User: " + q1, lines.get(0));
        assertEquals("Assistant: " + a1, lines.get(1));
        assertEquals("User: " + q2, lines.get(2));

        String memory = memoryBlock(lines);
        assertNotNull(memory);
        assertTrue(memory.contains(q1));
        assertFalse(memory.contains(OutputSanitizer.MISSING_BODY_NOTICE));

        String compressed = compressor().compressMemoryForPrompt(q3, memory);
        assertTrue(compressed.contains(q1));
        assertFalse(compressed.contains(OutputSanitizer.MISSING_BODY_NOTICE));

        String t3Json = drJson("GAME", "베스나", "SPECIFIC_ITEM");
        LlmClient llm = mock(LlmClient.class);
        when(llm.complete(anyString())).thenReturn(t3Json);
        QueryDisambiguationService disambiguation = disambiguationService(llm);
        SubjectResolver resolver = subjectResolver();

        DisambiguationResult dr3 = disambiguation.clarify(q3, lines);
        SubjectAnalysis s3 = resolver.analyze(q3, lines, dr3);
        assertEquals(SubjectCategory.GAMING, s3.getCategory());
        assertEquals("베스나", s3.getTargetObject());

        ArgumentCaptor<String> promptCaptor = ArgumentCaptor.forClass(String.class);
        verify(llm, times(1)).complete(promptCaptor.capture());
        assertTrue(promptCaptor.getValue().contains(q1));
        assertFalse(promptCaptor.getValue().contains(OutputSanitizer.MISSING_BODY_NOTICE));

        UniversalLoreRegistry lore = new UniversalLoreRegistry();
        lore.loadAll();
        var t3 = lore.resolveCharacterTurn(q3, List.of(q1, q2));
        assertTrue(t3.isPresent());
        assertEquals("베스나", t3.get().name());
        assertTrue(t3.get().followUp());

        String prompt = promptFor(q3, lines, compressed, a1, "베스나", "Genshin");
        assertPromptCarriesPriorTurns(prompt, q3, q1, q2);
        assertFalse(prompt.contains(OutputSanitizer.MISSING_BODY_NOTICE));
    }

    // ----- helpers -----

    private static ChatMessage turn(long id, String role, String content) {
        return ChatMessage.builder().id(id).role(role).content(content).build();
    }

    private static String drJson(String category, String target, String intent) {
        return "{\"detectedCategory\":\"" + category + "\","
                + "\"targetObject\":\"" + target + "\","
                + "\"queryIntent\":\"" + intent + "\","
                + "\"confidence\":\"high\",\"score\":0.92,"
                + "\"rewrittenQuery\":\"" + target + " 후속 질의\","
                + "\"resolvedIntent\":\"" + target + " 정보 확인\"}";
    }

    private static QueryDisambiguationService disambiguationService(LlmClient llm) {
        DomainTermDictionary dictionary = mock(DomainTermDictionary.class);
        when(dictionary.findKnownTerms(anyString())).thenReturn(Set.of());
        return new QueryDisambiguationService(
                llm, new ObjectMapper(), dictionary, new DisambiguationPromptBuilder(), new NoiseClipper());
    }

    private static SubjectResolver subjectResolver() {
        KnowledgeBaseService kb = mock(KnowledgeBaseService.class);
        when(kb.listEntityNames(any(), any())).thenReturn(Set.of("베스나", "스커크"));
        return new SubjectResolver(kb);
    }

    private static DynamicContextCompressor compressor() {
        return new DynamicContextCompressor(new NovaOrchestrationProperties());
    }

    private static List<String> historyLines(List<ChatMessage> chronologicalRows) {
        List<ChatMessage> newestFirst = new ArrayList<>(chronologicalRows);
        newestFirst.sort(java.util.Comparator.comparing(ChatMessage::getId,
                java.util.Comparator.nullsLast(java.util.Comparator.reverseOrder())));
        var repository = mock(ChatMessageRepository.class);
        when(repository.findNewestWindowBySessionId(eq(SID), any(PageRequest.class)))
                .thenReturn(newestFirst);
        var history = new ChatHistoryServiceImpl(null, repository, null, null, null);
        return history.getFormattedRecentHistory(SID, HISTORY_LIMIT);
    }

    private static String memoryBlock(List<String> lines) {
        ChatHistoryService svc = mock(ChatHistoryService.class);
        when(svc.getConversationMemorySnapshot(eq(SID)))
                .thenReturn(ChatHistoryService.ConversationMemorySnapshot.empty());
        when(svc.getFormattedRecentHistory(eq(SID), anyInt())).thenAnswer(invocation -> {
            int limit = Math.max(0, (Integer) invocation.getArgument(1));
            return lines.subList(Math.max(0, lines.size() - limit), lines.size());
        });
        MemoryHandler handler = new MemoryHandler(svc);
        try {
            var field = MemoryHandler.class.getDeclaredField("maxTurns");
            field.setAccessible(true);
            field.setInt(handler, HISTORY_LIMIT);
        } catch (ReflectiveOperationException failure) {
            throw new AssertionError(failure);
        }
        return handler.loadForSession(SID);
    }

    private static Content content(String text, String url) {
        TextSegment segment = url == null
                ? TextSegment.from(text)
                : TextSegment.from(text, Metadata.from(Map.of("url", url)));
        return Content.from(segment);
    }

    private static String promptFor(String question, List<String> historyLines, String memory,
                                    String lastAssistantAnswer, String subject, String domain) {
        PromptContext ctx = PromptContext.builder()
                .userQuery(question)
                .history(String.join("\n", historyLines))
                .memory(memory)
                .lastAssistantAnswer(lastAssistantAnswer)
                .subject(subject)
                .domain(domain)
                .build();
        return new StandardPromptBuilder().build(List.of(ctx), question);
    }

    private static void assertPromptCarriesPriorTurns(String prompt, String current,
                                                      String turnOneQuestion, String turnTwoQuestion) {
        assertTrue(prompt.contains("### RECENT CONVERSATION"));
        assertTrue(prompt.contains(turnOneQuestion));
        assertTrue(prompt.contains(turnTwoQuestion));
        assertTrue(prompt.contains("### USER QUESTION\n" + current));
        assertTrue(prompt.endsWith(current));
    }
}
