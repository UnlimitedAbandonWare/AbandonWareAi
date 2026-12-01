package com.example.lms.service.disambiguation;

import com.example.lms.prompt.DisambiguationPromptBuilder;
import com.example.lms.search.NoiseClipper;
import com.example.lms.search.TraceStore;
import com.example.lms.service.correction.DomainTermDictionary;
import com.example.lms.service.llm.LlmClient;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class QueryDisambiguationHistoryFallbackTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private QueryDisambiguationService serviceWithFailingLlm() {
        LlmClient llm = mock(LlmClient.class);
        when(llm.complete(anyString())).thenThrow(new RuntimeException("simulated reactive timeout"));
        DomainTermDictionary dict = mock(DomainTermDictionary.class);
        when(dict.findKnownTerms(anyString())).thenReturn(Set.of());
        return new QueryDisambiguationService(
                llm, new ObjectMapper(), dict, new DisambiguationPromptBuilder(), new NoiseClipper());
    }

    @Test
    void preservesVesnaTopicWhenDisambigFailsOnTurnTwoFollowUp() {
        var svc = serviceWithFailingLlm();
        DisambiguationResult res = svc.clarify(
                "그 캐릭터와 잘 어울리는 무기는?",
                List.of("User: 원신에서 베스나는 누구냐?", "Assistant: 5성 바람 한손검 캐릭터입니다."));
        assertTrue(res.getRewrittenQuery().contains("원신"));
        assertEquals("GAME", res.getDetectedCategory());
        assertEquals("원신", res.getAttributes().get("carriedTopic"));
    }

    @Test
    void preservesCodingHardwarePolicyTopicsWhenDisambigFails() {
        var svc = serviceWithFailingLlm();

        DisambiguationResult spring = svc.clarify(
                "전파 속성은 어떻게 동작해?",
                List.of("User: @Transactional은 어떻게 동작해?", "Assistant: 스프링 AOP 프록시로 동작합니다."));
        assertTrue(spring.getRewrittenQuery().contains("Transactional"));
        assertEquals("DEV_TOPIC", spring.getDetectedCategory());

        DisambiguationResult gpu = svc.clarify(
                "권장 파워 용량은?",
                List.of("User: RTX 3090 TDP는 몇 W야?", "Assistant: 350W입니다."));
        assertTrue(gpu.getRewrittenQuery().contains("RTX"));
        assertEquals("ELECTRONICS", gpu.getDetectedCategory());

        DisambiguationResult policy = svc.clarify(
                "월 지원금은 얼마야?",
                List.of("User: 국민취업지원제도 신청 자격 알려줘", "Assistant: 요건에 따라 지급됩니다."));
        assertTrue(policy.getRewrittenQuery().contains("국민취업지원제도"));
        assertEquals("EDUCATION", policy.getDetectedCategory());
    }

    @Test
    void respectsExplicitTopicShiftAndSkipsFailureSentinelsInFallback() {
        var svc = serviceWithFailingLlm();

        DisambiguationResult shift = svc.clarify(
                "다른 주제로 도커 네트워크 브리지 설명해줘",
                List.of("User: 원신에서 베스나는 누구냐?"));
        assertFalse(shift.getRewrittenQuery().contains("베스나"));
        assertFalse(shift.getRewrittenQuery().contains("원신"));

        DisambiguationResult skipSentinel = svc.clarify(
                "조화가 좋은 캐릭터는 누구냐?",
                List.of(
                        "User: 원신에서 베스나는 누구냐?",
                        "Assistant: " + OutputSanitizer.MISSING_BODY_NOTICE,
                        "User: " + OutputSanitizer.MISSING_BODY_NOTICE));
        assertTrue(skipSentinel.getRewrittenQuery().contains("원신"));
        assertFalse(skipSentinel.getRewrittenQuery().contains("확보하지 못했습니다"));
    }
}
