package com.example.lms.assist;

import com.example.lms.guard.KeyResolver;
import com.example.lms.llm.ModelSelectionException;
import com.example.lms.llm.LocalLlmGatewaySecurity;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.ImageContent;
import dev.langchain4j.data.message.TextContent;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.model.chat.response.StreamingChatResponseHandler;
import dev.langchain4j.model.openai.OpenAiChatRequestParameters;
import dev.langchain4j.model.openai.OpenAiStreamingChatModel;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;

/**
 * Fast direct vision path (DEVIN 20261013): one lightweight API vision call that
 * bypasses the model/tool/agent chain. Streams the first answer line through the
 * existing foldPartial consumer so the lens shows a summary while the body lands.
 *
 * <p>Search is never invoked here: the snapshot route submits SearchMode.OFF and
 * this service performs no retrieval, so a disabled search setting means zero
 * search calls by construction.</p>
 */
@Service
@ConditionalOnProperty(name = "conversate.enabled", havingValue = "true")
public class FastVisionService {
    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(FastVisionService.class);

    /** Non-terminal transport failures; auth/quota/report codes never retry. */
    private static final Set<String> FALLBACK_CODES = Set.of(
            "backend_timeout", "backend_unavailable", "model_unavailable", "stream_failed");
    private static final java.util.regex.Pattern SNAPSHOT_MARK = java.util.regex.Pattern.compile(
            "^SNAPSHOT_(UN)?USABLE:\\s*(.*)$");
    private static final java.util.regex.Pattern SNAPSHOT_FRAGMENT = NovaFocusAnswerService.SNAPSHOT_CONTROL;

    private final Environment env;
    private final KeyResolver keys;

    @Value("${vision.fast.enabled:true}")
    boolean enabled = true;
    @Value("${vision.fast.primary:gemini-3.5-flash-lite}")
    String primary = "gemini-3.5-flash-lite";
    @Value("${vision.fast.fallback:gemini-3.8-flash}")
    String fallback = "gemini-3.8-flash";
    @Value("${vision.fast.timeout-ms:4000}")
    long timeoutMs = 4000;
    @Value("${vision.fast.max-tokens:512}")
    int maxTokens = 512;
    @Value("${vision.fast.base-url:https://generativelanguage.googleapis.com/v1beta/openai}")
    String baseUrl = "https://generativelanguage.googleapis.com/v1beta/openai";
    @Value("${vision.fast.credential-env:GEMINI_API_KEY}")
    String credentialEnv = "GEMINI_API_KEY";
    @Value("${vision.fast.prompt:}")
    String prompt = "";

    @Autowired
    public FastVisionService(Environment env,
            @Autowired(required = false) KeyResolver keys) {
        this.env = env;
        this.keys = keys;
    }

    /** Out seam used by tests; production default streams via OpenAI-compatible HTTP. */
    interface VisionCall {
        void call(String model, List<ChatMessage> messages, Out out) throws Exception;
    }
    interface Out {
        void delta(String text);
        void complete(ChatResponse response);
        void error(Throwable failure);
    }
    private VisionCall invoker;

    void invoker(VisionCall call) { this.invoker = call; }

