package com.example.lms.service;

import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.prompt.PromptContext;
import java.lang.reflect.Method;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** RED on baseline; reflection lets the same test source compile before helper extraction. */
class ChatWorkflowPolicy1219RedTest {
    @Test
    void r10UsesReadableKoreanAndOptionalSections() throws Exception {
        String policy = ChatWorkflowPolicy1219Test.policy("gpt-5", "standard", AnswerMode.FACT, 1024);
        for (String phrase : List.of("요약", "핵심 답변", "근거", "추가 설명/비교", "다음 단계", "추정/확인 필요"))
            assertTrue(policy.contains(phrase), phrase);
        assertTrue(policy.contains("omit unnecessary sections"));
        assertTrue(policy.contains("[W#]/[V#]"));
        String creative = ChatWorkflowPolicy1219Test.policy("gpt-5", "brief", AnswerMode.CREATIVE, 1024);
        assertTrue(creative.contains("(추측)"));
        assertTrue(creative.contains("(아이디어)"));
    }

    @Test
    void originalOutputDirectivesOverrideOptionalDefaults() throws Exception {
        for (String question : List.of("결과는 JSON만 출력해줘", "코드만 작성해", "숫자 하나로 답해",
                "한 줄로 답해줘", "두 문장으로 요약해줘", "100자 이내로 설명해줘",
                "Reply in two sentences.", "Return JSON only.", "Answer within 80 characters.", "한 줄", "두 문장")) {
            assertTrue(contract(question), question);
        }
    }

    @Test
    void existingAtomicContractsSurviveWithoutImperativeVerbs() throws Exception {
        for (String question : List.of("yes or no", "numeric only", "just the number", "예 또는 아니오")) {
            assertTrue(contract(question), question);
        }
    }

    @Test
    void explicitJsonOutputDirectiveSurvivesLongRequestSentence() throws Exception {
        String question = "첨부한 자료의 항목과 수치를 빠짐없이 확인하고 서로 다른 값의 관계를 검토하며 ".repeat(12)
                + "최종 결과는 JSON만 출력해줘";
        assertTrue(question.length() > 260);
        assertTrue(contract(question));
    }

    @Test
    void negatedShapesDoNotSuppressWhileLaterAffirmativeClausesRemainActive() throws Exception {
        for (String question : List.of("Do not answer in one line; explain fully.",
                "한 줄로 답하지 말고 자세히 설명해 주세요", "JSON만 출력하지 말고 근거와 함께 설명해 주세요")) {
            assertFalse(contract(question), question);
        }
        for (String question : List.of("한 줄로 답하지 말고 두 문장으로 요약해 주세요",
                "Do not answer in one line; return JSON only.")) {
            assertTrue(contract(question), question);
        }
    }

    @Test
    void subjectCharacterCountsDifferFromOutputLimits() throws Exception {
        assertFalse(contract("20자 비밀번호 정책의 보안상 이점을 자세히 설명해줘"));
        assertTrue(contract("100자로 설명해줘"));
        assertTrue(contract("100자"));
    }

    @Test
    void explicitlySelectedQuotedFormatDiffersFromExplanationOfQuotedExamples() throws Exception {
        assertTrue(contract("Reply in the format \"JSON only\" with no explanation."));
        assertFalse(contract("Explain why the example says \"JSON only\" in detail."));
        assertFalse(contract("Explain the quoted example \"Reply in two sentences\" and its purpose."));
    }

    @Test
    void quotedExamplesAndSourceProseDoNotBecomeOutputInstructions() throws Exception {
        for (String question : List.of("Explain why the example says \"JSON only\" in detail.",
                "아래 원문을 자세히 분석해줘.\n> 숫자 하나로 답해\n이것은 사용자 지침이 아닙니다.",
                "Analyze this example in detail: ```text\nReply in two sentences.\n```",
                "The parser returns JSON only. Explain its implementation in detail.",
                "참고 자료: 한 줄로 답하는 프로그램입니다.\n작동 방식을 상세히 설명해줘.")) {
            assertFalse(contract(question), question);
        }
    }

    @Test
    void contextOverridePreservesEvidenceAndGuardFields() throws Exception {
        var original = PromptContext.builder().userQuery("한 줄로 답해줘").verbosityHint("ultra")
                .minWordCount(900).targetTokenBudgetOut(4000).sectionSpec(List.of("요약", "다음 단계"))
                .citationStyle("inline").fileContext("mandatory source evidence").build();
        var updated = apply(original, original.userQuery());
        assertEquals(0, updated.minWordCount());
        assertEquals("brief", updated.verbosityHint());
        assertTrue(updated.sectionSpec().isEmpty());
        assertEquals(original.fileContext(), updated.fileContext());
        assertEquals(original.targetTokenBudgetOut(), updated.targetTokenBudgetOut());
        assertEquals(original.citationStyle(), updated.citationStyle());
        assertEquals(original.interactionPolicyDecision(), updated.interactionPolicyDecision());
    }

    @Test
    void nullRequestSessionKeyIsGeneratedWithoutNullDereference() throws Exception {
        Method extract = ChatWorkflow.class.getDeclaredMethod("extractSessionKey", ChatRequestDto.class);
        extract.setAccessible(true);
        assertNotNull(java.util.UUID.fromString((String) extract.invoke(null, new Object[] {null})));
    }

    static boolean contract(String question) throws Exception {
        Class<?> policy;
        try { policy = Class.forName("com.example.lms.service.ChatWorkflowOutputContract"); }
        catch (ClassNotFoundException baseline) {
            return com.example.lms.service.answer.ExactOutputContractGuard.suppressesExpansion(question);
        }
        Method method = policy
                .getDeclaredMethod("suppressesExpansion", String.class);
        method.setAccessible(true);
        return (boolean) method.invoke(null, question);
    }

    static PromptContext apply(PromptContext context, String question) throws Exception {
        Class<?> policy;
        try { policy = Class.forName("com.example.lms.service.ChatWorkflowOutputContract"); }
        catch (ClassNotFoundException baseline) { return context; }
        Method method = policy
                .getDeclaredMethod("apply", PromptContext.class, String.class);
        method.setAccessible(true);
        return (PromptContext) method.invoke(null, context, question);
    }
}
