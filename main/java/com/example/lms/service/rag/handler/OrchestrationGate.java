package com.example.lms.service.rag.handler;

import ai.abandonware.nova.orch.failpattern.FailurePatternOrchestrator;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.QueryUtils;
import dev.langchain4j.rag.query.Query;

import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Fixed-chain(SELF_ASK → ANALYZE → WEB → VECTOR) 경로에서도
 * ChatWorkflow가 주입한 OrchestrationHints/metaHints 를 실행 제어로 반영하기 위한 게이트.
 *
 * <p>
 * 목적:
 * - STRIKE/COMPRESSION/BYPASS, Nightmare/AuxDown 상황에서 "비싼 단계"를 조기 스킵하여
 *   연쇄 타임아웃/Blank/Fallback 가능성을 낮춘다.
 * - FailurePatternOrchestrator(쿨다운) 신호를 fixed-chain에도 적용한다.
 * </p>
 */
public final class OrchestrationGate {

    private final FailurePatternOrchestrator failurePatterns;

    public OrchestrationGate(FailurePatternOrchestrator failurePatterns) {
        this.failurePatterns = failurePatterns;
    }

    /** Self-Ask(LLM + Web) 단계는 aux 상태/strike/compression에서 우선적으로 차단한다. */
    public boolean allowSelfAsk(Query q) {
        Map<String, Object> md = q == null ? Map.of() : QueryUtils.metadata(q);
        if ("STRIKE".equals(md.get("executionMode"))) return false;
        if (!metaBool(md, "enableSelfAsk", true)) {
            return false;
        }
        boolean forced = metaBool(md, "forceSelfAsk", false)
                || "SELF_ASK".equalsIgnoreCase(String.valueOf(md.getOrDefault("executionMode", "")));
        boolean conflictedOrRisky = hasConflictOrAmbiguity(md);
        if (!forced && !conflictedOrRisky && !metaBool(md, "selfAskNeeded", true)) {
            TraceStore.put("selfask.exploration.status", "SKIPPED_SUFFICIENT_EVIDENCE");
            return false;
        }
        if (!forced && !conflictedOrRisky && isSimpleQuery(md)) {
            TraceStore.put("selfask.exploration.status", "SKIPPED_CASUAL_OR_SELF_CONTAINED");
            return false;
        }
        if (!forced && !conflictedOrRisky && !hasExplicitComplexity(md)
                && isCasualOrSelfContainedQuery(q == null ? null : q.text(), md)) {
            TraceStore.put("selfask.exploration.status", "SKIPPED_CASUAL_OR_SELF_CONTAINED");
            TraceStore.put("selfask.exploration.axes", "NONE");
            return false;
        }
        // Self-Ask is web-dependent: respect allowWeb/webRateLimited demotions.
        if (!metaBool(md, "allowWeb", true)) {
            return false;
        }
        if (metaBool(md, "webRateLimited", false)) {
            return false;
        }
        if (isAuxSuppressed(md)) {
            return false;
        }
        // Self-Ask는 결과적으로 web까지 동원되는 경우가 많아서, web cooldown이면 스킵
        if (isCoolingDown("web")) {
            return false;
        }
        return true;
    }

    /** Analyze(LLM + Web) 단계는 aux 상태/strike/compression에서 우선적으로 차단한다. */
    public boolean allowAnalyze(Query q) {
        Map<String, Object> md = q == null ? Map.of() : QueryUtils.metadata(q);
        if ("STRIKE".equals(md.get("executionMode"))) return false;
        if (!metaBool(md, "enableAnalyze", true)) {
            return false;
        }
        // Analyze is web-dependent: respect allowWeb/webRateLimited demotions.
        if (!metaBool(md, "allowWeb", true)) {
            return false;
        }
        if (metaBool(md, "webRateLimited", false)) {
            return false;
        }
        if (isAuxSuppressed(md)) {
            return false;
        }
        if (isCoolingDown("web")) {
            return false;
        }
        return true;
    }

