package com.example.lms.debug;

import com.example.lms.agent.context.AgentDbContextProperties;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;

/**
 * 채팅/디스플레이 세션 종료 시 정제된 디버그 증거 한 건을 날짜별 파일에 append 한다.
 *
 * <p>목적: Grok/Devin/Codex/Cline이 같은 {@code var/debug/chat-session-traces/} 경로만 보고
 * 해당 세션의 모델·파이프라인 경고·Agent DB 상태를 재현할 수 있게 한다.</p>
 *
 * <p>안전 규칙:
 * <ul>
 *   <li>프롬프트/응답 본문, 토큰, API 키 값은 절대 기록하지 않는다.</li>
 *   <li>sessionId/runId는 {@code hash:<sha256-12>} 형태로만 기록한다
 *       (runId는 attach/cancel 권한을 가진 clientToken이므로 원문 저장 금지).</li>
 *   <li>trace 메타는 키 이름과 고정 허용 진단 값만 수집하며 본문 값은 복사하지 않는다.</li>
 *   <li>파일 쓰기 실패는 호출자에게 전파하지 않는다(fail-soft).</li>
 * </ul>
 * </p>
 */
@Component
public class ChatSessionTraceRecorder {

    private static final Logger log = LoggerFactory.getLogger(ChatSessionTraceRecorder.class);
    private static final String SCHEMA = "awx.chat-session-trace.v1";
    private static final Set<String> RELEASE_STATUSES = Set.of(
            "NOT_REQUIRED", "UNVERIFIED", "HOLD", "APPROVE", "REJECT");
    private static final Set<String> RELEASE_REASONS = Set.of(
            "verification_not_required", "verification_unknown_release", "verification_outcome_unknown",
            "verification_accepted", "verification_insufficient", "verification_rejected",
            "verification_state_inconsistent", "verification_unavailable_excerpt", "verification_unavailable_guidance",
            "claim_source_binding_unresolved");
    private static final Set<String> VERIFIER_TERMINAL_STAGES = Set.of(
            "not_run", "draft_presence", "entity_validation", "context_presence", "claim_verification",
            "source_credibility", "meta_check", "fact_classification", "evidence_coverage", "correction");
    private static final Set<String> VERIFIER_TERMINAL_REASONS = Set.of(
            "pass", "corrected", "insufficient", "rejected", "unknown");
    private static final Set<String> VERIFIER_CLASSIFIER_STATUSES = Set.of(
            "PASS", "CORRECTED", "INSUFFICIENT", "UNKNOWN", "not_run");
    private static final Set<String> CLAIM_COVERAGE_STATES = Set.of("complete", "incomplete", "not_run");
    private static final Set<String> VERIFIER_META_STATUSES = Set.of("CONSISTENT", "INSUFFICIENT", "MISMATCH", "malformed");
    private static final Set<String> OFFICIAL_RECOVERY_GATES = Set.of("official_citation_not_required",
            "page_fetch_not_allowed", "high_risk", "source_trust_uncertain", "verifier_degraded",
            "too_few_promoted_sources", "ready");
    private static final int MAX_TRACE_KEYS = 256;
    private static final int MAX_WEB_EVIDENCE_ROWS = 20;
    private static final List<String> WEB_LINEAGE_STAGES = List.of("retrieval", "rerank", "promotionInput");
    private static final Set<String> WEB_LOCATOR_STATES = Set.of(
            "explicit_admitted", "explicit_rejected", "locator_missing", "text_fallback");
    private static final Set<String> WEB_LOCATOR_REJECTIONS = Set.of(
            "unsupported_scheme", "unsupported_host", "routed_fragment", "unsupported_query", "url_too_long", "invalid_uri");
    private static final long MAX_DEDUP_SCAN_BYTES = 512L * 1024L;
    private static final DateTimeFormatter DAY_DIR =
            DateTimeFormatter.ofPattern("yyyyMMdd").withZone(ZoneOffset.UTC);

    private final ObjectMapper mapper = new ObjectMapper();
    private final Object writeMutex = new Object();

    @Value("${abandonware.debug.chat-session-traces.dir:var/debug/chat-session-traces}")
    private String traceDir = "var/debug/chat-session-traces";

