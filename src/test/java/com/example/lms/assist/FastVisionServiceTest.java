package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.llm.ModelSelectionException;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.chat.ChatRunRegistry;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.ImageContent;
import dev.langchain4j.data.message.TextContent;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.*;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** DEVIN 20261013 fast-path contract: direct call, first line first, bounded retry. */
class FastVisionServiceTest {

    private static MockEnvironment env() {
        return new MockEnvironment().withProperty("GEMINI_API_KEY", "test-fixture-key-0000000000000000");
    }

    private static FastVisionService service() {
        return new FastVisionService(env(), null);
    }

    private static ChatResponse response(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }

    @Test
    void configKeepsClientResizeWithinBounds() throws Exception {
        var resource = new org.springframework.core.io.ClassPathResource("configs/vision-fast.yaml");
        assertTrue(resource.exists(), "classpath configs/vision-fast.yaml must load");
        String yaml = new String(resource.getInputStream().readAllBytes(), java.nio.charset.StandardCharsets.UTF_8);
        int maxEdge = Integer.parseInt(yaml.replaceAll("(?s).*maxEdge:\\s*(\\d+).*", "$1"));
        long target = Long.parseLong(yaml.replaceAll("(?s).*targetBytes:\\s*(\\d+).*", "$1"));
        double quality = Double.parseDouble(yaml.replaceAll("(?s).*quality:\\s*([0-9.]+).*", "$1"));
        assertTrue(maxEdge <= 768, "maxEdge must stay at or below the 768px bound");
        assertTrue(target <= 153600, "targetBytes must stay at or below 150KiB");
        assertTrue(quality > 0 && quality <= 0.8, "JPEG quality bound");
        assertTrue(yaml.contains("mode: fast"), "vision.mode=fast is the default");
    }

    @Test
    void firstLineFoldsBeforeTheExplanation() {
        var service = service();
        var folds = new ConcurrentLinkedQueue<String>();
        service.invoker((model, messages, out) -> {
            out.delta("핵심 요약 한 줄\n");
            out.delta("설명 첫째 줄\n");
            out.delta("설명 둘째 줄");
            out.complete(response("핵심 요약 한 줄\n설명 첫째 줄\n설명 둘째 줄"));
        });
        var result = service.answerImage("무엇이 보이나요", "aW1hZ2U=", "image/png", () -> true, folds::add);
        assertEquals(List.of("핵심 요약 한 줄", "핵심 요약 한 줄\n설명 첫째 줄"), List.copyOf(folds),
                "첫 줄이 본문보다 먼저 fold 되어야 한다");
        assertTrue(result.text().startsWith("SNAPSHOT_USABLE:"), "마커가 없으면 usable 판정이 붙는다");
        assertTrue(result.text().contains("핵심 요약 한 줄"));
        var outcome = result.modelOutcome();
        assertNotNull(outcome);
        assertEquals("gemini-3.5-flash-lite", outcome.effectiveModel());
        assertFalse(outcome.isFallback());
    }

    @Test
    void imageContentPassesCallerBytesUnmodified() {
        var service = service();
        var seen = new ArrayList<ChatMessage>();
        service.invoker((model, messages, out) -> {
            seen.addAll(messages);
            out.complete(response("SNAPSHOT_USABLE: 1 | fast\n답"));
        });
        service.answerImage("q", "YmFzZTY0Ynl0ZXM=", null, () -> true, t -> {});
        var message = (UserMessage) seen.get(0);
        var image = message.contents().stream().filter(c -> c instanceof ImageContent)
                .map(c -> (ImageContent) c).findFirst().orElseThrow();
        assertEquals("YmFzZTY0Ynl0ZXM=", image.image().base64Data(), "서버 경로는 바이트를 늘리지 않는다");
        assertEquals("image/jpeg", image.image().mimeType(), "mediaType 기본값은 jpeg");
    }

