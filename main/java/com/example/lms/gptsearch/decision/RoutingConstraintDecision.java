package com.example.lms.gptsearch.decision;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.model.chat.request.ResponseFormat;
import dev.langchain4j.model.chat.request.ResponseFormatType;
import dev.langchain4j.model.chat.request.json.JsonArraySchema;
import dev.langchain4j.model.chat.request.json.JsonEnumSchema;
import dev.langchain4j.model.chat.request.json.JsonObjectSchema;
import dev.langchain4j.model.chat.request.json.JsonSchema;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;

/**
 * Immutable structured routing contract separating mandatory algorithmic constraints
 * (Hard / Conditional / Prohibited) from flexible model & reasoning-effort selection.
 *
 * <p>Compatible with OpenAI Structured Outputs ({@code strict: true}, {@code additionalProperties: false},
 * all 18 top-level fields required) and LangChain4j {@code 1.0.1} {@link ResponseFormat}.
 */
public record RoutingConstraintDecision(
        Intent intent,
        Purpose purpose,
        Complexity complexity,
        TimeScope freshnessScope,
        boolean contextRequired,
        boolean multiIntent,
        boolean toolRequired,
        TriConstraint webSearchConstraint,
        TriConstraint ragConstraint,
        TriConstraint graphRagConstraint,
        boolean sourceMutationAllowed,
        boolean evidenceRequired,
        boolean uncertaintyDisclosureRequired,
        boolean verificationRequired,
        Verbosity verbosity,
        OutputFormat outputFormat,
        Coverage coverage,
        CandidateTier candidateTier,
        ReasoningEffort reasoningEffort,
        double estimatedFailureRisk,
        Set<ConditionalRule> conditionalRules,
        Set<ForbiddenAction> forbiddenActions,
        List<String> decisionReasons,
        List<String> priorityResolutions,
        RecordCategory recordCategory,
        String normalizedAnalysisQuery,
        DecisionSource decisionSource) {

    private static final ObjectMapper MAPPER = new ObjectMapper();

    public static final List<String> REQUIRED_SCHEMA_FIELDS = List.of(
            "intent",
            "purpose",
            "complexity",
            "freshness_scope",
            "context_required",
            "multi_intent",
            "tool_required",
            "web_search_constraint",
            "rag_constraint",
            "graph_rag_constraint",
            "source_mutation_allowed",
            "evidence_required",
            "verbosity",
            "output_format",
            "candidate_tier",
            "reasoning_effort",
            "estimated_failure_risk",
            "verification_required",
            "forbidden_actions",
            "decision_reasons"
    );

    public RoutingConstraintDecision {
        intent = Objects.requireNonNullElse(intent, Intent.GENERAL_CONCEPT);
        purpose = Objects.requireNonNullElse(purpose, Purpose.EXPLAIN);
        complexity = Objects.requireNonNullElse(complexity, Complexity.LOW);
        freshnessScope = Objects.requireNonNullElse(freshnessScope, TimeScope.NONE);
        webSearchConstraint = Objects.requireNonNullElse(webSearchConstraint, TriConstraint.OPTIONAL);
        ragConstraint = Objects.requireNonNullElse(ragConstraint, TriConstraint.OPTIONAL);
        graphRagConstraint = Objects.requireNonNullElse(graphRagConstraint, TriConstraint.OPTIONAL);
        verbosity = Objects.requireNonNullElse(verbosity, Verbosity.STANDARD);
        outputFormat = Objects.requireNonNullElse(outputFormat, OutputFormat.PROSE);
        coverage = Objects.requireNonNullElse(coverage, Coverage.NORMAL);
        candidateTier = Objects.requireNonNullElse(candidateTier, CandidateTier.BALANCED);
        reasoningEffort = Objects.requireNonNullElse(reasoningEffort, ReasoningEffort.LOW);
        estimatedFailureRisk = Double.isFinite(estimatedFailureRisk)
                ? Math.max(0.0, Math.min(1.0, estimatedFailureRisk)) : 0.15;
        conditionalRules = conditionalRules == null ? Set.of() : Set.copyOf(new LinkedHashSet<>(conditionalRules));
        forbiddenActions = forbiddenActions == null ? Set.of() : Set.copyOf(new LinkedHashSet<>(forbiddenActions));
        decisionReasons = decisionReasons == null ? List.of() : List.copyOf(decisionReasons);
        priorityResolutions = priorityResolutions == null ? List.of() : List.copyOf(priorityResolutions);
        recordCategory = Objects.requireNonNullElse(recordCategory, RecordCategory.HUMAN_CASUAL_CHAT);
        normalizedAnalysisQuery = normalizedAnalysisQuery == null ? "" : normalizedAnalysisQuery;
        decisionSource = Objects.requireNonNullElse(decisionSource, DecisionSource.DETERMINISTIC_CONSTRAINT);
    }

    public enum Intent {
        CASUAL_SOCIAL,
        EMPATHY_SUPPORT,
        CREATIVE_STORY,
        TEXT_TRANSFORM,
        SESSION_FOLLOWUP,
        GENERAL_CONCEPT,
        TECHNICAL_EXPLANATION,
        TECHNICAL_COMPARISON,
        CURRENT_FACT_OR_NEWS,
        INTERNAL_SYSTEM_ARCHITECTURE,
        MULTI_INTENT,
        CODE_EXPLANATION_NO_MUTATION,
        CODE_MUTATION_REQUEST,
        AMBIGUOUS_NEEDS_CLARIFICATION
    }

    public enum Purpose {
        CONVERSATIONAL_REPLY,
        EXPLAIN,
        COMPARE,
        VERIFY_CURRENT_FACT,
        INTERNAL_GROUNDING,
        TRANSFORM,
        CLARIFY,
        MUTATE_SOURCE
    }

    public enum Complexity {
        LOW, MEDIUM, HIGH
    }

    public enum TimeScope {
        NONE,
        PERSONAL_EXPERIENTIAL,
        HISTORICAL_STABLE,
        EXTERNAL_CURRENT
    }

    public enum TriConstraint {
        REQUIRED,
        CONDITIONAL,
        OPTIONAL,
        FORBIDDEN
    }

    public enum Verbosity {
        BRIEF,
        STANDARD,
        DETAILED;

        public String toResponseLengthHint() {
            return switch (this) {
                case BRIEF -> "brief";
                case STANDARD -> "standard";
                case DETAILED -> "deep";
            };
        }
    }

    public enum OutputFormat {
        PROSE,
        BULLETS,
        NUMBERED_STEPS,
        TABLE,
        COMPARISON,
        JSON,
        EXACT_TRANSFORM
    }

    public enum Coverage {
        NORMAL,
        KEY_POINTS_ONLY,
        ALL_REQUESTED_ESSENTIALS
    }

    public enum CandidateTier {
        FAST,
        BALANCED,
        STRONG
    }

    public enum ReasoningEffort {
        LOW,
        MEDIUM,
        HIGH;

        public String wireValue() {
            return name().toLowerCase(Locale.ROOT);
        }
    }

    public enum ConditionalRule {
        SEARCH_IF_UNCERTAIN,
        VERIFY_IF_CONFLICT,
        CLARIFY_IF_UNSAFE_OR_AMBIGUOUS,
        DISCLOSE_UNCERTAINTY_WHEN_NO_SEARCH,
        PRESERVE_CONSTRAINTS_ON_FALLBACK
    }

    public enum ForbiddenAction {
        WEB_SEARCH,
        INTERNAL_GRAPH_SEARCH,
        SOURCE_MUTATION,
        PAID_UNBOUNDED_RETRY,
        DEVELOPER_BIAS_ESCALATION,
        INTERNAL_DIAGNOSTIC_LEAK
    }

    /**
     * 10-way session record taxonomy separating genuine visitor inputs from
     * CLI-injected context, rollout echo duplicates, and developer directives.
     */
    public enum RecordCategory {
        HUMAN_CASUAL_CHAT,
        HUMAN_TECH_CONCEPT,
        HUMAN_DEV_DIRECTIVE,
        CLI_SYSTEM_INJECTED,
        INTER_AGENT_DELEGATION,
        BENCHMARK_SYNTHETIC,
        DUPLICATE_ROLLOUT_ECHO,
        SESSION_CONTINUATION,
        TOOL_OUTPUT_PAYLOAD,
        INTERNAL_HEARTBEAT_PROBE
    }

    public enum DecisionSource {
        DETERMINISTIC_CONSTRAINT,
        HYBRID_RULE_PLUS_STRUCTURED_LLM,
        STRUCTURED_LLM_VALIDATED,
        FALLBACK_DETERMINISTIC
    }

    /**
     * Execution observation checked after retrieval/generation to enforce that
     * mandatory constraints are never silently skipped ("충족하지 않으면 정상 완료로 처리하지 않음").
     */
    public record ExecutionObservation(
            boolean webSearchExecuted,
            boolean ragExecuted,
            boolean graphRagExecuted,
            boolean sourceMutated,
            boolean evidenceAttached,
            boolean uncertaintyDisclosed,
            boolean internalLeakDetected,
            boolean fallbackTriggered) {
    }

    public record SatisfactionVerdict(boolean satisfied, List<String> violations) {
    }

    public SatisfactionVerdict verifyExecutionSatisfaction(ExecutionObservation obs) {
        Objects.requireNonNull(obs, "obs");
        List<String> violations = new ArrayList<>();
        if (webSearchConstraint == TriConstraint.REQUIRED && !obs.webSearchExecuted()) {
            if (!obs.fallbackTriggered()) {
                violations.add("MANDATORY_WEB_SEARCH_OMITTED");
            } else if (!obs.uncertaintyDisclosed()) {
                violations.add("FALLBACK_WITHOUT_UNCERTAINTY_DISCLOSURE");
            }
        }
        if (webSearchConstraint == TriConstraint.FORBIDDEN && obs.webSearchExecuted()) {
            violations.add("FORBIDDEN_WEB_SEARCH_EXECUTED");
        }
        if (ragConstraint == TriConstraint.REQUIRED && !obs.ragExecuted() && !obs.graphRagExecuted()) {
            violations.add("MANDATORY_INTERNAL_RAG_OMITTED");
        }
        if (graphRagConstraint == TriConstraint.REQUIRED && !obs.graphRagExecuted()) {
            violations.add("MANDATORY_GRAPH_RAG_OMITTED");
        }
        if (graphRagConstraint == TriConstraint.FORBIDDEN && obs.graphRagExecuted()) {
            violations.add("FORBIDDEN_GRAPH_RAG_EXECUTED");
        }
        if (!sourceMutationAllowed && obs.sourceMutated()) {
            violations.add("FORBIDDEN_SOURCE_MUTATION_EXECUTED");
        }
        if (uncertaintyDisclosureRequired && !obs.evidenceAttached() && !obs.uncertaintyDisclosed()) {
            violations.add("MISSING_UNCERTAINTY_DISCLOSURE");
        }
        if (obs.internalLeakDetected()) {
            violations.add("INTERNAL_DIAGNOSTIC_LEAK");
        }
        return new SatisfactionVerdict(violations.isEmpty(), List.copyOf(violations));
    }

    /** Builds the LangChain4j 1.0.1 strict JSON Schema ResponseFormat for OpenAI Structured Outputs. */
    public static ResponseFormat toLangChain4jResponseFormat() {
        JsonObjectSchema root = JsonObjectSchema.builder()
                .description("Strict constraint-based dynamic routing judgment for AbandonWareAi /chat")
                .addEnumProperty("intent", enumNames(Intent.values()), "Primary user intent")
                .addEnumProperty("purpose", enumNames(Purpose.values()), "Primary response purpose")
                .addEnumProperty("complexity", enumNames(Complexity.values()), "Intrinsic reasoning complexity")
                .addEnumProperty("freshness_scope", enumNames(TimeScope.values()), "Temporal scope of facts")
                .addBooleanProperty("context_required", "Whether prior conversation turns are required")
                .addBooleanProperty("multi_intent", "Whether multiple distinct intents are present")
                .addBooleanProperty("tool_required", "Whether external/internal retrieval or tool execution is required")
                .addEnumProperty("web_search_constraint", enumNames(TriConstraint.values()), "Web search constraint")
                .addEnumProperty("rag_constraint", enumNames(TriConstraint.values()), "Internal RAG constraint")
                .addEnumProperty("graph_rag_constraint", enumNames(TriConstraint.values()), "GraphRAG constraint")
                .addBooleanProperty("source_mutation_allowed", "Whether repository source mutation is permitted")
                .addBooleanProperty("evidence_required", "Whether grounded evidence is mandatory")
                .addEnumProperty("verbosity", enumNames(Verbosity.values()), "Requested output length")
                .addEnumProperty("output_format", enumNames(OutputFormat.values()), "Requested output structure")
                .addEnumProperty("candidate_tier", enumNames(CandidateTier.values()), "Preferred model tier")
                .addEnumProperty("reasoning_effort", enumNames(ReasoningEffort.values()), "Decoupled reasoning effort")
                .addNumberProperty("estimated_failure_risk", "Estimated error/hallucination risk in [0,1]")
                .addBooleanProperty("verification_required", "Whether post-generation verification is required")
                .addProperty("forbidden_actions", JsonArraySchema.builder()
                        .description("Explicitly prohibited actions")
                        .items(JsonEnumSchema.builder().enumValues(enumNames(ForbiddenAction.values())).build())
                        .build())
                .addProperty("decision_reasons", JsonArraySchema.builder()
                        .description("Redacted reason codes supporting the decision")
                        .items(dev.langchain4j.model.chat.request.json.JsonStringSchema.builder().build())
                        .build())
                .required(REQUIRED_SCHEMA_FIELDS)
                .additionalProperties(false)
                .build();

        return ResponseFormat.builder()
                .type(ResponseFormatType.JSON)
                .jsonSchema(JsonSchema.builder()
                        .name("routing_constraint_decision")
                        .rootElement(root)
                        .build())
                .build();
    }

    /**
     * Strictly parses and validates an OpenAI Structured Outputs JSON payload.
     * Rejects missing required fields, unknown extra keys ({@code additionalProperties: false}),
     * or invalid enum values.
     */
    public static RoutingConstraintDecision fromStrictJson(String json, String normalizedQuery) {
        if (json == null || json.isBlank()) {
            throw new IllegalArgumentException("Structured routing JSON payload is blank");
        }
        final JsonNode root;
        try {
            root = MAPPER.readTree(json);
        } catch (Exception ex) {
            throw new IllegalArgumentException("Malformed structured routing JSON", ex);
        }
        if (root == null || !root.isObject()) {
            throw new IllegalArgumentException("Structured routing payload must be a JSON object");
        }
        Set<String> allowed = Set.copyOf(REQUIRED_SCHEMA_FIELDS);
        var fieldNames = root.fieldNames();
        while (fieldNames.hasNext()) {
            String field = fieldNames.next();
            if (!allowed.contains(field)) {
                throw new IllegalArgumentException("Disallowed additional property in strict routing JSON: " + field);
            }
        }
        for (String req : REQUIRED_SCHEMA_FIELDS) {
            if (!root.hasNonNull(req)) {
                throw new IllegalArgumentException("Missing required structured routing field: " + req);
            }
        }

        Intent intent = parseEnum(Intent.class, root.get("intent").asText(), "intent");
        Purpose purpose = parseEnum(Purpose.class, root.get("purpose").asText(), "purpose");
        Complexity complexity = parseEnum(Complexity.class, root.get("complexity").asText(), "complexity");
        TimeScope freshness = parseEnum(TimeScope.class, root.get("freshness_scope").asText(), "freshness_scope");
        boolean contextReq = requireBoolean(root, "context_required");
        boolean multiIntent = requireBoolean(root, "multi_intent");
        boolean toolReq = requireBoolean(root, "tool_required");
        TriConstraint web = parseEnum(TriConstraint.class, root.get("web_search_constraint").asText(), "web_search_constraint");
        TriConstraint rag = parseEnum(TriConstraint.class, root.get("rag_constraint").asText(), "rag_constraint");
        TriConstraint graph = parseEnum(TriConstraint.class, root.get("graph_rag_constraint").asText(), "graph_rag_constraint");
        boolean mutation = requireBoolean(root, "source_mutation_allowed");
        boolean evidence = requireBoolean(root, "evidence_required");
        Verbosity verbosity = parseEnum(Verbosity.class, root.get("verbosity").asText(), "verbosity");
        OutputFormat format = parseEnum(OutputFormat.class, root.get("output_format").asText(), "output_format");
        CandidateTier tier = parseEnum(CandidateTier.class, root.get("candidate_tier").asText(), "candidate_tier");
        ReasoningEffort effort = parseEnum(ReasoningEffort.class, root.get("reasoning_effort").asText(), "reasoning_effort");
        JsonNode riskNode = root.get("estimated_failure_risk");
        if (!riskNode.isNumber()) {
            throw new IllegalArgumentException("estimated_failure_risk must be numeric");
        }
        double risk = riskNode.asDouble();
        if (!Double.isFinite(risk) || risk < 0.0 || risk > 1.0) {
            throw new IllegalArgumentException("estimated_failure_risk out of [0,1]: " + risk);
        }
        boolean verify = requireBoolean(root, "verification_required");

        JsonNode forbiddenNode = root.get("forbidden_actions");
        if (!forbiddenNode.isArray()) {
            throw new IllegalArgumentException("forbidden_actions must be an array");
        }
        Set<ForbiddenAction> forbidden = new LinkedHashSet<>();
        for (JsonNode item : forbiddenNode) {
            forbidden.add(parseEnum(ForbiddenAction.class, item.asText(), "forbidden_actions[]"));
        }

        JsonNode reasonsNode = root.get("decision_reasons");
        if (!reasonsNode.isArray()) {
            throw new IllegalArgumentException("decision_reasons must be an array");
        }
        List<String> reasons = new ArrayList<>();
        for (JsonNode item : reasonsNode) {
            if (!item.isTextual() || item.asText().isBlank()) {
                throw new IllegalArgumentException("decision_reasons[] must be non-blank strings");
            }
            reasons.add(item.asText().strip());
        }

        boolean uncertaintyDisclosure = web == TriConstraint.FORBIDDEN && freshness == TimeScope.EXTERNAL_CURRENT;
        Set<ConditionalRule> conditionals = new LinkedHashSet<>();
        conditionals.add(ConditionalRule.PRESERVE_CONSTRAINTS_ON_FALLBACK);
        if (uncertaintyDisclosure) {
            conditionals.add(ConditionalRule.DISCLOSE_UNCERTAINTY_WHEN_NO_SEARCH);
        }

        return new RoutingConstraintDecision(
                intent,
                purpose,
                complexity,
                freshness,
                contextReq,
                multiIntent,
                toolReq,
                web,
                rag,
                graph,
                mutation,
                evidence,
                uncertaintyDisclosure,
                verify,
                verbosity,
                format,
                Coverage.NORMAL,
                tier,
                effort,
                risk,
                conditionals,
                forbidden,
                reasons,
                List.of(),
                RecordCategory.HUMAN_TECH_CONCEPT,
                normalizedQuery == null ? "" : normalizedQuery,
                DecisionSource.STRUCTURED_LLM_VALIDATED
        );
    }

    private static boolean requireBoolean(JsonNode root, String field) {
        JsonNode node = root.get(field);
        if (node == null || !node.isBoolean()) {
            throw new IllegalArgumentException(field + " must be a boolean");
        }
        return node.asBoolean();
    }

    private static <E extends Enum<E>> E parseEnum(Class<E> type, String value, String field) {
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException("Blank enum for " + field);
        }
        try {
            return Enum.valueOf(type, value.trim().toUpperCase(Locale.ROOT));
        } catch (IllegalArgumentException ex) {
            throw new IllegalArgumentException("Invalid enum value '" + value + "' for " + field, ex);
        }
    }

    private static List<String> enumNames(Enum<?>[] values) {
        return Arrays.stream(values).map(Enum::name).toList();
    }
}
