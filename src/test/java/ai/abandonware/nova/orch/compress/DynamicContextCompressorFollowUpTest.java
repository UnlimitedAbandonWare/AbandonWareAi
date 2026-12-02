package ai.abandonware.nova.orch.compress;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import com.example.lms.service.postprocess.OutputSanitizer;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class DynamicContextCompressorFollowUpTest {

    @Test
    void keepsAUserAssignmentWithItsLiteralAndUnitUnderConversationPressure() {
        DynamicContextCompressor compressor = new DynamicContextCompressor(new NovaOrchestrationProperties());
        String earlierAssignment = "User: 가상의 프로젝트 코드명은 새벽모래-17, 최대 전력은 731와트다. "
                + "다음 질문에서 사용할 테니 두 항목만 기억해 두고 확인이라고 답해 줘.";
        String filler = java.util.stream.IntStream.range(0, 19)
                .mapToObj(i -> "프로젝트 자료 검증용 배경 문장 " + i + ". 이 관측값은 전력 한도와 관련이 없습니다.")
                .collect(java.util.stream.Collectors.joining("\n"));
        String memory = "Recent turns:\n" + earlierAssignment + "\n" + filler
                + "\nUser: 이어서 문서 제목만 기억해 줘.\nAssistant: 확인";

        String compressed = compressor.compressMemoryForPrompt("방금 제공한 프로젝트 자료에서 코드명과 최대 전력을 알려 줘.", memory);
        assertTrue(compressed.length() < memory.length());
        assertTrue(compressed.contains("새벽모래-17"));
        assertTrue(compressed.contains("731와트"));
    }

    @Test
    void dropsFailureSentinelsAndPreservesTurnOneExchangeAcrossFollowUps() {
        DynamicContextCompressor compressor = new DynamicContextCompressor(new NovaOrchestrationProperties());
        String memory = String.join("\n",
                "Recent turns:",
                "User: RTX 3090 TDP는 몇 W야?",
                "Assistant: RTX 3090의 TDP는 약 350W이며 750W 이상 파워가 권장됩니다.",
                "User: 권장 파워는?",
                "Assistant: " + OutputSanitizer.MISSING_BODY_NOTICE,
                "Assistant: The answer body was blank. Please retry the request.");

        String compressed = compressor.compressMemoryForPrompt("발열 관리 방법도 알려줘", memory);
        assertTrue(compressed.contains("RTX 3090"));
        assertTrue(compressed.contains("350W"));
        assertFalse(compressed.contains(OutputSanitizer.MISSING_BODY_NOTICE));
        assertFalse(compressed.contains("The answer body was blank"));
    }
}