    @Value("${abandonware.debug.chat-session-traces.enabled:true}")
    private boolean enabled = true;

    /**
     * AgentDbContextAutoConfiguration은 enabled=true일 때만 로드되므로 빈이 없으면
     * 곧 disabled로 간주한다(UI Debug FX의 Agent DB 상태와 동일 근거).
     */
    @Autowired(required = false)
    private AgentDbContextProperties agentDbContextProperties;

    public ChatSessionTraceRecorder() {
    }

    /** 단위 테스트용: 디렉터리/플래그를 직접 주입한다. */
    ChatSessionTraceRecorder(Path dir, boolean enabled, AgentDbContextProperties props) {
        this.traceDir = Objects.requireNonNull(dir, "dir").toString();
        this.enabled = enabled;
        this.agentDbContextProperties = props;
    }

    /**
     * 세션 종료 레코드 한 건을 append 한다. 동일 recordId가 이미 파일에 있으면
     * 다시 쓰지 않는다(멱등). 절대 예외를 던지지 않는다.
     */
    public void recordTerminal(String surface, Object sessionId, String runToken,
            String requestedModel, String effectiveModel, Boolean ragEnabled,
            String outcome, Map<String, Object> traceMeta) {
        if (!enabled) {
            return;
        }
        try {
            Map<String, Object> meta = traceMeta == null ? Map.of() : traceMeta;
            String sessionHash = sessionId == null ? null
                    : SafeRedactor.hash12(String.valueOf(sessionId));
            String runHash = SafeRedactor.hash12(runToken);
            String recordId = firstNonNull(runHash, sessionHash,
                    SafeRedactor.hash12(UUID.randomUUID().toString()));
            if (recordId == null) {
                return;
            }

            Map<String, Object> record = new LinkedHashMap<>();
            record.put("schema", SCHEMA);
            record.put("ts", Instant.now().toString());
            record.put("sessionId", sessionHash == null ? null : "hash:" + sessionHash);
            record.put("runId", runHash == null ? null : "hash:" + runHash);
            record.put("recordId", recordId);
            boolean isDisplay = "display".equals(surface);
            record.put("surface", isDisplay ? "display" : "chat");
            if (isDisplay) {
                // Display 대화 DB는 별도 read-only 레인 — 라이브 H2 JDBC 금지, 경로 참조만 남긴다.
                record.put("related", Map.of(
                        "metaDisplayDbExport", "var/meta-display-db/export/",
                        "metaDisplayDbExportCli", "scripts/meta_display_db_export.py"));
            }
            record.put("requestedModel", modelLabel(requestedModel));
            record.put("effectiveModel", modelLabel(effectiveModel));
            record.put("baseUrlClass", classifyBaseUrl(
                    meta.get("llm.factory.baseUrlHost"), meta.get("llm.client.modelClass")));
            record.put("ragEnabled", ragEnabled);
            record.put("agentDbContextEnabled",
                    agentDbContextProperties != null && agentDbContextProperties.isEnabled());
            record.put("harmonyWarn", truthy(meta.get("chat.harmony.postprocess.degraded")));
            record.put("harmonyDecision",
                    SafeRedactor.traceLabel(meta.get("chat.harmony.postprocess.decision")));
            record.put("cfvmQueued",
                    truthy(meta.get("traceMemory.cfvm.offered"))
                            || truthy(meta.get("prompt.agentDebugEvidence.traceMemory.cfvmOffered")));
            String outcomeLabel = SafeRedactor.traceLabelOrFallback(outcome, "unknown");
            record.put("outcome", outcomeLabel);
            record.put("errorClass", errorClass(outcomeLabel));
            record.put("releaseStatus", diagnosticLabel(meta.get("finalAnswer.releaseStatus"), RELEASE_STATUSES));
            record.put("releaseReasonCode", diagnosticLabel(meta.get("finalAnswer.releaseReason"), RELEASE_REASONS));
            record.put("terminalStage", diagnosticLabel(meta.get("factVerifier.terminalStage"), VERIFIER_TERMINAL_STAGES));
            record.put("terminalReason", diagnosticLabel(meta.get("factVerifier.terminalReason"), VERIFIER_TERMINAL_REASONS));
            record.put("classifierStatus", diagnosticLabel(meta.get("factVerifier.classifier.status"), VERIFIER_CLASSIFIER_STATUSES));
            record.put("claimSourceCoverage", diagnosticLabel(meta.get("claimVerifier.sourceCoverage"), CLAIM_COVERAGE_STATES));
            record.put("verifierMetaStatus", diagnosticLabel(meta.get("factVerifier.meta.status"), VERIFIER_META_STATUSES));
            record.put("repairEligible", truthy(meta.get("factVerifier.attributedRepair.eligible")));
            record.put("repairAttempted", truthy(meta.get("factVerifier.attributedRepair")));
            record.put("repairAccepted", truthy(meta.get("factVerifier.attributedRepair.accepted")));
            record.put("repairPriorFallback", truthy(meta.get("factVerifier.attributedRepair.priorFallback")));
            record.put("repairGuardBlocked", truthy(meta.get("factVerifier.attributedRepair.guardBlocked")));
            record.put("repairSourceCount", asInt(meta.get("factVerifier.attributedRepair.sourceCount"), 0));
            record.put("officialRecoveryGate", diagnosticLabel(
                    meta.get("factVerifier.attributedRepair.officialRecoveryGate"), OFFICIAL_RECOVERY_GATES));
            record.put("repairSourceFetchObserved", meta.containsKey("factVerifier.sourceFetch.elapsedMs"));
            record.put("repairHydrationAttemptCount", optionalCount(meta.get("factVerifier.attributedRepair.hydrationAttemptCount")));
            record.put("repairHydratedSourceCount", asInt(meta.get("factVerifier.attributedRepair.hydratedSourceCount"), 0));
            record.put("repairHydratedSourceCountObserved", meta.containsKey("factVerifier.attributedRepair.hydratedSourceCount"));
            record.put("repairHydrationAccessStopped", truthy(
                    meta.get("factVerifier.attributedRepair.hydrationStoppedOnAccessFailure")));
            Object judgeUnavailable = meta.get("factVerifier.judgeUnavailable");
            record.put("judgeUnavailable", judgeUnavailable instanceof Boolean ? judgeUnavailable : null);
            record.put("fallbackCount", asInt(meta.get("llm.gateway.fallback.count"), 0));
            if (!isDisplay) {
                recordWebEvidenceAttribution(record, meta);
                recordWebEvidenceLineage(record, meta);
            }
            record.put("traceKeys", sanitizedTraceKeys(meta));

            append(recordId, sessionHash, record);
        } catch (Throwable t) {
            log.debug("chat session trace skipped: errorHash={} errorLength={}",
                    SafeRedactor.hashValue(String.valueOf(t)), String.valueOf(t).length());
        }
    }

