package com.example.lms.service.guard;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.List;
import java.util.regex.Pattern;

/**
 * Soft citation gate.
 * <p>
 * Previous versions used this gate to hard-block answers when the number of
 * evidence items was below a threshold. This caused otherwise useful answers
 * to be discarded when citations were missing or the retriever returned fewer
 * snippets than expected.
 * <p>
 * The new behaviour is:
 * - never block on missing/insufficient sources
 * - log a warning so operators can monitor coverage
 * This keeps the method signature intact while switching the policy to a
 * "soft pass" as required by the Availability First principle.
 */
public class CitationGate {

    private static final Logger log = LoggerFactory.getLogger(CitationGate.class);

    public enum GateDecision {
        PASS, WARN, DEGRADE, BLOCK
    }

    private final boolean logOnly;

    public CitationGate() {
        this(Boolean.parseBoolean(System.getProperty("gate.citation.log-only", "false")));
    }

    public CitationGate(boolean logOnly) {
        this.logOnly = logOnly;
    }

    public GateDecision decide(List<String> sources, int minCount, double allowlistRatio) {
        int required = Math.max(0, minCount);
        int count = sources == null ? 0 : sources.size();
        if (required == 0 || count >= required) {
            traceDecision(GateDecision.PASS, count, required, allowlistRatio);
            return GateDecision.PASS;
        }
        if (count == 0) {
            log.warn("[CitationGate] No sources provided (minCount={}, logOnly={}).", required, logOnly);
        } else {
            log.debug("[CitationGate] Source count {} is below minCount {} (logOnly={}).", count, required, logOnly);
        }
        GateDecision decision = logOnly || count == 0 ? GateDecision.WARN : GateDecision.DEGRADE;
        traceDecision(decision, count, required, allowlistRatio);
        return decision;
    }

    private static void traceDecision(GateDecision decision, int count, int required, double allowlistRatio) {
        String decisionName = decision == null ? "UNKNOWN" : decision.name();
        TraceStore.put("guard.citation.decision", decisionName);
        TraceStore.put("guard.citation.sourceCount", Math.max(0, count));
        TraceStore.put("guard.citation.hint", count == 0 ? java.util.Map.of("status", "근거 없음") : null);
        TraceStore.put("guard.citation.requiredCount", Math.max(0, required));
        TraceStore.put("guard.citation.allowlistRatio",
                Double.isFinite(allowlistRatio) ? Math.max(0.0d, Math.min(1.0d, allowlistRatio)) : 0.0d);
        TraceStore.put("gate.citation.count", Math.max(0, count));
        TraceStore.put("gate.citation.passed", decision == GateDecision.PASS);
        TraceStore.put("web.citation.gateStatus", decisionName);
        TraceStore.put("gate.hypernova.override", false);
    }

    public boolean ok(List<String> sources, int minCount, double allowlistRatio) {
        GateDecision decision = decide(sources, minCount, allowlistRatio);
        // Backward boolean adapter: log-only WARN remains allowed; degraded/blocking decisions do not.
        return decision == GateDecision.PASS || decision == GateDecision.WARN;
    }

    private static final Pattern CITATION_PATTERN = Pattern.compile("\\[(?:W\\d+|V\\d+|D\\d+|\\d+)]");

    // 한국어 이름 + 호칭 패턴 (예: 홍길동씨, 김철수 교수)
    private static final Pattern NAME_PATTERN = Pattern.compile("([가-힣]{2,4})(?:씨|님|교수|박사|선생|원장|의원|대표|사장)?",
            Pattern.UNICODE_CHARACTER_CLASS);

    /**
     * 주어진 텍스트 안에 URL, [W1]/[V2]/[D3] 스타일 인용 마커,
     * 또는 "출처:" / "source:" 텍스트가 있는지를 느슨하게 판단한다.
     */
    public boolean hasCitation(String text) {
        if (text == null || text.isBlank()) {
            return false;
        }
        String lower = text.toLowerCase();
        if (lower.contains("http://") || lower.contains("https://")) {
            return true;
        }
        if (lower.contains("출처:") || lower.contains("source:")) {
            return true;
        }
        return CITATION_PATTERN.matcher(text).find();
    }

    /**
     * Memory reinforcement 단계에서 사용할 수 있는 헬퍼.
     * - 비 Assistant 발화는 그대로 허용
     * - Assistant/AI_GENERATED 발화는 hasCitation(text)를 사용해 느슨하게 검사
     * 실제 점수 감쇠 로직은 MemoryReinforcementService 에서 담당한다.
     */
    public boolean allowForReinforcement(String sourceTag, String snippet, double score) {
        if (sourceTag == null) {
            return true;
        }
        if (!"ASSISTANT".equals(sourceTag) && !"AI_GENERATED".equals(sourceTag)) {
            return true;
        }
        return hasCitation(snippet);
    }