    /** Web 단계는 allowWeb=false 또는 webRateLimited/cooldown이면 스킵한다. */
    public boolean allowWeb(Query q) {
        Map<String, Object> md = q == null ? Map.of() : QueryUtils.metadata(q);
        if (!metaBool(md, "allowWeb", true)) {
            return false;
        }
        if (metaBool(md, "webRateLimited", false)) {
            return false;
        }
        if (isCoolingDown("web")) {
            return false;
        }
        return true;
    }

    /** Vector(RAG) 단계는 allowRag=false 또는 vector cooldown이면 스킵한다. */
    public boolean allowVector(Query q) {
        Map<String, Object> md = q == null ? Map.of() : QueryUtils.metadata(q);
        if (!metaBool(md, "allowRag", true)) {
            return false;
        }
        if (isCoolingDown("vector")) {
            return false;
        }
        return true;
    }

    private boolean isCoolingDown(String canonicalSource) {
        try {
            return failurePatterns != null
                    && canonicalSource != null
                    && failurePatterns.isCoolingDown(canonicalSource);
        } catch (Exception e) {
            TraceStore.put("retrieval.handler.suppressed.orchestration.cooldown", true);
            RetrievalHandlerTraceSuppressions.trace("orchestration.cooldown", e);
            return false;
        }
    }

    /**
     * UAW: STRIKE/BYPASS, NightmareMode, AuxDown 시나리오에서
     * Self-Ask/Analyze 같은 "aux-heavy" 단계는 강제로 스킵하여 폭주를 막는다.
     *
     * <p>COMPRESSION은 비용/지연 절감 모드지만, 기능 자체를 끊어버리면
     * (특히 irregularity 기반 compression) 오케스트레이션 단절이 발생할 수 있다.
     * 따라서 COMPRESSION은 여기서 "전면 차단" 조건으로 취급하지 않고,
     * 각 단계(hints)에서 선택적으로 줄이는 방식으로 처리한다.
     */
    private static boolean isAuxSuppressed(Map<String, Object> md) {
        if (md == null || md.isEmpty()) {
            return false;
        }
        // explicit flags
        if (metaBool(md, "nightmareMode", false))
            return true;
        if (metaBool(md, "auxLlmDown", false))
            return true;
        if (metaBool(md, "auxDegraded", false))
            return true;
        if (metaBool(md, "auxHardDown", false))
            return true;

        // orchestration modes
        if (metaBool(md, "strikeMode", false))
            return true;
        // BYPASS는 LLM 생성만 우회하는 개념이지만, Self-Ask/Analyze는 LLM 의존도가 높아서 스킵
        if (metaBool(md, "bypassMode", false))
            return true;

        return false;
    }

    private static boolean hasConflictOrAmbiguity(Map<String, Object> md) {
        if (md == null || md.isEmpty()) {
            return false;
        }
        return metaBool(md, "ambiguous", false)
                || metaBool(md, "multiHop", false)
                || metaBool(md, "contradiction", false);
    }

    private static boolean hasExplicitComplexity(Map<String, Object> md) {
        if (md == null || md.isEmpty()) return false;
        Object raw = md.get("complexity");
        if (raw == null) raw = md.get("queryComplexity");
        return raw != null && !String.valueOf(raw).isBlank();
    }

    private static final Set<String> CASUAL_COURTESY_TOKENS = Set.of(
            "안녕", "안녕하세요", "반가워", "반갑습니다", "감사", "감사합니다", "고마워", "고맙습니다",
            "수고", "수고해", "수고하세요", "수고하셨습니다", "좋은", "하루", "되세요", "보내세요", "오늘도",
            "네", "응", "알겠어", "알겠습니다", "확인했습니다",
            "hello", "hi", "hey", "thanks", "thank", "you", "thankyou",
            "good", "morning", "afternoon", "evening", "goodmorning", "goodevening", "bye");