    private static void recordWebEvidenceAttribution(Map<String, Object> record, Map<String, Object> meta) {
        if (meta.get("requestId") instanceof String requestId && !requestId.isBlank() && requestId.length() <= 128) {
            record.put("requestIdHash", SafeRedactor.hashValueOrPreserve(requestId));
        }
        if (!(meta.get("rag.evidence.candidates") instanceof List<?> candidates)) {
            return;
        }
        Set<WebEvidenceKey> promoted = new HashSet<>();
        boolean promotionComplete = false;
        if (meta.get("rag.evidence.public") instanceof List<?> publicRows) {
            promotionComplete = true;
            int webRows = 0;
            for (Object value : publicRows) {
                WebEvidenceKey key = WebEvidenceKey.from(value);
                if (key == null) continue;
                if (++webRows > MAX_WEB_EVIDENCE_ROWS) {
                    promotionComplete = false;
                    record.put("webEvidencePromotionTruncated", true);
                    break;
                }
                promoted.add(key);
            }
        }
        List<Map<String, Object>> rows = new ArrayList<>();
        for (Object value : candidates) {
            WebEvidenceKey key = WebEvidenceKey.from(value);
            if (key == null) continue;
            if (rows.size() == MAX_WEB_EVIDENCE_ROWS) {
                record.put("webEvidenceAttributionTruncated", true);
                break;
            }
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("marker", key.marker());
            if (key.sourceHash() != null) row.put("sourceHash", key.sourceHash());
            if (((Map<?, ?>) value).get("snippetHash") instanceof String hash && hash.matches("[0-9a-f]{12}")) {
                row.put("snippetHash", hash);
            }
            if (key.sourceHash() != null) {
                if (promoted.contains(key)) {
                    row.put("promoted", true);
                } else if (promotionComplete && !promoted.contains(new WebEvidenceKey(key.marker(), null))) {
                    row.put("promoted", false);
                }
            }
            rows.add(row);
        }
        record.put("webEvidenceAttributionScope", "latest_promotion_snapshot");
        record.put("webEvidenceAttribution", rows);
    }

