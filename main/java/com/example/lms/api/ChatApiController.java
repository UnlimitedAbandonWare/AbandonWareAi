package com.example.lms.api;

import java.util.Optional;

import ai.abandonware.nova.orch.timebudget.TimeBudgetPivotPolicy;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.assist.JevDecisionAdvisor;
import com.example.lms.service.NoEvidenceChatFallback;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatResponseDto;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.service.rag.extract.RequestedSourceUrl;
import com.example.lms.dto.LearningContextMetadata;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.ConstraintRoutingResolver;
import com.example.lms.gptsearch.decision.SearchDecision;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.infra.selection.SelectionDecisionLedger;
import com.example.lms.infra.selection.SelectionEntropy;
import com.example.lms.infra.selection.SelectionEntropyException;
import com.example.lms.infra.selection.SelectionEntropyMode;
import com.example.lms.infra.selection.SelectionEntropyProjection;
import com.example.lms.infra.selection.SelectionEntropyReason;
import com.example.lms.llm.ModelCapabilities;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.orchestration.control.RagControlPresentationBoundary;
import com.example.lms.service.chat.ChatStreamEmitter;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.rag.chain.impl.ChainRunner;
import com.example.lms.service.AdaptiveTranslationService;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.AgentVisibleDebugEvidenceBuilder;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.guard.SensitiveTopicDetector;
import com.example.lms.service.trace.TraceHtmlBuilder;
import com.example.lms.service.trace.DebugCopilotService;
import com.example.lms.trace.SearchTraceConsoleLogger;
import com.example.lms.trace.FailureTagNormalizer;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.SelectionEntropyTraceSupport;
import com.example.lms.trace.StageBoundaryBreadcrumbs;
import com.example.lms.trace.TraceContext;
import com.example.lms.trace.TraceSnapshotStore;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.SettingsService;
import com.example.lms.service.AttachmentService;
import com.example.lms.service.AttachmentOwnerIdentity;
import jakarta.validation.Valid;
import jakarta.servlet.http.HttpServletRequest;
import reactor.util.context.Context;
import lombok.RequiredArgsConstructor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.userdetails.UserDetails;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.context.request.async.AsyncRequestNotUsableException;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.core.Disposable;
import java.util.concurrent.atomic.AtomicReference;
import java.util.concurrent.atomic.AtomicBoolean;
import reactor.core.scheduler.Schedulers;
import java.time.LocalDateTime;
import java.util.*;
import java.util.function.Consumer;
import com.fasterxml.jackson.databind.ObjectMapper;

import dev.langchain4j.rag.content.Content;

import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.web.OwnerKeyResolver;
import com.example.lms.planning.artplate.MoEGate;
import com.example.lms.planning.artplate.ArtPlate;
import com.example.lms.planning.ComplexityScore;
import com.example.lms.planning.StrategyTelemetry;
import com.example.lms.orchestration.WorkflowOrchestrator;
import com.example.lms.plan.PlanHintApplier;
import com.example.lms.plan.PlanHints;
import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.rag.model.QueryDomain;
// [HARDENING]

@RestController
@RequestMapping("/api/chat")
@RequiredArgsConstructor
public class ChatApiController {
    private static final Logger log = LoggerFactory.getLogger(ChatApiController.class);
    // ===== constants =====
    private static final String FALLBACK_MODEL = ModelCapabilities.DEFAULT_LOCAL_CHAT_MODEL;
    private static final String KEY_DEFAULT_MODEL = SettingsService.KEY_OPENAI_MODEL;
    private static final String DEFAULT_MODEL_WAIT_STATUS_CODE = "waiting_for_default_model";
    private static final String SESSION_EXPIRED_MESSAGE = "세션이 만료되었습니다.";
    private static final String ATTACHMENT_LOAD_FAILURE_FORMAT = "첨부 %d개 중 %d개 로드 실패";
    private static final long CHAT_RUN_CLIENT_ACK_TIMEOUT_MILLIS = 3_000L;
    private static final String DEFAULT_MODEL_WAIT_STATUS_MESSAGE =
            "기본 모델 응답을 기다리는 중입니다. 시간이 걸릴 수 있어요. 답변이 도착하면 이어서 전송합니다.";
    static final String EMPTY_OFFICIAL_EVIDENCE_FALLBACK =
            "evidence_needed: official/changelog evidence is missing from the current runtime answer path.";
    private static final String EMPTY_GENERAL_ANSWER_FALLBACK =
            "기본 모델 응답이 지금 안정적으로 생성되지 않아 로컬 안전 응답으로 먼저 안내드립니다. 질문은 접수했습니다. 현재 사용할 근거가 없어 확정 답변은 제한됩니다. 원하는 출력 형식이나 추가 근거를 알려주시면 이어서 도와드리겠습니다.";
    private static final java.util.regex.Pattern SEARCH_PROBE_PREFIX = java.util.regex.Pattern.compile(
            "^\\s*(LIGHT|DEEP)\\s+검색\\s+점검\\s*:\\s*",
            java.util.regex.Pattern.CASE_INSENSITIVE | java.util.regex.Pattern.UNICODE_CASE);
    private static final java.util.regex.Pattern SEARCH_PROBE_OUTPUT_INSTRUCTION = java.util.regex.Pattern.compile(
            "\\s*(?:을|를)\\s+(?:한|두)\\s*(?:문장|줄)으로.*$",
            java.util.regex.Pattern.CASE_INSENSITIVE | java.util.regex.Pattern.UNICODE_CASE);
    private static final java.util.regex.Pattern PYTHON_RELEASE_SOURCE = java.util.regex.Pattern.compile(
            "(?i)\\bpython\\s+(?:official\\s+release\\s+page|공식\\s*(?:릴리스|출시)\\s*페이지)");
    private static final java.util.regex.Pattern PYTHON_PEP_REFERENCE = java.util.regex.Pattern.compile(
            "(?i)\\bpep[\\s-]+([0-9]{1,4})(?![0-9])");
    private static final java.util.regex.Pattern JAVA_RELEASE_TOPIC = java.util.regex.Pattern.compile(
            "(?<![a-z0-9])(?:java|jdk)(?![a-z0-9])|자바(?!스크립트)");
    private static final java.util.regex.Pattern MEMO_BLOCK_LABEL = java.util.regex.Pattern.compile(
            "(?i)(?:^|[.!?\\n]\\s*)(?:메모|노트|notes?|memo)\\s*[:：]");
    private static final java.util.regex.Pattern MEMO_ONLY_INSTRUCTION = java.util.regex.Pattern.compile(
            "(?i)(?:메모|노트)\\s*만(?:으로|을|\\s*(?:사용|참고|근거|바탕|토대))"
                    + "|\\b(?:use|using|based\\s+on)\\s+only\\s+(?:(?:the|these)\\s+)?"
                    + "(?:(?:provided|given|following)\\s+)?(?:notes|memo)\\b");


    private static final java.util.regex.Pattern EXPLICIT_EVIDENCE_DOMAIN = java.util.regex.Pattern.compile(
            "(?<![a-z0-9-])((?:[a-z0-9][a-z0-9-]*\\.)+(?:com|org|net|io|ai|dev|co|kr|edu|gov))(?![a-z0-9-]|\\.[a-z0-9-])",
            java.util.regex.Pattern.CASE_INSENSITIVE);
    private static final String MODEL_META_PREFIX = "?MODEL?";
    // 브라우저에서 읽을 수 있도록 응답 헤더 이름을 노출한다.
    private static final String EXPOSE_HEADERS = "X-Model-Used,X-RAG-Used,X-User,X-Session-Owner,X-Session-Id,X-Request-Id,X-Trace-Snapshot-Id";

    @ExceptionHandler(PublicRequestBudgetGuard.Rejection.class)
    public ResponseEntity<Map<String, Object>> publicRequestBudgetRejected(
            PublicRequestBudgetGuard.Rejection rejection) {
        return ResponseEntity.status(rejection.status())
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of(
                        "status", rejection.status().value(),
                        "reasonCode", rejection.reasonCode()));
    }

    @ExceptionHandler(PublicChatAdmissionGuard.Rejection.class)
    public ResponseEntity<Map<String, Object>> publicChatAdmissionRejected(
            PublicChatAdmissionGuard.Rejection rejection) {
        return ResponseEntity.status(rejection.status())
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of(
                        "status", rejection.status().value(),
                        "reasonCode", rejection.reasonCode()));
    }

    @ExceptionHandler(ChatHistoryService.SessionQuotaExceededException.class)
    public ResponseEntity<Map<String, Object>> sessionQuotaExceeded(
            ChatHistoryService.SessionQuotaExceededException ignored) {
        return ResponseEntity.badRequest()
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of(
                        "status", HttpStatus.BAD_REQUEST.value(),
                        "reasonCode", "session_quota_exceeded"));
    }

    @ExceptionHandler(com.example.lms.llm.ModelSelectionException.class)
    public ResponseEntity<Map<String, Object>> modelSelectionUnavailable(
            com.example.lms.llm.ModelSelectionException failure) {
        log.warn("[AWX][chat] model-selection-unavailable reasonCode={} requestId={} appFrame={}",
                failure.code(), SafeRedactor.traceLabelOrFallback(MDC.get("x-request-id"), "not_observed"),
                streamFailureAppFrame(failure));
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("status", HttpStatus.SERVICE_UNAVAILABLE.value(),
                        "reasonCode", failure.code(),
                        "message", failure.userMessage()));
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    public ResponseEntity<Map<String, Object>> publicRequestBodyInvalid(
            HttpMessageNotReadableException ignored) {
        return ResponseEntity.badRequest()
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of(
                        "status", HttpStatus.BAD_REQUEST.value(),
                        "reasonCode", "chat_body_invalid"));
    }

    static boolean hasAttachments(ChatRequestDto request) {
        return request != null
                && request.getAttachmentIds() != null
                && !request.getAttachmentIds().isEmpty();
    }

    boolean shouldRequireChatOAuth(ChatRequestDto rawReq, ChatRequestDto effectiveDto, boolean defaultAdmitted) {
        String effectiveModel = effectiveDto == null ? null : effectiveDto.getModel();
        String rawModel = rawReq == null ? null : rawReq.getModel();
        if (ChatGptOAuthRegistration.isRoute(effectiveModel) || ChatGptOAuthRegistration.isRoute(rawModel)) {
            return true;
        }
        String trimmedRaw = rawModel == null ? "" : rawModel.trim();
        if (!trimmedRaw.isEmpty()) {
            if (trimmedRaw.matches("(?i)^gpt-[0-9]+(?:\\.[0-9]+)*-(?:sol|luna)$")) {
                return true;
            }
            if (!"auto".equalsIgnoreCase(trimmedRaw) && !"llmrouter.auto".equalsIgnoreCase(trimmedRaw)) {
                return false;
            }
        }
        if (searchEnvironment != null
                && Boolean.parseBoolean(searchEnvironment.getProperty("runtime.verification.enabled", "false"))) {
            return false;
        }
        return defaultAdmitted;
    }

    static void markCheapSearchMode(GuardContext context, SearchMode searchMode, String phase) {
        boolean forceLight = searchMode == SearchMode.FORCE_LIGHT;
        if (context != null) {
            context.setCheapSearchMode(forceLight);
        }
        if (forceLight) {
            TraceStore.put("search.mode.lightAuxBypass", true);
            TraceStore.put("search.mode.lightAuxBypass.reason", "force_light");
            TraceStore.putInternal("search.mode.lightAuxBypass.phase",
                    SafeRedactor.traceLabelOrFallback(phase, "unknown"));
        } else {
            TraceStore.put("search.mode.lightAuxBypass", null);
            TraceStore.put("search.mode.lightAuxBypass.reason", null);
            TraceStore.putInternal("search.mode.lightAuxBypass.phase", null);
        }
    }

    static boolean shouldUseWebForSearchMode(
            String query,
            SearchMode searchMode,
            boolean finalUseWeb,
            boolean finalUseRag,
            SearchDecisionService decisions,
            Integer topK) {
        return shouldUseWebForSearchMode(query, searchMode, finalUseWeb, finalUseRag, decisions, topK, null);
    }

    static boolean shouldUseWebForSearchMode(
            String query,
            SearchMode searchMode,
            boolean finalUseWeb,
            boolean finalUseRag,
            SearchDecisionService decisions,
            Integer topK,
            JevDecisionAdvisor jevAdvisor) {
        if (!finalUseWeb) {
            return false;
        }
        SearchMode mode = searchMode == null ? SearchMode.AUTO : searchMode;
        return switch (mode) {
            case OFF -> false;
            case FORCE_LIGHT, FORCE_DEEP -> true;
            case AUTO -> {
                if (memoOnlyInstruction(query)) {
                    TraceStore.put("chat.search.autoDecision.memoOnly", true);
                    yield false;
                }
                var requestBudget = com.example.lms.service.rag.SelfAskSearchBudget.current();
                if (requestBudget != null
                        && requestBudget.requested() == com.example.lms.domain.enums.ExecutionMode.SELF_ASK) {
                    TraceStore.put("chat.search.autoDecision.executionMode", "user-self-ask");
                    yield true;
                }
                if (com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(query) != null) {
                    TraceStore.put("chat.search.autoDecision.scopedEntity", true);
                    yield true;
                }
                if (looksLikeDomainEvidenceSearchIntent(query)) {
                    TraceStore.put("chat.search.autoDecision.domainEvidenceProbe", true);
                    yield true;
                }
                SearchDecisionService service = decisions == null ? new SearchDecisionService() : decisions;
                try {
                    SearchDecision decision = service.decide(query, SearchMode.AUTO, null, topK);
                    if (decision == null || decision.route() != DynamicRagRoute.DIRECT_ANSWER || decision.shouldSearch()) {
                        traceJevMainAdvice(jevAdvisor, query, decision);
                    }
                    yield decision != null && decision.shouldSearch();
                } catch (RuntimeException ex) {
                    TraceStore.put("chat.search.autoDecision.failed", true);
                    TraceStore.put("chat.search.autoDecision.failureType",
                            SafeRedactor.traceLabelOrFallback(ex.getClass().getSimpleName(), "unknown"));
                    yield false;
                }
            }
        };
    }

    private static final String OFFICIAL_FACET =
            "(?:문서|문헌|자료|출처|사양|규격|호환성|기록|발표|일정|이력|보고서|활동|음반|작품|간행물|통계)";
    private static final java.util.regex.Pattern OFFICIAL_FACET_ELABORATION = java.util.regex.Pattern.compile(
            "공식\\s+" + OFFICIAL_FACET + "(?:(?:이나|나|과|와|\\s+(?:및|또는))\\s+"
                    + OFFICIAL_FACET + ")?(?:을|를)\\s*(?:조금|좀)?\\s*더\\s*"
                    + "(?:(?:자세히|상세히|구체적으로)\\s*)?"
                    + "(?:설명해|알려|말해)(?:\\s*(?:줘|주세요))?[.!?。！？]*");

    private static final java.util.regex.Pattern ANCHORED_RELATION_FOLLOW_UP = java.util.regex.Pattern.compile(
            "(?iu)(?:(?:인물|등장인물|캐릭터|조직|개념|요소|구성요소|모듈)(?:들)?\\s*"
                    + "(?:간(?:의)?|사이의)\\s*(?:관계|연결|상호작용|의존성)(?:을|를)\\s*"
                    + "(?:더\\s+)?(?:설명|분석|정리)해\\s*(?:줘|주세요)"
                    + "|(?:explain|analy[sz]e|describe)\\s+(?:the\\s+)?(?:relationships?|interactions?|dependencies)"
                    + "\\s+(?:between|among)\\s+(?:these|those)\\s+"
                    + "(?:people|characters|organizations|concepts|components|modules))[.!?？！]*");
    private static final java.util.regex.Pattern BARE_COMPARISON_FOLLOW_UP = java.util.regex.Pattern.compile(
            "(?:다른|기존)\\s+(?:캐릭터|인물|제품|모델|구현|방식|방법)(?:와|과)(?:의)?\\s+"
                    + "(?:차이(?:점)?를\\s*)?비교해\\s*(?:줘|주세요)[.!?？！]*");

    private static boolean isAnchoredRelationFollowUp(String query) {
        return query != null && ANCHORED_RELATION_FOLLOW_UP.matcher(query.strip()).matches();
    }

    private static final java.util.regex.Pattern RESEARCH_FOLLOW_UP_ACTION = java.util.regex.Pattern.compile(
            "(?iu)(?:찾아\\s*(?:봐|보(?:고|세요)|줘|주세요|야)|검색\\s*(?:해|하)|"
                    + "(?:집계|분류)\\s*해|나눠\\s*(?:서|줘|주세요)|\\b(?:count|tally|classify|look up)\\b)");
    private static final java.util.regex.Pattern RESEARCH_REFERENCE = java.util.regex.Pattern.compile(
            "(?iu)^(?:그걸|그거[를]?|그것[을]?|그\\s*자료[를]?|(?:앞서|아까|방금)\\s+(?:본|찾은|말한)|"
                    + "those\\b|them\\b|(?:다시\\s*)?(?:집계|분류)\\s*해|(?:다시\\s*)?찾아\\s*(?:봐|줘|주세요)|"
                    + "(?:count|tally|classify)\\s*(?:them|those|it)?[.!?\\s]*$)");
    private static final java.util.regex.Pattern RESEARCH_BREAKDOWN = java.util.regex.Pattern.compile(
            "(?iu)^(?:(?:각|두|세)\\s*(?:유형|그룹|항목)(?:으)?로|(?:유형|항목|조건)별로"
                    + "|(?:핵심\\s*업무|주요\\s*업무|필수\\s*요건|우대\\s*사항)"
                    + "(?:와|과| 및)\\s*(?:핵심\\s*업무|주요\\s*업무|필수\\s*요건|우대\\s*사항)(?:으)?로)"
                    + "\\s+(?:나눠|분류|집계)");
    private static final java.util.regex.Pattern RESEARCH_SUBSET_COUNT = java.util.regex.Pattern.compile(
            "^(?:그\\s*중(?:에서)?|(?:앞서|아까|방금)\\s+(?:확인한|찾은))\\s+"
                    + ".*?몇\\s*(?:개|건)\\s*(?:야|인가(?:요)?|입니까|예요|인지)?[.!?。！？]*$");
    private static final java.util.regex.Pattern PRIOR_SOURCE_SCOPE = java.util.regex.Pattern.compile(
            "(?iu)^([\\p{L}\\p{N}.\\-]{2,40}?)(?:에서|에)[,\\s]+(.+)$");
    private static final Map<String, String> RESEARCH_SOURCE_HOSTS = Map.of(
            "잡코리아", "jobkorea.co.kr", "사람인", "saramin.co.kr");
    private static final java.util.regex.Pattern RESEARCH_SOURCE_COMPARISON = java.util.regex.Pattern.compile(
            "^(" + String.join("|", RESEARCH_SOURCE_HOSTS.keySet())
                    + ")(?:은|는)\\s+(?:어때(?:요)?|어떤가(?:요)?)[.!?。！？]*$");
    private static final java.util.regex.Pattern ADDITIONAL_SOURCE = java.util.regex.Pattern.compile(
            "(?iu)^([\\p{L}\\p{N}.\\-]{2,40}?)도\\s+(?:찾아\\s*(?:봐|줘|주세요)|검색\\s*해(?:\\s*줘|\\s*주세요)?)[.!?\\s]*$");
    private static final java.util.regex.Pattern RESEARCH_SOURCE_CHANGE = java.util.regex.Pattern.compile(
            "(?iu)^(?:(?:그걸|그거[를]?|그것[을]?)\\s+)?([\\p{L}\\p{N}.\\-]{2,40}?)에서\\s+"
                    + "(?:찾아\\s*(?:봐|줘|주세요)|검색\\s*해(?:\\s*줘|\\s*주세요)?)[.!?\\s]*$");
    private static final java.util.regex.Pattern RESEARCH_ACTION_ONLY = java.util.regex.Pattern.compile(
            "(?iu)^(?:(?:그걸|그거[를]?|그것[을]?)\\s+)?(?:(?:네가|직접|다시)\\s+)*"
                    + "(?:(?:찾아\\s*(?:봐|줘|주세요|야\\s*하(?:잖아|지))|(?:집계|분류)\\s*해(?:\\s*줘|\\s*주세요)?)"
                    + "|(?:count|tally|classify)(?:\\s+(?:them|those|it))?)[.!?\\s]*$");
    private static final java.util.regex.Pattern RESEARCH_TERM = java.util.regex.Pattern.compile(
            "(?iu)[a-z][a-z0-9+#.-]{1,31}|[가-힣]{2,}");
    private static final java.util.Set<String> GENERIC_RESEARCH_TERMS = java.util.Set.of(
            "현재", "최신", "확인", "검색", "공고", "관련", "정보", "자료", "건수", "나눠", "업무", "조건",
            "the", "and", "for", "latest", "current", "about", "search", "find", "count");

    static boolean shouldUseWebForTurn(String query, String topicAnchor, SearchMode mode,
            boolean webAllowed, boolean normallySearch) {
        if (!webAllowed || mode == SearchMode.OFF || ConstraintRoutingResolver.hasExplicitWebSearchProhibition(query)) {
            return false;
        }
        if (FollowUpTopicCarryoverHelper.isSessionAliasDeclaration(query)) return false;
        if (FollowUpTopicCarryoverHelper.isSessionAliasReference(query)
                && (topicAnchor == null || topicAnchor.isBlank())) return false;
        if (normallySearch) return true;
        if (isResearchFollowUp(query) && isResearchSeed(topicAnchor) && researchRefersTo(query, topicAnchor)) {
            TraceStore.put("chat.search.autoDecision.reason", "owned_research_follow_up");
            return true;
        }
        if (topicAnchor != null && !topicAnchor.isBlank()
                && mayRecoverFollowUpSearch(query, mode, webAllowed, true)) {
            TraceStore.put("chat.search.autoDecision.reason", FollowUpTopicCarryoverHelper.isPureElaboration(query)
                    ? "followup_prior_evidence_unavailable" : "followup_supplemental_source_search");
            return true;
        }
        return false;
    }

    // Only a subjectless request can inherit the previous user's explanatory question.
    private static final java.util.regex.Pattern EVIDENCE_ONLY_FOLLOW_UP = java.util.regex.Pattern.compile(
            "^(?:(?:그거|그걸|그 내용)(?:을|를)?\\s*)?(?:공식|1차|일차)\\s*(?:자료|문서|원문|출처|근거)"
                    + "(?:로|에서|를|도)?\\s*(?:확인해|검증해|찾아|보여|알려)\\s*(?:줘|주세요)[.!?]*$");

    private static boolean isResearchFollowUp(String query) {
        return query != null && query.length() <= 240
                && (EVIDENCE_ONLY_FOLLOW_UP.matcher(query.strip()).matches()
                        || RESEARCH_FOLLOW_UP_ACTION.matcher(query).find()
                        || RESEARCH_SUBSET_COUNT.matcher(query.strip()).matches()
                        || RESEARCH_SOURCE_COMPARISON.matcher(query.strip()).matches())
                && !FollowUpTopicCarryoverHelper.startsNewTopic(query)
                && !ConstraintRoutingResolver.hasExplicitWebSearchProhibition(query);
    }

    private static boolean isResearchSeed(String query) {
        return query != null && query.length() <= 240
                && !ConstraintRoutingResolver.hasExplicitWebSearchProhibition(query)
                && SearchDecisionService.hasExplicitEvidenceSearchIntent(query);
    }

    private static boolean researchRefersTo(String query, String seed) {
        String current = query.strip();
        var scope = PRIOR_SOURCE_SCOPE.matcher(seed.strip());
        if (RESEARCH_SOURCE_COMPARISON.matcher(current).matches()) {
            return scope.matches() && RESEARCH_SOURCE_HOSTS.containsKey(scope.group(1));
        }
        if (RESEARCH_REFERENCE.matcher(current).find() || RESEARCH_BREAKDOWN.matcher(current).find()
                || RESEARCH_SUBSET_COUNT.matcher(current).matches()
                || ((ADDITIONAL_SOURCE.matcher(current).matches() || RESEARCH_SOURCE_CHANGE.matcher(current).matches())
                    && scope.matches())) {
            return true;
        }
        var seedTerms = RESEARCH_TERM.matcher(seed.toLowerCase(java.util.Locale.ROOT)).results()
                .map(java.util.regex.MatchResult::group)
                .filter(term -> !GENERIC_RESEARCH_TERMS.contains(term)
                        && !FollowUpTopicCarryoverHelper.isNonTopicToken(term))
                .collect(java.util.stream.Collectors.toSet());
        return RESEARCH_TERM.matcher(query.toLowerCase(java.util.Locale.ROOT)).results()
                .map(java.util.regex.MatchResult::group).anyMatch(seedTerms::contains);
    }

    static String continuedWebQuery(List<ChatHistoryService.RecentHistoryTurn> history, String query) {
        if ((!isResearchFollowUp(query) && !FollowUpTopicCarryoverHelper.isOrdinalReference(query))
                || history == null || history.isEmpty() || RequestedSourceUrl.fromQuery(query) != null
                || com.example.lms.search.SearchQueryConstraints.hasConstraints(query)) return null;
        String current = query.strip();
        if (FollowUpTopicCarryoverHelper.isOrdinalReference(current)) {
            String subject = resolvePrefetchAnchorSubject(history, current, null, false);
            return subject == null ? null : anchoredPrefetchQuery(current, subject);
        }
        var explicit = PRIOR_SOURCE_SCOPE.matcher(current);
        if (explicit.matches() && !PREFETCH_SCOPE_REFERENT_PATTERN.matcher(explicit.group(1)).matches()
                && isResearchSeed(current) && !RESEARCH_SOURCE_CHANGE.matcher(current).matches()) {
            return RESEARCH_SOURCE_HOSTS.containsKey(explicit.group(1)) ? constrainResearchSource(current) : null;
        }
        var followUps = new java.util.ArrayList<String>();
        followUps.add(query);
        for (int i = history.size() - 1; i >= 0; i--) {
            var turn = history.get(i);
            if (turn == null || !"user".equalsIgnoreCase(turn.role())) continue;
            String prior = turn.content();
            if (prior == null || prior.isBlank() || prior.strip().equals(query.strip())) continue;
            if (FollowUpTopicCarryoverHelper.startsNewTopic(prior)) return null;
            if (EVIDENCE_ONLY_FOLLOW_UP.matcher(current).matches()) {
                if (prior.length() > 180 || RequestedSourceUrl.fromQuery(prior) != null
                        || SensitiveTopicDetector.isSensitiveText(prior)
                        || com.example.lms.service.guard.PIISanitizer.containsPrivateData(prior)
                        || !SearchDecisionService.isStableExplanationSeed(prior)) return null;
                return prior.strip().split("(?<=[?？])\\s+", 2)[0] + " " + current;
            }
            if (isResearchSeed(prior)) {
                return followUps.stream().allMatch(message -> researchRefersTo(message, prior))
                        ? continuedResearchScope(prior.strip(), followUps) : null;
            }
            if (!isResearchFollowUp(prior)) return null;
            followUps.add(prior);
        }
        return null;
    }

    private static String continuedResearchScope(String seed, List<String> followUps) {
        String current = followUps.get(0).strip();
        var scope = PRIOR_SOURCE_SCOPE.matcher(seed);
        if (scope.matches()) {
            for (String followUp : followUps) {
                var other = ADDITIONAL_SOURCE.matcher(followUp.strip());
                if (!other.matches()) other = RESEARCH_SOURCE_CHANGE.matcher(followUp.strip());
                if (!other.matches() && RESEARCH_SOURCE_HOSTS.containsKey(scope.group(1))) {
                    other = RESEARCH_SOURCE_COMPARISON.matcher(followUp.strip());
                }
                if (other.matches()) {
                    seed = other.group(1) + "에서 " + scope.group(2);
                    break;
                }
            }
        }
        seed = constrainResearchSource(seed);
        return RESEARCH_ACTION_ONLY.matcher(current).matches() || ADDITIONAL_SOURCE.matcher(current).matches()
                || RESEARCH_SOURCE_CHANGE.matcher(current).matches() || RESEARCH_SOURCE_COMPARISON.matcher(current).matches()
                ? seed : seed + " " + current;
    }

    private static String constrainResearchSource(String query) {
        var scope = PRIOR_SOURCE_SCOPE.matcher(query);
        if (!scope.matches() || com.example.lms.search.SearchQueryConstraints.hasConstraints(query)) return query;
        String host = RESEARCH_SOURCE_HOSTS.get(scope.group(1));
        return host == null ? query : query + " site:" + host;
    }

    static boolean mayRecoverFollowUpSearch(String query, SearchMode mode, boolean webAllowed,
            boolean allowOfficialFacet) {
        return webAllowed && (mode == null || mode == SearchMode.AUTO)
                && (FollowUpTopicCarryoverHelper.isPureElaboration(query)
                        || (allowOfficialFacet && query != null
                                && (OFFICIAL_FACET_ELABORATION.matcher(query.strip()).matches()
                                        || isAnchoredRelationFollowUp(query)
                                        || com.example.lms.nlp.QueryIntentSignals.analyze(query).hasPriorEntityAttributeCue())));
    }

    private static boolean memoOnlyInstruction(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        var label = MEMO_BLOCK_LABEL.matcher(query);
        String instructions = label.find() ? query.substring(0, label.start()) : query;
        return MEMO_ONLY_INSTRUCTION.matcher(instructions).find();
    }

    /**
     * Shadow-only Jev advice for the main /chat AUTO branch: writes trace keys
     * and never steers the search decision (fail-open on any gap).
     */
    private static void traceJevMainAdvice(JevDecisionAdvisor jevAdvisor, String query, SearchDecision decision) {
        if (jevAdvisor == null || decision == null) {
            return;
        }
        try {
            String baseline = "search=" + (decision.shouldSearch() ? "WEB" : "NONE")
                    + " depth=" + String.valueOf(decision.depth());
            JevDecisionAdvisor.Advice advice = jevAdvisor.advise("main", query, baseline);
            if (advice == null) {
                return;
            }
            Boolean agree = null;
            if (advice.usable() && advice.verdict() != JevDecisionAdvisor.Verdict.CLARIFY) {
                boolean jevWantsWeb = advice.verdict() == JevDecisionAdvisor.Verdict.WEB
                        || advice.verdict() == JevDecisionAdvisor.Verdict.HYBRID;
                agree = jevWantsWeb == decision.shouldSearch();
            }
            TraceStore.put("chat.jev.main.verdict", advice.decision());
            TraceStore.put("chat.jev.main.agree", agree);
        } catch (RuntimeException ex) {
            TraceStore.put("chat.jev.main.adviseFailed", true);
            TraceStore.put("chat.jev.main.adviseFailureType",
                    SafeRedactor.traceLabelOrFallback(ex.getClass().getSimpleName(), "unknown"));
        }
    }

    static String emptyFinalTextFallback(String query) {
        String raw = query == null ? "" : query;
        String q = raw.toLowerCase(java.util.Locale.ROOT);
        if (strictNamedOfficialEvidenceProbe(raw) || q.contains("evidence_needed")) {
            TraceStore.put("chatApi.emptyFinalText.evidenceNeeded", true);
            TraceStore.put("chatApi.emptyFinalText.reason", "official_evidence_missing");
            return EMPTY_OFFICIAL_EVIDENCE_FALLBACK;
        }
        return EMPTY_GENERAL_ANSWER_FALLBACK;
    }

    static boolean isEmptyFinalTextFallback(String text) {
        if (text == null) {
            return false;
        }
        String normalized = text.trim();
        return EMPTY_GENERAL_ANSWER_FALLBACK.equals(normalized)
                || EMPTY_OFFICIAL_EVIDENCE_FALLBACK.equals(normalized);
    }

    private static boolean looksLikeDomainEvidenceSearchIntent(String query) {
        String q = query == null ? "" : query.toLowerCase(java.util.Locale.ROOT);
        boolean hasExplicitUrlOrSite = q.contains("site:")
                || q.contains("http://")
                || q.contains("https://");
        if (q.isBlank() || (!hasExplicitUrlOrSite && SearchDecisionService.isSelfContainedPublicTask(query))) {
            return false;
        }
        if (isOfficialPricingQuery(q)) {
            return true;
        }
        boolean evidenceScoped = q.contains("evidence")
                || q.contains("citation")
                || q.contains("source")
                || q.contains("\uADFC\uAC70")
                || q.contains("\uCD9C\uCC98")
                || q.contains("\uC99D\uAC70");
        if (!evidenceScoped) {
            return false;
        }
        return q.contains("site:")
                || q.contains("http://")
                || q.contains("https://")
                || hasExplicitEvidenceDomain(q)
                || q.contains("official doc")
                || q.contains("official source")
                || q.contains("official/external")
                || q.contains("official evidence")
                || q.contains("\uACF5\uC2DD \uBB38\uC11C")
                || namesPythonReleaseAndPep(q)
                || looksLikeNamedOfficialSourceDomainProbe(q)
                || looksLikeNamedOfficialFreshnessProbe(q);
    }

    static String domainEvidenceSearchQuery(String query) {
        String raw = query == null ? "" : query;
        var javaSource = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(raw);
        if (javaSource != null && !raw.toLowerCase(java.util.Locale.ROOT).contains("site:")) {
            TraceStore.put("chat.search.providerQuery.siteFilter", true);
            String searchable = raw;
            if (com.example.lms.util.QueryTypeHeuristics.compactRecordConstructorQuestion(raw)) {
                String lower = raw.toLowerCase(java.util.Locale.ROOT);
                if ("openjdk.org".equals(javaSource.host()) && "/jeps/395".equals(javaSource.path())
                        && (lower.contains("validat") || lower.contains("normaliz") || lower.contains("normalis")
                                || lower.contains("검증") || lower.contains("정규화"))) {
                    // Target the publisher's paragraph covering both parameter handling and automatic assignment.
                    return siteFilterQuery(List.of(javaSource.searchScope()),
                            "OpenJDK JEP 395 compact constructor \"validating and normalizing parameters\"");
                }
                searchable = "Java records compact constructor component fields ";
                searchable += "openjdk.org".equals(javaSource.host())
                        ? "OpenJDK JEP " + javaSource.path().substring("/jeps/".length())
                                + " validation normalization implicitly initialized end of constructor body"
                        : "Java SE " + javaSource.path().replaceFirst("^/javase/specs/jls/se([0-9]{1,3})/.*$", "$1")
                                + " language specification assignment to a component field compile-time error";
            }
            return siteFilterQuery(List.of(javaSource.searchScope()), searchable);
        }
        String q = raw.toLowerCase(java.util.Locale.ROOT);
        if (q.contains("site:")) {
            return raw;
        }
        // Use the original search slot for explicit technical citation requests. Keep the
        // user's constraints and source selectors, and leave proof of authority to evidence admission.
        if (!hasExplicitEvidenceDomain(q) && !q.contains("http://") && !q.contains("https://")
                && namedOfficialEvidenceDomains(raw).isEmpty()
                && (q.contains("공식 문서") || q.contains("공식 출처")
                        || q.contains("official doc") || q.contains("official source"))) {
            if (q.contains("postgresql") && q.contains("mvcc")) {
                return raw + " PostgreSQL MVCC concurrency control official documentation";
            }
            if (JAVA_RELEASE_TOPIC.matcher(q).find()
                    && (q.contains("최신") || q.contains("latest"))
                    && (q.contains("릴리스") || q.contains("출시") || q.contains("release"))) {
                return raw + " Java JDK general availability feature release official notes";
            }
        }
        if (!looksLikeDomainEvidenceSearchIntent(raw)) {
            return raw;
        }
        List<String> explicitDomains = explicitEvidenceDomains(q);
        if (explicitDomains.isEmpty()) {
            List<String> namedDomains = namedOfficialEvidenceDomains(raw);
            if (namedDomains.isEmpty()) {
                return raw;
            }
            TraceStore.put("chat.search.providerQuery.siteFilter", true);
            TraceStore.put("chat.search.providerQuery.namedOfficialDomains", namedDomains.size());
            return siteFilterQuery(namedDomains, raw);
        }
        List<String> preferredDomains = new ArrayList<>();
        for (String domain : explicitDomains) {
            addDomain(preferredDomains, preferredEvidenceSearchDomain(domain, raw));
        }
        TraceStore.put("chat.search.providerQuery.siteFilter", true);
        return siteFilterQuery(preferredDomains, raw);
    }

    static String providerSearchQuery(String query) {
        String raw = query == null ? "" : query;
        TraceStore.put("chat.search.providerQuery.identityLookup", null);
        TraceStore.putInternal("web.publicLight.identityAnchor", null);
        String weather = com.example.lms.gptsearch.decision.ConstraintRoutingResolver.mixedWeatherRetrievalQuery(raw);
        if (weather != null) return weather;
        String lookup = ChatWorkflow.independentLookupClause(raw);
        if (lookup != null) return lookup;
        java.util.regex.Matcher prefix = SEARCH_PROBE_PREFIX.matcher(raw);
        if (!prefix.find()) {
            var correction = com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(raw);
            if (correction != null) return correction.searchTerms();
            var entity = com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(raw);
            if (entity != null) {
                String officialHost = scopedEntityOfficialHost(entity);
                return officialHost == null
                        ? entity.searchTerms()
                        : siteFilterQuery(List.of(officialHost), entity.searchTerms());
            }
            var recommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(raw);
            if (recommendation != null) {
                return recommendation.searchTerms();
            }
            String name = com.example.lms.util.QueryTypeHeuristics.unqualifiedDefinitionName(raw);
            if (name != null && com.example.lms.util.QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(raw)) {
                // Preserve the original question for the answer and use a single locale-aware lookup.
                TraceStore.put("chat.search.providerQuery.identityLookup", true);
                TraceStore.putInternal("web.publicLight.identityAnchor", name);
                return name + " 소개";
            }
            return domainEvidenceSearchQuery(raw);
        }
        String probeBody = prefix.replaceFirst("").trim();
        String factualQuery = SEARCH_PROBE_OUTPUT_INSTRUCTION.matcher(probeBody).replaceFirst("").trim();
        if (factualQuery.isBlank()) {
            factualQuery = probeBody;
        }
        TraceStore.put("chat.search.providerQuery.probeInstructionRemoved", true);
        TraceStore.put("chat.search.providerQuery.probeMode", prefix.group(1).toUpperCase(java.util.Locale.ROOT));
        TraceStore.put("chat.search.providerQuery.probeQueryHash", SafeRedactor.hashValue(factualQuery));
        TraceStore.put("chat.search.providerQuery.probeQueryLength", factualQuery.length());
        return domainEvidenceSearchQuery(factualQuery);
    }

    static String prefetchProviderSearchQuery(String original, String anchored) {
        TraceStore.put("chat.search.providerQuery.identityLookup", null);
        TraceStore.putInternal("web.publicLight.identityAnchor", null);
        String releaseQuery = Objects.equals(original, anchored) ? ChatWorkflow.currentReleaseSearchQuery(original) : null;
        String transformed = releaseQuery == null ? providerSearchQuery(anchored) : releaseQuery;
        TraceStore.put("chat.search.originalQueryHash", SafeRedactor.hashValue(original));
        TraceStore.put("chat.search.originalQueryLen", original == null ? 0 : original.length());
        TraceStore.put("chat.search.transformedQueryHash", SafeRedactor.hashValue(transformed));
        TraceStore.put("chat.search.transformedQueryLen", transformed.length());
        boolean identityLookup = Boolean.TRUE.equals(TraceStore.get("chat.search.providerQuery.identityLookup"));
        TraceStore.put("chat.search.transformReason", releaseQuery != null ? "current_release_lookup"
                : identityLookup ? "entity_identity_lookup"
                : Objects.equals(original, transformed) ? "unchanged" : "query_rewrite");
        return transformed;
    }

    static boolean prefersAutomaticIdentityPlan(ChatRequestDto request, AnswerMode answerMode,
            boolean hasAttachments, String explicitPlan, String explicitGuard) {
        String query = request.getMessage();
        SearchMode searchMode = request.getSearchMode();
        return answerMode == AnswerMode.ALL_ROUNDER && !hasAttachments
                && !org.springframework.util.StringUtils.hasText(request.getImageBase64())
                && (request.getImages() == null || request.getImages().isEmpty())
                && (explicitPlan == null || explicitPlan.isBlank())
                && (explicitGuard == null || explicitGuard.isBlank())
                && request.isUseWebSearch()
                && (searchMode == SearchMode.AUTO || searchMode == SearchMode.FORCE_LIGHT)
                && (request.getExecutionMode() == null
                        || request.getExecutionMode() == com.example.lms.domain.enums.ExecutionMode.AUTO)
                && !request.isUseVerification() && !Boolean.TRUE.equals(request.getOfficialSourcesOnly())
                && !Boolean.TRUE.equals(request.getPrecisionSearch())
                && (request.getDomainProfile() == null || request.getDomainProfile().isBlank())
                && (request.getRoleScope() == null || request.getRoleScope().isEmpty())
                && (request.getSearchScopes() == null || request.getSearchScopes().isEmpty()
                        || request.getSearchScopes().contains("web"))
                && !"evidence_only".equalsIgnoreCase(
                        java.util.Objects.toString(request.getRagAnswerPolicy(), "").strip())
                && com.example.lms.util.QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(query)
                && !ChatAttachmentQuestionDetector.looksLikeAttachmentQuestion(query)
                && !com.example.lms.search.SearchQueryConstraints.hasConstraints(query)
                && !SensitiveTopicDetector.isSensitiveText(query)
                && !ChatWorkflow.isHighRiskQueryText(query)
                && com.example.lms.service.rag.detector.QueryRiskClassifier.classify(query, null)
                        != com.example.lms.service.rag.detector.RiskBand.HIGH;
    }

    private static String scopedEntityOfficialHost(com.example.lms.util.QueryTypeHeuristics.ScopedEntity entity) {
        // The publisher's Genshin site is already recognized by the official source profile.
        return entity.scope().equals("원신") || entity.scope().equalsIgnoreCase("Genshin")
                ? "genshin.hoyoverse.com" : null;
    }

    static String scopedWebQuery(String request, String rewritten) {
        if (rewritten == null || rewritten.isBlank()
                || !com.example.lms.search.SearchQueryConstraints.preserves(request, rewritten)
                || com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(request) != null
                || com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(request) != null
                || com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(request) != null) {
            return request;
        }
        List<String> requestedDomains = requestedEvidenceDomains(request);
        if (requestedDomains.isEmpty()) {
            return rewritten;
        }
        List<String> rewrittenDomains = requestedEvidenceDomains(rewritten);
        if (rewrittenDomains.size() != requestedDomains.size()
                || !rewrittenDomains.containsAll(requestedDomains)) {
            return request;
        }
        return rewritten;
    }

    static SearchMode effectiveSearchMode(String query, SearchMode requested) {
        SearchMode mode = requested == null ? SearchMode.AUTO : requested;
        if (mode != SearchMode.AUTO) {
            return mode;
        }
        java.util.regex.Matcher prefix = SEARCH_PROBE_PREFIX.matcher(query == null ? "" : query);
        if (!prefix.find()) {
            return mode;
        }
        SearchMode inferred = "DEEP".equalsIgnoreCase(prefix.group(1))
                ? SearchMode.FORCE_DEEP
                : SearchMode.FORCE_LIGHT;
        TraceStore.put("chat.search.modeInferredFromProbePrefix", true);
        TraceStore.put("chat.search.inferredMode", inferred.name());
        return inferred;
    }

    private static String preferredEvidenceSearchDomain(String domain, String query) {
        String normalizedDomain = domain == null ? "" : domain.toLowerCase(java.util.Locale.ROOT);
        String normalizedQuery = query == null ? "" : query.toLowerCase(java.util.Locale.ROOT);
        if ("openai.com".equals(normalizedDomain)
                && (normalizedQuery.contains("api")
                || normalizedQuery.contains("model")
                || normalizedQuery.contains("docs")
                || normalizedQuery.contains("documentation")
                || normalizedQuery.contains("\uBB38\uC11C")
                || normalizedQuery.contains("\uBAA8\uB378"))) {
            TraceStore.put("chat.search.providerQuery.preferredDomain", "developers.openai.com");
            return "developers.openai.com";
        }
        return normalizedDomain;
    }

    static List<String> prioritizeDomainEvidenceSnippets(String query, List<String> snippets) {
        if (snippets == null || snippets.isEmpty()) {
            return snippets == null ? List.of() : snippets;
        }
        var javaSource = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(query);
        if (javaSource != null) {
            List<String> matching = snippets.stream().filter(snippet -> javaSource.matches(snippetSourceUrl(snippet))).toList();
            TraceStore.put("chat.search.providerQuery.namedOfficialFiltered", true);
            TraceStore.put("chat.search.providerQuery.namedOfficialFilteredCount", matching.size());
            return matching;
        }
        var recommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(query);
        if (recommendation != null) {
            var subject = recommendation.subject();
            var matched = snippets.stream().filter(snippet -> subject.isMentionedIn(
                    com.example.lms.util.HtmlTextUtil.stripAndCollapse(snippet))).toList();
            TraceStore.put("chat.search.light.subjectMatches", matched.size());
            return matched;
        }
        var entity = com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(query);
        String officialHost = entity == null ? null : scopedEntityOfficialHost(entity);
        if (entity != null) {
            snippets = snippets.stream()
                    .filter(snippet -> entity.isMentionedIn(com.example.lms.util.HtmlTextUtil.stripAndCollapse(snippet)))
                    .toList();
        } else {
            snippets = filterBareIdentityBoundarySnippets(query, snippets);
        }
        List<String> domains = officialHost == null ? requestedEvidenceDomains(query) : List.of(officialHost);
        if (domains.isEmpty()) {
            return snippets;
        }
        boolean strict = strictNamedOfficialEvidenceProbe(query);
        String pepPath = strict ? requestedOfficialPepPath(query) : null;
        List<String> matching = new ArrayList<>();
        List<String> remainder = new ArrayList<>();
        for (String snippet : snippets) {
            if (snippetSourceUrlMatchesAnyDomain(snippet, domains, pepPath)) {
                matching.add(snippet);
            } else {
                remainder.add(snippet);
            }
        }
        if (strict) {
            TraceStore.put("chat.search.providerQuery.namedOfficialFiltered", true);
            TraceStore.put("chat.search.providerQuery.namedOfficialFilteredCount", matching.size());
            return matching;
        }
        if (matching.isEmpty()) {
            return snippets;
        }
        List<String> ordered = new ArrayList<>(snippets.size());
        ordered.addAll(matching);
        ordered.addAll(remainder);
        TraceStore.put("chat.search.providerQuery.domainPrioritized", true);
        TraceStore.put("chat.search.providerQuery.domainPrioritizedCount", matching.size());
        return ordered;
    }

    static List<String> completeNamedOfficialCoverageSnippets(
            String query,
            List<String> currentSnippets,
            java.util.function.Function<String, List<String>> rescueSearch) {
        List<String> current = currentSnippets == null ? List.of() : currentSnippets;
        boolean pricePair = usesOfficialPricingPairRescue(query);
        if ((!pricePair && !strictNamedOfficialEvidenceProbe(query)) || rescueSearch == null) {
            return current;
        }
        List<String> domains = namedOfficialEvidenceDomains(query);
        if (domains.size() < 2) {
            return current;
        }

        if (pricePair && (officialPricingRescueBlocked(query) || domains.stream().filter(domain -> current.stream()
                .anyMatch(snippet -> snippetHasOfficialOrigin(snippet, domain, null))).count() != 1)) {
            return current;
        }
        String pepPath = requestedOfficialPepPath(query);
        if (pepPath != null && domains.size() == 2
                && domains.stream().noneMatch(domain -> snippetListContainsDomain(current, domain, pepPath))) {
            // Let the ordinary fallback obtain the first source before rescuing a missing one.
            return current;
        }
        List<String> merged = new ArrayList<>(current);
        int attempts = 0;
        int added = 0;
        int failures = 0;
        for (String domain : domains) {
            boolean present = pricePair
                    ? merged.stream().anyMatch(snippet -> snippetHasOfficialOrigin(snippet, domain, null))
                    : snippetListContainsDomain(merged, domain, pepPath);
            if (present) {
                continue;
            }
            if (com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()) break;
            attempts++;
            try {
                List<String> rescueSnippets = rescueSearch.apply(namedOfficialRescueQueryForDomain(query, domain));
                if (rescueSnippets == null || rescueSnippets.isEmpty()) {
                    continue;
                }
                for (String snippet : rescueSnippets) {
                    boolean matches = pricePair ? snippetHasOfficialOrigin(snippet, domain, null)
                            : snippetMatchesRequestedSource(snippet, domain, pepPath);
                    if (matches && !merged.contains(snippet)) {
                        merged.add(snippet);
                        added++;
                    }
                }
            } catch (RuntimeException ex) {
                failures++;
                TraceStore.put("chat.search.providerQuery.namedOfficialCoverageRescueFailureType",
                        SafeRedactor.traceLabelOrFallback(ex.getClass().getSimpleName(), "unknown"));
            }
        }
        if (attempts > 0) {
            TraceStore.put("chat.search.providerQuery.namedOfficialCoverageRescueAttemptCount", attempts);
            TraceStore.put("chat.search.providerQuery.namedOfficialCoverageRescueAddedCount", added);
            TraceStore.put("chat.search.providerQuery.namedOfficialCoverageRescueFailureCount", failures);
        }
        return added > 0 ? prioritizeDomainEvidenceSnippets(query, merged) : current;
    }

    List<String> completeNamedOfficialCoverageSnippets(String query, List<String> snippets, int topK,
            boolean automaticPublicSearch, boolean withTrace) {
        boolean publicPricing = automaticPublicSearch && usesOfficialPricingPairRescue(query);
        return completeNamedOfficialCoverageSnippets(query, snippets, rescueQuery -> {
            if (!publicPricing && !withTrace) {
                return webSearchProvider.search(rescueQuery, topK);
            }
            var result = searchPrefetch(rescueQuery, topK, publicPricing, false);
            return result == null || result.snippets() == null ? List.of() : result.snippets();
        });
    }

    private static String namedOfficialRescueQueryForDomain(String query, String domain) {
        String focused = query == null ? "" : query.trim();
        String normalizedDomain = domain == null ? "" : domain.toLowerCase(java.util.Locale.ROOT);
        if (usesOfficialPricingPairRescue(query)) {
            focused = "platform.claude.com".equals(normalizedDomain)
                    ? removeProviderNoise(focused, "\\bopenai\\s+responses\\s+api\\b", "\\bopenai\\b")
                    : removeProviderNoise(focused, "\\banthropic\\s+claude\\s+api\\b", "\\banthropic\\b", "\\bclaude\\s+api\\b");
            return siteFilterQuery(List.of(domain), focused + " web search pricing");
        }
        if ("peps.python.org".equals(normalizedDomain)) {
            var pep = PYTHON_PEP_REFERENCE.matcher(focused);
            if (pep.find()) {
                return siteFilterQuery(List.of(domain), "PEP " + pep.group(1));
            }
        } else if (normalizedDomain.contains("supabase.com")) {
            focused = removeProviderNoise(focused,
                    "\\bopenai\\b",
                    "responses\\s+api",
                    "\\bweb_search\\b",
                    "\\bfile_search\\b",
                    "\\bcomputer_use\\b");
            if (!focused.toLowerCase(java.util.Locale.ROOT).contains("supabase")) {
                focused = "Supabase " + focused;
            }
        } else if (normalizedDomain.contains("openai.com")) {
            focused = removeProviderNoise(focused,
                    "\\bsupabase\\b",
                    "\\bmcp\\b",
                    "\\bread[_ -]?only\\b",
                    "\\bproject[_ -]?ref\\b");
            if (!focused.toLowerCase(java.util.Locale.ROOT).contains("openai")) {
                focused = "OpenAI " + focused;
            }
        }
        focused = removeOfficialEvidenceInstructionNoise(focused);
        focused = focused.replaceAll("\\s+", " ").trim();
        if (focused.isBlank()) {
            focused = query == null ? "" : query;
        }
        return siteFilterQuery(List.of(domain), focused);
    }

    private static String removeOfficialEvidenceInstructionNoise(String text) {
        String out = text == null ? "" : text;
        out = out.replaceAll("(?i)\\banswer\\s+only\\s+from\\b", " ");
        out = out.replaceAll("(?i)\\bif\\s+official\\s+evidence\\s+is\\s+missing\\s+say\\s+evidence_needed\\b", " ");
        out = out.replaceAll("(?i)\\bofficial\\s+evidence\\s+is\\s+missing\\b", " ");
        out = out.replaceAll("(?i)\\bevidence_needed\\b", " ");
        return out.replaceAll("\\s+([,;:.])", "$1")
                .replaceAll("\\s{2,}", " ")
                .trim();
    }

    private static String removeProviderNoise(String text, String... patterns) {
        String out = text == null ? "" : text;
        if (patterns != null) {
            for (String pattern : patterns) {
                if (pattern == null || pattern.isBlank()) {
                    continue;
                }
                out = out.replaceAll("(?i)" + pattern, " ");
            }
        }
        return out.replaceAll("\\s+([,;:])", "$1")
                .replaceAll("\\s{2,}", " ")
                .trim();
    }

    static String domainEvidenceFallbackSearchQuery(String query, String providerQuery, List<?> snippets) {
        if (com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()) return null;
        String raw = query == null ? "" : query.trim();
        String provider = providerQuery == null ? "" : providerQuery.trim();
        if (raw.isBlank() || provider.isBlank() || raw.equals(provider)) {
            return null;
        }
        var entity = com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(raw);
        if (entity != null && scopedEntityOfficialHost(entity) != null
                && provider.toLowerCase(java.util.Locale.ROOT).startsWith("site:")
                && (snippets == null || snippets.isEmpty())) {
            TraceStore.put("chat.search.providerQuery.siteFilterFallback", true);
            return entity.searchTerms();
        }
        if (snippets != null && !snippets.isEmpty()) {
            return null;
        }
        String bareFallback = bareIdentityFallbackQuery(raw, provider);
        if (bareFallback != null) {
            return bareFallback;
        }
        if (!looksLikeDomainEvidenceSearchIntent(raw)) {
            return null;
        }
        if (!provider.toLowerCase(java.util.Locale.ROOT).startsWith("site:")) {
            return null;
        }
        TraceStore.put("chat.search.providerQuery.siteFilterFallback", true);
        return raw;
    }

    private static List<String> filterBareIdentityBoundarySnippets(String query, List<String> snippets) {
        if (snippets == null || snippets.isEmpty()
                || !com.example.lms.util.QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(query)) {
            return snippets;
        }
        String unqualifiedName = com.example.lms.util.QueryTypeHeuristics.unqualifiedDefinitionName(query);
        if (unqualifiedName == null) {
            return snippets;
        }
        var bareSubject = new com.example.lms.util.QueryTypeHeuristics.ScopedEntity("", unqualifiedName);
        List<String> matched = snippets.stream()
                .filter(snippet -> bareSubject.isMentionedIn(com.example.lms.util.HtmlTextUtil.stripAndCollapse(snippet)))
                .toList();
        TraceStore.put("chat.search.providerQuery.identityBoundaryMatches", matched.size());
        if (matched.isEmpty() && Boolean.TRUE.equals(TraceStore.get("web.codex.searchCallObserved"))) {
            return snippets;
        }
        return matched;
    }

    private static String bareIdentityFallbackQuery(String raw, String provider) {
        if (!com.example.lms.util.QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(raw)) {
            return null;
        }
        String bareAnchor = com.example.lms.util.QueryTypeHeuristics.unqualifiedDefinitionName(raw);
        if (bareAnchor == null || !provider.equals(bareAnchor + " 소개") || !canRunBareIdentityFallback(bareAnchor)) {
            return null;
        }
        TraceStore.put("chat.search.providerQuery.identityBareFallback", true);
        return bareAnchor;
    }

    private static final java.util.Set<String> TERMINAL_SEARCH_FAILURE_TOKENS = java.util.Set.of(
            "AUTH_OR_QUOTA_LIMITED", "AUTH_OR_CONFIG", "RATE_LIMIT", "HTTP_429", "RATE_LIMIT_LOCAL",
            "TIMEOUT_OR_BUDGET", "TIMEOUT", "BUDGET_EXHAUSTED", "CLIENT_CANCELLED", "CANCELLED",
            "BREAKER_OR_COOLDOWN", "COOLDOWN", "401", "403", "408", "429", "HTTP_401", "HTTP_403");

    private static boolean officialPricingRescueBlocked(String query) {
        if (ConstraintRoutingResolver.hasExplicitWebSearchProhibition(query)
                || isTerminalSearchFailureToken(TraceStore.get("chat.subsystem.legacyWebState"))
                || isTerminalSearchFailureToken(TraceStore.get("webSearch.failureClass"))) {
            return true;
        }
        for (String key : List.of("web.naver.filter.runs", "web.brave.attempt.runs", "web.exa.runs")) {
            if (!(TraceStore.get(key) instanceof List<?> rows)) continue;
            for (Object item : rows) {
                if (!(item instanceof Map<?, ?> row)) continue;
                // A local Exa skip says nothing about the other publishers' availability.
                boolean exaSkipped = "web.exa.runs".equals(key)
                        && Integer.valueOf(0).equals(row.get("httpStatus"))
                        && Boolean.FALSE.equals(row.get("clientAttemptObserved"))
                        && Boolean.FALSE.equals(row.get("providerReceiptObserved"));
                for (String field : List.of("httpStatus", "outcome", "failureClass", "failureReason")) {
                    Object token = row.get(field);
                    if (exaSkipped && "AUTH_OR_CONFIG".equals(token)) continue;
                    if (isTerminalSearchFailureToken(token)) return true;
                }
            }
        }
        return false;
    }

    private static boolean isTerminalSearchFailureToken(Object raw) {
        if (raw == null) {
            return false;
        }
        String normalized = raw.toString().strip().toUpperCase(java.util.Locale.ROOT);
        return !normalized.isEmpty() && TERMINAL_SEARCH_FAILURE_TOKENS.contains(normalized);
    }

    private static final long PUBLIC_RESEARCH_ANSWER_RESERVE_MS = 25_000L;

    static long publicResearchBudgetMillis(long elapsedMillis, boolean observedProgress) {
        if (elapsedMillis < 120_000L - PUBLIC_RESEARCH_ANSWER_RESERVE_MS) return 120_000L;
        return observedProgress && elapsedMillis < 180_000L - PUBLIC_RESEARCH_ANSWER_RESERVE_MS ? 180_000L : 0L;
    }

    static boolean admitPublicPrefetchResearch(String original, String initialQuery, String retryQuery) {
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.current();
        if (prefetchQueryIdentityMatches(initialQuery, retryQuery)
                || com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()
                || (!SearchDecisionService.hasRecencyIntent(original)
                        && (!hasFactualResearchCue(original)
                                || !SearchDecisionService.mayRefinePublicPrefetch(original,
                                        budget != null && budget.isSoleBaseQuery(initialQuery)
                                                && prefetchQueryIdentityMatches(original, initialQuery))))
                || ConstraintRoutingResolver.hasExplicitWebSearchProhibition(original)
                || com.example.lms.search.SearchQueryConstraints.hasConstraints(original)
                || !com.example.lms.search.SearchQueryConstraints.preserves(original, retryQuery)
                || com.example.lms.service.guard.PIISanitizer.containsPrivateData(retryQuery)
                || com.example.lms.service.rag.detector.QueryRiskClassifier.classify(original, null)
                        == com.example.lms.service.rag.detector.RiskBand.HIGH) {
            return false;
        }
        return budget != null && budget.requested() != com.example.lms.domain.enums.ExecutionMode.STRIKE
                && budget.tryDistinctExpansion(initialQuery, retryQuery);
    }

    private static boolean hasFactualResearchCue(String question) {
        var intent = com.example.lms.nlp.QueryIntentSignals.analyze(question);
        return intent.hasTimelessDefinitionCue() || intent.hasFactualLookupCue() || intent.comparisonOnly();
    }

    private static boolean coversPublicRewrite(String original, String rewrite, List<String> snippets,
            Integer citationFloor) {
        if (snippets == null || snippets.size() < 2 || (citationFloor != null && citationFloor > 2)
                || SearchDecisionService.hasRecencyIntent(original) || !hasFactualResearchCue(original)
                || com.example.lms.search.SearchQueryConstraints.hasConstraints(original)
                || com.example.lms.search.SearchQueryConstraints.hasConstraints(rewrite)) return false;
        // A rewrite must be covered in its own right, not merely share the broad subject.
        return com.example.lms.search.provider.HybridWebSearchProvider
                .hasSufficientPublicWebCoverage(original, snippets, 2)
                && com.example.lms.search.provider.HybridWebSearchProvider
                        .hasSufficientPublicWebCoverage(rewrite, snippets, 2);
    }

    private static TimeBudget publicPrefetchResearchBudget(long startedNanos, String original, String initialQuery,
            String retryQuery, List<String> prefetched) {
        ChatRunExecutionContext.throwIfCancelled();
        var run = ChatRunExecutionContext.current();
        if (run == null || isTerminalSearchFailureToken(TraceStore.get("chat.subsystem.legacyWebState"))
                || isTerminalSearchFailureToken(TraceStore.get("webSearch.failureClass"))) return null;
        var existing = ChatRunExecutionContext.requestDeadline();
        if (TimeBudgetContext.capOptionalWaitMillis(Long.MAX_VALUE, PUBLIC_RESEARCH_ANSWER_RESERVE_MS) == 0L) {
            return null;
        }
        long elapsedMillis = java.util.concurrent.TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedNanos);
        boolean observedProgress = prefetched != null && prefetched.stream().map(ChatApiController::snippetSourceUrl)
                .anyMatch(url -> com.example.lms.service.rag.RagEvidenceAttributionService.sanitizePublicUrl(url) != null);
        long limitMillis = publicResearchBudgetMillis(elapsedMillis, observedProgress);
        if (limitMillis == 0L || !admitPublicPrefetchResearch(original, initialQuery, retryQuery)) return null;
        TimeBudget selected = TimeBudget.untilNanoDeadline(
                startedNanos + java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(limitMillis));
        if (existing == null || (ChatRunExecutionContext.hasTotalExecutionDeadlineOnly()
                && selected.remainingMillis() < existing.remainingMillis())) {
            run.installRequestDeadline(selected);
        }
        var parent = ChatRunExecutionContext.requestDeadline();
        return parent.cappedTo(TimeBudgetContext.capOptionalWaitMillis(
                Math.max(0L, selected.remainingMillis() - PUBLIC_RESEARCH_ANSWER_RESERVE_MS),
                PUBLIC_RESEARCH_ANSWER_RESERVE_MS));
    }

    private static boolean canRunBareIdentityFallback(String bareAnchor) {
        String lightReason = java.util.Objects.toString(TraceStore.get("chat.search.light.reason"), "")
                .toLowerCase(java.util.Locale.ROOT);
        if (lightReason.contains("privacy") || lightReason.contains("blocked") || lightReason.contains("timeout")
                || lightReason.contains("budget") || lightReason.contains("cancel")
                || lightReason.contains("rate") || lightReason.contains("auth") || lightReason.contains("cooldown")) {
            return false;
        }
        if (isTerminalSearchFailureToken(TraceStore.get("chat.subsystem.legacyWebState"))
                || isTerminalSearchFailureToken(TraceStore.get("webSearch.failureClass"))) {
            return false;
        }
        boolean sawAttempt = false;
        boolean sawHealthyZeroOrHit = false;
        var healthyReasons = java.util.Set.of("NONE", "TRUE_ZERO", "FILTER_ZERO");
        for (String key : List.of("web.brave.attempt.runs", "web.naver.filter.runs", "web.exa.runs")) {
            if (!(TraceStore.get(key) instanceof List<?> rows)) continue;
            for (Object row : rows) {
                if (!(row instanceof java.util.Map<?, ?> map)) continue;
                sawAttempt = true;
                if (isTerminalSearchFailureToken(map.get("failureReason"))
                        || isTerminalSearchFailureToken(map.get("outcome"))) {
                    return false;
                }
                String outcome = java.util.Objects.toString(map.get("outcome"), "");
                if (healthyReasons.contains(java.util.Objects.toString(map.get("failureReason"), ""))
                        || healthyReasons.contains(java.util.Objects.toString(map.get("failureClass"), ""))
                        || "OK".equalsIgnoreCase(outcome)
                        || "CACHE_HIT".equalsIgnoreCase(outcome)) {
                    sawHealthyZeroOrHit = true;
                }
            }
        }
        if (sawAttempt && !sawHealthyZeroOrHit) {
            return false;
        }
        var timeBudget = com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        if (timeBudget != null && timeBudget.remainingMillis() < 800L) {
            return false;
        }
        var searchBudget = com.example.lms.service.rag.SelfAskSearchBudget.current();
        return searchBudget == null || (searchBudget.allowExpansion("evidence-gap") && searchBudget.tryQuery(bareAnchor));
    }

    static List<String> acceptDomainEvidenceFallbackSnippets(
            String query,
            List<String> fallbackSnippets,
            List<String> currentSnippets) {
        List<String> current = currentSnippets == null ? List.of() : currentSnippets;
        List<String> fallback = fallbackSnippets == null ? List.of() : fallbackSnippets;
        if (fallback.isEmpty()) {
            return current;
        }
        if (!looksLikeDomainEvidenceSearchIntent(query)) {
            return fallback;
        }
        List<String> domains = requestedEvidenceDomains(query);
        if (domains.isEmpty()) {
            return fallback;
        }
        List<String> prioritized = prioritizeDomainEvidenceSnippets(query, fallback);
        boolean hasRequestedSource = prioritized.stream()
                .anyMatch(snippet -> snippetSourceUrlMatchesAnyDomain(snippet, domains, null));
        if (hasRequestedSource) {
            return prioritized;
        }
        TraceStore.put("chat.search.providerQuery.domainFallbackRejected", true);
        TraceStore.put("chat.search.providerQuery.domainFallbackRejectedCount", fallback.size());
        return current;
    }

    private static boolean snippetListContainsDomain(List<String> snippets, String domain, String pepPath) {
        if (snippets == null || snippets.isEmpty()) {
            return false;
        }
        for (String snippet : snippets) {
            if (snippetMatchesRequestedSource(snippet, domain, pepPath)) {
                return true;
            }
        }
        return false;
    }

    // Attached ASCII punctuation is ambiguous. Accept a period or question mark only after
    // a plain final word in a 3+ word clause, and keep attached bangs or postfix '?' operators.
    private static final java.util.regex.Pattern PREFETCH_ATTACHED_PERIOD = java.util.regex.Pattern.compile(
            "(?U)(^\\s*(?:(?!\\(?(?i:site:))\\S+\\s+){2,}?[\\p{Ll}\\p{Lo}][\\p{Ll}\\p{Lo}\\p{M}]+)\\."
                    + "(?=\\s*$|\\s+\\(?(?i:site:))");
    private static final java.util.regex.Pattern PREFETCH_ATTACHED_QUESTION = java.util.regex.Pattern.compile(
            "(?U)(^\\s*(?:(?!\\(?(?i:site:))\\S+\\s+){2,}?[\\p{Ll}\\p{Lo}][\\p{Ll}\\p{Lo}\\p{M}]+)\\?"
                    + "(?=\\s*$|\\s+\\(?(?i:site:))");
    private static final java.util.regex.Pattern PREFETCH_END_PUNCTUATION = java.util.regex.Pattern.compile(
            "(?U)(?:(?<!\\S)([\\p{L}\\p{M}\\p{N}]+)[。！？]+|(?<=\\s)[.!?。！？]+)"
                    + "(?=\\s*$|\\s+\\(?(?i:site:))");
    private static final java.util.regex.Pattern PREFETCH_INTERROGATIVE_PREFIX = java.util.regex.Pattern.compile(
            "(?iu)^\\s*(?:what|which|who|whom|whose|where|when|why|how|is|are|was|were|can|could|does|do|did|should|will|would)\\b");
    private static final java.util.regex.Pattern PREFETCH_POSTFIX_QUESTION_CONTEXT = java.util.regex.Pattern.compile(
            "(?iu)(?:(?:^|\\s)(?:rust|kotlin|swift|typescript|csharp|c#|ruby|elixir|crystal|zig|dart)(?=\\s|$)"
                    + "|site:\\S*(?:rust-lang\\.org|docs\\.rs|kotlinlang\\.org|ruby-doc\\.org|swift\\.org|typescriptlang\\.org))");

    private static String normalizePrefetchSentencePunctuation(String providerQuery) {
        String normalized = PREFETCH_ATTACHED_PERIOD.matcher(providerQuery).replaceAll("$1");
        if (PREFETCH_INTERROGATIVE_PREFIX.matcher(normalized).find()
                || !PREFETCH_POSTFIX_QUESTION_CONTEXT.matcher(normalized).find()) {
            normalized = PREFETCH_ATTACHED_QUESTION.matcher(normalized).replaceAll("$1");
        }
        return PREFETCH_END_PUNCTUATION.matcher(normalized).replaceAll("$1");
    }

    static boolean prefetchQueryIdentityMatches(String prefetchedProviderQuery, String requestedProviderQuery) {
        if (prefetchedProviderQuery == null || requestedProviderQuery == null) return false;
        return com.example.lms.service.rag.WebSearchRetriever.matchesPrefetchQueryIdentity(
                normalizePrefetchSentencePunctuation(prefetchedProviderQuery),
                normalizePrefetchSentencePunctuation(requestedProviderQuery));
    }

    private static void recordPrefetchIdentityDecision(
            String prefetchedProviderQuery,
            String requestedProviderQuery,
            boolean queryMatches,
            boolean scopeMatches,
            String decision) {
        String prefetchedFingerprint = com.example.lms.service.rag.WebSearchRetriever
                .prefetchQueryFingerprint12(prefetchedProviderQuery);
        TraceStore.put("chatApi.web.prefetch.identityPresent", prefetchedFingerprint != null);
        TraceStore.put("chatApi.web.prefetch.identityMatch", queryMatches && scopeMatches);
        TraceStore.put("chatApi.web.prefetch.decision", decision);
        if (!queryMatches || !scopeMatches) {
            TraceStore.put("chatApi.web.prefetch.mismatchReason",
                    prefetchedFingerprint == null ? "identity_missing"
                            : (!queryMatches ? "query_mismatch" : "filter_scope_mismatch"));
        }
        String fingerprint = com.example.lms.service.rag.WebSearchRetriever
                .prefetchQueryFingerprint12(requestedProviderQuery);
        if (fingerprint != null) {
            TraceStore.put("chatApi.web.prefetch.queryFingerprint12", fingerprint);
        }
    }

    // ===== Multi-turn prefetch anchor =====
    // A follow-up question that carries no topic of its own must not drive the
    // pre-LLM web prefetch with its raw text: the bare follow-up yields
    // unrelated snippets and the supplier identity check then reuses them
    // verbatim, corrupting the turn context. Resolve the most recent session
    // topic once per turn so the prefetch query and the lazy supplier share
    // the same anchored identity. The carry semantics mirror
    // ChatWorkflow.resolveCarriedSessionSubject (KB entity -> resolver
    // heuristic -> first-token guess) with Korean particle stripping, kept
    // controller-local because the identity check runs before the workflow's
    // own carry is applied.
    private static final int PREFETCH_ANCHOR_HISTORY_TURNS = 12;
    private static final int PREFETCH_ANCHOR_MAX_LENGTH = 40;
    private static final java.util.regex.Pattern PREFETCH_ANCHOR_QUOTED_PATTERN =
            java.util.regex.Pattern.compile("[\"\u201c\u201d'\u2019`](.+?)[\"\u201c\u201d'\u2019`]");
    private static final java.util.regex.Pattern PREFETCH_ANCHOR_COMPOUND_PATTERN =
            java.util.regex.Pattern.compile(
                    "(?i)\\b([a-z]{1,4}\\d+[a-z]*|\\d+[a-z]{1,4}|[\uac00-\ud7a3A-Za-z]{2,20}\ud559\uc6d0|\uc544\uce74\ub370\ubbf8|Academy)(?=\\b|[\uc740\ub294]\\b)");
    private static final java.util.regex.Pattern PREFETCH_ANCHOR_ACRONYM_PATTERN =
            java.util.regex.Pattern.compile("\\b[A-Z]{2,5}\\b");
    private static final java.util.regex.Pattern PREFETCH_ANCHOR_TOKEN_KEEP_PATTERN =
            java.util.regex.Pattern.compile("[^\\p{IsHangul}A-Za-z0-9\u00b7]");
    private static final java.util.regex.Pattern PREFETCH_OWN_SCOPE_PATTERN =
            java.util.regex.Pattern.compile("^([\\p{L}\\p{N}\u00b7]{2,30}?)(?:\uc5d0\uc11c|\uc5d0)\\s");
    private static final java.util.regex.Pattern PREFETCH_SCOPE_REFERENT_PATTERN =
            java.util.regex.Pattern.compile(
                    "(?:(?:\uc774|\uc6b0\ub9ac|\uc9c0\ub09c|\uc774\uc804|\uc55e\uc120|\ud604\uc7ac)?"
                            + "(?:\ub300\ud654|\ucc44\ud305|\ubb38\uc7a5|\ubcf8\ubb38|\ubb38\uc11c|\ucca8\ubd80)(?:\ub0b4\uc6a9)?"
                            + "|\uc5ec\uae30|\uac70\uae30|\uc704|\uc544\ub798|\uc774\uacf3)");
    private static final java.util.regex.Pattern KOREAN_PARTICLE_SUFFIX_PATTERN =
            java.util.regex.Pattern.compile(
                    "(?:\uc5d0\uc11c|\uc5d0\uac8c|\ud55c\ud14c|\uaed8\uc11c|\uc73c\ub85c\uc11c|\uc73c\ub85c\uc368|\uc774\ub791|\ud558\uace0|\ucc98\ub7fc|\ubcf4\ub2e4|\ubd80\ud130|\uae4c\uc9c0|\uc870\ucc28|\ub9c8\uc800|\ubc16\uc5d0|\ub300\ub85c|\ub9c8\ub0e5"
                            + "|\uc740|\ub294|\uc774|\uac00|\uc744|\ub97c|\uc758|\uc5d0|\uaed8|\ub3c4|\ub9cc|\uc73c\ub85c|\ub85c|\uc640|\uacfc|\ub791)$");
    private static final java.util.Set<String> PREFETCH_ANCHOR_STOP_TOKENS = java.util.Set.of(
            "\uadf8\ub7f0\ub370", "\uadf8\ub7fc", "\uadf8\ub798\uc11c", "\uadf8\ub7ec\ub2c8\uae4c", "\uadf8\ub798\ub3c4", "\uadfc\ub370", "\ud639\uc2dc", "\uc544\ub2c8",
            "\uc751", "\ub124", "\uc544", "\uc5b4", "\uc74c", "\uc800\uae30", "\uc5ec\ubcf4\uc138\uc694", "\uadf8\uac70", "\uc774\uac70", "\uc800\uac70",
            "\uadf8\uac8c", "\uc774\uac8c", "\uc800\uac8c", "\uadf8\uac83", "\uc774\uac83", "\uc800\uac83", "\uadf8\ub9ac\uace0", "\ub610", "\ucd94\uac00\ub85c",
            "\ubc29\uae08", "\uc544\uae4c", "\uc774\uc804", "\uc9c1\uc804", "\uc704\uc758", "\uc55e\uc758", "\uc544\ub798\uc758", "\ub0b4", "\ub098", "\ub0b4\uac00",
            "\ub098\ub3c4", "\uc6b0\ub9ac", "\ub108", "\ub108\ub3c4", "\uc81c\ubc1c", "\uc88b", "\uc9c4\uc9dc", "\uc815\ub9d0", "\uadf8\ub0e5", "\ub2e4\uc2dc",
            "\uacc4\uc18d", "\uadf8\ub798", "\ub9de\uc544", "\ubb50", "\ubb54", "\ubb54\uac00", "\ubb50\uc57c", "\ubb50\ub0d0", "\ubb50\uc608\uc694", "\ubb50\uc5d0\uc694",
            "\ub204\uad6c", "\ub204\uac00", "\ub204\uad6c\ub0d0", "\ub204\uad6c\uc57c", "\ub204\uad6c\uc608\uc694", "\uc5b4\ub5a4", "\uc5b4\ub5bb\uac8c", "\uc5b4\ub514",
            "\uc5b4\ub514\uc11c", "\uc5b8\uc81c", "\uc65c", "\uc5b4\ub518\uc11c", "\uba87", "\uc5bc\ub9c8", "\uc5bc\ub9c8\ub098", "\uc5b4\ub290", "\ubb34\uc5c7",
            "\ubb34\uc2a8", "\uc5b4\ub54c", "\uc5b4\ub54c\uc694", "\uc5b4\ub5a4\uac00\uc694", "\uc54c\ub824\uc918", "\uc54c\ub824\uc8fc\uc138\uc694", "\uc54c\ub824\uc918\ub798",
            "\uc124\uba85\ud574\uc918", "\uc124\uba85", "\ucd94\ucc9c\ud574\uc918", "\ucd94\ucc9c", "\ube44\uad50\ud574\uc918", "\ube44\uad50", "\uc815\ub9ac\ud574\uc918", "\uc815\ub9ac",
            "\uc694\uc57d\ud574\uc918", "\uc694\uc57d", "\uad81\uae08", "\uad81\uae08\ud574", "\uc788\uc5b4", "\uc788\ub098", "\uc788\ub098\uc694", "\uc788\uc5b4\uc694",
            "\uc778\uac00\uc694", "\uc608\uc694", "\uc774\uc608\uc694", "\uc774\uc57c", "\uc778\uc9c0", "\uc9c0", "\uac8c", "\uac74\uac00", "\uac70\uc57c",
            "\uac74\uac00\uc694", "\ud574\uc918", "\ud574\uc8fc\uc138\uc694", "\ud574\uc694", "\ub418\ub098", "\ub418\ub098\uc694", "\ub418\uc694", "\ub3fc\uc694",
            "\ubcf4\uc5ec\uc918", "\uad00\ub828", "\ub300\ud574", "\ub300\ud574\uc11c", "\uc9c8\ubb38", "\ub2f5\ubcc0", "\ub300\ub2f5", "\uc815\ubcf4", "\ub0b4\uc6a9",
            "\uacf5\uc2dd", "\ud648\ud398\uc774\uc9c0", "\uc0ac\uc774\ud2b8", "\ud6c4\uae30", "\ub9ac\ubdf0", "\uac00\uaca9", "\ubc29\ubc95", "\ud558\ub294\ubc95");
    private static final java.util.Set<String> PREFETCH_ANCHOR_STOP_TOKENS_EN = java.util.Set.of(
            "what", "who", "why", "when", "where", "how", "is", "are", "was", "were", "the", "a", "an", "and",
            "or", "of", "in", "on", "at", "to", "for", "about", "tell", "me", "please", "can", "could", "would",
            "should", "do", "does", "did", "my", "your", "that", "this", "these", "those", "it", "its", "ok",
            "okay", "hi", "hello", "thanks", "thank", "you", "i", "we", "they", "he", "she", "them", "us",
            "some", "any", "more", "again", "also", "just", "now", "then", "so", "very", "really");

    /**
     * 현재 발화가 자체 주제 없이는 모호한 비앵커 후속 질문인지 판정한다.
     * 명시적 스코프/엔티티/인용/약어 주제가 있는 독립 질문은 false를 반환해
     * 새 주제 질문의 프리페치를 그대로 둔다.
     */
    static boolean isNonAnchoredFollowUpQuery(
            String query,
            com.example.lms.service.subject.SubjectResolver subjectResolver) {
        if (query == null || query.isBlank()) {
            return false;
        }
        String q = query.strip();
        if (FollowUpTopicCarryoverHelper.isPureElaboration(q)) {
            return true;
        }
        if (FollowUpTopicCarryoverHelper.hasExplicitTopicShift(q, null)) {
            return false;
        }
        if (com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(q) != null
                || com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(q) != null
                || com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(q) != null) {
            return false;
        }
        java.util.regex.Matcher ownScope = PREFETCH_OWN_SCOPE_PATTERN.matcher(q);
        if (ownScope.find()
                && !PREFETCH_SCOPE_REFERENT_PATTERN.matcher(ownScope.group(1)).matches()) {
            return false;
        }
        if (PREFETCH_ANCHOR_QUOTED_PATTERN.matcher(q).find()
                || PREFETCH_ANCHOR_ACRONYM_PATTERN.matcher(q).find()
                || PREFETCH_ANCHOR_COMPOUND_PATTERN.matcher(q).find()) {
            return false;
        }
        if (subjectResolver != null) {
            try {
                java.util.List<String> entities = subjectResolver.resolveMultipleEntities(q);
                if (entities != null && !entities.isEmpty()) {
                    return false;
                }
            } catch (Exception ignore) {
                logSuppressed("prefetchAnchor.ownEntity");
            }
        }
        return true;
    }

    /**
     * 최근 대화 이력에서 현재 후속 질문에 붙일 직전 주제를 결정한다. user 발화만
     * 최신->과거 순으로 스캔하고 현재 발화 에코와 meta/sentinel 라인은 건너뛴다.
     * 추출 불가면 null.
     */
    static String resolvePrefetchAnchorSubject(
            java.util.List<ChatHistoryService.RecentHistoryTurn> historyWindow,
            String currentQuery,
            com.example.lms.service.subject.SubjectResolver subjectResolver,
            boolean relationFollowUp) {
        if (historyWindow == null || historyWindow.isEmpty()
                || currentQuery == null || currentQuery.isBlank()
                || FollowUpTopicCarryoverHelper.startsNewTopic(currentQuery)) {
            return null;
        }
        for (int index = historyWindow.size() - 1; index >= 0; index--) {
            var turn = historyWindow.get(index);
            if (turn != null && "user".equalsIgnoreCase(turn.role())
                    && FollowUpTopicCarryoverHelper.startsNewTopic(turn.content())) {
                historyWindow = historyWindow.subList(index, historyWindow.size());
                break;
            }
        }
        String current = normalizePrefetchHistoryCompare(currentQuery);
        var currentRecommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(currentQuery);
        boolean inheritScope = !relationFollowUp && currentRecommendation != null
                && currentRecommendation.subject().scope().isBlank();
        if (!relationFollowUp) {
            var userLines = historyWindow.stream()
                    .skip(Math.max(0, historyWindow.size() - FollowUpTopicCarryoverHelper.SUBJECT_HISTORY_MESSAGE_LIMIT))
                    .filter(java.util.Objects::nonNull)
                    .filter(turn -> turn.role() == null || "user".equalsIgnoreCase(turn.role().trim()))
                    .map(turn -> "User: " + java.util.Objects.toString(turn.content(), "")).toList();
            if (FollowUpTopicCarryoverHelper.isSessionAliasReference(currentQuery)) {
                return FollowUpTopicCarryoverHelper.resolveSessionAlias(userLines, currentQuery);
            }
            if (!inheritScope) {
                String correction = FollowUpTopicCarryoverHelper.recentUserCorrection(userLines, currentQuery);
                if (correction != null) return correction;
            }
        }
        for (int i = historyWindow.size() - 1; i >= 0; i--) {
            ChatHistoryService.RecentHistoryTurn turn = historyWindow.get(i);
            if (turn == null) {
                continue;
            }
            String role = turn.role() == null ? "user" : turn.role().trim();
            if (!"user".equalsIgnoreCase(role)) {
                continue;
            }
            String content = turn.content() == null ? "" : turn.content().strip();
            if (content.isBlank() || isPrefetchAnchorSentinel(content)
                    || isPrefetchAnchorRecallTurn(content)
                    || FollowUpTopicCarryoverHelper.isPureElaboration(content)
                    || FollowUpTopicCarryoverHelper.isAnswerCondensation(content)) {
                continue;
            }
            if (!current.isBlank() && normalizePrefetchHistoryCompare(content).equals(current)) {
                continue;
            }
            if (inheritScope) {
                // Carry a domain only from the preceding substantive user turn with the same named subject.
                var prior = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(content);
                var priorSubject = prior == null
                        ? com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(content) : prior.subject();
                return priorSubject != null && !priorSubject.scope().isBlank()
                        && priorSubject.name().equalsIgnoreCase(currentRecommendation.subject().name())
                        ? priorSubject.scope() : null;
            }
            if (relationFollowUp) {
                if (isAnchoredRelationFollowUp(content) || BARE_COMPARISON_FOLLOW_UP.matcher(content).matches()) {
                    continue;
                }
                if (FollowUpTopicCarryoverHelper.hasExplicitTopicShift(content, null)) return null;
                var scoped = com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(content);
                return scoped == null ? null : scoped.searchTerms();
            }
            if (FollowUpTopicCarryoverHelper.isOrdinalReference(currentQuery)) {
                // The nearest user turn defines the order, never the order of search hits.
                return FollowUpTopicCarryoverHelper.ordinalSubject(content, currentQuery);
            }
            String subject = extractPrefetchAnchorSubject(content, current, subjectResolver);
            if (subject != null && !subject.isBlank()) {
                String bareDefSubject = com.example.lms.util.QueryTypeHeuristics.unqualifiedDefinitionName(currentQuery);
                if (!relationFollowUp && !inheritScope
                        && bareDefSubject != null
                        && !FollowUpTopicCarryoverHelper.isNonTopicToken(bareDefSubject)
                        && FollowUpTopicCarryoverHelper.hasExplicitTopicShift(currentQuery, subject)) {
                    return null;
                }
                return subject;
            }
        }
        return null;
    }

    /**
     * 이력 발화 한 줄에서 주제 토큰 하나를 뽑는다. scoped 질문은 scope+name
     * 검색어를, KB 엔티티/인용/합성어/약어를 우선하고, 없으면 조사를 제거한 첫
     * 유효 토큰을 쓴다.
     */
    private static String extractPrefetchAnchorSubject(
            String content,
            String normalizedFollowUp,
            com.example.lms.service.subject.SubjectResolver subjectResolver) {
        if (content == null || content.isBlank()) {
            return null;
        }
        String text = content.strip();
        var correction = com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(text);
        if (correction != null) return correction.subject();
        var recommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(text);
        if (recommendation != null) return recommendation.subject().searchTerms();
        var scoped = com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(text);
        if (scoped != null) {
            boolean nameAlreadyPresent = scoped.isMentionedIn(normalizedFollowUp);
            return nameAlreadyPresent ? scoped.scope() : scoped.searchTerms();
        }
        String subject = null;
        if (subjectResolver != null) {
            try {
                java.util.List<String> entities = subjectResolver.resolveMultipleEntities(text);
                if (entities != null && !entities.isEmpty()
                        && entities.get(0) != null && !entities.get(0).isBlank()) {
                    subject = entities.get(0).trim();
                }
            } catch (Exception ignore) {
                logSuppressed("prefetchAnchor.entityScan");
            }
            if (subject == null) {
                try {
                    var hit = subjectResolver.resolve(text, null);
                    if (hit.isPresent() && !hit.get().isBlank()) {
                        subject = hit.get().trim();
                    }
                } catch (Exception ignore) {
                    logSuppressed("prefetchAnchor.resolve");
                }
            }
        }
        if (subject == null) {
            subject = lightweightPrefetchSubjectGuess(text);
        }
        return subject == null ? null : stripKoreanParticleSuffix(subject);
    }

    /**
     * 경량 주제 추정: 인용 -> 합성어 -> 약어 -> 첫 유효 토큰(조사 제거 + 잡음
     * 토큰 필터) 순으로 결정론적으로 하나를 고른다.
     */
    static String lightweightPrefetchSubjectGuess(String content) {
        if (content == null || content.isBlank()) {
            return null;
        }
        java.util.regex.Matcher quoted = PREFETCH_ANCHOR_QUOTED_PATTERN.matcher(content);
        if (quoted.find()) {
            String inside = quoted.group(1) == null ? "" : quoted.group(1).trim();
            if (!inside.isBlank()) {
                return inside;
            }
        }
        java.util.regex.Matcher compound = PREFETCH_ANCHOR_COMPOUND_PATTERN.matcher(content);
        if (compound.find()) {
            String token = compound.group(0) == null ? "" : compound.group(0).trim();
            if (!token.isBlank()) {
                return token;
            }
        }
        java.util.regex.Matcher acronym = PREFETCH_ANCHOR_ACRONYM_PATTERN.matcher(content);
        if (acronym.find()) {
            String token = acronym.group(0) == null ? "" : acronym.group(0).trim();
            if (!token.isBlank()) {
                return token;
            }
        }
        String cleaned = PREFETCH_ANCHOR_TOKEN_KEEP_PATTERN.matcher(content).replaceAll(" ");
        for (String token : cleaned.split("\\s+")) {
            String stem = stripKoreanParticleSuffix(token);
            if (isPrefetchAnchorCandidateToken(stem)) {
                return stem;
            }
        }
        return null;
    }

    /**
     * 토큰 끝의 흔한 한국어 조사를 한 번 벗긴다. 벗긴 뒤 어간이 2자 미만이면
     * 원형을 유지해 시계->시 같은 오분할을 막는다.
     */
    static String stripKoreanParticleSuffix(String token) {
        if (token == null) {
            return null;
        }
        String trimmed = token.strip();
        if (trimmed.length() < 3) {
            return trimmed;
        }
        java.util.regex.Matcher suffix = KOREAN_PARTICLE_SUFFIX_PATTERN.matcher(trimmed);
        if (suffix.find()) {
            String stem = trimmed.substring(0, suffix.start());
            if (stem.length() >= 2) {
                return stem;
            }
        }
        return trimmed;
    }

    static boolean isPrefetchAnchorCandidateToken(String token) {
        if (token == null) {
            return false;
        }
        String t = token.strip();
        if (t.length() < 2 || t.length() > PREFETCH_ANCHOR_MAX_LENGTH
                || !t.matches(".*[\\p{IsHangul}\\p{L}].*") || t.matches("\\d+")) {
            return false;
        }
        if (PREFETCH_ANCHOR_STOP_TOKENS.contains(t)) {
            return false;
        }
        return !PREFETCH_ANCHOR_STOP_TOKENS_EN.contains(t.toLowerCase(java.util.Locale.ROOT));
    }

    /**
     * meta/sentinel 발화는 다음 턴 주제로 재추출되지 않게 한다. user 역할 외
     * 라인은 이미 스캔 대상이 아니지만, 비정상 이력 구현체가 센티넬을 섞어
     * 돌려줄 경우를 대비한 방어선이다.
     */
    static boolean isPrefetchAnchorSentinel(String content) {
        if (content == null) {
            return false;
        }
        String text = content.strip();
        if (text.isEmpty()
                || com.example.lms.service.postprocess.OutputSanitizer.isMissingBodyNotice(text)) {
            return true;
        }
        return text.startsWith(MODEL_META_PREFIX)
                || text.startsWith("[MODEL] ")
                || text.startsWith("\u2394TRACE\u2394")
                || text.startsWith("\u2394TRACE64\u2394")
                || text.startsWith("?TRACE?")
                || text.startsWith("?TRACESNAP?")
                || text.startsWith("\u2394USUM\u2394")
                || text.startsWith("\u2394RSUM\u2394");
    }

    /**
     * 회상/재확인 발화("방금 뭐라고 했지?", "what did I say")는 주제 후보가
     * 아니다. 지시 표지와 회상 동작 표지가 함께 있을 때만 건너뛰어 단순
     * "이전 버전" 같은 정상 발화는 유지한다.
     */
    static boolean isPrefetchAnchorRecallTurn(String content) {
        String t = content == null ? "" : content.toLowerCase(java.util.Locale.ROOT);
        if (t.isBlank()) {
            return false;
        }
        boolean subjectMarker = t.contains("\ubc29\uae08") || t.contains("\uc544\uae4c")
                || t.contains("\uc9c1\uc804") || t.contains("\uc774\uc804")
                || t.contains("\uc9c0\ub09c \ud134") || t.contains("\uc55e\uc11c")
                || t.contains("previous") || t.contains("last message")
                || t.contains("what did i");
        if (!subjectMarker) {
            return false;
        }
        return t.contains("\ub0b4\uac00") || t.contains("\ubcf4\ub0b8") || t.contains("\ub9d0")
                || t.contains("\uc9c8\ubb38") || t.contains("\uae30\uc5b5") || t.contains("\ubb50")
                || t.contains("what") || t.contains("said") || t.contains("mention");
    }

    private static String normalizePrefetchHistoryCompare(String text) {
        if (text == null) {
            return "";
        }
        return text.trim().replaceAll("\\s+", " ").toLowerCase(java.util.Locale.ROOT);
    }

    /**
     * 직전 주제를 현재 follow-up 질문 앞에 붙인 앵커 검색어를 만든다. 앵커가
     * 없거나 이미 질문 안에 있으면 원문을 그대로 반환한다.
     */
    static String anchoredPrefetchQuery(String message, String anchorSubject) {
        if (message == null || message.isBlank()
                || anchorSubject == null || anchorSubject.isBlank()) {
            return message;
        }
        String anchor = anchorSubject.strip();
        var recommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(message);
        if (recommendation != null && recommendation.subject().scope().isBlank()) {
            return new com.example.lms.util.QueryTypeHeuristics.RecommendationQuestion(
                    new com.example.lms.util.QueryTypeHeuristics.ScopedEntity(anchor, recommendation.subject().name()),
                    recommendation.facet()).searchTerms();
        }
        if (FollowUpTopicCarryoverHelper.isSessionAliasReference(message)) {
            return FollowUpTopicCarryoverHelper.sessionAliasSearchQuery(message, anchor);
        }
        if (anchor.isEmpty() || message.contains(anchor)) {
            return message;
        }
        return anchor + " " + message.strip();
    }

    /**
     * 지연 web supplier 의 요청 쿼리를 결정한다. 워크플로가 넘긴 rewrite 가
     * 여전히 비앵커 원문이면, 이미 앵커가 붙은 프리페치와 동일한 identity 를
     * 가지도록 앵커 쿼리로 되돌린다. 워크플로가 만든 다른 rewrite 는 그대로 둔다.
     */
    static String effectiveSupplierRequestedQuery(
            String requestMessage,
            String rewrittenQuery,
            String anchorSubject,
            String anchoredMessage) {
        String requested = scopedWebQuery(requestMessage, rewrittenQuery);
        if (anchorSubject != null && !anchorSubject.isBlank()
                && anchoredMessage != null && !anchoredMessage.isBlank()
                && java.util.Objects.equals(requested, requestMessage)) {
            return anchoredMessage;
        }
        return requested;
    }

    /**
     * 컨트롤러 프리페치 앵커 해석기: 비앵커 후속 질문이면 세션 이력에서 직전
     * 주제를 꺼내고, 아니면 null. 실패는 전부 fail-soft.
     */
    String resolveTurnPrefetchAnchorSubject(ChatSession session, String message, boolean relationRecoveryAllowed) {
        try {
            if (session == null || session.getId() == null || message == null || message.isBlank()
                    || FollowUpTopicCarryoverHelper.startsNewTopic(message)) {
                return null;
            }
            boolean relationFollowUp = relationRecoveryAllowed && isAnchoredRelationFollowUp(message);
            var recommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(message);
            boolean needsRecommendationScope = recommendation != null && recommendation.subject().scope().isBlank();
            if (!relationFollowUp && !FollowUpTopicCarryoverHelper.isSessionAliasReference(message)
                    && !needsRecommendationScope && !FollowUpTopicCarryoverHelper.isOrdinalReference(message)
                    && !isNonAnchoredFollowUpQuery(message, subjectResolver)) {
                return null;
            }
            var window = historyService == null
                    ? java.util.Optional.<java.util.List<ChatHistoryService.RecentHistoryTurn>>empty()
                    : historyService.getRecentHistoryWindow(session.getId(), PREFETCH_ANCHOR_HISTORY_TURNS);
            return resolvePrefetchAnchorSubject(
                    window == null ? java.util.List.of() : window.orElseGet(java.util.List::of),
                    message,
                    subjectResolver, relationFollowUp);
        } catch (Exception ignore) {
            logSuppressed("prefetchAnchor.turn");
            return null;
        }
    }

    static void recordWebPrefetchTrace(
            String phase,
            boolean requestUseWeb,
            boolean resolvedUseWeb,
            boolean resolvedUseRag,
            SearchMode searchMode,
            Integer topK,
            String providerQuery,
            List<String> snippets) {
        String safePhase = SafeRedactor.traceLabelOrFallback(phase, "unknown");
        if (safePhase == null || safePhase.isBlank()) {
            safePhase = "unknown";
        }
        String prefix = "chatApi.web.prefetch." + safePhase;
        String safeQuery = providerQuery == null ? "" : providerQuery;
        TraceStore.put(prefix + ".requestUseWeb", requestUseWeb);
        TraceStore.put(prefix + ".resolvedUseWeb", resolvedUseWeb);
        TraceStore.put(prefix + ".resolvedUseRag", resolvedUseRag);
        TraceStore.put(prefix + ".searchMode", searchMode == null ? SearchMode.AUTO.name() : searchMode.name());
        TraceStore.put(prefix + ".topK", topK == null ? 0 : Math.max(0, topK));
        TraceStore.put(prefix + ".providerQueryHash", SafeRedactor.hashValue(safeQuery));
        TraceStore.put(prefix + ".providerQueryLength", safeQuery.length());
        TraceStore.put(prefix + ".providerQuerySiteFilter", safeQuery.toLowerCase(java.util.Locale.ROOT).startsWith("site:"));
        String siteDomain = providerQuerySiteDomain(safeQuery);
        if (siteDomain != null && !siteDomain.isBlank()) {
            TraceStore.put(prefix + ".providerQuerySiteDomain", siteDomain);
        }
        TraceStore.put(prefix + ".snippetCount", snippets == null ? 0 : snippets.size());
    }

    static void recordSearchModeRewriteHint(SearchMode searchMode) {
        SearchMode mode = searchMode == null ? SearchMode.AUTO : searchMode;
        boolean recallRequested = mode == SearchMode.FORCE_DEEP;
        String profile = switch (mode) {
            case FORCE_DEEP -> "exploratory";
            case FORCE_LIGHT -> "conservative";
            case OFF -> "disabled";
            case AUTO -> "balanced";
        };
        double validationTemperature = switch (mode) {
            case FORCE_LIGHT, OFF -> 0.10d;
            case FORCE_DEEP, AUTO -> 0.15d;
        };
        double explorationTemperature = switch (mode) {
            case FORCE_DEEP -> 0.70d;
            case AUTO -> 0.55d;
            case FORCE_LIGHT -> 0.25d;
            case OFF -> 0.10d;
        };
        double explorationRate = switch (mode) {
            case FORCE_DEEP -> 0.45d;
            case AUTO -> 0.35d;
            case FORCE_LIGHT -> 0.10d;
            case OFF -> 0.0d;
        };
        int verificationLaneCount = mode == SearchMode.OFF ? 0 : 1;
        int explorationLaneCount = switch (mode) {
            case FORCE_DEEP, AUTO -> 2;
            case FORCE_LIGHT, OFF -> 0;
        };
        TraceStore.put("chatApi.web.searchMode", mode.name());
        TraceStore.put("chatApi.web.recallModeRequested", recallRequested);
        TraceStore.put("web.query.rewrite.requestedTemperatureProfile",
                SafeRedactor.traceLabelOrFallback(profile, "auto"));
        TraceStore.put("web.query.rewrite.requestedValidationTemperature", validationTemperature);
        TraceStore.put("web.query.rewrite.requestedExplorationTemperature", explorationTemperature);
        TraceStore.put("web.query.rewrite.requestedExplorationRate", explorationRate);
        TraceStore.put("web.query.rewrite.requestedVerificationLaneCount", verificationLaneCount);
        TraceStore.put("web.query.rewrite.requestedExplorationLaneCount", explorationLaneCount);
    }

    private static String providerQuerySiteDomain(String providerQuery) {
        if (providerQuery == null || providerQuery.isBlank()) {
            return null;
        }
        java.util.regex.Matcher matcher = java.util.regex.Pattern
                .compile("\\bsite:([a-z0-9][a-z0-9.-]*\\.(?:com|org|net|io|ai|dev|co|kr|edu|gov))\\b",
                        java.util.regex.Pattern.CASE_INSENSITIVE)
                .matcher(providerQuery);
        if (!matcher.find()) {
            return null;
        }
        return SafeRedactor.traceLabelOrFallback(
                matcher.group(1).toLowerCase(java.util.Locale.ROOT),
                null);
    }

    private static String siteFilterQuery(List<String> domains, String raw) {
        StringBuilder sb = new StringBuilder();
        for (String domain : domains) {
            if (domain == null || domain.isBlank()) {
                continue;
            }
            if (sb.length() > 0) {
                sb.append(" OR ");
            }
            sb.append("site:").append(domain);
        }
        if (sb.length() == 0) {
            return raw;
        }
        return sb.append(' ').append(raw).toString();
    }

    private static String requestedEvidenceDomain(String query) {
        List<String> domains = requestedEvidenceDomains(query);
        return domains.isEmpty() ? null : domains.get(0);
    }

    private static List<String> requestedEvidenceDomains(String query) {
        String raw = query == null ? "" : query;
        if (!looksLikeDomainEvidenceSearchIntent(raw)) {
            return List.of();
        }
        List<String> domains = new ArrayList<>();
        java.util.regex.Matcher siteMatcher = java.util.regex.Pattern
                .compile("\\bsite:([a-z0-9][a-z0-9-]*\\.(?:com|org|net|io|ai|dev|co|kr|edu|gov))\\b",
                        java.util.regex.Pattern.CASE_INSENSITIVE)
                .matcher(raw);
        while (siteMatcher.find()) {
            addDomain(domains, siteMatcher.group(1));
        }
        for (String domain : explicitEvidenceDomains(raw)) {
            addDomain(domains, domain);
        }
        if (domains.isEmpty()) {
            domains.addAll(namedOfficialEvidenceDomains(raw));
        }
        return domains;
    }

    private static void addDomain(List<String> domains, String domain) {
        if (domain == null || domain.isBlank()) {
            return;
        }
        String normalized = domain.toLowerCase(java.util.Locale.ROOT);
        if (!domains.contains(normalized)) {
            domains.add(normalized);
        }
    }

    private static List<String> explicitEvidenceDomains(String query) {
        String raw = query == null ? "" : query.toLowerCase(java.util.Locale.ROOT);
        raw = raw.replaceAll(
                        "(?<![\\p{L}]\\.[\\p{L}])(?<=[\\p{L}\\p{N}])[.!?\\u3002\\uFF01\\uFF1F][\\\"'\\p{Pe}\\p{Pf}]*(?=[\\s\\p{Z}]+)",
                        ";")
                .replaceAll("(?<=[\\p{L}\\p{N}])[\\\"'\\p{Pe}\\p{Pf}]+[.!?\\u3002\\uFF01\\uFF1F](?=[\\s\\p{Z}]+)", ";")
                .replaceAll("(?<=[\\p{L}\\p{N}])[\\u3002\\uFF01\\uFF1F][\\\"'\\p{Pe}\\p{Pf}]*(?=[\\p{L}\\p{N}])", ";")
                .replaceAll("(?<=[\\p{L}\\p{N}])[\\\"'\\p{Pe}\\p{Pf}]+[\\u3002\\uFF01\\uFF1F](?=[\\p{L}\\p{N}])", ";");
        List<String> contextual = new ArrayList<>();
        addDomainsFromOfficialSourceContext(
                contextual,
                raw,
                "\\bofficial\\b([^;\\n]{0,320}?)\\b(?:sources?|domains?|evidence)\\b");
        addDomainsFromOfficialSourceContext(
                contextual,
                raw,
                "\\bofficial\\s+(?:sources?|domains?|evidence)\\b([^;\\n]{0,320})");
        addDomainsFromOfficialSourceContext(
                contextual,
                raw,
                "(?:^|[;\\n])([^;\\n]{0,320}?)\\bofficial\\s+(?:sources?|domains?|evidence)\\b");
        addDomainsFromOfficialSourceContext(
                contextual,
                raw,
                "(?:^|[;\\n])([^;\\n]{0,320}?)\uACF5\uC2DD\\s*(?:\uCD9C\uCC98|\uADFC\uAC70|\uBB38\uC11C)");
        addDomainsFromOfficialSourceContext(
                contextual,
                raw,
                "\uACF5\uC2DD\\s*(?:\uCD9C\uCC98|\uADFC\uAC70|\uBB38\uC11C)([^;\\n]{0,320})");
        if (!contextual.isEmpty()) {
            return contextual;
        }
        List<String> all = new ArrayList<>();
        addExplicitDomains(all, raw);
        return all;
    }

    private static void addDomainsFromOfficialSourceContext(
            List<String> domains,
            String query,
            String contextPattern) {
        java.util.regex.Matcher contextMatcher = java.util.regex.Pattern
                .compile(contextPattern)
                .matcher(query);
        while (contextMatcher.find()) {
            addExplicitDomains(domains, contextMatcher.group(1));
        }
    }

    private static void addExplicitDomains(List<String> domains, String text) {
        java.util.regex.Matcher matcher = EXPLICIT_EVIDENCE_DOMAIN.matcher(text);
        while (matcher.find()) {
            addDomain(domains, matcher.group(1));
        }
    }

    private static boolean hasExplicitEvidenceDomain(String query) {
        String raw = query == null ? "" : query;
        return EXPLICIT_EVIDENCE_DOMAIN.matcher(raw).find();
    }

    private static List<String> namedOfficialEvidenceDomains(String query) {
        String q = query == null ? "" : query.toLowerCase(java.util.Locale.ROOT);
        List<String> domains = new ArrayList<>();
        if (q.contains("openai")) {
            addDomain(domains, "developers.openai.com");
            if (looksLikeOpenAiFreshnessProbe(q)) {
                addDomain(domains, "openai.com");
            }
        }
        if (q.contains("anthropic") || q.contains("claude api")) {
            addDomain(domains, "platform.claude.com");
        }
        if (q.contains("supabase")) {
            addDomain(domains, "supabase.com");
        }
        if (namesPythonReleaseAndPep(q)) {
            addDomain(domains, "www.python.org");
            addDomain(domains, "peps.python.org");
        }
        if (isOfficialPricingQuery(q) && domains.size() > 1) {
            var comparison = com.example.lms.nlp.QueryIntentSignals.analyze(query);
            if (!comparison.hasExternalComparisonCue() || comparison.hasNegationOrException()
                    || comparison.comparisonOperands().size() != 2) {
                return List.of();
            }
        }
        return domains;
    }

    private static boolean namesPythonReleaseAndPep(String query) {
        return PYTHON_RELEASE_SOURCE.matcher(query).find()
                && PYTHON_PEP_REFERENCE.matcher(query).find();
    }

    private static String requestedOfficialPepPath(String query) {
        var pep = PYTHON_PEP_REFERENCE.matcher(query);
        return PYTHON_RELEASE_SOURCE.matcher(query).find() && pep.find()
                ? String.format(java.util.Locale.ROOT, "/pep-%04d", Integer.parseInt(pep.group(1)))
                : null;
    }

    private static boolean strictNamedOfficialEvidenceProbe(String query) {
        String q = query == null ? "" : query.toLowerCase(java.util.Locale.ROOT);
        return looksLikeDomainEvidenceSearchIntent(query)
                && !hasExplicitEvidenceDomain(query)
                && !namedOfficialEvidenceDomains(query).isEmpty()
                && (q.contains("official source")
                || q.contains("official/external")
                || q.contains("official evidence")
                || q.contains("official sources")
                || namesPythonReleaseAndPep(q)
                || looksLikeNamedOfficialFreshnessProbe(q)
                || looksLikeNamedOfficialSourceDomainProbe(q));
    }

    private static boolean isOfficialPricingQuery(String normalizedQuery) {
        return normalizedQuery.contains("official pricing") || normalizedQuery.contains("공식 가격");
    }

    private static boolean usesOfficialPricingPairRescue(String query) {
        String normalized = query == null ? "" : query.toLowerCase(java.util.Locale.ROOT);
        return isOfficialPricingQuery(normalized)
                && (normalized.contains("web search") || normalized.contains("웹 검색"))
                && !normalized.contains("site:") && !hasExplicitEvidenceDomain(normalized)
                && namedOfficialEvidenceDomains(normalized)
                        .equals(List.of("developers.openai.com", "platform.claude.com"));
    }

    /**
     * Conservative upper bound for one controller-owned web-search phase.
     * It mirrors the initial call, both coverage-rescue passes, and the
     * generated site-filter fallback without executing or tracing a search.
     */
    static int maxWebSearchCallsPerPhase(String query) {
        String raw = query == null ? "" : query.trim();
        var entity = com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(raw);
        if (entity != null && scopedEntityOfficialHost(entity) != null) {
            return 2;
        }
        List<String> namedDomains = namedOfficialEvidenceDomains(raw);
        if (usesOfficialPricingPairRescue(raw)) {
            // The rescue needs one admitted publisher; an empty prefetch can only use the normal fallback.
            return 3;
        }
        int rescueDomains = strictNamedOfficialEvidenceProbe(raw) && namedDomains.size() >= 2
                ? namedDomains.size() : 0;
        if (rescueDomains == 2 && namesPythonReleaseAndPep(raw)) {
            // Initial search, optional empty-result fallback, and at most one rescue.
            return 3;
        }
        String lower = raw.toLowerCase(java.util.Locale.ROOT);
        boolean generatedSiteFilter = !raw.isBlank()
                && looksLikeDomainEvidenceSearchIntent(raw)
                && !lower.contains("site:")
                && (!explicitEvidenceDomains(lower).isEmpty()
                    || !namedDomains.isEmpty());
        return 1 + (2 * rescueDomains) + (generatedSiteFilter ? 1 : 0);
    }

    private static boolean looksLikeNamedOfficialFreshnessProbe(String q) {
        String normalized = q == null ? "" : q.toLowerCase(java.util.Locale.ROOT);
        boolean hasOpenAi = normalized.contains("openai");
        boolean hasSupabase = normalized.contains("supabase");
        boolean namedOfficialTarget = hasOpenAi || hasSupabase;
        boolean strictComparison = (hasOpenAi && hasSupabase) || normalized.contains("evidence_needed");
        boolean evidenceScoped = normalized.contains("evidence")
                || normalized.contains("evidence_needed")
                || normalized.contains("source")
                || normalized.contains("\uADFC\uAC70")
                || normalized.contains("\uCD9C\uCC98");
        boolean officialOrFresh = normalized.contains("official")
                || normalized.contains("changelog")
                || normalized.contains("release notes")
                || normalized.contains("latest")
                || normalized.contains("current")
                || normalized.contains("\uACF5\uC2DD")
                || normalized.contains("\uCD5C\uC2E0")
                || normalized.contains("\uBCC0\uACBD")
                || normalized.contains("\uC5C5\uB370\uC774\uD2B8");
        return namedOfficialTarget && strictComparison && evidenceScoped && officialOrFresh;
    }

    private static boolean looksLikeOpenAiFreshnessProbe(String q) {
        String normalized = q == null ? "" : q.toLowerCase(java.util.Locale.ROOT);
        return normalized.contains("openai")
                && (normalized.contains("changelog")
                || normalized.contains("release notes")
                || normalized.contains("\uCD5C\uC2E0")
                || normalized.contains("\uBCC0\uACBD")
                || normalized.contains("\uC5C5\uB370\uC774\uD2B8"));
    }

    private static boolean looksLikeNamedOfficialSourceDomainProbe(String q) {
        String normalized = q == null ? "" : q.toLowerCase(java.util.Locale.ROOT);
        boolean namedOfficialTarget = normalized.contains("openai") || normalized.contains("supabase");
        boolean sourceDomainProbe = normalized.contains("source domain")
                || normalized.contains("source domains")
                || normalized.contains("\uCD9C\uCC98 \uB3C4\uBA54\uC778")
                || (normalized.contains("\uB3C4\uBA54\uC778")
                && (normalized.contains("\uCD9C\uCC98")
                || normalized.contains("\uADFC\uAC70")
                || normalized.contains("\uAC80\uC99D")));
        return namedOfficialTarget && sourceDomainProbe;
    }

    private static boolean snippetMatchesDomain(String snippet, String domain) {
        if (snippet == null || snippet.isBlank() || domain == null || domain.isBlank()) {
            return false;
        }
        String lower = snippet.toLowerCase(java.util.Locale.ROOT);
        String normalizedDomain = domain.toLowerCase(java.util.Locale.ROOT);
        return lower.contains("://" + normalizedDomain)
                || lower.contains("." + normalizedDomain)
                || lower.contains("/" + normalizedDomain)
                || lower.contains(" " + normalizedDomain);
    }

    private static boolean snippetSourceUrlMatchesDomain(String snippet, String domain) {
        if (snippet == null || snippet.isBlank() || domain == null || domain.isBlank()) {
            return false;
        }
        String normalizedDomain = domain.toLowerCase(java.util.Locale.ROOT);
        java.util.regex.Matcher urlMatcher = java.util.regex.Pattern
                .compile("https?://([^\\s)\\]}>,]+)", java.util.regex.Pattern.CASE_INSENSITIVE)
                .matcher(snippet);
        boolean sawUrl = false;
        while (urlMatcher.find()) {
            sawUrl = true;
            String host = urlMatcher.group(1);
            int slash = host.indexOf('/');
            if (slash >= 0) {
                host = host.substring(0, slash);
            }
            int colon = host.indexOf(':');
            if (colon >= 0) {
                host = host.substring(0, colon);
            }
            host = host.toLowerCase(java.util.Locale.ROOT);
            if (host.equals(normalizedDomain) || host.endsWith("." + normalizedDomain)) {
                return true;
            }
        }
        return !sawUrl && snippetMatchesDomain(snippet, normalizedDomain);
    }

    private static String snippetSourceUrl(String snippet) {
        if (snippet == null || snippet.isBlank()) return null;
        String text = snippet.stripLeading();
        int tagEnd = text.indexOf(']');
        if (tagEnd >= 0 && (text.startsWith("[WEB:") || text.startsWith("[WS:") || text.startsWith("[web:"))) {
            text = text.substring(tagEnd + 1).stripLeading();
        }
        return text.startsWith("- <a href=\"")
                ? com.example.lms.util.HtmlTextUtil.extractFirstHref(text)
                : com.example.lms.util.HtmlTextUtil.extractSearchSourceUrl(text);
    }

    private static boolean snippetMatchesRequestedSource(String snippet, String domain, String pepPath) {
        if (pepPath == null || !"peps.python.org".equals(domain)) {
            return snippetSourceUrlMatchesDomain(snippet, domain);
        }
        return snippetHasOfficialOrigin(snippet, domain, pepPath);
    }

    private static boolean snippetHasOfficialOrigin(String snippet, String domain, String requestedPath) {
        String source = snippetSourceUrl(snippet);
        if (source == null) {
            return false;
        }
        try {
            java.net.URI uri = java.net.URI.create(source);
            String path = uri.getRawPath();
            return "https".equalsIgnoreCase(uri.getScheme()) && domain.equalsIgnoreCase(uri.getHost())
                    && uri.getRawUserInfo() == null && (uri.getPort() == -1 || uri.getPort() == 443)
                    && (requestedPath == null || requestedPath.equals(path) || (requestedPath + "/").equals(path));
        } catch (IllegalArgumentException invalidSource) {
            return false;
        }
    }

    private static boolean snippetSourceUrlMatchesAnyDomain(String snippet, List<String> domains, String pepPath) {
        if (domains == null || domains.isEmpty()) {
            return false;
        }
        for (String domain : domains) {
            if (snippetMatchesRequestedSource(snippet, domain, pepPath)) {
                return true;
            }
        }
        return false;
    }

    // When false (default) the API will not include traceHtml in /state
    // responses unless explicitly requested via the debug parameter.
    @org.springframework.beans.factory.annotation.Value("${abandonware.web.trace.expose:false}")
    private boolean exposeTrace;

    // ===== services =====
    private final ChatHistoryService historyService;
    private final ChatService chatService;
    private final AdaptiveTranslationService adaptiveService;
    private final SettingsService settingsService;

    /**
     * Low-level Naver search service used for trace HTML rendering and
     * compatibility helpers. The actual web search / fallback logic is
     * delegated to {@link WebSearchProvider}.
     */
    private final NaverSearchService searchService;

    /**
     * 검색 공급자 선택과 대체 검색을 처리하는 웹 검색 인터페이스.
     * 컨트롤러는 개별 검색 엔진 대신 이 인터페이스로 호출한다.
     *
     */
    private final WebSearchProvider webSearchProvider;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.abandonware.ai.agent.tool.AgentToolInvoker agentToolInvoker;
    @org.springframework.beans.factory.annotation.Value("${agent.tools.web-search.enabled:${AGENT_WEB_SEARCH_ENABLED:false}}")
    private boolean agentWebSearchEnabled;

    private final SensitiveTopicDetector sensitiveTopicDetector;

    // Planner Nexus (plan auto-select) + plan YAML hint applier
    private final WorkflowOrchestrator workflowOrchestrator;
    private final PlanHintApplier planHintApplier;

    /**
     * 검색 추적 화면의 원본 웹 발췌와 최종 상위 근거를 각 영역에 표시한다.
     *
     */
    private final TraceHtmlBuilder traceHtmlBuilder;
    private final DebugCopilotService debugCopilotService;
    private final SearchTraceConsoleLogger searchTraceConsoleLogger;

    // In-memory snapshot store (optional; fail-soft in minimal builds)
    @Autowired(required = false)
    private TraceSnapshotStore traceSnapshotStore;
    @Autowired(required = false)
    private com.example.lms.debug.DebugEventStore traceBundleEvents;

    @Autowired(required = false)
    private com.example.lms.debug.ai.DebugAiMetricsService debugAiMetricsService;

    private static final SearchDecisionService DEFAULT_SEARCH_DECISION_SERVICE = new SearchDecisionService();

    @Autowired(required = false)
    private SearchDecisionService searchDecisionService;

    @Autowired(required = false)
    private JevDecisionAdvisor jevDecisionAdvisor;


    @Autowired
    private org.springframework.core.env.Environment searchEnvironment;

    @Autowired(required = false)
    private com.example.lms.service.MemoryReinforcementService memoryReinforcementService;

    @Autowired(required = false)
    private com.example.lms.diag.RetrievalDiagnosticsCollector retrievalDiagnosticsCollector;

    @Autowired(required = false)
    private com.example.lms.debug.DebugEventTracePromotionService debugEventTracePromotionService;

    // 채팅 세션 종료 증거 번들 기록기 (var/debug/chat-session-traces). 없으면 fail-soft.
    @Autowired(required = false)
    private com.example.lms.debug.ChatSessionTraceRecorder chatSessionTraceRecorder;

    @Autowired(required = false)
    private ModelRuntimeHealthTracker modelRuntimeHealthTracker;

    @Autowired(required = false)
    private com.example.lms.orchestration.control.RagControlPresentationBoundary ragControlPresentationBoundary;

    // Lightweight subject resolver for multi-turn prefetch anchoring. Optional so
    // minimal builds/tests keep working without the KB-backed component; the
    // detector then falls back to the deterministic token guess.
    @Autowired(required = false)
    private com.example.lms.service.subject.SubjectResolver subjectResolver;

    @Autowired(required = false)
    private PublicRequestBudgetGuard publicRequestBudgetGuard = new PublicRequestBudgetGuard();

    @Autowired(required = false)
    private PublicChatAdmissionGuard publicChatAdmissionGuard = new PublicChatAdmissionGuard();

    @Autowired(required = false)
    private SelectionReplayRequestResolver selectionReplayRequestResolver;

    // Test seam: a dedicated scheduler may replace the shared boundedElastic pool so
    // unit tests do not depend on wall-clock queueing behind unrelated tasks.
    private volatile reactor.core.scheduler.Scheduler chatBlockingScheduler = Schedulers.boundedElastic();
    private volatile reactor.core.scheduler.Scheduler chatStreamWorkerScheduler = Schedulers.boundedElastic();

    /**
     * Location service for intent detection and personalised location
     * responses. Injected to allow early interception of "where am I"
     * queries before invoking the language model or performing any
     * network searches.
     */
    private final com.example.lms.location.LocationService locationService;
    // [HARDENING] hybrid retriever for curated traces
    private final HybridRetriever hybridRetriever;

    /**
     * Attachment service used to resolve uploaded files into documents. This
     * field is injected via constructor thanks to {@link RequiredArgsConstructor}.
     */
    private final AttachmentService attachmentService;

    /**
     * Emitter used to push additional events such as understanding summaries
     * to the client over SSE. The controller registers and unregisters a
     * sink per session to receive asynchronous events from downstream
     * services. This bean is optional so that the application can run
     * without the understanding feature enabled.
     */
    private final ChatStreamEmitter chatStreamEmitter;
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<com.example.lms.service.understanding.UnderstandingCommitService> understandingCommits;
    private final ObjectMapper objectMapper;

    /**
     * Runner for the lightweight pre-processing chain. This is injected via
     * constructor thanks to {@link RequiredArgsConstructor}. The chain
     * combines location interception, attachment context injection and image
     * prompt grounding. It is executed prior to the main chat logic to
     * allow immediate responses (e.g. personalised location) and meta data
     * enrichment without interfering with the core chat flow.
     */
    private final ChainRunner chainRunner;

    /**
     * Registry of active chat runs. Used to support SSE replay on reconnection and
     * to track running sessions. Each run stores a replay sink allowing
     * multiple subscribers to join an in-flight generation without spawning
     * duplicate tasks.
     */
    private final com.example.lms.service.chat.ChatRunRegistry runRegistry;

    @Autowired(required = false)
    private ChatCancellationCommandHandler cancellationCommandHandler = new ChatCancellationCommandHandler();

    private final com.example.lms.web.ClientOwnerKeyResolver ownerKeyResolver;
    @org.springframework.beans.factory.annotation.Value("${demo.interview.enabled:false}")
    private boolean interviewDemo;
    // === Default RAG toggle ===
    // Use server-side default when the client does not explicitly set useRag.
    // This property is defined in application.yml under chat.defaults.useRag and
    // defaults to true.
    @org.springframework.beans.factory.annotation.Value("${chat.defaults.useRag:true}")
    private boolean defaultUseRag;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.service.ChatPreferenceService chatPreferenceService;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.config.ChatDefaultsProperties chatDefaultsProperties;

    @org.springframework.beans.factory.annotation.Value("${memory.summary.shadow-vector-enabled:true}")
    private boolean sessionSummaryShadowVectorEnabled;

    @org.springframework.beans.factory.annotation.Value("${memory.summary.shadow-vector-score:0.72}")
    private double sessionSummaryShadowVectorScore;


    /**
     * Master toggle for accumulation mode. When false the controller will
     * ignore any accumulation hints supplied by the client. Defaults to
     * disabled to avoid unintentional broad crawling.
     */
    @org.springframework.beans.factory.annotation.Value("${search.accumulation.enabled:false}")
    private boolean accumulationEnabled;

    /** Default provider top-k when accumulation mode is enabled. */
    @org.springframework.beans.factory.annotation.Value("${search.accumulation.web-top-k:30}")
    private int accumulationTopK;

    /**
     * Relatedness cutoff applied in accumulation mode. A lower value admits
     * more pages into the aggregated context.
     */
    @org.springframework.beans.factory.annotation.Value("${search.accumulation.min-relatedness:0.35}")
    private double accumulationMinRel;

    /** Page content fetch timeout (ms) when accumulation mode is enabled. */
    @org.springframework.beans.factory.annotation.Value("${search.accumulation.per-page-ms:4500}")
    private int accumulationPerPageMs;

    /**
     * Comma-separated list of provider IDs to prefer when accumulation mode is
     * active. When empty the handler uses all configured providers.
     */
    @org.springframework.beans.factory.annotation.Value("${search.accumulation.providers:}")
    private String accumulationProvidersCsv;

    /**
     * Cancel the currently running chat streaming for the given session. This
     * endpoint can be
     * invoked by the client when the user clicks a "Stop generation" button to
     * terminate long
     * running operations. The current implementation delegates to
     * {@link ChatService#cancelSession(Long)}
     * which performs best-effort cancellation of any in-flight tasks. This method
     * always returns
     * HTTP 200 OK regardless of whether there was an active stream to cancel.
     *
     * @param sessionId the session identifier to cancel; may be {@code null}
     * @return 200 OK
     */
    @PostMapping("/cancel")
    public ResponseEntity<Map<String, Object>> cancel(
                                       @RequestParam(name = "sessionId", required = false) Long sessionId,
                                       @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(name = "X-Chat-Run-Token", required = false) String runToken,
                                       Authentication authentication) {
        Long resolvedSessionId = firstNonNull(sessionId, longFromBody(body, "sessionId"));
        String resolvedRunToken = firstNonBlank(runToken, stringFromBody(body, "runToken"));
        ChatCancellationCommandHandler.Result result = cancellationCommandHandler.cancel(
                resolvedSessionId,
                resolvedRunToken,
                () -> authorizeCancellation(resolvedSessionId, authentication),
                runRegistry,
                () -> {
                    if (!runRegistry.hasQuestionForStoppedMarker(resolvedSessionId, resolvedRunToken)) return;
                    try {
                        historyService.appendMessage(resolvedSessionId, "assistant", "Response stopped");
                    } catch (Throwable failure) {
                        logSuppressed("cancel.appendStoppedMarker");
                    }
                }, () -> cancelDeferredUnderstanding(resolvedSessionId, resolvedRunToken));
        if ("cancel_failed".equals(result.reason())) {
            logSuppressed("cancel.cancelSession");
        }
        return ResponseEntity.ok(result.body());
    }

    /** Called only after the existing cancellation authorization and nonblank exact token checks. */
    private boolean cancelDeferredUnderstanding(Long sessionId, String originalRunId) {
        var service = understandingCommits == null ? null : understandingCommits.getIfAvailable();
        if (service == null) return false;
        ChatSession session = historyService.getSessionWithMessages(sessionId);
        if (session == null) return false;
        String owner = session.getAdministrator() == null
                ? AttachmentOwnerIdentity.forAnonymous(session.getOwnerKey()).hash()
                : AttachmentOwnerIdentity.forAdministrator(session.getAdministrator().getUsername()).hash();
        return service.cancelRun(owner, sessionId, originalRunId);
    }

    private boolean authorizeCancellation(Long sessionId, Authentication authentication) {
        try {
            ChatSession session = historyService.getSessionWithMessages(sessionId);
            return session == null || canAccessSession(session, authentication);
        } catch (Exception failure) {
            log.warn("Failed to authorize /cancel for sessionHash={}: {}",
                    SafeRedactor.hashValue(String.valueOf(sessionId)), errorSummary(failure));
            return false;
        }
    }

    @PostMapping("/ack")
    public ResponseEntity<Map<String, Object>> acknowledgeRun(
            @RequestParam(name = "sessionId", required = false) Long sessionId,
            @RequestBody(required = false) Map<String, Object> body,
            @RequestHeader(name = "X-Chat-Run-Token", required = false) String runToken,
            Authentication authentication) {
        Long resolvedSessionId = firstNonNull(sessionId, longFromBody(body, "sessionId"));
        String resolvedRunToken = firstNonBlank(runToken, stringFromBody(body, "runToken"));
        String phase = firstNonBlank(stringFromBody(body, "phase"), "ready");
        if (resolvedSessionId == null || resolvedRunToken == null) {
            return ResponseEntity.ok(Map.of(
                    "acknowledged", false,
                    "reason", "run_not_found_or_not_acknowledgeable"));
        }
        try {
            ChatSession session = historyService.getSessionWithMessages(resolvedSessionId);
            if (session == null || !canAccessSession(session, authentication)) {
                return ResponseEntity.ok(Map.of(
                        "acknowledged", false,
                        "reason", "run_not_found_or_not_acknowledgeable"));
            }
            boolean finalPhase = "final".equalsIgnoreCase(phase);
            boolean recoveryPhase = "recovery".equalsIgnoreCase(phase);
            boolean acknowledged = runRegistry != null
                    && (finalPhase
                            ? runRegistry.acknowledgeFinalDeliveryExact(resolvedSessionId, resolvedRunToken)
                            : recoveryPhase
                                    ? runRegistry.acknowledgeRecoveredDeliveryExact(
                                            resolvedSessionId, resolvedRunToken)
                            : "ready".equalsIgnoreCase(phase)
                                    && runRegistry.acknowledgeExact(resolvedSessionId, resolvedRunToken));
            return ResponseEntity.ok(Map.of(
                    "acknowledged", acknowledged,
                    "phase", finalPhase ? "final" : recoveryPhase ? "recovery" : "ready",
                    "reason", acknowledged
                            ? finalPhase
                                    ? "final_acknowledged"
                                    : recoveryPhase ? "recovery_acknowledged" : "acknowledged"
                            : "run_not_found_or_not_acknowledgeable"));
        } catch (Exception failure) {
            logSuppressed("ack.exactRun");
            return ResponseEntity.ok(Map.of(
                    "acknowledged", false,
                    "reason", "run_not_found_or_not_acknowledgeable"));
        }
    }

    /**
     * Retrieve the current state of a chat session. This endpoint returns whether
     * the session is still running along with the last assistant message,
     * the model used and any trace HTML metadata embedded in the session. It is
     * used by the client to decide whether to attach to an in-flight run when
     * reloading the page. When the session does not exist the returned
     * {@code running} flag will be false and the other values may be null.
     *
     * @param requestedSessionId the session identifier, omitted only for first-turn receipt recovery
     * @return a JSON map containing running/modelUsed/lastAssistant/traceHtml
     */
    @GetMapping("/state")
    public ResponseEntity<java.util.Map<String, Object>> state(
            @RequestParam(name = "sessionId", required = false) Long requestedSessionId,
            @RequestParam(name = "debug", defaultValue = "false") boolean debug,
            @RequestHeader(name = "X-Chat-Run-Token", required = false) String runToken,
            Authentication authentication) {
        var attributes = org.springframework.web.context.request.RequestContextHolder.getRequestAttributes();
        String receiptKeyHash = attributes instanceof org.springframework.web.context.request.ServletRequestAttributes servlet
                ? requestReceiptKeyHash(servlet.getRequest()) : null;
        String actor = authentication != null && authentication.getPrincipal() instanceof UserDetails details
                ? details.getUsername() : "anonymousUser";
        String ownerHash = receiptKeyHash == null ? null
                : AttachmentOwnerIdentity.forActor(actor, ownerKeyResolver.ownerKey()).hash();
        var firstTurn = requestedSessionId == null && receiptKeyHash != null && runRegistry != null
                ? runRegistry.firstTurnReceipt(ownerHash, receiptKeyHash).orElse(null) : null;
        final Long sessionId = firstTurn != null ? firstTurn.sessionId() : requestedSessionId;
        if (sessionId == null) return neutralChatRunState(debug);
        ChatSession session = null;
        try {
            session = historyService.getSessionWithMessages(sessionId);
        } catch (Exception ignore) {
            logSuppressed("state.sessionLookup");
        }
        if (session == null || !(canAccessSession(session, authentication) || isRealAdmin(authentication))) {
            return neutralChatRunState(debug);
        }
        String recoveredToken = null;
        if ((receiptKeyHash != null || (runToken != null && !runToken.isBlank()))
                && !canAccessSession(session, authentication)) return neutralChatRunState(debug);
        if (receiptKeyHash != null) {
            if (firstTurn != null) {
                // Loading the session can race a second binding or eviction. Never switch runs.
                if (runRegistry.firstTurnReceipt(ownerHash, receiptKeyHash).filter(firstTurn::equals).isEmpty()) {
                    return neutralChatRunState(debug);
                }
                recoveredToken = firstTurn.runToken();
            } else if (runRegistry != null) {
                recoveredToken = runRegistry.tokenForRequestReceipt(sessionId, ownerHash, receiptKeyHash).orElse(null);
            }
            if (recoveredToken == null || (runToken != null && !runToken.isBlank() && !runToken.equals(recoveredToken))) {
                return neutralChatRunState(debug);
            }
            runToken = recoveredToken;
        }
        Optional<ChatRunRegistry.RunView> exactRun = Optional.empty();
        try {
            if (runRegistry != null && runToken != null && !runToken.isBlank()) {
                exactRun = runRegistry.describeExact(sessionId, runToken);
            }
        } catch (org.springframework.web.server.ResponseStatusException peerUnavailable) {
            throw peerUnavailable;
        } catch (Exception ignore) {
            logSuppressed("state.exactRun");
        }
        if (runToken != null && !runToken.isBlank() && exactRun.isEmpty()) {
            return neutralChatRunState(debug);
        }
        boolean running = exactRun
                .map(view -> view.status() == ChatRunRegistry.Status.RUNNING
                        || view.status() == ChatRunRegistry.Status.COMMITTING)
                .orElseGet(() -> {
                    try {
                        return runRegistry != null && runRegistry.isRunning(sessionId);
                    } catch (Exception ignore) {
                        logSuppressed("state.running");
                        return false;
                    }
                });
        ChatRunRegistry.RunOutcomeView outcome = exactRun.map(ChatRunRegistry.RunView::outcome).orElse(null);
        boolean exactRunCanRestorePersistedAnswer = exactRun
                .map(view -> view.current() && view.outcome() != null && view.outcome().persisted())
                .orElse(false);
        boolean noExactRunRequested = runToken == null || runToken.isBlank();
        var answerReceipt = exactRunCanRestorePersistedAnswer
                ? exactRun.get().answerReceipt() : null;
        var last = noExactRunRequested ? historyService.getLastAssistantMessage(sessionId).orElse(null)
                : persistedAnswerText(session, answerReceipt);
        if (answerReceipt != null && last == null) {
            try {
                last = persistedAnswerText(historyService.getSessionWithMessages(sessionId), answerReceipt);
            } catch (Exception ignore) {
                logSuppressed("state.persistedAnswerLookup");
            }
        }
        // Extract model and trace metadata from the session history
        String modelUsed = null;
        String traceHtml = null;
        try {
            if (session != null && session.getMessages() != null) {
                for (var m : session.getMessages()) {
                    var c = m.getContent();
                    if (c == null)
                        continue;
                    var mu = ChatModelMetaSupport.extractModelUsed(c);
                    if (mu != null)
                        modelUsed = mu;
                    var th = ChatModelMetaSupport.extractTraceHtml(c);
                    if (th != null)
                        traceHtml = th;
                }
            }
        } catch (Exception ignore) {
            logSuppressed("state.metaExtract");
        }
        java.util.Map<String, Object> out = new java.util.HashMap<>();
        java.util.Map<String, Object> restoredSettings = java.util.Collections.emptyMap();
        try {
            if (session != null) {
                String meta = session.getSessionMeta();
                if (meta != null && !meta.isBlank()) {
                    restoredSettings = objectMapper.readValue(meta, java.util.Map.class);
                }
            }
        } catch (Exception e) {
            log.warn("Failed to restore session_meta in /state for session {}: {}",
                    SafeRedactor.hashValue(String.valueOf(sessionId)), errorSummary(e));
        }

        out.put("running", running);
        out.put("modelUsed", modelUsed);
        out.put("lastAssistant", last);
        if (answerReceipt != null && last != null) {
            out.put("userMessageId", answerReceipt.userMessageId());
            out.put("assistantMessageId", answerReceipt.messageId());
            if (!answerReceipt.planStages().isEmpty()) out.put("planStages", answerReceipt.planStages());
        }
        out.put("traceHtml", exposeTrace
                ? "traceHtml=" + SafeRedactor.diagnosticText("traceHtml", traceHtml, 12000)
                : null);
        out.put("traceDebugRequested", debug);
        out.put("runStatus", exactRun.map(view -> view.status().name().toLowerCase(java.util.Locale.ROOT))
                .orElse("missing_or_replaced"));
        out.put("attachable", exactRun.isPresent() && (outcome == null || !outcome.persisted()));
        out.put("terminal", exactRun.map(ChatRunRegistry.RunView::terminal).orElse(false));
        out.put("currentRun", exactRun.map(ChatRunRegistry.RunView::current).orElse(false));
        if (recoveredToken != null) {
            if (requestedSessionId == null && !Boolean.TRUE.equals(out.get("currentRun"))) return neutralChatRunState(debug);
            out.put("sessionId", sessionId);
            out.put("runToken", recoveredToken);
        }
        putRunOutcome(out, outcome);
        return ResponseEntity.ok(out);
    }

    private static String persistedAnswerText(ChatSession session, ChatRunRegistry.PersistedAnswerReceipt receipt) {
        if (session == null || session.getMessages() == null || receipt == null
                || receipt.userMessageId() == null || receipt.messageId() == null
                || receipt.userMessageId().equals(receipt.messageId())) return null;
        boolean question = false;
        String answer = null;
        for (var row : session.getMessages()) {
            if (receipt.userMessageId().equals(row.getId())) {
                if (question || !"user".equals(row.getRole())) return null;
                question = true;
            } else if (receipt.messageId().equals(row.getId())) {
                if (answer != null || !"assistant".equals(row.getRole())
                        || row.getContent() == null || row.getContent().isBlank()) return null;
                answer = row.getContent();
            }
        }
        return question ? answer : null;
    }

    private static String requestReceiptKeyHash(HttpServletRequest request) {
        String key = request == null ? null : request.getHeader("Idempotency-Key");
        return key != null && key.matches("[A-Za-z0-9._:-]{1,128}")
                ? org.apache.commons.codec.digest.DigestUtils.sha256Hex(key) : null;
    }

    private ResponseEntity<java.util.Map<String, Object>> neutralChatRunState(boolean debug) {
        java.util.Map<String, Object> out = new java.util.HashMap<>();
        out.put("running", false);
        out.put("modelUsed", null);
        out.put("lastAssistant", null);
        out.put("traceHtml", null);
        out.put("traceDebugRequested", debug);
        out.put("runStatus", "missing_or_replaced");
        out.put("attachable", false);
        out.put("terminal", false);
        out.put("currentRun", false);
        putRunOutcome(out, null);
        return ResponseEntity.ok(out);
    }

    private static void putRunOutcome(
            java.util.Map<String, Object> out,
            ChatRunRegistry.RunOutcomeView outcome) {
        out.put("runIdentityHash", outcome == null ? null : outcome.runIdentityHash());
        out.put("generationOutcome", outcome == null ? "not_observed" : outcome.generationOutcome());
        out.put("generationSucceeded", outcome != null && outcome.generationSucceeded());
        out.put("commitAttempted", outcome != null && outcome.commitAttempted());
        out.put("commitAccepted", outcome != null && outcome.commitAccepted());
        out.put("commitRejected", outcome != null && outcome.commitRejected());
        out.put("persisted", outcome != null && outcome.persisted());
        out.put("persistenceCount", outcome == null ? 0 : outcome.persistenceCount());
        out.put("finalEmitResult", outcome == null ? "not_observed" : outcome.finalEmitResult());
        out.put("finalDeliveryAccepted", outcome != null && outcome.finalDeliveryAccepted());
        out.put("finalDeliveryFailureReason",
                outcome == null ? "not_observed" : outcome.finalDeliveryFailureReason());
        out.put("duplicateSuppressed", outcome == null ? 0 : outcome.duplicateSuppressed());
        out.put("terminalReason", outcome == null ? "not_observed" : outcome.terminalReason());
        out.put("terminalEventCount", outcome == null ? 0 : outcome.terminalEventCount());
        out.put("elapsedMs", outcome == null ? 0L : outcome.elapsedMs());
        out.put("firstAvailableSeq", outcome == null ? 0L : outcome.firstAvailableSeq());
        out.put("lastEventSeq", outcome == null ? 0L : outcome.lastEventSeq());
        out.put("terminalSeq", outcome == null ? null : outcome.terminalSeq());
        out.put("executionEvents", outcome == null ? List.of() : outcome.executionEvents());
        out.put("terminalCategory", outcome == null ? "NONE" : outcome.terminalCategory());
        out.put("terminalCause", outcome == null ? null : outcome.terminalCause());
        out.put("failureCategory", outcome == null || outcome.terminalCause() == null ? null : outcome.terminalCause());
        out.put("totalExecutionEventCount", outcome == null ? 0 : outcome.totalExecutionEventCount());
        out.put("omittedExecutionEventCount", outcome == null ? 0 : outcome.omittedExecutionEventCount());
    }

    private SelectionReplayRequestResolver.Resolved resolveSelectionReplayRequest(
            HttpServletRequest request) {
        if (selectionReplayRequestResolver != null) {
            return selectionReplayRequestResolver.resolve(request);
        }
        Enumeration<String> values = request == null
                ? null
                : request.getHeaders(SelectionReplayRequestResolver.HEADER);
        if (values != null && values.hasMoreElements()) {
            throw SelectionReplayRequestException.initializationFailed();
        }
        return SelectionReplayRequestResolver.Resolved.standard();
    }

    static void attachSelectionState(
            GuardContext context,
            SelectionEntropy entropy,
            SelectionDecisionLedger ledger) {
        Objects.requireNonNull(context, "context").attachSelectionEntropy(
                Objects.requireNonNull(entropy, "entropy"),
                Objects.requireNonNull(ledger, "ledger"));
        if (entropy.mode() == SelectionEntropyMode.REPLAY
                && (context.selectionEntropy() != entropy
                || context.selectionDecisionLedger() != ledger)) {
            throw new SelectionEntropyException(SelectionEntropyReason.CONTEXT_MISSING);
        }
    }

    // === sync chat (blocking) ===
    static String resolveCodexWebSearchControl(HttpServletRequest request) {
        String header = request.getHeader("X-Awx-Codex-Web-Search");
        return switch (header == null ? "" : header.strip().toLowerCase(Locale.ROOT)) {
            case "live", "1", "true" -> "live";
            case "indexed" -> "indexed";
            case "off", "0", "false" -> "off";
            case "only" -> "only";
            default -> "auto";
        };
    }

    static String resolveCodexWebSearchControl(HttpServletRequest request, ChatRequestDto dto) {
        if (dto != null && (Boolean.FALSE.equals(dto.getUseWebSearch()) || dto.getSearchMode() == SearchMode.OFF)) {
            return "off";
        }
        return resolveCodexWebSearchControl(request);
    }

    @PostMapping("/sync")
    public ResponseEntity<ChatResponseDto> chatSync(@RequestBody @Valid ChatRequestDto dto,
            @AuthenticationPrincipal UserDetails principal,
            HttpServletRequest request) {
        if (dto == null) {
            return ResponseEntity.badRequest().body(new ChatResponseDto("bad_request", null, "bad_request", false));
        }
        String clientOwnerKey;
        String ownerKey;
        String admissionUser = (principal != null) ? principal.getUsername() : "anonymousUser";
        boolean preview = G2BrowserPreviewScope.requested(request, "/api/chat/sync");
        boolean nativeResponse = NativeSyncChatRepresentation.requested(request);
        boolean agentWebAuthority = !preview && isAdmin(
                org.springframework.security.core.context.SecurityContextHolder.getContext().getAuthentication());
        boolean automaticPublicSearch = !preview && !nativeResponse && isPublicChatBrowser(request)
                && !agentWebRequestAuthorized(agentWebAuthority);
        String username = preview ? "anonymousUser" : admissionUser;
        boolean neverDispatched = false;
        try {
            publicRequestBudgetGuard.validateChat(dto);
            clientOwnerKey = ownerKeyResolver.ownerKey();
            ownerKey = preview ? G2BrowserPreviewScope.ownerKey(clientOwnerKey) : clientOwnerKey;
            if (preview) dto.setUseRag(false);
            if (com.example.lms.api.even.G2OwnerTokenIngress.verifiedCredentialId(request) == null) {
                captureChatSettings(dto, ownerKey);
                validateEffectiveBudgetEarly(dto, !preview, automaticPublicSearch);
            }
            ResponseEntity<ChatResponseDto> denied = ChatSessionAccessGuard.authorize(
                    historyService, dto.getSessionId(), username, ownerKey, log);
            if (denied != null) {
                neverDispatched = true;
                return denied;
            }
        } catch (PublicRequestBudgetGuard.Rejection rejection) {
            neverDispatched = true;
            throw rejection;
        } finally {
            if (neverDispatched) request.setAttribute("chat.admission.neverDispatched", Boolean.TRUE);
        }
        // /api/chat/sync is a live path (display-core.js). Apply the same
        // request-header plan/guard policies as the reactive and SSE entries.
        final String jamminiMode = resolveJamminiMode(
                request.getHeader("X-Jammini-Mode"), request.getHeader("X-Brave-Mode"));
        final String guardLevel = request.getHeader("X-Guard-Level");
        final String codexWebSearchControl = resolveCodexWebSearchControl(request, dto);
        final boolean codexRouteAdmitted = !preview && !nativeResponse
                && (isPublicChatBrowser(request) || ChatGptOAuthRegistration.isRoute(dto.getModel()));
        TraceStore.put("web.codex.control", codexWebSearchControl);
        try (PublicChatAdmissionGuard.Lease ignored = requireChatAdmission(admissionUser, clientOwnerKey)) {
            ChatResponseDto body = NativeSyncChatRepresentation.grounded(
                    request, dto, username, ownerKey);
            String syncTraceSurface = resolveSyncTraceSurface(request);
            if (body == null) body = handleChat(
                    dto, username, null, ownerKey, jamminiMode, guardLevel,
                    java.util.UUID.randomUUID().toString(), "display", syncTraceSurface, nativeResponse,
                    codexWebSearchControl, codexRouteAdmitted, automaticPublicSearch);
            if (nativeResponse && !(body instanceof NativeSyncChatRepresentation.Completion)) {
                return ResponseEntity.status(HttpStatus.BAD_GATEWAY)
                        .body(new ChatResponseDto("native_completion_unavailable", null, null, false));
            }
            ResponseEntity.BodyBuilder ok = ResponseEntity.ok();
            String modelHdr = (body.getModelUsed() != null && !body.getModelUsed().isBlank())
                    ? body.getModelUsed()
                    : (body.getGenerationTermination() == null
                            ? settingsService.getAllSettings().getOrDefault(KEY_DEFAULT_MODEL, FALLBACK_MODEL)
                            : null);
            if (modelHdr != null) {
                ok.header("X-Model-Used", modelHdr);
            }
            if (body.getSessionId() != null) {
                ok.header("X-Session-Id", String.valueOf(body.getSessionId()));
            }
            if (body.isRagUsed())
                ok.header("X-RAG-Used", "true");
            ok.header("X-User", username);
            ok.header("Access-Control-Expose-Headers", EXPOSE_HEADERS);
            return ok.body(body);
        } catch (AnswerPersistenceException failed) {
            return answerPersistenceFailed(dto);
        } catch (java.util.concurrent.CancellationException cancelled) {
            String reason = "run_active".equals(cancelled.getMessage()) ? "run_active" : "request_cancelled";
            return withChatCorrelationHeaders(
                    ResponseEntity.status(HttpStatus.CONFLICT), dto)
                    .body(new ChatResponseDto(reason, null, "cancelled", false)
                            .withAnswerPersistence(ChatResponseDto.AnswerPersistence.CANCELLED));
        }
    }

    // ===== sync chat =====
    @PostMapping
    public Mono<ResponseEntity<ChatResponseDto>> chat(@RequestBody @Valid ChatRequestDto req,
            @AuthenticationPrincipal UserDetails principal,
            HttpServletRequest request) {
        if (req == null) {
            return Mono.just(ResponseEntity.badRequest().body(new ChatResponseDto("bad_request", null, "bad_request", false)));
        }
        SelectionReplayRequestResolver.Resolved selectionState =
                resolveSelectionReplayRequest(request);
        final SelectionEntropy selectionEntropy = selectionState.entropy();
        final SelectionDecisionLedger selectionDecisionLedger = selectionState.ledger();
        publicRequestBudgetGuard.validateChat(req);
        String username = (principal != null) ? principal.getUsername() : "anonymousUser";
        // Capture the client IP early to avoid IllegalStateException when running on
        // non-request threads. Prefer the X-Forwarded-For header when present.
        String clientIp;
        try {
            String xff = request.getHeader("X-Forwarded-For");
            if (xff != null && !xff.isBlank()) {
                clientIp = xff.split(",")[0].trim();
            } else {
                clientIp = request.getRemoteAddr();
            }
        } catch (Exception e) {
            clientIp = "unknown";
            logSuppressed("chat.clientIp");
        }

        // 현재 요청의 세션 소유자 키를 확인한다.
        final String preResolvedOwnerKey = ownerKeyResolver.ownerKey();
        final String sessionIdHeader = request.getHeader("X-Session-Id");
        final String conversationIdHeader = request.getHeader("X-Conversation-Id");
        final String requestIdHeader = request.getHeader("X-Request-Id");
        applyRequestSessionId(req, sessionIdHeader, conversationIdHeader);

        // 헤더로 보완한 세션 ID를 포함해 요청 세션의 접근 권한을 확인한다.
        ResponseEntity<ChatResponseDto> denied = ChatSessionAccessGuard.authorize(
                historyService, req.getSessionId(), username, preResolvedOwnerKey, log);
        if (denied != null) {
            return Mono.just(denied);
        }
        captureChatSettings(req, preResolvedOwnerKey);
        final String jamminiMode = resolveJamminiMode(
                request.getHeader("X-Jammini-Mode"), request.getHeader("X-Brave-Mode"));
        final String guardLevel = request.getHeader("X-Guard-Level");

        // 서버가 승인한 세션의 첨부 선택만 복구한다.

        // MERGE_HOOK:PROJ_AGENT::controller_session_attachment_inject

        // Restore only the server-approved selection after loading the owned session below.

        validateEffectiveBudgetEarly(req);

        final PublicChatAdmissionGuard.Lease admissionLease =
                requireChatAdmission(username, preResolvedOwnerKey);

        if (req.isUseAdaptive()) {
            String ownerHash = AttachmentOwnerIdentity.forActor(username, preResolvedOwnerKey).hash();
            return Mono.defer(() -> adaptiveService.translatePublicChat(
                            req.getMessage(), "ko", "en", ownerHash, req.getModel()))
                    .map(t -> new ChatResponseDto(t, null, "Adaptive-Translator", false)
                            .withAnswerPersistence(ChatResponseDto.AnswerPersistence.EPHEMERAL))
                    .map(body -> ResponseEntity.ok()
                            .header("X-Model-Used", "Adaptive-Translator")
                            .header("X-User", username)
                            .header("Access-Control-Expose-Headers", EXPOSE_HEADERS)
                            .body(body))
                    .doFinally(ignored -> admissionLease.close());
        }

        final String _username = username;
        final String _clientIp = clientIp;
        final String _ownerKey = preResolvedOwnerKey;
        final String _jamminiMode = jamminiMode;
        final String _guardLevel = guardLevel;
        final String _applicationRequestId = firstNonBlank(
                requestIdHeader, MDC.get("x-request-id"), java.util.UUID.randomUUID().toString());
        final String codexWebSearchControl = resolveCodexWebSearchControl(request, req);
        TraceStore.put("web.codex.control", codexWebSearchControl);
        TraceStore.putIfAbsent("requestId", SafeRedactor.hashValueOrPreserve(_applicationRequestId));
        Mono<ResponseEntity<ChatResponseDto>> mono = Mono.fromCallable(
                com.example.lms.infra.exec.ContextPropagation.wrapCallable(() -> {
            TraceStore.putIfAbsent("requestId", SafeRedactor.hashValueOrPreserve(_applicationRequestId));
            if (!admissionLease.startWork()) {
                throw new java.util.concurrent.CancellationException("request_cancelled");
            }
            try {
            ChatResponseDto body = handleChat(
                    req,
                    _username,
                    _clientIp,
                    _ownerKey,
                    _jamminiMode,
                    _guardLevel,
                    _applicationRequestId,
                    new SelectionReplayRequestResolver.Resolved(
                            selectionEntropy, selectionDecisionLedger),
                    "chat", false, codexWebSearchControl, true, false);

            // 정상 응답에 관측된 모델과 세션 정보를 헤더로 반영한다.
            ResponseEntity.BodyBuilder ok = ResponseEntity.ok();
            // 관측 모델이 없고 생성 종료 정보가 없을 때만 기본 모델 헤더를 사용한다.
            String modelHdr = (body.getModelUsed() != null && !body.getModelUsed().isBlank())
                    ? body.getModelUsed()
                    : (body.getGenerationTermination() == null
                            ? settingsService.getAllSettings().getOrDefault(KEY_DEFAULT_MODEL, FALLBACK_MODEL)
                            : null);
            if (modelHdr != null) {
                ok.header("X-Model-Used", modelHdr);
            }
        if (body.getSessionId() != null) {
            ok.header("X-Session-Id", String.valueOf(body.getSessionId()));
        }
            if (body.isRagUsed())
                ok.header("X-RAG-Used", "true");
            ok.header("X-User", username);
            ok.header("Access-Control-Expose-Headers", EXPOSE_HEADERS);
            return ok.body(body);
            } finally {
                admissionLease.finishWork();
            }
        }));
        // Offload the blocking call to a bounded elastic scheduler and attach a common
        // error handler.
        mono = mono.subscribeOn(chatBlockingScheduler)
                .onErrorResume(ex -> {
                    if (ex instanceof AnswerPersistenceException) {
                        return Mono.just(answerPersistenceFailed(req));
                    }
                    if (ex instanceof com.example.lms.llm.ModelSelectionException selection) {
                        return Mono.just(withChatCorrelationHeaders(
                                ResponseEntity.status(HttpStatus.UNPROCESSABLE_ENTITY), req)
                                .body(new ChatResponseDto(selection.userMessage() + " [" + selection.code() + "]",
                                        null, "error-model", false)));
                    }
                    if (ex instanceof java.util.concurrent.CancellationException cancelled) {
                        String reason = "run_active".equals(cancelled.getMessage()) ? "run_active" : "request_cancelled";
                        return Mono.just(withChatCorrelationHeaders(
                                ResponseEntity.status(HttpStatus.CONFLICT), req)
                                .body(new ChatResponseDto(reason, null, "cancelled", false)
                                        .withAnswerPersistence(ChatResponseDto.AnswerPersistence.CANCELLED)));
                    }
                    if (ex instanceof SelectionReplayRequestException selectionFailure) {
                        return Mono.error(selectionFailure);
                    }
                    if (selectionEntropy.mode() == SelectionEntropyMode.REPLAY
                            && ex instanceof SelectionEntropyException selectionFailure) {
                        return Mono.error(SelectionReplayRequestException.from(
                                selectionFailure.reason()));
                    }
                    if (ex instanceof PublicRequestBudgetGuard.Rejection rejection) {
                        return Mono.error(rejection);
                    }
                    if (ex instanceof ChatHistoryService.SessionQuotaExceededException quotaExceeded) {
                        return Mono.error(quotaExceeded);
                    }
                    log.error("[AWX][chat] chat-failed type={} error={}", ex == null ? "unknown" : ex.getClass().getSimpleName(), String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(ex)), String.valueOf(ex).length()));
                    String rawError = ex == null ? null : ex.getMessage();
                    String formatted = String.format("Error: errorHash=%s errorLength=%d", SafeRedactor.hashValue(rawError), rawError == null ? 0 : rawError.length());
                    return Mono.just(withChatCorrelationHeaders(
                            ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR), req)
                            .body(new ChatResponseDto(formatted, null, "error-model", false)));
                });
        // Propagate the client IP in the Reactor context. Downstream components can
        // retrieve this value via Mono.deferContextual if needed.
        return mono
                .doFinally(ignored -> admissionLease.close())
                .contextWrite(Context.of("clientIp", clientIp));
    }

    // ===== streaming chat (SSE) =====
    @PostMapping(value = "/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public Flux<ServerSentEvent<ChatStreamEvent>> chatStream(@RequestBody @Valid ChatRequestDto req,
            @RequestParam(name = "attach", required = false, defaultValue = "false") boolean attach,
            @RequestParam(name = "debug", required = false, defaultValue = "false") boolean debug,
            @AuthenticationPrincipal UserDetails principal,
            HttpServletRequest request) {
        final long controllerStartedNs = System.nanoTime();
        var requestAttrs = org.springframework.web.context.request.RequestContextHolder.getRequestAttributes();
        if (requestAttrs instanceof org.springframework.web.context.request.ServletRequestAttributes sra
                && sra.getResponse() != null) {
            sra.getResponse().setHeader("X-Accel-Buffering", "no");
            sra.getResponse().setHeader("Cache-Control", "no-cache, no-transform");
        }
        if (req == null) {
            return errorFinalFlux("bad_request", null);
        }
        boolean preview = G2BrowserPreviewScope.requested(request, "/api/chat/stream");
        // Capture authority on the request thread. Generation and replay may run on
        // other threads, where SecurityContextHolder is not the subscriber's context.
        final boolean agentWebAuthority = !preview && isAdmin(
                org.springframework.security.core.context.SecurityContextHolder.getContext().getAuthentication());
        final boolean agentWebRequest = agentWebRequestAuthorized(agentWebAuthority);
        final boolean automaticPublicSearch = !preview && !agentWebRequest && isPublicChatBrowser(request);
        final boolean identityDiscoveryAllowed = !preview && !agentWebRequest;
        final boolean observeRag = !preview && "true".equalsIgnoreCase(request.getHeader("X-Awx-Rag-Inspector"));
        final boolean mayReadTraceHtml = !preview && isAdmin(
                org.springframework.security.core.context.SecurityContextHolder.getContext().getAuthentication())
                && (debug || exposeTrace);
        SelectionReplayRequestResolver.Resolved selectionState =
                preview ? SelectionReplayRequestResolver.Resolved.standard() : resolveSelectionReplayRequest(request);
        final SelectionEntropy selectionEntropy = selectionState.entropy();
        final SelectionDecisionLedger selectionDecisionLedger = selectionState.ledger();
        final String clientOwnerKey;
        final String preResolvedOwnerKey;
        final String jamminiMode;
        final String guardLevel;
        try {
            publicRequestBudgetGuard.validateChatForStream(req, attach);
            clientOwnerKey = ownerKeyResolver.ownerKey();
            preResolvedOwnerKey = preview ? G2BrowserPreviewScope.ownerKey(clientOwnerKey) : clientOwnerKey;
            if (preview) req.setUseRag(false);
            if (!attach) {
                captureChatSettings(req, preResolvedOwnerKey);
                validateEffectiveBudgetEarly(req, !preview, automaticPublicSearch);
            }
            jamminiMode = resolveJamminiMode(
                    request.getHeader("X-Jammini-Mode"), request.getHeader("X-Brave-Mode"));
            guardLevel = request.getHeader("X-Guard-Level");
            if (!attach) {
                validateProjectedBudgetBeforeStream(req, jamminiMode, guardLevel, !preview, identityDiscoveryAllowed,
                        automaticPublicSearch);
            }
        } catch (PublicRequestBudgetGuard.Rejection rejection) {
            request.setAttribute("chat.admission.neverDispatched", Boolean.TRUE);
            throw rejection;
        }
        String admissionUser = (principal != null) ? principal.getUsername() : "anonymousUser";
        String username = preview ? "anonymousUser" : admissionUser;
        // Capture the client IP early to avoid IllegalStateException when running on
        // non-request threads. Prefer the X-Forwarded-For header when present.
        String clientIp;
        try {
            String xff = request.getHeader("X-Forwarded-For");
            if (xff != null && !xff.isBlank()) {
                clientIp = xff.split(",")[0].trim();
            } else {
                clientIp = request.getRemoteAddr();
            }
        } catch (Exception e) {
            clientIp = "unknown";
            logSuppressed("stream.clientIp");
        }

        // 세션과 스트림 재접속을 구분하는 요청 헤더를 읽는다.
        final String sessionIdHeader = request.getHeader("X-Session-Id");
        final String conversationIdHeader = request.getHeader("X-Conversation-Id");
        final String requestIdHeader = request.getHeader("X-Request-Id");
        final String runTokenHeader = request.getHeader("X-Chat-Run-Token");
        final String runAckRequiredHeader = request.getHeader("X-Chat-Run-Ack-Required");
        final java.util.function.Consumer<Object> requestCompletion = ChatGenerationAdmissionFilter.completion(request);
        final boolean clientAckRequired = "1".equals(runAckRequiredHeader)
                || Boolean.parseBoolean(runAckRequiredHeader);
        applyRequestSessionId(req, sessionIdHeader, conversationIdHeader);

        // Keep malformed exact-attach requests neutral before authorization so a
        // missing token cannot distinguish a foreign session from a missing one.
        if (attach && (req.getSessionId() == null
                || runTokenHeader == null
                || runTokenHeader.isBlank())) {
            return errorFinalFlux("run_not_found_or_replaced", req.getSessionId());
        }

        ResponseEntity<ChatResponseDto> denied = ChatSessionAccessGuard.authorize(
                historyService, req.getSessionId(), username, preResolvedOwnerKey, log);
        if (denied != null) {
            return errorFinalFlux(attach ? "run_not_found_or_replaced" : "session_forbidden",
                    req.getSessionId());
        }
        // 세션 소유권 확인 뒤 기존 실행 스트림에 재접속한다.
        // Attach is an exact, read-only replay operation. It never starts generation.
        if (attach) {
            if (runRegistry == null) {
                return errorFinalFlux("run_registry_unavailable", req.getSessionId());
            }
            long attachAfterSeq = resolveAttachAfterSeq(
                    request.getHeader("Last-Event-ID"), request.getParameter("afterSeq"));
            if (attachAfterSeq < 0L) {
                return errorFinalFlux("invalid_attach_cursor", req.getSessionId());
            }
            return runRegistry.attachInteractiveExact(req.getSessionId(), runTokenHeader, attachAfterSeq)
                    .map(events -> events.map(event -> projectTraceForSubscriber(event, mayReadTraceHtml)))
                    .orElseGet(() -> errorFinalFlux("run_not_found_or_replaced", req.getSessionId()));
        }
        final PublicChatAdmissionGuard.Lease admissionLease =
                requireChatAdmission(admissionUser, clientOwnerKey);
        final AtomicBoolean admissionTransferredToWorker = new AtomicBoolean(false);
        final AtomicReference<ChatRunRegistry.WorkerLifecycle> pendingWorkerLifecycle = new AtomicReference<>();
        final AtomicBoolean workerSubscriptionTerminated = new AtomicBoolean(false);
        final Runnable cancelWorkerBeforeStart = () -> {
            workerSubscriptionTerminated.set(true);
            ChatRunRegistry.WorkerLifecycle pending = pendingWorkerLifecycle.get();
            if (pending != null) pending.cancelBeforeStart();
        };
        try {
        bindAttachmentOwnerIfPresent(req, username, preResolvedOwnerKey);
        final String receiptKeyHash = requestReceiptKeyHash(request);
        final String receiptOwnerHash = AttachmentOwnerIdentity.forActor(username, preResolvedOwnerKey).hash();
        final AtomicReference<ChatRunRegistry.BeginResult> initialRun = new AtomicReference<>();
        if (req.getSessionId() != null && runRegistry != null) {
            ChatRunRegistry.BeginResult started;
            try {
                started = runRegistry.beginOrJoin(req.getSessionId());
            } catch (ResponseStatusException failure) {
                if (failure.getStatusCode().value() != HttpStatus.CONFLICT.value()
                        || !"run_active".equals(failure.getReason())) {
                    throw failure;
                }
                return rejectActiveStreamBeforeDispatch(request, req.getSessionId());
            }
            if (!started.owner()) {
                return started.retryableConflict() ? rejectActiveStreamBeforeDispatch(request, req.getSessionId())
                        : errorFinalFlux("run_active", req.getSessionId());
            }
            if (receiptKeyHash != null) runRegistry.bindRequestReceipt(started.context(), receiptOwnerHash, receiptKeyHash);
            initialRun.set(started);
            pendingWorkerLifecycle.set(runRegistry.workerLifecycle(started.context()));
        }
        final var priorWebEvidence = initialRun.get() == null ? java.util.List.<dev.langchain4j.rag.content.Content>of()
                : java.util.Optional.ofNullable(runRegistry.priorWebEvidence(initialRun.get().context(),
                        AttachmentOwnerIdentity.forActor(username, preResolvedOwnerKey).hash())).orElseGet(java.util.List::of);
        // Use a bounded replay sink so that early emissions are not lost when the
        // HTTP layer subscribes a few milliseconds later ("zero-subscriber" race),
        // and to avoid silent token/event drops under bursty emission.
        //
        // This sink fan-outs to both:
        //  - the client SSE subscriber (returned Flux)
        //  - an internal bridge subscriber (to feed ChatRunRegistry for resume/attach)
        Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink = Sinks.many()
                .replay()
                .limit(4096);

        // Holder for the computed session key so that it can be referenced in finally
        final String[] currentSessionKeyHolder = new String[1];
        // Track current session id to allow cancellation propagation
        final AtomicReference<Long> currentSessionId = new AtomicReference<>(req.getSessionId());

        // Reference to the per-session replay sink. Once the session is
        // initialised the sink is obtained from the ChatRunRegistry. This
        // reference allows completion handlers (e.g. onComplete, onCancel)
        // to emit final events or mark the run as done/cancelled.
        final AtomicReference<ChatRunExecutionContext> runContextRef = new AtomicReference<>(
                initialRun.get() == null ? null : initialRun.get().context());
        final AtomicReference<Disposable> runWorkerRef = new AtomicReference<>();
        final AtomicBoolean replayBridgeInstalled = new AtomicBoolean(false);
        final AtomicBoolean clientDetached = new AtomicBoolean(false);
        // 세션 디버그 증거: 워커 finally/외부 catch 어느 경로든 한 번만 기록.
        final AtomicBoolean sessionTraceOnce = new AtomicBoolean(false);
        final AtomicReference<String> streamOutcomeRef = new AtomicReference<>();
        final AtomicReference<String> streamModelRef = new AtomicReference<>();
        final AtomicReference<java.util.Map<String, Object>> streamTraceMetaRef = new AtomicReference<>();
        // 취소/디태치가 아닌 모든 종료 경로가 error -> final 쌍을 정확히 1회 내도록 하는 단일 가드.
        final AtomicBoolean terminalEmitted = new AtomicBoolean(false);
        final AtomicReference<java.util.function.BooleanSupplier> terminalDraftAllowed =
                new AtomicReference<>(() -> false);
        final java.util.function.BiConsumer<String, Boolean> emitTerminalOnce = (reasonCode, errorAlreadyEmitted) -> {
            if (!terminalEmitted.compareAndSet(false, true)) {
                return;
            }
            try {
                if (!Boolean.TRUE.equals(errorAlreadyEmitted)) {
                    sink.tryEmitNext(sse(ChatStreamEvent.error(reasonCode)));
                }
                sink.tryEmitNext(sse(ChatStreamEvent.doneWithAnswer(
                        "", streamModelRef.get(), false, currentSessionId.get(), null, null,
                        LearningContextMetadata.empty(), List.of(), null)));
            } catch (Throwable ignore) {
                logSuppressed("stream.terminal.once");
            }
        };
        final ChatRunRegistry.InteractiveClient interactiveClient = runRegistry.interactiveClient();
        if (runContextRef.get() != null) interactiveClient.bind(runContextRef.get());
        // Capture local variables for use within lambda; lambda parameters must be
        // final or effectively final
        final String _username = username;
        final String _clientIp = clientIp;
        final String _jamminiMode = jamminiMode;
        final String _guardLevel = guardLevel;

        // Capture correlation identifiers from the request thread.
        final String __codexWebSearchControl = resolveCodexWebSearchControl(request, req);
        final boolean codexRouteAdmitted = isRealAdmin(principal)
                || ChatGptOAuthRegistration.isRoute(req.getModel()) || automaticPublicSearch;
        TraceStore.put("web.codex.control", __codexWebSearchControl);
        final String __capturedSid = firstNonBlank(MDC.get("sid"), MDC.get("sessionId"), sessionIdHeader, conversationIdHeader);
        String __tmpTrace = firstNonBlank(MDC.get("traceId"), MDC.get("trace"), requestIdHeader);
        if (__tmpTrace == null || __tmpTrace.isBlank()) {
            __tmpTrace = java.util.UUID.randomUUID().toString();
        }
        final String __capturedTrace = __tmpTrace;
        final String __capturedRequestId = firstNonBlank(MDC.get("x-request-id"), requestIdHeader, __capturedTrace);
        final boolean __capturedDbgSearch = SearchTraceConsoleLogger.isRequestEnabled();
        final String __capturedDbgSrc = MDC.get("dbgSearchSrc");
        final String __capturedDbgEngines = MDC.get("dbgSearchBoostEngines");

        final String __httpMethod = request.getMethod();
        final String __httpPath = request.getRequestURI();
        final String __httpQuery = request.getQueryString();
        final String __httpUa = request.getHeader("User-Agent");
        final com.abandonware.ai.addons.budget.TimeBudget __capturedBudget =
                runRegistry == null ? com.abandonware.ai.addons.budget.TimeBudgetContext.get() : null;
        final com.example.lms.guard.rulebreak.RuleBreakContextSnapshot __capturedRuleBreak =
                com.example.lms.guard.rulebreak.RuleBreakContextSnapshot.capture();
        final Object __capturedBodyBytesValue = TraceStore.get("public.request.budget.bodyBytes");
        final Long __capturedBodyBytes = __capturedBodyBytesValue instanceof Number number
                ? Math.max(0L, number.longValue())
                : null;
        final long __streamStartedNs = System.nanoTime();
        try {
            Long remainingMs = __capturedBudget == null ? null : __capturedBudget.remainingMillis();
            ChatStreamEvent.StatusSignal startedSignal = ChatStreamEvent.StatusSignal.of(
                    "stream", "started", "stream started", remainingMs, 0L, false);
            sink.tryEmitNext(sse(ChatStreamEvent.status(startedSignal)));
            sink.tryEmitNext(sse(ChatStreamEvent.transformer(
                    ChatStreamSignalBuilder.buildTransformerBlocks(
                            java.util.Map.of(), startedSignal, null, null, null, null))));
        } catch (Throwable ignore) {
            logSuppressed("stream.status.started");
        }
        final ChatRunRegistry.WorkerLifecycle initialWorkerLifecycle = pendingWorkerLifecycle.get();
        Disposable d = Mono.fromRunnable(() -> {
            if (!admissionLease.startWork()) {
                emitTerminalOnce.accept("run_active", false);
                sink.tryEmitComplete();
                return;
            }
            final java.util.List<ChatRunRegistry.WorkerLifecycle> enteredWorkerLifecycles = new java.util.ArrayList<>();
            try {
                // P01_STREAM_ENTER_BEGIN: only this actual worker thread may enter.
                if (initialWorkerLifecycle != null) {
                    if (workerSubscriptionTerminated.get()) initialWorkerLifecycle.cancelBeforeStart();
                    if (!initialWorkerLifecycle.enter()) {
                        emitTerminalOnce.accept("request_cancelled", false);
                        sink.tryEmitComplete();
                        return;
                    }
                    enteredWorkerLifecycles.add(initialWorkerLifecycle);
                }
                // P01_STREAM_ENTER_END
            try (var __ruleBreakScope = __capturedRuleBreak.bind()) {
            ChatRunExecutionContext.Scope runScope = null;
            try {
                if (__capturedBudget != null) {
                    com.abandonware.ai.addons.budget.TimeBudgetContext.set(__capturedBudget);
                } else {
                    // The fully received request has an independently owned run.
                    com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
                }
            // SSE 작업 스레드에 요청의 추적 문맥을 연결한다.
            try (TraceContext __tc = attachStreamTraceContext(__capturedSid, __capturedTrace)) {
                try {
                    if (__capturedRequestId != null && !__capturedRequestId.isBlank()) {
                        MDC.put("x-request-id", __capturedRequestId);
                    }
                    if (__capturedDbgSearch) {
                        MDC.put("dbgSearch", "1");
                        if (__capturedDbgSrc != null && !__capturedDbgSrc.isBlank()) {
                            MDC.put("dbgSearchSrc", __capturedDbgSrc);
                        }
                        if (__capturedDbgEngines != null && !__capturedDbgEngines.isBlank()) {
                            MDC.put("dbgSearchBoostEngines", __capturedDbgEngines);
                        }
                    } else {
                        MDC.remove("dbgSearch");
                        MDC.remove("dbgSearchSrc");
                        MDC.remove("dbgSearchBoostEngines");
                    }
                } catch (Throwable ignore) {
                    logSuppressed("stream.mdc.rehydrate");
                }

                traceClear("stream.trace.clear");
                TraceStore.put("web.codex.control", __codexWebSearchControl);
                log.info("[plan9-request-phase] phase=controller count=1 requestHash={} atEpochMs={}",
                        SafeRedactor.hashValueOrPreserve(__capturedRequestId), System.currentTimeMillis());

                if (__capturedBodyBytes != null) {
                    tracePutIfAbsent("public.request.budget.bodyBytes", __capturedBodyBytes);
                }
                // Rehydrate a minimal envelope so background breadcrumbs can be correlated.
                tracePutIfAbsent("trace.id", SafeRedactor.hashValue(__capturedTrace));
                tracePutIfAbsent("requestId", SafeRedactor.hashValueOrPreserve(__capturedRequestId));
                if (__capturedSid != null && !__capturedSid.isBlank()) tracePutIfAbsent("sid", SafeRedactor.hashValue(__capturedSid));
                if (__httpMethod != null && !__httpMethod.isBlank()) tracePutIfAbsent("http.method", __httpMethod);
                if (__httpPath != null && !__httpPath.isBlank()) tracePutIfAbsent("http.path", SafeRedactor.diagnosticValue("http.path", __httpPath));
                if (__httpQuery != null && !__httpQuery.isBlank()) tracePutIfAbsent("http.query", SafeRedactor.diagnosticValue("http.query", __httpQuery));
                if (__httpUa != null && !__httpUa.isBlank()) tracePutIfAbsent("http.ua", SafeRedactor.diagnosticValue("http.ua", __httpUa));
                com.example.lms.debug.DebugEventTracePromotionService.seedRequestedExternalEvidenceLanes(req.getMessage());
            GuardContext gctx = GuardContext.defaultContext();
            attachSelectionState(gctx, selectionEntropy, selectionDecisionLedger);
            if (_jamminiMode != null && !_jamminiMode.isBlank()) {
                gctx.setHeaderMode(_jamminiMode);
                gctx.setMode(_jamminiMode);
                gctx.setPlanId(_jamminiMode);
                if ("S1".equalsIgnoreCase(_jamminiMode) || "safe".equalsIgnoreCase(_jamminiMode)) {
                    gctx.setMemoryProfile("MEMORY");
                } else if ("S2".equalsIgnoreCase(_jamminiMode)
                        || "brave".equalsIgnoreCase(_jamminiMode)
                        || "free".equalsIgnoreCase(_jamminiMode)
                        || "zero_break".equalsIgnoreCase(_jamminiMode)) {
                    gctx.setMemoryProfile("NONE");
                }
            }
            if (_guardLevel != null && !_guardLevel.isBlank()) {
                gctx.setGuardLevel(_guardLevel);
            }
            if (req != null && req.getMessage() != null) {
                gctx.setEntityQueryFromQuestion(req.getMessage());
				// UAW: propagate raw user query for downstream orchestration/unmasking/autolearn hooks
				gctx.setUserQuery(req.getMessage());
            }
            GuardContextHolder.set(gctx);
            String requestTimelineId = null;
            try {

                // [PATCH] Load the session first so stored sessionMeta participates in the
                // effective request: request > session > global > default. Previously the
                // meta merge ran after mergeWithSettings, so restored values never reached
                // the DTO actually used by workflow/prompt assembly.
                ChatSession priorSession = (req.getSessionId() == null)
                        ? null
                        : historyService.getSessionForRequest(req.getSessionId());
                restoreAttachmentSelection(req,priorSession,_username,preResolvedOwnerKey);
                java.util.Map<String, Object> sessionMeta = (priorSession == null)
                        ? null
                        : mergeSessionMetaIntoRequest(priorSession, req);
                ChatRequestDto dto = mergeForChatSurface(req, automaticPublicSearch, priorSession, _username,
                        preResolvedOwnerKey);
                propagateAlwaysSearchNaverBrave(dto, gctx);
                com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(dto.getExecutionMode());
                publicRequestBudgetGuard.validateChatEffective(dto);
                final boolean __hasAttachments = hasAttachments(dto);
                final boolean __localSocialReply = com.example.lms.service.NoEvidenceChatFallback.isLocalSocialReplyRequest(dto);
                final var priorRequest = priorEvidenceRequest(dto, priorWebEvidence, automaticPublicSearch);
                final boolean __localPriorWebRecap = priorRequest != dto || ChatWorkflow.isLocalPriorWebEvidenceRequest(dto);
                final boolean __reusePriorWeb = priorSession != null
                        && ChatWorkflow.hasReusablePriorWebEvidence(priorWebEvidence, priorRequest);
                final boolean __looksLikeAttachmentQ =
                        ChatAttachmentQuestionDetector.looksLikeAttachmentQuestion(dto.getMessage());

                // [PATCH] Streaming path should also apply sensitive-topic overrides (fail-soft)
                try {
                    if (sensitiveTopicDetector != null) {
                        sensitiveTopicDetector.applyTo(gctx, dto);
                    }
                } catch (Exception e) {
                    log.debug("[SensitiveTopicDetector] applyTo failed in chatStream: {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(e)), String.valueOf(e).length()));
                }

                // DROP: apply plan selection + guard hints BEFORE web prefetch/search.
                PlanHints __planHints = null;
                boolean __allowWebCap = true;
                boolean __allowRagCap = true;
                try {
                    AnswerMode __am = AnswerMode.fromString(dto.getMode());
                    QueryDomain __qd = (gctx != null && gctx.isSensitiveTopic()) ? QueryDomain.SENSITIVE : QueryDomain.GENERAL;
                    if (workflowOrchestrator != null && !__localSocialReply) {
                        boolean autoDefaultPlan = (_jamminiMode == null || _jamminiMode.isBlank()
                                || "S1".equalsIgnoreCase(_jamminiMode))
                                && !Boolean.TRUE.equals(dto.getOfficialSourcesOnly())
                                && !org.springframework.util.StringUtils.hasText(dto.getDomainProfile());
                        TraceStore.putInternal("chat.plan.autoSelectedDefault", autoDefaultPlan);
                        boolean identityDiscovery = identityDiscoveryAllowed
                                && prefersAutomaticIdentityPlan(dto, __am, __hasAttachments, _jamminiMode, _guardLevel);
                        workflowOrchestrator.ensurePlanSelected(
                                gctx, __am, __qd, dto.getMessage(), __hasAttachments, identityDiscovery);
                    }
                    if (!__localSocialReply && planHintApplier != null && gctx != null && gctx.getPlanId() != null) {
                        __planHints = planHintApplier.load(gctx.getPlanId());
                        planHintApplier.applyToGuardContext(__planHints, gctx);
                    }
                    __allowWebCap = (__planHints == null || __planHints.allowWeb() != Boolean.FALSE);
                    __allowRagCap = (__planHints == null || __planHints.allowRag() != Boolean.FALSE);
                    TraceStore.put("plan.id.preSearch", (gctx == null ? null : gctx.getPlanId()));
                    TraceStore.put("plan.allowWeb.cap", __allowWebCap);
                    TraceStore.put("plan.allowRag.cap", __allowRagCap);
                } catch (Exception ignorePlan) {
                    logSuppressed("plan.preSearch.stream");
                }


                // Compose the message for the call by prepending extracted attachment texts.
                // When a
                // user uploads files and explicitly asks about them (determined via the
                // heuristic),
                // the web search is disabled to avoid leaking the query to external providers.
                // attachments.inline.legacy-prepend-enabled is deprecated/no-op. Attachment evidence
                // flows through ChatWorkflow -> PromptContext.localDocs -> PromptBuilder.build(ctx).
                // Determine the final value of useWebSearch after considering attachments.
                // Explicit true
                // values are honoured when no attachment context question is detected. Null is
                // treated as false.
                boolean __reqUseWeb = Boolean.TRUE.equals(dto.isUseWebSearch());
                final boolean __directDebugAnswer =
                        AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(dto.getMessage());
                final boolean __directLiteralAnswer =
                        ChatWorkflow.isDirectLiteralAnswerRequest(dto.getMessage());
                final boolean __directUiModeStatusAnswer =
                        ChatWorkflow.isCurrentModeStatusRequest(dto.getMessage());
                final boolean __directSupabaseOperationalJudgment =
                        ChatWorkflow.isSupabaseOperationalJudgmentRequest(dto.getMessage());
                boolean mixedAttachmentResearch = requestsAttachmentCorroboration(dto, __hasAttachments);
                boolean __finalUseWeb = __reqUseWeb && (!__hasAttachments || !__looksLikeAttachmentQ
                        || mixedAttachmentResearch);
                __finalUseWeb = __finalUseWeb && (!__localSocialReply || automaticPublicSearch) && !__directDebugAnswer;
                __finalUseWeb = __finalUseWeb && !__directLiteralAnswer;
                __finalUseWeb = __finalUseWeb && !__directUiModeStatusAnswer;
                __finalUseWeb = __finalUseWeb && !__directSupabaseOperationalJudgment;
                // Plan cap: allowWeb/allowRag (applied before prefetch/search)
                __finalUseWeb = __finalUseWeb && __allowWebCap;
                if (priorSession != null && ChatWorkflow.isSessionMaterialRecall(req)
                        && ChatWorkflow.isSessionMaterialRecall(dto)) {
                    __finalUseWeb = false;
                    TraceStore.putInternal("retrieval.ownedSessionMaterialRecall", priorSession.getId());
                }
                if (automaticPublicSearch || mixedAttachmentResearch) {
                    __finalUseWeb = __finalUseWeb && publicWebAllowed(dto, gctx);
                }
                final boolean __finalUseRag = !__localSocialReply && __allowRagCap
                        && Boolean.TRUE.equals(dto.isUseRag())
                        && !__directDebugAnswer
                        && !__directLiteralAnswer
                        && !__directUiModeStatusAnswer
                        && !__directSupabaseOperationalJudgment;
                final boolean __workflowUseWeb = __directUiModeStatusAnswer ? __reqUseWeb : __finalUseWeb;
                final boolean __workflowUseRag = __directUiModeStatusAnswer ? Boolean.TRUE.equals(dto.isUseRag()) : __finalUseRag;

                publicRequestBudgetGuard.validateChatProjected(
                        dto,
                        __planHints,
                        gctx == null ? null : gctx.getPlanId(),
                        __workflowUseWeb,
                        __workflowUseRag);

                // 세션 ID가 없는 요청에서 새 세션을 시작한다.
                boolean sessionCreated = req.getSessionId() == null;
                ChatSession session = (req.getSessionId() == null)
                        ? historyService
                                .startNewSession(dto.getMessage(), _username, _clientIp, preResolvedOwnerKey,
                                        dto.getMemoryProfile())
                                .orElseThrow(() -> new IllegalStateException("session creation failed"))
                        : priorSession;
                if (session == null && req.getSessionId() != null) {
                    traceSessionNotFound(req.getSessionId());
                    session = historyService
                            .startNewSession(dto.getMessage(), _username, _clientIp, preResolvedOwnerKey,
                                    dto.getMemoryProfile())
                            .orElseThrow(() -> new IllegalStateException("session recovery failed"));
                    sessionCreated = true;
                }
                if (sessionMeta == null) {
                    // Session metadata records explicit choices, leaving omitted settings inheritable.
                    sessionMeta = mergeSessionMetaIntoRequest(session, req);
                }
                try {
                    session.setSessionMeta(objectMapper.writeValueAsString(sessionMeta));
                    historyService.updateSessionMeta(session.getId(), sessionMeta);
                } catch (Exception e) {
                    log.warn("Failed to persist stream session_meta for session {}: {}",
                            SafeRedactor.hashValue(String.valueOf(session.getId())), errorSummary(e));
                }

                // Associate explicitly selected uploads with new or existing owned sessions.
                // Without this association the
                // AttachmentContextHandler (which relies on findBySession) will not
                // return uploaded documents.
                boolean attachmentBound = false;
                try {
                    TraceStore.put("attachment.bind.sessionCreated", sessionCreated);
                    TraceStore.put("attachment.bind.attempted", false);
                    TraceStore.put("attachment.bind.count", __hasAttachments ? req.getAttachmentIds().size() : 0);
                    if (__hasAttachments
                            && session != null && session.getId() != null) {
                        TraceStore.put("attachment.bind.attempted", true);
                        attachmentBound = attachmentService.attachToSession(
                                String.valueOf(session.getId()),
                                req.getAttachmentIds(),
                                AttachmentOwnerIdentity.forActor(_username, preResolvedOwnerKey));
                        TraceStore.put("attachment.bind.applied", attachmentBound);
                    }
                } catch (Exception ex) {
                    TraceStore.put("attachment.bind.applied", false);
                    TraceStore.put("attachment.bind.reason", "bind_exception");
                    logSuppressed("stream.attachmentBind");
                    log.debug("Failed to attach uploaded files to session (SSE): {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(ex)), String.valueOf(ex).length()));
                } finally {
                    if (__hasAttachments && traceBundleEvents != null) {
                        try {
                            traceBundleEvents.emit(
                                    com.example.lms.debug.DebugProbeType.GENERIC,
                                    com.example.lms.debug.DebugEventLevel.INFO,
                                    "attachment.bind", "Attachment session binding evaluated",
                                    "ChatApiController.stream.attachments",
                                    java.util.Map.of("attachmentIdCount", req.getAttachmentIds().size(),
                                            "attachment.bind.sessionCreated", sessionCreated,
                                            "attachment.bind.attempted", Boolean.TRUE.equals(TraceStore.get("attachment.bind.attempted")),
                                            "attachment.bind.applied", Boolean.TRUE.equals(TraceStore.get("attachment.bind.applied")),
                                            "attachment.bind.reason", java.util.Objects.toString(
                                                    TraceStore.get("attachment.bind.reason"), "not_attempted")), null);
                        } catch (Exception ignored) {
                            // Diagnostic failure does not alter attachment authorization or generation.
                            log.debug("attachment.bind debug-event emit suppressed", ignored);
                        }
                    }
                }
                // Propagate real session id so that it can be cancelled later
                if (session != null && session.getId() != null) {
                    currentSessionId.set(session.getId());
                }
                // Initialise the replay sink and bridge events
                if (session != null && session.getId() != null) {
                    ChatRunRegistry.BeginResult started = initialRun.get();
                    if (started != null && !started.context().belongsToSession(session.getId())) {
                        // Session recovery created a different canonical ID. Retire the
                        // unexposed old-ID claim and bind execution only to the real session.
                        runRegistry.markDone(started.context());
                        runContextRef.compareAndSet(started.context(), null);
                        started = null;
                    }
                    if (started == null) {
                        started = runRegistry.beginOrJoin(session.getId());
                    }
                    if (!started.owner()) {
                        sink.tryEmitNext(sse(ChatStreamEvent.error("run_active")));
                        emitTerminalOnce.accept("run_active", true);
                        return;
                    }
                    ChatRunExecutionContext runContext = started.context();
                    // P01_STREAM_OWNER_BEGIN: retain every entered exact handle until this worker exits.
                    ChatRunRegistry.WorkerLifecycle exactWorkerLifecycle = initialRun.get() != null
                            && initialRun.get().context().sameRun(runContext)
                            ? initialWorkerLifecycle : runRegistry.workerLifecycle(runContext);
                    pendingWorkerLifecycle.set(exactWorkerLifecycle);
                    if (exactWorkerLifecycle != null && !enteredWorkerLifecycles.contains(exactWorkerLifecycle)) {
                        if (workerSubscriptionTerminated.get()) exactWorkerLifecycle.cancelBeforeStart();
                        if (!exactWorkerLifecycle.enter()) {
                            throw new java.util.concurrent.CancellationException("request_cancelled");
                        }
                        enteredWorkerLifecycles.add(exactWorkerLifecycle);
                    }
                    // P01_STREAM_OWNER_END
                    runRegistry.priorWebEvidence(runContext, AttachmentOwnerIdentity.forActor(_username, preResolvedOwnerKey).hash());
                    if (receiptKeyHash != null) runRegistry.bindRequestReceipt(runContext, receiptOwnerHash, receiptKeyHash);
                    runContextRef.set(runContext);
                    Disposable workerHandle = runWorkerRef.get();
                    if (workerHandle != null) {
                        runContext.registerCancellationHandle(workerHandle);
                    }
                    if (shouldRequireChatOAuth(req, dto, true)) {
                        runContext.requireChatOAuth(
                                AttachmentOwnerIdentity.forActor(_username, preResolvedOwnerKey).hash(), dto.getModel());
                        if (!preview && !"off".equals(__codexWebSearchControl) && codexRouteAdmitted) {
                            runContext.allowCodexSearch(code -> sink.tryEmitNext(sse(ChatStreamEvent.status(
                                    ChatStreamEvent.StatusSignal.of("web", code, code, null, null, false)))));
                        }
                    }
                    runContext.setCodexWebSearchControl(__codexWebSearchControl);
                    runScope = ChatRunExecutionContext.bind(runContext);
                    runContext.observeExecutionEvents(signal ->
                            emitStampedSse(sink, runContext, ChatStreamEvent.executionEvent(signal), false));
                    if (!preview) {
                        Map<String, Long> searchOperations = new HashMap<>();
                        runContext.observeRagStages(signal ->
                                emitObservedRagStage(sink, runContext, signal, observeRag, searchOperations));
                    }
                    interactiveClient.bind(runContext);
                    if (runContext.isCancellationRequested()) {
                        emitPreAcknowledgementCancellation(
                                sink,
                                runContext,
                                selectionEntropy,
                                selectionDecisionLedger,
                                __capturedBudget,
                                __streamStartedNs);
                        return;
                    }
                    // Bridge all producer events to this exact run's replay buffer.
                    sink.asFlux().subscribe(event -> {
                        try {
                            runRegistry.emit(runContext, event);
                        } catch (Throwable ignore) {
                            logSuppressed("stream.runSink.forward");
                        }
                    }, err -> {
                        // Propagate an error event into the replay sink. Any downstream
                        // subscribers will receive this before the run is marked done.
                        try {
                            // Use String.format to build the error message instead of concatenation
                            String errMsg = String.format("Chat stream failed errorHash=%s errorLength=%d", SafeRedactor.hashValue(err == null ? null : err.getMessage()), err == null || err.getMessage() == null ? 0 : err.getMessage().length());
                            runRegistry.emit(runContext, sse(ChatStreamEvent.error(errMsg)));
                        } catch (Throwable ignore) {
                            logSuppressed("stream.runSink.error");
                        }
                    }, () -> {
                        // When the unicast sink completes, mark this run as done. This
                        // allows subsequent attach attempts to replay the completed
                        // conversation without spawning a new generation.
                        runRegistry.markDone(runContext);
                    });
                    replayBridgeInstalled.set(true);
                }

                // 등록할 SSE 스트림의 세션 키를 정규화한다.
                String sessionKey;
                if (session != null && session.getId() != null) {
                    String s = String.valueOf(session.getId());
                    // Use String.format instead of string concatenation to build the session key
                    sessionKey = s.startsWith("chat-") ? s : (s.matches("\\d+") ? String.format("chat-%s", s) : s);
                } else {
                    sessionKey = java.util.UUID.randomUUID().toString();
                }
                // store for later cleanup
                currentSessionKeyHolder[0] = sessionKey;
                ChatRunExecutionContext emitterRunContext = runContextRef.get();
                try {
                    if (emitterRunContext != null && chatStreamEmitter != null) {
                        if (!chatStreamEmitter.registerSink(emitterRunContext, sink)) {
                            throw new IllegalStateException("exact run producer registration rejected");
                        }
                    } else if (emitterRunContext == null && chatStreamEmitter != null) {
                        chatStreamEmitter.registerSink(sessionKey, sink);
                    }
                } catch (Throwable t) {
                    log.debug("Failed to register SSE sink: {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(t)), String.valueOf(t).length()));
                    if (emitterRunContext != null) {
                        throw new IllegalStateException("exact run producer registration failed", t);
                    }
                }


                // [PATCH] Update breadcrumbs to the resolved session id and emit it early.
                try {
                    if (sessionKey != null && !sessionKey.isBlank()) {
                        try {
                            org.slf4j.MDC.put("sid", sessionKey);
                            org.slf4j.MDC.put("sessionId", sessionKey);
                        } catch (Throwable ignoreMdc) {
                            logSuppressed("stream.sessionBreadcrumb.mdc");
                        }
                        try {
                            com.example.lms.search.TraceStore.put("sid", SafeRedactor.hashValue(sessionKey));
                        } catch (Throwable ignoreTrace) {
                            logSuppressed("stream.sessionBreadcrumb.trace");
                        }
                    }
                } catch (Exception ignore) {
                    logSuppressed("stream.sessionBreadcrumb.outer");
                }

                // A Stop triggered by the session frame can immediately persist its marker.
                ChatRunExecutionContext questionRun = runContextRef.get();
                if (questionRun != null && questionRun.isCancellationRequested()) return;
                final Long persistedUserMessageId = sessionCreated ? session.getInitialUserMessageId()
                        : historyService.appendMessageReturningId(session.getId(), "user", dto.getMessage());
                if (questionRun != null) questionRun.bindPersistedUserMessage(persistedUserMessageId);

                // Emit session id early so SSE clients can persist it even if the stream is interrupted.
                try {
                    if (session != null && session.getId() != null) {
                        ChatRunExecutionContext runContext = runContextRef.get();
                        ChatStreamEvent sessionEvent = ChatStreamEvent.sessionReady(
                                session.getId(),
                                runContext == null ? null : runContext.clientToken(),
                                ChatStreamSignalBuilder.buildTraceSignal(
                                        java.util.Map.of(), __capturedTrace, __capturedRequestId, null))
                                .withExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                                        "TASK_STARTED", "STARTED", "chat:turn", null, null, null,
                                        System.currentTimeMillis(), null, null, "session_ready",
                                        null, null, null));
                        emitStampedSse(sink, runContext, sessionEvent, false);
                    }
                } catch (Exception ignore) {
                    logSuppressed("stream.sessionReady");
                }

                if (clientAckRequired) {
                    ChatRunExecutionContext acknowledgedRun = runContextRef.get();
                    boolean acknowledged = acknowledgedRun != null
                            && !clientDetached.get()
                            && acknowledgedRun.awaitClientAcknowledgement(CHAT_RUN_CLIENT_ACK_TIMEOUT_MILLIS);
                    if (acknowledgedRun != null && acknowledgedRun.isCancellationRequested()) return;
                    if (!acknowledged) {
                        TraceStore.put("chat.sse.ackWaitExpired", true);
                        log.info("[AWX] timeoutSource=ChatApiController.clientAckWait phase=transport_delivery runHash={} action=preserve_run",
                                acknowledgedRun == null ? "not_observed" : acknowledgedRun.redactedRunIdentity());
                    }
                }

                writeSelectionEntropyProjection(
                        selectionEntropy, selectionDecisionLedger, false);
                emitSelectionEntropy(sink);

                final boolean priorSourceQuery = !preview && !__hasAttachments && ChatWorkflow.canReadPreviousTurn(dto)
                        && runContextRef.get() != null && runContextRef.get().belongsToSession(session.getId())
                        && com.example.lms.gptsearch.decision.ConstraintRoutingResolver
                                .asksForPreviousAnswerSources(dto.getMessage());

                //
                // Run lightweight chain (location intercept / attachment context / image
                // grounding)
                try {
                    String userId = !preview && principal != null ? principal.getUsername() : "anonymous";
                    // Execute the lightweight pre-processing chain. Use the injected
                    // ChatStreamEmitter rather than an undefined variable. Any
                    // exceptions are swallowed to avoid blocking the primary chat flow.
                    if (!priorSourceQuery && !__localSocialReply && !__reusePriorWeb) chainRunner.run(
                            sessionKey,
                            userId,
                            req.getMessage(),
                            chatStreamEmitter,
                            runContextRef.get(),
                            AttachmentOwnerIdentity.forActor(userId, preResolvedOwnerKey));
                } catch (Exception ignore) {
                    logSuppressed("stream.chainRunner");
                }
                // Emit an initial thought event so the client knows the agent has started
                // processing.
                if (debug) {
                    sink.tryEmitNext(sse(ChatStreamEvent.thought("Preparing response...")));
                }

                // 4) web search decision
                // 첨부와 세션에 연결된 이전 웹 근거를 재사용할 수 있는지 확인한다.

                final boolean attachmentWebAllowed = !mixedAttachmentResearch || attachmentBound;
                final var currentPriorWebEvidence = attachmentWebAllowed && __reusePriorWeb && (__localPriorWebRecap
                        ? __allowWebCap && publicWebContentAllowed(dto, gctx) : __finalUseWeb)
                        && initialRun.get() != null
                        && initialRun.get().context().belongsToSession(session.getId())
                        ? runRegistry.priorWebEvidence(initialRun.get().context(),
                                AttachmentOwnerIdentity.forActor(_username, preResolvedOwnerKey).hash())
                        : java.util.List.<dev.langchain4j.rag.content.Content>of();
                final boolean __reusePriorWebForCall = currentPriorWebEvidence != null
                        && ChatWorkflow.hasReusablePriorWebEvidence(currentPriorWebEvidence, priorRequest);
                int requestedTopK = (dto.getWebTopK() == null || dto.getWebTopK() <= 0) ? 5 : dto.getWebTopK();
                com.example.lms.gptsearch.dto.SearchMode sm = dto.getSearchMode();
                // treat null as AUTO for compatibility
                if (sm == null)
                    sm = com.example.lms.gptsearch.dto.SearchMode.AUTO;
                if (automaticPublicSearch) {
                    ChatRunExecutionContext.reportRagStage("question_analysis_started", "question analysis started");
                }
                if (__finalUseWeb) {
                    ChatRunExecutionContext.reportRagStage("search_strategy_started", "search strategy started");
                }
                final com.example.lms.gptsearch.dto.SearchMode effectiveSearchMode =
                        effectiveSearchMode(dto.getMessage(), sm);
                final SearchDecision prefetchDecision = automaticPublicSearch && effectiveSearchMode == SearchMode.AUTO
                        ? publicSearchDecision(dto, effectiveSearchMode, requestedTopK) : null;
                final int topKParam = prefetchDecision == null ? requestedTopK : prefetchDecision.topK();
                recordSearchModeRewriteHint(effectiveSearchMode);
                markCheapSearchMode(gctx, effectiveSearchMode, "stream.preSearch");
                // Multi-turn anchor: a follow-up that carries no topic of its own must
                // not drive the prefetch with its raw text. Carry the most recent
                // session topic so this prefetch and the lazy supplier reuse check
                // share the same anchored identity.
                final boolean normallySearch = (!__localSocialReply || automaticPublicSearch)
                        && !__reusePriorWebForCall
                        && (automaticPublicSearch
                                ? decidePublicWebSearch(dto, effectiveSearchMode, __finalUseWeb, topKParam, prefetchDecision)
                                : shouldUseWebForSearchMode(dto.getMessage(), effectiveSearchMode, __finalUseWeb,
                                        __finalUseRag, searchDecisionService, topKParam, jevDecisionAdvisor));
                final String __prefetchAnchorSubject = (dto.getContinuedWebQuery() == null
                        && !agentWebRequest && !__reusePriorWebForCall
                        && ChatWorkflow.canReadPreviousTurn(dto)
                        && (normallySearch || mayRecoverFollowUpSearch(
                                dto.getMessage(), effectiveSearchMode, __finalUseWeb, true)))
                        ? resolveTurnPrefetchAnchorSubject(session, dto.getMessage(), !normallySearch)
                        : null;
                final String __anchoredPrefetchMessage = dto.getContinuedWebQuery() != null
                        ? dto.getContinuedWebQuery() : anchoredPrefetchQuery(dto.getMessage(), __prefetchAnchorSubject);
                if (__prefetchAnchorSubject != null) {
                    TraceStore.put("chatApi.web.prefetch.topicAnchor", true);
                    TraceStore.put("chatApi.web.prefetch.topicAnchorHash",
                            SafeRedactor.hash12(__prefetchAnchorSubject));
                }
                final String __providerSearchQuery = prefetchProviderSearchQuery(dto.getMessage(), __anchoredPrefetchMessage);
                final boolean explicitNoAdditionalSearch = ConstraintRoutingResolver.hasExplicitWebSearchProhibition(dto.getMessage());
                final boolean outboundAllowed = !priorSourceQuery && attachmentWebAllowed && !explicitNoAdditionalSearch
                        && (!(automaticPublicSearch || mixedAttachmentResearch)
                        || ((gctx == null || !gctx.isSensitiveTopic())
                            && !com.example.lms.service.guard.PIISanitizer.containsPrivateData(__providerSearchQuery)));
                final boolean allowWeb = !priorSourceQuery && (!__localSocialReply || automaticPublicSearch)
                        && !explicitNoAdditionalSearch
                        && (__reusePriorWebForCall || (outboundAllowed && shouldUseWebForTurn(dto.getMessage(),
                                __prefetchAnchorSubject, effectiveSearchMode, __finalUseWeb, normallySearch)));
                if (automaticPublicSearch) {
                    TraceStore.putInternal("web.publicAdaptive", true);
                    TraceStore.put("chat.search.autoDecision.initialWeb", allowWeb && !__reusePriorWebForCall);
                    if (!outboundAllowed && !explicitNoAdditionalSearch) {
                        TraceStore.put("chat.search.light.reason", "private_outgoing_query");
                    }
                }
                NaverSearchService.SearchResult sr;
                NaverSearchService.SearchTrace rawTrace = null;
                List<String> rawSnips = java.util.Collections.emptyList();
                final var controllerPrefetchParent = TraceStore.context();
                final var controllerPrefetchContext = TraceStore.searchContext(controllerPrefetchParent, "retrievalExecutionId");
                final String controllerPrefetchExecutionId = (String) controllerPrefetchContext.get("retrievalExecutionId");
                final long controllerPrefetchStartedAtEpochMs = System.currentTimeMillis();
                final boolean reservePrefetchAnswerTime = allowWeb && !agentWebRequest && !__reusePriorWebForCall
                        && (com.abandonware.ai.addons.budget.TimeBudgetContext.get() != null
                                || ChatRunExecutionContext.requestDeadline() != null);
                final Object previousAnswerReserve = reservePrefetchAnswerTime
                        ? TraceStore.get("web.answerReserveMs") : null;
                try {
                    TraceStore.installContext(controllerPrefetchContext);
                    if (reservePrefetchAnswerTime) {
                        TraceStore.putInternal("web.answerReserveMs", 5_000L);
                    }
                if (allowWeb && !agentWebRequest && !__reusePriorWebForCall
                        && !deferPrefetchForRequestedSource(dto.getMessage(), effectiveSearchMode)) {
                    try {
                        Long remainingMs = __capturedBudget == null ? null : __capturedBudget.remainingMillis();
                        long tookMs = Math.max(0L, (System.nanoTime() - __streamStartedNs) / 1_000_000L);
                        ChatStreamEvent.StatusSignal webSearchSignal = ChatStreamEvent.StatusSignal.of(
                                "web", "web_search_running", "web search running", remainingMs, tookMs, false);
                        sink.tryEmitNext(sse(ChatStreamEvent.status(webSearchSignal)));
                    } catch (Throwable ignore) {
                        logSuppressed("stream.status.webSearchRunning");
                    }
                    // Signal that we are planning and executing a search
                    if (debug) {
                        sink.tryEmitNext(sse(ChatStreamEvent.status("웹 검색을 시작합니다")));
                    }
                    // Execute live search with trace enabled (Hybrid provider handles fallback
                    // internally)
                    sr = searchPrefetch(__providerSearchQuery, topKParam,
                            automaticPublicSearch, __prefetchAnchorSubject != null);

                    rawTrace = sr.trace();
                    rawSnips = prioritizeDomainEvidenceSnippets(
                            dto.getMessage(),
                            (sr.snippets() == null) ? java.util.Collections.emptyList() : sr.snippets());
                    rawSnips = completeNamedOfficialCoverageSnippets(
                            dto.getMessage(), rawSnips, topKParam, automaticPublicSearch, true);
                    String __domainFallbackQuery = domainEvidenceFallbackSearchQuery(
                            dto.getMessage(), __providerSearchQuery, rawSnips);
                    if (__domainFallbackQuery != null) {
                        NaverSearchService.SearchResult fallbackSr = automaticPublicSearch
                                && Boolean.TRUE.equals(TraceStore.get("chat.search.providerQuery.identityBareFallback"))
                                ? searchPrefetch(__domainFallbackQuery, topKParam, true, false)
                                : webSearchProvider.searchWithTrace(__domainFallbackQuery, topKParam);
                        if (fallbackSr != null && fallbackSr.snippets() != null && !fallbackSr.snippets().isEmpty()) {
                            List<String> acceptedFallback = acceptDomainEvidenceFallbackSnippets(
                                    dto.getMessage(),
                                    prioritizeDomainEvidenceSnippets(dto.getMessage(), fallbackSr.snippets()),
                                    rawSnips);
                            if (!acceptedFallback.equals(rawSnips)) {
                                sr = fallbackSr;
                                rawTrace = fallbackSr.trace();
                                rawSnips = acceptedFallback;
                            } else {
                                rawSnips = acceptedFallback;
                            }
                        }
                        rawSnips = completeNamedOfficialCoverageSnippets(
                                dto.getMessage(), rawSnips, topKParam, automaticPublicSearch, true);
                    }
                    sr = new NaverSearchService.SearchResult(rawSnips, rawTrace);

                    if (sr.snippets() == null || sr.snippets().isEmpty()) {
                        log.info("[ChatApi] All search providers failed. RAG-only fallback.");
                    }

                    if ((debug || exposeTrace) && rawTrace != null) {
                        // (A) Raw web snippets are shown immediately.
                        // (B) Final TopK context is added later after the chat workflow finishes.
                        try {
                            String previewHtml = traceHtmlBuilder.buildSplitPanel(rawTrace, rawSnips, null, null);
                            if (!previewHtml.isBlank()) {
                                publishTraceFrame(sink, runContextRef.get(), previewHtml,
                                        ChatStreamSignalBuilder.buildTraceSignal(TraceStore.getAll(), __capturedTrace,
                                                __capturedRequestId, currentSessionKeyHolder[0]), null, true);
                            }
                        } catch (Exception e) {
                            logSuppressed("stream.traceHtml.prefetch");
                        }
                    }
                } else {
                    // Skip web search entirely and inform the client
                    sr = new NaverSearchService.SearchResult(List.of(), null);
                    if (debug) {
                        sink.tryEmitNext(sse(ChatStreamEvent.status("web search skipped")));
                    }
                }
                } finally {
                    // The search context forwards scalar writes to its parent.
                    if (reservePrefetchAnswerTime) {
                        TraceStore.putInternal("web.answerReserveMs", previousAnswerReserve);
                    }
                    TraceStore.installContext(controllerPrefetchParent);
                }
                recordWebPrefetchTrace(
                        "stream",
                        __reqUseWeb,
                        allowWeb,
                        __workflowUseRag,
                        effectiveSearchMode,
                        topKParam,
                        __providerSearchQuery,
                        sr.snippets());

                final NaverSearchService.SearchResult srFinal = sr;
                final boolean __workflowUseWebForCall = __directUiModeStatusAnswer ? __workflowUseWeb : allowWeb;
                // 답변 호출에 적용할 검색 모드와 설정을 준비한다.
                if (debug) {
                    sink.tryEmitNext(sse(ChatStreamEvent.status("답변 요청에 사용할 설정을 정리합니다")));
                }
                if (debug) {
                    sink.tryEmitNext(sse(ChatStreamEvent.thought("답변 요청에 사용할 설정을 정리합니다")));
                }
                ChatRequestDto scopedAnswerRequest = scopedEntityAnswerRequest(dto, __workflowUseWebForCall);
                boolean scopedEntityDefault = scopedAnswerRequest != dto;
                ChatRequestDto dtoForCall = scopedAnswerRequest.toBuilder()
                        .sessionId(session.getId())
                        .useRag(__workflowUseRag)
                        // Override useWebSearch based on attachment heuristic + plan cap
                        .useWebSearch(__workflowUseWebForCall)
                        .searchMode(effectiveSearchMode)
                        .build();

                if (debug) {
                    sink.tryEmitNext(sse(ChatStreamEvent.status("답변 요청을 준비했습니다")));
                }
                if (debug) {
                    sink.tryEmitNext(sse(ChatStreamEvent.thought("답변 요청을 준비했습니다")));
                }
                // ChatWorkflow may change guard flags (officialOnly/domainProfile/minCitations) after this controller
                // prefetches web snippets (e.g. hatches / strictness adjustments). In that case, re-run
                // web search lazily so the evidence path stays consistent.
                final java.util.List<String> __prefetched = (srFinal == null ? java.util.List.of() : srFinal.snippets());
                final boolean __prefetchOfficial = gctx != null && gctx.isOfficialOnly();
                final String __prefetchDomainProfile = (gctx == null ? null : gctx.getDomainProfile());
                final Integer __prefetchMinCitations = (gctx == null ? null : gctx.getMinCitations());
                final java.util.concurrent.atomic.AtomicBoolean __queryRewriteTransformerEmitted =
                        new java.util.concurrent.atomic.AtomicBoolean(false);
                final java.util.concurrent.atomic.AtomicBoolean __prefetchResearchAdmitted =
                        new java.util.concurrent.atomic.AtomicBoolean(false);

                final String agentEvidenceSession = String.valueOf(session.getId());
                java.util.function.Function<String, java.util.List<String>> __webSupplier = agentWebRequest
                        ? (com.example.lms.service.ChatWorkflow.WebEvidenceSupplier)
                            q -> agentPromptSearch(q, topKParam, agentEvidenceSession, _username,
                                    allowWeb && (!__reusePriorWebForCall
                                            || !com.example.lms.service.guard.PIISanitizer.containsPrivateData(q)),
                                    agentWebAuthority)
                        : (q) -> {
                    TraceStore.put("web.codex.control", __codexWebSearchControl);
                    if (!__reusePriorWebForCall && preferApiOrigin(dto.getMessage(), effectiveSearchMode)) {
                        return java.util.List.of();
                    }
                    GuardContext __ctx;
                    try {
                        __ctx = GuardContextHolder.get();
                    } catch (Exception ignore) {
                        __ctx = null;
                        logSuppressed("stream.guardContext.webSupplier");
                    }

                    boolean __nowOfficial = (__ctx != null) ? __ctx.isOfficialOnly() : __prefetchOfficial;
                    String __nowDomainProfile = (__ctx != null) ? __ctx.getDomainProfile() : __prefetchDomainProfile;
                    Integer __nowMinCitations = (__ctx != null) ? __ctx.getMinCitations() : __prefetchMinCitations;
                    // A non-anchored follow-up whose rewritten request still resolves to
                    // the bare message must reuse the anchored prefetch identity rather
                    // than re-search the bare follow-up.
                    String __requestedQuery = dto.getContinuedWebQuery() != null ? dto.getContinuedWebQuery()
                            : effectiveSupplierRequestedQuery(
                            dto.getMessage(), q, __prefetchAnchorSubject, __anchoredPrefetchMessage);
                    String __requestedProviderQuery = providerSearchQuery(__requestedQuery);
                    if ((__reusePriorWebForCall || automaticPublicSearch)
                            && com.example.lms.service.guard.PIISanitizer.containsPrivateData(__requestedProviderQuery)) {
                        return java.util.List.of();
                    }
                    boolean __prefetchQueryMatches = prefetchQueryIdentityMatches(
                            __providerSearchQuery, __requestedProviderQuery);
                    boolean __prefetchScopeMatches = __nowOfficial == __prefetchOfficial
                            && java.util.Objects.equals(__nowDomainProfile, __prefetchDomainProfile)
                            && java.util.Objects.equals(__nowMinCitations, __prefetchMinCitations);

                    if (!__reusePriorWebForCall && __prefetchScopeMatches && (__prefetchQueryMatches
                            || (automaticPublicSearch && effectiveSearchMode == SearchMode.AUTO && !__hasAttachments
                                && !__nowOfficial && (__nowDomainProfile == null || __nowDomainProfile.isBlank())
                                && (__ctx == null || !__ctx.isSensitiveTopic())
                                && coversPublicRewrite(dto.getMessage(), __requestedProviderQuery,
                                        __prefetched, __nowMinCitations)))) {
                        recordPrefetchIdentityDecision(
                                __providerSearchQuery, __requestedProviderQuery, __prefetchQueryMatches, true,
                                __prefetchQueryMatches ? "reuse" : "reuse_covered");
                        emitStreamQueryRewriteTransformer(
                                sink,
                                __queryRewriteTransformerEmitted,
                                __capturedTrace,
                                __capturedRequestId,
                                currentSessionKeyHolder[0]);
                        return ChatService.scopedPrefetch(__prefetched, effectiveSearchMode);
                    }
                    if (com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()) {
                        com.example.lms.service.rag.WebSearchRetriever.recordTerminalStopIfMissing();
                        return List.of();
                    }
                    recordPrefetchIdentityDecision(
                            __providerSearchQuery,
                            __requestedProviderQuery,
                            __prefetchQueryMatches,
                            __prefetchScopeMatches,
                            "fresh_search");
                    tracePut("chatApi.web.prefetch.invalidated", true);

                    TimeBudget researchStage = null;
                    if (automaticPublicSearch && allowWeb && effectiveSearchMode == SearchMode.AUTO
                            && !__reusePriorWebForCall && !__prefetchQueryMatches && __prefetchScopeMatches
                            && !__nowOfficial && (__nowDomainProfile == null || __nowDomainProfile.isBlank())
                            && (__ctx == null || !__ctx.isSensitiveTopic()) && !__hasAttachments
                            && __prefetchResearchAdmitted.compareAndSet(false, true)) {
                        researchStage = publicPrefetchResearchBudget(__streamStartedNs, dto.getMessage(),
                                __providerSearchQuery, __requestedProviderQuery, __prefetched);
                    }

                    TimeBudget previousStage = TimeBudgetContext.scopedBudget();
                    if (researchStage != null) TimeBudgetContext.set(researchStage);
                    try {
                        String providerQuery = __requestedProviderQuery;
                        Integer minCitations = GuardContextHolder.getOrDefault().getMinCitations();
                        int admittedFloor = minCitations != null && minCitations > 0 ? Math.min(10, minCitations) : 0;
                        int effectiveTopK = Math.max(topKParam, admittedFloor);
                        List<String> resolvedSnippets = searchPrefetchRetry(
                                providerQuery, effectiveTopK, automaticPublicSearch, __prefetchAnchorSubject);
                        List<String> snippets = prioritizeDomainEvidenceSnippets(
                                __requestedQuery, resolvedSnippets);
                        snippets = completeNamedOfficialCoverageSnippets(
                                __requestedQuery, snippets, effectiveTopK, automaticPublicSearch, false);
                        String fallbackQuery = domainEvidenceFallbackSearchQuery(
                                __requestedQuery, providerQuery, snippets);
                        if (fallbackQuery != null) {
                            boolean bareIdentityFallback = automaticPublicSearch
                                    && Boolean.TRUE.equals(TraceStore.get("chat.search.providerQuery.identityBareFallback"));
                            List<String> fallbackRaw = searchPrefetchRetry(
                                    fallbackQuery, effectiveTopK, bareIdentityFallback, null);
                            snippets = acceptDomainEvidenceFallbackSnippets(
                                    __requestedQuery,
                                    prioritizeDomainEvidenceSnippets(
                                            __requestedQuery,
                                            fallbackRaw),
                                    snippets);
                            snippets = completeNamedOfficialCoverageSnippets(
                                    __requestedQuery, snippets, effectiveTopK, automaticPublicSearch, false);
                        }
                        recordWebPrefetchTrace(
                                "stream.retry",
                                true,
                                true,
                                __workflowUseRag,
                                effectiveSearchMode,
                                effectiveTopK,
                                providerQuery,
                                snippets);
                        emitStreamQueryRewriteTransformer(
                                sink,
                                __queryRewriteTransformerEmitted,
                                __capturedTrace,
                                __capturedRequestId,
                                currentSessionKeyHolder[0]);
                        return ChatService.scopedPrefetch(snippets, effectiveSearchMode);
                    } catch (java.util.concurrent.CancellationException cancelled) {
                        throw cancelled;
                    } catch (Exception e) {
                        log.warn("[webSupplier] re-search failed; returning fail-soft empty: {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(e)), String.valueOf(e).length()));
                        return java.util.List.of();
                    } finally {
                        if (researchStage != null) {
                            if (previousStage == null) TimeBudgetContext.clear();
                            else TimeBudgetContext.set(previousStage);
                        }
                    }
                };

                // ChatResult is a top-level record (extracted from ChatService).
                emitDefaultModelWaitStatus(sink, __capturedBudget, __streamStartedNs);
                try {
                    debugCopilotService.maybeEnrichTrace();
                    StageBoundaryBreadcrumbs.recordFromCurrentTrace("pre_llm");
                    java.util.Map<String, Object> preLlmMeta = TraceStore.getAll();
                    promoteStageBoundaryDebugEvents("pre_llm", preLlmMeta, "ChatApiController.stream.preLlm");
                    attachDebugAiMatrixTrace(preLlmMeta, "stream.preLlm");
                    promoteDebugEvents("pre_llm", preLlmMeta, "ChatApiController.stream.preLlm");
                    ChatStreamEvent.TraceSignal preLlmTraceSignal =
                            ChatStreamSignalBuilder.buildTraceSignal(
                                    preLlmMeta, __capturedTrace, __capturedRequestId, currentSessionKeyHolder[0]);
                    ChatStreamEvent.PipelineSnapshot preLlmPipelineSnapshot =
                            ChatStreamSignalBuilder.buildPipelineSnapshot(preLlmMeta, null, null, preLlmTraceSignal);
                    ChatStreamEvent preLlmDebugFxEvent = mayReadTraceHtml
                            ? buildDebugFxEvent(preLlmMeta, preLlmTraceSignal, preLlmPipelineSnapshot)
                            : null;
                    if (preLlmDebugFxEvent != null) {
                        sink.tryEmitNext(sse(preLlmDebugFxEvent));
                    }
                    sink.tryEmitNext(sse(ChatStreamEvent.transformer(
                            ChatStreamSignalBuilder.buildTransformerBlocks(
                                    preLlmMeta,
                                    null,
                                    preLlmPipelineSnapshot,
                                    preLlmTraceSignal,
                                    null,
                                    preLlmDebugFxEvent == null ? null : preLlmDebugFxEvent.debugFxSignal()))));
                } catch (Exception ignore) {
                    logSuppressed("stream.preLlmDebugFx");
                }
                requestTimelineId = beginModelRequestTimeline(
                        __capturedRequestId, currentSessionKeyHolder[0], dtoForCall.getModel());
                dtoForCall.bindVerifiedRequestOwner(AttachmentOwnerIdentity.forActor(_username, preResolvedOwnerKey));
                bindGeneralGraphScope(dtoForCall, session, _username, preResolvedOwnerKey);
                ChatWorkflow.captureControllerSearchReceipts(dtoForCall, controllerPrefetchStartedAtEpochMs, controllerPrefetchExecutionId);
                final java.util.concurrent.atomic.AtomicReference<Long> liveControllerFirstBodyMs =
                        new java.util.concurrent.atomic.AtomicReference<>(null);
                ChatRunExecutionContext liveStreamRun = runContextRef.get();
                if (liveStreamRun != null) {
                    liveStreamRun.installPublicStreamDeltaEmitter(delta -> {
                        if (delta == null || delta.isEmpty() || isStreamRunCancelled(liveStreamRun, currentSessionId.get())) {
                            return false;
                        }
                        Sinks.EmitResult liveEmit = emitTokenStreamEvent(sink, sse(ChatStreamEvent.token(delta)));
                        if (liveEmit.isSuccess()) {
                            long firstMs = Math.max(0L, (System.nanoTime() - controllerStartedNs) / 1_000_000L);
                            if (liveControllerFirstBodyMs.compareAndSet(null, firstMs)) {
                                log.info("[plan9-request-phase] phase=sse_first_token count=1 requestHash={} atEpochMs={}",
                                        SafeRedactor.hashValueOrPreserve(__capturedRequestId), System.currentTimeMillis());
                            }
                            return true;
                        }
                        return false;
                    });
                }
                terminalDraftAllowed.set(() -> com.example.lms.service.ChatInputPolicyStep.permitsTerminalDraft(
                        dtoForCall, __reusePriorWebForCall ? currentPriorWebEvidence : List.of()));
                ChatResult recap = null;
                if (priorSourceQuery) {
                    var previous = historyService.getSessionWithMessages(session.getId(), 16);
                    boolean owned = previous != null && session.getId().equals(previous.getId())
                            && (previous.getAdministrator() != null
                                ? _username != null && _username.equals(previous.getAdministrator().getUsername())
                                : preResolvedOwnerKey != null && preResolvedOwnerKey.equals(previous.getOwnerKey()));
                    if (owned) {
                        var detail = ChatSessionDetailResponseBuilder.build(previous, _username, objectMapper,
                                Map.of(), false, false, log).getBody();
                        recap = priorPublicSources(detail == null ? List.of() : detail.messages(), persistedUserMessageId);
                    }
                }
                ChatResult result = recap != null ? recap : chatService.continueChat(dtoForCall, __reusePriorWebForCall
                        ? ChatWorkflow.priorWebEvidenceSupplier(currentPriorWebEvidence,
                                priorRequest != dto ? UNAVAILABLE_PRIOR_EVIDENCE : (outboundAllowed ? __webSupplier : null))
                        : explicitNoAdditionalSearch ? null : __webSupplier);
                emitFallbackSwitchNotice(sink, __capturedBudget, __streamStartedNs);
                Object finalMemoryDecision = TraceStore.get("finalAnswer.memorySaveAllowed");
                boolean finalAnswerMemorySaveAllowed = !Boolean.FALSE.equals(finalMemoryDecision);
                boolean graphMemoryApproved = Boolean.TRUE.equals(finalMemoryDecision);
                boolean partialEvidenceHold =
                        "verification_partial_withheld".equals(TraceStore.get("finalAnswer.releaseReason"));
                ChatRunExecutionContext generatedRun = runContextRef.get();
                if (generatedRun != null) {
                    generatedRun.markGenerationSucceeded();
                }
                String semanticFinalText = result.content();
                String modelUsedFinal = ChatModelMetaSupport.resolveModelUsed(
                        result.modelUsed(), dto.getModel(), FALLBACK_MODEL);
                streamModelRef.set(modelUsedFinal);
                boolean streamCancelledFinal =
                        "cancelled".equalsIgnoreCase(ChatModelMetaSupport.safeTrim(result.modelUsed()))
                                || "cancelled".equalsIgnoreCase(ChatModelMetaSupport.safeTrim(modelUsedFinal));

                Long finalSessionId = session == null ? null : session.getId();
                if (streamCancelledFinal || isStreamRunCancelled(runContextRef.get(), finalSessionId)) {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "cancelled");
                    recordModelRequestTerminal("cancelled", requestTimelineId, modelUsedFinal);
                    emitStreamCancelledStatus(sink, __capturedBudget, __streamStartedNs);
                    try {
                        stashStreamTraceSnapshot(streamTraceMetaRef);
                        TraceStore.clear();
                    } catch (Throwable ignore) {
                        logSuppressed("stream.cancelledBeforeFinal.clear");
                    }
                    return;
                }

                // Defensive: never stream an empty answer (would render as a blank bubble in the UI).
                // Even if upstream LLM fails or a post-processor trims everything, ensure the client
                // receives a user-visible fallback.
                boolean missingFinalBody = semanticFinalText == null || semanticFinalText.isBlank();
                if (missingFinalBody) {
                    tracePut("chatApi.emptyFinalText", true);
                    semanticFinalText = emptyFinalTextFallback(dto.getMessage());
                }
                boolean practicalReleaseBound = Boolean.TRUE.equals(TraceStore.get("finalAnswer.practicalReleaseBound"));
                if (!practicalReleaseBound) {
                    semanticFinalText = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                            TraceStore.getAll(), dtoForCall.getMessage(), semanticFinalText, result.evidenceMetadata());
                }
                PublicAnswerSnapshot publicAnswer = freezePublicAnswer(result, semanticFinalText, missingFinalBody,
                        compactScopedEntityAnswer(
                        scopedEntityDefault, result, projectRagControlForUser(
                                semanticFinalText, __workflowUseWebForCall || __workflowUseRag)), dtoForCall.getMessage());
                var streamRagControlProjection = publicAnswer.presentation();
                var finalPublicEvidence = publicAnswer.evidence();
                if (generatedRun != null) {
                    runRegistry.stageWebEvidence(generatedRun, dtoForCall.getVerifiedRequestOwnerHash(),
                            releasedWebEvidence(result, publicAnswer), result.reusedPriorWebEvidence(),
                            result.newlyVerifiedNormativeEvidence());
                }
                recordFinalPresentation(streamRagControlProjection);
                boolean scopedEntityFallback = Boolean.TRUE.equals(TraceStore.get("chat.answer.scopedEntityCompactFallback"));
                String visibleFinalText = streamRagControlProjection.visibleAnswer();
                String persistableFinalText = streamRagControlProjection.persistableAnswer();

                if (!finalPublicEvidence.isEmpty()) {
                    ChatStreamEvent evidenceEvent = ChatStreamEvent.evidence(finalPublicEvidence)
                            .withExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                                    "EVIDENCE_FOUND", "COMPLETED", "retrieval:public_evidence", null, null, null,
                                    System.currentTimeMillis(), finalPublicEvidence.size(), null,
                                    "public_evidence_attached", null, null,
                                    "참고 근거 " + finalPublicEvidence.size() + "건을 답변에 연결했습니다."));
                    emitStampedSse(sink, runContextRef.get(), evidenceEvent, false);
                }

                boolean cancelledBeforePersist = false;
                Long controllerFirstBodyMs = liveControllerFirstBodyMs.get();
                String streamedPrefix = generatedRun == null ? "" : generatedRun.publicPublishedPrefix();
                String unstreamedRemainder;
                if (streamedPrefix.isEmpty()) {
                    unstreamedRemainder = visibleFinalText;
                } else if (visibleFinalText != null && visibleFinalText.startsWith(streamedPrefix)) {
                    unstreamedRemainder = visibleFinalText.substring(streamedPrefix.length());
                } else if (visibleFinalText != null && visibleFinalText.stripLeading().startsWith(streamedPrefix)) {
                    unstreamedRemainder = visibleFinalText.stripLeading().substring(streamedPrefix.length());
                } else {
                    unstreamedRemainder = "";
                }
                for (String c : chunk(unstreamedRemainder, 60)) {
                    if (isStreamRunCancelled(runContextRef.get(), finalSessionId)) {
                        cancelledBeforePersist = true;
                        break;
                    }
                    Sinks.EmitResult tokenEmitResult = emitTokenStreamEvent(
                            sink, sse(ChatStreamEvent.token(c)));
                    if (controllerFirstBodyMs == null && tokenEmitResult.isSuccess()) {
                        controllerFirstBodyMs = Math.max(0L, (System.nanoTime() - controllerStartedNs) / 1_000_000L);
                        log.info("[plan9-request-phase] phase=sse_first_token count=1 requestHash={} atEpochMs={}",
                                SafeRedactor.hashValueOrPreserve(__capturedRequestId), System.currentTimeMillis());
                    }
                    if (!tokenEmitResult.isSuccess()) {
                        TraceStore.put("chat.stream.outcome.tokenEmitFailureReason",
                                tokenEmitResult.name().toLowerCase(java.util.Locale.ROOT));
                    }
                }
                if (controllerFirstBodyMs != null) {
                    TraceStore.put("rag.stream.firstSseTokenSentMs", controllerFirstBodyMs);
                }

                if (!cancelledBeforePersist
                        && isStreamRunCancelled(runContextRef.get(), finalSessionId)) {
                    cancelledBeforePersist = true;
                }

                // (UI) answer.mode for fallback badges
                String answerModeFinal = null;

                // After the workflow finishes, pull the *actual* TopK evidence
                // sets used to build the prompt (web rerank + vector/RAG). This
                // allows the UI to show (A) raw web snippets and (B) final context
                // without re-running retrieval.
                LearningContextMetadata learningContextMeta = LearningContextMetadata.empty();
                ChatStreamEvent.PipelineSnapshot finalPipelineSnapshot = null;
                ChatStreamEvent.TraceSignal finalTraceSignal = null;
                String traceHtmlForSnapshot = null;
                boolean traceDetailRenderFailed = false;
                java.util.Map<String, Object> traceMetaForSnapshot = java.util.Map.of();
                java.util.Map<String, Object> finalTransformerMeta = java.util.Map.of();
                try {
                    // Preserve "enabled" signal: null means disabled, empty list means enabled but
                    // no results.
                    try { debugCopilotService.maybeEnrichTrace(); } catch (Exception ignore) { logSuppressed("debugCopilot.maybeEnrichTrace"); }
                    try { com.example.lms.trace.AblationContributionTracker.finalizeTraceIfNeeded(); } catch (Exception ignore) { logSuppressed("ablation.finalizeTrace"); }
                    StageBoundaryBreadcrumbs.recordFromCurrentTrace("final");
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    java.util.Map<String, Object> extraMeta = TraceStore.getAll();
                    attachModelRequestAttemptSummary(modelRuntimeHealthTracker, extraMeta, requestTimelineId);
                    mirrorAgentVisibleDebugEvidenceForStream(extraMeta, "stream.final");
                    promoteStageBoundaryDebugEvents("final", extraMeta, "ChatApiController.stream.final");
                    attachDebugAiMatrixTrace(extraMeta, "stream.final");
                    learningContextMeta = LearningContextMetadata.fromTrace(extraMeta);

                    // Capture answer mode (fail-soft). Used for UI fallback badges.
                    try {
                        Object __am = extraMeta.get("answer.mode");
                        if (__am != null) {
                            String __s = String.valueOf(__am).trim();
                            if (!__s.isBlank()) answerModeFinal = __s;
                        }
                        if (answerModeFinal == null || answerModeFinal.isBlank()) {
                            String __mu = result.modelUsed();
                            if (__mu != null && __mu.toLowerCase(java.util.Locale.ROOT).contains("fallback:evidence")) {
                                answerModeFinal = "FALLBACK_EVIDENCE";
                            }
                        }
                    } catch (Exception ignoreMode) {
                        logSuppressed("stream.answerMode");
                    }

                    try {
                        java.util.List<String> failureTags = FailureTagNormalizer.normalize(extraMeta, result.modelUsed(), null);
                        if (failureTags != null && !failureTags.isEmpty()) {
                            extraMeta.put("failureTags", failureTags);
                        }
                    } catch (Exception ignoreTags) {
                        logSuppressed("stream.failureTags");
                    }
                    ChatHarmonyTracePostprocessor.enrich(extraMeta, persistableFinalText, answerModeFinal);
                    if (!scopedEntityFallback && !isStreamRunCancelled(runContextRef.get(), finalSessionId)
                            && !streamRagControlProjection.held()) {
                        clearLocalLlmOperatorActionAfterVisibleSuccess(extraMeta, persistableFinalText, modelUsedFinal);
                    }
                    normalizeTerminalPromptCitableCount(extraMeta);
                    promoteDebugEvents("final", extraMeta, "ChatApiController.stream.final");
                    finalTraceSignal =
                            ChatStreamSignalBuilder.buildTraceSignal(extraMeta, __capturedTrace, __capturedRequestId, currentSessionKeyHolder[0]);
                    finalPipelineSnapshot = ChatStreamSignalBuilder.buildPipelineSnapshot(extraMeta, answerModeFinal, null, finalTraceSignal);
                    ChatStreamEvent finalDebugFxEvent =
                            buildDebugFxEvent(extraMeta, finalTraceSignal, finalPipelineSnapshot);
                    finalDebugFxEvent = ensureFinalAgentVisibleDebugFxFallbacks(finalDebugFxEvent, extraMeta);
                    if (finalDebugFxEvent != null) {
                        sink.tryEmitNext(sse(finalDebugFxEvent));
                    }
                    ChatStreamEvent.ScoreDeltaSignal finalScoreDeltaSignal = ChatStreamSignalBuilder.buildScoreDeltaSignal(extraMeta);
                    if (finalScoreDeltaSignal != null) {
                        sink.tryEmitNext(sse(ChatStreamEvent.scoreDelta(finalScoreDeltaSignal)));
                    }
                    finalTransformerMeta = java.util.Map.copyOf(extraMeta);
                    traceMetaForSnapshot = new java.util.LinkedHashMap<>(extraMeta);
                    sink.tryEmitNext(sse(ChatStreamEvent.transformer(
                            ChatStreamSignalBuilder.buildTransformerBlocks(
                                    extraMeta,
                                    null,
                                    finalPipelineSnapshot,
                                    finalTraceSignal,
                                    finalScoreDeltaSignal,
                                    mayReadTraceHtml && finalDebugFxEvent != null ? finalDebugFxEvent.debugFxSignal() : null))));
                    java.util.List<Content> finalWebTopK = ChatTraceContentLists.nullableContentList(extraMeta.get("finalWebTopK"));
                    java.util.List<Content> finalVectorTopK = ChatTraceContentLists.nullableContentList(extraMeta.get("finalVectorTopK"));

                    // Console diagnostics: dump search trace + planner meta without exposing it to the client
                    try {
                        searchTraceConsoleLogger.maybeLog("stream", rawTrace, rawSnips, finalWebTopK, finalVectorTopK, extraMeta);
                    } catch (Exception ignoreLog) {
                        logSuppressed("stream.searchTraceConsole");
                    }

                    // clear to avoid cross-request contamination
                    stashStreamTraceSnapshot(streamTraceMetaRef);
                    TraceStore.clear();

                    if ((debug || exposeTrace) && (rawTrace != null || finalWebTopK != null || finalVectorTopK != null
                            || (extraMeta != null && !extraMeta.isEmpty()))) {
                        try {
                            var renderedTrace = traceHtmlBuilder.buildSplitPanelWithMetadata(rawTrace, rawSnips,
                                    finalWebTopK, finalVectorTopK, extraMeta, allowWeb);
                            String finalTraceHtml = renderedTrace.html();
                            if (finalTraceHtml != null && !finalTraceHtml.isBlank()) {
                                java.util.Map<String, Object> snapMeta = new java.util.LinkedHashMap<>(renderedTrace.metadata());
                                snapMeta.put("ui.traceHtml.kind", "splitPanel");
                                snapMeta.put("ui.traceHtml.length", finalTraceHtml.length());
                                traceMetaForSnapshot = snapMeta;
                                traceHtmlForSnapshot = finalTraceHtml;
                            }
                        } catch (RuntimeException failure) {
                            traceDetailRenderFailed = true;
                            logSuppressed("stream.traceHtml.final");
                        }
                    }
                } catch (Exception ignore) {
                    logSuppressed("stream.finalTraceMeta");
                    try {
                        stashStreamTraceSnapshot(streamTraceMetaRef);
                        TraceStore.clear();
                    } catch (Exception ignore2) {
                        logSuppressed("stream.finalTraceMeta.clear");
                    }
                }

                // 취소된 실행은 완료 응답과 저장 단계로 보내지 않는다.
                if (isStreamRunCancelled(runContextRef.get(), finalSessionId)) {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "cancelled");
                    recordModelRequestTerminal("cancelled", requestTimelineId, modelUsedFinal);
                    emitStreamCancelledStatus(sink, __capturedBudget, __streamStartedNs);
                    try {
                        stashStreamTraceSnapshot(streamTraceMetaRef);
                        TraceStore.clear();
                    } catch (Throwable ignore) {
                        logSuppressed("stream.cancelledBeforeVisibleFinal.clear");
                    }
                    return;
                }

                ChatRunExecutionContext committingRun = runContextRef.get();
                boolean ephemeralAnswer = historyService.isEphemeralAssistant(persistableFinalText);
                var deferredService = understandingCommits == null ? null : understandingCommits.getIfAvailable();
                var understandingPlan = cancelledBeforePersist || ephemeralAnswer || deferredService == null ? null
                        : deferredService.prepareTranscript(committingRun, persistableFinalText, streamRagControlProjection.held());
                if (!cancelledBeforePersist
                        && committingRun != null
                        && !committingRun.tryBeginTranscriptCommit()) {
                    cancelledBeforePersist = true;
                }
                if (cancelledBeforePersist) {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "cancelled");
                    recordModelRequestTerminal("cancelled", requestTimelineId, modelUsedFinal);
                    emitStreamCancelledStatus(sink, __capturedBudget, __streamStartedNs);
                    try {
                        stashStreamTraceSnapshot(streamTraceMetaRef);
                        TraceStore.clear();
                    } catch (Throwable ignore) {
                        logSuppressed("stream.cancelledBeforePersist.clear");
                    }
                    return;
                }

                // 답변 저장에 사용할 세션과 답변 모드, 근거 범위를 확보한다.
                Long persistenceSessionId = session.getId();
                String persistenceAnswerMode = answerModeFinal;
                var persistenceGraphScope = dtoForCall.getGeneralGraphScope();
                java.util.Map<String, Object> persistenceTraceMeta = new java.util.LinkedHashMap<>(traceMetaForSnapshot);
                long prePersistElapsedMs = Math.max(0L, (System.nanoTime() - controllerStartedNs) / 1_000_000L);
                String taskVerdict = ephemeralAnswer ? "EPHEMERAL" : "PERSISTED";
                ChatStreamEvent.ExecutionEventSignal completionExecSignal = new ChatStreamEvent.ExecutionEventSignal(
                        "TASK_COMPLETED", "COMPLETED", "chat:turn", null,
                        runContextRef.get() == null ? null : runContextRef.get().taskIdHash(), null,
                        System.currentTimeMillis(), finalPublicEvidence.size(), prePersistElapsedMs,
                        taskVerdict, null, null, null);
                var observedTrace = new java.util.LinkedHashMap<String, Object>();
                if (!preview) {
                    observedTrace.putAll(finalTransformerMeta);
                    recordRequestedRetrieval(observedTrace, req);
                    observedTrace.putAll(runContextRef.get().chatOAuthTrace());
                    var ledgerSnap = runContextRef.get().executionLedgerSnapshot();
                    var traceEventsSnapshot = new java.util.ArrayList<>(ledgerSnap.events());
                    int runAcceptedTotal = ledgerSnap.totalCount();
                    if (!streamCancelledFinal) {
                        int existingCompletedIdx = -1;
                        for (int i = traceEventsSnapshot.size() - 1; i >= 0; i--) {
                            if ("TASK_COMPLETED".equals(traceEventsSnapshot.get(i).get("eventType"))) {
                                existingCompletedIdx = i;
                                break;
                            }
                        }
                        if (existingCompletedIdx >= 0) {
                            traceEventsSnapshot.set(existingCompletedIdx, completionExecSignal.toTraceMap());
                        } else {
                            traceEventsSnapshot.add(completionExecSignal.toTraceMap());
                            runAcceptedTotal++;
                        }
                    }
                    observedTrace.put("execution.events.totalCount", (long) runAcceptedTotal);
                    observedTrace.put("chat.execution.events.v1", List.copyOf(traceEventsSnapshot));
                }
                String requestedModel = preview ? null
                        : traceRequestedModel(req.getModel(), dtoForCall.getVerifiedRequestOwnerHash());
                var executionTrace = captureTerminalPublicAnswerTrace(observedTrace, finalPublicEvidence,
                        publicAnswer.evidenceWithdrawn(), requestedModel,
                        result.ragUsed(), prePersistElapsedMs,
                        controllerFirstBodyMs);
                persistenceTraceMeta.put("finalAnswer.publicEvidenceCount", finalPublicEvidence.size());
                persistenceTraceMeta.put(AnswerExecutionTrace.KEY, executionTrace);
                String persistenceTraceHtml = traceHtmlForSnapshot;
                ChatStreamEvent.PipelineSnapshot pipelineSnapshotBeforePersistence = finalPipelineSnapshot;
                AtomicReference<Long> traceTurnIdRef = new AtomicReference<>();
                AtomicReference<ChatStreamEvent.PipelineSnapshot> persistedPipelineSnapshotRef =
                        new AtomicReference<>(pipelineSnapshotBeforePersistence);
                AtomicReference<Long> persistedAssistantMessageIdRef = new AtomicReference<>();
                Runnable durablePersistence = () -> withPersistenceTraceContext(
                        streamTraceMetaRef.get(), persistenceTraceMeta, () -> {
                    if (ephemeralAnswer) return;
                    Long assistantMessageId;
                    try {
                        assistantMessageId = deferredService == null ? historyService.appendMessageReturningId(
                                persistenceSessionId, "assistant", persistableFinalText)
                                : deferredService.persistOrigin(committingRun, persistenceSessionId, persistableFinalText, understandingPlan);
                    } catch (ChatHistoryService.SessionQuotaExceededException quota) {
                        throw quota;
                    } catch (RuntimeException failure) {
                        throw new AnswerPersistenceException(failure);
                    }
                    if (assistantMessageId == null || assistantMessageId <= 0) return;
                    if (committingRun != null && !committingRun.markPersisted(
                            assistantMessageId, pipelineSnapshotBeforePersistence == null
                                    ? null : pipelineSnapshotBeforePersistence.planStages())) {
                        return;
                    }
                    persistedAssistantMessageIdRef.set(assistantMessageId);
                    emitFinalizedUnderstanding(understandingPlan, committingRun, assistantMessageId);
                    // The append/afterCommit audit must reach the pointer before it projects metadata.
                    persistenceTraceMeta.putAll(TraceStore.getByPrefix("decision.reconstruction."));

                    try {
                        historyService.appendMessage(persistenceSessionId, "system",
                                String.format("%s%s", MODEL_META_PREFIX, modelUsedFinal));
                    } catch (RuntimeException ignore) {
                        logSuppressed("stream.modelMetaPersist");
                    }

                    Long persistedTraceTurnId = ChatTraceSnapshotPointerPersister.persist(
                            persistenceSessionId,
                            assistantMessageId,
                            "chat.trace_html.final",
                            "SSE",
                            (__httpPath == null ? "/api/chat/stream" : __httpPath),
                            persistenceTraceMeta,
                            persistenceTraceHtml,
                            traceSnapshotStore,
                            historyService,
                            log, debug || exposeTrace, finalPublicEvidence);
                    traceTurnIdRef.set(persistedTraceTurnId);
                    persistedPipelineSnapshotRef.set(ChatStreamSignalBuilder.withTraceTurnId(
                            pipelineSnapshotBeforePersistence,
                            persistenceAnswerMode,
                            persistedTraceTurnId));

                    // Persist answer.mode + traceTurnId snapshot so that the session list can be
                    // restored cross-device and the sidebar can auto-open the exact trace panel.
                    try {
                        historyService.updateSessionAnswerModeAndTrace(
                                persistenceSessionId,
                                persistenceAnswerMode,
                                persistedTraceTurnId);
                    } catch (Exception ignore) {
                        logSuppressed("stream.answerModeTracePersist");
                    }
                });
                boolean durablePersistenceAccepted;
                if (committingRun == null) {
                    durablePersistence.run();
                    durablePersistenceAccepted = true;
                } else {
                    durablePersistenceAccepted =
                            committingRun.runTerminalSideEffect(durablePersistence);
                }
                if (!durablePersistenceAccepted) {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "cancelled");
                    recordModelRequestTerminal("cancelled", requestTimelineId, modelUsedFinal);
                    emitStreamCancelledStatus(sink, __capturedBudget, __streamStartedNs);
                    return;
                }
                Long traceTurnId = traceTurnIdRef.get();
                finalPipelineSnapshot = persistedPipelineSnapshotRef.get();
                if (!ephemeralAnswer && persistedAssistantMessageIdRef.get() == null) {
                    throw new AnswerPersistenceException();
                }
                if (finalTraceSignal == null) {
                    finalTraceSignal = ChatStreamSignalBuilder.buildTraceSignal(observedTrace,
                            __capturedTrace, __capturedRequestId, currentSessionKeyHolder[0]);
                }
                var finalDetailSignal = traceDetailSignal(finalTraceSignal,
                        rawTrace != null && traceHtmlForSnapshot != null, allowWeb,
                        traceDetailRenderFailed, executionTrace);
                publishTraceFrame(sink, committingRun, traceHtmlForSnapshot, finalDetailSignal,
                        finalPipelineSnapshot, false);

                try {
                    Long remainingMs = __capturedBudget == null ? null : __capturedBudget.remainingMillis();
                    long tookMs = Math.max(0L, (System.nanoTime() - __streamStartedNs) / 1_000_000L);
                    ChatStreamEvent.StatusSignal completeSignal = ChatStreamEvent.StatusSignal.of(
                            "stream",
                            streamCancelledFinal ? "cancelled" : "finalizing",
                            streamCancelledFinal ? "stream cancelled" : "stream finalizing",
                            remainingMs,
                            tookMs,
                            streamCancelledFinal);
                    sink.tryEmitNext(sse(ChatStreamEvent.status(completeSignal)));
                    sink.tryEmitNext(sse(ChatStreamEvent.transformer(
                            ChatStreamSignalBuilder.buildTransformerBlocks(
                                    finalTransformerMeta,
                                    completeSignal,
                                    finalPipelineSnapshot,
                                    null,
                                    null,
                                    null))));
                } catch (Throwable ignore) {
                    logSuppressed("stream.status.complete");
                }

                writeSelectionEntropyProjection(
                        selectionEntropy, selectionDecisionLedger, true);
                emitSelectionEntropy(sink);
                long finalElapsedMs = Math.max(0L, (System.nanoTime() - controllerStartedNs) / 1_000_000L);
                ChatStreamEvent completedRequestEvent = ChatStreamEvent.doneWithAnswer(
                                visibleFinalText,
                                modelUsedFinal,
                                result.ragUsed(),
                                session.getId(),
                                answerModeFinal,
                                traceTurnId,
                                learningContextMeta,
                                finalPublicEvidence,
                                finalPipelineSnapshot).withGoogleSearchRescue(result.googleSearchRescue()).withObservation(persistenceTraceMeta)
                        .withAnswerPersistence(ephemeralAnswer ? ChatResponseDto.AnswerPersistence.EPHEMERAL
                                : ChatResponseDto.AnswerPersistence.PERSISTED)
                        .withExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                                "TASK_COMPLETED", "COMPLETED", "chat:turn", null, null, null,
                                System.currentTimeMillis(), finalPublicEvidence.size(), finalElapsedMs,
                                taskVerdict, null, null, null));
                requestCompletion.accept(completedRequestEvent);
                terminalEmitted.set(true);
                if (ephemeralAnswer) {
                    if (committingRun != null && !committingRun.claimTerminalEvent("ephemeral")) return;
                    synchronized (sink) {
                        var stampedEphemeral = sse(committingRun, completedRequestEvent, true);
                        emitStreamEvent(sink, stampedEphemeral == null ? sse(completedRequestEvent) : stampedEphemeral);
                    }
                    streamOutcomeRef.compareAndSet(null, "ephemeral");
                    recordModelRequestTerminal("ephemeral", requestTimelineId, modelUsedFinal);
                    return;
                }
                Sinks.EmitResult finalEmitResult;
                synchronized (sink) {
                    var stampedFinal = sse(committingRun, completedRequestEvent, true);
                    finalEmitResult = emitFinalStreamEvent(
                            committingRun,
                            sink,
                            stampedFinal == null ? sse(completedRequestEvent) : stampedFinal,
                            clientDetached.get());
                }
                boolean cancelledAfterFinalEmit = isStreamRunCancelled(runContextRef.get(), finalSessionId);
                recordVisibleModelSemanticOutcome(
                        traceMetaForSnapshot,
                        persistableFinalText,
                        modelUsedFinal,
                        requestTimelineId,
                        cancelledAfterFinalEmit
                                ? ModelRuntimeHealthTracker.SemanticTerminalState.CANCELLED
                                : finalEmitResult.isSuccess()
                                        ? ModelRuntimeHealthTracker.SemanticTerminalState.DELIVERY_PENDING
                                        : ModelRuntimeHealthTracker.SemanticTerminalState.FAILED,
                        true,
                        false,
                        streamRagControlProjection.held(),
                        scopedEntityFallback);
                recordModelRequestTerminal(
                        cancelledAfterFinalEmit
                                ? "cancelled"
                                : finalEmitResult.isSuccess()
                                        ? "generated_persisted_delivery_pending"
                                        : "generated_persisted_delivery_failed",
                        requestTimelineId,
                        modelUsedFinal);
                streamOutcomeRef.compareAndSet(null,
                        cancelledAfterFinalEmit ? "cancelled" : "completed");
                Long postFinalAssistantMessageId = persistedAssistantMessageIdRef.get();
                Runnable postFinalSessionMemory = () -> {
                    captureFinalizedGraph(dtoForCall, persistenceGraphScope, persistedUserMessageId,
                            postFinalAssistantMessageId, streamRagControlProjection.held(), partialEvidenceHold,
                            graphMemoryApproved);
                    if (!streamRagControlProjection.held() && finalAnswerMemorySaveAllowed
                            && !scopedEntityFallback) {
                        updateRollingSummaryAndMaybePromote(
                                persistenceSessionId, postFinalAssistantMessageId, req);
                    }
                };
                try {
                    if (committingRun == null) {
                        postFinalSessionMemory.run();
                    } else {
                        committingRun.runTerminalSideEffect(postFinalSessionMemory);
                    }
                } catch (Throwable ignore) {
                    logSuppressed("stream.postFinalSessionMemory");
                }
            } catch (Exception | AssertionError | StackOverflowError ex) {
                // The observed recoverable errors must reach the terminal path before replay closes.
                if (ex instanceof Error error && terminalEmitted.get()) {
                    throw error;
                }
                if (ex instanceof AnswerPersistenceException) {
                    recordRunTerminal(runContextRef.get(), "answer_persistence_failed");
                    streamOutcomeRef.compareAndSet(null, "answer_persistence_failed");
                    recordModelRequestTerminal("answer_persistence_failed", requestTimelineId, streamModelRef.get());
                    terminalEmitted.set(true);
                    sink.tryEmitNext(sse(ChatStreamEvent.error("answer_persistence_failed")
                            .withAnswerPersistence(ChatResponseDto.AnswerPersistence.FAILED)));
                    return;
                }
                if (selectionEntropy.mode() == SelectionEntropyMode.REPLAY
                        && ex instanceof SelectionEntropyException selectionFailure) {
                    SelectionReplayRequestException safeFailure =
                            SelectionReplayRequestException.from(selectionFailure.reason());
                    selectionDecisionLedger.markFailure(selectionFailure.reason());
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "error");
                    recordModelRequestTerminal("error", requestTimelineId, null);
                    sink.tryEmitNext(sse(ChatStreamEvent.error(safeFailure.code())));
                    emitTerminalOnce.accept(safeFailure.code(), true);
                    return;
                }
                if (ex instanceof ChatHistoryService.SessionQuotaExceededException) {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "session_quota_exceeded");
                    recordModelRequestTerminal("session_quota_exceeded", requestTimelineId, null);
                    sink.tryEmitNext(sse(ChatStreamEvent.error("session_quota_exceeded")));
                    emitTerminalOnce.accept("session_quota_exceeded", true);
                    return;
                }
                var failureRun = runContextRef.get();
                if (isStreamCancellation(ex, failureRun)
                        || ex instanceof Error && failureRun != null && failureRun.isCancellationRequested()) {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "cancelled");
                    recordModelRequestTerminal("cancelled", requestTimelineId, null);
                    emitStreamCancelledStatus(sink, __capturedBudget, __streamStartedNs);
                    return;
                }
                // A provider reset can resemble a browser disconnect. An owned run still
                // needs its terminal events for replay, even after the browser detaches.
                if (failureRun == null && clientDetached.get() && isStreamTransportDisconnect(ex)) {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    recordRunTerminal(runContextRef.get(), "transport_disconnected");
                    recordModelRequestTerminal("transport_disconnected", requestTimelineId, null);
                    streamOutcomeRef.compareAndSet(null, "transport_disconnected");
                    return;
                }
                var responseTerminal = com.example.lms.llm.gateway.LlmResponseTerminalException.find(ex);
                if (responseTerminal != null) {
                    var run = runContextRef.get();
                    String terminalTimelineId = requestTimelineId;
                    Runnable terminalEmit = () -> {
                        terminalEmitted.set(true);
                        recordRunTerminal(run, responseTerminal.reasonCode());
                        recordModelRequestTerminal(responseTerminal.reasonCode(), terminalTimelineId,
                                responseTerminal.metadata().modelName());
                        streamOutcomeRef.compareAndSet(null, responseTerminal.reasonCode());
                        var response = ChatResponseDto.terminal(responseTerminal, currentSessionId.get(),
                                terminalDraftAllowed.get().getAsBoolean());
                        if (responseTerminal.reasonCode().startsWith("chatgpt_oauth_") || response.getContent().isBlank()) {
                            sink.tryEmitNext(sse(ChatStreamEvent.error(responseTerminal.reasonCode())));
                        }
                        sink.tryEmitNext(sse(ChatStreamEvent.terminal(response)));
                    };
                    // run==null(runContextRef.set 이전 실패)이나 admitCall 거부여도 종료 이벤트는 정확히 1회 낸다.
                    if (run == null || !run.admitCall(terminalEmit)) {
                        terminalEmit.run();
                    }
                    return;
                }
                String errMsg = isStreamLocalDeadlineExpired(ex, runContextRef.get())
                        ? "request_deadline_exhausted"
                        : com.example.lms.llm.ModelSelectionException.streamFailureCode(ex);
                String stateFailureReason = (errMsg == null || errMsg.isBlank()) ? "error" : errMsg;
                recordRunTerminal(runContextRef.get(), stateFailureReason);
                recordModelRequestTerminal(stateFailureReason, requestTimelineId, null);
                streamOutcomeRef.compareAndSet(null, stateFailureReason);
                terminalEmitted.set(true);
                logStreamFailureDiagnostics(ex);
                try {
                    Long remainingMs = __capturedBudget == null ? null : __capturedBudget.remainingMillis();
                    long tookMs = Math.max(0L, (System.nanoTime() - __streamStartedNs) / 1_000_000L);
                    ChatStreamEvent.StatusSignal errorSignal = ChatStreamEvent.StatusSignal.of(
                            "stream", "error", "stream error", remainingMs, tookMs, false);
                    sink.tryEmitNext(sse(ChatStreamEvent.status(errorSignal)));
                    sink.tryEmitNext(sse(ChatStreamEvent.transformer(
                            ChatStreamSignalBuilder.buildTransformerBlocks(
                                    java.util.Map.of(),
                                    errorSignal,
                                    null,
                                    null,
                                    null,
                                    null))));
                } catch (Throwable ignore) {
                    logSuppressed("stream.status.error");
                }
                writeSelectionEntropyProjection(
                        selectionEntropy, selectionDecisionLedger, true);
                emitSelectionEntropy(sink);
                sink.tryEmitNext(sse(ChatStreamEvent.error(errMsg)));
                try {
                    sink.tryEmitNext(sse(ChatStreamEvent.doneWithAnswer(
                            com.example.lms.llm.ModelSelectionException.userMessage(errMsg)
                                    + " [" + errMsg + "]",
                            streamModelRef.get(), false, currentSessionId.get(), null, null,
                            LearningContextMetadata.empty(), List.of(), null)));
                } catch (Throwable ignore) {
                    logSuppressed("stream.error.userMessage");
                }
            } finally {
                // 세션 디버그 증거: TraceContext 정리 전에 메타를 스냅샷한다.
                try {
                    ChatRunExecutionContext traceRun = runContextRef.get();
                    String outcome = streamOutcomeRef.get();
                    if (outcome == null) {
                        outcome = traceRun != null && traceRun.isCancellationRequested()
                                ? "cancelled" : "error";
                    }
                    emitChatSessionTrace(sessionTraceOnce, "chat", currentSessionId.get(),
                            traceRun, req.getModel(), streamModelRef.get(),
                            req.getUseRag(),
                            outcome, mergeStreamTraceMeta(streamTraceMetaRef.get()));
                } catch (Throwable ignore) {
                    logSuppressed("chat.sessionTrace.stream");
                }
                // 작업 스레드의 요청 문맥을 정리한다.
                GuardContextHolder.clear();
                try {
                    TraceContext.cleanupCurrentThread();
                } catch (Throwable ignore) {
                    logSuppressed("traceContext.cleanup");
                }
                try {
                    if (__capturedBudget != null) {
                        com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
                    }
                } catch (Throwable ignore) {
                    logSuppressed("timeBudget.clear");
                }
                try {
                    if (retrievalDiagnosticsCollector != null) {
                        retrievalDiagnosticsCollector.reset();
                    }
                } catch (Throwable ignore) {
                    logSuppressed("retrievalDiagnostics.reset");
                }
                // 작업에서 등록한 SSE 구독을 해제한다.
                try {
                    ChatRunExecutionContext runContext = runContextRef.get();
                    if (runContext != null) {
                        chatStreamEmitter.unregisterSink(runContext, sink);
                    } else {
                        String sKey = currentSessionKeyHolder[0];
                        if (sKey != null) {
                            chatStreamEmitter.unregisterSink(sKey, sink);
                        }
                    }
                } catch (Throwable t) {
                    log.debug("Failed to unregister SSE sink: {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(t)), String.valueOf(t).length()));
                }
                try {
                    if (runScope != null) {
                        runScope.close();
                    }
                } catch (Throwable t) {
                    log.debug("Failed to clear exact run scope: {}", errorSummary(t));
                }
                try {
                    ChatRunExecutionContext runContext = runContextRef.get();
                    if (runContext != null) {
                        runRegistry.markDone(runContext);
                    }
                } catch (Throwable t) {
                    log.debug("Failed to finish exact run: {}", errorSummary(t));
                }
                // 마지막 안전망: 취소/디태치가 아닌데 종료 쌍이 없으면 complete 전에 1회 낸다.
                try {
                    ChatRunExecutionContext finalRun = runContextRef.get();
                    if (!clientDetached.get()
                            && !(finalRun != null && finalRun.isCancellationRequested())) {
                        emitTerminalOnce.accept("error", false);
                    }
                } catch (Throwable ignore) {
                    logSuppressed("stream.terminal.finally");
                }
                sink.tryEmitComplete();
            }
        }
            } catch (Throwable lifecycleFailure) {
                log.error("[AWX][chat] stream-lifecycle-failed type={} error={}",
                        lifecycleFailure.getClass().getSimpleName(), errorSummary(lifecycleFailure));
                String errorMessage = com.example.lms.llm.ModelSelectionException.streamFailureCode(lifecycleFailure);
                ChatRunExecutionContext failedRun = runContextRef.get();
                // 워커 본문 진입 전 실패도 세션 증거로 남긴다(내부 finally가 이미 기록했으면 no-op).
                try {
                    String outcome = streamOutcomeRef.get();
                    if (outcome == null) {
                        outcome = failedRun != null && failedRun.isCancellationRequested()
                                ? "cancelled" : "error";
                    }
                    emitChatSessionTrace(sessionTraceOnce, "chat", currentSessionId.get(),
                            failedRun, req.getModel(), streamModelRef.get(),
                            req.getUseRag(),
                            outcome, mergeStreamTraceMeta(streamTraceMetaRef.get()));
                } catch (Throwable ignore) {
                    logSuppressed("chat.sessionTrace.lifecycle");
                }
                try {
                    writeSelectionEntropyProjection(
                            selectionEntropy, selectionDecisionLedger, true);
                    emitSelectionEntropy(sink);
                    ServerSentEvent<ChatStreamEvent> lifecycleError = sse(ChatStreamEvent.error(errorMessage));
                    sink.tryEmitNext(lifecycleError);
                    if (failedRun != null && !replayBridgeInstalled.get()) {
                        runRegistry.emit(failedRun, lifecycleError);
                    }
                } catch (Throwable ignore) {
                    logSuppressed("stream.lifecycle.errorEmit");
                }
                if (failedRun == null || !failedRun.isCancellationRequested()) {
                    emitTerminalOnce.accept(errorMessage, true);
                }
                GuardContextHolder.clear();
                try {
                    TraceContext.cleanupCurrentThread();
                } catch (Throwable ignore) {
                    logSuppressed("stream.lifecycle.traceCleanup");
                }
                try {
                    com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
                } catch (Throwable ignore) {
                    logSuppressed("stream.lifecycle.budgetCleanup");
                }
                try {
                    if (runScope != null) {
                        runScope.close();
                    }
                } catch (Throwable ignore) {
                    logSuppressed("stream.lifecycle.runScopeCleanup");
                }
                try {
                    if (failedRun != null) {
                        runRegistry.markDone(failedRun);
                    }
                } catch (Throwable ignore) {
                    logSuppressed("stream.lifecycle.runCleanup");
                }
                sink.tryEmitComplete();
            }
            }
            } finally {
                // P01_STREAM_EXIT_BEGIN: cleanup completion, never a subscriber/dispose callback.
                try {
                    admissionLease.finishWork();
                } finally {
                    for (ChatRunRegistry.WorkerLifecycle entered : enteredWorkerLifecycles) {
                        try {
                            entered.exited();
                        } catch (Throwable ignore) {
                            logSuppressed("stream.workerLifecycle.exit");
                        }
                    }
                    ChatRunRegistry.WorkerLifecycle pending = pendingWorkerLifecycle.get();
                    if (pending != null) pending.cancelBeforeStart();
                }
                // P01_STREAM_EXIT_END
            }
        })
                .subscribeOn(chatStreamWorkerScheduler)
                .doFinally(ignored -> {
                    try {
                        admissionLease.close();
                    } finally {
                        cancelWorkerBeforeStart.run();
                    }
                })
                .subscribe();
        admissionTransferredToWorker.set(true);
        runWorkerRef.set(d);
        ChatRunExecutionContext prestartedContext = runContextRef.get();
        if (prestartedContext != null) {
            prestartedContext.registerCancellationHandle(d);
        }
        // Build the response flux with cancellation, error and finalisation hooks. Do
        // not
        // return immediately so that we can attach Reactor context below.
        Flux<ServerSentEvent<ChatStreamEvent>> flux = sink.asFlux()
                .doOnCancel(() -> {
                    clientDetached.set(true);
                    ChatRunExecutionContext detachedRun = runContextRef.get();
                    interactiveClient.disconnect();
                    Long sid = currentSessionId.get();
                    try {
                        if (sid != null) {
                            TraceStore.put("chat.sse.detach", true);
                            TraceStore.put("chat.sse.resumePreserved",
                                    detachedRun != null && !detachedRun.isCancellationRequested());
                        }
                    } catch (Throwable ignore) {
                        logSuppressed("sse.detach.trace");
                    }
                    log.info("SSE stream detached by client (sessionHash={}, resumePreserved={})",
                            sid == null ? null : SafeRedactor.hashValue(String.valueOf(sid)),
                            detachedRun != null && !detachedRun.isCancellationRequested());
                })
                .doOnError(e -> log.warn("SSE stream error (sessionHash={}): {}",
                        SafeRedactor.hashValue(String.valueOf(currentSessionId.get())), errorSummary(e)));
        // Attach the captured client IP to the Reactor context to allow downstream
        // components to derive the caller identity on non-request threads.
        return runRegistry.interactiveSource(interactiveClient, flux)
                .map(event -> projectTraceForSubscriber(event, mayReadTraceHtml))
                .contextWrite(Context.of("clientIp", clientIp));
        } finally {
            if (!admissionTransferredToWorker.get()) {
                try {
                    admissionLease.close();
                } finally {
                    cancelWorkerBeforeStart.run();
                }
            }
        }
    }

    private boolean isStreamRunCancelled(ChatRunExecutionContext context, Long sessionId) {
        if (context != null) {
            return context.isCancellationRequested();
        }
        return sessionId != null && runRegistry != null && runRegistry.isCancelled(sessionId);
    }

    private static Long asLong(Object value) {
        if (value instanceof Number n) {
            return n.longValue();
        }
        if (value == null) {
            return null;
        }
        try {
            return Long.parseLong(String.valueOf(value).trim());
        } catch (NumberFormatException ignore) {
            TraceStore.put("chat.api.suppressed.parse.asLong", true);
            TraceStore.put("chat.api.suppressed.parse.asLong.errorType", "invalid_number");
            logSuppressed("parse.asLong");
            return null;
        }
    }

    private static Long longFromBody(Map<String, Object> body, String key) {
        if (body == null || key == null) {
            return null;
        }
        return asLong(body.get(key));
    }

    private static String stringFromBody(Map<String, Object> body, String key) {
        if (body == null || key == null) {
            return null;
        }
        Object value = body.get(key);
        if (value == null) {
            return null;
        }
        String text = String.valueOf(value).trim();
        return text.isEmpty() ? null : text;
    }

    @SafeVarargs
    private static <T> T firstNonNull(T... values) {
        if (values == null) {
            return null;
        }
        for (T value : values) {
            if (value != null) {
                return value;
            }
        }
        return null;
    }

    /** ipua:/system: resolved keys are shared group identities, not per-browser ownership proof. */
    private static boolean isSharedFallbackOwnerKey(String key) {
        return key == null || key.startsWith("ipua:") || key.startsWith("system:");
    }

    private boolean canAccessSession(ChatSession session, Authentication authentication) {
        if (session == null) {
            return false;
        }
        String username = authentication != null && authentication.isAuthenticated() ? authentication.getName() : null;
        var owner = session.getAdministrator();
        if (owner != null) {
            return username != null && owner.getUsername().equals(username);
        }
        String currentKey = ownerKeyResolver.ownerKey();
        return !isSharedFallbackOwnerKey(currentKey)
                && session.getOwnerKey() != null && session.getOwnerKey().equals(currentKey);
    }

    /** Called only inside the admitted session's supplier; authority is captured on the request thread. */
    private boolean agentWebRequestAuthorized(boolean adminAuthorized) {
        return agentWebSearchEnabled && adminAuthorized && agentToolInvoker != null
                && agentToolInvoker.webSearchEnabled();
    }

    private List<dev.langchain4j.rag.content.Content> agentPromptSearch(String query, int topK, String sessionId, String actor,
            boolean allowWeb, boolean adminAuthorized) {
        var evidence = new java.util.ArrayList<dev.langchain4j.rag.content.Content>();
        TraceStore.put("agent.webSearch.prompt.status", "SKIPPED");
        TraceStore.put("agent.webSearch.prompt.reasonCode", null);
        TraceStore.put("agent.webSearch.prompt.returnedCount", 0);
        try {
            if (!allowWeb || agentToolInvoker == null) {
                TraceStore.put("agent.webSearch.prompt.reasonCode",
                        !allowWeb ? "web_search_request_disallowed" : "web_search_tool_unavailable");
                return List.of();
            }
            // Use the authenticated request actor captured before asynchronous search.
            Map<String, Object> toolScope = adminAuthorized && actor != null && !actor.isBlank()
                    ? Map.of("allowWeb", allowWeb, "ownerHash", SafeRedactor.hashValue("admin:" + actor))
                    : Map.of("allowWeb", allowWeb);
            Map<String, Object> result = agentToolInvoker.invokeForPrompt("web.search",
                    Map.of("query", query == null ? "" : query, "topK", Math.min(3, topK)),
                    new com.abandonware.ai.agent.tool.request.ToolContext(sessionId, null, toolScope),
                    adminAuthorized,
                    evidence::addAll);
            String status = java.util.Objects.toString(result.get("executionStatus"), "FAIL_SOFT");
            if (!Set.of("OK", "SKIPPED", "FAIL_SOFT").contains(status)) status = "FAIL_SOFT";
            TraceStore.put("agent.webSearch.prompt.status", status);
            if (!"OK".equals(status)) {
                TraceStore.put("agent.webSearch.prompt.reasonCode", SafeRedactor.traceLabelOrFallback(
                        java.util.Objects.toString(result.get("reasonCode"),
                                "FAIL_SOFT".equals(status) ? "web_search_failed" : "web_search_skipped"),
                        "web_search_unavailable"));
                return List.of();
            }
            TraceStore.put("agent.webSearch.prompt.returnedCount", evidence.size());
            return List.copyOf(evidence);
        } catch (com.abandonware.ai.agent.tool.ToolInvocationException rejected) {
            boolean failed = rejected.status() >= 500 || rejected.status() == 408 || rejected.status() == 429;
            TraceStore.put("agent.webSearch.prompt.status", failed ? "FAIL_SOFT" : "SKIPPED");
            TraceStore.put("agent.webSearch.prompt.reasonCode",
                    SafeRedactor.traceLabelOrFallback(rejected.code(), "tool_invocation_rejected"));
            return List.of();
        }
    }

    private static boolean isAdmin(Authentication authentication) {
        return authentication != null
                && authentication.isAuthenticated()
                && authentication.getAuthorities() != null
                && authentication.getAuthorities().stream()
                .anyMatch(a -> "ROLE_ADMIN".equals(a.getAuthority()));
    }

    /** O3a: ambient/synthetic admin principal names never carry the real-admin ownership exception. */
    private static boolean isAmbientAdminName(String name) {
        return "proto-open".equals(name) || "prototype".equals(name);
    }

    private boolean isRealAdmin(Authentication authentication) {
        return !interviewDemo
                && isAdmin(authentication)
                && !isAmbientAdminName(authentication.getName());
    }

    private boolean isRealAdmin(UserDetails principal) {
        return !interviewDemo
                && principal != null
                && principal.getAuthorities() != null
                && principal.getAuthorities().stream().anyMatch(a -> "ROLE_ADMIN".equals(a.getAuthority()))
                && !isAmbientAdminName(principal.getUsername());
    }

    // Keep within chat.js's per-event data limit, including JSON escaping.
    private static final int MAX_TRACE_SSE_UTF8_BYTES = 131_072;

    static ChatStreamEvent.TraceSignal traceDetailSignal(ChatStreamEvent.TraceSignal signal,
            boolean rawDetailAvailable, boolean webAllowed, boolean renderFailed, AnswerExecutionTrace trace) {
        if (rawDetailAvailable) return signal.withDetail("observed", null);
        if (renderFailed) return signal.withDetail("not_observed", "detail_render_failed");
        boolean providerAttemptObserved = trace != null && trace.searches().stream().anyMatch(row ->
                row.get("receiptBinding") instanceof String binding
                        && Set.of("request", "retrieval_execution", "search_execution").contains(binding)
                        && !Boolean.TRUE.equals(row.get("cacheHit"))
                        && (Boolean.TRUE.equals(row.get("clientAttemptObserved"))
                                || Boolean.TRUE.equals(row.get("providerReceiptObserved"))
                                || Boolean.TRUE.equals(row.get("nativeSearchCompleted"))));
        if (providerAttemptObserved) return signal.withDetail("not_observed", "raw_search_detail_unavailable");
        return webAllowed ? signal.withDetail("not_observed", "raw_detail_unavailable")
                : signal.withDetail("not_requested", "web_search_not_requested");
    }

    record PreparedTraceFrame(ChatStreamEvent event, int originalUtf8Bytes, int frameUtf8Bytes) { }

    static PreparedTraceFrame prepareTraceFrame(ObjectMapper mapper, String html, ChatStreamEvent.TraceSignal signal,
            ChatStreamEvent.PipelineSnapshot pipeline, boolean provisional)
            throws com.fasterxml.jackson.core.JsonProcessingException {
        ChatStreamEvent event = ChatStreamEvent.trace(html, signal, pipeline);
        int originalBytes = mapper.writeValueAsBytes(event).length;
        if (originalBytes <= MAX_TRACE_SSE_UTF8_BYTES) return new PreparedTraceFrame(event, originalBytes, originalBytes);
        if (provisional) return new PreparedTraceFrame(null, originalBytes, 0);

        var summary = signal.withDetail("summary_only", "sse_utf8_limit");
        event = ChatStreamEvent.trace(null, summary, pipeline);
        int bytes = mapper.writeValueAsBytes(event).length;
        if (bytes > MAX_TRACE_SSE_UTF8_BYTES) {
            var compact = new ChatStreamEvent.TraceSignal(summary.traceIdHash(), summary.requestIdHash(),
                    summary.sessionIdHash(), summary.eventCount(), summary.failureClass(), summary.reasonCode(),
                    Map.of(), summary.detailStatus(), summary.detailReason());
            event = ChatStreamEvent.trace(null, compact);
            bytes = mapper.writeValueAsBytes(event).length;
        }
        return bytes <= MAX_TRACE_SSE_UTF8_BYTES ? new PreparedTraceFrame(event, originalBytes, bytes)
                : new PreparedTraceFrame(null, originalBytes, 0);
    }

    private void publishTraceFrame(Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ChatRunExecutionContext run, String html, ChatStreamEvent.TraceSignal signal,
            ChatStreamEvent.PipelineSnapshot pipeline, boolean provisional) {
        try {
            PreparedTraceFrame frame = prepareTraceFrame(objectMapper, html, signal, pipeline, provisional);
            Sinks.EmitResult result = frame.event() == null ? null
                    : emitStampedSse(sink, run, frame.event(), !provisional);
            if (result == null || !result.isSuccess() || frame.originalUtf8Bytes() != frame.frameUtf8Bytes()) {
                log.info("Trace SSE provisional={} originalUtf8Bytes={} frameUtf8Bytes={} sinkResult={}",
                        provisional, frame.originalUtf8Bytes(), frame.frameUtf8Bytes(), result == null ? "omitted" : result);
            } else {
                log.debug("Trace SSE provisional={} frameUtf8Bytes={} sinkResult={}", provisional, frame.frameUtf8Bytes(), result);
            }
        } catch (com.fasterxml.jackson.core.JsonProcessingException | RuntimeException failure) {
            logSuppressed("stream.traceFrame");
        }
    }

    private static ServerSentEvent<ChatStreamEvent> sse(ChatStreamEvent e) {
        return ServerSentEvent.<ChatStreamEvent>builder(e).event(e.type()).build();
    }

    private static ServerSentEvent<ChatStreamEvent> sse(
            ChatRunExecutionContext context,
            ChatStreamEvent e,
            boolean allowCommitting) {
        ServerSentEvent<ChatStreamEvent> raw = sse(e);
        return context == null ? raw : context.stampStreamFrame(raw, allowCommitting);
    }

    private static Sinks.EmitResult emitStampedSse(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ChatRunExecutionContext context,
            ChatStreamEvent event,
            boolean allowCommitting) {
        if (sink == null || event == null) {
            return Sinks.EmitResult.FAIL_TERMINATED;
        }
        synchronized (sink) {
            ServerSentEvent<ChatStreamEvent> stamped = sse(context, event, allowCommitting);
            return stamped == null ? Sinks.EmitResult.FAIL_CANCELLED : sink.tryEmitNext(stamped);
        }
    }

    static long resolveAttachAfterSeq(String lastEventIdHeader, String afterSeqParam) {
        Long headerSeq = parseOptionalCursor(lastEventIdHeader);
        Long paramSeq = parseOptionalCursor(afterSeqParam);
        if (headerSeq != null && headerSeq < 0L) return -1L;
        if (paramSeq != null && paramSeq < 0L) return -1L;
        if (headerSeq != null && paramSeq != null && !headerSeq.equals(paramSeq)) {
            return -1L;
        }
        if (headerSeq != null) return headerSeq;
        if (paramSeq != null) return paramSeq;
        return 0L;
    }

    private static Long parseOptionalCursor(String raw) {
        if (raw == null || raw.isBlank()) return null;
        String trimmed = raw.trim();
        if (trimmed.length() > 18) return -1L;
        for (int i = 0; i < trimmed.length(); i++) {
            char c = trimmed.charAt(i);
            if (c < '0' || c > '9') return -1L;
        }
        try {
            long parsed = Long.parseLong(trimmed);
            return parsed < 0L || parsed > 1_000_000_000L ? -1L : parsed;
        } catch (NumberFormatException invalid) {
            return -1L;
        }
    }

    private static Flux<ServerSentEvent<ChatStreamEvent>> rejectActiveStreamBeforeDispatch(
            HttpServletRequest request, Long sessionId) {
        String reason = ChatGenerationAdmissionFilter.retireBeforeDispatch(request)
                ? "run_active_before_dispatch" : "run_active";
        return errorFinalFlux(reason, sessionId);
    }

    // 종료 쌍 보장: sink 생성 전 조기 반환도 BB와 같은 error -> final 2건을 낸다.
    private static Flux<ServerSentEvent<ChatStreamEvent>> errorFinalFlux(String reasonCode, Long sessionId) {
        return Flux.just(sse(ChatStreamEvent.error(reasonCode)),
                sse(ChatStreamEvent.doneWithAnswer("", null, false, sessionId,
                        null, null, LearningContextMetadata.empty(), List.of(), null)));
    }

    static ServerSentEvent<ChatStreamEvent> projectTraceForSubscriber(
            ServerSentEvent<ChatStreamEvent> event, boolean mayReadTraceHtml) {
        ChatStreamEvent data = event == null ? null : event.data();
        if (mayReadTraceHtml || data == null || (data.html() == null && data.debugFxSignal() == null
                && (data.transformerBlocks() == null || data.transformerBlocks().isEmpty()))) {
            return event;
        }
        var publicBlocks = ChatStreamSignalBuilder.projectPublicTransformerBlocks(data.transformerBlocks());
        ChatStreamEvent projected = new ChatStreamEvent(
                data.type(), data.data(), null, data.modelUsed(), data.ragUsed(),
                data.sessionId(), data.answerMode(), data.traceTurnId(),
                data.learningContext(), data.evidence(), data.statusSignal(),
                data.traceSignal(), data.scoreDelta(), data.pipelineSnapshot(),
                null, publicBlocks, data.selectionEntropySignal(),
                data.generationTermination(), data.observation(), data.evidenceHint(), data.googleSearchRescue(),
                data.answerPersistence(), data.executionEvent());
        return ServerSentEvent.<ChatStreamEvent>builder(projected)
                .event(event.event()).id(event.id()).retry(event.retry())
                .comment(event.comment()).build();
    }

    private static SelectionEntropyProjection writeSelectionEntropyProjection(
            SelectionEntropy entropy,
            SelectionDecisionLedger ledger,
            boolean terminal) {
        SelectionEntropyProjection projection =
                SelectionEntropyProjection.from(entropy, ledger, terminal, false);
        SelectionEntropyTraceSupport.write(projection);
        return projection;
    }

    private static ServerSentEvent<ChatStreamEvent> selectionEntropyEvent() {
        ChatStreamEvent.SelectionEntropySignal signal =
                ChatStreamSignalBuilder.buildSelectionEntropySignal(TraceStore.getAll());
        return signal == null ? null : sse(ChatStreamEvent.selectionEntropy(signal));
    }

    private static void emitSelectionEntropy(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink) {
        ServerSentEvent<ChatStreamEvent> event = selectionEntropyEvent();
        if (sink != null && event != null) {
            sink.tryEmitNext(event);
        }
    }

    private boolean emitPreAcknowledgementCancellation(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ChatRunExecutionContext runContext,
            SelectionEntropy entropy,
            SelectionDecisionLedger ledger,
            com.abandonware.ai.addons.budget.TimeBudget budget,
            long streamStartedNs) {
        List<ServerSentEvent<ChatStreamEvent>> events = new ArrayList<>();
        try {
            writeSelectionEntropyProjection(entropy, ledger, false);
            ServerSentEvent<ChatStreamEvent> selectionEvent = selectionEntropyEvent();
            if (selectionEvent != null) {
                events.add(selectionEvent);
            }
        } catch (Throwable ignore) {
            logSuppressed("stream.preAckCancellation");
        }
        events.addAll(streamCancelledEvents(budget, streamStartedNs));
        boolean cancelled = runContext != null
                && runRegistry != null
                && runRegistry.cancelIfUnacknowledged(runContext, events);
        if (!cancelled) {
            return false;
        }
        for (ServerSentEvent<ChatStreamEvent> event : events) {
            if (sink != null) {
                sink.tryEmitNext(event);
            }
        }
        recordRunTerminal(runContext, "cancelled");
        return true;
    }

    TraceContext attachStreamTraceContext(String sid, String traceId) {
        return TraceContext.attach(sid, traceId);
    }

    static ChatStreamEvent buildDebugFxEvent(
            java.util.Map<String, Object> meta,
            ChatStreamEvent.TraceSignal traceSignal,
            ChatStreamEvent.PipelineSnapshot pipelineSnapshot) {
        ChatStreamEvent.DebugFxSignal signal =
                ChatStreamSignalBuilder.buildDebugFxSignal(meta, traceSignal, pipelineSnapshot);
        return signal == null ? null : ChatStreamEvent.debugFx(signal);
    }

    private void attachDebugAiMatrixTrace(java.util.Map<String, Object> meta, String stage) {
        if (meta == null || debugAiMetricsService == null) {
            return;
        }
        try {
            java.util.Map<String, Object> compact = debugAiMetricsService.compactSnapshot(80, 300_000L);
            mirrorDebugAiMetricsCompact(meta, compact);
            mirrorDebugAiTraceMemoryCompact(meta, compact);
        } catch (Exception ignore) {
            logSuppressed(stage + ".debugAiMatrixTrace");
        }
    }

    private static void mirrorDebugAiMetricsCompact(
            java.util.Map<String, Object> meta,
            java.util.Map<String, Object> compact) {
        if (meta == null || compact == null || compact.isEmpty()) {
            return;
        }
        putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.count", compact.get("virtualMatrixCount"));
        putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.chunkSize", compact.get("virtualMatrixChunkSize"));
        putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.chunkCount", compact.get("virtualMatrixChunkCount"));
        putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.weightedScore", compact.get("virtualMatrixWeightedScore"));
        putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.decision", compact.get("virtualMatrixDecision"));
        java.util.Map<String, Object> hotChunk = firstMap(compact.get("virtualMatrixHotChunks"));
        putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.hotChunkIndex", hotChunk.get("chunkIndex"));
        putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.hotChunkRiskScore", hotChunk.get("riskScore"));
        if (meta.containsKey("debug.ai.metrics.virtualMatrix.count")
                || meta.containsKey("debug.ai.metrics.virtualMatrix.decision")) {
            putMetaAndTrace(meta, "debug.ai.metrics.virtualMatrix.agentVisible", Boolean.TRUE);
        }
    }

    private static void mirrorDebugAiTraceMemoryCompact(
            java.util.Map<String, Object> meta,
            java.util.Map<String, Object> compact) {
        if (meta == null || compact == null || compact.isEmpty()) {
            return;
        }
        java.util.Map<String, Object> diagnostics = mapValue(compact.get("traceMemoryDiagnostics"));
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.traceMemory.routeDecision",
                diagnostics.get("routeDecision"));
        putMetaAndTrace(meta, "debug.ai.agentDebugEvidence.traceMemory.routeDecision",
                diagnostics.get("routeDecision"));
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.traceMemory.cfvmOffered",
                diagnostics.get("cfvmOffered"));
        putMetaAndTrace(meta, "debug.ai.agentDebugEvidence.traceMemory.cfvmOffered",
                diagnostics.get("cfvmOffered"));
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.traceMemory.cfvmPatternId",
                diagnostics.get("cfvmPatternId"));
        putMetaAndTrace(meta, "debug.ai.agentDebugEvidence.traceMemory.cfvmPatternId",
                diagnostics.get("cfvmPatternId"));
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.traceMemory.virtualCheckpointLatestKey",
                diagnostics.get("virtualCheckpointKey"));
        putMetaAndTrace(meta, "debug.ai.agentDebugEvidence.traceMemory.virtualCheckpointLatestKey",
                diagnostics.get("virtualCheckpointKey"));
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.traceMemory.virtualCheckpointLatestStage",
                diagnostics.get("virtualCheckpointStage"));
        putMetaAndTrace(meta, "debug.ai.agentDebugEvidence.traceMemory.virtualCheckpointLatestStage",
                diagnostics.get("virtualCheckpointStage"));
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.traceMemory.virtualCheckpointLatestPhase",
                diagnostics.get("virtualCheckpointPhase"));
        putMetaAndTrace(meta, "debug.ai.agentDebugEvidence.traceMemory.virtualCheckpointLatestPhase",
                diagnostics.get("virtualCheckpointPhase"));
    }

    private static void mirrorAgentVisibleDebugEvidenceForStream(
            java.util.Map<String, Object> meta,
            String stage) {
        if (meta == null) {
            return;
        }
        try {
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.browser.status",
                    "debug.ai.agentDebugEvidence.external.browser.status");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.browser.evidenceNeeded",
                    "debug.ai.agentDebugEvidence.external.browser.evidenceNeeded");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.browser.nextAction",
                    "debug.ai.agentDebugEvidence.external.browser.nextAction");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.computerUse.status",
                    "debug.ai.agentDebugEvidence.external.computerUse.status");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.computerUse.evidenceNeeded",
                    "debug.ai.agentDebugEvidence.external.computerUse.evidenceNeeded");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.computerUse.nextAction",
                    "debug.ai.agentDebugEvidence.external.computerUse.nextAction");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.supabase.status",
                    "debug.ai.agentDebugEvidence.external.supabase.status");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.supabase.evidenceNeeded",
                    "debug.ai.agentDebugEvidence.external.supabase.evidenceNeeded");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.external.supabase.nextAction",
                    "debug.ai.agentDebugEvidence.external.supabase.nextAction");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.agentDbContext.status",
                    "debug.ai.agentDebugEvidence.agentDbContext.status");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.agentDbContext.reason",
                    "debug.ai.agentDebugEvidence.agentDbContext.reason");
            mirrorTracePair(meta,
                    "prompt.agentDebugEvidence.agentDbContext.nextAction",
                    "debug.ai.agentDebugEvidence.agentDbContext.nextAction");
        } catch (Exception ignore) {
            logSuppressed(stage + ".agentVisibleMirror");
        }
    }

    private static ChatStreamEvent ensureFinalAgentVisibleDebugFxFallbacks(
            ChatStreamEvent finalDebugFxEvent,
            java.util.Map<String, Object> extraMeta) {
        if (finalDebugFxEvent != null) {
            return finalDebugFxEvent;
        }
        return buildDebugFxEvent(extraMeta, null, null);
    }

    private void recordVisibleModelSemanticOutcome(
            java.util.Map<String, Object> finalMeta,
            String answer,
            String modelUsed,
            String timelineId,
            ModelRuntimeHealthTracker.SemanticTerminalState terminalState,
            boolean persistenceAccepted,
            boolean deliveryAccepted,
            boolean ragControlHeld,
            boolean localFallback) {
        if (modelRuntimeHealthTracker == null) {
            return;
        }
        try {
            ModelRuntimeHealthTracker.VerificationPolicy verificationPolicy =
                    semanticVerificationPolicy(finalMeta);
            boolean verifierAccepted = Boolean.TRUE.equals(finalMeta == null
                    ? null
                    : finalMeta.get("finalAnswer.verificationAcceptedForMemory"));
            boolean releaseAllowed = Boolean.TRUE.equals(finalMeta == null
                    ? null
                    : finalMeta.get("finalAnswer.releaseAllowed"));
            modelRuntimeHealthTracker.recordSemanticOutcome(
                    timelineId,
                    modelUsed,
                    new ModelRuntimeHealthTracker.SemanticOutcome(
                            !localFallback && isEligibleSemanticModelAnswer(answer, modelUsed),
                            terminalState,
                            verificationPolicy,
                            verifierAccepted,
                            releaseAllowed && !ragControlHeld,
                            persistenceAccepted,
                            deliveryAccepted));
        } catch (RuntimeException ex) {
            logSuppressed("modelRuntimeHealth.semanticOutcome");
        }
    }

    private static ModelRuntimeHealthTracker.VerificationPolicy semanticVerificationPolicy(
            java.util.Map<String, Object> finalMeta) {
        if (finalMeta == null) {
            return null;
        }
        String releaseStatus = normalizedSemanticMeta(finalMeta.get("finalAnswer.releaseStatus"));
        String releaseReason = normalizedSemanticMeta(finalMeta.get("finalAnswer.releaseReason"));
        if ("not_required".equals(releaseStatus)
                && "verification_not_required".equals(releaseReason)) {
            return ModelRuntimeHealthTracker.VerificationPolicy.NOT_REQUIRED;
        }
        if ("approve".equals(releaseStatus)
                && "verification_accepted".equals(releaseReason)) {
            return ModelRuntimeHealthTracker.VerificationPolicy.REQUIRED;
        }
        return null;
    }

    private static String normalizedSemanticMeta(Object value) {
        return value == null ? "" : String.valueOf(value).trim().toLowerCase(java.util.Locale.ROOT);
    }

    private static boolean isEligibleSemanticModelAnswer(String answer, String modelUsed) {
        if (answer == null || answer.isBlank() || modelUsed == null || modelUsed.isBlank()) {
            return false;
        }
        String lower = modelUsed.trim().toLowerCase(java.util.Locale.ROOT);
        return !lower.contains("fallback")
                && !lower.contains("cancel")
                && !lower.contains("error")
                && !lower.contains("fail")
                && !lower.contains("embedding");
    }

    private String beginModelRequestTimeline(String requestId, String sessionId, String modelId) {
        if (modelRuntimeHealthTracker == null) {
            return null;
        }
        try {
            String timelineId = modelRuntimeHealthTracker.beginRequestTimeline(requestId, sessionId);
            TraceStore.putInternal(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, timelineId);
            modelRuntimeHealthTracker.recordRequestPhase(
                    timelineId, "dispatch", modelId, null, "none");
            return timelineId;
        } catch (RuntimeException ex) {
            logSuppressed("modelRequestTimeline.dispatch");
            return null;
        }
    }

    static void attachModelRequestAttemptSummary(
            ModelRuntimeHealthTracker tracker,
            java.util.Map<String, Object> meta,
            String timelineId) {
        if (tracker == null || meta == null || timelineId == null || timelineId.isBlank()) {
            return;
        }
        try {
            java.util.List<java.util.Map<String, Object>> summary =
                    ChatStreamSignalBuilder.summarizeRequestAttempts(
                            tracker.redactedRequestAttemptLedger(timelineId));
            if (!summary.isEmpty()) {
                meta.put(ChatStreamSignalBuilder.REQUEST_ATTEMPT_SUMMARY_KEY, summary);
            }
        } catch (RuntimeException ex) {
            logSuppressed("modelRequestTimeline.summary");
        }
    }

    private void recordModelRequestTerminal(String terminalClass, String timelineId, String modelId) {
        if (modelRuntimeHealthTracker == null || timelineId == null || timelineId.isBlank()) {
            return;
        }
        try {
            modelRuntimeHealthTracker.recordRequestPhase(
                    timelineId, "terminal", modelId, null, terminalClass);
        } catch (RuntimeException ex) {
            logSuppressed("modelRequestTimeline.terminal");
        }
    }

    static void logStreamFailureDiagnostics(Throwable failure) {
        String error = String.valueOf(failure);
        log.error("[AWX][chat] stream-failed type={} error={} causeClasses={} appFrame={}",
                failure.getClass().getSimpleName(),
                String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(error), error.length()),
                streamFailureCauseClasses(failure), streamFailureAppFrame(failure));
    }

    static String streamFailureCauseClasses(Throwable failure) {
        java.util.List<String> classes = new java.util.ArrayList<>();
        for (int depth = 0; failure != null && depth < 5; depth++) {
            classes.add(failure.getClass().getName());
            if (failure.getCause() == failure) break;
            failure = failure.getCause();
        }
        return String.join(">", classes);
    }

    static String streamFailureAppFrame(Throwable failure) {
        java.util.List<Throwable> causes = new java.util.ArrayList<>();
        for (int depth = 0; failure != null && depth < 5; depth++) {
            causes.add(failure);
            if (failure.getCause() == failure) break;
            failure = failure.getCause();
        }
        for (int i = causes.size() - 1; i >= 0; i--) {
            for (StackTraceElement frame : causes.get(i).getStackTrace()) {
                if (frame.getClassName().startsWith("com.example.")
                        || frame.getClassName().startsWith("ai.abandonware.")
                        || frame.getClassName().startsWith("com.abandonware.")) {
                    return frame.getClassName() + "#" + frame.getMethodName() + ":" + frame.getLineNumber();
                }
            }
        }
        return "not_observed";
    }

    Sinks.EmitResult emitStreamEvent(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ServerSentEvent<ChatStreamEvent> event) {
        return sink == null ? Sinks.EmitResult.FAIL_TERMINATED : sink.tryEmitNext(event);
    }

    Sinks.EmitResult emitTokenStreamEvent(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ServerSentEvent<ChatStreamEvent> event) {
        return sink == null ? Sinks.EmitResult.FAIL_TERMINATED : sink.tryEmitNext(event);
    }

    Sinks.EmitResult emitFinalStreamEvent(
            ChatRunExecutionContext runContext,
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ServerSentEvent<ChatStreamEvent> event,
            boolean clientDetached) {
        if (runContext != null && !runContext.claimTerminalEvent("delivery_pending")) {
            TraceStore.put("chat.stream.outcome.duplicateSuppressed", true);
            return Sinks.EmitResult.FAIL_CANCELLED;
        }
        Sinks.EmitResult result = emitStreamEvent(sink, event);
        if (runContext != null) {
            runContext.recordFinalEmit(result.name(), clientDetached);
        }
        TraceStore.put("chat.stream.outcome.finalEmitResult",
                result.name().toLowerCase(java.util.Locale.ROOT));
        TraceStore.put("chat.stream.outcome.finalDeliveryAccepted", false);
        TraceStore.put("chat.stream.outcome.finalDeliveryFailureReason",
                result.isSuccess() ? clientDetached ? "client_detached" : "ack_pending" : "final_emit_failed");
        return result;
    }

    private static void recordRunTerminal(ChatRunExecutionContext runContext, String reason) {
        if (runContext != null) {
            runContext.recordTerminalWithoutFinal(reason);
        }
    }

    private static final class AnswerPersistenceException extends RuntimeException {
        AnswerPersistenceException() { this(null); }
        AnswerPersistenceException(Throwable cause) { super("answer_persistence_failed", cause); }
    }

    private ResponseEntity<ChatResponseDto> answerPersistenceFailed(ChatRequestDto request) {
        return withChatCorrelationHeaders(ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE), request)
                .body(new ChatResponseDto("answer_persistence_failed", null, "error-model", false)
                        .withAnswerPersistence(ChatResponseDto.AnswerPersistence.FAILED));
    }

    /**
     * API->fallback 전환이 같은 워커 스레드 TraceStore에 기록되면 사용자에게
     * 상태(status/model_fallback)로 정확히 한 번 알린다. 답변 텍스트·라우팅 순서는 건드리지 않는다.
     */
    private void emitFallbackSwitchNotice(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            com.abandonware.ai.addons.budget.TimeBudget capturedBudget,
            long streamStartedNs) {
        try {
            Object succeeded = TraceStore.get("llm.gateway.fallback.succeeded");
            Object count = TraceStore.get("llm.gateway.fallback.count");
            if (!Boolean.TRUE.equals(succeeded)
                    && !(count instanceof Number n && n.intValue() > 0)) {
                return;
            }
            Object reasonMeta = TraceStore.get("llm.gateway.fallbackReason");
            if (reasonMeta == null) {
                reasonMeta = TraceStore.get("llm.gateway.fallbackAware.primaryFailure");
            }
            String message = "model fallback "
                    + traceLabelOr(TraceStore.get("llm.gateway.fallback.fromRoute"), "primary")
                    + " -> "
                    + traceLabelOr(TraceStore.get("llm.gateway.fallback.selectedRoute"), "fallback")
                    + " (" + traceLabelOr(reasonMeta, "unknown") + ")";
            Long remainingMs = capturedBudget == null ? null : capturedBudget.remainingMillis();
            long tookMs = Math.max(0L, (System.nanoTime() - streamStartedNs) / 1_000_000L);
            sink.tryEmitNext(sse(ChatStreamEvent.status(ChatStreamEvent.StatusSignal.of(
                    "stream", "model_fallback", message, remainingMs, tookMs, false))));
        } catch (Throwable ignore) {
            logSuppressed("stream.fallbackSwitch.status");
        }
    }

    private static String traceLabelOr(Object value, String fallback) {
        String text = value == null ? null : String.valueOf(value).trim();
        return text == null || text.isBlank() ? fallback : text;
    }

    /**
     * 세션 디버그 증거를 exactly-once로 기록한다. 여러 종료 경로(성공/취소/오류/
     * 라이프사이클 실패)가 동시에 호출해도 once 가드가 첫 호출만 통과시킨다.
     * 레코더가 없거나 쓰기 실패여도 채팅 흐름에 영향을 주지 않는다.
     */
    /**
     * 요청 중간의 TraceStore.clear()가 세션 증거를 비우지 않도록 지우기 직전
     * 스냅샷을 보관한다(마지막으로 관측된 비어있지 않은 맵이 남는다).
     */
    private static void stashStreamTraceSnapshot(
            AtomicReference<java.util.Map<String, Object>> stash) {
        try {
            java.util.Map<String, Object> meta = TraceStore.getAll();
            if (stash != null && meta != null && !meta.isEmpty()) {
                stash.set(meta);
            }
        } catch (Throwable ignore) {
            logSuppressed("stream.traceStash");
        }
    }

    /** Carry only this request's bounded reconstruction packet across the existing clear. */
    private static void withPersistenceTraceContext(java.util.Map<String, Object> captured,
            java.util.Map<String, Object> persistedMeta, Runnable persistence) {
        java.util.Map<String, Object> previous = TraceStore.context();
        java.util.Map<String, Object> scoped = new java.util.concurrent.ConcurrentHashMap<>(previous);
        if (captured != null) captured.forEach((key, value) -> {
            if (key.startsWith("decision.reconstruction.")) scoped.put(key, value);
        });
        TraceStore.installContext(scoped);
        try { persistence.run(); }
        finally {
            try {
                scoped.forEach((key, value) -> {
                    if (key.startsWith("decision.reconstruction.")) {
                        if (captured != null) captured.put(key, value);
                        if (persistedMeta != null) persistedMeta.put(key, value);
                    }
                });
            } catch (RuntimeException ignored) { logSuppressed("stream.persistenceTraceCopy"); }
            finally { TraceStore.installContext(previous); }
        }
    }

    /** 종료 시점의 live 트레이스와 보관된 스냅샷을 합친다(동일 키는 live 우선). */
    private static java.util.Map<String, Object> mergeStreamTraceMeta(
            java.util.Map<String, Object> stashed) {
        java.util.Map<String, Object> live = TraceStore.getAll();
        if (stashed == null || stashed.isEmpty()) {
            return live;
        }
        java.util.Map<String, Object> merged = new java.util.LinkedHashMap<>(stashed);
        if (live != null) {
            merged.putAll(live);
        }
        return merged;
    }

    private void emitChatSessionTrace(AtomicBoolean once, String surface, Long sessionId,
            ChatRunExecutionContext run, String requestedModel, String effectiveModel,
            Boolean ragEnabled, String outcome, java.util.Map<String, Object> meta) {
        try {
            if (chatSessionTraceRecorder == null || once == null || !once.compareAndSet(false, true)) {
                return;
            }
            chatSessionTraceRecorder.recordTerminal(surface, sessionId,
                    run == null ? null : run.clientToken(), requestedModel, effectiveModel,
                    ragEnabled, outcome, meta);
        } catch (Throwable ignore) {
            logSuppressed("chat.sessionTrace.emit");
        }
    }

    private static boolean isVisibleLocalModelSuccess(String answer, String modelUsed) {
        if (answer == null || answer.isBlank() || modelUsed == null || modelUsed.isBlank()) {
            return false;
        }
        String lower = modelUsed.trim().toLowerCase(java.util.Locale.ROOT);
        if (lower.contains("fallback")
                || lower.contains("cancel")
                || lower.contains("error")
                || lower.contains("fail")
                || lower.contains("embedding")
                || ModelCapabilities.isRemoteLookingModelId(lower)) {
            return false;
        }
        boolean qwenFamily = lower.contains("qwen");
        boolean gemmaFamily = lower.contains("gemma");
        boolean directOllamaTag = (qwenFamily || gemmaFamily)
                && (lower.startsWith("qwen") || lower.startsWith("gemma"))
                && lower.contains(":")
                && !lower.contains("/");
        return lower.contains("ollama") || directOllamaTag;
    }

    private static void clearLocalLlmOperatorActionAfterVisibleSuccess(
            java.util.Map<String, Object> meta,
            String answer,
            String modelUsed) {
        if (meta == null
                || !isVisibleLocalModelSuccess(answer, modelUsed)
                || hasObservedRequestFallback(meta)) {
            return;
        }
        putMetaAndTrace(meta, "llm.localSmoke.operatorAction.triggered", Boolean.FALSE);
        putMetaAndTrace(meta, "llm.localSmoke.operatorAction.failureClass", "none");
        putMetaAndTrace(meta, "llm.localSmoke.operatorAction.nextAction", "none");
        putMetaAndTrace(meta, "llm.localSmoke.operatorAction.actionScore", 0);
        putMetaAndTrace(meta, "llm.localSmoke.operatorAction.triggerReason", "native_success");
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.localLlm.operatorAction.triggered", Boolean.FALSE);
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.localLlm.operatorAction.failureClass", "none");
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.localLlm.operatorAction.nextAction", "none");
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.localLlm.operatorAction.actionScore", 0);
        putMetaAndTrace(meta, "prompt.agentDebugEvidence.localLlm.operatorAction.triggerReason", "native_success");
    }

    private static boolean hasObservedRequestFallback(java.util.Map<String, Object> meta) {
        Object value = meta.get(ChatStreamSignalBuilder.REQUEST_ATTEMPT_SUMMARY_KEY);
        if (!(value instanceof java.util.Collection<?> rows)) {
            return false;
        }
        int inspected = 0;
        for (Object candidate : rows) {
            if (inspected++ >= 8) {
                break;
            }
            if (candidate instanceof java.util.Map<?, ?> row
                    && Boolean.TRUE.equals(row.get("trusted"))
                    && Boolean.TRUE.equals(row.get("attemptObserved"))
                    && "fallback".equals(String.valueOf(row.get("lane")))) {
                return true;
            }
        }
        return false;
    }

    private static void mirrorTracePair(java.util.Map<String, Object> meta, String promptKey, String mirrorKey) {
        Object value = firstNonNullValue(meta.get(promptKey), TraceStore.get(promptKey), meta.get(mirrorKey), TraceStore.get(mirrorKey));
        putMetaAndTrace(meta, promptKey, value);
        putMetaAndTrace(meta, mirrorKey, value);
    }

    private static void putMetaAndTrace(java.util.Map<String, Object> meta, String key, Object value) {
        if (meta == null || key == null || value == null) {
            return;
        }
        Object safe = safeDebugMetaValue(key, value);
        if (safe == null) {
            return;
        }
        meta.put(key, safe);
        try {
            TraceStore.put(key, safe);
        } catch (Exception ignore) {
            logSuppressed(key);
        }
    }

    private static Object safeDebugMetaValue(String key, Object value) {
        if (value instanceof Number || value instanceof Boolean) {
            return value;
        }
        String safe = SafeRedactor.traceLabelOrFallback(value, null);
        if (safe == null || safe.isBlank()) {
            return null;
        }
        return safe;
    }

    private static Object firstNonNullValue(Object... values) {
        if (values == null) {
            return null;
        }
        for (Object value : values) {
            if (value != null) {
                return value;
            }
        }
        return null;
    }

    private static java.util.Map<String, Object> mapValue(Object value) {
        if (!(value instanceof java.util.Map<?, ?> map)) {
            return java.util.Map.of();
        }
        java.util.Map<String, Object> out = new java.util.LinkedHashMap<>();
        for (java.util.Map.Entry<?, ?> entry : map.entrySet()) {
            if (entry != null && entry.getKey() != null) {
                out.put(String.valueOf(entry.getKey()), entry.getValue());
            }
        }
        return out;
    }

    private static java.util.Map<String, Object> firstMap(Object value) {
        if (!(value instanceof Iterable<?> iterable)) {
            return java.util.Map.of();
        }
        for (Object item : iterable) {
            if (item instanceof java.util.Map<?, ?> map) {
                return mapValue(map);
            }
        }
        return java.util.Map.of();
    }

    private static void emitObservedRagStage(Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
                                             ChatRunExecutionContext runContext,
                                             ChatStreamEvent.StatusSignal signal,
                                             boolean inspector,
                                             Map<String, Long> searchOperations) {
        String lifecycle = switch (signal.code()) {
            case "source_search_started", "search_expansion_started" -> "STARTED";
            case "source_search_completed", "search_expansion_completed" -> "COMPLETED";
            case "source_search_partial", "search_expansion_partial" -> "PARTIAL";
            case "source_search_failed", "search_expansion_failed" -> "FAILED";
            default -> null;
        };
        if (lifecycle != null) {
            emitSearchLifecycle(sink, runContext, signal, lifecycle, searchOperations);
            return;
        }
        if (!inspector) return;
        switch (signal.code()) {
            case "question_analysis_started", "search_strategy_started",
                    "search_verification_started", "answer_generation_started" ->
                    emitPublicProgressWithExecution(sink, runContext, signal, signal.code(), null);
            case "prompt_complete" -> {
                emitStampedSse(sink, runContext, ChatStreamEvent.status(signal), false);
                emitPublicProgressWithExecution(sink, runContext, signal, "answer_preparation_ready", null);
            }
            default -> emitStampedSse(sink, runContext, ChatStreamEvent.status(signal), false);
        }
    }

    private static void emitSearchLifecycle(Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ChatRunExecutionContext runContext, ChatStreamEvent.StatusSignal signal,
            String lifecycle, Map<String, Long> searchOperations) {
        String task = runContext.taskIdHash();
        if (task == null) return;
        boolean expansion = signal.code().startsWith("search_expansion_");
        String operationKey = expansion ? "search_expansion:" + signal.message() : "source_search";
        String operation = SafeRedactor.hashValue(task + ":" + operationKey);
        boolean started = "STARTED".equals(lifecycle);
        synchronized (searchOperations) {
            Long startedAt = searchOperations.get(operation);
            // A null value records an already closed operation. Never close an unobserved start.
            if (started ? searchOperations.containsKey(operation) : startedAt == null) return;
            long observedAt = System.nanoTime();
            Long duration = started ? null : Math.max(0L, (observedAt - startedAt) / 1_000_000L);
            String narration = started ? (expansion ? "근거 보강을 위해 추가 자료 탐색을 시작했습니다."
                    : "질문과 관련된 참고 자료를 탐색하고 있습니다.") : null;
            var execution = new ChatStreamEvent.ExecutionEventSignal(
                    started ? "SEARCH_STARTED" : "SEARCH_COMPLETED", lifecycle, "retrieval:rag", operation,
                    task, null, System.currentTimeMillis(), null, duration, signal.code(), null, null, narration);
            if (emitPublicProgressWithExecution(sink, runContext, signal, signal.code(), execution).isSuccess()) {
                searchOperations.put(operation, started ? observedAt : null);
            }
        }
    }

    private static Sinks.EmitResult emitPublicProgressWithExecution(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ChatRunExecutionContext runContext,
            ChatStreamEvent.StatusSignal source,
            String code,
            ChatStreamEvent.ExecutionEventSignal executionSignal) {
        ChatStreamEvent event = ChatStreamEvent.status(ChatStreamEvent.StatusSignal.of(
                "progress", code, code, source.remainingMs(), source.tookMs(), false));
        if (executionSignal != null) {
            event = event.withExecutionEvent(executionSignal);
        }
        return emitStampedSse(sink, runContext, event, false);
    }

    private static void emitDefaultModelWaitStatus(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            com.abandonware.ai.addons.budget.TimeBudget budget,
            long streamStartedNs) {
        if (sink == null) {
            return;
        }
        try {
            Long remainingMs = budget == null ? null : budget.remainingMillis();
            long tookMs = Math.max(0L, (System.nanoTime() - streamStartedNs) / 1_000_000L);
            ChatStreamEvent.StatusSignal waitSignal = ChatStreamEvent.StatusSignal.of(
                    "llm",
                    DEFAULT_MODEL_WAIT_STATUS_CODE,
                    DEFAULT_MODEL_WAIT_STATUS_MESSAGE,
                    remainingMs,
                    tookMs,
                    false);
            TraceStore.put("chat.stream.defaultModel.waitStatus", true);
            TraceStore.put("chat.stream.defaultModel.waitStatus.code", DEFAULT_MODEL_WAIT_STATUS_CODE);
            java.util.Map<String, Object> waitTransformerMeta = java.util.Map.of(
                    "llm.defaultModel.waitStatus", true,
                    "llm.defaultModel.waitStatus.code", DEFAULT_MODEL_WAIT_STATUS_CODE);
            sink.tryEmitNext(sse(ChatStreamEvent.status(waitSignal)));
            sink.tryEmitNext(sse(ChatStreamEvent.thought(DEFAULT_MODEL_WAIT_STATUS_MESSAGE)));
            sink.tryEmitNext(sse(ChatStreamEvent.transformer(
                    ChatStreamSignalBuilder.buildTransformerBlocks(
                            waitTransformerMeta, waitSignal, null, null, null, null))));
        } catch (Throwable ignore) {
            logSuppressed("stream.status.defaultModelWait");
        }
    }

    private static void emitStreamQueryRewriteTransformer(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            java.util.concurrent.atomic.AtomicBoolean emitted,
            String traceId,
            String requestId,
            String sessionId) {
        if (sink == null || emitted == null) {
            return;
        }
        try {
            java.util.Map<String, Object> meta = TraceStore.getAll();
            ChatStreamEvent.TraceSignal traceSignal =
                    ChatStreamSignalBuilder.buildTraceSignal(meta, traceId, requestId, sessionId);
            ChatStreamEvent.PipelineSnapshot pipelineSnapshot =
                    ChatStreamSignalBuilder.buildPipelineSnapshot(meta, null, null, traceSignal);
            java.util.List<ChatStreamEvent.TransformerBlockSignal> blocks =
                    ChatStreamSignalBuilder.buildTransformerBlocks(
                            meta,
                            null,
                            pipelineSnapshot,
                            traceSignal,
                            null,
                            null);
            boolean hasRewrite = blocks.stream().anyMatch(block -> "rewrite".equals(block.id()));
            if (!hasRewrite || !emitted.compareAndSet(false, true)) {
                return;
            }
            sink.tryEmitNext(sse(ChatStreamEvent.transformer(blocks)));
        } catch (Exception ignore) {
            logSuppressed("stream.queryRewriteTransformer");
        }
    }

    private static void emitStreamCancelledStatus(
            Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            com.abandonware.ai.addons.budget.TimeBudget budget,
            long streamStartedNs) {
        if (sink == null) {
            return;
        }
        for (ServerSentEvent<ChatStreamEvent> event : streamCancelledEvents(budget, streamStartedNs)) {
            sink.tryEmitNext(event);
        }
    }

    private static List<ServerSentEvent<ChatStreamEvent>> streamCancelledEvents(
            com.abandonware.ai.addons.budget.TimeBudget budget,
            long streamStartedNs) {
        try {
            Long remainingMs = budget == null ? null : budget.remainingMillis();
            long tookMs = Math.max(0L, (System.nanoTime() - streamStartedNs) / 1_000_000L);
            ChatStreamEvent.StatusSignal cancelSignal = ChatStreamEvent.StatusSignal.of(
                    "stream",
                    "cancelled",
                    "stream cancelled",
                    remainingMs,
                    tookMs,
                    true);
            java.util.Map<String, Object> cancelMeta = java.util.Map.of(
                    "chat.stream.finalSuppressedAfterCancel", true,
                    "chat.stream.cancelReason", "run_registry_cancelled");
            return List.of(
                    sse(ChatStreamEvent.status(cancelSignal)),
                    sse(ChatStreamEvent.transformer(
                            ChatStreamSignalBuilder.buildTransformerBlocks(
                                    cancelMeta, cancelSignal, null, null, null, null))));
        } catch (Throwable ignore) {
            logSuppressed("stream.status.cancelledBeforeFinal");
            return List.of();
        }
    }

    static boolean isStreamCancellation(
            Throwable error,
            ChatRunExecutionContext runContext) {
        if (runContext == null || !runContext.isCancellationRequested()) {
            return false;
        }
        Throwable cursor = error;
        int depth = 0;
        while (cursor != null && depth++ < 12) {
            if (cursor instanceof java.util.concurrent.CancellationException) {
                return true;
            }
            cursor = cursor.getCause();
        }
        return false;
    }

    static boolean isStreamTransportDisconnect(Throwable error) {
        Throwable cursor = error;
        int depth = 0;
        while (cursor != null && depth++ < 12) {
            if (cursor instanceof AsyncRequestNotUsableException) {
                return true;
            }
            String message = cursor.getMessage();
            if (message != null) {
                String normalized = message.toLowerCase(Locale.ROOT);
                if (normalized.contains("connection reset")
                        || normalized.contains("broken pipe")
                        || normalized.contains("asynccontext after an error")
                        || normalized.contains("client disconnected")) {
                    return true;
                }
            }
            cursor = cursor.getCause();
        }
        return false;
    }

    static boolean isStreamLocalDeadlineExpired(
            Throwable error,
            ChatRunExecutionContext runContext) {
        if (runContext != null && runContext.isCancellationRequested()) {
            return false;
        }
        Throwable cursor = error;
        int depth = 0;
        while (cursor != null && depth++ < 12) {
            String message = cursor.getMessage();
            if (message != null) {
                String normalized = message.toLowerCase(Locale.ROOT);
                if (normalized.contains("focus_deadline_exhausted")
                        || normalized.contains("context_prepare_parent_expired")
                        || normalized.contains("request_budget_exhausted")
                        || normalized.contains("request_deadline_exhausted")) {
                    return true;
                }
            }
            cursor = cursor.getCause();
        }
        return false;
    }

    private static List<String> chunk(String s, int size) {
        if (s == null || s.isEmpty())
            return List.of();
        int n = Math.max(1, size);
        List<String> out = new ArrayList<>();
        int i = 0;
        while (i < s.length()) {
            int end = Math.min(s.length(), i + n);
            if (end < s.length() && end > i + 1 && Character.isHighSurrogate(s.charAt(end - 1))) {
                end--;
            }
            out.add(s.substring(i, end));
            i = end;
        }
        return out;
    }

    private static String firstNonBlank(String... values) {
        if (values == null) return null;
        for (String v : values) {
            if (v != null && !v.isBlank()) return v;
        }
        return null;
    }

    /**
     * Header-mode resolution for plan selection. Explicit {@code X-Jammini-Mode}
     * wins; the documented {@code X-Brave-Mode: on} switch (see plans/brave.v1.yaml
     * {@code when: request.header.X-Brave-Mode == "on"}) maps to the same "brave"
     * lane so the advertised header is not silently inert.
     */
    static String resolveJamminiMode(String jamminiModeHeader, String braveModeHeader) {
        if (jamminiModeHeader != null && !jamminiModeHeader.isBlank()) {
            return jamminiModeHeader;
        }
        if ("on".equalsIgnoreCase(braveModeHeader == null ? null : braveModeHeader.trim())) {
            return "brave";
        }
        return jamminiModeHeader;
    }

    private static ResponseEntity.BodyBuilder withChatCorrelationHeaders(
            ResponseEntity.BodyBuilder builder, ChatRequestDto req) {
        if (req != null) {
            if (req.getSessionId() != null) {
                builder.header("X-Session-Id", String.valueOf(req.getSessionId()));
            }
            String requestedModel = req.getModel();
            if (requestedModel != null && !requestedModel.isBlank()) {
                builder.header("X-Model-Used", requestedModel);
            }
        }
        return builder.header("Access-Control-Expose-Headers", EXPOSE_HEADERS);
    }

    private static void applyRequestSessionId(ChatRequestDto req, String sessionIdHeader, String conversationIdHeader) {
        if (req == null || req.getSessionId() != null) {
            return;
        }
        Long resolved = normalizeChatSessionId(firstNonBlank(sessionIdHeader, conversationIdHeader));
        if (resolved != null) {
            req.setSessionId(resolved);
        }
    }

    private static Long normalizeChatSessionId(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        String value = raw.trim();
        if (value.regionMatches(true, 0, "chat-", 0, 5)) {
            value = value.substring(5).trim();
        }
        if (!value.matches("\\d+")) {
            return null;
        }
        try {
            return Long.valueOf(value);
        } catch (NumberFormatException ignore) {
            logSuppressed("parse.normalizeChatSessionId");
            return null;
        }
    }

    private static void traceSessionNotFound(Long sessionId) {
        try {
            TraceStore.put("memory.rehydrate.reason", "session_not_found");
            if (sessionId != null) {
                TraceStore.put("memory.rehydrate.sessionHash", SafeRedactor.hash12(String.valueOf(sessionId)));
            }
        } catch (Throwable ignore) {
            logSuppressed("memory.rehydrate.traceSessionNotFound");
        }
    }

    private void updateRollingSummaryAndMaybePromote(
            Long sessionId,
            Long assistantMessageId,
            ChatRequestDto request) {
        if (sessionId == null) {
            return;
        }
        String previousPromotionHash = "";
        try {
            previousPromotionHash = historyService.getConversationMemorySnapshot(sessionId).promotionHash();
        } catch (Exception ignore) {
            logSuppressed("memory.rollingSummary.previousSnapshot");
        }
        try {
            historyService.updateRollingSummary(sessionId, assistantMessageId);
        } catch (Exception ignore) {
            logSuppressed("memory.rollingSummary.update");
            traceShadowVectorQueued(false);
            return;
        }
        boolean queued = false;
        try {
            ChatHistoryService.ConversationMemorySnapshot snapshot =
                    historyService.getConversationMemorySnapshot(sessionId);
            boolean promoted = snapshot.promoted();
            String nextPromotionHash = snapshot.promotionHash() == null ? "" : snapshot.promotionHash();
            boolean changed = promoted && !nextPromotionHash.isBlank()
                    && !java.util.Objects.equals(previousPromotionHash, nextPromotionHash);
            com.example.lms.domain.enums.MemoryMode memoryMode =
                    com.example.lms.domain.enums.MemoryMode.fromString(request == null ? null : request.getMemoryMode());
            if (sessionSummaryShadowVectorEnabled
                    && changed
                    && memoryMode != com.example.lms.domain.enums.MemoryMode.EPHEMERAL
                    && memoryReinforcementService != null
                    && snapshot.hasMemory()) {
                String sessionKey = String.format("chat-%s", sessionId);
                queued = memoryReinforcementService.reinforceSessionSummaryShadow(
                        sessionKey,
                        snapshot.shadowSnippet(),
                        nextPromotionHash,
                        sessionSummaryShadowVectorScore);
            }
        } catch (Exception ignore) {
            logSuppressed("memory.rollingSummary.shadowVector");
            queued = false;
        }
        traceShadowVectorQueued(queued);
    }

    private static void traceShadowVectorQueued(boolean queued) {
        try {
            TraceStore.put("memory.session.shadowVectorQueued", queued);
        } catch (Throwable ignore) {
            logSuppressed("memory.shadowVectorQueued.trace");
        }
    }

    // ===== internal =====
    /**
     * Overload that wires Jammini / guard headers into a GuardContext and exposes
     * it
     * via {@link GuardContextHolder} for downstream services (RAG, search, memory).
     */
    private ChatResponseDto handleChat(ChatRequestDto uiReq,
            String username,
            String clientIp,
            String preResolvedOwnerKey,
            String jamminiMode,
            String guardLevel,
            String applicationRequestId,
            String surface,
            boolean nativeResponse,
            String codexWebSearchControl,
            boolean codexRouteAdmitted,
            boolean automaticPublicSearch) {
        return handleChat(
                uiReq,
                username,
                clientIp,
                preResolvedOwnerKey,
                jamminiMode,
                guardLevel,
                applicationRequestId,
                surface,
                surface,
                nativeResponse, codexWebSearchControl, codexRouteAdmitted, automaticPublicSearch);
    }

    private ChatResponseDto handleChat(ChatRequestDto uiReq,
            String username,
            String clientIp,
            String preResolvedOwnerKey,
            String jamminiMode,
            String guardLevel,
            String applicationRequestId,
            String surface,
            String traceSurface,
            boolean nativeResponse,
            String codexWebSearchControl,
            boolean codexRouteAdmitted,
            boolean automaticPublicSearch) {
        return handleChat(
                uiReq,
                username,
                clientIp,
                preResolvedOwnerKey,
                jamminiMode,
                guardLevel,
                applicationRequestId,
                SelectionReplayRequestResolver.Resolved.standard(),
                surface, traceSurface, nativeResponse, codexWebSearchControl, codexRouteAdmitted, automaticPublicSearch);
    }

    private ChatResponseDto handleChat(ChatRequestDto uiReq,
            String username,
            String clientIp,
            String preResolvedOwnerKey,
            String jamminiMode,
            String guardLevel,
            String applicationRequestId,
            SelectionReplayRequestResolver.Resolved selectionState,
            String surface,
            boolean nativeResponse,
            String codexWebSearchControl,
            boolean codexRouteAdmitted,
            boolean automaticPublicSearch) {
        return handleChat(uiReq, username, clientIp, preResolvedOwnerKey, jamminiMode, guardLevel,
                applicationRequestId, selectionState, surface, surface, nativeResponse,
                codexWebSearchControl, codexRouteAdmitted, automaticPublicSearch);
    }

    private ChatResponseDto handleChat(ChatRequestDto uiReq,
            String username,
            String clientIp,
            String preResolvedOwnerKey,
            String jamminiMode,
            String guardLevel,
            String applicationRequestId,
            SelectionReplayRequestResolver.Resolved selectionState,
            String surface,
            String traceSurface,
            boolean nativeResponse,
            String codexWebSearchControl,
            boolean codexRouteAdmitted,
            boolean automaticPublicSearch) {
        TraceStore.put("web.codex.control", codexWebSearchControl);
        bindAttachmentOwnerIfPresent(uiReq, username, preResolvedOwnerKey);
        SelectionEntropy selectionEntropy =
                Objects.requireNonNull(selectionState, "selectionState").entropy();
        SelectionDecisionLedger selectionDecisionLedger = selectionState.ledger();
        GuardContext ctx = GuardContext.defaultContext();
        attachSelectionState(
                ctx,
                selectionEntropy,
                selectionDecisionLedger);
        if (jamminiMode != null && !jamminiMode.isBlank()) {
            ctx.setHeaderMode(jamminiMode);
            ctx.setMode(jamminiMode);
            // Simple plan mapping; can be refined to safe_autorun.v1 / brave.v1 etc.
            ctx.setPlanId(jamminiMode);
            if ("S1".equalsIgnoreCase(jamminiMode) || "safe".equalsIgnoreCase(jamminiMode)) {
                ctx.setMemoryProfile("MEMORY");
            } else if ("S2".equalsIgnoreCase(jamminiMode)
                    || "brave".equalsIgnoreCase(jamminiMode)
                    || "free".equalsIgnoreCase(jamminiMode)
                    || "zero_break".equalsIgnoreCase(jamminiMode)) {
                ctx.setMemoryProfile("NONE");
            }
        }
        if (guardLevel != null && !guardLevel.isBlank()) {
            ctx.setGuardLevel(guardLevel);
        }
        if (uiReq != null && uiReq.getMessage() != null) {
            ctx.setEntityQueryFromQuestion(uiReq.getMessage());
			// UAW: propagate raw user query for downstream orchestration/unmasking/autolearn hooks
			ctx.setUserQuery(uiReq.getMessage());
        }
        try {
            sensitiveTopicDetector.applyTo(ctx, uiReq);
        } catch (Exception ignore) {
            logSuppressed("sensitiveTopic.apply");
        }

        GuardContextHolder.set(ctx);
        try {
            writeSelectionEntropyProjection(
                    selectionEntropy, selectionDecisionLedger, false);
            return handleChat(
                    uiReq,
                    username,
                    clientIp,
                    preResolvedOwnerKey,
                    applicationRequestId,
                    selectionEntropy,
                    selectionDecisionLedger,
                    surface, traceSurface, nativeResponse, codexWebSearchControl, codexRouteAdmitted, automaticPublicSearch);
        } finally {
            GuardContextHolder.clear();
        }
    }

    private ChatResponseDto handleChat(ChatRequestDto uiReq, String username, String clientIp,
            String preResolvedOwnerKey, String applicationRequestId,
            SelectionEntropy selectionEntropy,
            SelectionDecisionLedger selectionDecisionLedger,
            String surface,
            String traceSurface,
            boolean nativeResponse,
            String codexWebSearchControl,
            boolean codexRouteAdmitted,
            boolean automaticPublicSearch) {
        long controllerStartedNs = System.nanoTime();
        com.example.lms.debug.DebugEventTracePromotionService.seedRequestedExternalEvidenceLanes(
                uiReq == null ? null : uiReq.getMessage());
        // 위치 의도에 해당하면 동의와 위치 상태를 확인한다.
        // consent, last location and reverse geocoding are evaluated via
        // LocationService.
        try {
            com.example.lms.location.intent.LocationIntent intent = locationService.detectIntent(uiReq.getMessage());
            if (intent == com.example.lms.location.intent.LocationIntent.WHERE_AM_I) {
                // Resolve the user identifier for the location lookup. Prefer the
                // authenticated principal's username (passed as 'username') and fall back
                // to any identifier encoded in the request if such a property exists.
                String userId = (username != null && !username.isBlank()) ? username : null;
                var msgOpt = locationService.answerWhereAmI(userId);
                if (msgOpt.isPresent()) {
                    // Immediate deterministic response; avoid session creation and web search.
                    return new ChatResponseDto(msgOpt.get(), null, "location:deterministic", false);
                }
                // When the personalised location message cannot be produced (no consent,
                // missing coordinate etc.), continue to the standard flow below.
            }
        } catch (Exception e) {
            // Log but do not interrupt the standard chat flow
            log.debug("handleChat: location interception failed: {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(e)), String.valueOf(e).length()));
        }


        // [PATCH] Load the session first so stored sessionMeta participates in the
        // effective request: request > session > global > default. Previously the
        // meta merge ran after mergeWithSettings, so restored values never reached
        // the DTO actually used by workflow/prompt assembly.
        ChatSession priorSession = (uiReq.getSessionId() == null)
                ? null
                : historyService.getSessionForRequest(uiReq.getSessionId());
        restoreAttachmentSelection(uiReq,priorSession,username,preResolvedOwnerKey);
        java.util.Map<String, Object> sessionMeta = (priorSession == null)
                ? null
                : mergeSessionMetaIntoRequest(priorSession, uiReq);
        ChatRequestDto dto = mergeForChatSurface(uiReq, automaticPublicSearch, priorSession, username,
                preResolvedOwnerKey);
        propagateAlwaysSearchNaverBrave(dto, GuardContextHolder.get());
        com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(dto.getExecutionMode());
        publicRequestBudgetGuard.validateChatEffective(dto);
        final boolean __hasAttachments = hasAttachments(dto);
        final boolean __localSocialReply = com.example.lms.service.NoEvidenceChatFallback.isLocalSocialReplyRequest(dto);
        final boolean __looksLikeAttachmentQ =
                ChatAttachmentQuestionDetector.looksLikeAttachmentQuestion(dto.getMessage());

        // DROP: apply plan selection + guard hints BEFORE web prefetch/search.
        PlanHints __planHints = null;
        boolean __allowWebCap = true;
        boolean __allowRagCap = true;
        try {
            GuardContext __gctx = GuardContextHolder.get();
            if (__gctx != null) {
                AnswerMode __am = AnswerMode.fromString(dto.getMode());
                QueryDomain __qd = (__gctx.isSensitiveTopic()) ? QueryDomain.SENSITIVE : QueryDomain.GENERAL;
                if (workflowOrchestrator != null && !__localSocialReply) {
                    workflowOrchestrator.ensurePlanSelected(__gctx, __am, __qd, dto.getMessage(), __hasAttachments);
                }
                if (!__localSocialReply && planHintApplier != null && __gctx.getPlanId() != null) {
                    __planHints = planHintApplier.load(__gctx.getPlanId());
                    planHintApplier.applyToGuardContext(__planHints, __gctx);
                }
            }
            __allowWebCap = (__planHints == null || __planHints.allowWeb() != Boolean.FALSE);
            __allowRagCap = (__planHints == null || __planHints.allowRag() != Boolean.FALSE);
            TraceStore.put("plan.id.preSearch", (__gctx == null ? null : __gctx.getPlanId()));
            TraceStore.put("plan.allowWeb.cap", __allowWebCap);
            TraceStore.put("plan.allowRag.cap", __allowRagCap);
        } catch (Exception ignorePlan) {
            logSuppressed("plan.preSearch");
        }


        // Build a composed message by injecting attachment contents before the user
        // question. When
        // the user specifically references the uploaded file(s) the web search flag is
        // forced
        // off. Use dynamic limits from settings with sensible fallbacks for document
        // count,
        // bytes and character thresholds.
        // attachments.inline.legacy-prepend-enabled is deprecated/no-op. Attachment evidence
        // flows through ChatWorkflow -> PromptContext.localDocs -> PromptBuilder.build(ctx).
        boolean __reqUseWeb = Boolean.TRUE.equals(dto.isUseWebSearch());
        final boolean __directDebugAnswer =
                AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(dto.getMessage());
        final boolean __directLiteralAnswer =
                ChatWorkflow.isDirectLiteralAnswerRequest(dto.getMessage());
        final boolean __directUiModeStatusAnswer =
                ChatWorkflow.isCurrentModeStatusRequest(dto.getMessage());
        final boolean __directSupabaseOperationalJudgment =
                ChatWorkflow.isSupabaseOperationalJudgmentRequest(dto.getMessage());
        boolean mixedAttachmentResearch = requestsAttachmentCorroboration(dto, __hasAttachments);
        boolean __finalUseWeb = __reqUseWeb && (!__hasAttachments || !__looksLikeAttachmentQ
                || mixedAttachmentResearch);
        __finalUseWeb = __finalUseWeb && (!__localSocialReply || automaticPublicSearch) && !__directDebugAnswer;
        __finalUseWeb = __finalUseWeb && !__directLiteralAnswer;
        __finalUseWeb = __finalUseWeb && !__directUiModeStatusAnswer;
        __finalUseWeb = __finalUseWeb && !__directSupabaseOperationalJudgment;
        // Plan cap: allowWeb/allowRag
        __finalUseWeb = __finalUseWeb && __allowWebCap;
        if (priorSession != null && ChatWorkflow.isSessionMaterialRecall(dto)) {
            __finalUseWeb = false;
            TraceStore.putInternal("retrieval.ownedSessionMaterialRecall", priorSession.getId());
        }
        if (automaticPublicSearch || mixedAttachmentResearch) {
            __finalUseWeb = __finalUseWeb && publicWebAllowed(dto, GuardContextHolder.get());
        }
        final boolean __finalUseRag = !__localSocialReply && __allowRagCap
                && Boolean.TRUE.equals(dto.isUseRag())
                && !__directDebugAnswer
                && !__directLiteralAnswer
                && !__directUiModeStatusAnswer
                && !__directSupabaseOperationalJudgment;
        final boolean __workflowUseWeb = __directUiModeStatusAnswer ? __reqUseWeb : __finalUseWeb;
        final boolean __workflowUseRag = __directUiModeStatusAnswer ? Boolean.TRUE.equals(dto.isUseRag()) : __finalUseRag;

        GuardContext __budgetContext = GuardContextHolder.get();
        publicRequestBudgetGuard.validateChatProjected(
                dto,
                __planHints,
                __budgetContext == null ? null : __budgetContext.getPlanId(),
                __workflowUseWeb,
                __workflowUseRag);

        // 세션 ID가 없으면 새로 시작하고 기존 세션은 미리 불러온 값을 사용한다.
        boolean sessionCreated = uiReq.getSessionId() == null;
        ChatSession session = (uiReq.getSessionId() == null)
                ? historyService
                        .startNewSession(dto.getMessage(), username, clientIp, preResolvedOwnerKey,
                                dto.getMemoryProfile())
                        .orElseThrow(() -> new IllegalStateException("session creation failed"))
                : priorSession;

        // 요청한 세션을 찾지 못하면 새 세션 생성을 시도한다.
        if (session == null && uiReq.getSessionId() != null) {
            traceSessionNotFound(uiReq.getSessionId());
            log.warn("Requested session was not found; creating a new session. sessionHash={}",
                    SafeRedactor.hash12(String.valueOf(uiReq.getSessionId())));
            session = historyService
                    .startNewSession(dto.getMessage(), username, clientIp, preResolvedOwnerKey, dto.getMemoryProfile())
                    .orElseThrow(() -> new IllegalStateException("session recovery failed"));
            sessionCreated = true;
        }


        ChatRunRegistry.BeginResult syncStarted = runRegistry.beginOrJoin(session.getId());
        if (!syncStarted.owner()) {
            throw new java.util.concurrent.CancellationException("run_active");
        }
        ChatRunExecutionContext syncRun = syncStarted.context();
        syncRun.setCodexWebSearchControl(codexWebSearchControl);
        if (shouldRequireChatOAuth(uiReq, dto, codexRouteAdmitted)) {
            syncRun.requireChatOAuth(
                    AttachmentOwnerIdentity.forActor(username, preResolvedOwnerKey).hash(), dto.getModel());
            if (!"off".equals(codexWebSearchControl)) {
                syncRun.allowCodexSearch(code -> {});
            }
        }
        if (nativeResponse) syncRun.requireProviderOriginalText();
        // P01_SYNC_ENTER_BEGIN
        final ChatRunRegistry.WorkerLifecycle syncWorkerLifecycle = runRegistry.workerLifecycle(syncRun);
        if (syncWorkerLifecycle != null && !syncWorkerLifecycle.enter()) {
            throw new java.util.concurrent.CancellationException("request_cancelled");
        }
        try {
        // P01_SYNC_ENTER_END
        final var priorWebEvidence = java.util.Optional.ofNullable(runRegistry.priorWebEvidence(syncRun,
                AttachmentOwnerIdentity.forActor(username, preResolvedOwnerKey).hash())).orElseGet(java.util.List::of);
        final boolean explicitNoAdditionalSearch = ConstraintRoutingResolver.hasExplicitWebSearchProhibition(dto.getMessage());
        final var priorRequest = priorEvidenceRequest(dto, priorWebEvidence, automaticPublicSearch);
        final boolean __reusePriorWeb = (priorRequest != dto || ChatWorkflow.isLocalPriorWebEvidenceRequest(dto)
                ? __allowWebCap && publicWebContentAllowed(dto, __budgetContext) : __finalUseWeb)
                && ChatWorkflow.hasReusablePriorWebEvidence(priorWebEvidence, priorRequest);
        // 세션 디버그 증거: 어느 종료 경로든 한 번만 기록한다.
        final AtomicBoolean syncTraceOnce = new AtomicBoolean(false);
        final AtomicReference<java.util.Map<String, Object>> syncTraceMetaRef = new AtomicReference<>();
        final AtomicReference<String> syncModelRef = new AtomicReference<>();
        final AtomicReference<String> syncOutcomeRef = new AtomicReference<>();
        try (ChatRunExecutionContext.Scope ignoredRunScope = ChatRunExecutionContext.bind(syncRun)) {
        // [PATCH] Ensure MDC/TraceStore session breadcrumbs follow the resolved chat session.
        try {
            if (session != null && session.getId() != null) {
                String __s = String.valueOf(session.getId());
                String __sessionKey = __s.startsWith("chat-") ? __s : (__s.matches("\\d+") ? String.format("chat-%s", __s) : __s);
                try {
                    org.slf4j.MDC.put("sid", __sessionKey);
                    org.slf4j.MDC.put("sessionId", __sessionKey);
                } catch (Throwable ignoreMdc) {
                    logSuppressed("sync.sessionBreadcrumb.mdc");
                }
                try {
                    com.example.lms.search.TraceStore.put("sid", SafeRedactor.hashValue(__sessionKey));
                } catch (Throwable ignoreTrace) {
                    logSuppressed("sync.sessionBreadcrumb.trace");
                }
            }
        } catch (Exception ignore) {
            logSuppressed("sync.sessionBreadcrumb.outer");
        }
        // [Jammini Memory Hook] session metadata merge/persist
        if (sessionMeta == null) {
            // Keep the same explicit settings contract as the streaming entry point.
            sessionMeta = mergeSessionMetaIntoRequest(session, uiReq);
        }
        try {
            session.setSessionMeta(objectMapper.writeValueAsString(sessionMeta));
            historyService.updateSessionMeta(session.getId(), sessionMeta);
        } catch (Exception e) {
            log.warn("Failed to persist session_meta for session {}: {}",
                    SafeRedactor.hashValue(String.valueOf(session.getId())), errorSummary(e));
        }

        // Bind pre-session uploads before shared sync/normal generation and later session lookup.
        boolean attachmentBound = false;
        try {
            if ((sessionCreated || mixedAttachmentResearch)
                    && uiReq.getAttachmentIds() != null
                    && !uiReq.getAttachmentIds().isEmpty()
                    && session != null && session.getId() != null) {
                attachmentBound = attachmentService.attachToSession(
                        String.valueOf(session.getId()),
                        uiReq.getAttachmentIds(),
                        AttachmentOwnerIdentity.forActor(username, preResolvedOwnerKey));
            }
        } catch (Exception ex) {
            log.debug("Failed to attach uploaded files to new session: {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(ex)), String.valueOf(ex).length()));
        }

        // Session creation already stored the first user turn.
        final Long persistedUserMessageId = session == null ? null : sessionCreated
                ? session.getInitialUserMessageId()
                : historyService.appendMessageReturningId(session.getId(), "user", dto.getMessage());
        syncRun.bindPersistedUserMessage(persistedUserMessageId);

        // 요청의 웹 검색 모드와 허용 조건으로 실제 검색 여부를 결정한다.

        int requestedTopK = (dto.getWebTopK() == null || dto.getWebTopK() <= 0) ? 5 : dto.getWebTopK();
        com.example.lms.gptsearch.dto.SearchMode sm = dto.getSearchMode();
        if (sm == null)
            sm = com.example.lms.gptsearch.dto.SearchMode.AUTO;
        final com.example.lms.gptsearch.dto.SearchMode effectiveSearchMode =
                effectiveSearchMode(dto.getMessage(), sm);
        final SearchDecision prefetchDecision = automaticPublicSearch && effectiveSearchMode == SearchMode.AUTO
                ? publicSearchDecision(dto, effectiveSearchMode, requestedTopK) : null;
        final int topKParam = prefetchDecision == null ? requestedTopK : prefetchDecision.topK();
        final boolean agentWebAuthority = !G2BrowserPreviewScope.owns(preResolvedOwnerKey) && isAdmin(
                org.springframework.security.core.context.SecurityContextHolder.getContext().getAuthentication());
        final boolean agentWebRequest = agentWebRequestAuthorized(agentWebAuthority);
        GuardContext __preSearchCtx = GuardContextHolder.get();
        markCheapSearchMode(__preSearchCtx, effectiveSearchMode, "sync.preSearch");
        // Multi-turn anchor: same carry contract as the streaming path so a
        // non-anchored follow-up never drives the prefetch with its raw text.
        final boolean normallySearch = (!__localSocialReply || automaticPublicSearch) && !__reusePriorWeb
                && (automaticPublicSearch
                        ? decidePublicWebSearch(dto, effectiveSearchMode, __finalUseWeb, topKParam, prefetchDecision)
                        : shouldUseWebForSearchMode(dto.getMessage(), effectiveSearchMode, __finalUseWeb,
                                __finalUseRag, searchDecisionService, topKParam, jevDecisionAdvisor));
        final String __prefetchAnchorSubject = (dto.getContinuedWebQuery() == null && !agentWebRequest && !__reusePriorWeb
                && ChatWorkflow.canReadPreviousTurn(dto)
                && (normallySearch || mayRecoverFollowUpSearch(
                        dto.getMessage(), effectiveSearchMode, __finalUseWeb, !nativeResponse)))
                ? resolveTurnPrefetchAnchorSubject(session, dto.getMessage(), !normallySearch)
                : null;
        final String __anchoredPrefetchMessage = dto.getContinuedWebQuery() != null
                ? dto.getContinuedWebQuery() : anchoredPrefetchQuery(dto.getMessage(), __prefetchAnchorSubject);
        if (__prefetchAnchorSubject != null) {
            TraceStore.put("chatApi.web.prefetch.topicAnchor", true);
            TraceStore.put("chatApi.web.prefetch.topicAnchorHash",
                    SafeRedactor.hash12(__prefetchAnchorSubject));
        }
        final String __providerSearchQuery = prefetchProviderSearchQuery(dto.getMessage(), __anchoredPrefetchMessage);
        final boolean attachmentWebAllowed = !mixedAttachmentResearch || attachmentBound;
        final boolean outboundAllowed = attachmentWebAllowed && !explicitNoAdditionalSearch
                && (!(automaticPublicSearch || mixedAttachmentResearch)
                || ((__preSearchCtx == null || !__preSearchCtx.isSensitiveTopic())
                        && !com.example.lms.service.guard.PIISanitizer.containsPrivateData(__providerSearchQuery)));
        final boolean performSearch = (!__localSocialReply || automaticPublicSearch) && !explicitNoAdditionalSearch
                && ((__reusePriorWeb && attachmentWebAllowed) || (outboundAllowed && shouldUseWebForTurn(dto.getMessage(),
                        __prefetchAnchorSubject, effectiveSearchMode, __finalUseWeb, normallySearch)));
        if (automaticPublicSearch) {
            TraceStore.putInternal("web.publicAdaptive", true);
            TraceStore.put("chat.search.autoDecision.initialWeb", performSearch && !__reusePriorWeb);
            if (!outboundAllowed && !explicitNoAdditionalSearch) {
                TraceStore.put("chat.search.light.reason", "private_outgoing_query");
            }
        }
        final var controllerPrefetchParent = TraceStore.context();
        final var controllerPrefetchContext = TraceStore.searchContext(controllerPrefetchParent, "retrievalExecutionId");
        final String controllerPrefetchExecutionId = (String) controllerPrefetchContext.get("retrievalExecutionId");
        final long controllerPrefetchStartedAtEpochMs = System.currentTimeMillis();
        if (performSearch) {
            recordSearchModeRewriteHint(effectiveSearchMode);
        }
        NaverSearchService.SearchResult sr;
        try {
            TraceStore.installContext(controllerPrefetchContext);
        final boolean controllerPrefetch = performSearch && !agentWebRequest && !__reusePriorWeb
                && !deferPrefetchForRequestedSource(dto.getMessage(), effectiveSearchMode);
        sr = controllerPrefetch
                ? searchPrefetch(__providerSearchQuery, topKParam, automaticPublicSearch, __prefetchAnchorSubject != null)
                : new NaverSearchService.SearchResult(List.of(), null);
        if (controllerPrefetch && sr != null) {
            List<String> rawSnips = prioritizeDomainEvidenceSnippets(dto.getMessage(), sr.snippets());
            rawSnips = completeNamedOfficialCoverageSnippets(
                    dto.getMessage(), rawSnips, topKParam, automaticPublicSearch, true);
            String __domainFallbackQuery = domainEvidenceFallbackSearchQuery(
                    dto.getMessage(), __providerSearchQuery, rawSnips);
            if (__domainFallbackQuery != null) {
                NaverSearchService.SearchResult fallbackSr = automaticPublicSearch
                        && Boolean.TRUE.equals(TraceStore.get("chat.search.providerQuery.identityBareFallback"))
                        ? searchPrefetch(__domainFallbackQuery, topKParam, true, false)
                        : webSearchProvider.searchWithTrace(__domainFallbackQuery, topKParam);
                if (fallbackSr != null && fallbackSr.snippets() != null && !fallbackSr.snippets().isEmpty()) {
                    List<String> acceptedFallback = acceptDomainEvidenceFallbackSnippets(
                            dto.getMessage(),
                            prioritizeDomainEvidenceSnippets(dto.getMessage(), fallbackSr.snippets()),
                            rawSnips);
                    if (!acceptedFallback.equals(rawSnips)) {
                        sr = fallbackSr;
                        rawSnips = acceptedFallback;
                    } else {
                        rawSnips = acceptedFallback;
                    }
                }
                rawSnips = completeNamedOfficialCoverageSnippets(
                        dto.getMessage(), rawSnips, topKParam, automaticPublicSearch, true);
            }
            sr = new NaverSearchService.SearchResult(
                    rawSnips,
                    sr.trace());
        }
        } finally {
            TraceStore.installContext(controllerPrefetchParent);
        }
        recordWebPrefetchTrace(
                "sync",
                __reqUseWeb,
                performSearch,
                __workflowUseRag,
                effectiveSearchMode,
                topKParam,
                __providerSearchQuery,
                sr == null ? List.of() : sr.snippets());

        // 답변 호출 DTO에 실제 검색 설정을 반영한다.
        final boolean __workflowUseWebForCall = __directUiModeStatusAnswer ? __workflowUseWeb : performSearch;
        ChatRequestDto scopedAnswerRequest = scopedEntityAnswerRequest(dto, __workflowUseWebForCall);
        boolean scopedEntityDefault = scopedAnswerRequest != dto;
        ChatRequestDto dtoForCall = scopedAnswerRequest.toBuilder()
                .sessionId(session.getId())
                .useRag(__workflowUseRag)
                // Override useWebSearch with the final value after attachment heuristic + plan cap
                .useWebSearch(__workflowUseWebForCall)
                .searchMode(effectiveSearchMode)
                .build();

        // ChatWorkflow may change guard flags (officialOnly/domainProfile/minCitations) after this controller
        // prefetches web snippets. In that case, re-run web search lazily.
        final NaverSearchService.SearchResult __srFinal = sr;
        final java.util.List<String> __prefetched = (__srFinal == null ? java.util.List.of() : __srFinal.snippets());

        GuardContext __prefetchCtx;
        try {
            __prefetchCtx = GuardContextHolder.get();
        } catch (Exception ignore) {
            __prefetchCtx = null;
            logSuppressed("sync.prefetchGuardContext");
        }
        final boolean __prefetchOfficial = __prefetchCtx != null && __prefetchCtx.isOfficialOnly();
        final String __prefetchDomainProfile = (__prefetchCtx == null ? null : __prefetchCtx.getDomainProfile());
        final Integer __prefetchMinCitations = (__prefetchCtx == null ? null : __prefetchCtx.getMinCitations());

        final String agentEvidenceSession = String.valueOf(session.getId());
        java.util.function.Function<String, java.util.List<String>> __webSupplier = agentWebRequest
                ? (com.example.lms.service.ChatWorkflow.WebEvidenceSupplier)
                    q -> agentPromptSearch(q, topKParam, agentEvidenceSession, username,
                            performSearch && (!__reusePriorWeb
                                    || !com.example.lms.service.guard.PIISanitizer.containsPrivateData(q)),
                            agentWebAuthority)
                : (q) -> {
            TraceStore.put("web.codex.control", syncRun.codexWebSearchControl());
            if (!__reusePriorWeb && preferApiOrigin(dto.getMessage(), effectiveSearchMode)) {
                return java.util.List.of();
            }
            GuardContext __ctx;
            try {
                __ctx = GuardContextHolder.get();
            } catch (Exception ignore) {
                __ctx = null;
                logSuppressed("sync.webSupplierGuardContext");
            }
            boolean __nowOfficial = (__ctx != null) ? __ctx.isOfficialOnly() : __prefetchOfficial;
            String __nowDomainProfile = (__ctx != null) ? __ctx.getDomainProfile() : __prefetchDomainProfile;
            Integer __nowMinCitations = (__ctx != null) ? __ctx.getMinCitations() : __prefetchMinCitations;
            // Same non-anchored follow-up contract as the streaming supplier:
            // re-anchor a request that still resolves to the bare message.
            String __requestedQuery = dto.getContinuedWebQuery() != null ? dto.getContinuedWebQuery()
                    : effectiveSupplierRequestedQuery(
                    dto.getMessage(), q, __prefetchAnchorSubject, __anchoredPrefetchMessage);
            String __requestedProviderQuery = providerSearchQuery(__requestedQuery);
            if ((automaticPublicSearch || __reusePriorWeb)
                    && com.example.lms.service.guard.PIISanitizer.containsPrivateData(__requestedProviderQuery)) {
                return java.util.List.of();
            }
            boolean __prefetchQueryMatches = prefetchQueryIdentityMatches(
                    __providerSearchQuery, __requestedProviderQuery);
            boolean __prefetchScopeMatches = __nowOfficial == __prefetchOfficial
                    && java.util.Objects.equals(__nowDomainProfile, __prefetchDomainProfile)
                    && java.util.Objects.equals(__nowMinCitations, __prefetchMinCitations);

            if (!__reusePriorWeb && __prefetchScopeMatches && (__prefetchQueryMatches
                    || (automaticPublicSearch && effectiveSearchMode == SearchMode.AUTO && !__hasAttachments
                        && !__nowOfficial && (__nowDomainProfile == null || __nowDomainProfile.isBlank())
                        && (__ctx == null || !__ctx.isSensitiveTopic())
                        && coversPublicRewrite(dto.getMessage(), __requestedProviderQuery,
                                __prefetched, __nowMinCitations)))) {
                recordPrefetchIdentityDecision(
                        __providerSearchQuery, __requestedProviderQuery, __prefetchQueryMatches, true,
                        __prefetchQueryMatches ? "reuse" : "reuse_covered");
                return ChatService.scopedPrefetch(__prefetched, effectiveSearchMode);
            }
            if (com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()) {
                com.example.lms.service.rag.WebSearchRetriever.recordTerminalStopIfMissing();
                return List.of();
            }
            recordPrefetchIdentityDecision(
                    __providerSearchQuery,
                    __requestedProviderQuery,
                    __prefetchQueryMatches,
                    __prefetchScopeMatches,
                    "fresh_search");
            tracePut("chatApi.web.prefetch.invalidated", true);

            try {
                String providerQuery = __requestedProviderQuery;
                int admittedFloor = __nowMinCitations != null && __nowMinCitations > 0
                        ? Math.min(10, __nowMinCitations)
                        : 0;
                int effectiveTopK = Math.max(topKParam, admittedFloor);
                List<String> snippets = prioritizeDomainEvidenceSnippets(
                        __requestedQuery,
                        searchPrefetchRetry(providerQuery, effectiveTopK, automaticPublicSearch, __prefetchAnchorSubject));
                snippets = completeNamedOfficialCoverageSnippets(
                        __requestedQuery, snippets, effectiveTopK, automaticPublicSearch, false);
                String fallbackQuery = domainEvidenceFallbackSearchQuery(
                        __requestedQuery, providerQuery, snippets);
                if (fallbackQuery != null) {
                    boolean bareIdentityFallback = automaticPublicSearch
                            && Boolean.TRUE.equals(TraceStore.get("chat.search.providerQuery.identityBareFallback"));
                    snippets = acceptDomainEvidenceFallbackSnippets(
                            __requestedQuery,
                            prioritizeDomainEvidenceSnippets(
                                    __requestedQuery,
                                    searchPrefetchRetry(fallbackQuery, effectiveTopK, bareIdentityFallback, null)),
                            snippets);
                    snippets = completeNamedOfficialCoverageSnippets(
                            __requestedQuery, snippets, effectiveTopK, automaticPublicSearch, false);
                }
                recordWebPrefetchTrace(
                        "sync.retry",
                        true,
                        true,
                        __workflowUseRag,
                        effectiveSearchMode,
                        effectiveTopK,
                        providerQuery,
                        snippets);
                return ChatService.scopedPrefetch(snippets, effectiveSearchMode);
            } catch (Exception e) {
                log.warn("[webSupplier] re-search failed; returning fail-soft empty: {}", String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(String.valueOf(e)), String.valueOf(e).length()));
                return java.util.List.of();
            }
        };

        // ChatResult is a top-level record (extracted from ChatService).
        try {
            debugCopilotService.maybeEnrichTrace();
            StageBoundaryBreadcrumbs.recordFromCurrentTrace("pre_llm");
            java.util.Map<String, Object> preLlmMeta = TraceStore.getAll();
            promoteDebugEvents("pre_llm", preLlmMeta, "ChatApiController.sync.preLlm");
        } catch (Exception ignore) {
            logSuppressed("sync.preLlmDebugEvent");
        }
        String requestTimelineId = beginModelRequestTimeline(
                applicationRequestId,
                session == null || session.getId() == null ? null : String.valueOf(session.getId()),
                dtoForCall.getModel());
        try {
        if (syncRun.isCancellationRequested()) {
            throw new java.util.concurrent.CancellationException("request_cancelled");
        }
        dtoForCall.bindVerifiedRequestOwner(AttachmentOwnerIdentity.forActor(username, preResolvedOwnerKey));
        bindGeneralGraphScope(dtoForCall, session, username, preResolvedOwnerKey);
        ChatWorkflow.captureControllerSearchReceipts(dtoForCall, controllerPrefetchStartedAtEpochMs, controllerPrefetchExecutionId);
        var syncDelivery = chatService.acceptedSyncDelivery(preResolvedOwnerKey, "display".equals(surface), chatBlockingScheduler);
        ChatResult result = chatService.continueChat(dtoForCall, __reusePriorWeb
                ? ChatWorkflow.priorWebEvidenceSupplier(priorWebEvidence,
                        priorRequest != dto ? UNAVAILABLE_PRIOR_EVIDENCE
                                : (explicitNoAdditionalSearch || com.example.lms.service.guard.PIISanitizer.containsPrivateData(__providerSearchQuery)
                                        ? null : __webSupplier))
                : explicitNoAdditionalSearch ? null : __webSupplier);
        Object finalMemoryDecision = TraceStore.get("finalAnswer.memorySaveAllowed");
        boolean finalAnswerMemorySaveAllowed = !Boolean.FALSE.equals(finalMemoryDecision);
        boolean partialEvidenceHold =
                "verification_partial_withheld".equals(TraceStore.get("finalAnswer.releaseReason"));
        String semanticFinalContent = result.content();
        boolean practicalReleaseBound = Boolean.TRUE.equals(TraceStore.get("finalAnswer.practicalReleaseBound"));
        if (!practicalReleaseBound) {
            semanticFinalContent = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    TraceStore.getAll(), dtoForCall.getMessage(), semanticFinalContent, result.evidenceMetadata());
        }
        PublicAnswerSnapshot publicAnswer = freezePublicAnswer(result, semanticFinalContent,
                semanticFinalContent == null || semanticFinalContent.isBlank(), compactScopedEntityAnswer(
                scopedEntityDefault, result, projectRagControlForUser(
                        semanticFinalContent, __workflowUseWebForCall || __workflowUseRag)), dtoForCall.getMessage());
        var syncRagControlProjection = publicAnswer.presentation();
        var finalPublicEvidence = publicAnswer.evidence();
        runRegistry.stageWebEvidence(syncRun, dtoForCall.getVerifiedRequestOwnerHash(),
                releasedWebEvidence(result, publicAnswer), result.reusedPriorWebEvidence(),
                result.newlyVerifiedNormativeEvidence());
        recordFinalPresentation(syncRagControlProjection);
        boolean scopedEntityFallback = Boolean.TRUE.equals(TraceStore.get("chat.answer.scopedEntityCompactFallback"));
        String visibleFinalContent = syncRagControlProjection.visibleAnswer();
        String persistableFinalContent = syncRagControlProjection.persistableAnswer();
        try {
            debugCopilotService.maybeEnrichTrace();
        } catch (Exception ignore) {
            logSuppressed("sync.finalDebugCopilot");
        }
        StageBoundaryBreadcrumbs.recordFromCurrentTrace("final");

        boolean ephemeralAnswer = historyService.isEphemeralAssistant(persistableFinalContent);
        var deferredService = understandingCommits == null ? null : understandingCommits.getIfAvailable();
        var understandingPlan = ephemeralAnswer || deferredService == null ? null
                : deferredService.prepareTranscript(syncRun, persistableFinalContent, syncRagControlProjection.held());
        if (!syncRun.markGenerationSucceeded() || !syncRun.tryBeginTranscriptCommit()) {
            throw new java.util.concurrent.CancellationException("request_cancelled");
        }
        final ChatSession completedSession = session;
        java.util.concurrent.atomic.AtomicReference<ChatResponseDto> completedResponse =
                new java.util.concurrent.atomic.AtomicReference<>();
        boolean durableAccepted = syncRun.runTerminalSideEffect(() -> {
        if (ephemeralAnswer) {
            String observedModel = ChatModelMetaSupport.resolveModelUsed(result.modelUsed(), dto.getModel(), FALLBACK_MODEL);
            syncModelRef.set(observedModel);
            syncRun.recordTerminalWithoutFinal("ephemeral");
            syncOutcomeRef.compareAndSet(null, "ephemeral");
            recordModelRequestTerminal("ephemeral", requestTimelineId, observedModel);
            completedResponse.set(new ChatResponseDto(visibleFinalContent, completedSession.getId(), observedModel,
                    result.ragUsed(), null, LearningContextMetadata.empty(), finalPublicEvidence)
                    .withAnswerHeld(syncRagControlProjection.held())
                    .withAnswerPersistence(ChatResponseDto.AnswerPersistence.EPHEMERAL));
            return;
        }
        // 5) Persist assistant turn.
        Long assistantMessageId;
        try {
            assistantMessageId = deferredService == null ? historyService.appendMessageReturningId(
                    completedSession.getId(), "assistant", persistableFinalContent)
                    : deferredService.persistOrigin(syncRun, completedSession.getId(), persistableFinalContent, understandingPlan);
        } catch (ChatHistoryService.SessionQuotaExceededException quota) {
            throw quota;
        } catch (RuntimeException failure) {
            throw new AnswerPersistenceException(failure);
        }
        if (assistantMessageId == null || assistantMessageId <= 0 || !syncRun.markPersisted(assistantMessageId, null)) return;
        emitFinalizedUnderstanding(understandingPlan, syncRun, assistantMessageId);
        captureFinalizedGraph(dtoForCall, dtoForCall.getGeneralGraphScope(), persistedUserMessageId,
                assistantMessageId, syncRagControlProjection.held(), partialEvidenceHold,
                Boolean.TRUE.equals(finalMemoryDecision));

        String modelUsedFinal = ChatModelMetaSupport.resolveModelUsed(result.modelUsed(), dto.getModel(), FALLBACK_MODEL);
        syncModelRef.set(modelUsedFinal);
        if (!syncRagControlProjection.held() && finalAnswerMemorySaveAllowed
                && !scopedEntityFallback) {
            updateRollingSummaryAndMaybePromote(completedSession.getId(), assistantMessageId, dtoForCall);
        }

        historyService.appendMessage(completedSession.getId(), "system",
                String.format("%s%s", MODEL_META_PREFIX, modelUsedFinal));

        // Pull the evidence sets captured by ChatWorkflow so that the saved trace
        // panel can show "raw web snippets" and "final context" separately.
        // Preserve "enabled" signal: null means disabled, empty list means enabled but
        // no results.
        java.util.Map<String, Object> extraMeta = java.util.Collections.emptyMap();
        String answerModeFinal = null;
        LearningContextMetadata learningContextMeta = LearningContextMetadata.empty();
        java.util.List<Content> finalWebTopK = null;
        java.util.List<Content> finalVectorTopK = null;
        SelectionEntropyProjection syncSelectionEntropy = null;
        try {
            if (selectionEntropy.mode() == SelectionEntropyMode.REPLAY) {
                syncSelectionEntropy = writeSelectionEntropyProjection(
                        selectionEntropy, selectionDecisionLedger, true);
            }
            extraMeta = new java.util.LinkedHashMap<>(TraceStore.getAll());
            extraMeta.putAll(syncRun.chatOAuthTrace());
            syncTraceMetaRef.set(extraMeta);
            attachModelRequestAttemptSummary(modelRuntimeHealthTracker, extraMeta, requestTimelineId);
            promoteStageBoundaryDebugEvents("final", extraMeta, "ChatApiController.sync.final");
            attachDebugAiMatrixTrace(extraMeta, "sync.final");
            learningContextMeta = LearningContextMetadata.fromTrace(extraMeta);
            // Capture answer mode (fail-soft). Used for UI fallback badges.
            try {
                Object __am = extraMeta.get("answer.mode");
                if (__am != null) {
                    String __s = String.valueOf(__am).trim();
                    if (!__s.isBlank()) answerModeFinal = __s;
                }
                if (answerModeFinal == null || answerModeFinal.isBlank()) {
                    String __mu = result.modelUsed();
                    if (__mu != null && __mu.toLowerCase(java.util.Locale.ROOT).contains("fallback:evidence")) {
                        answerModeFinal = "FALLBACK_EVIDENCE";
                    }
                }
            } catch (Exception ignoreMode) {
                logSuppressed("sync.answerMode");
            }

            try {
                java.util.List<String> failureTags = FailureTagNormalizer.normalize(extraMeta, result.modelUsed(), null);
                if (failureTags != null && !failureTags.isEmpty()) {
                    extraMeta.put("failureTags", failureTags);
                }
            } catch (Exception ignoreTags) {
                logSuppressed("sync.failureTags");
            }
            ChatHarmonyTracePostprocessor.enrich(extraMeta, persistableFinalContent, answerModeFinal);
            if (!syncRagControlProjection.held() && !scopedEntityFallback) {
                clearLocalLlmOperatorActionAfterVisibleSuccess(extraMeta, persistableFinalContent, modelUsedFinal);
            }
            normalizeTerminalPromptCitableCount(extraMeta);
            promoteDebugEvents("final", extraMeta, "ChatApiController.sync.final");
            finalWebTopK = ChatTraceContentLists.nullableContentList(extraMeta.get("finalWebTopK"));
            finalVectorTopK = ChatTraceContentLists.nullableContentList(extraMeta.get("finalVectorTopK"));

            // Console diagnostics: dump search trace + planner meta without exposing it to the client
            try {
                searchTraceConsoleLogger.maybeLog("sync", (__srFinal == null ? null : __srFinal.trace()), (__srFinal == null ? null : __srFinal.snippets()), finalWebTopK, finalVectorTopK, extraMeta);
            } catch (Exception ignoreLog) {
                logSuppressed("sync.searchTraceConsole");
            }
        } catch (Exception ignore) {
            logSuppressed("sync.finalTraceMeta");
        } finally {
            try {
                TraceStore.clear();
            } catch (Exception ignore2) {
                logSuppressed("sync.finalTraceMeta.clear");
            }}

        String traceHtmlForSnapshot = null;
        if (exposeTrace && __srFinal != null) {
            String traceHtml = "";
            try {
                java.util.List<String> rawSnips = (__srFinal.snippets() == null)
                        ? java.util.Collections.emptyList()
                        : __srFinal.snippets();
                var renderedTrace = traceHtmlBuilder.buildSplitPanelWithMetadata(__srFinal.trace(), rawSnips,
                        finalWebTopK, finalVectorTopK, extraMeta, performSearch);
                traceHtml = renderedTrace.html();
                extraMeta = renderedTrace.metadata();
            } catch (Exception ignore) {
                traceHtml = "";
                logSuppressed("sync.traceHtml.final");
            }
            if (traceHtml != null && !traceHtml.isBlank()) {
                traceHtmlForSnapshot = traceHtml;
            }
        }

        var persistenceTraceMeta = new java.util.LinkedHashMap<>(extraMeta);
        recordRequestedRetrieval(persistenceTraceMeta, uiReq);
        var syncExecutionTrace = captureTerminalPublicAnswerTrace(persistenceTraceMeta, finalPublicEvidence,
                publicAnswer.evidenceWithdrawn(),
                traceRequestedModel(dto.getModel(), dtoForCall.getVerifiedRequestOwnerHash()), result.ragUsed(),
                Math.max(0L, (System.nanoTime() - controllerStartedNs) / 1_000_000L), null);
        persistenceTraceMeta.put("finalAnswer.publicEvidenceCount", finalPublicEvidence.size());
        persistenceTraceMeta.put(AnswerExecutionTrace.KEY, syncExecutionTrace);
        extraMeta = persistenceTraceMeta;

        Long traceTurnId = ChatTraceSnapshotPointerPersister.persist(
                completedSession.getId(),
                assistantMessageId,
                "chat.trace_html.final",
                "POST",
                "/api/chat",
                extraMeta,
                traceHtmlForSnapshot,
                traceSnapshotStore,
                historyService,
                log, exposeTrace, finalPublicEvidence);

        // Persist answer.mode + traceTurnId snapshot for cross-device badges and deterministic trace open.
        try {
            historyService.updateSessionAnswerModeAndTrace(completedSession.getId(), answerModeFinal, traceTurnId);
        } catch (Exception ignore) {
            logSuppressed("sync.answerModeTracePersist");
        }
        ChatStreamEvent.PipelineSnapshot syncPipelineSnapshot =
                ChatStreamSignalBuilder.buildPipelineSnapshot(extraMeta, answerModeFinal, traceTurnId, null);
        // 동기 응답에 최종 파이프라인 스냅샷을 포함한다.



        // If any attachments failed to load, record a system message noting how many
        // attachments could not be processed. This aids debugging of missing
        // context when some uploaded files were unreadable or absent. The count
        // is computed by comparing the number of requested attachment IDs and the
        // number of documents successfully extracted by AttachmentService.
        try {
            // Reuse the actual model-input selection; reparsing here can change ZIP selection/revision.
            TraceStore.put("attachment.context.usedCount",dtoForCall.getUsedAttachmentSources().size());
            java.util.List<String> __idsForMeta = uiReq == null ? null : uiReq.getAttachmentIds();
            if (__idsForMeta != null && !__idsForMeta.isEmpty()) {
                int __total = __idsForMeta.size();
                int __loaded = 0;
                try {
                    AttachmentOwnerIdentity __attachmentOwner = uiReq.getAttachmentOwnerIdentity();
                    var __docsForMeta = __attachmentOwner == null
                            ? java.util.List.<dev.langchain4j.data.document.Document>of()
                            : attachmentService.asDocumentsForSession(
                                    __idsForMeta,
                                    completedSession == null || completedSession.getId() == null
                                            ? null
                                            : String.valueOf(completedSession.getId()),
                                    __attachmentOwner);
                    if (__docsForMeta != null)
                        __loaded = __docsForMeta.size();
                } catch (Exception ignore) {
                    logSuppressed("sync.attachmentMeta.extract");
                }
                int __failed = __total - __loaded;
                if (__failed > 0) {
                    historyService.appendMessage(completedSession.getId(), "system",
                            String.format(ATTACHMENT_LOAD_FAILURE_FORMAT, __total, __failed));
                }
            }
        } catch (Exception ignore) {
            logSuppressed("sync.attachmentMeta");
        }

        ChatResponseDto response = new ChatResponseDto(visibleFinalContent, completedSession.getId(), modelUsedFinal, result.ragUsed(),
                answerModeFinal, traceTurnId, learningContextMeta, finalPublicEvidence,
                syncPipelineSnapshot, syncSelectionEntropy, extraMeta)
                .withGoogleSearchRescue(result.googleSearchRescue())
                .withExecutionTrace(syncExecutionTrace)
                .withAnswerHeld(syncRagControlProjection.held())
                .withAnswerPersistence(ChatResponseDto.AnswerPersistence.PERSISTED);
        // A synchronous endpoint has no post-return client ACK. Its bounded
        // delivery-acceptance boundary is successful response construction at
        // the immediate Spring MVC handoff; the stream path never uses this rule.
        boolean syncResponseHandoffAccepted = response != null;
        recordVisibleModelSemanticOutcome(
                extraMeta,
                persistableFinalContent,
                modelUsedFinal,
                requestTimelineId,
                ModelRuntimeHealthTracker.SemanticTerminalState.COMPLETED,
                true,
                syncResponseHandoffAccepted,
                syncRagControlProjection.held(),
                scopedEntityFallback);
        recordModelRequestTerminal("success", requestTimelineId, modelUsedFinal);
        syncRun.recordTerminalWithoutFinal("completed");
        syncOutcomeRef.compareAndSet(null, "completed");
        if (syncDelivery != null) syncDelivery.capture(response, result.providerCompletion(), requestTimelineId,
                !syncRagControlProjection.held());
        if (nativeResponse && !syncRagControlProjection.held()
                && Objects.equals(visibleFinalContent, result.content())) {
            response = NativeSyncChatRepresentation.completed(response, result.providerCompletion());
        }
        completedResponse.set(response);
        });
        if (!durableAccepted) {
            throw new java.util.concurrent.CancellationException("request_cancelled");
        }
        if (completedResponse.get() == null) throw new AnswerPersistenceException();
        if (syncDelivery != null) syncDelivery.deliver(durableAccepted,
                NativeSyncChatRepresentation.acceptedEventId(completedResponse.get(), nativeResponse, requestTimelineId));
        if ("display".equals(surface) && !nativeResponse && !G2BrowserPreviewScope.owns(preResolvedOwnerKey)
                && "completed".equals(syncOutcomeRef.get()) && !ephemeralAnswer && !partialEvidenceHold
                && !syncRagControlProjection.held() && !scopedEntityFallback && !publicAnswer.evidenceWithdrawn()
                && finalPublicEvidence.stream().anyMatch(item -> "WEB".equals(item.kind()))) {
            runRegistry.recordSyncResponseHandoff(syncRun);
        }
        return completedResponse.get();
        } catch (java.util.concurrent.CancellationException cancelled) {
            writeSelectionEntropyProjection(
                    selectionEntropy, selectionDecisionLedger, true);
            recordModelRequestTerminal("cancelled", requestTimelineId, null);
            throw cancelled;
        } catch (RuntimeException failure) {
            if (selectionEntropy.mode() == SelectionEntropyMode.REPLAY
                    && failure instanceof SelectionEntropyException selectionFailure) {
                selectionDecisionLedger.markFailure(selectionFailure.reason());
            }
            writeSelectionEntropyProjection(
                    selectionEntropy, selectionDecisionLedger, true);
            var responseTerminal = com.example.lms.llm.gateway.LlmResponseTerminalException.find(failure);
            if (responseTerminal != null) {
                java.util.concurrent.atomic.AtomicReference<ChatResponseDto> terminalResponse =
                        new java.util.concurrent.atomic.AtomicReference<>();
                Long terminalSessionId = session == null ? null : session.getId();
                boolean accepted = syncRun.admitCall(() -> {
                    recordModelRequestTerminal(responseTerminal.reasonCode(), requestTimelineId,
                            responseTerminal.metadata().modelName());
                    syncOutcomeRef.compareAndSet(null, responseTerminal.reasonCode());
                    syncRun.recordTerminalWithoutFinal(responseTerminal.reasonCode());
                    terminalResponse.set(ChatResponseDto.terminal(responseTerminal, terminalSessionId,
                            com.example.lms.service.ChatInputPolicyStep.permitsTerminalDraft(
                                    dtoForCall, __reusePriorWeb ? priorWebEvidence : List.of())));
                });
                if (!accepted) throw new java.util.concurrent.CancellationException("request_cancelled");
                return terminalResponse.get();
            }
            recordModelRequestTerminal("error", requestTimelineId, null);
            throw failure;
        }
        } catch (java.util.concurrent.CancellationException cancelled) {
            syncOutcomeRef.compareAndSet(null, "cancelled");
            syncRun.recordTerminalWithoutFinal("cancelled");
            throw cancelled;
        } catch (RuntimeException failure) {
            String outcome = failure instanceof AnswerPersistenceException ? "answer_persistence_failed" : "error";
            syncOutcomeRef.compareAndSet(null, outcome);
            syncRun.recordTerminalWithoutFinal(outcome);
            throw failure;
        } finally {
            try {
                java.util.Map<String, Object> traceMeta = syncTraceMetaRef.get();
                emitChatSessionTrace(syncTraceOnce, traceSurface == null ? surface : traceSurface,
                        session == null ? null : session.getId(), syncRun,
                        uiReq == null ? null : uiReq.getModel(), syncModelRef.get(),
                        __workflowUseRag, syncOutcomeRef.get(),
                        traceMeta != null ? traceMeta : TraceStore.getAll());
            } catch (Throwable ignore) {
                logSuppressed("chat.sessionTrace.sync");
            }
            runRegistry.markDone(syncRun);
        }
        } finally {
            // P01_SYNC_EXIT_BEGIN: after the sync body, run binding, trace and markDone cleanup.
            if (syncWorkerLifecycle != null) syncWorkerLifecycle.exited();
            // P01_SYNC_EXIT_END
        }
    }

        // 웹 검색 요청의 독립 답변에 사용할 범위 지정 요청을 구성한다.
    static ChatRequestDto scopedEntityAnswerRequest(ChatRequestDto request, boolean webEnabled) {
        if (!webEnabled || ChatRunExecutionContext.isProviderOriginalTextRequired()
                || org.springframework.util.StringUtils.hasText(request.getMode())
                || org.springframework.util.StringUtils.hasText(request.getImageBase64())
                || (request.getAttachmentIds() != null && !request.getAttachmentIds().isEmpty())
                || com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(request.getMessage()) == null) {
            return request;
        }
        var scoped = request.toBuilder().mode("FACT");
        if (request.getPolish() == null && "brief".equalsIgnoreCase(request.getResponseLength())) {
            scoped.polish(false);
        }
        return scoped.build();
    }

    static RagControlPresentationBoundary.Projection compactScopedEntityAnswer(
            boolean scopedEntityDefault, ChatResult result, RagControlPresentationBoundary.Projection projection) {
        if (!scopedEntityDefault || projection.held() || result.providerCompletion() != null
                || !projection.visibleAnswer().startsWith("## 검색 결과 요약")
                || !"DEGRADE_EVIDENCE_LIST".equals(TraceStore.get("guard.final.action"))) {
            return projection;
        }
        String message = "관련 자료를 찾았지만, 확인된 내용으로 답변을 정리하지 못했어요.";
        TraceStore.put("chat.answer.scopedEntityCompactFallback", true);
        return new RagControlPresentationBoundary.Projection(message, message, false, projection.plan());
    }

    // The controller can withdraw citations even after the workflow has released an answer.
    static List<dev.langchain4j.rag.content.Content> releasedWebEvidence(ChatResult result, PublicAnswerSnapshot snapshot) {
        var docs = result.retainedWebEvidence();
        if (docs == null || docs.isEmpty()) return List.of();
        var urls = snapshot.evidence().stream().filter(item -> "WEB".equals(item.kind()))
                .map(item -> com.example.lms.service.rag.RagEvidenceAttributionService.sanitizePublicUrl(item.source()))
                .filter(java.util.Objects::nonNull).collect(java.util.stream.Collectors.toSet());
        return docs.stream().filter(doc -> !"requested_document".equals(doc.textSegment().metadata().getString("provider"))
                || urls.contains(com.example.lms.service.rag.RagEvidenceAttributionService.publicContentSourceUrl(doc)))
                .toList();
    }

    record PublicAnswerSnapshot(RagControlPresentationBoundary.Projection presentation,
                                List<RagEvidenceMetadata> evidence, boolean evidenceWithdrawn) {}

    private static String webPosition(RagEvidenceMetadata row) {
        return com.example.lms.service.rag.RagEvidenceAttributionService.webCitationPositionKey(
                row.source(), row.lineStart(), row.lineEnd());
    }

    static PublicAnswerSnapshot freezePublicAnswer(ChatResult result, String semanticAnswer, boolean missingBody,
            RagControlPresentationBoundary.Projection presentation) {
        return freezePublicAnswer(result, semanticAnswer, missingBody, presentation, null);
    }

    static PublicAnswerSnapshot freezePublicAnswer(ChatResult result, String semanticAnswer, boolean missingBody,
            RagControlPresentationBoundary.Projection presentation, String query) {
        var evidence = result.evidenceMetadata();
        String persistable = presentation.persistableAnswer();
        boolean sameBody = semanticAnswer != null
                && (semanticAnswer.equals(persistable)
                    || semanticAnswer.replace("\r\n", "\n").equals(persistable.replace("\r\n", "\n")));
        if (missingBody || presentation.held() || !sameBody) {
            return new PublicAnswerSnapshot(presentation, List.of(), !evidence.isEmpty());
        }
        Object reason = TraceStore.get("finalAnswer.releaseReason");
        boolean limited = "grounded_web_unverified_release".equals(reason);
        if (!evidence.isEmpty() && !Objects.equals(result.content(), semanticAnswer)
                && (limited || "verification_accepted".equals(reason))) {
            // Approved answers may also carry ordinary references that were never inline citations.
            Set<String> original = limited ? Set.of() : com.example.lms.service.postprocess.FinalAnswerPostProcessor
                    .citedWebMarkers(result.content(), query, evidence);
            var markers = com.example.lms.service.postprocess.FinalAnswerPostProcessor
                    .citedWebMarkers(semanticAnswer, limited ? null : query, evidence);
            // CitationBindings assigns a shared document position to its first marker only.
            Set<String> citedPositions = new HashSet<>();
            if (!original.isEmpty()) {
                for (var row : evidence) {
                    if ("WEB".equals(row.kind()) && row.marker() != null && original.contains(row.marker())) {
                        citedPositions.add(webPosition(row));
                    }
                }
            }
            evidence = evidence.stream().filter(row -> {
                if (!"WEB".equals(row.kind())) return true;
                String marker = row.marker();
                if (marker != null && markers.contains(marker)) return true;
                if (limited || (marker != null && original.contains(marker))) return false;
                return citedPositions.isEmpty() || !citedPositions.contains(webPosition(row));
            }).toList();
            if (evidence.isEmpty() && !result.evidenceMetadata().isEmpty()) {
                return new PublicAnswerSnapshot(presentation, List.of(), true);
            }
        }
        // ChatResult already owns an immutable list. Verify the entire pair can
        // be restored before making it visible on either transport.
        if (ChatTraceMetaMessageRestorer.encodePublicEvidence(evidence) == null) {
            TraceStore.put("chatApi.publicEvidenceNotPersistable", true);
            return new PublicAnswerSnapshot(RagControlPresentationBoundary.Projection.failClosed(null), List.of(),
                    !evidence.isEmpty());
        }
        return new PublicAnswerSnapshot(presentation, evidence, false);
    }

    static AnswerExecutionTrace captureTerminalPublicAnswerTrace(Map<String, Object> base,
            List<RagEvidenceMetadata> finalPublicEvidence, boolean evidenceWithdrawn, String requestedModel,
            boolean ragUsed, long elapsedMs, Long controllerFirstBodyMs) {
        var terminalFacts = new LinkedHashMap<>(base);
        normalizeTerminalPromptCitableCount(terminalFacts);
        return capturePublicAnswerTrace(terminalFacts, finalPublicEvidence, evidenceWithdrawn, requestedModel,
                ragUsed, elapsedMs, controllerFirstBodyMs);
    }

    private static void recordRequestedRetrieval(Map<String, Object> trace, ChatRequestDto request) {
        if (request.getUseRag() != null) trace.put("chat.request.useRag", request.getUseRag());
        if (request.getUseWebSearch() != null) trace.put("chat.request.useWebSearch", request.getUseWebSearch());
    }

    static void normalizeTerminalPromptCitableCount(Map<String, Object> terminalFacts) {
        // Promotion also writes the legacy prompt key before a builder has rendered any citations.
        Integer rendered = observedEvidenceCount(terminalFacts.get("prompt.citableEvidenceRenderedCount"));
        if (rendered != null) {
            terminalFacts.put("prompt.citableEvidenceCount", rendered);
        } else {
            terminalFacts.remove("prompt.citableEvidenceCount");
        }
        terminalFacts.remove("rag.lineage.promptCitableCount");
    }

    static AnswerExecutionTrace capturePublicAnswerTrace(java.util.Map<String, Object> base,
            List<RagEvidenceMetadata> finalPublicEvidence, boolean evidenceWithdrawn, String requestedModel, boolean ragUsed,
            long elapsedMs, Long controllerFirstBodyMs) {
        var observedTrace = new java.util.LinkedHashMap<>(base);
        for (String key : List.of("finalAnswer.evidenceReleaseState", "finalAnswer.outputPath",
                "finalAnswer.presentationReason",
                "finalAnswer.releaseStatus", "finalAnswer.releaseReason",
                "rag.evidence.promotion.disabledReason", "rag.lineage.recoveryAction")) {
            if (TraceStore.get(key) instanceof String value) observedTrace.put(key, value);
        }
        if (TraceStore.get("finalAnswer.practicalReleaseBound") instanceof Boolean bound) {
            observedTrace.put("finalAnswer.practicalReleaseBound", bound);
        }
        if (TraceStore.get("finalAnswer.presentationHeld") instanceof Boolean held) {
            observedTrace.put("finalAnswer.presentationHeld", held);
            if (Boolean.TRUE.equals(held)) {
                observedTrace.put("finalAnswer.outputPath", "RESTRICTED_OR_ACTIONABLE_LIMIT");
            }
        }
        for (String key : List.of("rag.lineage.retrievedCount", "rag.lineage.graphRetrievedCount",
                "rag.lineage.promptEvidenceCount")) {
            Object fromStore = TraceStore.get(key);
            if (fromStore instanceof Number n && !observedTrace.containsKey(key)) {
                observedTrace.put(key, n.intValue());
            }
        }
        observedTrace.put("finalAnswer.publicEvidenceCount", finalPublicEvidence.size());
        int retrievedCount = intMetric(observedTrace.get("rag.lineage.retrievedCount"),
                intMetric(observedTrace.get("prompt.webCount"), 0) + intMetric(observedTrace.get("prompt.ragCount"), 0));
        int graphRetrievedCount = intMetric(observedTrace.get("rag.lineage.graphRetrievedCount"),
                "graph_prepared".equals(observedTrace.get("relationReasoning.status"))
                        && intMetric(observedTrace.get("relationReasoning.nodeCount"), 0) > 0 ? 1 : 0);
        int promptEvidenceCount = intMetric(observedTrace.get("rag.lineage.promptEvidenceCount"),
                intMetric(observedTrace.get("prompt.webCount"), 0)
                        + intMetric(observedTrace.get("prompt.ragCount"), 0)
                        + intMetric(observedTrace.get("prompt.localDocsCount"), 0));
        int finalCount = finalPublicEvidence.size();
        Object rawPublicPromoted = observedTrace.getOrDefault("rag.evidence.public", TraceStore.get("rag.evidence.public"));
        Integer observedCitableCount = observedEvidenceCount(observedTrace.get("prompt.citableEvidenceCount"));
        Integer observedPromotedCount = observedEvidenceCount(observedTrace.get("rag.evidence.promotion.promotedCount"));
        int promotedCitableCount = rawPublicPromoted instanceof Collection<?> pubCol ? pubCol.size() : -1;
        if (observedPromotedCount != null) promotedCitableCount = observedPromotedCount;
        boolean hadPromotedCitableEvidence = promotedCitableCount > 0;
        if (observedCitableCount != null) promotedCitableCount = observedCitableCount;
        boolean unattributedCombinedSubset = Boolean.TRUE.equals(observedTrace.get("rag.lineage.unattributedCombinedSubset"));
        boolean withheldInWorkflow = !unattributedCombinedSubset && finalCount == 0
                && promptEvidenceCount > 0 && (hadPromotedCitableEvidence || promotedCitableCount > 0)
                && Boolean.TRUE.equals(observedTrace.get("finalAnswer.presentationHeld"))
                && "HOLD".equals(observedTrace.get("finalAnswer.releaseStatus"))
                && "claim_source_binding_unresolved".equals(observedTrace.get("finalAnswer.releaseReason"))
                && "PROMOTED_WITHHELD_AT_RELEASE".equals(observedTrace.get("chat.evidence.deliveryState"));
        boolean withdrawnByPolicy = evidenceWithdrawn || withheldInWorkflow;
        boolean policyWithheld = withdrawnByPolicy || unattributedCombinedSubset;
        boolean promptGap = retrievedCount > 0 && promptEvidenceCount == 0 && !policyWithheld;
        boolean publishedWeb = finalPublicEvidence.stream().anyMatch(item -> item != null && "WEB".equals(item.kind()));
        boolean promotionGap = retrievedCount > 0 && promptEvidenceCount > 0 && !policyWithheld
                && (finalCount == 0 ? promotedCitableCount == 0
                        : publishedWeb && (Integer.valueOf(0).equals(observedPromotedCount)
                                || Integer.valueOf(0).equals(observedCitableCount)));
        boolean finalGap = retrievedCount > 0 && finalCount == 0 && !policyWithheld && !promotionGap;
        String contributingLanes = Objects.toString(
                observedTrace.getOrDefault("rag.attribution.contributingLanes", TraceStore.get("rag.attribution.contributingLanes")), "");
        Set<String> graphPromotedMarkers = new HashSet<>();
        Object rawGraphMarkers = observedTrace.getOrDefault("rag.lineage.graphPromotedMarkers", TraceStore.get("rag.lineage.graphPromotedMarkers"));
        if (rawGraphMarkers instanceof Collection<?> markerItems) {
            for (Object m : markerItems) if (m instanceof String s && !s.isBlank()) graphPromotedMarkers.add(s);
        }
        Map<String, Set<PublicEvidenceOrigin>> promotedSources = promotedSourcesByMarker(rawPublicPromoted);
        boolean lineageMismatch = false;
        int exactGraphJoinedCount = 0;
        for (RagEvidenceMetadata item : finalPublicEvidence) {
            if (item == null) continue;
            boolean isKgKind = "KG".equalsIgnoreCase(item.kind()) || "GRAPH".equalsIgnoreCase(item.kind());
            boolean isGraphStage = item.confidenceSource() != null && item.confidenceSource().toLowerCase(Locale.ROOT).contains("graph");
            boolean isPromotedGraphMarker = item.marker() != null && graphPromotedMarkers.contains(item.marker());
            boolean graphRow = isKgKind || isGraphStage || isPromotedGraphMarker;
            Set<PublicEvidenceOrigin> sources = item.marker() == null ? null : promotedSources.get(item.marker());
            PublicEvidenceOrigin origin = PublicEvidenceOrigin.from(item);
            boolean exactOrigin = origin != null && sources != null && sources.size() == 1 && sources.contains(origin);
            boolean webRow = "WEB".equals(item.kind());
            boolean legacyUnknown = !graphRow && !webRow && sources != null && sources.size() == 1 && sources.contains(null);
            if (!exactOrigin && !legacyUnknown && (graphRow || webRow || (!promotedSources.isEmpty() && item.marker() != null))) {
                lineageMismatch = true;
                continue;
            }
            if (graphRow) exactGraphJoinedCount++;
        }
        // Strictly require exact citation-provenance join; never estimate graphDeliveredCount from lane+counts alone.
        int graphDeliveredCount = exactGraphJoinedCount;
        boolean graphLaneDelivered = graphDeliveredCount > 0;
        boolean graphEvidenceDropped = graphRetrievedCount > 0 && !policyWithheld && !graphLaneDelivered;
        boolean silentDrop = promptGap || promotionGap || finalGap || graphEvidenceDropped || lineageMismatch;
        boolean retrievalUnobserved = ragUsed && retrievedCount == 0 && finalCount == 0
                && !policyWithheld && observedTrace.get("rag.lineage.retrievedCount") == null;
        String firstBrokenStage = evidenceWithdrawn ? "PUBLIC_FREEZE"
                : (withheldInWorkflow || unattributedCombinedSubset ? "VERIFICATION_RELEASE"
                        : (promptGap ? "PRE_PROMPT_FILTER"
                                : (promotionGap ? "PROMOTION"
                                        : (lineageMismatch || graphEvidenceDropped || (finalGap && promotedCitableCount > 0)
                                                ? "VERIFICATION_RELEASE"
                                                : (retrievalUnobserved || finalGap ? "UNOBSERVED" : "NONE")))));
        String dropReason = promptGap ? "retrieved_dropped_before_prompt"
                : (promotionGap ? "prompt_evidence_not_promoted"
                        : (lineageMismatch ? "final_evidence_unlinked_to_prompt"
                                : (graphEvidenceDropped ? "graph_evidence_dropped_before_answer"
                                        : (finalGap ? "retrieved_missing_from_final_answer"
                                                : (unattributedCombinedSubset ? "combined_subset_unattributed_withheld" : "none")))));
        String lineageStatus = withdrawnByPolicy ? "WITHDRAWN_BY_POLICY"
                : (unattributedCombinedSubset ? "WITHHELD_UNATTRIBUTED_SUBSET"
                        : (silentDrop ? "LINEAGE_INCOMPLETE"
                                : (retrievedCount > 0 && finalCount > 0 ? "VERIFIED_END_TO_END" : "NO_EXTERNAL_RETRIEVAL")));
        String lineageVerdict = withdrawnByPolicy ? "WITHHELD_BY_POLICY"
                : (unattributedCombinedSubset ? "WITHHELD_UNATTRIBUTED_SUBSET"
                        : (promptGap ? "PROMPT_EVIDENCE_GAP"
                                : (promotionGap ? "PROMOTION_EVIDENCE_GAP"
                                        : (lineageMismatch ? "LINEAGE_MISMATCH"
                                                : (graphEvidenceDropped ? "GRAPH_EVIDENCE_DROPPED"
                                                        : (finalGap ? "FINAL_EVIDENCE_GAP"
                                                                : (retrievedCount > 0 && finalCount > 0 ? "VERIFIED_LINEAGE" : "NOT_APPLICABLE")))))));
        observedTrace.put("rag.lineage.retrievedCount", retrievedCount);
        observedTrace.put("rag.lineage.graphRetrievedCount", graphRetrievedCount);
        observedTrace.put("rag.lineage.promptEvidenceCount", promptEvidenceCount);
        if (observedCitableCount == null) {
            observedTrace.remove("prompt.citableEvidenceCount");
            observedTrace.remove("rag.lineage.promptCitableCount");
        } else {
            observedTrace.put("rag.lineage.promptCitableCount", observedCitableCount);
        }
        observedTrace.put("rag.lineage.finalPublicCount", finalCount);
        observedTrace.put("rag.lineage.graphDeliveredCount", graphDeliveredCount);
        observedTrace.put("rag.lineage.verdict", lineageVerdict);
        observedTrace.put("rag.lineage.silentDrop", silentDrop);
        observedTrace.put("rag.lineage.graphDropped", graphEvidenceDropped);
        observedTrace.put("rag.lineage.status", lineageStatus);
        observedTrace.put("rag.lineage.dropReason", dropReason);
        observedTrace.put("rag.lineage.firstBrokenStage", firstBrokenStage);
        if (silentDrop && "VERIFIED_OK".equals(observedTrace.get("chat.subsystem.overallState"))) {
            observedTrace.put("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE");
        }
        if (finalPublicEvidence.isEmpty() && "DELIVERED_TO_ANSWER".equals(observedTrace.get("chat.evidence.deliveryState"))) {
            observedTrace.put("chat.evidence.deliveryState", "PROMOTED_WITHHELD_AT_RELEASE");
            observedTrace.remove("rag.attribution.contributingLanes");
        }
        if (evidenceWithdrawn) {
            // Retained sources can also be withdrawn on turns that requested no new retrieval.
            observedTrace.remove("rag.attribution.contributingLanes");
            if ("graph_prepared".equals(observedTrace.get("relationReasoning.status"))) {
                observedTrace.keySet().removeIf(key -> key != null && (key.startsWith("relationReasoning.connection")
                        || key.startsWith("relationReasoning.hypothesis")));
                observedTrace.put("relationReasoning.nodeCount", 0);
                observedTrace.put("relationReasoning.edgeCount", 0);
            }
        }
        if (controllerFirstBodyMs != null) {
            var stages = new java.util.ArrayList<>();
            stages.add(java.util.Map.of("seq", 0L, "stage", "stream_delivery", "step", "controller_first_body",
                    "component", "ChatApiController", "status", "ok", "durationMs", controllerFirstBodyMs));
            if (observedTrace.get("orch.events.v1") instanceof List<?> events) stages.addAll(events);
            observedTrace.put("orch.events.v1", stages);
        }
        populateServerOwnedTimeBudgetPolicyFacts(observedTrace, finalCount, ragUsed, elapsedMs);
        return AnswerExecutionTrace.capture(observedTrace, requestedModel, ragUsed, elapsedMs);
    }

    private static void populateServerOwnedTimeBudgetPolicyFacts(
            java.util.Map<String, Object> observedTrace,
            int finalPublicCount,
            boolean ragUsed,
            long elapsedMs) {
        for (String key : List.of(
                "timeBudget.policy.decision", "timeBudget.policy.causeClass",
                "timeBudget.policy.pivotReason", "timeBudget.policy.userNoticeCode",
                "timeBudget.policy.elapsedMs", "timeBudget.policy.budgetMs",
                "timeBudget.policy.remainingMs", "timeBudget.policy.reserveMs",
                "timeBudget.policy.cumulativeWorkMs", "timeBudget.policy.routePath",
                "timeBudget.policy.duplicateRewardSuppressed")) {
            if (!observedTrace.containsKey(key)) {
                Object fromStore = TraceStore.get(key);
                if (fromStore != null) {
                    observedTrace.put(key, fromStore);
                }
            }
        }
        TimeBudgetPivotPolicy.populateVerifiedFallbackFacts(observedTrace, finalPublicCount, ragUsed, elapsedMs);
    }

    private static Map<String, Set<PublicEvidenceOrigin>> promotedSourcesByMarker(Object rawPromotedPublic) {
        if (!(rawPromotedPublic instanceof Collection<?> promoted)) return Map.of();
        Map<String, Set<PublicEvidenceOrigin>> sources = new java.util.HashMap<>();
        for (Object item : promoted) {
            if (item instanceof RagEvidenceMetadata meta && meta.marker() != null) {
                sources.computeIfAbsent(meta.marker(), key -> new HashSet<>()).add(PublicEvidenceOrigin.from(meta));
            } else if (item instanceof Map<?, ?> row && row.get("marker") instanceof String m) {
                sources.computeIfAbsent(m, key -> new HashSet<>()).add(PublicEvidenceOrigin.fromTrace(row));
            }
        }
        return sources;
    }

    private record PublicEvidenceOrigin(String webPosition, String attachmentId, long revision, String locator) {
        static PublicEvidenceOrigin from(RagEvidenceMetadata item) {
            var attachment = item.attachment();
            return attachment == null ? web(item.source(), item.lineStart(), item.lineEnd())
                    : new PublicEvidenceOrigin(null, attachment.sourceId(), attachment.revision(), attachment.locator());
        }

        static PublicEvidenceOrigin fromTrace(Map<?, ?> row) {
            if (row.get("attachment") instanceof Map<?, ?> attachment) {
                if (attachment.get("sourceId") instanceof String id && !id.isBlank()
                        && attachment.get("revision") instanceof Number revision && revision.longValue() > 0
                        && attachment.get("locator") instanceof String locator && !locator.isBlank()) {
                    return new PublicEvidenceOrigin(null, id, revision.longValue(), locator);
                }
                return null;
            }
            return row.get("source") instanceof String url
                    ? web(url, exactLineNumber(row.get("lineStart")), exactLineNumber(row.get("lineEnd"))) : null;
        }

        private static Integer exactLineNumber(Object value) {
            if (value instanceof Integer line) return line;
            if (value instanceof Long line && line >= Integer.MIN_VALUE && line <= Integer.MAX_VALUE) {
                return line.intValue();
            }
            return null;
        }

        private static PublicEvidenceOrigin web(String url, Integer lineStart, Integer lineEnd) {
            String position = com.example.lms.service.rag.RagEvidenceAttributionService
                    .webCitationPositionKey(url, lineStart, lineEnd);
            return position == null ? null : new PublicEvidenceOrigin(position, null, 0, null);
        }
    }

    private static Integer observedEvidenceCount(Object value) {
        if ((value instanceof Integer || value instanceof Long) && value instanceof Number number) {
            long count = number.longValue();
            // Match the numeric range accepted by AnswerExecutionTrace.
            if (count >= 0L && count <= 1_000_000_000L) return (int) count;
        }
        return null;
    }

    private static int intMetric(Object value, int fallback) {
        if (value instanceof Number n) return Math.max(0, n.intValue());
        if (value instanceof String s && s.matches("\\d{1,7}")) {
            try { return Integer.parseInt(s); } catch (NumberFormatException ignored) { }
        }
        return Math.max(0, fallback);
    }

    private static void recordFinalPresentation(RagControlPresentationBoundary.Projection projection) {
        TraceStore.put("finalAnswer.presentationHeld", projection.held());
        if (projection.plan() != null) {
            TraceStore.put("finalAnswer.presentationReason", projection.plan().reasonCode());
        }
        if (projection.held() && TraceStore.get("finalAnswer.originalReleaseReason") != null) {
            TraceStore.put("finalAnswer.releaseStatus", "HOLD");
            TraceStore.put("finalAnswer.releaseAllowed", false);
            TraceStore.put("finalAnswer.releaseReason", projection.identityClarificationNotice()
                    ? RagControlPresentationBoundary.UNRESOLVED_IDENTITY_REASON : "provisional_presentation_withheld");
        }
    }

    private RagControlPresentationBoundary.Projection projectRagControlForUser(
            String semanticAnswer,
            boolean ragRequested) {
        if (!ragRequested) {
            return RagControlPresentationBoundary.Projection.passThrough(semanticAnswer);
        }
        try {
            if (ragControlPresentationBoundary != null) {
                return ragControlPresentationBoundary.projectResult(semanticAnswer, true);
            }
            tracePut("ragControl.presentation.controllerFailure", true);
            tracePut("ragControl.presentation.controllerFailureType", "missing_boundary");
        } catch (RuntimeException failure) {
            tracePut("ragControl.presentation.controllerFailure", true);
            tracePut("ragControl.presentation.controllerFailureType",
                    SafeRedactor.traceLabelOrFallback(
                            failure.getClass().getSimpleName(), "runtime_exception"));
        }
        return RagControlPresentationBoundary.Projection.failClosed(null);
    }

    // ===== settings merge =====
    static boolean requestsAttachmentCorroboration(ChatRequestDto dto, boolean hasAttachments) {
        return hasAttachments && !"evidence_only".equalsIgnoreCase(
                java.util.Objects.toString(dto.getRagAnswerPolicy(), "").strip())
                && com.example.lms.service.DocumentScopeQuestionPolicy.allowsPublicCorroboration(dto.getMessage());
    }

    private boolean publicWebAllowed(ChatRequestDto dto, GuardContext guard) {
        return dto.getSearchMode() != SearchMode.OFF
                && !ConstraintRoutingResolver.hasExplicitWebSearchProhibition(dto.getMessage())
                && publicWebContentAllowed(dto, guard);
    }

    private boolean publicWebContentAllowed(ChatRequestDto dto, GuardContext guard) {
        return !com.example.lms.service.guard.PIISanitizer.containsPrivateData(dto.getMessage())
                && !SensitiveTopicDetector.isSensitiveText(dto.getMessage())
                && !memoOnlyInstruction(dto.getMessage())
                && (dto.getSearchScopes() == null || dto.getSearchScopes().isEmpty()
                        || dto.getSearchScopes().contains("web"))
                && (guard == null || (!guard.isSensitiveTopic()
                        && !guard.planBool("privacy.boundary.block-web-search", false)))
                && (searchEnvironment == null
                        || !searchEnvironment.getProperty("privacy.boundary.block-web-search", Boolean.class, false));
    }

    NaverSearchService.SearchResult searchPrefetch(String query, int topK, boolean publicSearch,
            boolean confirmedSubject) {
        if (stopPrefetchAfterProviderReceipt()) {
            TraceStore.putInternal("web.publicLight.identityAnchor", null);
            return new NaverSearchService.SearchResult(List.of(), null);
        }
        if (!publicSearch) {
            try {
                return webSearchProvider.searchWithTrace(query, topK);
            } finally {
                TraceStore.putInternal("web.publicLight.identityAnchor", null);
            }
        }
        TraceStore.inc("rag.dynamic.searchCalls");
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.publicLight.confirmedSubject", confirmedSubject);
        try {
            return webSearchProvider.searchWithTrace(query, topK);
        } finally {
            TraceStore.putInternal("web.publicLight.identityAnchor", null);
            TraceStore.putInternal("web.publicLight.confirmedSubject", null);
            TraceStore.putInternal("web.publicLight", null);
        }
    }

    private List<String> searchPrefetchRetry(String query, int topK, boolean publicSearch, String anchorSubject) {
        if (!publicSearch) {
            return stopPrefetchAfterProviderReceipt() ? List.of() : webSearchProvider.search(query, topK);
        }
        boolean stillAnchored = anchorSubject != null
                && new com.example.lms.util.QueryTypeHeuristics.ScopedEntity("", anchorSubject).isMentionedIn(query);
        return searchPrefetch(query, topK, true, stillAnchored).snippets();
    }

    private static boolean stopPrefetchAfterProviderReceipt() {
        if (!com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()) return false;
        com.example.lms.service.rag.WebSearchRetriever.recordTerminalStopIfMissing();
        return true;
    }

    private static String publicSearchQuery(ChatRequestDto dto) {
        return ConstraintRoutingResolver.hasExplicitWebSearchProhibition(dto.getMessage())
                ? dto.getMessage() : webRoutingQuery(dto);
    }

    private SearchDecision publicSearchDecision(ChatRequestDto dto, SearchMode mode, int topK) {
        var decisions = searchDecisionService == null ? DEFAULT_SEARCH_DECISION_SERVICE : searchDecisionService;
        return decisions.decideForPublicChatSurface(publicSearchQuery(dto), mode, topK, dto.getExecutionMode());
    }

    boolean decidePublicWebSearch(ChatRequestDto dto, SearchMode mode, boolean webAllowed, int topK) {
        return decidePublicWebSearch(dto, mode, webAllowed, topK, null);
    }

    private boolean decidePublicWebSearch(ChatRequestDto dto, SearchMode mode, boolean webAllowed, int topK,
            SearchDecision prefetchDecision) {
        if (!webAllowed || mode == SearchMode.OFF) {
            TraceStore.put("chat.search.light.reason", "request_or_policy_blocked");
            return false;
        }

        String query = dto.getMessage();
        var guard = GuardContextHolder.get();
        if ((guard != null && guard.isSensitiveTopic())
                || com.example.lms.service.guard.PIISanitizer.containsPrivateData(query)) {
            TraceStore.put("chat.search.light.reason", "private_or_sensitive_query");
            return false;
        }
        boolean automatic = mode == null || mode == SearchMode.AUTO;
        boolean strictModeOrFact = "FACT".equalsIgnoreCase(dto.getMode())
                || "STRICT".equalsIgnoreCase(dto.getMode())
                || (query != null && query.stripLeading().regionMatches(true, 0, "/strict", 0, 7));
        if (automatic && !strictModeOrFact && (NoEvidenceChatFallback.isCasualGreetingOnly(query)
                || NoEvidenceChatFallback.isLocalSocialReplyRequest(dto)
                || FollowUpTopicCarryoverHelper.isSessionAliasDeclaration(query))) {
            TraceStore.put("chat.search.light.reason", "self_contained_chat_task");
            return false;
        }
        // AUTO already capped topK for this request. Only the routing fields are consumed below.
        var decision = prefetchDecision != null ? prefetchDecision : publicSearchDecision(dto, mode, topK);
        var constraints = decision.constraintDecision();
        boolean webForbidden = constraints != null && constraints.webSearchConstraint() == TriConstraint.FORBIDDEN;
        boolean attachmentOverridesQueryOnlyDecision = hasAttachments(dto)
                && "self_contained_task".equals(decision.reason())
                && SearchDecisionService.isSelfContainedPublicTask(publicSearchQuery(dto));
        if (automatic && ((webForbidden && !attachmentOverridesQueryOnlyDecision)
                || "explicit_no_search_opt_out".equals(decision.reason()))) {
            TraceStore.put("chat.search.light.reason", decision.reason());
            TraceStore.put("rag.dynamic.route", decision.route().name());
            TraceStore.put("rag.dynamic.routeReason", decision.reason());
            return false;
        }
        boolean selfContainedDirect = automatic && !strictModeOrFact
                && dto.getMessage() != null
                && (dto.getAttachmentIds() == null || dto.getAttachmentIds().isEmpty())
                && decision.route() == DynamicRagRoute.DIRECT_ANSWER
                && ("explicit_no_search_opt_out".equals(decision.reason())
                        || "self_contained_task".equals(decision.reason()));
        boolean evidenceRequired = automatic && !selfContainedDirect
                && (strictModeOrFact || !NoEvidenceChatFallback.permitsDynamicDirectAnswer(dto));
        if (!decision.shouldSearch() && !evidenceRequired) {
            TraceStore.put("chat.search.light.reason", decision.reason());
            TraceStore.put("rag.dynamic.route", decision.route().name());
            TraceStore.put("rag.dynamic.routeReason", decision.reason());
            return false;
        }
        TraceStore.put("rag.dynamic.route", decision.route().name());
        TraceStore.put("rag.dynamic.routeReason", decision.reason());
        TraceStore.put("chat.search.autoDecision.depth", decision.depth().name());
        TraceStore.putInternal("web.codex.deepRequested", decision.depth() == SearchDecision.Depth.DEEP);
        TraceStore.put("chat.search.autoDecision.source", dto.getContinuedWebQuery() == null
                ? "policy" : "owned_research_follow_up");
        TraceStore.put("chat.search.light.requested", true);
        return true;
    }

    static String resolveSyncTraceSurface(HttpServletRequest request) {
        if (request == null || isPublicChatBrowser(request)) {
            return "chat";
        }
        String awxSurface = request.getHeader("X-Awx-Surface");
        if (awxSurface != null && !awxSurface.isBlank()) {
            String norm = awxSurface.strip().toLowerCase(Locale.ROOT);
            if ("meta-rayban-display".equals(norm) || "mrbd".equals(norm)
                    || "meta-display".equals(norm) || "display".equals(norm)) {
                return "display";
            }
            return "chat";
        }
        String chatSurface = request.getHeader("X-Awx-Chat-Surface");
        if ("display".equalsIgnoreCase(chatSurface == null ? "" : chatSurface.strip())) {
            return "display";
        }
        String referer = request.getHeader("Referer");
        if (referer != null && !referer.isBlank()) {
            try {
                String path = java.net.URI.create(referer).getPath();
                if (path != null && (path.equals("/display") || path.startsWith("/display/"))) {
                    return "display";
                }
            } catch (IllegalArgumentException ignored) {
                // ignore malformed Referer
            }
        }
        return "chat";
    }

    static boolean isPublicChatBrowser(HttpServletRequest request) {
        if ("chat".equals(request.getHeader("X-Awx-Chat-Surface"))) {
            return true;
        }
        if (!"same-origin".equals(request.getHeader("Sec-Fetch-Site"))) {
            return false;
        }
        String referer = request.getHeader("Referer");
        if (referer == null) {
            return false;
        }
        try {
            return "/chat".equals(java.net.URI.create(referer).getPath());
        } catch (IllegalArgumentException malformed) {
            return false;
        }
    }

    static boolean deferPrefetchForRequestedSource(String query, SearchMode mode) {
        return mode == SearchMode.AUTO && (RequestedSourceUrl.fromQuery(query) != null || preferApiOrigin(query, mode));
    }

    // ChatWebRetrievalStep reads the exact publisher section before falling back to
    // index search. An earlier provider failure would prevent that first read.
    private static boolean preferApiOrigin(String query, SearchMode mode) {
        if (mode != SearchMode.AUTO || query == null || query.contains("://")) return false;
        var source = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(query);
        return source != null && !source.sections() && source.path().contains("/docs/api/")
                && com.example.lms.service.rag.detector.QueryRiskClassifier.classify(query, null)
                        != com.example.lms.service.rag.detector.RiskBand.HIGH
                && RequestedSourceUrl.requestedDetail(java.net.URI.create("https://" + source.host() + source.path()), query) != null;
    }

    static ChatRequestDto applyAutomaticSearch(ChatRequestDto dto) {
        var intent = dto.getRetrievalRequestIntent();
        var requestedMode = dto.getSearchMode();
        boolean explicitOff = explicitPublicSearchOff(dto);
        var mode = explicitOff ? SearchMode.OFF : effectiveSearchMode(dto.getMessage(),
                requestedMode == SearchMode.OFF ? SearchMode.AUTO : requestedMode);
        String routeQuery = publicSearchQuery(dto);
        var decision = DEFAULT_SEARCH_DECISION_SERVICE.decideForPublicChatSurface(
                routeQuery, mode, dto.getWebTopK(), dto.getExecutionMode());
        boolean optOut = "explicit_no_search_opt_out".equals(decision.reason()) && mode == SearchMode.AUTO;
        boolean strictModeOrFact = "FACT".equalsIgnoreCase(dto.getMode())
                || "STRICT".equalsIgnoreCase(dto.getMode())
                || (dto.getMessage() != null && dto.getMessage().stripLeading().regionMatches(true, 0, "/strict", 0, 7));
        boolean selfContainedDirect = !strictModeOrFact && mode == SearchMode.AUTO
                && dto.getMessage() != null
                && (dto.getAttachmentIds() == null || dto.getAttachmentIds().isEmpty())
                && ("explicit_no_search_opt_out".equals(decision.reason())
                        || "self_contained_task".equals(decision.reason())
                        || SearchDecisionService.isSelfContainedPublicTask(routeQuery)
                        || NoEvidenceChatFallback.isCasualGreetingOnly(dto.getMessage())
                        || NoEvidenceChatFallback.isLocalSocialReplyRequest(dto));
        boolean direct = decision.route() == DynamicRagRoute.DIRECT_ANSWER
                && (optOut || selfContainedDirect || NoEvidenceChatFallback.permitsDynamicDirectAnswer(dto));
        boolean alwaysSearch = !explicitOff && !direct && decision.route() != DynamicRagRoute.LITE_RAG;
        return dto.toBuilder().searchMode(mode).useWebSearch(!explicitOff && !direct)
                .continuedWebQuery(explicitOff ? null : dto.getContinuedWebQuery())
                .alwaysSearchNaverBrave(alwaysSearch).googleSearchRescueEnabled(false)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(explicitOff ? false : null,
                        intent == null ? dto.getUseRag() : intent.rag()))
                .build();
    }

    // Keep the typed supplier on expiry so ordinary retrieval stays closed. Report unavailable
    // evidence separately from a completed search that returned zero matches.
    private static final ChatWorkflow.WebEvidenceSupplier UNAVAILABLE_PRIOR_EVIDENCE = query -> {
        throw new IllegalStateException("prior_evidence_unavailable");
    };

    // AUTO can choose direct generation for a recap. Reconsider only owner-bound prior evidence.
    // This copy is for reuse eligibility only. It never authorizes a prefetch or a fresh fallback.
    static ChatRequestDto priorEvidenceRequest(ChatRequestDto dto, List<Content> prior, boolean automatic) {
        if (!automatic || dto.isUseWebSearch() || dto.getSearchMode() != SearchMode.AUTO
                || explicitPublicSearchOff(dto) || ConstraintRoutingResolver.hasExplicitWebSearchProhibition(dto.getMessage())
                || !com.example.lms.service.ChatInputPolicyStep.requiresRetainedVerification(prior)) {
            return dto;
        }
        var candidate = dto.toBuilder().useWebSearch(true).build();
        return ChatWorkflow.hasReusablePriorWebEvidence(prior, candidate) ? candidate : dto;
    }

    private static boolean explicitPublicSearchOff(ChatRequestDto dto) {
        var snapshot = dto.getChatSettingsSnapshot();
        return snapshot != null
                ? Boolean.FALSE.equals(snapshot.request().get("useWebSearch"))
                        || "OFF".equalsIgnoreCase(java.util.Objects.toString(snapshot.request().get("searchMode"), ""))
                : (dto.getMessage() != null && dto.getSearchMode() == SearchMode.OFF)
                    || (Boolean.TRUE.equals(dto.getWebSearchExplicit()) && Boolean.FALSE.equals(dto.getUseWebSearch()));
    }

    private ChatRequestDto mergeForChatSurface(ChatRequestDto request, boolean automaticPublicSearch) {
        return mergeForChatSurface(request, automaticPublicSearch, null, null, null);
    }

    private ChatRequestDto mergeForChatSurface(ChatRequestDto request, boolean automaticPublicSearch,
            ChatSession session, String username, String ownerKey) {
        ChatRequestDto resolved = mergeWithSettings(request);
        boolean ordinal = FollowUpTopicCarryoverHelper.isOrdinalReference(resolved.getMessage());
        if (!automaticPublicSearch && !ordinal) return resolved;
        String message = resolved.getMessage();
        if (session != null && session.getId() != null && !explicitPublicSearchOff(resolved) && !hasAttachments(resolved)
                && ChatWorkflow.canReadPreviousTurn(resolved) && (ordinal || isResearchFollowUp(message))
                && publicWebContentAllowed(resolved, GuardContextHolder.get())
                && ChatSessionAccessGuard.canAccess(session, username, ownerKey)) {
            try {
                String continued = historyService.getRecentHistoryWindow(session.getId(), PREFETCH_ANCHOR_HISTORY_TURNS)
                        .map(history -> continuedWebQuery(history, message)).orElse(null);
                if (continued != null && !SensitiveTopicDetector.isSensitiveText(continued)
                        && !com.example.lms.service.guard.PIISanitizer.containsPrivateData(continued)) {
                    resolved.bindContinuedWebQuery(continued);
                }
            } catch (RuntimeException historyUnavailable) {
                logSuppressed("prefetchAnchor.continuedResearch");
            }
        }
        // A position without an owner-bound subject cannot authorize a web lookup or cached material.
        if (ordinal && resolved.getContinuedWebQuery() == null && !hasAttachments(resolved)
                && RequestedSourceUrl.fromQuery(message) == null
                && message.stripLeading().matches("(?s)그\\s*중.*")) {
            return resolved.toBuilder().searchMode(SearchMode.OFF).useWebSearch(false)
                    .alwaysSearchNaverBrave(false).googleSearchRescueEnabled(false).build();
        }
        return automaticPublicSearch ? applyAutomaticSearch(resolved) : resolved;
    }

    private static final java.util.regex.Pattern ARITHMETIC_QUESTION_PREFIX = java.util.regex.Pattern.compile(
            "(?iu)^\\h*(?:what\\h+is|what['’]s|calculate)\\h+(?=[+-]?\\d)");

    private static String webRoutingQuery(ChatRequestDto request) {
        if (request.getContinuedWebQuery() != null) return request.getContinuedWebQuery();
        String query = request.getMessage();
        var executionMode = request.getExecutionMode();
        if (query != null && NoEvidenceChatFallback.permitsDynamicDirectAnswer(request)
                && (executionMode == null || executionMode == com.example.lms.domain.enums.ExecutionMode.AUTO)) {
            // Classify the arithmetic expression without rewriting the request or provider query.
            String expression = ARITHMETIC_QUESTION_PREFIX.matcher(query).replaceFirst("");
            if (!expression.equals(query) && SearchDecisionService.isSelfContainedPublicTask(expression)) {
                return expression;
            }
        }
        return query;
    }

    private ChatRequestDto mergeWithSettings(ChatRequestDto ui) {
        if (chatDefaultsProperties == null) // Direct legacy fixtures do not create a Spring properties bean.
            return ChatRequestSettingsMerger.merge(ui, settingsService.getAllSettings(), defaultUseRag, log);
        var snapshot = ui.getChatSettingsSnapshot();
        var resolved = ChatRequestSettingsMerger.resolve(ui, snapshot == null ? Map.of() : snapshot.user(),
                snapshot == null ? settingsService.getChatAdminOverrides() : snapshot.admin(), chatDefaultsProperties, log);
        TraceStore.put("chat.settings.sources", resolved.sources());
        TraceStore.put("chat.settings.defaultsVersion", chatDefaultsProperties.getDefaultsVersion());
        return resolved.request();
    }

    /**
     * Propagate the effective always-search flag into the guard context so
     * pre-workflow plan selection and budget projection observe the same value
     * ChatWorkflow re-derives at generation time. Resolution order mirrors the
     * workflow precedence (request flag, then the bound settings snapshot
     * user > admin > factory); an unresolved flag leaves the context untouched
     * instead of clobbering an existing binding.
     */
    static void propagateAlwaysSearchNaverBrave(ChatRequestDto dto, GuardContext context) {
        if (dto == null || context == null) {
            return;
        }
        Boolean flag = dto.getAlwaysSearchNaverBrave();
        var snapshot = dto.getChatSettingsSnapshot();
        if (flag == null && snapshot != null) {
            for (Map<String, Object> tier : Arrays.asList(
                    snapshot.user(), snapshot.admin(), snapshot.factory())) {
                if (tier != null && tier.get("alwaysSearchNaverBrave") instanceof Boolean resolved) {
                    flag = resolved;
                    break;
                }
            }
        }
        if (flag != null) {
            context.setAlwaysSearchNaverBrave(flag);
        }
    }

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.service.rag.graph.GeneralGraphSourceAuthority generalGraphSourceAuthority;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.service.rag.graph.BrainStateChatWorkflowAspect generalGraphCapture;

    private void restoreAttachmentSelection(ChatRequestDto request,ChatSession session,String username,String ownerKey){
        if (request == null || hasAttachments(request)) return;
        request.setAttachmentGraphConsent(false);
        if (session == null || generalGraphSourceAuthority == null) return;
        if (explicitNamedWebDocument(request.getMessage())
                || FollowUpTopicCarryoverHelper.hasExplicitTopicShift(request.getMessage(), null)) return;
        boolean literal = ChatAttachmentQuestionDetector.looksLikeAttachmentQuestion(request.getMessage());
        if (!literal && (!ChatWorkflow.canReadPreviousTurn(request)
                || !ChatWorkflow.isAttachmentFieldRecallQuestion(request.getMessage()))) return;
        try{
            com.example.lms.service.rag.graph.GeneralGraphScope.authorize(session,username,ownerKey)
                .ifPresent(scope -> {
                    if (!literal && historyService.getRecentHistoryWindow(session.getId(), 7)
                            .map(turns -> ChatWorkflow.previousAttachmentFieldRequest(request.getMessage(), turns))
                            .isEmpty()) return;
                    var selected = generalGraphSourceAuthority.selectedAttachmentIds(scope);
                    if (selected.isEmpty() || (!literal && selected.size() != 1)) return;
                    request.setAttachmentIds(selected);
                    bindAttachmentOwnerIfPresent(request, username, ownerKey);
                });
        }catch(RuntimeException unavailable){TraceStore.put("attachment.selection.restore","unavailable");}
    }

    static boolean explicitNamedWebDocument(String message) {
        return com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(message) != null;
    }

    private void captureFinalizedGraph(ChatRequestDto request, com.example.lms.service.rag.graph.GeneralGraphScope scope,
                                       Long userMessageId, Long assistantMessageId, boolean held,
                                       boolean partialEvidenceHold, boolean memoryApproved) {
        if (userMessageId == null || assistantMessageId == null
                || com.example.lms.service.NoEvidenceChatFallback.isLocalSocialReplyRequest(request)) return;
        // A partial answer hold forbids transcript memory. Consented originals have separate capture authority.
        var consentedAttachments = explicitlyConsentedGraphAttachments(request);
        if (held && (!partialEvidenceHold || consentedAttachments.isEmpty())) return;
        try {
            var selectedAttachments = held ? consentedAttachments : request.getUsedAttachmentSources();
            if (generalGraphSourceAuthority != null && !selectedAttachments.isEmpty()) {
                generalGraphSourceAuthority.rememberAttachmentSelection(scope, selectedAttachments, true);
            }
            if (generalGraphCapture != null) {
                generalGraphCapture.captureFinalized(scope, userMessageId, assistantMessageId,
                        consentedAttachments, !held && memoryApproved);
            }
        } catch (RuntimeException unavailable) {
            TraceStore.put("retrieval.kg.brainState.capture.outcome", "failed");
        }
    }

    private static java.util.List<com.example.lms.service.rag.graph.KgChunk.SourceRef> explicitlyConsentedGraphAttachments(
            ChatRequestDto request) {
        if (!Boolean.TRUE.equals(request.getAttachmentGraphConsent()) || !hasAttachments(request)) {
            return java.util.List.of();
        }
        return request.getUsedAttachmentSources().stream().filter(ref -> {
            String id = com.example.lms.service.rag.graph.GeneralGraphSourceAuthority.sourceAttachmentId(ref.sourceId());
            return id != null && request.getAttachmentIds().contains(id);
        }).toList();
    }

    private void emitFinalizedUnderstanding(
            com.example.lms.service.understanding.UnderstandingCommitService.TranscriptPlan plan,
            ChatRunExecutionContext exactRun, Long assistantMessageId) {
        if (assistantMessageId == null || assistantMessageId <= 0 || exactRun == null || plan == null
                || plan.finalized() == null || plan.fallback() == null || chatStreamEmitter == null) return;
        try { chatStreamEmitter.emitUnderstanding(exactRun, plan.fallback()); }
        catch (Exception ignore) { logSuppressed("finalized.understanding.emit"); }
    }

    private void bindGeneralGraphScope(ChatRequestDto request, ChatSession session,
                                       String username, String ownerKey) {
        request.bindGeneralGraphScope(null);
        if (generalGraphSourceAuthority == null || session == null || session.getId() == null) return;
        try {
            request.bindGeneralGraphScope(generalGraphSourceAuthority
                    .bindOwnedPolicy(session.getId(), username, ownerKey, request.getMemoryProfile()).orElse(null));
        } catch (RuntimeException unavailable) {
            TraceStore.put("retrieval.kg.scope.disabledReason", "source_authority_unavailable");
        }
    }

    private static void bindAttachmentOwnerIfPresent(
            ChatRequestDto request,
            String username,
            String ownerKey) {
        if (request == null
                || request.getAttachmentIds() == null
                || request.getAttachmentIds().isEmpty()) {
            return;
        }
        request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forActor(username, ownerKey));
    }

    private PublicChatAdmissionGuard.Lease requireChatAdmission(String username, String ownerKey) {
        String ownerHash = AttachmentOwnerIdentity.forActor(username, ownerKey).hash();
        return publicChatAdmissionGuard.tryAcquire(ownerHash)
                .orElseThrow(PublicChatAdmissionGuard::rejection);
    }

    private void validateEffectiveBudgetEarly(ChatRequestDto request) {
        validateEffectiveBudgetEarly(request, true);
    }

    private void validateEffectiveBudgetEarly(ChatRequestDto request, boolean includeStoredSession) {
        validateEffectiveBudgetEarly(request, includeStoredSession, false);
    }

    private void validateEffectiveBudgetEarly(ChatRequestDto request, boolean includeStoredSession,
                                             boolean automaticPublicSearch) {
        if (includeStoredSession) applyStoredSessionMetaForProjection(request);
        try {
            publicRequestBudgetGuard.validateChatEffective(mergeForChatSurface(request, automaticPublicSearch));
        } catch (PublicRequestBudgetGuard.Rejection rejection) {
            throw rejection;
        } catch (RuntimeException deferredSettingsFailure) {
            TraceStore.put("public.request.budget.effectiveValidationDeferred", true);
            TraceStore.put("public.request.budget.effectiveValidationDeferredReason", "settings_unavailable");
        }
    }

    private void validateProjectedBudgetBeforeStream(ChatRequestDto request,
                                                     String jamminiMode,
                                                     String guardLevel,
                                                     boolean includeStoredSession,
                                                     boolean identityDiscoveryAllowed,
                                                     boolean automaticPublicSearch) {
        if (includeStoredSession) applyStoredSessionMetaForProjection(request);
        ChatRequestDto dto = mergeForChatSurface(request, automaticPublicSearch);
        com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(dto.getExecutionMode());
        GuardContext context = GuardContext.defaultContext();
        propagateAlwaysSearchNaverBrave(dto, context);
        if (jamminiMode != null && !jamminiMode.isBlank()) {
            context.setHeaderMode(jamminiMode);
            context.setMode(jamminiMode);
            context.setPlanId(jamminiMode);
            if ("S1".equalsIgnoreCase(jamminiMode) || "safe".equalsIgnoreCase(jamminiMode)) {
                context.setMemoryProfile("MEMORY");
            } else if ("S2".equalsIgnoreCase(jamminiMode)
                    || "brave".equalsIgnoreCase(jamminiMode)
                    || "free".equalsIgnoreCase(jamminiMode)
                    || "zero_break".equalsIgnoreCase(jamminiMode)) {
                context.setMemoryProfile("NONE");
            }
        }
        if (guardLevel != null && !guardLevel.isBlank()) {
            context.setGuardLevel(guardLevel);
        }
        if (dto.getMessage() != null) {
            context.setEntityQueryFromQuestion(dto.getMessage());
            context.setUserQuery(dto.getMessage());
        }

        boolean hasAttachments = hasAttachments(dto);
        boolean localSocialReply = com.example.lms.service.NoEvidenceChatFallback.isLocalSocialReplyRequest(dto);
        boolean attachmentQuestion = ChatAttachmentQuestionDetector.looksLikeAttachmentQuestion(dto.getMessage());
        if (sensitiveTopicDetector != null) {
            try {
                sensitiveTopicDetector.applyTo(context, dto);
            } catch (Exception suppressed) {
                logSuppressed("budget.preStream.sensitiveTopic");
            }
        }

        PlanHints planHints = null;
        boolean allowWeb = true;
        boolean allowRag = true;
        try {
            AnswerMode answerMode = AnswerMode.fromString(dto.getMode());
            QueryDomain queryDomain = context.isSensitiveTopic() ? QueryDomain.SENSITIVE : QueryDomain.GENERAL;
            if (workflowOrchestrator != null && !localSocialReply) {
                boolean autoDefaultPlan = (jamminiMode == null || jamminiMode.isBlank()
                        || "S1".equalsIgnoreCase(jamminiMode))
                        && !Boolean.TRUE.equals(dto.getOfficialSourcesOnly())
                        && !org.springframework.util.StringUtils.hasText(dto.getDomainProfile());
                TraceStore.putInternal("chat.plan.autoSelectedDefault", autoDefaultPlan);
                boolean identityDiscovery = identityDiscoveryAllowed
                        && prefersAutomaticIdentityPlan(dto, answerMode, hasAttachments, jamminiMode, guardLevel);
                workflowOrchestrator.ensurePlanSelected(
                        context, answerMode, queryDomain, dto.getMessage(), hasAttachments, identityDiscovery);
            }
            if (!localSocialReply && planHintApplier != null && context.getPlanId() != null) {
                planHints = planHintApplier.load(context.getPlanId());
                planHintApplier.applyToGuardContext(planHints, context);
            }
            allowWeb = planHints == null || planHints.allowWeb() != Boolean.FALSE;
            allowRag = planHints == null || planHints.allowRag() != Boolean.FALSE;
        } catch (PublicRequestBudgetGuard.Rejection rejection) {
            throw rejection;
        } catch (Exception suppressed) {
            logSuppressed("budget.preStream.plan");
        }

        boolean requestedWeb = Boolean.TRUE.equals(dto.isUseWebSearch());
        boolean directDebug = AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(dto.getMessage());
        boolean directLiteral = ChatWorkflow.isDirectLiteralAnswerRequest(dto.getMessage());
        boolean directModeStatus = ChatWorkflow.isCurrentModeStatusRequest(dto.getMessage());
        boolean directSupabase = ChatWorkflow.isSupabaseOperationalJudgmentRequest(dto.getMessage());
        boolean mixedAttachmentResearch = requestsAttachmentCorroboration(dto, hasAttachments);
        boolean finalWeb = (!localSocialReply || automaticPublicSearch)
                && (!hasAttachments || !attachmentQuestion || mixedAttachmentResearch)
                && requestedWeb
                && !directDebug
                && !directLiteral
                && !directModeStatus
                && !directSupabase
                && allowWeb
                && (!(automaticPublicSearch || mixedAttachmentResearch) || publicWebAllowed(dto, context));
        boolean finalRag = !localSocialReply && allowRag
                && Boolean.TRUE.equals(dto.isUseRag())
                && !directDebug
                && !directLiteral
                && !directModeStatus
                && !directSupabase;
        boolean workflowWeb = directModeStatus ? requestedWeb : finalWeb;
        boolean workflowRag = directModeStatus ? Boolean.TRUE.equals(dto.isUseRag()) : finalRag;

        publicRequestBudgetGuard.validateChatProjected(
                dto, planHints, context.getPlanId(), workflowWeb, workflowRag);
    }

    @Autowired(required = false)
    private ChatConversationExportSupport conversationExport;

    private ChatConversationExportSupport.Actor exportActor(Authentication authentication) {
        String username = authentication != null && authentication.isAuthenticated() ? authentication.getName() : null;
        return new ChatConversationExportSupport.Actor(username, ownerKeyResolver.ownerKey());
    }

    @GetMapping("/sessions/export-options")
    public ResponseEntity<?> conversationExportOptions(Authentication authentication,
            @RequestParam(value = "before", required = false) String before,
            @RequestParam(value = "limit", defaultValue = "50") int limit) {
        return conversationExportResponse(() -> conversationExport.options(exportActor(authentication), before, limit));
    }

    @PostMapping("/sessions/exports")
    public ResponseEntity<?> captureConversationExport(Authentication authentication,
            @RequestBody ChatConversationExportSupport.Selection selection) {
        return conversationExportResponse(() -> conversationExport.capture(exportActor(authentication), selection));
    }

    @GetMapping("/sessions/exports/{exportId}")
    public ResponseEntity<?> downloadConversationExport(Authentication authentication,
            @PathVariable("exportId") String exportId,
            @RequestParam(value = "format", defaultValue = "json") String format) {
        return conversationExportResponse(() -> conversationExport.download(exportActor(authentication), exportId, format));
    }

    private ResponseEntity<?> conversationExportResponse(java.util.function.Supplier<Object> operation) {
        String requestId = java.util.UUID.randomUUID().toString();
        if (conversationExport == null) return ResponseEntity.status(503).header("Cache-Control", "no-store")
                .header("X-Request-Id", requestId).body(Map.of("reasonCode", "EXPORT_UNAVAILABLE", "requestId", requestId));
        try {
            Object result = operation.get();
            if (result instanceof ResponseEntity<?> response) return ResponseEntity.status(response.getStatusCode())
                    .headers(response.getHeaders()).header("X-Request-Id", requestId).body(response.getBody());
            return ResponseEntity.ok().header("Cache-Control", "no-store").header("X-Request-Id", requestId).body(result);
        } catch (ChatConversationExportSupport.ExportFailure failure) {
            return ResponseEntity.status(failure.status).header("Cache-Control", "no-store")
                    .header("X-Request-Id", requestId).body(Map.of("reasonCode", failure.reason, "requestId", requestId));
        }
    }

    // ===== other APIs =====

    // MERGE_HOOK:PROJ_AGENT::JAMMINI_PROJECTION_V1
    @GetMapping("/sessions")
    public java.util.List<SessionInfo> sessions(
            @AuthenticationPrincipal org.springframework.security.core.userdetails.UserDetails principal,
            @RequestParam(name = "limit", defaultValue = "50") int limit,
            jakarta.servlet.http.HttpServletRequest request) {
        if (isRealAdmin(principal)) {
            return historyService.getAllSessionsForAdmin(limit).stream()
                    .map(s -> new SessionInfo(
                            s.getId(),
                            s.getTitle(),
                            ChatModelMetaSupport.safeTrim(s.getLastAnswerMode()),
                            s.getLastTraceTurnId()))
                    .toList();
        }
        String user = principal != null ? principal.getUsername() : "anonymousUser";
        String clientIp = resolveClientIp(request);
        String currentKey = ownerKeyResolver.ownerKey();
        if (isSharedFallbackOwnerKey(currentKey)) {
            return java.util.List.of();
        }

        java.util.List<ChatSession> list = historyService.getSessionsForUser(user, clientIp, limit);
        return list.stream()
                .filter(s -> s.getAdministrator() == null
                        ? s.getOwnerKey() != null && s.getOwnerKey().equals(currentKey)
                        : s.getAdministrator().getUsername().equals(user))
                .map(s -> new SessionInfo(
                        s.getId(),
                        s.getTitle(),
                        ChatModelMetaSupport.safeTrim(s.getLastAnswerMode()),
                        s.getLastTraceTurnId()))
                .toList();
    }

    @DeleteMapping("/sessions/{id}")
    public ResponseEntity<?> deleteSession(@PathVariable Long id, Authentication authentication) {
        String username = (authentication != null && authentication.isAuthenticated())
                ? authentication.getName()
                : null;
        boolean isAdmin = (authentication != null && authentication.isAuthenticated())
                && authentication.getAuthorities().stream().anyMatch(a -> a.getAuthority().equals("ROLE_ADMIN"));

        ChatSession session = historyService.getSessionWithMessages(id);

        if (session == null) {
            return ResponseEntity.status(HttpStatus.NOT_FOUND)
                    .body(Map.of(
                            "action", "RESET_SESSION",
                            "message", SESSION_EXPIRED_MESSAGE,
                            "error", "SESSION_NOT_FOUND"));
        }

        if (!isAdmin) {
            var owner = session.getAdministrator();
            if (owner == null) {
                // Guest session: allow only when ownerKey matches current request
                String currentKey = ownerKeyResolver.ownerKey();
                if (session.getOwnerKey() == null || !session.getOwnerKey().equals(currentKey)) {
                    return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
                }
            } else {
                if (username == null || !owner.getUsername().equals(username)) {
                    return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
                }
            }
        }

        if (runRegistry != null) {
            try {
                runRegistry.cancelSessionForDeletion(id);
            } catch (ChatRunRegistry.SessionDeletionFenceException fenceFailure) {
                return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                        .body(Map.of(
                                "action", "RETRY",
                                "error", "SESSION_DELETION_FENCE_UNAVAILABLE",
                                "reason", fenceFailure.reason()));
            }
        }
        historyService.deleteSession(id);
        return ResponseEntity.noContent().build();
    }

    /** GET /api/chat/sessions/{id} */
    @GetMapping("/sessions/{id}")
    public ResponseEntity<?> getSession(
            @PathVariable Long id,
            @RequestParam(name = "restoreProbe", defaultValue = "false") boolean restoreProbe,
            @RequestParam(name = "limit", defaultValue = "200") int limit,
            @RequestParam(name = "debug", defaultValue = "false") boolean debug,
            Authentication authentication) {
        return getSessionResponse(
                id,
                restoreProbe,
                debug,
                authentication,
                historyService.getSessionWithMessages(id, limit));
    }

    public ResponseEntity<?> getSession(
            Long id,
            boolean restoreProbe,
            Authentication authentication) {
        return getSessionResponse(
                id,
                restoreProbe,
                false,
                authentication,
                historyService.getSessionWithMessages(id));
    }

    /** Consult only the public snapshot immediately before this persisted user turn. */
    static ChatResult priorPublicSources(List<MessageDto> turns, Long userId) {
        int last = turns.size() - 1;
        if (last >= 1 && userId != null && userId.equals(turns.get(last).turnId())
                && "user".equals(turns.get(last).role())) {
            MessageDto previous = turns.get(last - 1);
            if ("assistant".equals(previous.role()) && previous.turnId() != null
                    && previous.turnId() < userId && previous.evidence() != null) {
                var names = new java.util.LinkedHashSet<String>();
                var published = new java.util.ArrayList<RagEvidenceMetadata>();
                for (var item : previous.evidence()) {
                    if (item == null) continue;
                    String url = com.example.lms.service.rag.RagEvidenceAttributionService.sanitizePublicUrl(item.source());
                    if ("WEB".equals(item.kind()) && url != null) names.add(url);
                    else if (item.attachment() != null && item.attachment().filename() != null
                            && item.attachment().filename().matches("[\\p{L}\\p{N} ._-]{1,120}"))
                        names.add(item.attachment().filename() + " (rev " + item.attachment().revision() + ")");
                    else continue;
                    published.add(item);
                }
                if (!names.isEmpty()) return ChatResult.of("직전 답변에 공개된 자료입니다.\n"
                        + String.join("\n", names), "history:public-sources", false, java.util.Set.of(), List.copyOf(published));
            }
        }
        return ChatResult.of("직전 답변에서 확인할 수 있는 공개 출처가 없습니다.", "history:public-sources", false);
    }

    private ResponseEntity<?> getSessionResponse(
            Long id,
            boolean restoreProbe,
            boolean debug,
            Authentication authentication,
            ChatSession session) {
        String username = authentication != null && authentication.isAuthenticated()
                ? authentication.getName()
                : null;
        boolean isAdmin = !interviewDemo && isAdmin(authentication);

        if (session == null) {
            if (restoreProbe) {
                return restoreProbeReset("SESSION_UNAVAILABLE");
            }
            return ResponseEntity.status(HttpStatus.NOT_FOUND)
                    .body(Map.of(
                            "action", "RESET_SESSION",
                            "message", SESSION_EXPIRED_MESSAGE,
                            "error", "SESSION_NOT_FOUND"));
        }

        var owner = session.getAdministrator();
        boolean traceOwner = owner == null
                ? session.getOwnerKey() != null && session.getOwnerKey().equals(ownerKeyResolver.ownerKey())
                : username != null && owner.getUsername().equals(username);
        if (!traceOwner && !isRealAdmin(authentication)) {
            if (restoreProbe) {
                return restoreProbeReset("SESSION_UNAVAILABLE");
            }
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }

        return ChatSessionDetailResponseBuilder.build(
                session,
                username,
                objectMapper,
                settingsService.getAllSettings(),
                isAdmin && traceOwner && (debug || exposeTrace),
                traceOwner,
                traceOwner ? latestSessionRunState(id) : null,
                log);
    }

    private Map<String, Object> latestSessionRunState(Long sessionId) {
        try {
            var view = runRegistry.currentRunToken(sessionId)
                    .flatMap(token -> runRegistry.describeExact(sessionId, token))
                    .filter(ChatRunRegistry.RunView::current)
                    .orElse(null);
            if (view == null) return null;
            var status = view.status();
            var outcome = view.outcome();
            return Map.of(
                    "running", status == ChatRunRegistry.Status.RUNNING || status == ChatRunRegistry.Status.COMMITTING,
                    "runStatus", status.name().toLowerCase(java.util.Locale.ROOT),
                    "terminal", view.terminal(),
                    "currentRun", view.current(),
                    "persisted", outcome != null && outcome.persisted(),
                    "generationOutcome", outcome == null ? "not_observed" : outcome.generationOutcome(),
                    "terminalReason", outcome == null ? "not_observed" : outcome.terminalReason(),
                    "finalDeliveryFailureReason",
                            outcome == null ? "not_observed" : outcome.finalDeliveryFailureReason());
        } catch (RuntimeException suppressed) {
            logSuppressed("chat.sessionDetail.latestRunState");
            return null;
        }
    }

    @GetMapping("/sessions/{id}/traces/{snapshotId}/html")
    public ResponseEntity<?> getSessionTraceHtml(
            @PathVariable("id") Long id,
            @PathVariable("snapshotId") String snapshotId,
            Authentication authentication,
            @RequestParam(value = "format", defaultValue = "html") String format) {
        if (!"html".equals(format) && !"bundle".equals(format) && !"json".equals(format)) return ResponseEntity.badRequest().build();
        if (id == null || id <= 0 || !ChatTraceMetaMessageRestorer.isSafeTraceSnapshotId(snapshotId)) {
            return ResponseEntity.notFound().build();
        }
        ChatSession session = historyService.getSessionWithMessages(id);
        ResponseEntity<?> access = getSessionResponse(id, false, true, authentication, session);
        if (!access.getStatusCode().is2xxSuccessful()) return access;
        if (session == null || !id.equals(session.getId())
                || !(access.getBody() instanceof SessionDetail detail)) return ResponseEntity.notFound().build();
        if ("json".equals(format)) {
            String turnReference = snapshotId.matches("turn_[0-9]{1,18}") ? snapshotId.substring(5) : null;
            ChatTraceMetaMessageRestorer.SnapshotPointer jsonPointer = null;
            Long pointerMessageId = null;
            for (var message : session.getMessages()) {
                if (!"system".equals(message.getRole())) continue;
                var parsed = ChatTraceMetaMessageRestorer.parseSnapshotPointer(message.getContent(), message.getId());
                if (parsed.isEmpty() || (turnReference == null ? !snapshotId.equals(parsed.get().snapshotId())
                        : !turnReference.equals(String.valueOf(message.getId())))) continue;
                if (jsonPointer != null) return ResponseEntity.notFound().build();
                jsonPointer = parsed.get(); pointerMessageId = message.getId();
            }
            if (jsonPointer == null || jsonPointer.assistantMessageId() == null) return ResponseEntity.notFound().build();
            Long assistant = jsonPointer.assistantMessageId();
            String pointerSnapshotId = jsonPointer.snapshotId();
            var authorizedTraces = detail.turnTraces().stream()
                    .filter(trace -> pointerSnapshotId.equals(trace.snapshotId())).toList();
            if (authorizedTraces.size() != 1 || !assistant.equals(authorizedTraces.get(0).turnId()))
                return ResponseEntity.notFound().build();
            return ResponseEntity.ok().header("Cache-Control", "no-store").body(
                    Map.of("traceTurnId", pointerMessageId, "assistantMessageId", assistant,
                            "snapshotId", pointerSnapshotId, "diagnostics", jsonPointer.diagnostics()));
        }
        var matches = detail.turnTraces().stream().filter(t -> snapshotId.equals(t.snapshotId())).toList();
        if (matches.size() != 1) return ResponseEntity.notFound().build();
        Long assistantId = matches.get(0).turnId();
        ChatTraceMetaMessageRestorer.SnapshotPointer owned = null;
        LocalDateTime capturedAt = null;
        for (var message : session.getMessages()) {
            if (!"system".equals(message.getRole())) continue;
            var parsed = ChatTraceMetaMessageRestorer.parseSnapshotPointer(message.getContent(), message.getId());
            if (parsed.isEmpty() || !snapshotId.equals(parsed.get().snapshotId())) continue;
            var candidate = parsed.get();
            if (!assistantId.equals(candidate.assistantMessageId())) return ResponseEntity.notFound().build();
            if (owned != null && !owned.equals(candidate)) return ResponseEntity.notFound().build();
            owned = candidate;
            capturedAt = message.getCreatedAt();
        }
        if (owned == null) return ResponseEntity.notFound().build();
        var snapshot = traceSnapshotStore == null ? Optional.<TraceSnapshotStore.TraceSnapshot>empty()
                : traceSnapshotStore.get(snapshotId);
        if ("bundle".equals(format)) return sessionTraceBundle(owned, capturedAt, snapshot.orElse(null));
        boolean truncated = snapshot.map(TraceSnapshotStore.TraceSnapshot::htmlTruncated).orElse(false);
        String html = snapshot.map(TraceSnapshotStore.TraceSnapshot::html).orElse(null);
        String storage = "ring";
        if (truncated || html == null || html.isBlank()) {
            if (owned.diagnostics().isEmpty() || traceHtmlBuilder == null) {
                var unavailable = ResponseEntity.notFound();
                if (truncated) unavailable.header("X-Trace-Truncated", "true");
                return unavailable.build();
            }
            var fields = owned.projection();
            html = traceHtmlBuilder.buildSnapshotHtml(snapshotId, null, null, null, null,
                    fields.get("reason"), fields.get("method"), fields.get("pathHash"),
                    null, null, owned.diagnostics(), Map.of());
            storage = "durable_projection";
        }
        var response = ResponseEntity.ok().contentType(MediaType.TEXT_HTML)
                .header("Cache-Control", "no-store")
                .header("X-Trace-Storage", storage);
        if (truncated) response.header("X-Trace-Truncated", "true");
        return response.body(html);
    }

    private ResponseEntity<?> sessionTraceBundle(ChatTraceMetaMessageRestorer.SnapshotPointer pointer,
            LocalDateTime capturedAt, TraceSnapshotStore.TraceSnapshot snapshot) {
        return ChatTraceBundleResponseBuilder.build(pointer, capturedAt, snapshot, objectMapper, traceBundleEvents, () -> getClass().getPackage().getImplementationVersion(), ChatApiController::logSuppressed);
    }

    private static ResponseEntity<Map<String, Object>> restoreProbeReset(String error) {
        return ResponseEntity.ok(Map.of(
                "found", false,
                "action", "RESET_SESSION",
                "error", error));
    }

    // ===== helpers =====
    private static void tracePut(String key, Object value) {
        try {
            TraceStore.put(key, value);
        } catch (Exception ignore) {
            logSuppressed(key);
        }
    }

    private static void tracePutIfAbsent(String key, Object value) {
        try {
            TraceStore.putIfAbsent(key, value);
        } catch (Exception ignore) {
            logSuppressed(key);
        }
    }

    private static void traceClear(String stage) {
        try {
            TraceStore.clear();
        } catch (Throwable ignore) {
            logSuppressed(stage);
        }
    }

    private void promoteDebugEvents(String phase, java.util.Map<String, Object> traceMeta, String where) {
        try {
            if (debugEventTracePromotionService != null) {
                debugEventTracePromotionService.promoteChatTrace(phase, traceMeta, where);
            }
        } catch (Exception ignore) {
            logSuppressed("debugEvent.promote");
        }
    }

    private void promoteStageBoundaryDebugEvents(
            String phase, java.util.Map<String, Object> traceMeta, String where) {
        try {
            if (debugEventTracePromotionService != null) {
                debugEventTracePromotionService.promoteStageBoundaryBreadcrumbsOnly(phase, traceMeta, where);
            }
        } catch (Exception ignore) {
            logSuppressed("debugEvent.stageBoundary.promote");
        }
    }

    private static void logSuppressed(String stage) {
        log.debug("[ChatApi] suppressed stage={}", safeTraceStage(stage));
    }

    private static String errorSummary(Throwable error) {
        String message = SafeRedactor.safeMessage(error == null ? null : error.getMessage(), 512);
        return String.format("errorHash=%s errorLength=%d",
                SafeRedactor.hashValue(message),
                message == null ? 0 : message.length());
    }

    private String traceRequestedModel(String requestedId, String ownerHash) {
        if (requestedId == null || modelCatalog == null) return null;
        try {
            if (modelCatalog.isRegisteredOAuthModel(requestedId, ownerHash)) return requestedId;
            return modelCatalog.observedServerChoices().stream().anyMatch(choice -> requestedId.equals(choice.id()))
                    ? requestedId : null;
        } catch (RuntimeException unreadableCatalog) {
            return null;
        }
    }

    private static String safeTraceStage(String stage) {
        String label = SafeRedactor.traceLabel(stage);
        return (label == null || label.isBlank()) ? "unknown" : label;
    }

    // ===== DTO records =====
    public record MessageDto(Long turnId, String role, String content, LocalDateTime timestamp,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            ChatStreamEvent.ExecutionModeSnapshot executionMode,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            List<com.example.lms.dto.RagEvidenceMetadata> evidence,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_EMPTY)
            List<ChatStreamEvent.PlanStageSnapshot> planStages,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            Boolean legacyTrace,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            com.example.lms.dto.AnswerExecutionTrace executionTrace,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            Long traceTurnId) {
        public MessageDto(Long turnId, String role, String content, LocalDateTime timestamp,
                          ChatStreamEvent.ExecutionModeSnapshot executionMode,
                          List<com.example.lms.dto.RagEvidenceMetadata> evidence,
                          List<ChatStreamEvent.PlanStageSnapshot> planStages, Boolean legacyTrace,
                          com.example.lms.dto.AnswerExecutionTrace executionTrace) {
            this(turnId, role, content, timestamp, executionMode, evidence, planStages, legacyTrace, executionTrace, null);
        }
        public MessageDto(Long turnId, String role, String content, LocalDateTime timestamp,
                          ChatStreamEvent.ExecutionModeSnapshot executionMode,
                          List<com.example.lms.dto.RagEvidenceMetadata> evidence,
                          List<ChatStreamEvent.PlanStageSnapshot> planStages, Boolean legacyTrace) {
            this(turnId, role, content, timestamp, executionMode, evidence, planStages, legacyTrace, null);
        }
        public MessageDto(Long turnId, String role, String content, LocalDateTime timestamp) {
            this(turnId, role, content, timestamp, null, null);
        }
        public MessageDto(Long turnId, String role, String content, LocalDateTime timestamp,
                          ChatStreamEvent.ExecutionModeSnapshot executionMode) {
            this(turnId, role, content, timestamp, executionMode, null);
        }
        public MessageDto(Long turnId, String role, String content, LocalDateTime timestamp,
                          ChatStreamEvent.ExecutionModeSnapshot executionMode,
                          List<com.example.lms.dto.RagEvidenceMetadata> evidence) {
            this(turnId, role, content, timestamp, executionMode, evidence, null, null);
        }
        public MessageDto {
            boolean assistant = "assistant".equals(role) && turnId != null && turnId > 0L;
            if (!assistant || executionMode == null || executionMode.requested() == null) executionMode = null;
            evidence = assistant && evidence != null ? List.copyOf(evidence) : null;
            planStages = assistant && planStages != null ? List.copyOf(planStages) : null;
            legacyTrace = assistant && Boolean.TRUE.equals(legacyTrace) ? true : null;
            if (!assistant) executionTrace = null;
        }
    }

    static Optional<MessageDto> restoreTraceMetaMessage(Long turnId, String content, LocalDateTime timestamp,
            boolean exposeTrace) {
        return ChatTraceMetaMessageRestorer.restore(turnId, content, timestamp, exposeTrace);
    }

    // MERGE_HOOK:PROJ_AGENT::src111_MEMORY
    /**
     * 소유자 설정과 요청에서 지정한 값을 모아 현재 요청의 설정 스냅샷을 만든다.
     * 이미 스냅샷이 있거나 필요한 구성 요소가 없는 경우 그대로 진행한다.
     *
     */
    private void captureChatSettings(ChatRequestDto request, String ownerKey) {
        if (chatPreferenceService == null || chatDefaultsProperties == null || request.getChatSettingsSnapshot() != null) return;
        Map<String, Object> requestValues = new LinkedHashMap<>(ChatRequestSettingsMerger.requestValues(request));
        if (request.getUseVerification() != null) {
            requestValues.put("useVerification", request.getUseVerification());
        }
        if (G2BrowserPreviewScope.owns(ownerKey)) {
            request.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(Map.of(), Map.of(),
                    Map.copyOf(requestValues), chatDefaultsProperties.values(), null));
            return;
        }
        String cookieOwner = com.example.lms.web.OwnerKeyBootstrapFilter.usableOwnerKey(ownerKey);
        String ownerMemoryScope = cookieOwner == null ? null : AttachmentOwnerIdentity.forAnonymous(cookieOwner).hash();
        Map<String, Object> preferences = cookieOwner == null ? Map.of()
                : chatPreferenceService.read(ownerMemoryScope).overrides();
        var auth = org.springframework.security.core.context.SecurityContextHolder.getContext().getAuthentication();
        String actor = auth == null || !auth.isAuthenticated() ? null : auth.getName();
        var factory = modelCatalog == null || cookieOwner == null || request.getSessionId() != null
                ? chatDefaultsProperties.values()
                : modelCatalog.firstSessionDefaults(chatDefaultsProperties.values(), AttachmentOwnerIdentity.forActor(actor, cookieOwner).hash());
        request.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(preferences,
                settingsService.getChatAdminOverrides(), Map.copyOf(requestValues), factory,
                ownerMemoryScope));
    }

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.service.ChatModelCatalogService modelCatalog;

    private java.util.Map<String, Object> mergeSessionMetaIntoRequest(ChatSession session, ChatRequestDto uiReq) {
        return ChatSessionMetaMerger.merge(objectMapper, session, uiReq, log);
    }

    /**
     * 초기 예산 투영에서도 복원된 세션 설정이 참여하도록 sessionMeta를 요청에 선적용한다.
     * 실제 병합은 멱등이며, 세션 로드 실패 시 원시 요청+글로벌 설정 투영으로 fail-soft 한다.
     */
    private void applyStoredSessionMetaForProjection(ChatRequestDto request) {
        if (request == null || request.getSessionId() == null) {
            return;
        }
        try {
            ChatSession session = historyService.getSessionForRequest(request.getSessionId());
            if (session != null) {
                mergeSessionMetaIntoRequest(session, request);
            }
        } catch (RuntimeException suppressed) {
            logSuppressed("chat.sessionMeta.earlyProjection");
        }
    }
    // MERGE_HOOK END

    public record TurnTraceDto(Long turnId, String snapshotId, java.util.Map<String, String> fields) {
    }

    public record SessionDetail(Long id, String title, LocalDateTime createdAt, List<MessageDto> messages,
            String modelUsed, Map<String, Object> settings, List<TurnTraceDto> turnTraces,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
            Map<String, Object> latestRunState) {
        public SessionDetail(Long id, String title, LocalDateTime createdAt, List<MessageDto> messages,
                String modelUsed, Map<String, Object> settings, List<TurnTraceDto> turnTraces) {
            this(id, title, createdAt, messages, modelUsed, settings, turnTraces, null);
        }
    }

    public record SessionInfo(Long id, String title, String answerMode, Long lastTraceTurnId) {
    }

    // MERGE_HOOK:PROJ_AGENT::JAMMINI_PROJECTION_V1
    private String resolveClientIp(jakarta.servlet.http.HttpServletRequest request) {
        String xff = request.getHeader("X-Forwarded-For");
        if (xff != null && !xff.isBlank()) {
            return xff.split(",")[0].trim();
        }
        return request.getRemoteAddr();
    }

}
