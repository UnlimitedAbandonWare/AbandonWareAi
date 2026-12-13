package com.example.lms.agent;

import com.example.lms.llm.ChatModel;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import lombok.RequiredArgsConstructor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.*;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class SynthesisService {
    private static final Logger log = LoggerFactory.getLogger(SynthesisService.class);

    private final ChatModel chatModel;
    private final ClaimVerifierService claimVerifier;
    private final ObjectMapper om = new ObjectMapper();

    // Use the default local chat model for verification to align with routing defaults.
    @Value("${openai.chat.model:${llm.chat-model:gemma4:26b}}")
    private String verifyModel;

    /** Minimum number of URL-like sources required to treat the KB row as "verified enough". */
    @Value("${agent.knowledge-curation.min-url-sources:1}")
    private int minUrlSources;

    /** If too many attributes are UNKNOWN-like, mark verification_needed. */
    @Value("${agent.knowledge-curation.max-unknown-attr-ratio:0.50}")
    private double maxUnknownAttrRatio;

    /** CSV list of values that are treated as UNKNOWN (case-insensitive). */
    @Value("${agent.knowledge-curation.unknown-value-tokens:unknown,unconfirmed,n/a,na,none,미상,불명,정보없음}")
    private String unknownValueTokensCsv;

    @Value("${agent.knowledge-curation.reject-verification-needed:true}")
    private boolean rejectVerificationNeeded;

    /**
     * Remove enclosing markdown code fences from a JSON string.
     * LLMs may produce JSON wrapped in triple backticks (with optional language specifier).
     */
    private static String sanitizeJson(String s) {
        if (s == null) {
            return "";
        }
        String t = s.strip();
        if (t.startsWith("```")) {
            t = t.replaceFirst("^```(?:json)?\\s*", "");
            t = t.replaceFirst("\\s*```\\s*$", "");
        }
        return t;
    }

    public Optional<VerifiedKnowledge> synthesizeAndVerify(List<String> rawData, CuriosityTriggerService.KnowledgeGap gap) {
        if (rawData == null || rawData.isEmpty() || gap == null) return Optional.empty();

        String context = safePromptText(String.join("\n\n", rawData));
        String safeEntity = safePromptText(gap.entityName());
        String safeDomain = safePromptText(gap.domain());
        String safeDescription = safePromptText(gap.description());
        String synthesisPrompt = """
                당신은 원본 데이터를 구조화하는 분석가입니다.
                아래 '주제'와 '원본'을 바탕으로 핵심 속성(JSON)만 생성하세요.
                반드시 이 스키마를 따르세요:
                {
                  "entity": "<엔티티명>",
                  "domain": "<도메인>",
                  "attributes": { "<속성>": "<값>", /* ... */ },
                  "sources": ["<출처1>", "<출처2>", /* ... */]
                }

                [주제]
                entity=%s
                domain=%s
                description=%s

                [원본]
                %s
                """.formatted(
                safeEntity,
                safeDomain,
                safeDescription,
                context
        );

        String synthesized = chatModel.generate(synthesisPrompt, 0.2, 900);
        if (synthesized == null || synthesized.isBlank()) return Optional.empty();
        synthesized = sanitizeJson(synthesized);

        try {
            // 1) ?먯껜 寃利?湲곗〈 ClaimVerifierService ?ъ슜)
            ClaimVerifierService.VerificationResult result = claimVerifier.verifyClaims(context, synthesized, verifyModel);
            String verifiedJson = result.verifiedAnswer(); // ?꾨줈?앺듃??湲곗〈 ?쒓렇?덉쿂??留욎땄
            if (verifiedJson == null || verifiedJson.isBlank()) {
                return Optional.empty();
            }
            verifiedJson = sanitizeJson(verifiedJson);

            // 2) ?뚯떛 ?깃났 ?щ?濡?confidence 洹쇱궗
            double conf = isJson(verifiedJson) ? 0.82 : 0.0;
            if (conf < 0.75) return Optional.empty();

            JsonNode root = om.readTree(verifiedJson);

            // 3) 출처 추출 및 입력 원문 대조를 통한 verification_needed 계산
            List<String> rawSources = extractSources(root);
            List<String> sources = filterGroundedSources(rawSources, rawData);
            int urlCount = countUrlSources(sources);
            double unknownRatio = computeUnknownAttrRatio(root.path("attributes"));

            boolean verificationNeeded = urlCount < Math.max(0, minUrlSources)
                    || unknownRatio > Math.max(0.0, maxUnknownAttrRatio);

            if (verificationNeeded && rejectVerificationNeeded) {
                log.info("[AWX2AF2][curation] skip reason=verification_needed urlSourceCount={} rawSourceCount={} groundedSourceCount={} unknownAttrRatio={}",
                        urlCount, rawSources.size(), sources.size(), String.format(Locale.ROOT, "%.3f", unknownRatio));
                return Optional.empty();
            }

            // 4) JSON에 검증된 출처 목록과 verification 메타데이터 반영 (Downstream: KB indexer => shadow-write)
            if (root instanceof ObjectNode obj) {
                var sanitizedArray = obj.putArray("sources");
                sources.forEach(sanitizedArray::add);
                obj.put("verification_needed", verificationNeeded);
                obj.put("source_count", sources.size());
                obj.put("source_url_count", urlCount);
                obj.put("unknown_attr_ratio", unknownRatio);
                verifiedJson = om.writeValueAsString(obj);
            }

            return Optional.of(new VerifiedKnowledge(
                    emptyOr(safeDomain, "GENERAL"),
                    emptyOr(safeEntity, "UNKNOWN"),
                    verifiedJson,
                    sources,
                    conf
            ));
        } catch (Exception e) {
            log.debug("[Synthesis] verify failed. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            return Optional.empty();
        }
    }

    private static String nullToEmpty(String s) {
        return s == null ? "" : s;
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }

    private static String safePromptText(String s) {
        String redacted = SafeRedactor.redact(nullToEmpty(s));
        return redacted == null ? "" : redacted.strip();
    }

    private static String emptyOr(String s, String def) {
        return (s == null || s.isBlank()) ? def : s;
    }

    private boolean isJson(String s) {
        try {
            om.readTree(sanitizeJson(s));
            return true;
        } catch (Exception ignore) {
            AgentTraceSuppressions.traceSuppressed("synthesis.isJson", ignore);
            return false;
        }
    }

    private static final java.util.regex.Pattern DECLARED_SOURCE_URL_LINE = java.util.regex.Pattern.compile(
            "^\\s*(?:\\[SOURCE_URL\\]|SOURCE_URL\\s*:|SOURCE\\s*:)\\s*(https?://\\S+)\\s*$",
            java.util.regex.Pattern.CASE_INSENSITIVE);

    private List<String> filterGroundedSources(List<String> modelSources, List<String> rawData) {
        if (modelSources == null || modelSources.isEmpty() || rawData == null || rawData.isEmpty()) {
            return List.of();
        }
        Set<String> groundedUrls = extractGroundedUrls(rawData);
        List<String> grounded = new ArrayList<>();
        for (String candidate : modelSources) {
            if (candidate == null || candidate.isBlank()) {
                continue;
            }
            if (!looksLikeUrl(candidate)) {
                grounded.add(candidate);
                continue;
            }
            String norm = normalizeGroundedUrl(candidate);
            if (!norm.isEmpty() && groundedUrls.contains(norm)) {
                grounded.add(candidate.trim());
            }
        }
        return grounded;
    }

    private static Set<String> extractGroundedUrls(List<String> rawData) {
        Set<String> urls = new LinkedHashSet<>();
        for (String row : rawData) {
            if (row == null || row.isBlank()) continue;
            // Ground only the leading source header before [TITLE]/[BODY]/prose so body lines cannot inject sources.
            for (String line : row.split("\\R")) {
                String trimmed = line.trim();
                if (trimmed.isEmpty()) {
                    continue;
                }
                var matcher = DECLARED_SOURCE_URL_LINE.matcher(trimmed);
                if (matcher.matches()) {
                    String norm = normalizeGroundedUrl(matcher.group(1));
                    if (!norm.isEmpty()) {
                        urls.add(norm);
                    }
                    break;
                }
                if (trimmed.regionMatches(true, 0, "[TITLE]", 0, "[TITLE]".length())) {
                    continue;
                }
                break;
            }
        }
        return urls;
    }

    private static String normalizeGroundedUrl(String raw) {
        if (raw == null) return "";
        String cleaned = raw.trim();
        try {
            java.net.URI uri = java.net.URI.create(cleaned);
            String scheme = uri.getScheme();
            String host = uri.getHost();
            if (scheme == null || host == null || host.isBlank() || uri.getRawUserInfo() != null) {
                return "";
            }
            String schemeLower = scheme.toLowerCase(Locale.ROOT);
            if (!"http".equals(schemeLower) && !"https".equals(schemeLower)) {
                return "";
            }
            String hostLower = host.toLowerCase(Locale.ROOT);
            if (!hostLower.contains(".") || hostLower.matches("[0-9.]+") || hostLower.contains(":")
                    || "localhost".equals(hostLower) || hostLower.endsWith(".localhost")
                    || hostLower.endsWith(".local") || hostLower.endsWith(".internal")) {
                return "";
            }
            // Match RagEvidenceAttributionService: reject SPA hash-router identifiers (#/, #!) and keep distinct fragments.
            String fragment = uri.getFragment();
            String rawFragment = uri.getRawFragment();
            if ((fragment != null && (fragment.startsWith("/") || fragment.startsWith("!")))
                    || (rawFragment != null && (rawFragment.startsWith("/") || rawFragment.startsWith("!")))) {
                return "";
            }
            int port = uri.getPort();
            boolean defaultPort = (port <= 0)
                    || ("http".equals(schemeLower) && port == 80)
                    || ("https".equals(schemeLower) && port == 443);
            String rawPath = uri.getRawPath();
            String path = rawPath == null ? "" : rawPath;
            String query = uri.getRawQuery();
            StringBuilder normalized = new StringBuilder();
            normalized.append(schemeLower).append("://").append(hostLower);
            if (!defaultPort) {
                normalized.append(':').append(port);
            }
            normalized.append(path);
            if (query != null) {
                normalized.append('?').append(query);
            }
            if (rawFragment != null) {
                normalized.append('#').append(rawFragment);
            }
            return normalized.toString();
        } catch (IllegalArgumentException invalid) {
            return "";
        }
    }

    private List<String> extractSources(JsonNode root) {
        try {
            if (root != null && root.has("sources") && root.get("sources").isArray()) {
                List<String> out = new ArrayList<>();
                root.get("sources").forEach(x -> out.add(x.asText("")));
                out.removeIf(s -> s == null || s.isBlank());
                // trim + dedupe while keeping order
                LinkedHashSet<String> uniq = out.stream()
                        .map(String::trim)
                        .filter(s -> !s.isBlank())
                        .collect(Collectors.toCollection(LinkedHashSet::new));
                return new ArrayList<>(uniq);
            }
        } catch (Exception ignore) {
            AgentTraceSuppressions.traceSuppressed("synthesis.extractSources", ignore);
        }
        return List.of();
    }

    private int countUrlSources(List<String> sources) {
        if (sources == null || sources.isEmpty()) return 0;
        int c = 0;
        for (String s : sources) {
            if (looksLikeUrl(s)) c++;
        }
        return c;
    }

    private boolean looksLikeUrl(String s) {
        if (s == null) return false;
        String t = s.trim();
        if (t.isBlank()) return false;

        String lower = t.toLowerCase(Locale.ROOT);

        // Explicit URLs
        if (lower.startsWith("http://") || lower.startsWith("https://")) return true;

        // Common pseudo-url patterns (keep conservative)
        if (lower.startsWith("www.")) return true;

        // Domain-like: has a dot, no spaces, and contains at least one letter
        if (t.indexOf(' ') < 0 && t.contains(".") && t.length() >= 6) {
            // avoid "v1.2.3" style tokens without letters
            boolean hasLetter = false;
            for (int i = 0; i < t.length(); i++) {
                char ch = t.charAt(i);
                if (Character.isLetter(ch)) {
                    hasLetter = true;
                    break;
                }
            }
            if (hasLetter) return true;
        }
        return false;
    }

    private double computeUnknownAttrRatio(JsonNode attrsNode) {
        if (attrsNode == null || !attrsNode.isObject()) return 0.0;

        Set<String> unknownTokens = Arrays.stream(unknownValueTokensCsv == null ? new String[0] : unknownValueTokensCsv.split(","))
                .map(String::trim)
                .filter(s -> !s.isBlank())
                .map(s -> s.toLowerCase(Locale.ROOT))
                .collect(Collectors.toSet());

        int total = 0;
        int unknown = 0;

        Iterator<Map.Entry<String, JsonNode>> it = attrsNode.fields();
        while (it.hasNext()) {
            Map.Entry<String, JsonNode> e = it.next();
            if (e == null) continue;
            String v = "";
            JsonNode n = e.getValue();
            if (n != null && n.isValueNode()) {
                v = n.asText("");
            } else if (n != null) {
                v = n.toString();
            }
            v = (v == null) ? "" : v.trim();

            total++;
            if (v.isBlank() || isUnknownValue(v, unknownTokens)) {
                unknown++;
            }
        }

        if (total <= 0) return 0.0;
        return (double) unknown / (double) total;
    }

    private static boolean isUnknownValue(String v, Set<String> unknownTokens) {
        if (v == null) return true;
        String t = v.trim();
        if (t.isBlank()) return true;

        String lower = t.toLowerCase(Locale.ROOT);

        if (unknownTokens != null && !unknownTokens.isEmpty()) {
            if (unknownTokens.contains(lower)) return true;
        }

        // heuristic
        if (lower.equals("unknown") || lower.equals("unconfirmed") || lower.equals("n/a") || lower.equals("na") || lower.equals("none")) {
            return true;
        }
        return false;
    }
}