    private static void recordWebEvidenceLineage(Map<String, Object> record, Map<String, Object> meta) {
        Map<String, Object> stages = new LinkedHashMap<>();
        for (String stage : WEB_LINEAGE_STAGES) {
            if (!(meta.get("rag.evidence.webLineage." + stage) instanceof List<?> input)) continue;
            List<Map<String, Object>> rows = new ArrayList<>();
            for (Object item : input.subList(0, Math.min(input.size(), MAX_WEB_EVIDENCE_ROWS))) {
                if (!(item instanceof Map<?, ?> candidate) || !(candidate.get("rank") instanceof Integer rank)
                        || rank < 1 || rank > MAX_WEB_EVIDENCE_ROWS
                        || !(candidate.get("locatorState") instanceof String state)
                        || !WEB_LOCATOR_STATES.contains(state)) continue;
                Map<String, Object> row = new LinkedHashMap<>();
                for (String key : List.of("snippetHash", "sourceHash", "locatorInputHash")) {
                    if (candidate.get(key) instanceof String hash && hash.matches("[0-9a-f]{12}")) row.put(key, hash);
                }
                if (!row.containsKey("snippetHash")) continue;
                row.put("rank", rank);
                row.put("locatorState", state);
                if ("explicit_rejected".equals(state) && candidate.get("locatorRejection") instanceof String reason
                        && WEB_LOCATOR_REJECTIONS.contains(reason)) row.put("locatorRejection", reason);
                rows.add(row);
            }
            stages.put(stage, rows);
        }
        if (!stages.isEmpty()) record.put("webEvidenceLineage", stages);
    }

    private record WebEvidenceKey(String marker, String sourceHash) {
        static WebEvidenceKey from(Object value) {
            if (!(value instanceof Map<?, ?> row) || !"WEB".equals(row.get("kind"))
                    || !(row.get("marker") instanceof String marker) || !marker.matches("W[1-9][0-9]{0,3}")) {
                return null;
            }
            String sourceHash = null;
            if (row.get("source") instanceof String source && source.length() <= 1000
                    && (source.startsWith("https://") || source.startsWith("http://"))) {
                sourceHash = SafeRedactor.hash12(source);
            }
            return new WebEvidenceKey(marker, sourceHash);
        }
    }