    @Test
    void timeoutFallsBackOnce() {
        var service = service();
        service.timeoutMs = 120;
        service.fallback = "gemini-3.8-flash";
        var calls = new ArrayList<String>();
        var primaryOut = new java.util.concurrent.atomic.AtomicReference<FastVisionService.Out>();
        var folds = new ConcurrentLinkedQueue<String>();
        service.invoker((model, messages, out) -> {
            calls.add(model);
            if (model.equals("gemini-3.8-flash")) {
                primaryOut.get().delta("stale primary\n");
                out.delta("폴백 답변\n");
                out.complete(response("폴백 답변\n"));
            } else {
                primaryOut.set(out);
            }
        });
        var result = service.answerImage("q", "aW1n", "image/jpeg", () -> true, folds::add);
        assertEquals(List.of("gemini-3.5-flash-lite", "gemini-3.8-flash"), calls, "timeout 1회→fallback 1회");
        assertTrue(result.modelOutcome().isFallback());
        assertEquals("gemini-3.8-flash", result.modelOutcome().effectiveModel());
        assertEquals("backend_timeout", result.modelOutcome().reasonCode());
        assertEquals(List.of("폴백 답변"), List.copyOf(folds), "timed-out primary cannot publish into backup");
    }

    @Test
    void unauthorizedNeverRetries() {
        var service = service();
        var attempts = new AtomicInteger();
        service.invoker((model, messages, out) -> {
            attempts.incrementAndGet();
            throw new ModelSelectionException("provider_unauthorized");
        });
        var failure = assertThrows(ModelSelectionException.class,
                () -> service.answerImage("q", "aW1n", "image/jpeg", () -> true, t -> {}));
        assertEquals("provider_unauthorized", failure.code());
        assertEquals(1, attempts.get(), "401/403/429 계열은 재시도 없이 보고한다");
    }

    @Test
    void quotaFailureReportsWithoutFallback() {
        var service = service();
        var attempts = new AtomicInteger();
        service.invoker((model, messages, out) -> {
            attempts.incrementAndGet();
            out.error(new ModelSelectionException("quota_exceeded"));
        });
        var failure = assertThrows(ModelSelectionException.class,
                () -> service.answerImage("q", "aW1n", "image/jpeg", () -> true, t -> {}));
        assertEquals("quota_exceeded", failure.code());
        assertEquals(1, attempts.get());
    }

    @Test
    void missingKeyFailsSoftWithoutOutboundCall() {
        var service = new FastVisionService(new MockEnvironment(), null);
        var attempts = new AtomicInteger();
        service.invoker((model, messages, out) -> { attempts.incrementAndGet(); });
        var failure = assertThrows(ModelSelectionException.class,
                () -> service.answerImage("q", "aW1n", "image/jpeg", () -> true, t -> {}));
        assertEquals("provider_unauthorized", failure.code());
        assertEquals(0, attempts.get(), "키가 없으면 outbound 호출이 없다");
    }

    @Test
    void partialPublicationSuppressesFallback() {
        var service = service();
        var attempts = new AtomicInteger();
        service.invoker((model, messages, out) -> {
            attempts.incrementAndGet();
            out.delta("절반 답변\n");
            out.error(new ModelSelectionException("backend_unavailable"));
        });
        var failure = assertThrows(ModelSelectionException.class,
                () -> service.answerImage("q", "aW1n", "image/jpeg", () -> true, t -> {}));
        assertEquals(1, attempts.get(), "이미 공개된 부분 답변이 있으면 fallback으로 덮지 않는다");
        assertEquals("backend_unavailable", failure.code());
    }

