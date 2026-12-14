package com.example.lms.g2.agent;

import com.example.lms.device.EvenG2SurfaceAdapter;
import com.example.lms.device.GenericWearableSurfaceAdapter;
import com.example.lms.device.MetaRaybanDisplaySurfaceAdapter;
import com.example.lms.device.SmartphoneDabarkSurfaceAdapter;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.g2.agent.cli.ApiPipelineBackend;
import com.example.lms.g2.agent.cli.G2CliBackend;
import com.example.lms.g2.agent.cli.G2CliProperties;
import com.example.lms.g2.agent.cli.G2ConversationManager;
import com.example.lms.g2.agent.cli.G2ConversationMemory;
import com.example.lms.g2.agent.cli.G2FailoverLog;
import com.example.lms.service.ChatConversationContext.Turn;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.SettingsService;
import dev.langchain4j.model.output.FinishReason;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * Focused regression guard proving compact non-G2 surface profiles (Meta Ray-Ban Display 280/8,
 * GenericWearable 400/12) are not widened to G2 600-char defaults while Even G2 owner length
 * settings and Dabark rich 1600/32 formatting stay isolated and preserved.
 */
class CompactSurfaceProfileBudgetTest {

    @Test
    void compactDeliveryKeepsConfirmedAnswerAvailableForTheNextTurn() throws Exception {
        String model = "fixture-model";
        String tail = "The final approval requires a second controller.";
        var service = mock(ChatService.class);
        when(service.continueChat(any(ChatRequestDto.class), any(ChatWorkflow.WebEvidenceSupplier.class), any()))
                .thenReturn(new ChatResult(MULTI_LINE_DRAFT + "\n" + tail, model, false, Set.of(), List.of(),
                        null, null, List.of(), new ChatResult.ProviderCompletion("fixture", model, FinishReason.STOP, null)));
        var memory = new G2ConversationMemory(true, 12, 60);
        var props = new G2CliProperties();
        props.setEnabled(true);
        props.setOrder(List.of("api"));
        var pipeline = new G2AgentAnswerPipeline(service, List.of());
        try (var manager = new G2ConversationManager(props, memory, mock(G2FailoverLog.class),
                     List.of(new ApiPipelineBackend(pipeline)))) {
            var result = manager.answer("owner-a", ChatRequestDto.builder().message("Do not search. Summarize status.").build(),
                    new MetaRaybanDisplaySurfaceAdapter().profile());
            assertEquals("none", result.fallbackReason());
            assertTrue(result.content().length() <= 280);
            assertFalse(result.content().contains(tail));
            assertFalse(result.content().contains("https://"));
            assertTrue(memory.recent("owner-a").get(1).content().contains(tail));
            assertTrue(memory.recent("owner-b").isEmpty());
        } finally {
            pipeline.close();
        }
    }

    @Test
    void compactProfilesFetchTheSameLongFollowUpWithTheRelevantEarlierTurns() {
        var source = mock(G2EvidenceSource.class);
        var queries = new java.util.concurrent.CopyOnWriteArrayList<String>();
        when(source.fetch(any(), org.mockito.ArgumentMatchers.anyInt(), any())).thenAnswer(call -> {
            queries.add(call.getArgument(0));
            return List.of();
        });
        var service = mock(ChatService.class);
        when(service.continueChat(any(ChatRequestDto.class), any(ChatWorkflow.WebEvidenceSupplier.class), any()))
                .thenReturn(ChatResult.of(MULTI_LINE_DRAFT, "fixture-model", false));
        String question = "Then compare Aster and Beryl using official evidence.";
        var req = ChatRequestDto.builder().message(question).useWebSearch(true).history(List.of(
                new ChatRequestDto.Message("user", "Explain Aster. " + "Background material. ".repeat(17)
                        + "Aster needs dual-region approval."),
                new ChatRequestDto.Message("assistant", "Aster summary."),
                new ChatRequestDto.Message("user", "Explain Beryl's isolated namespace."),
                new ChatRequestDto.Message("assistant", "Beryl summary."),
                new ChatRequestDto.Message("user", "Explain a marble staircase."),
                new ChatRequestDto.Message("assistant", "Staircase summary."))).build();
        var pipeline = new G2AgentAnswerPipeline(service, List.of(source));
        try {
            pipeline.answer(req, new EvenG2SurfaceAdapter().profile());
            pipeline.answer(req, new MetaRaybanDisplaySurfaceAdapter().profile());
            pipeline.answer(req, new SmartphoneDabarkSurfaceAdapter().profile());
        } finally {
            pipeline.close();
        }
        assertEquals(3, queries.size());
        assertEquals(1, queries.stream().distinct().count());
        assertTrue(queries.get(0).contains("dual-region approval"));
        assertTrue(queries.get(0).contains("isolated namespace"));
        assertTrue(queries.get(0).contains(question));
        assertFalse(queries.get(0).contains("marble staircase"));
    }