    /** recordId 기준 멱등 append. 파일이 이미 해당 recordId를 포함하면 쓰지 않는다. */
    private void append(String recordId, String sessionHash, Map<String, Object> record)
            throws Exception {
        String stem = (sessionHash != null ? "s-" + sessionHash : "r-" + recordId);
        Path file = Path.of(traceDir, DAY_DIR.format(Instant.now()), stem + ".json");
        String line = mapper.writeValueAsString(record);
        synchronized (writeMutex) {
            if (Files.isRegularFile(file) && Files.size(file) <= MAX_DEDUP_SCAN_BYTES
                    && Files.readString(file, StandardCharsets.UTF_8)
                            .contains("\"recordId\":\"" + recordId + "\"")) {
                return;
            }
            Files.createDirectories(file.getParent());
            Files.writeString(file, line + "\n", StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        }
    }

    private static String diagnosticLabel(Object value, Set<String> allowed) {
        return value instanceof String label && allowed.contains(label) ? SafeRedactor.traceLabel(label) : null;
    }

    private static String errorClass(String outcome) {
        if (outcome == null) {
            return "error";
        }
        String o = outcome.toLowerCase(Locale.ROOT);
        if (o.contains("cancel")) {
            return "cancelled";
        }
        if (o.contains("error") || o.contains("fail") || o.contains("exception")) {
            return "error";
        }
        return "none";
    }

    private static String classifyBaseUrl(Object hostValue, Object modelClassValue) {
        if (hostValue == null) {
            return classifyModelClass(modelClassValue);
        }
        String host = String.valueOf(hostValue).trim().toLowerCase(Locale.ROOT);
        if (host.isEmpty() || !host.matches("[a-z0-9.\\[\\]\\-:]{1,120}")) {
            return "unknown";
        }
        if (host.equals("localhost") || host.endsWith(".localhost")
                || host.startsWith("127.") || host.equals("::1") || host.equals("[::1]")
                || host.equals("0.0.0.0")) {
            return "local";
        }
        if (host.startsWith("10.") || host.startsWith("192.168.")
                || host.matches("172\\.(1[6-9]|2[0-9]|3[01])\\..*")
                || host.startsWith("169.254.") || host.startsWith("fe80")
                || host.endsWith(".local") || host.endsWith(".lan")) {
            return "private-lan";
        }
        return "remote";
    }

    /** 호스트 키가 없을 때 모델 클래스명으로 로컬/원격을 추정한다. */
    private static String classifyModelClass(Object modelClassValue) {
        if (modelClassValue == null) {
            return "unknown";
        }
        String cls = String.valueOf(modelClassValue).trim().toLowerCase(Locale.ROOT);
        if (cls.isEmpty() || !cls.matches("[a-z0-9_.:\\-]{1,160}")) {
            return "unknown";
        }
        if (cls.contains("ollama") || cls.contains("local")) {
            return "local";
        }
        if (cls.contains("openai")) {
            return "remote";
        }
        return "unknown";
    }

    /**
     * 모델명은 비밀이 아니며 UI Debug FX가 원문을 보여주므로 {@code provider/model}의
     * {@code /}를 구분자로 유지한다. 세그먼트마다 SafeRedactor 규칙을 적용해
     * 비밀 패턴/비정상 입력은 여전히 해시된다.
     */
    private static String modelLabel(Object value) {
        if (value == null) {
            return null;
        }
        String text = String.valueOf(value).trim().replaceAll("[\\r\\n\\t]+", " ");
        if (text.isBlank()) {
            return "";
        }
        String[] parts = text.split("/", -1);
        if (parts.length > 4) {
            return SafeRedactor.traceLabel(text);
        }
        StringBuilder sb = new StringBuilder(text.length());
        for (int i = 0; i < parts.length; i++) {
            if (i > 0) {
                sb.append('/');
            }
            String seg = SafeRedactor.traceLabel(parts[i]);
            if (seg != null) {
                sb.append(seg);
            }
        }
        String out = sb.toString();
        return out.length() > 160 ? out.substring(0, 160) : out;
    }

    private static List<String> sanitizedTraceKeys(Map<String, Object> meta) {
        if (meta.isEmpty()) {
            return List.of();
        }
        List<String> keys = new ArrayList<>(meta.size());
        for (Object key : meta.keySet()) {
            if (key == null) {
                continue;
            }
            String name = String.valueOf(key);
            // 키 이름은 코드 상수이지만 방어적으로 라벨 패턴을 강제한다.
            keys.add(name.matches("[A-Za-z0-9_.:\\-]{1,128}")
                    ? name
                    : SafeRedactor.traceLabelOrFallback(name, "field"));
        }
        Collections.sort(keys);
        return keys.size() > MAX_TRACE_KEYS ? keys.subList(0, MAX_TRACE_KEYS) : keys;
    }

    private static boolean truthy(Object value) {
        if (value instanceof Boolean b) {
            return b;
        }
        if (value instanceof Number n) {
            return n.doubleValue() != 0d;
        }
        return value != null && "true".equalsIgnoreCase(String.valueOf(value).trim());
    }

    private static Integer optionalCount(Object value) {
        return value instanceof Number number ? Math.max(0, number.intValue()) : null;
    }

    private static int asInt(Object value, int fallback) {
        if (value instanceof Number n) {
            return n.intValue();
        }
        if (value != null) {
            try {
                return Integer.parseInt(String.valueOf(value).trim());
            } catch (NumberFormatException ignore) {
                return fallback;
            }
        }
        return fallback;
    }

    private static String firstNonNull(String... values) {
        for (String v : values) {
            if (v != null) {
                return v;
            }
        }
        return null;
    }
}
