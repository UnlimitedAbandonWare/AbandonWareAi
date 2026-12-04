package com.example.lms.service.rag.graph;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.infra.exec.ContextPropagation;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatResult;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.trace.SafeRedactor;
import org.aspectj.lang.ProceedingJoinPoint;
import org.aspectj.lang.annotation.Around;
import org.aspectj.lang.annotation.Aspect;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.concurrent.Executor;
import java.util.concurrent.CancellationException;
import java.util.concurrent.RejectedExecutionException;

@Aspect
@Component
@Order(Ordered.LOWEST_PRECEDENCE - 40)
public class BrainStateChatWorkflowAspect {

    private static final Logger log = LoggerFactory.getLogger(BrainStateChatWorkflowAspect.class);
    private static final long ATTACHMENT_CAPTURE_BUDGET_MILLIS = 2_500L;

    private final BrainStateProperties properties;
    private final GraphRagChunkingService chunkingService;
    private final Executor captureExecutor;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private GeneralGraphSourceAuthority sourceAuthority;

    public BrainStateChatWorkflowAspect(BrainStateProperties properties,
                                        GraphRagChunkingService chunkingService,
                                        @Qualifier("applicationTaskExecutor") Executor captureExecutor) {
        this.properties = properties;
        this.chunkingService = chunkingService;
        this.captureExecutor = captureExecutor;
    }

    @Around("execution(* com.example.lms.service.ChatWorkflow.continueChat(com.example.lms.dto.ChatRequestDto,..))")
    public Object captureConversationTurn(ProceedingJoinPoint pjp) throws Throwable {
        Object result = pjp.proceed();
        if (result instanceof ChatResult chatResult && "cancelled".equals(chatResult.modelUsed())) {
            TraceStore.put("retrieval.kg.brainState.capture.skipped", "caller_cancelled");
        } else {
            TraceStore.put("retrieval.kg.brainState.capture.skipped", "awaiting_transcript_commit");
        }
        return result;
    }

    /** Called only after an exact-run fenced, approved assistant transcript commit. */
    public void captureFinalized(GeneralGraphScope scope, Long assistantMessageId) {
        captureFinalized(scope, null, assistantMessageId);
    }

    public void captureFinalized(GeneralGraphScope scope, Long userMessageId, Long assistantMessageId) {
        captureFinalized(scope,userMessageId,assistantMessageId,java.util.List.of());
    }

    public void captureFinalized(GeneralGraphScope scope,Long userMessageId,Long assistantMessageId,
                                 java.util.List<KgChunk.SourceRef> consentedAttachments) {
        captureFinalized(scope, userMessageId, assistantMessageId, consentedAttachments,
                Boolean.TRUE.equals(TraceStore.get("finalAnswer.memorySaveAllowed")));
    }

    /** Finalization may clear its trace before dispatch. Use the decision captured for the committed answer. */
    public void captureFinalized(GeneralGraphScope scope, Long userMessageId, Long assistantMessageId,
                                 java.util.List<KgChunk.SourceRef> consentedAttachments, boolean memoryApproved) {
        if ("caller_cancelled".equals(TraceStore.get("retrieval.kg.brainState.capture.skipped"))) return;
        if (!properties.isEnabled()
                || !properties.getIndexing().isEnabled()
                || !properties.getIndexing().isCaptureChatWorkflow()) {
            return;
        }
        var attachments = consentedAttachments == null ? java.util.List.<KgChunk.SourceRef>of()
                : java.util.List.copyOf(consentedAttachments).stream().distinct().limit(16).toList();
        if (!memoryApproved && attachments.isEmpty()) {
            TraceStore.put("retrieval.kg.brainState.capture.skipped", "memory_decision_denied_or_missing");
            return;
        }
        if (scope == null || !scope.memoryEnabled() || assistantMessageId == null || assistantMessageId <= 0) {
            TraceStore.put("retrieval.kg.brainState.capture.skipped", "source_authority_missing");
            return;
        }
        String sessionId = Long.toString(scope.sessionId());
        if (Thread.currentThread().isInterrupted()) {
            TraceStore.put("retrieval.kg.brainState.capture.skipped", "caller_cancelled");
            recordTerminal("cancelled", sessionId);
            return;
        }
        try {
            var run = ChatRunExecutionContext.current();
            var requestBudget = TimeBudgetContext.get();
            if (requestBudget == null) requestBudget = ChatRunExecutionContext.requestDeadline();
            var attachmentBudget = attachments.isEmpty() ? null : requestBudget == null
                    ? new TimeBudget(ATTACHMENT_CAPTURE_BUDGET_MILLIS) : requestBudget;
            // Unbound commits still require the caller's finalized transcript and the source authority below.
            java.util.function.BooleanSupplier captureAllowed =
                    () -> run == null || run.permitsFinalizedAttachmentCapture(assistantMessageId);
            captureExecutor.execute(ContextPropagation.wrap(
                    () -> {
                        if (memoryApproved) capture(scope, userMessageId, assistantMessageId);
                         for (var reference : attachments) {
                             String skipReason = attachmentCaptureSkipReason(attachmentBudget, captureAllowed);
                             if (skipReason != null) {
                                 recordAttachmentCapture(skipReason);
                                 break;
                            }
                            try {
                                 String id = GeneralGraphSourceAuthority.sourceAttachmentId(reference.sourceId());
                                 if (id == null || !sourceAuthority.authorizeAttachmentCollection(
                                         scope, id, reference.sourceRevision(), true)) {
                                     recordAttachmentCapture("attachment_authority_denied");
                                     continue;
                                }
                                 var report = chunkingService.ingestAttachmentSource(
                                         scope, reference, attachmentBudget, captureAllowed);
                                 recordAttachmentCapture(report == null ? "failed" : report.captureOutcome());
                            } catch (CancellationException cancelled) {
                                 recordAttachmentCapture("cancelled");
                                 break;
                            } catch (RuntimeException unavailable) {
                                 recordAttachmentCapture("failed");
                                 break;
                            }
                        }
                    }));
        } catch (RejectedExecutionException rejected) {
            recordTerminal("rejected", sessionId);
            log.debug("[AWX][brain-state][capture] rejected failureClass={} sessionHash={}",
                    safeFailureClass(rejected), BrainStateText.hash12(sessionId));
        }
    }