    @Test
    void searchCarryoverUsesTheNewestConditionAndDoesNotExportOptedOutContext() {
        String question = "Then verify Aster and Beryl using official references.";
        String query = ReflectionTestUtils.invokeMethod(G2AgentAnswerPipeline.class, "contextualQuery", question, List.of(
                new Turn("Aster needs one region.", "Single region."),
                new Turn("Beryl uses namespace V1.", "V1 summary."),
                new Turn("Aster needs two regions.", "Dual region."),
                new Turn("Do not search. Beryl uses a private namespace.", "Private summary.")));
        assertTrue(query.contains("Aster needs two regions"));
        assertFalse(query.contains("one region"));
        assertFalse(query.contains("namespace"));
        assertTrue(query.endsWith(question));
    }

    @Test
    void simpleCarryoverRetainsATailConditionAfterAnOversizedFirstSentence() {
        String opening = "Audit Aster " + "through all relevant service components ".repeat(14) + ". "
                + "Aster requires dual-region approval.";
        String query = ReflectionTestUtils.invokeMethod(G2AgentAnswerPipeline.class, "contextualQuery", "그럼?",
                List.of(new Turn(opening, "Prior answer.")));
        assertTrue(query.contains("dual-region approval"));
    }

    private static final String MULTI_LINE_DRAFT = IntStream.rangeClosed(1, 12)
            .mapToObj(i -> "Line " + i + ": concise device status summary item.")
            .collect(Collectors.joining("\n"))
            + "\nSee https://abandonwareai.kro.kr/chat";

    @Test
    void pipelineHonorsCompactSurfaceProfilesWithoutLeakFromG2OwnerLengthSettings() {
        ChatService chatService = mock(ChatService.class);
        when(chatService.continueChat(any(ChatRequestDto.class), any(ChatWorkflow.WebEvidenceSupplier.class), any()))
                .thenReturn(ChatResult.of(MULTI_LINE_DRAFT, "gpt-5.6-terra", false));

        G2AgentAnswerPipeline pipeline = new G2AgentAnswerPipeline(chatService, List.of());
        SettingsService settings = mock(SettingsService.class);
        when(settings.get("awx.g2.agent.answer.max-chars")).thenReturn("600");
        ReflectionTestUtils.setField(pipeline, "answerLengthSettings", new G2AnswerLengthSettings(settings, 600));

        ChatRequestDto req = ChatRequestDto.builder()
                .message("Do not use web. Summarize status.")
                .build();

        G2AgentAnswerPipeline.Result mrbd = pipeline.answer(req, new MetaRaybanDisplaySurfaceAdapter().profile());
        assertTrue(mrbd.content().codePointCount(0, mrbd.content().length()) <= 280,
                "MRBD compact HUD must stay <= 280 chars even when G2 setting is 600: " + mrbd.content().length());
        assertTrue(mrbd.content().lines().count() <= 8,
                "MRBD compact HUD must stay <= 8 lines: " + mrbd.content().lines().count());
        assertFalse(mrbd.content().contains("http"), "MRBD must strip URLs");

        G2AgentAnswerPipeline.Result wearable = pipeline.answer(req, new GenericWearableSurfaceAdapter().profile());
        assertTrue(wearable.content().codePointCount(0, wearable.content().length()) <= 400,
                "GenericWearable compact HUD must stay <= 400 chars: " + wearable.content().length());
        assertFalse(wearable.content().contains("http"), "GenericWearable must strip URLs");

        // Changing G2 owner setting down to 180 affects Even G2, never MRBD (280) or Dabark (1600).
        when(settings.get("awx.g2.agent.answer.max-chars")).thenReturn("180");
        G2AgentAnswerPipeline.Result g2Tight = pipeline.answer(req, new EvenG2SurfaceAdapter().profile());
        assertTrue(g2Tight.content().codePointCount(0, g2Tight.content().length()) <= 180,
                "Even G2 must still obey owner answer-length setting 180: " + g2Tight.content().length());

        G2AgentAnswerPipeline.Result dabark = pipeline.answer(req, new SmartphoneDabarkSurfaceAdapter().profile());
        assertTrue(dabark.content().contains("https://abandonwareai.kro.kr/chat"),
                "Dabark rich surface must keep verified URLs");
        assertTrue(dabark.content().lines().count() >= 12,
                "Dabark rich surface must not clamp to G2/MRBD line caps");
    }