    /**
     * 답변에 인용이 전혀 없고, 상위 레이어에서 URL 리스트를 알고 있을 때
     * 가장 높은 우선순위 URL 하나를 꼬리표로 붙여 준다.
     * - 예: "참고 자료: [[https://...]]"
     */
    public String validateAndFix(String answer, List<String> urls) {
        if (answer == null) {
            answer = "";
        }
        if (hasCitation(answer)) {
            return answer;
        }
        if (urls == null || urls.isEmpty()) {
            return answer;
        }
        String top = urls.get(0);
        if (top == null || top.isBlank()) {
            return answer;
        }
        String trimmed = answer.trim();
        StringBuilder sb = new StringBuilder(trimmed);
        if (!trimmed.endsWith("\n")) {
            sb.append("\n\n");
        } else {
            sb.append("\n");
        }
        sb.append("참고 자료: [[")
                .append(top)
                .append("]]");
        return sb.toString();
    }

    /**
     * Mode-aware citation check. This is deliberately simple and only looks at
     * the number of citations and the GuardContext mode. It is intended for
     * callers that already have their own gating logic and just need a quick
     * "enough citations?" helper.
     *
     * SAFE : 최소 3개
     * BRAVE : 최소 2개
     * ZERO_BREAK : 최소 1개
     * RULE_BREAK : 최소 1개
     */
    public boolean hasEnoughCitations(java.util.List<?> citations, GuardContext ctx) {
        int min = 3; // SAFE 기본
        if (ctx != null && ctx.getMode() != null) {
            String mode = ctx.getMode();
            switch (mode) {
                case "BRAVE" -> min = 2;
                case "ZERO_BREAK", "RULE_BREAK" -> min = 1;
                default -> min = 3;
            }
        }
        int baseMin = min;
        boolean sharpGateChain = ctx != null && ctx.planBool("gateChain.sharp", false);
        if (sharpGateChain) {
            min = Math.max(min + 1, 2);
        }
        boolean passed = citations != null && citations.size() >= min;
        try {
            TraceStore.put("guard.gateChain.sharp", sharpGateChain);
            TraceStore.put("guard.gateChain.baseThreshold", baseMin);
            TraceStore.put("guard.gateChain.effectiveThreshold", min);
            TraceStore.put("gate.citation.count", citations == null ? 0 : citations.size());
            TraceStore.put("gate.citation.passed", passed);
            TraceStore.put("gate.hypernova.override", false);
        } catch (Throwable ignore) {
            log.debug("[CitationGate] fail-soft stage={}", "gateChain.trace");
        }
        return passed;
    }

    /**
     * 간단한 한글 이름 + 호칭 패턴을 이용해 질문에서 핵심 엔티티를 추출한다.
     */
    private java.util.List<String> extractKeyEntities(String question) {
        java.util.List<String> entities = new java.util.ArrayList<>();
        if (question == null) {
            return entities;
        }
        java.util.regex.Matcher matcher = NAME_PATTERN.matcher(question);
        while (matcher.find()) {
            String name = matcher.group(1);
            if (name != null && name.length() >= 2) {
                entities.add(name);
            }
        }
        return entities;
    }

    /**
     * 질문/답변에 등장하는 인물명이 근거 텍스트에도 등장하는지 확인한다.
     * evidenceTexts 에 하나도 등장하지 않으면 환각 가능성이 높다고 보고 false 를 반환한다.
     */
    public boolean hasEntityAlignment(String question, String answer, java.util.List<String> evidenceTexts) {
        java.util.List<String> entities = extractKeyEntities(question);
        if (entities.isEmpty() || evidenceTexts == null || evidenceTexts.isEmpty()) {
            return true;
        }

        StringBuilder sb = new StringBuilder();
        for (String t : evidenceTexts) {
            if (t != null) {
                sb.append(t).append(' ');
            }
        }
        String allEvidence = sb.toString();

        for (String ent : entities) {
            if (answer != null && answer.contains(ent) && !allEvidence.contains(ent)) {
                log.warn(
                        "[CitationGate] entityHash={} entityLength={} appears in question/answer but not in evidence. Potential hallucination.",
                        SafeRedactor.hashValue(ent), lengthOf(ent));
                return false;
            }
        }
        return true;
    }

    private static int lengthOf(String value) {
        return value == null ? 0 : value.length();
    }

