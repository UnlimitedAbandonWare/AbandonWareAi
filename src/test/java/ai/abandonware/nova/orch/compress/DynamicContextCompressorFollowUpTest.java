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

    @Test
    void preservesUserCorrectionOverSupersededMemoryAndKeepsBidirectionalRelationPassages() {
        DynamicContextCompressor compressor = new DynamicContextCompressor(new NovaOrchestrationProperties());
        String filler = java.util.stream.IntStream.range(0, 22)
                .mapToObj(i -> "대화 배경 보조 설명 " + i + " — 캐시 만료 실험 보조 로그입니다.")
                .collect(java.util.stream.Collectors.joining("\n"));
        String memory = String.join("\n",
                "Recent turns:",
                "User: Redis 기준으로 캐시 설정 설명해줘",
                "Assistant: Redis RDB/AOF 설정 요약입니다.",
                filler,
                "User: 정정: Redis가 아니라 PostgreSQL 기준으로 트랜잭션 설정을 기억해 줘.",
                "Assistant: 확인했습니다. PostgreSQL 트랜잭션 기준으로 답변하겠습니다.");

        String compressed = compressor.compressMemoryForPrompt("그 설정에서 격리 수준은 어떻게 돼?", memory);
        assertTrue(compressed.contains("PostgreSQL"));

        var supportSeg = dev.langchain4j.data.segment.TextSegment.from(
                "Shared specification paragraph covering MVCC snapshot visibility.",
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of(
                        "url", "https://postgresql.org/docs/current/mvcc-intro.html",
                        "relation_direction", "SUPPORT")));
        var refuteSeg = dev.langchain4j.data.segment.TextSegment.from(
                "Shared specification paragraph covering MVCC snapshot visibility.",
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of(
                        "url", "https://postgresql.org/docs/current/mvcc-intro.html",
                        "relation_direction", "REFUTE")));
        var properties = new NovaOrchestrationProperties();
        properties.getRagCompressor().setAblationPressureThreshold(0.0d);
        var composed = new DynamicContextCompressor(properties).composeForPrompt(
                "PostgreSQL MVCC 제약 조건",
                java.util.List.of(dev.langchain4j.rag.content.Content.from(supportSeg),
                        dev.langchain4j.rag.content.Content.from(refuteSeg)),
                java.util.List.of());
        assertTrue(composed.decision().activated(), "Exercise active composition, not the threshold bypass");
        assertEquals(java.util.Set.of("SUPPORT", "REFUTE"), composed.web().stream()
                .map(item -> item.textSegment().metadata().getString("relation_direction"))
                .collect(java.util.stream.Collectors.toSet()));
        assertEquals(2, composed.web().size(), "Same-locator SUPPORT and REFUTE relation lanes must not collapse");
    }
}
