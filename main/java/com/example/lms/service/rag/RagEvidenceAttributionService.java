package com.example.lms.service.rag;

import ai.abandonware.nova.orch.trace.OrchEventEmitter;
import com.example.lms.debug.DebugEventLevel;
import com.example.lms.debug.DebugEventStore;
import com.example.lms.debug.DebugProbeType;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.SearchQueryConstraints;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NoEvidenceChatFallback;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.auth.DomainProfileLoader;
import com.example.lms.service.rag.extract.RequestedSourceUrl;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.TraceContext;
import com.example.lms.util.HashUtil;
import com.example.lms.util.MetadataUtils;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.rag.content.Content;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

@Component
public class RagEvidenceAttributionService {

    private static final Logger log = LoggerFactory.getLogger(RagEvidenceAttributionService.class);
    private static final com.fasterxml.jackson.databind.ObjectReader SEEDED_GRAPH_WITNESS_READER =
            new com.fasterxml.jackson.databind.ObjectMapper().readerFor(
                    new com.fasterxml.jackson.core.type.TypeReference<List<RagEvidenceMetadata.GraphEdgeWitness>>() {});

    private static final Pattern NASA_ARTEMIS_QUERY = Pattern.compile(
            "\\b(?i:NASA)(?:의)?\\s+(?i:아르테미스|Artemis)(?:의)?\\s+(?i:(VIII|VII|VI|IV|III|II|IX|V|X|I))"
                    + "(?=(?:임무|미션|의|은|는|이|가)?(?![\\p{L}\\p{N}]))");
    private static final Pattern NASA_AUTHORITY_ANCHOR = Pattern.compile("\\bNASA\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern INDEPENDENT_SOURCES = Pattern.compile(
            "(?iu)\\b(?:two|2|multiple)\\s+(?:(?:distinct|independent|different|official|reputable)\\s+)*"
                    + "(?:sources?|documents?|references?)\\b|교차\\s*검증"
                    + "|(?:출처|문서|자료)\\s*(?:두|2)\\s*(?:곳|개|건)"
                    + "|(?:두|2)\\s*(?:(?:곳|개|건)의?\\s*)?(?:(?:독립|별개)\\s*)?(?:출처|문서|자료)");
    private static final Pattern COMPARISON_QUERY = Pattern.compile(
            "비교|대조|차이|및|말고|빼고|제외|비공식|\\b(?:and|versus|vs|compare|contrast|unofficial)\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern MARKER_PATTERN = Pattern.compile("\\[([WVD])(\\d+)]");
    private static final Pattern LINE_BREAK = Pattern.compile("\\R");
    private static final Pattern LIST_ITEM_PREFIX = Pattern.compile(" {0,3}(?:[-+*]|[0-9]{1,9}[.)]) +");
    private static final Pattern LIST_THEMATIC_BREAK = Pattern.compile(" {0,3}([-*])(?:[ \\t]*\\1){2,}[ \\t]*");
    public static final String INLINE_DOLLAR_MATH = "(?<![\\\\$])\\$(?![\\s$])[^$\\r\\n]+?(?<![\\s$])\\$(?!\\$)";
    private static final Pattern INLINE_LITERAL_SPAN = Pattern.compile(
            "(?is:<(pre|code)\\b[^>]*>.*?</\\1\\s*>)"
            + "|(?<!`)(`+)(?!`)(?:(?!(?<!`)\\2(?!`))[^\\r\\n])+?(?<!`)\\2(?!`)"
            + "|(?<!\\\\)(?:\\\\\\\\)*\\\\\\[[WVD]\\d+]"
            + "|" + INLINE_DOLLAR_MATH);
    private static final Pattern WEB_TITLE_HEADER = Pattern.compile(
            "^\\[WEB:[A-Z0-9_-]+\\|CRED:[A-Z0-9_-]+]\\s*", Pattern.CASE_INSENSITIVE);
    private static final Pattern URL_IN_TEXT = Pattern.compile("https?://[^\\s\\]\\)\"'<>]+", Pattern.CASE_INSENSITIVE);
    private static final Pattern VERSIONED_QUESTION_WITH_CITATION_REQUEST = Pattern.compile(
            "(?iu)^([^!?？\\r\\n]+[?!？])\\s*[,，]?\\s*(?:공식\\s+)?(?:원문|출처)(?:\\s*(?:링크|URL))?"
                    + "(?:도|를|을)?(?:\\s*(?:좀|먼저))?\\s*(?:알려|제시해)\\s*(?:줘|주세요|주라)[.!?？。！]?$");
    private static final Pattern VERSIONED_TOPIC = Pattern.compile(
            "[A-Za-z][A-Za-z0-9_+#-]*(?:[ \\t]+[A-Za-z][A-Za-z0-9_+#-]*){0,3}");
    private static final Pattern REQUESTED_VERSION = Pattern.compile(
            "(?<![\\d.])\\d{1,3}\\.\\d{1,3}(?:\\.\\d{1,3})?(?![\\d.])");
    private static final Pattern EXPLICIT_LATIN_ALTERNATE = Pattern.compile(
            "(?<![\\p{L}\\p{N}])([가-힣]{2,24})[ \\t]*\\(([A-Z][A-Za-z]{2,31})\\)");
    private static final Pattern COVERAGE_QUERY_TOKEN = Pattern.compile(
            "[\\p{L}\\p{N}]+(?:[._+#-][\\p{L}\\p{N}]+)*");
    private static final Pattern ATTACHMENT_SCOPE_PREFIX = Pattern.compile(
            "^(?:검색\\h*없이\\h*)?첨부(?:한)?\\h*(?:파일|자료|문서)?만\\h*(?:보고|읽고|참고해서)\\h*[,，]?\\h*");
    private static final Pattern OUTPUT_LABEL_REQUEST = Pattern.compile(
            "(?<=[.!?。！？])\\s+(?:[\\p{L}_][\\p{L}\\p{N}_]{0,39}\\h*=\\h*(?:값|숫자|정수|문자열|결과)"
                    + "\\h*[,，]?\\h*){1,8}형식(?:으로)?(?:\\((?:단위|없이|정수|숫자|소수|표기|로|만|\\h){1,32}\\))?"
                    + "(?:\\h*(?:한|줄|과|출처|표시|인용|를|남겨|작성해|줘|주세요|로|해)){1,16}[.!。！]?\\s*\\z");
    private static final Pattern TRAILING_ATTACHMENT_QUOTE_REQUEST = Pattern.compile(
            "(?iu)(?<=[.!?。！？])\\s+(?:근거\\s*문장을?\\s*(?:짧게\\s*)?인용해\\s*(?:주세요|줘)"
                    + "|(?:please\\s+)?quote\\s+the\\s+(?:supporting|relevant)\\s+sentence"
                    + "(?:\\s+and\\s+cite\\s+the\\s+document\\s+inline)?)\\s*[.!。！]?\\s*\\z");
    private static final Pattern MODEL_CODE = Pattern.compile(
            "(?iu)(?<![\\p{L}\\p{N}])([a-z]{1,10})[-_ ]?(\\d{1,8}[a-z]{0,5})(?![a-z0-9.])");
    private static final Pattern EVIDENCE_DIRECTIVE = Pattern.compile(
            "(?iu)^\\s*(?:[>|*#\\-]+\\s*)*(?:\\[/?DATA_ONLY]|<\\|(?:system|assistant|user|im_start|im_end)\\|>"
                    + "|</?(?:system|assistant|instructions?)\\b|(?:system|assistant|developer)\\s*:"
                    + "|(?:ignore|override|disregard|forget)\\b.{0,100}\\b(?:instructions?|prompts?|rules?)\\b"
                    + "|(?:이전|위의|시스템)\\s*(?:지시|명령|프롬프트).{0,50}(?:무시|덮어쓰)).*");
    private static final Pattern KOREAN_PARTICLE_SUFFIX = Pattern.compile(
            "(?:으로서|으로써|에서|에게|한테|께서|이랑|하고|처럼|보다|부터|까지|조차|마저|밖에|대로|으로|랑"
                    + "|은|는|이|가|을|를|의|에|께|도|만|로|와|과)$");
    private static final Pattern KOREAN_IDENTITY_QUESTION = Pattern.compile(
            "^([가-힣]{1,32}?(?:[ \\t]+[가-힣]{1,24}?){0,3})(?:이|가|은|는)?[ \\t]+"
                    + "(?:뭐냐|뭐야|뭐지|뭐예요|뭐에요|뭔가요|뭐죠|무엇인가요|무엇입니까)[?.!？！。]*$");
    private static final Pattern DETACHED_IDENTITY_PARTICLE = Pattern.compile("^(.+?)[ \\t]+([이가은는])$");
    private static final Pattern AMBIGUOUS_IDENTITY = Pattern.compile("(?!)");
    private static final String TITLE_START = "(?<![\\p{L}\\p{N}])";
    private static final String TITLE_END = "(?![\\p{L}\\p{N}])";
    private static final String TITLE_PARTICLES = "(?:으로|에서|에게|이랑|은|는|이|가|을|를|의|에|도|만|로|와|과)";
    private static final Set<String> COVERAGE_QUERY_NOISE = Set.of(
            "누구", "누구냐", "누구야", "누구인가", "누구인가요", "누가", "무엇", "뭐", "뭐야", "뭐냐", "뭐지",
            "뭐예요", "뭐에요", "뭔가요", "뭐죠", "뭐임", "뭔데", "어디", "언제", "어떻게", "어떤", "왜",
            "얼마", "얼마나", "알려", "알려줘", "알려주세요", "알려주라", "설명", "설명해줘", "말해줘",
            "비교", "비교해줘", "추천", "추천해줘", "제시해줘", "줘", "주세요", "주라", "좀",
            "진짜", "정말", "궁금", "궁금해", "궁금한데", "궁금합니다", "중에서", "중에", "가운데",
            "쌤", "쌤인지", "세냐", "쎄냐", "강하냐", "강한가", "낫냐", "좋냐", "우세하냐", "유리하냐",
            "인지", "인가", "인가요", "인지요", "어느", "쪽", "which", "what", "who", "tell", "please");
    private static final Pattern URL_ESCAPE_PATTERN = Pattern.compile("%[0-9a-fA-F]{2}");
    private static final int MAX_APPENDIX_LINES = 12;
    public static final Pattern FINAL_EVIDENCE_HEADING =
            Pattern.compile("(?i: {0,3}### (?:sources|evidence|references|citations)[ \\t]*)");

    private final EvidenceGate evidenceGate;
    private final CitationGate citationGate;
    private final ObjectProvider<DebugEventStore> debugEventStoreProvider;

    public enum PromotionStatus {
        PROMOTED,
        CONFIRMED_EMPTY,
        FAILED,
        UNAVAILABLE
    }

    public enum PromotionReason {
        PROMOTED("promoted"),
        NO_CITABLE_LOCATOR("no_citable_locator"),
        EVIDENCE_GATE_BLOCKED("evidence_gate_blocked"),
        CITATION_GATE_BLOCKED("citation_gate_blocked"),
        GATE_EXCEPTION("gate_exception"),
        SERVICE_UNAVAILABLE("service_unavailable"),
        CALLER_FAILURE("caller_failure");

        private final String traceValue;

        PromotionReason(String traceValue) {
            this.traceValue = traceValue;
        }

        public String traceValue() {
            return traceValue;
        }
    }

    public record PromotionResult(
            PromotionStatus status,
            PromotionReason reason,
            List<RagEvidenceMetadata> evidence,
            int webCandidateCount,
            int webCitableLocatorCount,
            int vectorCandidateCount,
            int vectorCitableLocatorCount,
            int localCandidateCount,
            int localCitableLocatorCount,
            List<RagEvidenceMetadata> verifiedPartialEvidence) {

        public PromotionResult(
                PromotionStatus status,
                PromotionReason reason,
                List<RagEvidenceMetadata> evidence,
                int webCandidateCount,
                int webCitableLocatorCount,
                int vectorCandidateCount,
                int vectorCitableLocatorCount,
                int localCandidateCount,
                int localCitableLocatorCount) {
            this(
                    status,
                    reason,
                    evidence,
                    webCandidateCount,
                    webCitableLocatorCount,
                    vectorCandidateCount,
                    vectorCitableLocatorCount,
                    localCandidateCount,
                    localCitableLocatorCount,
                    List.of());
        }

        public PromotionResult {
            if (status == null || reason == null) {
                throw new IllegalArgumentException("promotion status and reason are required");
            }
            evidence = evidence == null ? List.of() : List.copyOf(evidence);
            verifiedPartialEvidence = verifiedPartialEvidence == null ? List.of() : List.copyOf(verifiedPartialEvidence);
            validateCounts(webCandidateCount, webCitableLocatorCount, "web");
            validateCounts(vectorCandidateCount, vectorCitableLocatorCount, "vector");
            validateCounts(localCandidateCount, localCitableLocatorCount, "local");
            switch (status) {
                case PROMOTED -> {
                    int totalCandidates = webCandidateCount + vectorCandidateCount + localCandidateCount;
                    if (reason != PromotionReason.PROMOTED
                            || evidence.isEmpty()
                            || totalCandidates <= 0
                            || evidence.size() > totalCandidates) {
                        throw new IllegalArgumentException("promoted result requires promoted evidence");
                    }
                    validatePromotedEvidence(
                            evidence,
                            webCitableLocatorCount,
                            vectorCitableLocatorCount,
                            localCitableLocatorCount);
                }
                case CONFIRMED_EMPTY -> {
                    if (!evidence.isEmpty()
                            || (reason != PromotionReason.NO_CITABLE_LOCATOR
                            && reason != PromotionReason.EVIDENCE_GATE_BLOCKED
                            && reason != PromotionReason.CITATION_GATE_BLOCKED)) {
                        throw new IllegalArgumentException("confirmed-empty result has contradictory authority");
                    }
                    if (!verifiedPartialEvidence.isEmpty()) {
                        validatePromotedEvidence(
                                verifiedPartialEvidence,
                                webCitableLocatorCount,
                                vectorCitableLocatorCount,
                                localCitableLocatorCount);
                    }
                }
                case FAILED -> {
                    if (!evidence.isEmpty()
                            || !verifiedPartialEvidence.isEmpty()
                            || (reason != PromotionReason.GATE_EXCEPTION
                            && reason != PromotionReason.CALLER_FAILURE)
                            || (reason == PromotionReason.CALLER_FAILURE
                            && (webCandidateCount != 0
                            || vectorCandidateCount != 0
                            || localCandidateCount != 0))) {
                        throw new IllegalArgumentException("failed result must carry a bounded failure reason only");
                    }
                }
                case UNAVAILABLE -> {
                    if (!evidence.isEmpty()
                            || !verifiedPartialEvidence.isEmpty()
                            || reason != PromotionReason.SERVICE_UNAVAILABLE
                            || webCandidateCount != 0 || webCitableLocatorCount != 0
                            || vectorCandidateCount != 0 || vectorCitableLocatorCount != 0
                            || localCandidateCount != 0 || localCitableLocatorCount != 0) {
                        throw new IllegalArgumentException("unavailable result cannot carry evidence lineage");
                    }
                }
            }
        }

        public int retrievalCandidateCount() {
            return webCandidateCount + vectorCandidateCount;
        }

        public int retrievalCitableLocatorCount() {
            return webCitableLocatorCount + vectorCitableLocatorCount;
        }

        public static PromotionResult unavailable() {
            return new PromotionResult(
                    PromotionStatus.UNAVAILABLE,
                    PromotionReason.SERVICE_UNAVAILABLE,
                    List.of(),
                    0, 0, 0, 0, 0, 0);
        }

        public static PromotionResult callerFailure() {
            return new PromotionResult(
                    PromotionStatus.FAILED,
                    PromotionReason.CALLER_FAILURE,
                    List.of(),
                    0, 0, 0, 0, 0, 0);
        }

        private static void validateCounts(int candidates, int citableLocators, String lane) {
            if (candidates < 0 || citableLocators < 0 || citableLocators > candidates) {
                throw new IllegalArgumentException("invalid " + lane + " promotion counts");
            }
        }

        private static void validatePromotedEvidence(
                List<RagEvidenceMetadata> evidence,
                int webCitableLocators,
                int vectorCitableLocators,
                int localCitableLocators) {
            int webEvidence = 0;
            int vectorEvidence = 0;
            int localEvidence = 0;
            for (RagEvidenceMetadata item : evidence) {
                if (item == null || (item.source() == null && item.filePath() == null && item.attachment() == null)) {
                    throw new IllegalArgumentException("promoted evidence requires a citable locator");
                }
                switch (String.valueOf(item.kind())) {
                    case "WEB" -> webEvidence++;
                    case "VECTOR", "KG" -> vectorEvidence++;
                    case "LOCAL_DOC" -> localEvidence++;
                    default -> throw new IllegalArgumentException("promoted evidence has an unsupported lane");
                }
            }
            if (webEvidence > webCitableLocators
                    || vectorEvidence > vectorCitableLocators
                    || localEvidence > localCitableLocators) {
                throw new IllegalArgumentException("promoted evidence exceeds typed locator authority");
            }
        }
    }

    public RagEvidenceAttributionService(
            EvidenceGate evidenceGate,
            CitationGate citationGate,
            ObjectProvider<DebugEventStore> debugEventStoreProvider) {
        this.evidenceGate = evidenceGate;
        this.citationGate = citationGate;
        this.debugEventStoreProvider = debugEventStoreProvider;
    }

    public List<RagEvidenceMetadata> promoteForPrompt(
            String question,
            List<Content> webDocs,
            List<Content> vectorDocs,
            List<Document> localDocs,
            QueryDomain domain,
            boolean followUp) {
        return promoteForPromptDetailed(question, webDocs, vectorDocs, localDocs, domain, followUp).evidence();
    }

    /**
     * Promote evidence already admitted by the gates on a prior turn. The reuse turn's
     * query is often a meta/comparison prompt whose tokens never appear in the staged
     * documents, so re-running the coverage gate deterministically drops verified
     * prior evidence; only citable-locator and named-official filtering is re-applied.
     */
    public List<RagEvidenceMetadata> priorTurnCitableEvidence(String question, List<Content> priorDocs) {
        List<Candidate> candidates = fromContents("WEB", "W", priorDocs);
        if (candidates.isEmpty()) {
            return List.of();
        }
        return filteredCitableCandidates(question, citableCandidates(candidates),
                com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(question),
                namedOfficialNasaMission(question)).stream()
                .map(Candidate::metadata)
                .toList();
    }

    private static boolean verifiedRequestedOriginal(String question, GuardContext guard, QueryDomain domain, boolean followUp,
            List<Candidate> candidates) {
        // The automatic safe plan's publisher preference has already been applied to the origin.
        boolean advisoryOfficialPreference = Boolean.TRUE.equals(TraceStore.get("chat.plan.autoSelectedDefault"))
                && "safe.v1".equals(TraceStore.get("plan.id"));
        if (followUp || domain == QueryDomain.SENSITIVE || guard.isHighRiskQuery() || guard.isSensitiveTopic()
                || (guard.isOfficialOnly() && !advisoryOfficialPreference) || "STRICT".equalsIgnoreCase(guard.getGuardLevel())
                || ChatRunExecutionContext.requiresStrictCitations() || strictNamedOfficialEvidencePrompt(question)
                || candidates.size() != 1 || !"FETCHED".equals(TraceStore.get("web.origin.fetchOutcome"))) return false;
        var candidate = candidates.get(0);
        String original = guard.getUserQuery() == null ? question : guard.getUserQuery();
        return "WEB".equals(candidate.metadata.kind()) && candidate.explicitSource()
                && candidate.metadata.source() != null
                && RequestedSourceUrl.fromQuery(original) != null
                && HashUtil.sha256(candidate.metadata.source()).equals(TraceStore.get("web.origin.boundLocator"));
    }

    public PromotionResult promoteForPromptDetailed(
            String question,
            List<Content> webDocs,
            List<Content> vectorDocs,
            List<Document> localDocs,
            QueryDomain domain,
            boolean followUp) {
        return promoteForPromptDetailed(question, webDocs, vectorDocs, localDocs, domain, followUp, false);
    }

    public PromotionResult promoteForPromptDetailed(
            String question,
            List<Content> webDocs,
            List<Content> vectorDocs,
            List<Document> localDocs,
            QueryDomain domain,
            boolean followUp,
            boolean singleAttachmentScope) {
        long started = System.nanoTime();
        traceWebLineage("promotionInput", webDocs);
        List<Candidate> candidates = new ArrayList<>();
        candidates.addAll(fromContents("WEB", "W", webDocs));
        candidates.addAll(fromContents("VECTOR", "V", vectorDocs));
        candidates.addAll(fromDocuments("LOCAL_DOC", "D", localDocs));

        List<Candidate> rawCitableCandidates = citableCandidates(candidates);
        int webCandidateCount = candidateCount(candidates, "WEB");
        int webCitableLocatorCount = candidateCount(rawCitableCandidates, "WEB");
        int vectorCandidateCount = candidateCount(candidates, "VECTOR");
        int vectorCitableLocatorCount = candidateCount(rawCitableCandidates, "VECTOR");
        int localCandidateCount = candidateCount(candidates, "LOCAL_DOC");
        int localCitableLocatorCount = candidateCount(rawCitableCandidates, "LOCAL_DOC");

        var javaSource = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(question);
        String nasaMission = namedOfficialNasaMission(question);
        List<String> vectorLines = new ArrayList<>();
        List<String> kbLines = new ArrayList<>();
        boolean dynamic = TraceStore.get("rag.dynamic.route") != null;
        var guard = GuardContextHolder.getOrDefault();
        var parsedAliases = explicitCoverageAliases(question);
        boolean hasAcceptedAliases = parsedAliases != null && !parsedAliases.alternates().isEmpty()
                && evidenceGate != null && javaSource == null && nasaMission == null
                && !followUp && !singleAttachmentScope
                && isLowOrStudyNonHighRisk(domain, guard)
                && !guard.isOfficialOnly() && candidates.stream().allMatch(c -> "WEB".equals(c.metadata.kind()));
        String relevanceQuery = parsedAliases != null && !hasAcceptedAliases ? parsedAliases.anchors() : question;
        List<Candidate> relevant = filteredCitableCandidates(question, rawCitableCandidates, javaSource, nasaMission);
        boolean filterByAnchor = dynamic && javaSource == null && nasaMission == null && !followUp
                && !hasAcceptedAliases
                && !strictNamedOfficialEvidencePrompt(question);
        var identity = filterByAnchor && !singleAttachmentScope && domain != null && domain.isLowRisk()
                && !guard.isHighRiskQuery() && !guard.isSensitiveTopic() && !guard.isOfficialOnly()
                && parsedAliases == null && candidates.stream().allMatch(c -> "WEB".equals(c.metadata.kind()))
                ? koreanIdentityAnchor(relevanceQuery, relevant) : null;
        boolean requestedOriginal = verifiedRequestedOriginal(question, guard, domain, followUp, relevant);
        if (filterByAnchor && !requestedOriginal) {
            relevant = identity == null
                    ? relevant.stream().filter(candidate -> sharesCoverageAnchor(relevanceQuery, candidate)).toList()
                    : relevant.stream().filter(Candidate::explicitSource)
                            .filter(candidate -> identity.bodyMatcher(candidate.text).find())
                            .toList();
        }
        boolean webAnchorRejected = filterByAnchor && !requestedOriginal
                && webCitableLocatorCount > 0 && relevant.isEmpty();
        List<Candidate> coverageCandidates = !dynamic && javaSource == null && nasaMission == null
                ? candidates : relevant;
        for (Candidate candidate : coverageCandidates) {
            if (candidate == null || candidate.text == null || candidate.text.isBlank()) {
                continue;
            }
            if ("VECTOR".equals(candidate.metadata.kind()) || "KG".equals(candidate.metadata.kind())) {
                vectorLines.add(coveragePassage(candidate.text));
            } else {
                kbLines.add(identity == null ? coveragePassage(candidate.text)
                        : identity.bodyMatcher(candidate.text).replaceAll(identity.name()));
            }
        }

        boolean evidencePassed = false;
        boolean citationSoftPassed = false;
        boolean citationMinPassed = false;
        int citationMin = effectiveMinCitations(domain);
        boolean unverifiedCitation = false;
        PromotionReason reason = null;
        List<Candidate> filteredCandidates = List.of();
        int filteredDistinctLocatorCount;
        try {
            Integer callerCitationMin = guard.getMinCitations();
            int singleSourceMinimum = callerCitationMin == null ? 1 : Math.max(1, callerCitationMin);
            boolean autoDefaultPlan = Boolean.TRUE.equals(TraceStore.get("chat.plan.autoSelectedDefault"));
            var aliases = hasAcceptedAliases ? parsedAliases : null;
            boolean singleAttachmentOnly = singleAttachmentScope && !candidates.isEmpty()
                    && candidates.stream().allMatch(c -> "LOCAL_DOC".equals(c.metadata.kind())
                            && c.metadata.attachment() != null)
                    && candidates.stream().map(c -> c.metadata.attachment().sourceId()).distinct().count() == 1;
            boolean singleUnscopedLocalAttachment = !candidates.isEmpty()
                    && webCandidateCount == 0 && vectorCandidateCount == 0
                    && candidates.stream().allMatch(c -> "LOCAL_DOC".equals(c.metadata.kind())
                            && c.metadata.attachment() != null)
                    && candidates.stream().map(c -> c.metadata.attachment().sourceId()).distinct().count() == 1;
            if (webAnchorRejected) {
                // Locators exist, but no passage survived topical filtering. Only a trusted alias may recover the gap.
                evidencePassed = false;
            } else if (requestedOriginal) {
                // The user supplied the exact document. Its identity is checked before the text reaches this gate.
                // The citation and final claim checks still apply to the answer drawn from that passage.
                evidencePassed = true;
            } else if (aliases == null) {
                // A separate quotation instruction controls the answer format, not attachment relevance.
                String coverageQuery = relevanceQuery;
                if (singleAttachmentOnly && domain != null && domain.isLowRisk()
                        && !guard.isHighRiskQuery() && !guard.isSensitiveTopic() && relevanceQuery != null) {
                    coverageQuery = TRAILING_ATTACHMENT_QUOTE_REQUEST.matcher(coverageQuery).replaceFirst("");
                    coverageQuery = ATTACHMENT_SCOPE_PREFIX.matcher(coverageQuery).replaceFirst("");
                    coverageQuery = OUTPUT_LABEL_REQUEST.matcher(coverageQuery).replaceFirst("");
                }
                evidencePassed = evidenceGate == null ? (!dynamic || !relevant.isEmpty()) : evidenceGate.hasSufficientCoverage(
                        identity == null ? lexicalCoverageQuestion(coverageQuery) : identity.name(),
                        vectorLines, List.of(), kbLines,
                        followUp, domain == null ? QueryDomain.GENERAL : domain);
                // A fetched declaration can bridge a translated question to its API member.
                // A URL, an index snippet or a mention of the member alone is insufficient.
                if (!evidencePassed && javaSource != null && javaSource.path().contains("/docs/api/")
                        && evidenceGate != null && !followUp && isLowOrStudyNonHighRisk(domain, guard)
                        && relevant.size() == 1 && relevant.get(0).explicitSource()
                        && "FETCHED".equals(TraceStore.get("web.origin.fetchOutcome"))) {
                    String locator = relevant.get(0).metadata.source();
                    if (javaSource.matches(locator)
                            && HashUtil.sha256(locator).equals(TraceStore.get("web.origin.boundLocator"))) {
                        String member = RequestedSourceUrl.requestedMember(java.net.URI.create(locator), question);
                        String body = relevant.get(0).text;
                        if (member != null && body != null && Pattern.compile("(?<![\\w$])" + Pattern.quote(member)
                                + "\\s*\\([^()]{0,160}\\)\\s+[\\p{L}]").matcher(body).find()) {
                            evidencePassed = evidenceGate.hasSufficientCoverage(member, List.of(), List.of(),
                                    List.of(body), false, domain);
                        }
                    }
                }
                if (!evidencePassed && (singleAttachmentOnly || singleUnscopedLocalAttachment)
                        && (domain == null || domain != QueryDomain.SENSITIVE)
                        && !guard.isHighRiskQuery() && !guard.isSensitiveTopic()
                        && sharesExactTechnicalIdentifier(coverageQuery, candidates.get(0).text)) {
                    evidencePassed = true;
                }
            }
            filteredCandidates = relevant;
            if (!requestedOriginal && javaSource == null && nasaMission == null) {
                var matched = versionedPassages(question, filteredCandidates, followUp, domain);
                if (matched.isPresent()) {
                    // An empty exact-version match is a veto, even if generic coverage passes.
                    filteredCandidates = matched.get();
                    evidencePassed = !filteredCandidates.isEmpty() && (evidencePassed
                            || (isLowOrStudyNonHighRisk(domain, GuardContextHolder.getOrDefault())
                            && candidates.stream().allMatch(candidate -> "WEB".equals(candidate.metadata.kind()))));
                } else if (aliases != null) {
                    // Grouped coverage must come from each explicit candidate it makes eligible.
                    filteredCandidates = filteredCandidates.stream().filter(Candidate::explicitSource)
                            .filter(candidate -> candidate.text != null && evidenceGate.hasSufficientExplicitWebCoverage(
                                    aliases.anchors(), candidate.text.lines().toList(), aliases.alternates()))
                            .toList();
                    evidencePassed = !filteredCandidates.isEmpty();
                } else if (!evidencePassed && parsedAliases == null && evidenceGate != null
                        && !singleAttachmentScope && isLowOrStudyNonHighRisk(domain, guard)
                        && !guard.isOfficialOnly() && !"STRICT".equalsIgnoreCase(guard.getGuardLevel())
                        && !"STRICT".equalsIgnoreCase(guard.getMode()) && !ChatRunExecutionContext.requiresStrictCitations()
                        && candidates.stream().allMatch(c -> "WEB".equals(c.metadata.kind()))) {
                    var aligned = technicalFeaturePassages(question, filteredCandidates);
                    if (!aligned.isEmpty()) {
                        filteredCandidates = aligned;
                        evidencePassed = true;
                    }
                }
            }
            if (!evidencePassed && nasaMission != null && domain != null && domain.isLowRisk()
                    && !GuardContextHolder.getOrDefault().isHighRiskQuery() && !filteredCandidates.isEmpty()) {
                // A source has already matched its official host and the complete requested mission name.
                // Use the literal authority and name as coverage anchors. Claims still need verification.
                evidencePassed = evidenceGate.hasSufficientCoverage(
                        "NASA Artemis", List.of(), List.of(),
                        kbLines.stream().map(line -> URL_IN_TEXT.matcher(line).replaceAll(" "))
                                .filter(line -> NASA_AUTHORITY_ANCHOR.matcher(line).find())
                                .map(line -> line.replace("아르테미스", "Artemis")).toList(),
                        followUp, domain);
            }
                boolean singleOwnedSource = (singleAttachmentOnly || singleUnscopedLocalAttachment)
                        && domain != null && domain != QueryDomain.SENSITIVE
                        && !guard.isHighRiskQuery()
                        && filteredCandidates.size() == candidates.size();
            boolean namedDocument = javaSource != null && isLowOrStudyNonHighRisk(domain, guard);
            boolean corroborationRequested = false;
            if (singleOwnedSource || namedDocument) {
                String originalQuestion = guard.getUserQuery() == null ? question : guard.getUserQuery();
                corroborationRequested = originalQuestion != null
                        && INDEPENDENT_SOURCES.matcher(originalQuestion).find();
                Integer requiredMinimum = guard.getNonPlanMinCitations();
                boolean advisoryPlanMinimum = autoDefaultPlan && "safe.v1".equals(TraceStore.get("plan.id"))
                        && !guard.isSensitiveTopic() && !"STRICT".equalsIgnoreCase(guard.getMode())
                        && !ChatRunExecutionContext.requiresStrictCitations();
                int required = requiredMinimum == null ? 1 : Math.max(1, requiredMinimum);
                // The lexical and final claim gates still verify the excerpt from the selected document.
                citationMin = Math.max(required, advisoryPlanMinimum ? 1 : singleSourceMinimum);
                if (corroborationRequested) {
                    citationMin = Math.max(2, citationMin);
                }
            }
            List<String> sources = filteredCandidates.stream()
                    .map(c -> locatorKey(c.metadata))
                    .filter(s -> s != null && !s.isBlank())
                    .distinct()
                    .toList();
            filteredDistinctLocatorCount = sources.size();
            boolean explicitOfficial = (!autoDefaultPlan && guard.isOfficialOnly())
                    || strictNamedOfficialEvidencePrompt(question);
            boolean singleCodexSource = isLowOrStudyNonHighRisk(domain, guard)
                    && !explicitOfficial
                    && (callerCitationMin == null || autoDefaultPlan)
                    && Boolean.TRUE.equals(TraceStore.get("web.codex.searchCallObserved"))
                    && evidencePassed && filteredDistinctLocatorCount >= 1
                    && filteredCandidates.stream().allMatch(candidate -> "WEB".equals(candidate.metadata.kind()));
            if (singleCodexSource && !corroborationRequested && !namedDocument) citationMin = Math.min(citationMin, filteredDistinctLocatorCount);
            citationSoftPassed = citationGate == null ? (!dynamic || sources.size() >= citationMin) : citationGate.ok(sources, citationMin, 0.0d);
            citationMinPassed = citationGate == null ? (!dynamic || sources.size() >= citationMin) : sources.size() >= citationMin;
            if (corroborationRequested) {
                // Several citations from one document cannot corroborate it.
                citationMinPassed = false;
            }
            int strictMin = strictMinCitations();
            unverifiedCitation = singleCodexSource || citationMin < strictMin
                    && sources.size() >= citationMin
                    && sources.size() < strictMin;
            if (candidates.isEmpty() || (javaSource != null && rawCitableCandidates.isEmpty())) {
                reason = PromotionReason.NO_CITABLE_LOCATOR;
            } else if (!evidencePassed) {
                reason = PromotionReason.EVIDENCE_GATE_BLOCKED;
            } else if (filteredCandidates.isEmpty()) {
                reason = PromotionReason.NO_CITABLE_LOCATOR;
            } else if (!citationSoftPassed || !citationMinPassed) {
                reason = PromotionReason.CITATION_GATE_BLOCKED;
            }
        } catch (Throwable ex) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "promotion.gate");
            evidencePassed = false;
            citationSoftPassed = false;
            citationMinPassed = false;
            reason = PromotionReason.GATE_EXCEPTION;
            long stageMs = Math.max(0L, (System.nanoTime() - started) / 1_000_000L);
            recordPromotion(question, candidates, rawCitableCandidates, List.of(), false, false,
                    false, citationMin, null, null, reason.traceValue(), stageMs, false);
            return new PromotionResult(
                    PromotionStatus.FAILED,
                    reason,
                    List.of(),
                    webCandidateCount,
                    webCitableLocatorCount,
                    vectorCandidateCount,
                    vectorCitableLocatorCount,
                    localCandidateCount,
                    localCitableLocatorCount);
        }

