package com.example.lms.agent;

import com.example.lms.llm.ChatModel;
import com.example.lms.service.verification.ClaimVerifierService;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class SynthesisServiceTest {

    private static SynthesisService service(ChatModel chatModel, ClaimVerifierService claimVerifier) {
        SynthesisService svc = new SynthesisService(chatModel, claimVerifier);
        ReflectionTestUtils.setField(svc, "verifyModel", "gemma4:26b");
        ReflectionTestUtils.setField(svc, "minUrlSources", 1);
        ReflectionTestUtils.setField(svc, "maxUnknownAttrRatio", 0.50);
        ReflectionTestUtils.setField(svc, "unknownValueTokensCsv",
                "unknown,unconfirmed,n/a,na,none,미상,불명,정보없음");
        ReflectionTestUtils.setField(svc, "rejectVerificationNeeded", true);
        return svc;
    }

    @Test
    void usesCleanKoreanSynthesisPromptAndRejectsKoreanUnknownAttributes() {
        ChatModel chatModel = mock(ChatModel.class);
        ClaimVerifierService verifier = mock(ClaimVerifierService.class);
        String json = """
                {
                  "entity": "Java",
                  "domain": "TECH",
                  "attributes": { "release": "미상", "owner": "정보없음" },
                  "sources": ["https://openjdk.org/jeps/444"]
                }
                """;
        when(chatModel.generate(anyString(), anyDouble(), anyInt())).thenReturn(json);
        when(verifier.verifyClaims(anyString(), eq(json.strip()), eq("gemma4:26b")))
                .thenReturn(new ClaimVerifierService.VerificationResult(json, List.of(), true, true, false));

        SynthesisService svc = service(chatModel, verifier);
        Optional<VerifiedKnowledge> out = svc.synthesizeAndVerify(
                List.of("OpenJDK JEP 444 docs at https://openjdk.org/jeps/444"),
                new CuriosityTriggerService.KnowledgeGap("release info", "Java release", "TECH", "Java"));

        ArgumentCaptor<String> promptCaptor = ArgumentCaptor.forClass(String.class);
        verify(chatModel).generate(promptCaptor.capture(), eq(0.2), eq(900));
        String prompt = promptCaptor.getValue();
        assertTrue(prompt.contains("당신은 원본 데이터를 구조화하는 분석가입니다."));
        assertTrue(prompt.contains("[주제]"));
        assertTrue(prompt.contains("[원본]"));
        assertFalse(prompt.contains("?뱀떊"));
        assertTrue(out.isEmpty(), "Korean unknown tokens (미상, 정보없음) should trigger verification_needed rejection");
    }
}