    @Test
    void latePrimaryCallbacksCannotPublishDuringBackup() throws Exception {
        var service = service();
        var primaryOut = new java.util.concurrent.atomic.AtomicReference<FastVisionService.Out>();
        var backupOut = new java.util.concurrent.atomic.AtomicReference<FastVisionService.Out>();
        var backupStarted = new java.util.concurrent.CountDownLatch(1);
        var folds = new ConcurrentLinkedQueue<String>();
        var calls = new ArrayList<String>();
        service.invoker((model, messages, out) -> {
            calls.add(model);
            if (model.equals(service.primary)) {
                primaryOut.set(out);
                out.error(new ModelSelectionException("backend_unavailable"));
            } else {
                backupOut.set(out);
                backupStarted.countDown();
            }
        });
        var executor = java.util.concurrent.Executors.newSingleThreadExecutor();
        try {
            var pending = executor.submit(() -> service.answerImage(
                    "q", "aW1n", "image/jpeg", () -> true, folds::add));
            assertTrue(backupStarted.await(5, java.util.concurrent.TimeUnit.SECONDS));
            primaryOut.get().delta("stale primary\n");
            primaryOut.get().complete(response("stale primary\n"));
            primaryOut.get().error(new ModelSelectionException("backend_timeout"));
            backupOut.get().delta("backup answer\n");
            backupOut.get().complete(response("backup answer\n"));
            var result = pending.get(5, java.util.concurrent.TimeUnit.SECONDS);
            assertEquals(List.of(service.primary, service.fallback), calls);
            assertTrue(result.modelOutcome().isFallback());
            assertEquals("SNAPSHOT_USABLE: 1 | fast\nbackup answer", result.text());
            assertEquals(List.of("backup answer"), List.copyOf(folds),
                    "a failed attempt cannot publish into the active backup fold");
        } finally {
            executor.shutdownNow();
            assertTrue(executor.awaitTermination(5, java.util.concurrent.TimeUnit.SECONDS));
        }
    }

    @Test
    void completedAttemptIgnoresLateCallbacks() {
        var service = service();
        var completedOut = new java.util.concurrent.atomic.AtomicReference<FastVisionService.Out>();
        var folds = new ConcurrentLinkedQueue<String>();
        service.invoker((model, messages, out) -> {
            completedOut.set(out);
            out.complete(response("final answer"));
        });
        var result = service.answerImage("q", "aW1n", "image/jpeg", () -> true, folds::add);
        completedOut.get().delta("late answer\n");
        completedOut.get().error(new ModelSelectionException("backend_timeout"));
        assertEquals("SNAPSHOT_USABLE: 1 | fast\nfinal answer", result.text());
        assertTrue(folds.isEmpty(), "completion closes the attempt even while the request stays current");
    }

    @Test
    void directFailureClosesAttemptBeforeFallback() {
        var service = service();
        var primaryOut = new java.util.concurrent.atomic.AtomicReference<FastVisionService.Out>();
        var folds = new ConcurrentLinkedQueue<String>();
        service.invoker((model, messages, out) -> {
            if (model.equals(service.primary)) {
                primaryOut.set(out);
                throw new ModelSelectionException("backend_unavailable");
            }
            primaryOut.get().delta("stale primary\n");
            out.delta("backup answer\n");
            out.complete(response("backup answer"));
        });
        var result = service.answerImage("q", "aW1n", "image/jpeg", () -> true, folds::add);
        assertTrue(result.modelOutcome().isFallback());
        assertEquals(List.of("backup answer"), List.copyOf(folds));
    }

    // ===== DEVIN 20261014: 5개 렌즈 모드 동일조건 비교 (vision.mode=fast) =====

    private static final String LENS_IMAGE = "c2FtZS1mYWtlLWpwZWctYnl0ZXM=";
    private static final String LENS_MEDIA = "image/jpeg";
    private static final String LENS_QUESTION = "이게 뭐야?";
    private static final List<String> LENS_MODES = List.of("SCENE", "TEXT", "TRANSLATE", "OBJECT", "ASK");
    private static final Map<String, String> LENS_MARK = Map.of(
            "SCENE", "풍경",
            "TEXT", "글자를 그대로",
            "TRANSLATE", "한국어로 번역",
            "OBJECT", "물건",
            "ASK", "질문에 짧게");