    /** 단일 호출 경계: 툴 체인·검색·검색 공지 없이 비전 모델 한 번만 부른다. */
    public NovaFocusAnswer.Result answerImage(String question, String imageBase64, String imageMediaType,
            BooleanSupplier current, Consumer<String> foldPartial) {
        return answerImage(question,imageBase64,imageMediaType,current,foldPartial,true);
    }
    /** A policy-owned AUTO primary; any backup is selected by the caller's explicit routing gate. */
    NovaFocusAnswer.Result answerImagePrimary(String question,String imageBase64,String imageMediaType,
            BooleanSupplier current,Consumer<String> foldPartial) {
        return answerImage(question,imageBase64,imageMediaType,current,foldPartial,false);
    }
    private NovaFocusAnswer.Result answerImage(String question,String imageBase64,String imageMediaType,
            BooleanSupplier current,Consumer<String> foldPartial,boolean privateFallback) {
        requireCurrent(current);
        if (!enabled) throw new IllegalStateException("focus_fast_disabled");
        String key = apiKey();
        if (!LocalLlmGatewaySecurity.hasUsableRemoteSecret(key))
            throw new ModelSelectionException("provider_unauthorized");
        String model = StringUtils.hasText(primary) ? primary.trim() : "gemini-3.5-flash-lite";
        var messages = List.<ChatMessage>of(UserMessage.from(
                TextContent.from(userText(question)),
                ImageContent.from(imageBase64.trim(), mediaType(imageMediaType))));

        long began = System.nanoTime();
        var emitted = new AtomicBoolean(false);
        var acc = new FoldAccumulator(foldPartial == null ? t -> {} : t -> {
            emitted.set(true);
            foldPartial.accept(t);
        });
        var firstChar = new AtomicReference<Long>(null);

        String text;
        NovaFocusAnswer.ModelOutcome outcome;
        try {
            text = once(model, messages, current, acc, firstChar, key);
            outcome = new NovaFocusAnswer.ModelOutcome(model, "fast-vision", model, false, "none", null);
        } catch (RuntimeException first) {
            requireCurrent(current);
            log.warn("[AWX][vision-fast] attempt failed model={} code={} class={}",
                    model, reasonCode(first), first.getClass().getName());
            if (!privateFallback || emitted.get() || !fallbackAllowed(first)) throw first;
            var focusAttempts=com.example.lms.llm.FocusAttemptBudget.current();
            if(focusAttempts!=null&&(!com.example.lms.llm.FocusAttemptBudget.provenOutputFree(first)||!focusAttempts.tryAcquire("photo_fallback")))throw first;
            String second = StringUtils.hasText(fallback) ? fallback.trim() : "";
            if (second.isEmpty() || second.equals(model)) throw first;
            String secondKey = apiKey();
            try (var providerAttempt=com.example.lms.llm.FocusAttemptBudget.providerScope(true)) {
                var fresh = new FoldAccumulator(foldPartial == null ? t -> {} : t -> {
                    emitted.set(true);
                    foldPartial.accept(t);
                });
                text = once(second, messages, current, fresh, firstChar, secondKey);
                outcome = new NovaFocusAnswer.ModelOutcome(model, "fast-vision", second, true,
                        reasonCode(first), first.getClass().getSimpleName());
            } catch (RuntimeException secondFailure) {
                // fallback 소진: 외부 answerWithRetry의 재시도 대상 코드는 focus_fast_*로 바꿔 이중 호출을 막는다.
                if (secondFailure instanceof java.util.concurrent.CancellationException) throw secondFailure;
                throw new IllegalStateException("focus_fast_" + reasonCode(secondFailure));
            }
        }
        requireCurrent(current);
        String rawText = text;
        int rawBodyChars = bodyOf(rawText).length();
        int rawLines = rawText.replace("\r\n", "\n").split("\n", -1).length;
        long rawControlLines = rawText.lines().map(String::strip)
                .filter(line -> SNAPSHOT_MARK.matcher(line).matches() || SNAPSHOT_FRAGMENT.matcher(line).matches()).count();
        int rawEscapedBreaks = (rawText.length() - rawText.replace("\\n", "").length()) / 2;
        text = NovaFocusAnswerService.photoAnswerText(text);
        int projectedChars = text == null ? 0 : text.length();
        int projectedBodyChars = bodyOf(text).length();
        // 마커가 없으면 verdict 재시도를 피하려고 로컬에서 usable 판정을 붙인다.
        String body = bodyOf(text);
        if (!body.isEmpty()) {
            var verdict = NovaFocusService.parseSnapshotVerdict(text);
            if (!verdict.markerSeen()) text = "SNAPSHOT_USABLE: 1 | fast\n" + body;
        }
        long totalMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - began);
        Long firstMs = firstChar.get();
        // Counts and a server-side enum only: never log provider text, question, image or key.
        log.info("[AWX][vision-fast] model={} bytes={} firstCharMs={} totalMs={} fallback={} photoPriceVerification=not_performed rawChars={} rawLines={} rawControlLines={} rawBodyChars={} rawEscapedBreaks={} projectedChars={} projectedBodyChars={} returnedBodyChars={} finishReason={} maxTokens={}",
                outcome.effectiveModel(), imageBase64 == null ? 0 : imageBase64.length(),
                firstMs == null ? "not_observed" : TimeUnit.NANOSECONDS.toMillis(firstMs - began),
                totalMs, outcome.isFallback(), rawText.length(), rawLines, rawControlLines, rawBodyChars, rawEscapedBreaks,
                projectedChars, projectedBodyChars, bodyOf(text).length(),
                com.example.lms.search.TraceStore.get("focus.vision.finishReason"), maxTokens);
        return new NovaFocusAnswer.Result(text, null, outcome);
    }

    private String once(String model, List<ChatMessage> messages, BooleanSupplier current,
            FoldAccumulator acc, AtomicReference<Long> firstChar, String key) {
        var latch = new CountDownLatch(1);
        var done = new AtomicReference<ChatResponse>();
        var failed = new AtomicReference<Throwable>();
        var raw = new StringBuilder();
        var accepting = new AtomicBoolean(true);
        var out = new Out() {
            public synchronized void delta(String piece) {
                if (!accepting.get() || piece == null || piece.isEmpty()) return;
                // 전환/취소 후 도착한 late delta는 fold로 흘려보내지 않는다.
                if (current != null && !current.getAsBoolean()) return;
                if (firstChar.get() == null) firstChar.set(System.nanoTime());
                raw.append(piece);
                acc.pump(raw);
            }
            public synchronized void complete(ChatResponse response) {
                if (!accepting.getAndSet(false)) return;
                done.set(response);
                latch.countDown();
            }
            public synchronized void error(Throwable failure) {
                if (!accepting.getAndSet(false)) return;
                failed.set(failure);
                latch.countDown();
            }
        };
        try {
            try(var providerAttempt=com.example.lms.llm.FocusAttemptBudget.providerScope(false)){invoker().call(model, messages, out);}
            long waitMs = Math.max(1000, timeoutMs + 1500);
            long remainingNanos = TimeUnit.MILLISECONDS.toNanos(waitMs);
            long deadline = System.nanoTime() + remainingNanos;
            try {
                // [WHY 2026-10-25] latch 대기를 <=50ms 슬라이스로 나눠 매번 requireCurrent — superseded slice가 전체 timeout만큼 블록되지 않게 협동 취소하고, deadline으로 총 예산은 보존한다.
                requireCurrent(current);
                while (!latch.await(Math.min(remainingNanos, TimeUnit.MILLISECONDS.toNanos(50)),
                        TimeUnit.NANOSECONDS)) {
                    requireCurrent(current);
                    remainingNanos = deadline - System.nanoTime();
                    if (remainingNanos <= 0) throw new ModelSelectionException("backend_timeout");
                }
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                throw new java.util.concurrent.CancellationException("focus_stream_cancelled");
            }
            requireCurrent(current);
            if (failed.get() != null) throw propagate(failed.get());
            var response = done.get();
            com.example.lms.search.TraceStore.put("focus.vision.finishReason",
                    response == null || response.finishReason() == null ? "not_observed" : response.finishReason().name());
            String text = response == null || response.aiMessage() == null ? null : response.aiMessage().text();
            if (!StringUtils.hasText(text)) throw new ModelSelectionException("backend_unavailable");
            return text;
        } catch (RuntimeException direct) {
            throw direct;
        } catch (Exception checked) {
            throw new IllegalStateException(checked);
        } finally {
            // A timed-out or otherwise exited attempt no longer owns fold publication.
            synchronized (out) {
                accepting.set(false);
            }
        }
    }

    private VisionCall invoker() {
        if (invoker != null) return invoker;
        return (model, messages, out) -> {
            var streamingModel = OpenAiStreamingChatModel.builder()
                    .baseUrl(baseUrl)
                    .apiKey(apiKey())
                    .modelName(model)
                    .timeout(Duration.ofMillis(Math.max(1000, timeoutMs)))
                    .maxTokens(maxTokens)
                    .build();
            streamingModel.doChat(ChatRequest.builder().messages(messages)
                    .parameters(OpenAiChatRequestParameters.builder()
                            .modelName(model).build())
                    .build(),
                    new StreamingChatResponseHandler() {
                        public void onPartialResponse(String partial) { out.delta(partial); }
                        public void onCompleteResponse(ChatResponse response) { out.complete(response); }
                        public void onError(Throwable error) { out.error(error); }
                    });
        };
    }

    boolean hasPrimaryCredentials() {
        return LocalLlmGatewaySecurity.hasUsableRemoteSecret(apiKey());
    }

    private String apiKey() {
        String key = env == null ? null : env.getProperty(credentialEnv);
        if (!LocalLlmGatewaySecurity.hasUsableRemoteSecret(key) && keys != null
                && "GEMINI_API_KEY".equals(credentialEnv))
            key = keys.resolveGeminiApiKeyStrict();
        return key;
    }

    private String userText(String question) {
        String instructions = StringUtils.hasText(prompt) ? prompt.strip() : "";
        if (question == null || !question.contains(NovaFocusAnswerService.PHOTO_ANSWER_INSTRUCTION))
            instructions += "\n\n" + NovaFocusAnswerService.PHOTO_ANSWER_INSTRUCTION;
        instructions += "\n이 경로는 검색을 수행하지 않는다. 독립적인 가격 검증도 하지 않는다. 현재 사진에서 읽힌 금액은 오독 가능성이 있으며 확인된 판매가로 단정하지 않는다.";
        // Keep the current lens instruction and original question last, after shared policy.
        return instructions + "\n\n" + (question == null ? "" : question);
    }

    private static String mediaType(String value) {
        return StringUtils.hasText(value) ? value.trim() : "image/jpeg";
    }

    static boolean fallbackAllowed(RuntimeException failure) {
        String code = reasonCode(failure);
        return FALLBACK_CODES.contains(code);
    }

    private static String reasonCode(Throwable failure) {
        if (failure instanceof ModelSelectionException known) return known.code();
        if (failure instanceof java.util.concurrent.CancellationException) return "request_cancelled";
        return ModelSelectionException.failure(failure).code();
    }

    private static RuntimeException propagate(Throwable failure) {
        if (failure instanceof RuntimeException runtime) return runtime;
        return ModelSelectionException.failure(failure);
    }

    private static void requireCurrent(BooleanSupplier current) {
        if (current != null && !current.getAsBoolean())
            throw new java.util.concurrent.CancellationException("focus_stream_cancelled");
    }

    /** Strip marker/fragment lines the same way the service-side verdict parser does. */
    private static String bodyOf(String text) {
        if (text == null) return "";
        var body = new StringBuilder();
        for (String line : text.replace("\r\n", "\n").split("\n", -1)) {
            String t = line.strip();
            if (SNAPSHOT_MARK.matcher(t).matches() || SNAPSHOT_FRAGMENT.matcher(t).matches()) continue;
            body.append(line).append('\n');
        }
        return body.toString().strip();
    }

    /**
     * Streams cumulative body-only prefixes: complete lines that survive the verdict
     * marker strip. Every emitted value is a strict prefix of the final body, which
     * satisfies foldPartial's cumulative-prefix contract.
     */
    private static final class FoldAccumulator implements Consumer<StringBuilder> {
        private final Consumer<String> out;
        private String emitted = "";
        FoldAccumulator(Consumer<String> out) { this.out = out; }
        @Override public void accept(StringBuilder raw) { pump(raw); }
        void pump(StringBuilder raw) {
            int end = raw.lastIndexOf("\n");
            if (end < 0) return;
            String body = NovaFocusAnswerService.photoPartialText(bodyOf(raw.substring(0, end + 1)));
            if (body.length() > emitted.length() && body.startsWith(emitted)) {
                emitted = body;
                out.accept(body);
            }
        }
    }
}