    private static final Pattern SENTENCE_SPLIT = Pattern.compile("(?<=[.!?。！？])\\s+|\\R+");
    private static final Pattern INLINE_MARKER = Pattern.compile("\\[(W\\d+|V\\d+|D\\d+)]");
    private static final Pattern NON_FACTUAL_PROMPT = Pattern.compile(
            "(?iu)^\\s*(?:계산해|번역해|요약만|인사|안녕|코드\\s*포맷|정렬해|translate\\b|calculate\\b|compute\\s+\\d|hello\\b|hi\\b)");
    private static final Pattern DISCLOSURE_LINE = Pattern.compile(
            "(?iu)(?:※|\\b참고:|\\b주의:|상충|미확인|제한적으로\\s*안내|불확실)");
    private static final Pattern CLAIM_TOKEN = Pattern.compile("[\\p{L}\\p{N}]{2,}");

    /**
     * ALCE-aligned qualitative citation assessment (claim-level recall, citation-level precision,
     * host independence, authority ratio, and non-applicable / empty-answer separation).
     */
    public record QualitativeAssessment(
            boolean citationApplicable,
            String status,
            int totalSentences,
            int factualClaimSentences,
            int citedClaimSentences,
            int supportedClaimSentences,
            int totalCitationMarkers,
            int supportedCitationMarkers,
            int distinctCitedSources,
            int distinctHostCount,
            int trustedCitedSources,
            int contradictionDisclosedCount,
            double citationRecall,
            double citationPrecision,
            double sourceIndependence,
            double authorityRatio) {
    }

    public record CitedPassageInfo(String marker, String url, String excerpt, double authorityScore) {
    }

    public static boolean isCitationApplicableQuestion(String question, boolean externalEvidenceExpected) {
        if (!externalEvidenceExpected) {
            return false;
        }
        if (question == null || question.isBlank()) {
            return false;
        }
        return !NON_FACTUAL_PROMPT.matcher(question).find();
    }

    public QualitativeAssessment evaluateQualitative(
            String question,
            String answer,
            boolean externalEvidenceExpected,
            java.util.Map<String, CitedPassageInfo> passageByMarker) {
        boolean applicable = isCitationApplicableQuestion(question, externalEvidenceExpected);
        if (!applicable) {
            var res = new QualitativeAssessment(
                    false, "NOT_APPLICABLE", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                    0.0d, 0.0d, 0.0d, 0.0d);
            recordQualitativeTrace(res);
            return res;
        }
        if (answer == null || answer.isBlank()) {
            var res = new QualitativeAssessment(
                    true, "EMPTY_OR_UNGROUNDED", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                    0.0d, 0.0d, 0.0d, 0.0d);
            recordQualitativeTrace(res);
            return res;
        }

        java.util.Map<String, CitedPassageInfo> safeMap = passageByMarker == null
                ? java.util.Map.of()
                : passageByMarker;
        String[] rawSentences = SENTENCE_SPLIT.split(answer.strip());
        int totalSentences = 0;
        int factualClaims = 0;
        int citedClaims = 0;
        int supportedClaims = 0;
        int totalMarkers = 0;
        int supportedMarkers = 0;
        int disclosureLines = 0;
        java.util.Set<String> distinctLocators = new java.util.LinkedHashSet<>();
        java.util.Set<String> distinctHosts = new java.util.LinkedHashSet<>();
        java.util.Set<String> trustedLocators = new java.util.LinkedHashSet<>();

        for (String raw : rawSentences) {
            if (raw == null) continue;
            String s = raw.strip();
            if (s.isEmpty() || s.startsWith("### ") || s.startsWith("---")) continue;
            if (s.startsWith("- [W") || s.startsWith("- [V") || s.startsWith("- [D")) continue;
            totalSentences++;
            if (DISCLOSURE_LINE.matcher(s).find()) {
                disclosureLines++;
                continue;
            }
            String claimBody = INLINE_MARKER.matcher(s).replaceAll(" ")
                    .replaceAll("\\(https?://[^)\\s]+\\)", " ")
                    .strip();
            if (claimBody.length() < 4) continue;
            factualClaims++;

            java.util.List<String> sentenceMarkers = new java.util.ArrayList<>();
            var m = INLINE_MARKER.matcher(s);
            while (m.find()) {
                sentenceMarkers.add(m.group(1));
            }
            if (sentenceMarkers.isEmpty()) {
                continue;
            }
            citedClaims++;
            boolean anySupportsClaim = false;
            for (String marker : sentenceMarkers) {
                totalMarkers++;
                CitedPassageInfo info = safeMap.get(marker);
                if (info == null) continue;
                String loc = info.url() != null && !info.url().isBlank() ? info.url().strip() : marker;
                distinctLocators.add(loc);
                String host = extractHost(info.url());
                if (!host.isEmpty()) distinctHosts.add(host);
                if (info.authorityScore() >= 0.70d) {
                    trustedLocators.add(loc);
                }
                if (passageSupportsSentence(claimBody, info.excerpt())) {
                    supportedMarkers++;
                    anySupportsClaim = true;
                }
            }
            if (anySupportsClaim) {
                supportedClaims++;
            }
        }

        if (factualClaims == 0) {
            var res = new QualitativeAssessment(
                    true, "EMPTY_OR_UNGROUNDED", totalSentences, 0, 0, 0, totalMarkers, supportedMarkers,
                    distinctLocators.size(), distinctHosts.size(), trustedLocators.size(), disclosureLines,
                    0.0d, 0.0d, 0.0d, 0.0d);
            recordQualitativeTrace(res);
            return res;
        }

        double recall = (double) supportedClaims / factualClaims;
        double precision = totalMarkers == 0 ? 0.0d : (double) supportedMarkers / totalMarkers;
        int distinctCount = distinctLocators.size();
        double independence = distinctCount == 0
                ? 0.0d
                : (distinctCount == 1
                        ? 0.5d
                        : Math.min(1.0d, (double) Math.max(1, distinctHosts.size()) / distinctCount));
        double authorityRatio = distinctCount == 0 ? 0.0d : (double) trustedLocators.size() / distinctCount;
        String status;
        if (supportedClaims == 0) {
            status = "EMPTY_OR_UNGROUNDED";
        } else if (precision < 0.5d) {
            status = "LOW_PRECISION";
        } else if (recall < 1.0d) {
            status = "PARTIAL_SUPPORT";
        } else {
            status = "SUPPORTED";
        }
        var res = new QualitativeAssessment(
                true, status, totalSentences, factualClaims, citedClaims, supportedClaims,
                totalMarkers, supportedMarkers, distinctCount, distinctHosts.size(),
                trustedLocators.size(), disclosureLines, recall, precision, independence, authorityRatio);
        recordQualitativeTrace(res);
        return res;
    }