    private static String yamlPrompt() throws Exception {
        var resource = new org.springframework.core.io.ClassPathResource("configs/vision-fast.yaml");
        String yaml = new String(resource.getInputStream().readAllBytes(), java.nio.charset.StandardCharsets.UTF_8);
        var m = java.util.regex.Pattern.compile("(?m)^\\s*prompt:\\s*\"([^\"]*)\"").matcher(yaml);
        return m.find() ? m.group(1) : "";
    }

    private static FastVisionService lensService() throws Exception {
        var service = service();
        service.prompt = yamlPrompt();
        return service;
    }

    private record Capture(String text, String imageBase64, String mimeType) {}

    private static Capture outbound(FastVisionService service, String question) {
        var sink = new ArrayList<ChatMessage>();
        service.invoker((model, messages, out) -> {
            sink.addAll(messages);
            out.complete(response("SNAPSHOT_USABLE: 1 | fast\n답"));
        });
        service.answerImage(question, LENS_IMAGE, LENS_MEDIA, () -> true, t -> {});
        var message = (UserMessage) sink.get(0);
        String text = message.contents().stream().filter(c -> c instanceof TextContent)
                .map(c -> ((TextContent) c).text()).findFirst().orElseThrow();
        var image = message.contents().stream().filter(c -> c instanceof ImageContent)
                .map(c -> (ImageContent) c).findFirst().orElseThrow();
        return new Capture(text, image.image().base64Data(), image.image().mimeType());
    }