    private String attachmentCaptureSkipReason(TimeBudget budget, java.util.function.BooleanSupplier captureAllowed) {
        if (Thread.currentThread().isInterrupted() || budget.cancelled() || !captureAllowed.getAsBoolean())
            return "cancelled";
        if (sourceAuthority == null) return "source_authority_unavailable";
        return budget.expired() ? "budget_expired" : null;
    }

    private static void recordAttachmentCapture(String outcome) {
        TraceStore.put("attachment.graph.capture", outcome);
        TraceStore.inc("attachment.graph.capture.outcome." + outcome);
    }

    void capture(GeneralGraphScope scope, long assistantMessageId) {
        capture(scope, null, assistantMessageId);
    }

    private void capture(GeneralGraphScope scope, Long userMessageId, long assistantMessageId) {
        String sessionId = Long.toString(scope.sessionId());
        try {
            GraphRagChunkingService.IngestReport report =
                    userMessageId == null ? chunkingService.ingestFinalizedTurn(scope, assistantMessageId)
                            : chunkingService.ingestFinalizedTurn(scope, userMessageId, assistantMessageId);
            recordTerminal(report == null ? "failed" : report.captureOutcome(), sessionId);
        } catch (CancellationException cancelled) {
            recordTerminal("cancelled", sessionId);
        } catch (Exception ex) {
            String failureClass = safeFailureClass(ex);
            recordTerminal("failed", sessionId);
            TraceStore.put("retrieval.kg.brainState.capture.failed", true);
            TraceStore.put("retrieval.kg.brainState.capture.failureClass", failureClass);
            TraceStore.put("retrieval.kg.brainState.capture.fallback", "skip_chat_capture");
            log.debug("[AWX][brain-state][capture] skipped failureClass={} sessionHash={}",
                    failureClass, BrainStateText.hash12(sessionId));
        }
    }

    private static void recordTerminal(String outcome, String sessionId) {
        String safeOutcome = switch (outcome == null ? "" : outcome) {
            case "succeeded", "queued", "partial_indexed", "skipped", "disabled",
                    "failed", "cancelled", "rejected" -> outcome;
            default -> "failed";
        };
        TraceStore.put("retrieval.kg.brainState.capture.outcome", safeOutcome);
        TraceStore.inc("retrieval.kg.brainState.capture.completionCount");
        TraceStore.put("retrieval.kg.brainState.capture.sessionHash", BrainStateText.hash12(sessionId));
    }

    private static String safeFailureClass(Throwable failure) {
        String name = failure == null ? "unknown" : failure.getClass().getSimpleName();
        return SafeRedactor.traceLabelOrFallback(name, "unknown");
    }

    private static ChatRequestDto firstRequest(Object[] args) {
        if (args == null || args.length == 0 || !(args[0] instanceof ChatRequestDto request)) {
            return null;
        }
        return request;
    }
}