    private static final java.util.regex.Pattern NUMERIC_TOKEN = java.util.regex.Pattern.compile("\\d+(?:\\.\\d+)?");

    private static boolean passageSupportsSentence(String claimSentence, String excerpt) {
        if (claimSentence == null || excerpt == null || excerpt.isBlank()) {
            return false;
        }
        String normClaim = claimSentence.toLowerCase(java.util.Locale.ROOT);
        String normExcerpt = excerpt.toLowerCase(java.util.Locale.ROOT);
        var numMatcher = NUMERIC_TOKEN.matcher(normClaim);
        while (numMatcher.find()) {
            String num = numMatcher.group();
            if (!normExcerpt.contains(num)) {
                return false;
            }
        }
        var matcher = CLAIM_TOKEN.matcher(normClaim);
        int tokens = 0;
        int matched = 0;
        while (matcher.find()) {
            String tok = matcher.group();
            if (tok.length() < 2) continue;
            tokens++;
            if (normExcerpt.contains(tok)) {
                matched++;
            }
        }
        return tokens > 0 && (matched >= 2 || (tokens == 1 && matched == 1));
    }

    private static String extractHost(String url) {
        if (url == null || url.isBlank()) return "";
        try {
            java.net.URI uri = java.net.URI.create(url.strip());
            return uri.getHost() == null ? "" : uri.getHost().toLowerCase(java.util.Locale.ROOT);
        } catch (IllegalArgumentException ignore) {
            return "";
        }
    }

    private static void recordQualitativeTrace(QualitativeAssessment a) {
        try {
            TraceStore.put("guard.citation.qualitative.status", a.status());
            TraceStore.put("guard.citation.qualitative.factualClaims", (long) a.factualClaimSentences());
            TraceStore.put("guard.citation.qualitative.supportedClaims", (long) a.supportedClaimSentences());
            TraceStore.put("guard.citation.qualitative.totalMarkers", (long) a.totalCitationMarkers());
            TraceStore.put("guard.citation.qualitative.supportedMarkers", (long) a.supportedCitationMarkers());
            TraceStore.put("guard.citation.qualitative.distinctHosts", (long) a.distinctHostCount());
        } catch (Throwable ignore) {
            log.debug("[CitationGate] fail-soft stage={}", "qualitative.trace");
        }
    }

}