    public static boolean isCasualOrSelfContainedQuery(String rawText, Map<String, Object> md) {
        if (rawText == null) return true;
        String text = rawText.strip();
        if (text.isEmpty()) return true;
        String mode = md == null ? "" : String.valueOf(md.getOrDefault("searchMode", "")).trim();
        if ("ON".equalsIgnoreCase(mode)) return false;
        String lower = text.toLowerCase(Locale.ROOT);
        if (lower.matches("(?s).*https?://.*")) {
            return false;
        }
        int colonIdx = lower.indexOf(':');
        String instructionHead = colonIdx > 0 ? lower.substring(0, colonIdx) : lower;
        boolean transformOnly = (instructionHead.matches("(?s)^(다음|아래|위|이)\\s*(문장|글|텍스트|내용|단락)[을를의]?\\s*.*(번역|다듬|교정|요약|정리).*")
                || instructionHead.matches("(?s)^(translate|summarize|proofread|paraphrase|rewrite)\\s+(the\\s+following|this\\s+sentence|this\\s+paragraph)\\b.*"))
                && !instructionHead.matches("(?s).*(최신|최근|가격|요금|릴리스|버전|공식|출처|근거|비교|반례|모순|충돌|latest|price|pricing|official|source|citation|compare|versus|\\bvs\\b).*");
        if (transformOnly) {
            return true;
        }
        if (lower.matches("(?s).*(최신|최근|현재|오늘|올해|가격|요금|릴리스|버전|공식|출처|근거|비교|반례|모순|충돌|latest|current|recent|today|price|pricing|official|source|citation|compare|versus|\\bvs\\b).*")) {
            return false;
        }
        String[] tokens = lower.split("[\\p{Punct}\\s]+");
        int count = 0;
        for (String tok : tokens) {
            if (tok == null || tok.isEmpty()) continue;
            count++;
            if (count > 8 || !CASUAL_COURTESY_TOKENS.contains(tok)) {
                return false;
            }
        }
        return count > 0;
    }

    private static boolean isSimpleQuery(Map<String, Object> md) {
        if (md == null || md.isEmpty()) {
            return false;
        }
        Object rawComplexity = md.get("complexity");
        if (rawComplexity == null) {
            rawComplexity = md.get("queryComplexity");
        }
        if (rawComplexity == null) {
            return false;
        }
        return "SIMPLE".equalsIgnoreCase(String.valueOf(rawComplexity).trim());
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> toMap(Object meta) {
        if (meta == null) {
            return Map.of();
        }

        // LangChain4j 1.0.x: rag.query.Metadata → chatMemoryId 및 asMap 지원
        if (meta instanceof dev.langchain4j.rag.query.Metadata m) {
            Map<String, Object> out = new HashMap<>();
            try {
                Map<String, Object> inner = QueryUtils.metadata(m);
                if (inner != null) {
                    out.putAll(inner);
                }
            } catch (Exception e) {
                TraceStore.put("retrieval.handler.suppressed.orchestration.metadata", true);
                RetrievalHandlerTraceSuppressions.trace("orchestration.metadata", e);
            }

            Object sid = null;
            try {
                sid = m.chatMemoryId();
            } catch (Exception e) {
                TraceStore.put("retrieval.handler.suppressed.orchestration.sessionId", true);
                RetrievalHandlerTraceSuppressions.trace("orchestration.sessionId", e);
                sid = null;
            }
            if (sid != null) {
                out.put(com.example.lms.service.rag.LangChainRAGService.META_SID, sid);
            }
            return out;
        }

        if (meta instanceof Map<?, ?> raw) {
            Map<String, Object> out = new HashMap<>();
            for (Map.Entry<?, ?> e : raw.entrySet()) {
                Object k = e.getKey();
                if (k != null) {
                    out.put(k.toString(), e.getValue());
                }
            }
            return out;
        }

        return Map.of();
    }

    private static boolean metaBool(Map<String, Object> md, String key, boolean defaultValue) {
        if (md == null || md.isEmpty() || key == null || key.isBlank()) {
            return defaultValue;
        }
        Object v = md.get(key);
        if (v == null) {
            return defaultValue;
        }
        if (v instanceof Boolean b) {
            return b;
        }
        String s = String.valueOf(v).trim().toLowerCase(Locale.ROOT);
        if (s.isEmpty()) {
            return defaultValue;
        }
        if ("true".equals(s) || "1".equals(s) || "yes".equals(s) || "y".equals(s)) {
            return true;
        }
        if ("false".equals(s) || "0".equals(s) || "no".equals(s) || "n".equals(s)) {
            return false;
        }
        return defaultValue;
    }
}