    private static NovaFocusHistoryService.Context fixedMemory() {
        return new NovaFocusHistoryService.Context(List.of(), "", List.of(), List.of(),
                new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED, "fixed-fixture"),
                0, 400, false, false);
    }

    private static NovaFocusAnswerService adapter(ChatService chat, FastVisionService fast, String visionMode) {
        var runs = new ChatRunRegistry();
        ReflectionTestUtils.setField(runs, "replayCapacity", 32);
        ReflectionTestUtils.setField(runs, "ttlSeconds", 60);
        var adapter = new NovaFocusAnswerService(chat, mock(PublicRequestBudgetGuard.class), runs);
        ReflectionTestUtils.setField(adapter, "fastVision", fast);
        ReflectionTestUtils.setField(adapter, "visionMode", visionMode);
        return adapter;
    }

    private static void shutdownRuns(NovaFocusAnswerService adapter) {
        var runs = (ChatRunRegistry) ReflectionTestUtils.getField(adapter, "runs");
        if (runs != null) ReflectionTestUtils.invokeMethod(runs, "shutdown");
    }

    private static String sha12(String value) {
        try {
            var md = java.security.MessageDigest.getInstance("SHA-256");
            return java.util.HexFormat.of().formatHex(
                    md.digest(value.getBytes(java.nio.charset.StandardCharsets.UTF_8))).substring(0, 12);
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    @Test
    void allLensModesPrependInstructionAndKeepOriginalQuestion() {
        for (String name : LENS_MODES) {
            String synthesized = NovaFocusLensMode.valueOf(name).question(LENS_QUESTION, LENS_IMAGE, true);
            assertTrue(synthesized.contains(LENS_MARK.get(name)), name + " instruction substring");
            assertTrue(synthesized.endsWith(LENS_QUESTION), name + " original question preserved");
        }
    }

    @Test
    void fastOutboundCarriesEachModeInstructionAndOriginalQuestion() throws Exception {
        var service = lensService();
        for (String name : LENS_MODES) {
            String synthesized = NovaFocusLensMode.valueOf(name).question(LENS_QUESTION, LENS_IMAGE, true);
            var capture = outbound(service, synthesized);
            assertTrue(capture.text().contains(LENS_MARK.get(name)), name + " instruction on the wire");
            assertTrue(capture.text().contains(LENS_QUESTION), name + " original question on the wire");
            assertTrue(capture.text().contains(synthesized), name + " synthesized question passed through");
        }
    }

    @Test
    void allLensModesSendIdenticalImageBytesAndMediaType() throws Exception {
        var service = lensService();
        var captures = new ArrayList<Capture>();
        for (String name : LENS_MODES) {
            captures.add(outbound(service, NovaFocusLensMode.valueOf(name).question(LENS_QUESTION, LENS_IMAGE, true)));
        }
        for (var capture : captures) {
            assertEquals(LENS_IMAGE, capture.imageBase64(), "image bytes identical across modes");
            assertEquals(LENS_MEDIA, capture.mimeType(), "mediaType identical across modes");
        }
        var texts = captures.stream().map(Capture::text).collect(java.util.stream.Collectors.toSet());
        assertEquals(LENS_MODES.size(), texts.size(), "outbound text differs only by lens instruction");
    }

    @Test
    void answerServiceFastModeDelegatesSynthesizedQuestionToFastVision() throws Exception {
        var chat = mock(ChatService.class);
        var fast = mock(FastVisionService.class);
        when(fast.answerImage(any(), any(), any(), any(), any()))
                .thenReturn(new NovaFocusAnswer.Result("fast-ok", null));
        var adapter = adapter(chat, fast, "fast");
        try {
            String synthesized = NovaFocusLensMode.TEXT.question(LENS_QUESTION, LENS_IMAGE, true);
            var result = adapter.answerResult(7L, synthesized, LENS_IMAGE, LENS_MEDIA, fixedMemory(), null, () -> true);
            assertEquals("fast-ok", result.text());
            verify(fast).answerImage(eq(synthesized), eq(LENS_IMAGE), eq(LENS_MEDIA), any(), any());
            verifyNoInteractions(chat);
        } finally { shutdownRuns(adapter); }
    }

    @Test
    void answerServiceToolModeKeepsExistingChatChain() throws Exception {
        var chat = mock(ChatService.class);
        var fast = mock(FastVisionService.class);
        var adapter = adapter(chat, fast, "tool");
        when(chat.continueChat(any(), isNull(), any())).thenReturn(ChatResult.of("tool-ok", "fixed-fixture", false));
        try {
            String synthesized = NovaFocusLensMode.TEXT.question(LENS_QUESTION, LENS_IMAGE, true);
            var result = adapter.answerResult(7L, synthesized, LENS_IMAGE, LENS_MEDIA, fixedMemory(), null, () -> true);
            assertEquals("tool-ok", result.text());
            verifyNoInteractions(fast);
            var request = ArgumentCaptor.forClass(ChatRequestDto.class);
            verify(chat).continueChat(request.capture(), isNull(), any());
            assertEquals(synthesized, request.getValue().getMessage(), "tool 경로는 공통 prompt 없이 합성 question만 보낸다");
            assertEquals(LENS_IMAGE, request.getValue().getImageBase64());
            assertEquals(LENS_MEDIA, request.getValue().getImageMediaType());
        } finally { shutdownRuns(adapter); }
    }

    @Test
    void commonPromptDefersToLensInstruction() throws Exception {
        String prompt = yamlPrompt();
        assertFalse(prompt.isEmpty(), "configs/vision-fast.yaml prompt must load");
        var service = lensService();
        String synthesized = NovaFocusLensMode.TEXT.question(LENS_QUESTION, LENS_IMAGE, true);
        var capture = outbound(service, synthesized);
        // TEXT 렌즈는 "원문 옮기기 우선, 마지막 요약"인데 공통 prompt가 "첫 줄=15자 핵심"을
        // 무조건 강제하면 출력 순서가 충돌한다. 와이어 프롬프트에 렌즈 우선 문구가 있어야 한다.
        assertTrue(capture.text().contains("렌즈 지시") && capture.text().contains("우선"),
                "공통 prompt는 렌즈 지시와 충돌할 때 렌즈 지시를 우선한다는 문구를 포함해야 한다");
    }

    @Test
    void comparisonRowsCapturedForAllLensModesAndBothPaths() throws Exception {
        var service = lensService();
        var rows = new ArrayList<String>();
        rows.add("mode\tpath\tinstruction_present\toriginal_present\tmedia_type\timage_b64_sha12\toutbound_sha12\toutbound_len");
        for (String name : LENS_MODES) {
            String synthesized = NovaFocusLensMode.valueOf(name).question(LENS_QUESTION, LENS_IMAGE, true);
            var capture = outbound(service, synthesized);
            rows.add(String.join("\t", name, "fast",
                    String.valueOf(capture.text().contains(LENS_MARK.get(name))),
                    String.valueOf(capture.text().contains(LENS_QUESTION)),
                    capture.mimeType(), sha12(capture.imageBase64()),
                    sha12(capture.text()), String.valueOf(capture.text().length())));
        }
        var chat = mock(ChatService.class);
        var fast = mock(FastVisionService.class);
        var adapter = adapter(chat, fast, "tool");
        when(chat.continueChat(any(), isNull(), any())).thenReturn(ChatResult.of("tool-ok", "fixed-fixture", false));
        try {
            String synthesized = NovaFocusLensMode.TEXT.question(LENS_QUESTION, LENS_IMAGE, true);
            adapter.answerResult(7L, synthesized, LENS_IMAGE, LENS_MEDIA, fixedMemory(), null, () -> true);
            var request = ArgumentCaptor.forClass(ChatRequestDto.class);
            verify(chat).continueChat(request.capture(), isNull(), any());
            String message = request.getValue().getMessage();
            rows.add(String.join("\t", "TEXT", "tool",
                    String.valueOf(message.contains(LENS_MARK.get("TEXT"))),
                    String.valueOf(message.contains(LENS_QUESTION)),
                    request.getValue().getImageMediaType(), sha12(request.getValue().getImageBase64()),
                    sha12(message), String.valueOf(message.length())));
        } finally { shutdownRuns(adapter); }
        var dir = java.nio.file.Files.createDirectories(java.nio.file.Path.of("build", "fast-vision-compare"));
        java.nio.file.Files.writeString(dir.resolve("modes.tsv"), String.join("\n", rows) + "\n");
        assertEquals(LENS_MODES.size() + 2, rows.size(), "5 fast rows + header + 1 tool row");
        var shas = rows.subList(1, rows.size()).stream().map(r -> r.split("\t")[6])
                .collect(java.util.stream.Collectors.toSet());
        assertEquals(LENS_MODES.size() + 1, shas.size(), "every path yields a distinct outbound prompt");
    }

    // ===== DEVIN 20261014: fast 경로 단계 타이밍(ms) mock 기록 =====

    @Test
    void fastStageMsRecordedForAllLensModes() throws Exception {
        var service = lensService();
        var rows = new ArrayList<String>();
        rows.add("mode\tpath\timage_b64_sha12\tstage_ms");
        for (String name : LENS_MODES) {
            String synthesized = NovaFocusLensMode.valueOf(name).question(LENS_QUESTION, LENS_IMAGE, true);
            long began = System.nanoTime();
            var capture = outbound(service, synthesized);
            long stageMs = java.util.concurrent.TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - began);
            assertTrue(stageMs >= 0, name + " stage_ms must be finite non-negative");
            rows.add(String.join("\t", name, "fast", sha12(capture.imageBase64()), String.valueOf(stageMs)));
        }
        var dir = java.nio.file.Files.createDirectories(java.nio.file.Path.of("build", "fast-vision-compare"));
        java.nio.file.Files.writeString(dir.resolve("modes-ms.tsv"), String.join("\n", rows) + "\n");
        assertEquals(LENS_MODES.size() + 1, rows.size(), "5 fast ms rows + header");
        var imageShas = rows.subList(1, rows.size()).stream().map(r -> r.split("\t")[2])
                .collect(java.util.stream.Collectors.toSet());
        assertEquals(1, imageShas.size(), "identical image identity across all 5 modes");
    }

    // ===== DEVIN 20261014 WP2: fast accept/switch ownership contract =====

    @Test
    void primarySuccessCountsSingleOutboundWithoutFallback() {
        var service = service();
        var attempts = new AtomicInteger();
        service.invoker((model, messages, out) -> {
            attempts.incrementAndGet();
            out.complete(response("SNAPSHOT_USABLE: 1 | fast\n답"));
        });
        var result = service.answerImage("q", "aW1n", "image/jpeg", () -> true, t -> {});
        assertEquals(1, attempts.get(), "primary 성공은 outbound 1회로만 집계된다");
        assertFalse(result.modelOutcome().isFallback());
        assertEquals("gemini-3.5-flash-lite", result.modelOutcome().effectiveModel());
    }

    @Test
    void backupRunsAtMostOnceThenTerminatesWithFocusFastCode() {
        var service = service();
        var calls = new ArrayList<String>();
        service.invoker((model, messages, out) -> {
            calls.add(model);
            out.error(new ModelSelectionException("backend_timeout"));
        });
        var failure = assertThrows(IllegalStateException.class,
                () -> service.answerImage("q", "aW1n", "image/jpeg", () -> true, t -> {}));
        assertEquals(List.of("gemini-3.5-flash-lite", "gemini-3.8-flash"), calls, "backup은 최대 1회다");
        assertEquals("focus_fast_backend_timeout", failure.getMessage(),
                "backup 소진 후 outer 재호출을 막는 focus_fast_* 코드로 종료해야 한다");
        assertEquals(IllegalStateException.class, failure.getClass(),
                "재시도 가능한 ModelSelectionException으로 노출되지 않는다");
    }

    @Test
    void lateOutputAfterSwitchOrCancelIsIgnored() {
        var service = service();
        var current = new java.util.concurrent.atomic.AtomicBoolean(true);
        var folds = new ConcurrentLinkedQueue<String>();
        service.invoker((model, messages, out) -> {
            out.delta("첫 줄\n");
            current.set(false);
            out.delta("늦은 줄\n");
            out.complete(response("첫 줄\n늦은 줄\n"));
        });
        assertThrows(java.util.concurrent.CancellationException.class,
                () -> service.answerImage("q", "aW1n", "image/jpeg", current::get, folds::add));
        assertEquals(List.of("첫 줄"), List.copyOf(folds),
                "전환/취소 이후 도착한 late delta는 fold에 반영되지 않아야 한다");
    }

    @Test
    void cancelWithoutTerminalCallbackReleasesWaitingWorker() throws Exception {
        var service = service();
        service.timeoutMs = 30_000;
        var current = new java.util.concurrent.atomic.AtomicBoolean(true);
        var calls = new AtomicInteger();
        var folds = new ConcurrentLinkedQueue<String>();
        var captured = new java.util.concurrent.atomic.AtomicReference<FastVisionService.Out>();
        var workerThread = new java.util.concurrent.atomic.AtomicReference<Thread>();
        var invoked = new java.util.concurrent.CountDownLatch(1);
        service.invoker((model, messages, out) -> {
            calls.incrementAndGet();
            captured.set(out);
            workerThread.set(Thread.currentThread());
            invoked.countDown();
            // The provider never sends complete/error after this invocation.
        });
        var worker = java.util.concurrent.Executors.newSingleThreadExecutor();
        var pending = worker.submit(() -> service.answerImage(
                "q", "aW1n", "image/jpeg", current::get, folds::add));
        try {
            assertTrue(invoked.await(1, java.util.concurrent.TimeUnit.SECONDS));
            long waitDeadline = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(1);
            boolean awaitingCallback = false;
            while (System.nanoTime() < waitDeadline) {
                var stack = Arrays.asList(workerThread.get().getStackTrace());
                awaitingCallback = stack.stream().anyMatch(frame ->
                        frame.getClassName().equals(java.util.concurrent.CountDownLatch.class.getName())
                                && frame.getMethodName().equals("await"))
                        && stack.stream().anyMatch(frame ->
                                frame.getClassName().equals(FastVisionService.class.getName())
                                        && frame.getMethodName().equals("once"));
                if (awaitingCallback) break;
                Thread.sleep(5);
            }
            assertTrue(awaitingCallback, "worker must enter the provider callback wait before cancellation");
            current.set(false);
            var failure = assertThrows(java.util.concurrent.ExecutionException.class,
                    () -> pending.get(1500, java.util.concurrent.TimeUnit.MILLISECONDS),
                    "cancel must release the caller without waiting for the 31.5s provider deadline");
            assertInstanceOf(java.util.concurrent.CancellationException.class, failure.getCause());
            assertEquals(1, calls.get(), "cancel must not start a fallback attempt");
            assertTrue(folds.isEmpty());

            // A later turn becoming current must not reopen the abandoned attempt.
            current.set(true);
            captured.get().delta("late line\n");
            captured.get().complete(response("late result"));
            captured.get().error(new ModelSelectionException("backend_unavailable"));
            assertTrue(folds.isEmpty());
        } finally {
            pending.cancel(true);
            worker.shutdownNow();
            assertTrue(worker.awaitTermination(1, java.util.concurrent.TimeUnit.SECONDS));
        }
    }

    @Test
    void fallbackReusesIdenticalImageBytesAndOrder() {
        var service = service();
        var images = new ArrayList<ImageContent>();
        var kinds = new ArrayList<List<String>>();
        service.invoker((model, messages, out) -> {
            var message = (UserMessage) messages.get(0);
            kinds.add(message.contents().stream().map(c -> c.getClass().getSimpleName()).toList());
            message.contents().stream().filter(c -> c instanceof ImageContent)
                    .map(c -> (ImageContent) c).findFirst().ifPresent(images::add);
            if (model.equals("gemini-3.8-flash")) {
                out.complete(response("SNAPSHOT_USABLE: 1 | fast\n답"));
            } else {
                out.error(new ModelSelectionException("backend_unavailable"));
            }
        });
        service.answerImage("q", "Y2FsbGVyLWJ5dGVzLTAx", "image/png", () -> true, t -> {});
        assertEquals(2, images.size(), "primary+fallback 모두 같은 messages를 받는다");
        for (var image : images) {
            assertEquals("Y2FsbGVyLWJ5dGVzLTAx", image.image().base64Data(),
                    "전환해도 호출자 image bytes를 수정 없이 전달한다");
            assertEquals("image/png", image.image().mimeType());
        }
        assertEquals(List.of("TextContent", "ImageContent"), kinds.get(0));
        assertEquals(kinds.get(0), kinds.get(1), "전환해도 message content 순서가 유지된다");
    }

    @Test
    void offEntryCancelAndMidCancelGuardsSuppressOutboundAndFallback() {
        var off = service();
        off.enabled = false;
        var offCalls = new AtomicInteger();
        off.invoker((model, messages, out) -> offCalls.incrementAndGet());
        assertThrows(IllegalStateException.class,
                () -> off.answerImage("q", "aW1n", "image/jpeg", () -> true, t -> {}));
        assertEquals(0, offCalls.get(), "vision.fast.enabled=false면 outbound가 없다");

        var cold = service();
        var coldCalls = new AtomicInteger();
        cold.invoker((model, messages, out) -> coldCalls.incrementAndGet());
        assertThrows(java.util.concurrent.CancellationException.class,
                () -> cold.answerImage("q", "aW1n", "image/jpeg", () -> false, t -> {}));
        assertEquals(0, coldCalls.get(), "current=false 진입은 outbound 없이 cancel된다");

        var switched = service();
        var current = new java.util.concurrent.atomic.AtomicBoolean(true);
        var calls = new ArrayList<String>();
        switched.invoker((model, messages, out) -> {
            calls.add(model);
            current.set(false);
            out.error(new ModelSelectionException("backend_timeout"));
        });
        assertThrows(java.util.concurrent.CancellationException.class,
                () -> switched.answerImage("q", "aW1n", "image/jpeg", current::get, t -> {}));
        assertEquals(1, calls.size(), "전환/취소 시 fallback 호출도 하지 않는다");
    }
}