    @Test
    void conversationManagerFormatsCompactSurfacesWithinDeclaredBudgets() throws Exception {
        G2CliBackend cliStub = new G2CliBackend() {
            @Override public String id() { return "codex"; }
            @Override public Health probe() { return new Health(true, "ok"); }
            @Override public Answer answer(Turn turn, Duration timeout) {
                return new Answer(MULTI_LINE_DRAFT, "codex", "stub-model", 10L);
            }
        };
        G2CliProperties cliProps = new G2CliProperties();
        cliProps.setEnabled(true);
        cliProps.setOrder(List.of("codex"));
        G2ConversationMemory memory = new G2ConversationMemory(true, 12, 60);
        G2FailoverLog failoverLog = mock(G2FailoverLog.class);

        try (G2ConversationManager manager = new G2ConversationManager(
                cliProps, memory, failoverLog, List.of(cliStub))) {
            ChatRequestDto req = ChatRequestDto.builder().message("Status check").build();

            G2CliBackend.Answer mrbd = manager.answer("mrbd-sess", req, new MetaRaybanDisplaySurfaceAdapter().profile());
            assertTrue(mrbd.content().codePointCount(0, mrbd.content().length()) <= 280,
                    "Managed MRBD output must stay <= 280 chars: " + mrbd.content().length());
            assertTrue(mrbd.content().lines().count() <= 8,
                    "Managed MRBD output must stay <= 8 lines: " + mrbd.content().lines().count());
            assertFalse(mrbd.content().contains("http"), "Managed MRBD output must strip URLs");

            G2CliBackend.Answer wearable = manager.answer("wear-sess", req, new GenericWearableSurfaceAdapter().profile());
            assertTrue(wearable.content().codePointCount(0, wearable.content().length()) <= 400,
                    "Managed GenericWearable output must stay <= 400 chars: " + wearable.content().length());
            assertFalse(wearable.content().contains("http"), "Managed GenericWearable output must strip URLs");

            G2CliBackend.Answer g2 = manager.answer("g2-sess", req, new EvenG2SurfaceAdapter().profile());
            assertTrue(g2.content().codePointCount(0, g2.content().length()) > 280
                            && g2.content().codePointCount(0, g2.content().length()) <= 600,
                    "Managed Even G2 keeps configured 600-char cap without being capped to 250");

            G2CliBackend.Answer dabark = manager.answer("dabark-sess", req, new SmartphoneDabarkSurfaceAdapter().profile());
            assertTrue(dabark.content().contains("https://abandonwareai.kro.kr/chat"),
                    "Managed Dabark keeps URLs and full lines");
            assertTrue(dabark.content().lines().count() >= 12);
        }
    }

    @Test
    void fastPathHonorsCompactMrbdLineAndCharBudget() throws Exception {
        ChatService chatService = mock(ChatService.class);
        G2AgentAnswerPipeline pipeline = new G2AgentAnswerPipeline(chatService, List.of());
        G2FastAgentRegistration fastReg = mock(G2FastAgentRegistration.class);
        when(fastReg.isAvailable()).thenReturn(true);
        when(fastReg.answer(any())).thenReturn(new G2FastAgentRegistration.Answer(MULTI_LINE_DRAFT, "stub-fast"));
        ReflectionTestUtils.setField(pipeline, "fastAgentRegistration", fastReg);

        ChatRequestDto req = ChatRequestDto.builder()
                .message("Quick hello without web")
                .build();

        G2AgentAnswerPipeline.Result mrbd = pipeline.answer(req, new MetaRaybanDisplaySurfaceAdapter().profile());
        assertTrue(mrbd.content().codePointCount(0, mrbd.content().length()) <= 280,
                "Fast-path MRBD output must stay <= 280 chars: " + mrbd.content().length());
        assertTrue(mrbd.content().lines().count() <= 8,
                "Fast-path MRBD output must stay <= 8 lines (not pipeline maxLines=10): " + mrbd.content().lines().count());
        assertFalse(mrbd.content().contains("http"), "Fast-path MRBD output must strip URLs");
    }
}