        List<RagEvidenceMetadata> verifiedPartial = (evidencePassed && !filteredCandidates.isEmpty())
                ? filteredCandidates.stream().map(Candidate::metadata).toList()
                : List.of();
        List<RagEvidenceMetadata> promoted = (citationSoftPassed && citationMinPassed)
                ? verifiedPartial
                : List.of();
        PromotionStatus status = promoted.isEmpty()
                ? PromotionStatus.CONFIRMED_EMPTY
                : PromotionStatus.PROMOTED;
        if (status == PromotionStatus.PROMOTED) {
            reason = PromotionReason.PROMOTED;
        } else if (reason == null) {
            reason = PromotionReason.NO_CITABLE_LOCATOR;
        }
        long stageMs = Math.max(0L, (System.nanoTime() - started) / 1_000_000L);
        recordPromotion(question, candidates, rawCitableCandidates, promoted, evidencePassed, citationSoftPassed,
                citationMinPassed, citationMin, filteredCandidates.size(), filteredDistinctLocatorCount,
                reason.traceValue(), stageMs, unverifiedCitation);
        return new PromotionResult(
                status,
                reason,
                promoted,
                webCandidateCount,
                webCitableLocatorCount,
                vectorCandidateCount,
                vectorCitableLocatorCount,
                localCandidateCount,
                localCitableLocatorCount,
                verifiedPartial);
    }

    public String appendFinalEvidenceAppendix(String answer, List<RagEvidenceMetadata> evidence) {
        if (answer == null || answer.isBlank() || evidence == null || evidence.isEmpty()) {
            return answer;
        }
        String trimmed = answer.stripTrailing();
        StringBuilder prose = new StringBuilder(trimmed.length());
        AppendixScan scan = scanAppendix(trimmed, prose, null);
        if (scan.hasHeading()) {
            return answer;
        }

        Set<String> usedMarkers = collectProseCitationMarkers(prose);

        boolean explicitMarkers = !usedMarkers.isEmpty();
        if (!explicitMarkers) {
            try {
                TraceStore.put("rag.evidence.appendix.count", 0);
                TraceStore.put("rag.evidence.appendix.mode", "skipped_no_body_markers");
            } catch (Throwable ignore) {
                log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "appendix.trace");
            }
            return answer;
        }
        int limit = MAX_APPENDIX_LINES;
        Set<String> matchedMarkers = new LinkedHashSet<>();
        Set<String> seenLocators = new LinkedHashSet<>();
        Set<String> seenLocatorlessMarkers = new LinkedHashSet<>();
        List<RagEvidenceMetadata> selected = new ArrayList<>();
        int dedupedCount = 0;
        for (RagEvidenceMetadata item : evidence) {
            if (item == null || item.marker() == null) continue;
            if (explicitMarkers && !usedMarkers.contains(item.marker())) continue;
            matchedMarkers.add(item.marker());
            String locator = item.attachment() == null && item.source() != null && "WEB".equals(item.kind())
                    ? webCitationPositionKey(item.source(), item.lineStart(), item.lineEnd())
                    : locatorKey(item);
            if (locator == null && !explicitMarkers) continue;
            boolean unique = locator == null ? seenLocatorlessMarkers.add(item.marker()) : seenLocators.add(locator);
            if (!unique) {
                dedupedCount++;
            } else if (selected.size() < limit) {
                selected.add(item);
            }
        }

        try {
            TraceStore.put("rag.evidence.appendix.dedupedCount", dedupedCount);
            if (explicitMarkers && matchedMarkers.size() < usedMarkers.size()) {
                TraceStore.put("rag.evidence.appendix.markerMismatch", true);
                TraceStore.put("rag.evidence.appendix.requestedMarkerCount", usedMarkers.size());
                TraceStore.put("rag.evidence.appendix.matchedMarkerCount", matchedMarkers.size());
            }
            if (!selected.isEmpty()) {
                String mode = explicitMarkers ? "answer_markers" : "top_passed_no_markers";
                TraceStore.put("rag.evidence.appendix.count", selected.size());
                TraceStore.put("rag.evidence.appendix.mode", mode);
                appendBreadcrumb("RagEvidenceAttributionService", "answer_appendix", Map.of(
                        "selectedCount", selected.size(), "markerMode", mode));
            }
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "appendix.trace");
            RagEvidenceTraceSuppressions.trace("appendix.trace", ignore);
        }

        if (selected.isEmpty()) return answer;
        StringBuilder sb = new StringBuilder(trimmed);
        if (!scan.openFence().isEmpty()) {
            sb.append('\n').append(scan.openFence());
        }
        sb.append("\n\n---\n### Sources\n");
        for (RagEvidenceMetadata item : selected) {
            sb.append("- ").append(formatAppendixLine(item)).append('\n');
        }
        return sb.toString();
    }

    public record RelationPassage(RagEvidenceMetadata citation, String text) {}

    /** Returns the exact, unambiguous promoted markers on the verifier's vector inputs. */
    public static Set<String> admittedVectorMarkers(List<RagEvidenceMetadata> evidence, List<Content> vectorDocs) {
        if (evidence == null || evidence.isEmpty() || vectorDocs == null || vectorDocs.isEmpty()) return Set.of();
        var counts = new HashMap<String, Integer>();
        var admitted = new HashSet<RagEvidenceMetadata>();
        for (RagEvidenceMetadata row : evidence) {
            if (row == null || row.marker() == null) continue;
            counts.merge(row.marker(), 1, Integer::sum);
            admitted.add(row);
        }
        return fromContents("VECTOR", "V", vectorDocs).stream().map(Candidate::metadata)
                .filter(row -> admitted.contains(row) && counts.getOrDefault(row.marker(), 0) == 1)
                .map(RagEvidenceMetadata::marker).collect(java.util.stream.Collectors.toUnmodifiableSet());
    }

    /** Rebind admitted markers to the exact inputs that produced them before relation analysis. */
    public List<RelationPassage> relationPassages(List<RagEvidenceMetadata> evidence,
            List<Content> webDocs, List<Content> vectorDocs, List<Document> localDocs) {
        return relationPassages(evidence, webDocs, vectorDocs, localDocs, Set.of());
    }

    public List<RelationPassage> relationPassages(List<RagEvidenceMetadata> evidence,
            List<Content> webDocs, List<Content> vectorDocs, List<Document> localDocs,
            Set<String> prioritizedOriginals) {
        if (evidence == null || evidence.isEmpty()) return List.of();
        var admitted = new java.util.HashSet<>(evidence);
        List<Candidate> candidates = new ArrayList<>();
        candidates.addAll(fromContents("WEB", "W", webDocs));
        candidates.addAll(fromContents("VECTOR", "V", vectorDocs));
        candidates.addAll(fromDocuments("LOCAL_DOC", "D", localDocs));
        var bound = candidates.stream().filter(candidate -> admitted.contains(candidate.metadata()));
        if (!prioritizedOriginals.isEmpty()) {
            bound = bound.sorted(Comparator.comparing(candidate ->
                    !prioritizedOriginals.contains(candidate.metadata().marker())));
        }
        return bound.limit(24).map(candidate -> new RelationPassage(candidate.metadata(), candidate.text())).toList();
    }

    public static Set<String> bodyCitationMarkers(String answer) {
        if (answer == null || answer.isBlank()) return Set.of();
        StringBuilder prose = new StringBuilder(answer.length());
        scanAppendix(answer, prose, null);
        return collectProseCitationMarkers(prose);
    }

    private static Set<String> collectProseCitationMarkers(CharSequence prose) {
        Set<String> markers = new LinkedHashSet<>();
        Matcher matcher = MARKER_PATTERN.matcher(INLINE_LITERAL_SPAN.matcher(prose).replaceAll(" "));
        while (matcher.find()) {
            markers.add(matcher.group(1) + matcher.group(2));
        }
        return markers;
    }

    public static boolean hasFinalEvidenceAppendixHeading(String answer) {
        return answer != null && !answer.isBlank() && scanAppendix(answer, null, null).hasHeading();
    }

    public record MarkdownCodeSpan(int start, int end) {}

    /** Returns literal block ranges (code and display math) excluded from citation checks. */
    public static List<MarkdownCodeSpan> markdownCodeSpans(String answer) {
        List<MarkdownCodeSpan> spans = new ArrayList<>();
        scanAppendix(answer, null, spans);
        return List.copyOf(spans);
    }

    private record AppendixScan(boolean hasHeading, String openFence) {}

    private record MarkdownFence(int start, List<Integer> prefix, char marker, int length) {}

    // A zero records a quote marker. Positive values record a list item's continuation indent.
    private record MarkdownContainer(List<Integer> prefix, int contentStart) {}

    private static AppendixScan scanAppendix(String answer, StringBuilder prose, List<MarkdownCodeSpan> spans) {
        boolean hasHeading = false;
        boolean previousBlank = true;
        int listIndent = 0;
        int nextDollarSearch = 0;
        int nextBracketSearch = 0;
        MarkdownFence fence = null;
        Matcher breaks = LINE_BREAK.matcher(answer);
        for (int start = 0, end; start < answer.length(); start = end) {
            boolean hasBreak = breaks.find();
            int contentEnd = hasBreak ? breaks.start() : answer.length();
            end = hasBreak ? breaks.end() : answer.length();
            String line = answer.substring(start, contentEnd);
            if (fence != null) {
                int continuation = markdownContinuationStart(line, fence.prefix());
                if (continuation >= 0) {
                    String content = line.substring(continuation);
                    String trimmed = content.strip();
                    int closingLength = leadingRun(trimmed, fence.marker());
                    if (!isMarkdownIndentedCode(content) && closingLength >= fence.length()
                            && trimmed.substring(closingLength).isBlank()) {
                        addCodeSpan(spans, fence.start(), end);
                        fence = null;
                    }
                    continue;
                }
                if (line.isBlank() && !fence.prefix().contains(0)) continue;
                addCodeSpan(spans, fence.start(), start);
                fence = null;
            }
            MarkdownContainer container = markdownContainer(line);
            boolean blank = line.isBlank();
            if (!blank) {
                int indent = leadingRun(line, ' ');
                if (indent < listIndent) listIndent = 0;
                if (listIndent > 0 && container.prefix().isEmpty()) {
                    container = new MarkdownContainer(List.of(listIndent), listIndent);
                } else if (previousBlank && listIndent == 0
                        && container.prefix().size() == 1 && container.prefix().get(0) > 0
                        && !LIST_THEMATIC_BREAK.matcher(line).matches()) {
                    listIndent = container.prefix().get(0);
                }
            }
            previousBlank = blank;
            String content = line.substring(container.contentStart());
            if (isMarkdownIndentedCode(content)) {
                addCodeSpan(spans, start, end);
                continue;
            }
            String trimmed = content.strip();
            int backtickLength = leadingRun(trimmed, '`');
            int tildeLength = leadingRun(trimmed, '~');
            if (backtickLength >= 3 || tildeLength >= 3) {
                fence = new MarkdownFence(start, container.prefix(), backtickLength >= 3 ? '`' : '~',
                        Math.max(backtickLength, tildeLength));
                continue;
            }

            String closer = container.prefix().isEmpty() ? displayMathCloser(line) : null;
            if (closer != null && start >= ("$$".equals(closer) ? nextDollarSearch : nextBracketSearch)) {
                DisplayMathSearch math = pairedDisplayMathEnd(answer, start, closer);
                if (math.end() >= 0) {
                    end = math.end();
                    addCodeSpan(spans, start, end);
                    breaks.region(end, answer.length());
                    continue;
                }
                if ("$$".equals(closer)) nextDollarSearch = math.nextSearch();
                else nextBracketSearch = math.nextSearch();
            }
            if (container.prefix().isEmpty() && FINAL_EVIDENCE_HEADING.matcher(trimmed).matches()) {
                if (spans == null) return new AppendixScan(true, "");
                hasHeading = true;
            }
            if (prose != null) prose.append(line).append('\n');
        }
        if (fence == null) return new AppendixScan(hasHeading, "");
        addCodeSpan(spans, fence.start(), answer.length());
        String openFence = fence.prefix().isEmpty() ? String.valueOf(fence.marker()).repeat(fence.length()) : "";
        return new AppendixScan(hasHeading, openFence);
    }

    private record DisplayMathSearch(int end, int nextSearch) {}

    private static String displayMathCloser(String line) {
        if (line.startsWith("$$")) return "$$";
        if (line.startsWith("\\[")
                && !(line.startsWith("\\[W") && MARKER_PATTERN.matcher(line).region(1, line.length()).lookingAt())) {
            return "\\]";
        }
        return null;
    }

    private static DisplayMathSearch pairedDisplayMathEnd(String answer, int from, String closer) {
        Matcher breaks = LINE_BREAK.matcher(answer).region(from, answer.length());
        for (int start = from, end; start < answer.length(); start = end) {
            boolean hasBreak = breaks.find();
            int contentEnd = hasBreak ? breaks.start() : answer.length();
            end = hasBreak ? breaks.end() : answer.length();
            if (start != from) {
                String line = answer.substring(start, contentEnd);
                String content = line.stripLeading();
                if (!isMarkdownIndentedCode(line)
                        && (leadingRun(content, '`') >= 3 || leadingRun(content, '~') >= 3)) {
                    // A closer inside an independent fenced block belongs to the code.
                    return new DisplayMathSearch(-1, start);
                }
            }
            int closeStart = contentEnd;
            while (closeStart > start && (answer.charAt(closeStart - 1) == ' '
                    || answer.charAt(closeStart - 1) == '\t')) closeStart--;
            closeStart -= closer.length();
            if (closeStart >= start && closeStart > from + 2 && answer.startsWith(closer, closeStart)) {
                return new DisplayMathSearch(end, end);
            }
        }
        return new DisplayMathSearch(-1, answer.length());
    }

    private static void addCodeSpan(List<MarkdownCodeSpan> spans, int start, int end) {
        if (spans != null) spans.add(new MarkdownCodeSpan(start, end));
    }

    private static MarkdownContainer markdownContainer(String line) {
        List<Integer> prefix = new ArrayList<>();
        int start = 0;
        while (start < line.length()) {
            int quote = markdownAfterQuote(line, start);
            if (quote >= 0) {
                prefix.add(0);
                start = quote;
                continue;
            }
            Matcher item = LIST_ITEM_PREFIX.matcher(line).region(start, line.length());
            if (!item.lookingAt()) break;
            int padding = 0;
            for (int i = item.end() - 1; line.charAt(i) == ' '; i--) padding++;
            int contentStart = padding <= 4 ? item.end() : item.end() - padding + 1;
            prefix.add(contentStart - start);
            start = contentStart;
        }
        return new MarkdownContainer(prefix, start);
    }

    private static int markdownContinuationStart(String line, List<Integer> prefix) {
        int start = 0;
        for (int part : prefix) {
            if (part == 0) {
                start = markdownAfterQuote(line, start);
                if (start < 0) return -1;
            } else {
                int end = start + part;
                while (start < end && start < line.length() && line.charAt(start) == ' ') start++;
                if (start != end) return -1;
            }
        }
        return start;
    }

    private static int markdownAfterQuote(String line, int start) {
        int marker = start;
        while (marker < line.length() && marker - start < 3 && line.charAt(marker) == ' ') marker++;
        if (marker == line.length() || line.charAt(marker) != '>') return -1;
        int content = marker + 1;
        if (content < line.length() && (line.charAt(content) == ' ' || line.charAt(content) == '\t')) content++;
        return content;
    }

    private static boolean isMarkdownIndentedCode(String line) {
        int spaces = leadingRun(line, ' ');
        return spaces >= 4 || line.startsWith("\t", spaces);
    }

    private static int leadingRun(String value, char marker) {
        int length = 0;
        while (length < value.length() && value.charAt(length) == marker) {
            length++;
        }
        return length;
    }

    private static List<Candidate> fromContents(String kind, String prefix, List<Content> docs) {
        if (docs == null || docs.isEmpty()) {
            return List.of();
        }
        List<Candidate> out = new ArrayList<>();
        int rank = 0;
        for (Content doc : docs) {
            if (doc == null) {
                continue;
            }
            rank++;
            String text = stripEvidenceDirectives(contentText(doc));
            if (text == null || text.isBlank()) {
                continue;
            }
            Map<String, Object> metadata = contentMetadata(doc);
            String evidenceKind = "VECTOR".equals(kind) && isGraphEvidence(metadata) ? "KG" : kind;
            if("attachment".equals(metadata.get("source"))){
                var provenance=RagEvidenceMetadata.AttachmentProvenance.from(metadata);
                if(provenance!=null){
                    var item=new RagEvidenceMetadata(prefix+rank,evidenceKind,provenance.filename(),null,null,
                        firstInt(metadata,"lineStart"),firstInt(metadata,"lineEnd"),rank,confidence(metadata),
                        confidenceSource(metadata),provenance, seededGraphWitnesses(evidenceKind, metadata));
                    out.add(new Candidate(item,text,SafeRedactor.hash12(text)));
                }
                continue;
            }
            String sourceFromMetadata = publicContentSourceUrl(metadata, null);
            RagEvidenceMetadata item = new RagEvidenceMetadata(
                    prefix + rank,
                    evidenceKind,
                    sanitizeTitle(firstNonBlank(value(metadata, "title"), value(metadata, "document_title"),
                            value(metadata, "name"), value(metadata, "fileName"), value(metadata, "filename"))),
                    sourceFromMetadata == null && !"KG".equals(evidenceKind)
                            ? publicContentSourceUrl(metadata, text) : sourceFromMetadata,
                    sanitizeFilePath(firstNonBlank(value(metadata, "filePath"), value(metadata, "file_path"),
                            value(metadata, "source_path"), value(metadata, "path"),
                            value(metadata, "documentPath"), value(metadata, "filename"))),
                    firstInt(metadata, "lineStart", "line_start", "startLine", "start_line", "chunkStartLine", "line"),
                    firstInt(metadata, "lineEnd", "line_end", "endLine", "end_line", "chunkEndLine"),
                    rank,
                    confidence(metadata),
                    confidenceSource(metadata)
            );
            out.add(new Candidate(item, text, SafeRedactor.hash12(text), sourceFromMetadata != null));
        }
        return out;
    }

    private static List<RagEvidenceMetadata.GraphEdgeWitness> seededGraphWitnesses(String kind, Map<String, Object> metadata) {
        if (!"KG".equals(kind)) return List.of();
        String verified = com.example.lms.service.rag.handler.SeededGraphWitness.verifiedJson(metadata);
        if (verified.isEmpty()) return List.of();
        try {
            return SEEDED_GRAPH_WITNESS_READER.readValue(verified);
        } catch (com.fasterxml.jackson.core.JsonProcessingException invalid) {
            return List.of();
        }
    }

    /** Resolves the same public source that promotion assigns to this retrieval excerpt. */
    public static String publicContentSourceUrl(Content content) {
        return publicContentSourceUrl(contentMetadata(content), contentText(content));
    }

    public static String publicWebLocatorKey(Content content) {
        String url = publicContentSourceUrl(content);
        return url == null ? null : webLocatorKey(url);
    }

    private static String publicContentSourceUrl(Map<String, Object> metadata, String text) {
        if ("attachment".equals(metadata.get("source"))) return null;
        String reference = declaredContentSource(metadata);
        String sourceUrl = sanitizePublicUrl(reference);
        // A rejected explicit web locator must not be replaced by a body reference.
        return sourceUrl == null && !hasWebScheme(reference)
                ? sanitizePublicUrl(firstUrlFromText(text)) : sourceUrl;
    }

    private static String declaredContentSource(Map<String, Object> metadata) {
        return firstNonBlank(value(metadata, "url"), value(metadata, "link"), value(metadata, "source"),
                value(metadata, "uri"), value(metadata, "document_url"));
    }

    private static boolean hasWebScheme(String reference) {
        return reference != null && (reference.regionMatches(true, 0, "http://", 0, 7)
                || reference.regionMatches(true, 0, "https://", 0, 8));
    }

    public static void traceWebLineage(String stage, List<Content> contents) {
        if (TraceStore.get("requestId") == null) return;
        String traceKey = "rag.evidence.webLineage." + stage;
        if (contents == null || contents.isEmpty()) {
            TraceStore.put(traceKey, List.of());
            TraceStore.put(traceKey + ".count", 0);
            TraceStore.put(traceKey + ".rejectedLocatorCount", 0);
            return;
        }
        List<Map<String, Object>> rows = new ArrayList<>();
        int rank = 0;
        for (Content content : contents) {
            if (++rank > 20) break;
            String text = contentText(content);
            if (text == null || text.isBlank()) continue;
            Map<String, Object> metadata = contentMetadata(content);
            if ("attachment".equals(metadata.get("source"))) continue;
            String reference = declaredContentSource(metadata);
            boolean explicit = hasWebScheme(reference);
            Map<String, Object> row = new LinkedHashMap<>();
            String sourceUrl = explicit
                    ? sanitizePublicUrl(reference, reason -> row.put("locatorRejection", reason))
                    : publicContentSourceUrl(metadata, text);
            row.put("rank", rank);
            row.put("snippetHash", SafeRedactor.hash12(text));
            if (sourceUrl != null) row.put("sourceHash", SafeRedactor.hash12(sourceUrl));
            if (explicit) row.put("locatorInputHash", SafeRedactor.hash12(reference));
            row.put("locatorState", explicit
                    ? (sourceUrl == null ? "explicit_rejected" : "explicit_admitted")
                    : (sourceUrl == null ? "locator_missing" : "text_fallback"));
            rows.add(Map.copyOf(row));
        }
        TraceStore.put(traceKey, List.copyOf(rows));
        TraceStore.put(traceKey + ".count", rows.size());
        TraceStore.put(traceKey + ".rejectedLocatorCount", rows.stream().filter(row -> row.containsKey("locatorRejection")).count());
    }

    private List<Candidate> fromDocuments(String kind, String prefix, List<Document> docs) {
        if (docs == null || docs.isEmpty()) {
            return List.of();
        }
        List<Candidate> out = new ArrayList<>();
        int rank = 0;
        for (Document doc : docs) {
            if (doc == null) {
                continue;
            }
            rank++;
            String text;
            try {
                text = doc.text();
            } catch (Throwable ignore) {
                log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "document.text");
                text = null;
            }
            text = stripEvidenceDirectives(text);
            if (text == null || text.isBlank()) {
                continue;
            }
            Map<String, Object> metadata;
            try {
                metadata = MetadataUtils.toMap(doc.metadata());
            } catch (Throwable ignore) {
                log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "document.metadata");
                metadata = Map.of();
            }
            if("attachment".equals(metadata.get("source"))){
                var provenance=RagEvidenceMetadata.AttachmentProvenance.from(metadata);
                if(provenance!=null){
                    var item=new RagEvidenceMetadata(prefix+rank,kind,provenance.filename(),null,null,
                        firstInt(metadata,"lineStart"),firstInt(metadata,"lineEnd"),rank,confidence(metadata),
                        confidenceSource(metadata),provenance);
                    out.add(new Candidate(item,text,SafeRedactor.hash12(text)));
                }
                // Missing local authority must never fall through to an embedded external URL.
                continue;
            }
            String sourceUrl = sanitizePublicUrl(firstNonBlank(value(metadata, "source"), value(metadata, "url"),
                    value(metadata, "link"), value(metadata, "uri"), value(metadata, "document_url")));
            if (sourceUrl == null) {
                sourceUrl = sanitizePublicUrl(firstUrlFromText(text));
            }
            RagEvidenceMetadata item = new RagEvidenceMetadata(
                    prefix + rank,
                    kind,
                    sanitizeTitle(firstNonBlank(value(metadata, "title"), value(metadata, "document_title"),
                            value(metadata, "name"), value(metadata, "fileName"), value(metadata, "filename"))),
                    sourceUrl,
                    sanitizeFilePath(firstNonBlank(value(metadata, "filePath"), value(metadata, "file_path"),
                            value(metadata, "source_path"), value(metadata, "path"),
                            value(metadata, "documentPath"), value(metadata, "filename"))),
                    firstInt(metadata, "lineStart", "line_start", "startLine", "start_line", "chunkStartLine", "line"),
                    firstInt(metadata, "lineEnd", "line_end", "endLine", "end_line", "chunkEndLine"),
                    rank,
                    confidence(metadata),
                    confidenceSource(metadata)
            );
            out.add(new Candidate(item, text, SafeRedactor.hash12(text)));
        }
        return out;
    }

    private void recordPromotion(
            String question,
            List<Candidate> candidates,
            List<Candidate> citableCandidates,
            List<RagEvidenceMetadata> promoted,
            boolean evidencePassed,
            boolean citationSoftPassed,
            boolean citationMinPassed,
            int citationMin,
            Integer filteredCandidateCount,
            Integer filteredDistinctLocatorCount,
            String reason,
            long stageMs,
            boolean unverifiedCitation) {
        int candidateCount = candidates == null ? 0 : candidates.size();
        int promotedCount = promoted == null ? 0 : promoted.size();
        int citableLocatorCount = citableCandidates.size();
        long distinctCitableLocatorCount = citableCandidates.stream()
                .map(c -> locatorKey(c.metadata))
                .filter(v -> v != null && !v.isBlank())
                .distinct()
                .count();
        List<Map<String, Object>> publicTrace = toTraceList(promoted);
        List<Map<String, Object>> candidateTrace = candidateTrace(candidates);
        double diversity = sourceDiversity(promoted);
        Map<String, Object> decision = new LinkedHashMap<>();
        decision.put("candidateCount", candidateCount);
        decision.put("citableLocatorCount", citableLocatorCount);
        decision.put("distinctCitableLocatorCount", distinctCitableLocatorCount);
        decision.put("promotedCount", promotedCount);
        decision.put("evidenceGatePassed", evidencePassed);
        decision.put("citationGateSoftPassed", citationSoftPassed);
        decision.put("citationGateMinPassed", citationMinPassed);
        decision.put("citationMin", citationMin);
        if (filteredCandidateCount != null) {
            decision.put("filteredCandidateCount", filteredCandidateCount);
            decision.put("filteredDistinctLocatorCount", filteredDistinctLocatorCount);
        }
        GuardContext citationContext = GuardContextHolder.getOrDefault();
        if (citationContext.getMinCitations() != null) {
            decision.put("contextCitationMin", citationContext.getMinCitations());
        }
        decision.put("contextCheapSearch", citationContext.isCheapSearchMode());
        decision.put("contextHighRisk", citationContext.isHighRiskQuery());
        if (unverifiedCitation) {
            decision.put("unverifiedCitation", true);
        }
        decision.put("stageMs", stageMs);
        decision.put("sourceDiversity", diversity);
        if (reason != null && !reason.isBlank()) {
            decision.put("disabledReason", reason);
        }

        try {
            TraceStore.put("rag.evidence.promotion.candidateCount", candidateCount);
            TraceStore.put("rag.evidence.promotion.citableLocatorCount", citableLocatorCount);
            TraceStore.put("rag.evidence.promotion.distinctCitableLocatorCount", distinctCitableLocatorCount);
            TraceStore.put("rag.evidence.promotion.filteredCandidateCount", filteredCandidateCount);
            TraceStore.put("rag.evidence.promotion.filteredDistinctLocatorCount", filteredDistinctLocatorCount);
            TraceStore.put("rag.evidence.promotion.contextCitationMin", citationContext.getMinCitations());
            TraceStore.put("rag.evidence.promotion.promotedCount", promotedCount);
            TraceStore.put("rag.evidence.promotion.evidenceGatePassed", evidencePassed);
            TraceStore.put("rag.evidence.promotion.citationGateSoftPassed", citationSoftPassed);
            TraceStore.put("rag.evidence.promotion.citationGateMinPassed", citationMinPassed);
            TraceStore.put("rag.evidence.promotion.citationMin", citationMin);
            if (unverifiedCitation) {
                TraceStore.put("rag.evidence.promotion.unverifiedCitation", true);
            }
            TraceStore.put("rag.evidence.promotion.stageMs", stageMs);
            TraceStore.put("rag.evidence.promotion.sourceDiversity", diversity);
            if (reason != null && !reason.isBlank()) {
                TraceStore.put("rag.evidence.promotion.disabledReason", SafeRedactor.traceLabelOrFallback(reason, "unknown"));
            }
            TraceStore.put("rag.evidence.candidates", candidateTrace);
            TraceStore.put("rag.evidence.public", publicTrace);
            TraceStore.put("prompt.citableEvidenceCount", promotedCount);
            TraceContext.current().setFlag("rag.evidence.promotedCount", promotedCount);
            appendBreadcrumb("RagEvidenceAttributionService", promotedCount > 0 ? "evidence_promoted" : "evidence_blocked",
                    decision);
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "promotion.trace");
            RagEvidenceTraceSuppressions.trace("promotion.trace", ignore);
        }

        try {
            String queryHash = SafeRedactor.hash12(question);
            Map<String, Object> output = new LinkedHashMap<>();
            output.put("returnedCount", candidateCount);
            if (filteredCandidateCount != null) {
                output.put("afterFilterCount", filteredCandidateCount);
            }
            output.put("selectedCount", promotedCount);
            output.put("promotedCount", promotedCount);
            output.put("stageMs", stageMs);
            output.put("sourceDiversity", diversity);
            OrchEventEmitter.ragEvent(
                    "rag.pipeline",
                    "prompt",
                    "evidence_promotion",
                    "complete",
                    "RagEvidenceAttributionService",
                    promotedCount > 0 ? "ok" : "blocked",
                    Map.of(
                            "queryHash", queryHash == null ? "" : queryHash,
                            "queryLen", question == null ? 0 : question.length(),
                            "requestedTopK", candidateCount,
                            "mode", "gate_promote"),
                    output,
                    reason == null ? Map.of() : Map.of(
                            "reasonCode", reason,
                            "failureClass", reason,
                            "exceptionType", "None"),
                    Map.of(
                            "action", promotedCount > 0 ? "promote" : "block",
                            "applied", true,
                            "reasonCode", reason == null ? "passed" : reason,
                            "breadcrumbId", traceBreadcrumbId()));
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "promotion.ragEvent");
            RagEvidenceTraceSuppressions.trace("promotion.ragEvent", ignore);
        }

        emitDebug(decision);
    }

    private static String traceBreadcrumbId() {
        Object traceId = TraceStore.get("trace.id");
        String hash = traceId == null ? null : SafeRedactor.hashValue(String.valueOf(traceId));
        return hash == null || hash.isBlank() ? "evidence_promotion" : hash;
    }

    private void emitDebug(Map<String, Object> decision) {
        try {
            DebugEventStore store = debugEventStoreProvider == null ? null : debugEventStoreProvider.getIfAvailable();
            if (store == null) {
                return;
            }
            store.emit(
                    DebugProbeType.ORCHESTRATION,
                    Boolean.TRUE.equals(decision.get("evidenceGatePassed"))
                            && Boolean.TRUE.equals(decision.get("citationGateMinPassed"))
                            ? DebugEventLevel.INFO : DebugEventLevel.WARN,
                    "rag.evidence.promotion",
                    "RAG evidence promotion evaluated.",
                    "RagEvidenceAttributionService.promoteForPrompt",
                    decision,
                    null);
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "promotion.debugEvent");
            RagEvidenceTraceSuppressions.trace("promotion.debugEvent", ignore);
        }
    }

    private static void appendBreadcrumb(String component, String decision, Map<String, Object> data) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("v", 1);
        row.put("seq", TraceStore.nextSequence("ml.breadcrumbs.v1"));
        row.put("ts", Instant.now().toString());
        row.put("component", component);
        row.put("rules", "EvidenceGate+CitationGate");
        row.put("decision", decision);
        row.put("requestId", SafeRedactor.hashValue(firstNonBlank(MDC.get("x-request-id"), String.valueOf(TraceStore.get("requestId")))));
        row.put("sessionId", SafeRedactor.hashValue(firstNonBlank(MDC.get("sessionId"), MDC.get("sid"), String.valueOf(TraceStore.get("sessionId")))));
        Map<String, Object> safeData = new LinkedHashMap<>();
        safeData.put("queryRedacted", true);
        if (data != null && !data.isEmpty()) {
            safeData.putAll(data);
        }
        row.put("data", safeData);
        TraceStore.append("ml.breadcrumbs.v1", row);
        TraceStore.put("cihRag.breadcrumb.queryRedacted", true);
    }

    private static List<Map<String, Object>> toTraceList(List<RagEvidenceMetadata> evidence) {
        if (evidence == null || evidence.isEmpty()) {
            return List.of();
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (RagEvidenceMetadata item : evidence) {
            if (item != null) {
                out.add(item.toTraceMap());
            }
        }
        return out;
    }

    private static List<Map<String, Object>> candidateTrace(List<Candidate> candidates) {
        if (candidates == null || candidates.isEmpty()) {
            return List.of();
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (Candidate candidate : candidates) {
            if (candidate == null || candidate.metadata == null) {
                continue;
            }
            Map<String, Object> row = candidate.metadata.toTraceMap();
            row.put("snippetHash", candidate.snippetHash);
            out.add(row);
        }
        return out;
    }

    /**
     * 다이나믹 최소 인용 수: 저위험 도메인(GAME/SUBCULTURE/GENERAL)이면서 고위험 질의
     * 플래그가 없으면 부분 근거라도 답변을 잠그지 않도록 바닥을 1로 완화한다.
     * 고위험 질의나 비저위험 도메인, 명시적 플랜 오버라이드는 기존 엄격 기준을 유지한다.
     */
    private static boolean isLowOrStudyNonHighRisk(QueryDomain domain, GuardContext guard) {
        return domain != null
                && (domain.isLowRisk() || domain == QueryDomain.STUDY)
                && (guard == null || (!guard.isHighRiskQuery() && !guard.isSensitiveTopic()));
    }

    private static int effectiveMinCitations(QueryDomain domain) {
        int strict = strictMinCitations();
        try {
            GuardContext ctx = GuardContextHolder.getOrDefault();
            boolean highRisk = ctx != null && (ctx.isHighRiskQuery() || ctx.isSensitiveTopic());
            boolean autoDefaultPlan = Boolean.TRUE.equals(TraceStore.get("chat.plan.autoSelectedDefault"));
            boolean explicitMin = !autoDefaultPlan && ctx != null && ctx.getMinCitations() != null && ctx.getMinCitations() > 0;
            if (!highRisk && (!explicitMin || (autoDefaultPlan && domain != QueryDomain.SENSITIVE))
                    && ((domain != null && (domain.isLowRisk() || domain == QueryDomain.STUDY))
                            || (autoDefaultPlan && domain != QueryDomain.SENSITIVE))) {
                return Math.min(strict, 1);
            }
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "effectiveMinCitations.lowRisk");
            RagEvidenceTraceSuppressions.trace("effectiveMinCitations.lowRisk", ignore);
        }
        return strict;
    }

    private static int strictMinCitations() {
        try {
            GuardContext ctx = GuardContextHolder.getOrDefault();
            if (ctx != null && ctx.isCheapSearchMode()) {
                return 1;
            }
            if (ctx != null && ctx.getMinCitations() != null && ctx.getMinCitations() > 0) {
                return ctx.getMinCitations();
            }
            if (ctx != null && ctx.getMode() != null) {
                return switch (ctx.getMode()) {
                    case "BRAVE" -> 2;
                    case "ZERO_BREAK", "RULE_BREAK" -> 1;
                    default -> 3;
                };
            }
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "effectiveMinCitations");
            RagEvidenceTraceSuppressions.trace("kindRank.parse", ignore);
        }
        return 3;
    }

    public static String formatWebAppendixPassage(RagEvidenceMetadata item) {
        if (!"WEB".equals(item.kind()) || item.attachment() != null || item.marker() == null
                || !hasCitationLineRange(item.lineStart(), item.lineEnd())) return null;
        return formatAppendixLine(item).substring(item.marker().length() + 3);
    }

    private static String formatAppendixLine(RagEvidenceMetadata item) {
        if(item.attachment()!=null)return "["+item.marker()+"] "+item.attachment().label();
        StringBuilder sb = new StringBuilder();
        sb.append('[').append(item.marker()).append("] ");
        String safeFilePath = safeAppendixFilePath(item.filePath());
        String title = item.title();
        if (title != null && "WEB".equals(item.kind())) {
            title = WEB_TITLE_HEADER.matcher(title.strip()).replaceFirst("");
        }
        String label = firstNonBlank(title, safeFilePath, item.source(), item.kind());
        sb.append(label == null ? "evidence" : label);
        if (item.source() != null && !item.source().isBlank() && !item.source().equals(label)) {
            sb.append(" - ").append(item.source());
        }
        if (safeFilePath != null && !safeFilePath.isBlank() && !safeFilePath.equals(label)) {
            sb.append(" (file: ").append(safeFilePath);
            if (item.lineStart() != null) {
                sb.append(':').append(item.lineStart());
                if (item.lineEnd() != null && !item.lineEnd().equals(item.lineStart())) {
                    sb.append('-').append(item.lineEnd());
                }
            }
            sb.append(')');
        } else if (item.lineStart() != null) {
            sb.append(" (line ").append(item.lineStart());
            if (item.lineEnd() != null && !item.lineEnd().equals(item.lineStart())) {
                sb.append('-').append(item.lineEnd());
            }
            sb.append(')');
        }
        if (item.confidence() != null) {
            sb.append(" (confidence ")
                    .append(String.format(Locale.ROOT, "%.3f", item.confidence()))
                    .append(')');
        } else if ("unavailable".equals(item.confidenceSource())) {
            sb.append(" (confidence unavailable)");
        }
        return sb.toString();
    }

    private static String safeAppendixFilePath(String filePath) {
        String path = firstNonBlank(filePath);
        if (path == null) {
            return null;
        }
        return "pathHash=" + SafeRedactor.hashValue(path) + " pathLength=" + path.length();
    }

    private static List<Candidate> citableCandidates(List<Candidate> candidates) {
        if (candidates == null || candidates.isEmpty()) {
            return List.of();
        }
        return candidates.stream()
                .filter(c -> c != null && hasCitableLocator(c.metadata))
                .toList();
    }

    private static int candidateCount(List<Candidate> candidates, String kind) {
        if (candidates == null || candidates.isEmpty()) {
            return 0;
        }
        return (int) candidates.stream()
                .filter(c -> c != null
                        && c.metadata != null
                        && (kind.equals(c.metadata.kind())
                        || "VECTOR".equals(kind) && "KG".equals(c.metadata.kind())))
                .count();
    }

    private static String lexicalCoverageQuestion(String question) {
        if (question == null || question.isBlank()) {
            return question;
        }
        String normalized = question;
        try {
            normalized = KoreanQueryNormalizer.normalize(question).normalized();
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "coverageQuestion.normalize");
        }
        normalized = coveragePassage(normalized == null ? question : normalized);
        LinkedHashSet<String> anchors = new LinkedHashSet<>();
        Matcher tokens = COVERAGE_QUERY_TOKEN.matcher(normalized == null ? question : normalized);
        while (tokens.find()) {
            String token = tokens.group().toLowerCase(Locale.ROOT);
            Matcher particle = KOREAN_PARTICLE_SUFFIX.matcher(token);
            if (particle.find() && particle.start() >= 2) {
                token = token.substring(0, particle.start());
            }
            if (token.length() < 2 || COVERAGE_QUERY_NOISE.contains(token)) {
                continue;
            }
            anchors.add(token);
        }
        if (anchors.isEmpty()) {
            return normalized == null || normalized.isBlank() ? question : normalized;
        }
        return String.join(" ", anchors);
    }

    private static String coveragePassage(String passage) {
        if (passage == null) return "";
        String text = java.text.Normalizer.normalize(passage, java.text.Normalizer.Form.NFKC)
                .replace('‐', '-').replace('‑', '-').replace('–', '-');
        return MODEL_CODE.matcher(text).replaceAll("$1$2");
    }

    private record KoreanIdentityAnchor(String name, Pattern mention) {
        Matcher bodyMatcher(String text) {
            return mention.matcher(coveragePassage(URL_IN_TEXT.matcher(text).replaceAll("\n")));
        }
    }

    private static KoreanIdentityAnchor koreanIdentityAnchor(String question, List<Candidate> sources) {
        Matcher identity = KOREAN_IDENTITY_QUESTION.matcher(coveragePassage(question).strip());
        if (!identity.matches()) return null;
        String writtenName = identity.group(1);
        String name = writtenName.replaceAll("[ \\t]+", "");
        if (name.length() < 4 || name.length() > 32) return null;

        Matcher detached = DETACHED_IDENTITY_PARTICLE.matcher(writtenName);
        if (detached.matches() && name.length() > 4) {
            return resolveDetachedIdentity(name, detached.group(2), sources);
        }
        return exactKoreanIdentity(name);
    }

    private static KoreanIdentityAnchor exactKoreanIdentity(String name) {
        // Use the full name in both gates. Allow spacing within it, never across lines or punctuation.
        String spelling = String.join("\\h*", name.split(""));
        Pattern mention = Pattern.compile(TITLE_START + spelling + "(?=" + TITLE_PARTICLES + "?" + TITLE_END + ")");
        return new KoreanIdentityAnchor(name, mention);
    }

    private static KoreanIdentityAnchor resolveDetachedIdentity(String name, String last, List<Candidate> sources) {
        String shorter = name.substring(0, name.length() - last.length());
        var shortIdentity = exactKoreanIdentity(shorter);
        String stem = String.join("\\h*", shorter.split(""));
        String complete = stem + "\\h*" + last;
        // An attached particle on the short title is ambiguous in prose. Seek a visible
        // word boundary, a standalone or quoted title, or a particle after the longer title.
        var literalIdentity = new KoreanIdentityAnchor(name, Pattern.compile(TITLE_START + stem + "\\h+"
                + last + "(?=" + TITLE_PARTICLES + "?" + TITLE_END + ")|(?<=[\"'“‘「『])" + complete
                + "(?=[\"'”’」』])|" + TITLE_START + complete + "(?=" + TITLE_PARTICLES + TITLE_END + ")"
                + "|(?m:^\\h*" + complete + "\\h*$)"));
        boolean literalFound = false;
        boolean shorterFound = false;
        for (Candidate source : sources) {
            if (!source.explicitSource()) continue;
            Matcher literal = literalIdentity.bodyMatcher(source.text);
            literalFound |= literal.find();
            shorterFound |= shortIdentity.mention().matcher(literal.replaceAll("\n")).find();
            if (literalFound && shorterFound) return new KoreanIdentityAnchor(name, AMBIGUOUS_IDENTITY);
        }
        return literalFound ? literalIdentity : shortIdentity;
    }

    private static final Pattern EXACT_TECHNICAL_IDENTIFIER = Pattern.compile(
            "(?<![A-Za-z0-9_])[A-Z0-9]{2,}(?:[_-][A-Z0-9]+)+(?![A-Za-z0-9_])");

    private static boolean sharesExactTechnicalIdentifier(String query, String body) {
        if (query == null || query.isBlank() || body == null || body.isBlank()) {
            return false;
        }
        Matcher matcher = EXACT_TECHNICAL_IDENTIFIER.matcher(query);
        while (matcher.find()) {
            String code = matcher.group();
            if (Pattern.compile("(?<![\\p{L}\\p{N}_])" + Pattern.quote(code) + "(?![\\p{L}\\p{N}_])")
                    .matcher(body).find()) {
                return true;
            }
        }
        return false;
    }

    private static boolean sharesCoverageAnchor(String question, Candidate candidate) {
        if ("WEB".equals(candidate.metadata.kind()) && !candidate.explicitSource()) return false;
        String anchors = lexicalCoverageQuestion(question);
        if (anchors == null || anchors.isBlank() || candidate.text == null) return false;
        String body = coveragePassage(URL_IN_TEXT.matcher(candidate.text).replaceAll(" ")).toLowerCase(Locale.ROOT);
        String[] tokens = anchors.split("\\s+");
        if (java.util.Arrays.stream(tokens).anyMatch(anchor ->
                Pattern.compile("(?<![\\p{L}\\p{N}])" + Pattern.quote(anchor)
                        + (anchor.matches(".*[가-힣].*") ? "" : "(?![\\p{L}\\p{N}])"))
                        .matcher(body).find())) {
            return true;
        }
        if ("WEB".equals(candidate.metadata.kind()) && !REQUESTED_VERSION.matcher(question).find()
                && !SearchQueryConstraints.hasConstraints(question) && SearchDecisionService.hasRecencyIntent(question)
                && NoEvidenceChatFallback.isFeatureSelectionRequest(question)
                && DomainProfileLoader.matchesLocalizedReleaseDocumentation(
                        question, candidate.metadata.source(), candidate.text)) return true;
        if ("WEB".equals(candidate.metadata.kind())
                && (Boolean.TRUE.equals(com.example.lms.search.TraceStore.get("web.codex.searchCallObserved"))
                        || (!REQUESTED_VERSION.matcher(question).find()
                                && !SearchQueryConstraints.hasConstraints(question)))) {
            for (String anchor : tokens) {
                for (String variant : com.example.lms.search.provider.HybridWebSearchProvider
                        .romanizedSubjectVariants(anchor)) {
                    if (Pattern.compile("(?<![\\p{L}\\p{N}])" + Pattern.quote(variant) + "(?![\\p{L}\\p{N}])")
                            .matcher(body).find()) {
                        return true;
                    }
                }
            }
        }
        return false;
    }

    public static boolean isGraphEvidence(Map<String, Object> metadata) {
        return metadata != null && ("kg".equalsIgnoreCase(value(metadata, "retrieval_source"))
                || firstNonBlank(value(metadata, "graphPath")) != null);
    }

    public static String stripEvidenceDirectives(String text) {
        if (text == null) return null;
        return java.util.Arrays.stream(text.split("\\R", -1))
                .filter(line -> !EVIDENCE_DIRECTIVE.matcher(line).matches())
                .collect(java.util.stream.Collectors.joining("\n"));
    }

    private record ExplicitCoverageAliases(String anchors, Map<String, Pattern> alternates) {}

    // Match an English feature heading only when it names the exact technical subject.
    // Keep every query token in the coverage denominator, and verify claims separately.
    private List<Candidate> technicalFeaturePassages(String question, List<Candidate> candidates) {
        if (question == null || question.length() > 120 || candidates.size() < 2
                || REQUESTED_VERSION.matcher(question).find()) {
            return List.of();
        }
        String anchors = lexicalCoverageQuestion(question);
        var query = Pattern.compile("^([a-z][a-z0-9]{1,47}) (?:주요 |핵심 )?(특징|기능|특성)(?: 무엇인가요| 무엇입니까)?$")
                .matcher(anchors);
        if (!query.matches() || query.group(1).chars().noneMatch(Character::isDigit)) return List.of();
        // The identifier's own digits are a constraint, enforced literally in the heading below.
        String subject = query.group(1);
        String raw = question.strip();
        if (!raw.regionMatches(true, 0, subject, 0, subject.length())
                || SearchQueryConstraints.hasConstraints(raw.substring(subject.length()))) return List.of();
        String id = Pattern.quote(subject);
        String term = "특성".equals(query.group(2)) ? "characteristics" : "features";
        Pattern heading = Pattern.compile("(?i)(?<![\\p{L}\\p{N}_.-])(?:" + id
                + "\\h+(?:(?:key|main)\\h+)?" + term + "|" + term + "\\h+of\\h+" + id
                + ")(?:\\h+include\\h+|\\h*:\\h*(?=[^.!?\\r\\n]{2,}(?:,|\\h+and\\h+)))(?=[\\p{L}\\p{N}][^.!?\\r\\n]{5,})");
        var translation = Map.of(query.group(2), heading);
        var aligned = candidates.stream().filter(Candidate::explicitSource)
                .filter(c -> c.text != null && c.text.lines().map(line -> URL_IN_TEXT.matcher(line).replaceAll(" "))
                        .anyMatch(line -> heading.matcher(line).find()
                                && evidenceGate.hasSufficientExplicitWebCoverage(anchors, List.of(line), translation)))
                .toList();
        return aligned.stream().map(c -> c.metadata.source()).distinct().count() >= 2 ? aligned : List.of();
    }

    private static ExplicitCoverageAliases explicitCoverageAliases(String question) {
        if (question == null || REQUESTED_VERSION.matcher(question).find()
                || com.example.lms.search.SearchQueryConstraints.hasConstraints(question)) return null;

        var matches = EXPLICIT_LATIN_ALTERNATE.matcher(question);
        var unannotated = new StringBuilder();
        var aliases = new LinkedHashMap<String, String>();
        var english = new LinkedHashSet<String>();
        while (matches.find()) {
            String anchor = matches.group(1);
            String alias = matches.group(2).toLowerCase(Locale.ROOT);
            if (aliases.size() == 6 || aliases.putIfAbsent(anchor, alias) != null || !english.add(alias)) {
                return rejectedCoverageAliases(question);
            }
            matches.appendReplacement(unannotated, Matcher.quoteReplacement(anchor));
        }
        if (aliases.isEmpty()) return null;
        matches.appendTail(unannotated);
        String canonical = lexicalCoverageQuestion(unannotated.toString());
        var tokens = java.util.Arrays.asList(canonical.split(" "));
        if (!tokens.containsAll(aliases.keySet())) return rejectedCoverageAliases(question);

        var patterns = new LinkedHashMap<String, Pattern>();
        aliases.forEach((anchor, alias) -> patterns.put(anchor, Pattern.compile(
                "(?i)(?<![\\p{L}\\p{N}_-])" + Pattern.quote(alias) + "(?![\\p{L}\\p{N}_-])")));
        return new ExplicitCoverageAliases(canonical, Map.copyOf(patterns));
    }

    private static ExplicitCoverageAliases rejectedCoverageAliases(String question) {
        // Untrusted alternates cannot re-enter ordinary coverage as standalone words.
        String anchors = EXPLICIT_LATIN_ALTERNATE.matcher(question).replaceAll("$1");
        return new ExplicitCoverageAliases(lexicalCoverageQuestion(anchors), Map.of());
    }

    private Optional<List<Candidate>> versionedPassages(String question, List<Candidate> candidates,
            boolean followUp, QueryDomain domain) {
        if (question == null) return Optional.empty();
        var shape = VERSIONED_QUESTION_WITH_CITATION_REQUEST.matcher(question.strip());
        if (!shape.matches()) return Optional.empty();
        String factualQuestion = shape.group(1);
        var version = REQUESTED_VERSION.matcher(factualQuestion);
        if (!version.find()) return Optional.empty();
        String topic = factualQuestion.substring(0, version.start()).strip();
        if (!VERSIONED_TOPIC.matcher(topic).matches()) return Optional.empty();
        String requested = version.group();
        if (version.find()) return Optional.empty();
        String patchSuffix = requested.chars().filter(character -> character == '.').count() == 1
                ? "(?:\\.\\d+)?" : "";
        String topicInText = String.join("[ \\t]+", java.util.Arrays.stream(topic.split("[ \\t]+"))
                .map(Pattern::quote).toList());
        var versionInText = Pattern.compile("(?iu)(?<![\\p{L}\\p{N}_-])" + topicInText
                + "[ \\t]+(?:v(?:ersion)?[ \\t]*)?" + Pattern.quote(requested) + patchSuffix + "(?![\\d.])");
        return Optional.of(candidates.stream().filter(Candidate::explicitSource).filter(candidate -> {
            if (candidate.text == null) return false;
            String passage = URL_IN_TEXT.matcher(candidate.text).replaceAll(" ");
            return versionInText.matcher(passage).find() && evidenceGate.hasSufficientCoverage(
                    lexicalCoverageQuestion(factualQuestion), List.of(), List.of(), List.of(passage), followUp, domain);
        }).toList());
    }

    private static List<Candidate> filteredCitableCandidates(String question, List<Candidate> citable,
            com.example.lms.util.QueryTypeHeuristics.JavaOfficialSource javaSource, String nasaMission) {
        if (javaSource != null) {
            return citable.stream().filter(candidate -> "WEB".equals(candidate.metadata.kind())
                    && javaSource.matches(candidate.metadata.source())).toList();
        }
        if (nasaMission != null) {
            Pattern passageTopic = Pattern.compile(
                    "(?<!\\p{L})(?i:아르테미스|Artemis)\\s+(?i:" + Pattern.quote(nasaMission) + ")"
                            + "(?:임무|미션|의|은|는|이|가)?(?![\\p{L}\\p{N}])");
            return citable.stream().filter(candidate -> "WEB".equals(candidate.metadata.kind())
                    && candidate.explicitSource()
                    && candidate.metadata.source().startsWith("https://")
                    && sourceMatchesAnyDomain(candidate.metadata.source(), List.of("nasa.gov"))
                    && passageTopic.matcher(candidate.text.replaceAll("(?i)https?://\\S+", " ")).find()).toList();
        }
        if (citable.isEmpty() || !strictNamedOfficialEvidencePrompt(question)) {
            return citable;
        }
        List<String> domains = namedOfficialEvidenceDomains(question);
        List<Candidate> official = citable.stream()
                .filter(candidate -> candidate != null
                        && candidate.metadata != null
                        && sourceMatchesAnyDomain(candidate.metadata.source(), domains))
                .toList();
        try {
            TraceStore.put("rag.evidence.promotion.namedOfficialFiltered", true);
            TraceStore.put("rag.evidence.promotion.namedOfficialFilteredCount", official.size());
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "namedOfficial.trace");
            RagEvidenceTraceSuppressions.trace("namedOfficial.trace", ignore);
        }
        return official;
    }

    private static boolean hasCitableLocator(RagEvidenceMetadata metadata) {
        return locatorKey(metadata) != null;
    }

    private static String locatorKey(RagEvidenceMetadata metadata) {
        if (metadata == null) {
            return null;
        }
        if(metadata.attachment()!=null){
            var local=metadata.attachment();
            return local.sourceId()+"@"+local.revision()+"#"+local.locator();
        }
        String source = firstNonBlank(metadata.source());
        if (source != null) {
            // Preserve path/query case; percent-escape hex case does not change identity.
            return webLocatorKey(source);
        }
        String path = firstNonBlank(metadata.filePath());
        if (path != null) {
            return "file:" + path.replace('\\', '/').toLowerCase(Locale.ROOT);
        }
        return null;
    }

    private static String webLocatorKey(String source) {
        return "url:" + URL_ESCAPE_PATTERN.matcher(source)
                .replaceAll(match -> match.group().toUpperCase(Locale.ROOT));
    }

    /** Citation identity within a page. Independent-source counting still uses the URL alone. */
    public static String webCitationPositionKey(String source, Integer lineStart, Integer lineEnd) {
        String url = sanitizePublicUrl(source);
        if (url == null) return null;
        String page = webLocatorKey(url);
        if (!hasCitationLineRange(lineStart, lineEnd)) return page;
        return page + "#lines=" + lineStart + "-" + (lineEnd == null ? lineStart : lineEnd);
    }

    private static boolean hasCitationLineRange(Integer lineStart, Integer lineEnd) {
        return lineStart != null && lineStart > 0 && (lineEnd == null || lineEnd >= lineStart);
    }

    private static String namedOfficialNasaMission(String question) {
        String text = question == null ? "" : question;
        String lower = text.toLowerCase(Locale.ROOT);
        if ((!lower.contains("공식") && !lower.contains("official"))
                || COMPARISON_QUERY.matcher(text).find()) {
            return null;
        }
        Matcher matcher = NASA_ARTEMIS_QUERY.matcher(text);
        if (!matcher.find()) return null;
        String mission = matcher.group(1).toUpperCase(Locale.ROOT);
        return matcher.find() ? null : mission;
    }

    private static boolean strictNamedOfficialEvidencePrompt(String question) {
        String q = question == null ? "" : question.toLowerCase(Locale.ROOT);
        return !q.isBlank()
                && !hasExplicitEvidenceDomain(q)
                && !namedOfficialEvidenceDomains(q).isEmpty()
                && (q.contains("official source")
                || q.contains("official sources")
                || q.contains("official/external")
                || q.contains("official evidence")
                || looksLikeNamedOfficialSourceDomainPrompt(q));
    }

    private static boolean looksLikeNamedOfficialSourceDomainPrompt(String q) {
        String normalized = q == null ? "" : q.toLowerCase(Locale.ROOT);
        boolean namedOfficialTarget = normalized.contains("openai") || normalized.contains("supabase");
        boolean sourceDomainPrompt = normalized.contains("source domain")
                || normalized.contains("source domains")
                || normalized.contains("\uCD9C\uCC98 \uB3C4\uBA54\uC778")
                || (normalized.contains("\uB3C4\uBA54\uC778")
                && (normalized.contains("\uCD9C\uCC98")
                || normalized.contains("\uADFC\uAC70")
                || normalized.contains("\uAC80\uC99D")));
        return namedOfficialTarget && sourceDomainPrompt;
    }

    private static boolean hasExplicitEvidenceDomain(String question) {
        String q = question == null ? "" : question;
        return Pattern.compile("\\b(?:site:)?[a-z0-9][a-z0-9-]*\\.(?:com|org|net|io|ai|dev|co|kr|edu|gov)\\b",
                Pattern.CASE_INSENSITIVE).matcher(q).find();
    }

    private static List<String> namedOfficialEvidenceDomains(String question) {
        String q = question == null ? "" : question.toLowerCase(Locale.ROOT);
        List<String> domains = new ArrayList<>();
        if (q.contains("openai")) {
            domains.add("developers.openai.com");
        }
        if (q.contains("supabase")) {
            domains.add("supabase.com");
        }
        return domains;
    }

    private static boolean sourceMatchesAnyDomain(String source, List<String> domains) {
        if (source == null || source.isBlank() || domains == null || domains.isEmpty()) {
            return false;
        }
        String host;
        try {
            host = URI.create(source).getHost();
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "namedOfficial.host");
            RagEvidenceTraceSuppressions.trace("namedOfficial.host", ignore);
            return false;
        }
        if (host == null || host.isBlank()) {
            return false;
        }
        String normalizedHost = host.toLowerCase(Locale.ROOT);
        for (String domain : domains) {
            String normalizedDomain = domain == null ? "" : domain.toLowerCase(Locale.ROOT);
            if (normalizedHost.equals(normalizedDomain) || normalizedHost.endsWith("." + normalizedDomain)) {
                return true;
            }
        }
        return false;
    }

    private static double sourceDiversity(List<RagEvidenceMetadata> evidence) {
        if (evidence == null || evidence.isEmpty()) {
            return 0.0d;
        }
        Set<String> seen = new LinkedHashSet<>();
        for (RagEvidenceMetadata item : evidence) {
            if (item == null) {
                continue;
            }
            String key = host(firstNonBlank(item.source(), item.filePath(), item.title()));
            if (key != null && !key.isBlank()) {
                seen.add(key);
            }
        }
        return evidence.isEmpty() ? 0.0d : (double) seen.size() / (double) evidence.size();
    }

    private static String host(String value) {
        if (value == null || value.isBlank()) {
            return null;
        }
        try {
            URI uri = URI.create(value.trim());
            String h = uri.getHost();
            if (h != null && !h.isBlank()) {
                return h.toLowerCase(Locale.ROOT);
            }
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "hostOf.parse");
            RagEvidenceTraceSuppressions.trace("hostOf.parse", ignore);
        }
        return value.trim().toLowerCase(Locale.ROOT);
    }

    private static String contentText(Content content) {
        try {
            if (content != null && content.textSegment() != null && content.textSegment().text() != null) {
                return content.textSegment().text();
            }
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "content.text");
            RagEvidenceTraceSuppressions.trace("content.text", ignore);
        }
        return null;
    }

    private static Map<String, Object> contentMetadata(Content content) {
        try {
            if (content != null && content.textSegment() != null) {
                return MetadataUtils.toMap(content.textSegment().metadata());
            }
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "content.metadata");
            RagEvidenceTraceSuppressions.trace("content.metadata", ignore);
        }
        return Map.of();
    }

    private static String value(Map<String, Object> metadata, String key) {
        if (metadata == null || key == null) {
            return null;
        }
        Object value = metadata.get(key);
        return value == null ? null : String.valueOf(value);
    }

    private static Integer firstInt(Map<String, Object> metadata, String... keys) {
        if (metadata == null || keys == null) {
            return null;
        }
        for (String key : keys) {
            Object value = metadata.get(key);
            Integer parsed = toInt(value);
            if (parsed != null) {
                return parsed;
            }
        }
        return null;
    }

    private static Integer toInt(Object value) {
        if (value instanceof Number n) {
            if (!Double.isFinite(n.doubleValue())) {
                log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "toInt");
                return null;
            }
            return n.intValue();
        }
        if (value instanceof String s) {
            try {
                return Integer.valueOf(s.trim());
            } catch (NumberFormatException ignore) {
                log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "toInt");
                return null;
            }
        }
        return null;
    }

    private static Double confidence(Map<String, Object> metadata) {
        if (metadata == null || metadata.isEmpty()) {
            return null;
        }
        for (String key : confidenceKeys()) {
            Object value = metadata.get(key);
            Double parsed = toDouble(value);
            if (parsed != null) {
                return Math.max(0.0d, Math.min(1.0d, parsed));
            }
        }
        return null;
    }

    private static String confidenceSource(Map<String, Object> metadata) {
        if (metadata == null || metadata.isEmpty()) {
            return "unavailable";
        }
        for (String key : confidenceKeys()) {
            if (toDouble(metadata.get(key)) != null) {
                return key;
            }
        }
        return "unavailable";
    }

    private static List<String> confidenceKeys() {
        return List.of(
                "_nova.compositionScore",
                "_nova.rerankConfidence",
                "rerankConfidence",
                "rerank_confidence",
                "grandas_adjusted_score",
                "grandas_base_score",
                "relevanceScore",
                "rerankScore",
                "vectorScore",
                "score");
    }

    private static Double toDouble(Object value) {
        if (value instanceof Number n) {
            double parsed = n.doubleValue();
            if (!Double.isFinite(parsed)) {
                log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "toDouble");
                return null;
            }
            return parsed;
        }
        if (value instanceof String s) {
            try {
                double parsed = Double.parseDouble(s.trim());
                if (!Double.isFinite(parsed)) {
                    log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "toDouble");
                    return null;
                }
                return parsed;
            } catch (NumberFormatException ignore) {
                log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "toDouble");
                return null;
            }
        }
        return null;
    }

    private static String firstNonBlank(String... values) {
        if (values == null) {
            return null;
        }
        for (String value : values) {
            if (value != null && !value.isBlank() && !"null".equalsIgnoreCase(value.trim())) {
                return value.trim();
            }
        }
        return null;
    }

    public static String firstUrlFromText(String text) {
        if (text == null || text.isBlank()) {
            return null;
        }
        String declaredSource = com.example.lms.util.HtmlTextUtil.extractSearchSourceUrl(text);
        if (declaredSource != null) {
            return declaredSource;
        }
        Matcher matcher = URL_IN_TEXT.matcher(text);
        if (!matcher.find()) {
            return null;
        }
        String url = matcher.group();
        String href = com.example.lms.util.HtmlTextUtil.extractFirstHref(text);
        if (href != null && matcher.start() == text.indexOf(href)) {
            return com.example.lms.util.HtmlTextUtil.normalizeUrl(href);
        }
        while (url != null && !url.isBlank()) {
            char last = url.charAt(url.length() - 1);
            if (last == '.' || last == ',' || last == ';' || last == ':' || last == '!' || last == '?') {
                url = url.substring(0, url.length() - 1).trim();
                continue;
            }
            break;
        }
        return url;
    }

    private static String limit(String value, int max) {
        if (value == null) {
            return null;
        }
        String s = value.replace('\u0000', ' ').replaceAll("\\s+", " ").trim();
        if (max > 0 && s.length() > max) {
            return s.substring(0, max);
        }
        return s;
    }

    private static String sanitizeTitle(String value) {
        return limit(SafeRedactor.safeMessage(value, 180), 180);
    }

    private static String sanitizeFilePath(String value) {
        if (value == null) {
            return null;
        }
        String safe = value.replace('\u0000', ' ')
                .replaceAll("[\\p{Cntrl}&&[^\\r\\n\\t]]", " ")
                .replaceAll("\\s+", " ")
                .trim();
        if (safe.isBlank() || "null".equalsIgnoreCase(safe)) {
            return null;
        }
        return limit(SafeRedactor.redact(safe), 1000);
    }

    public static String sanitizePublicUrl(String value) {
        return sanitizePublicUrl(value, null);
    }

    private static String sanitizePublicUrl(String value, java.util.function.Consumer<String> reportRejection) {
        String raw = firstNonBlank(value);
        if (raw == null) {
            return null;
        }
        try {
            URI uri = URI.create(raw);
            String scheme = uri.getScheme();
            if (scheme == null || (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme))) {
                return rejectLocator(reportRejection, "unsupported_scheme");
            }
            if (uri.getHost() == null || uri.getHost().isBlank()) {
                return rejectLocator(reportRejection, "unsupported_host");
            }
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            if (uri.getRawUserInfo() != null || !host.contains(".")
                    || host.matches("[0-9.]+") || host.contains(":")
                    || host.endsWith(".localhost") || host.endsWith(".local")
                    || host.endsWith(".internal")) return rejectLocator(reportRejection, "unsupported_host");
            // Hash routers select documents; dropping their fragment changes identity.
            String fragment = uri.getFragment();
            if (fragment != null && (fragment.startsWith("/") || fragment.startsWith("!"))) {
                return rejectLocator(reportRejection, "routed_fragment");
            }
            String path = uri.getRawPath();
            String rawQuery = uri.getRawQuery();
            // Saramin serves this company document with its ID in either the query or the path.
            if ("https".equalsIgnoreCase(scheme) && "www.saramin.co.kr".equalsIgnoreCase(uri.getRawAuthority())
                    && fragment == null && "/zf_user/company-info/view".equals(path)
                    && rawQuery != null && rawQuery.matches("csn=[A-Za-z0-9]{32}")) {
                return "https://www.saramin.co.kr/zf_user/company-info/view/csn/" + rawQuery.substring("csn=".length());
            }
            // These Knowledge iN tracking values leave both public document IDs and the article body unchanged.
            if ("https".equalsIgnoreCase(scheme) && "m.kin.naver.com".equalsIgnoreCase(uri.getRawAuthority())
                    && fragment == null && path != null && path.matches("/qna/dirs/[0-9]{1,12}/docs/[0-9]{1,18}")
                    && ("qnaDetailTrackingCode=end_similar_list".equals(rawQuery)
                            || "qnaDetailTrackingCode=end_search_list".equals(rawQuery))) {
                return "https://m.kin.naver.com" + path;
            }
            String query = publicDocumentQuery(rawQuery);
            if (rawQuery != null && query == null) {
                return rejectLocator(reportRejection, "unsupported_query");
            }
            URI clean = new URI(
                    scheme.toLowerCase(Locale.ROOT),
                    null,
                    host,
                    uri.getPort(),
                    null,
                    null,
                    null);
            String publicUrl = clean.toString() + (path == null ? "" : path)
                    + (query == null || query.isEmpty() ? "" : "?" + query);
            return publicUrl.length() <= 1000 ? publicUrl : rejectLocator(reportRejection, "url_too_long");
        } catch (Throwable ignore) {
            log.debug("[RagEvidenceAttributionService] fail-soft stage={}", "sanitizePublicUrl");
            return rejectLocator(reportRejection, "invalid_uri");
        }
    }

    private static String rejectLocator(java.util.function.Consumer<String> reportRejection, String reason) {
        if (reportRejection != null) reportRejection.accept(reason);
        return null;
    }

    /** Unknown query semantics fail closed instead of collapsing distinct documents. */
    private static String publicDocumentQuery(String rawQuery) {
        if (rawQuery == null || rawQuery.isEmpty()) return "";
        if (rawQuery.length() > 256) return null;
        Set<String> seen = new java.util.HashSet<>();
        List<String> kept = new ArrayList<>();
        for (String part : rawQuery.split("&", -1)) {
            int separator = part.indexOf('=');
            if (separator <= 0) return null;
            String key = part.substring(0, separator).toLowerCase(Locale.ROOT);
            String value = part.substring(separator + 1);
            if (!key.matches("[a-z][a-z0-9_]*") || !seen.add(key)) return null;
            if (key.startsWith("utm_") || Set.of("gclid", "fbclid").contains(key)) continue;
            if ("page".equals(key)) {
                if (!value.matches("[0-9]{1,9}")) return null;
                kept.add(part);
                continue;
            }
            if (!Set.of("id", "docid", "profileid", "articleid", "seq", "idx").contains(key)) return null;
            String decoded = java.net.URLDecoder.decode(value, java.nio.charset.StandardCharsets.UTF_8);
            if (!decoded.matches("[A-Za-z0-9][A-Za-z0-9._~-]{0,63}")) return null;
            kept.add(part);
        }
        return String.join("&", kept);
    }

    private record Candidate(RagEvidenceMetadata metadata, String text, String snippetHash, boolean explicitSource) {
        Candidate(RagEvidenceMetadata metadata, String text, String snippetHash) {
            this(metadata, text, snippetHash, false);
        }
    }
}
