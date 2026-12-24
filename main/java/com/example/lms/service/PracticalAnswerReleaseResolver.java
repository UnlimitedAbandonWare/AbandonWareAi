package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.service.answer.ExactOutputContractGuard;
import com.example.lms.service.postprocess.OutputSanitizer;
import org.springframework.util.StringUtils;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Resolves practical 6-path answer releases without weakening strict evidence HOLD contracts
 * or fabricating unverified citations.
 */
public final class PracticalAnswerReleaseResolver {

    public enum AnswerOutputPath {
        GROUNDED_FULL,
        PARTIAL_GROUNDED_DISTINGUISHED,
        CONDITIONAL_LOW_CONFIDENCE,
        REFERENCE_GENERAL_REASONING,
        DEGRADED_PROVIDER_FALLBACK,
        RESTRICTED_OR_ACTIONABLE_LIMIT
    }

    public static final String REASON_PARTIAL_DISTINGUISHED = "partial_evidence_distinguished_release";
    public static final String REASON_LOW_CONFIDENCE_CONDITIONAL = "low_confidence_conditional_release";
    public static final String REASON_REFERENCE_GENERAL = "reference_general_no_evidence_release";
    public static final String REASON_PROVIDER_DEGRADED = "provider_degraded_fallback_release";
    public static final String REASON_COMPOSITE_GENERAL = "composite_general_with_unverified_current_notice";
    public static final String REASON_GROUNDED_WEB_UNVERIFIED = "grounded_web_unverified_release";

    private static final Set<String> PRACTICAL_BOUND_REASONS = Set.of(
            REASON_PARTIAL_DISTINGUISHED,
            REASON_LOW_CONFIDENCE_CONDITIONAL,
            REASON_REFERENCE_GENERAL,
            REASON_PROVIDER_DEGRADED,
            REASON_COMPOSITE_GENERAL,
            REASON_GROUNDED_WEB_UNVERIFIED
    );

    private static final Set<String> CONTESTED_META_STATUSES = Set.of(
            "CONFLICTING", "MISMATCH", "CONTRADICTED"
    );

    private static final String CITATION_TOKEN =
            "\\[(?:(?:W|V|D)\\d{1,3}|\\d{1,3})](?:\\([^)\\r\\n]*\\)|\\[[^]\\r\\n]*])?";
    private static final Pattern CITATION_LINK_OR_MARKER = Pattern.compile(
            "(?iu)[ \\t]*(?<![\\p{L}\\p{N}_.\\\\])" + CITATION_TOKEN);
    private static final Pattern DIRECT_CITATION = Pattern.compile("(?iu)[ \\t]*" + CITATION_TOKEN);
    private static final Pattern MARKDOWN_INLINE_LINK = Pattern.compile(
            "(?<!\\\\)\\[(?<label>[^]\\r\\n]+)]\\([^)\\r\\n]*\\)");
    private static final Pattern MARKDOWN_REF_LINK = Pattern.compile(
            "(?<!\\\\)\\[(?<label>[^]\\r\\n]+)]\\[[^]\\r\\n]*]");
    private static final Pattern MARKDOWN_REF_DEF = Pattern.compile(
            "(?imu)^[ \\t]*\\[[^]\\r\\n]+]:[ \\t]*\\S+.*$");
    private static final Pattern ANGLE_AUTOLINK = Pattern.compile(
            "(?iu)<\\s*(?:https?://|ftp://|mailto:|www\\.)[^>\\s]+\\s*>");
    private static final Pattern RAW_HTTP_URL = Pattern.compile(
            "(?iu)(?:https?://|ftp://|mailto:)[^\\s)<>\"']+");
    private static final Pattern RAW_WWW_URL = Pattern.compile(
            "(?iu)\\bwww\\.[a-z0-9.-]+\\.[a-z]{2,}(?:/[^\\s)<>\"']*)?");
    private static final Pattern FORBIDDEN_UNCITED_LINK_OR_MARKER = Pattern.compile(
            "(?iu)(?:\\]\\(|https?://|ftp://|mailto:|\\bwww\\.[a-z0-9.-]+\\.[a-z]{2,}"
                    + "|(?<![\\p{L}\\p{N}_.\\\\])\\[(?:(?:W|V|D)\\d{1,3}|\\d{1,3})](?![\\p{L}\\p{N}_]))");
    private static final Pattern ABSTENTION_OR_ERROR_PREFIX = Pattern.compile(
            "(?iu)^(?:information\\s+unavailable|evidence_needed|sorry,\\s+the\\s+final\\s+answer"
                    + "|the\\s+fallback\\s+result\\s+was\\s+unavailable"
                    + "|검색\\s*결과가\\s*질문과\\s*충분히\\s*맞지\\s*않아"
                    + "|요청이\\s*취소되었습니다|현재\\s*요청에\\s*사용할\\s*수\\s*있는\\s*근거가\\s*없"
                    + "|⚠️\\s*(?:llm|주의|note)|확인된\\s*근거가\\s*부족해\\s*답변을\\s*보류)\\b.*");
    private static final int MIN_SUBSTANTIVE_CHARS = 40;
    private static final int MIN_COMPACT_CHARS = 18;

    private PracticalAnswerReleaseResolver() {}

    public static boolean isPracticalBoundReason(String reasonCode) {
        return reasonCode != null && PRACTICAL_BOUND_REASONS.contains(reasonCode);
    }

    public static boolean isExplicitHoldOrErrorBody(String candidate) {
        if (!StringUtils.hasText(candidate)) return true;
        String stripped = candidate.strip();
        return ABSTENTION_OR_ERROR_PREFIX.matcher(stripped).matches();
    }

    public record EligibilityInput(
            String mode,
            boolean strictEvidencePolicy,
            boolean strictRequestedVision,
            boolean ragEvidenceOnly,
            boolean explicitUseVerification,
            boolean officialAnswerPlan,
            boolean officialSourcesOnly,
            boolean officialCitationIntent,
            boolean officialCitationVerificationRequired,
            boolean explicitTwoOfficialSources,
            boolean explicitEvidenceTerms,
            boolean evidenceScopeBound,
            boolean evidenceReleaseRequired,
            int attachmentScopeCount,
            boolean hasImageInput,
            boolean searchBlockedBeforeEvidence,
            boolean providerOriginalTextRequired,
            boolean alreadyStreamedPublic,
            boolean wholeAnswerRequired,
            boolean lowRiskOrAcademicStudy,
            String riskLevel,
            boolean guardBlocked,
            boolean defensivePolicy,
            boolean highRiskGuard,
            boolean sensitiveTopicGuard,
            boolean privateSearchQuery,
            String verifierMetaStatus,
            String verificationStatus,
            boolean selfAskConflictPossible,
            String userQuery
    ) {}

    /**
     * Strict, high-risk, scope-bound, attachment-bound, official-source, and factual-conflict
     * requests remain absorbing HOLD/REJECT boundaries and never enter adaptive replacement paths.
     */
    public static boolean permitsAdaptiveSubstantiveFallback(EligibilityInput in) {
        if (in == null) return false;
        if ("STRICT".equalsIgnoreCase(in.mode()) || "FACT".equalsIgnoreCase(in.mode())) return false;
        if (in.strictEvidencePolicy() || in.strictRequestedVision() || in.ragEvidenceOnly()
                || in.explicitUseVerification() || in.officialAnswerPlan() || in.officialSourcesOnly()
                || in.officialCitationIntent() || in.officialCitationVerificationRequired()
                || in.explicitTwoOfficialSources() || in.explicitEvidenceTerms()) {
            return false;
        }
        if (in.evidenceScopeBound() || in.evidenceReleaseRequired() || in.attachmentScopeCount() > 0
                || in.hasImageInput() || in.searchBlockedBeforeEvidence()
                || in.providerOriginalTextRequired() || in.alreadyStreamedPublic()
                || in.wholeAnswerRequired()) {
            return false;
        }
        if (StringUtils.hasText(in.userQuery())
                && ExactOutputContractGuard.suppressesExpansion(in.userQuery())) {
            return false;
        }
        if (!in.lowRiskOrAcademicStudy() || "HIGH".equalsIgnoreCase(in.riskLevel())
                || in.guardBlocked() || in.defensivePolicy()
                || in.highRiskGuard() || in.sensitiveTopicGuard() || in.privateSearchQuery()) {
            return false;
        }
        String normalizedMeta = in.verifierMetaStatus() == null
                ? "" : in.verifierMetaStatus().trim().toUpperCase(Locale.ROOT);
        String normalizedStatus = in.verificationStatus() == null
                ? "" : in.verificationStatus().trim().toLowerCase(Locale.ROOT);
        if (CONTESTED_META_STATUSES.contains(normalizedMeta)
                || "rejected".equals(normalizedStatus)
                || "inconsistent".equals(normalizedStatus)
                || in.selfAskConflictPossible()) {
            return false;
        }
        return true;
    }

    public static boolean containsForbiddenUncitedLinkOrMarker(String text) {
        return text != null && FORBIDDEN_UNCITED_LINK_OR_MARKER.matcher(text).find();
    }

    /**
     * Cleans an uncited body candidate for CONDITIONAL_LOW_CONFIDENCE, REFERENCE_GENERAL_REASONING,
     * and uncited DEGRADED_PROVIDER_FALLBACK so zero hallucinated citations, URLs, diagnostics,
     * warning stubs, or question echoes remain. Returns null when no substantive prose survives.
     */
    public static String sanitizeUncitedSubstantiveBody(String userQuery, String rawCandidate) {
        String text = cleanUncitedBody(userQuery, rawCandidate);
        if (text == null || (text.length() < MIN_SUBSTANTIVE_CHARS && !isCompactWorkedOrTechnicalAnswer(text))) {
            return null;
        }
        return text;
    }

    // Only for an already selected low-risk direct explanation, never a rejected draft.
    static String sanitizeDirectPhaseChangeBody(String normalizedQuery, String rawCandidate) {
        if (!StringUtils.hasText(rawCandidate)) return null;
        String draft = DIRECT_CITATION.matcher(rawCandidate).replaceAll("");
        // A linked term can belong to a sentence. Never count link labels as independent prose.
        String prose = MARKDOWN_INLINE_LINK.matcher(draft).replaceAll("");
        prose = MARKDOWN_REF_LINK.matcher(prose).replaceAll("");
        String body = cleanUncitedBody(normalizedQuery, prose);
        boolean hadReferences = !prose.equals(rawCandidate) || containsForbiddenUncitedLinkOrMarker(rawCandidate);
        if (body == null || (hadReferences && body.length() < MIN_COMPACT_CHARS)) return null;
        String text = prose.equals(draft) ? body : cleanUncitedBody(normalizedQuery, draft);
        if (text == null || OutputSanitizer.isMissingBodyNotice(text)
                || text.matches("(?is)^(?:오류|에러|죄송|error\\b|exception\\b).*")
                || text.codePoints().noneMatch(Character::isLetter)) return null;
        String normalizedBody = KoreanQueryNormalizer.normalize(text).normalized().replaceFirst("[?!.？！。]+$", "");
        return normalizedQuery.replaceFirst("[?!.？！。]+$", "").equalsIgnoreCase(normalizedBody) ? null : text;
    }

    private static String cleanUncitedBody(String userQuery, String rawCandidate) {
        if (!StringUtils.hasText(rawCandidate)) return null;
        String text = new OutputSanitizer().sanitize(rawCandidate).content();
        if (!StringUtils.hasText(text)) return null;

        text = CITATION_LINK_OR_MARKER.matcher(text).replaceAll("");
        text = MARKDOWN_INLINE_LINK.matcher(text).replaceAll("${label}");
        text = MARKDOWN_REF_LINK.matcher(text).replaceAll("${label}");
        text = MARKDOWN_REF_DEF.matcher(text).replaceAll("");
        text = ANGLE_AUTOLINK.matcher(text).replaceAll("");
        text = RAW_HTTP_URL.matcher(text).replaceAll("");
        text = RAW_WWW_URL.matcher(text).replaceAll("");
        text = text.replaceAll("(?m)^>\\s*⚠️.*$", "")
                .replaceAll("(?m)^현재\\s*검색된\\s*자료만으로는\\s*직접적인\\s*인용\\s*근거를\\s*확보하지\\s*못했습니다\\.[^\\r\\n]*$", "")
                .replaceAll("(?m)^해당\\s*내용은\\s*직접적인\\s*출처로\\s*검증되지\\s*않았으므로[^\\r\\n]*$", "")
                .replaceAll("\\s+([.,;:?!])", "$1")
                .replaceAll("[ \\t]{2,}", " ")
                .replaceAll("(\\r?\\n){3,}", "\n\n")
                .strip();

        if (!StringUtils.hasText(text) || containsForbiddenUncitedLinkOrMarker(text)) return null;
        if (ABSTENTION_OR_ERROR_PREFIX.matcher(text).matches()) return null;
        if (StringUtils.hasText(userQuery)) {
            String normalizedQuery = userQuery.strip().replaceAll("\\s+", " ");
            String normalizedBody = text.strip().replaceAll("\\s+", " ");
            if (normalizedBody.equalsIgnoreCase(normalizedQuery)) return null;
        }
        return text;
    }

    private static boolean isCompactWorkedOrTechnicalAnswer(String text) {
        return text.length() >= MIN_COMPACT_CHARS && (text.contains("`") || text.contains("=") || text.contains("\n"));
    }

    public static String formatReferenceGeneralNoEvidence(String userQuery, String cleanBody) {
        String safeBody = sanitizeUncitedSubstantiveBody(userQuery, cleanBody);
        if (!StringUtils.hasText(safeBody)) return null;
        if (containsHangul(userQuery) || containsHangul(safeBody)) {
            return "현재 검색된 자료만으로는 직접적인 인용 근거를 확보하지 못했습니다. "
                    + "다만 일반적인 기술적 원리와 현재 확보된 정보를 바탕으로 다음과 같은 가능성을 설명할 수 있습니다.\n\n"
                    + safeBody
                    + "\n\n해당 내용은 직접적인 출처로 검증되지 않았으므로 참고용으로 활용하시기 바랍니다.";
        }
        return "Direct primary citations were not secured from the retrieved search results. "
                + "Based on established general technical principles, here is a practical reference explanation:\n\n"
                + safeBody
                + "\n\nThis response has not been verified against live primary citations, so please treat it as reference guidance.";
    }

    public static String formatLowConfidenceConditional(String userQuery, String cleanBody) {
        String safeBody = sanitizeUncitedSubstantiveBody(userQuery, cleanBody);
        if (!StringUtils.hasText(safeBody)) return null;
        if (containsHangul(userQuery) || containsHangul(safeBody)) {
            return "검색된 후보 자료의 유사도 또는 검증 신뢰도가 엄격한 인용 기준에 미치지 못했습니다. "
                    + "불확실성이 남아 있으므로 아래 조건부 설명을 참고용으로 확인해 주세요.\n\n"
                    + safeBody
                    + "\n\n이 답변은 직접 인용이 확정되지 않은 조건부 안내이며, 최신 사양·수치는 1차 공식 출처로 재확인하는 것이 안전합니다.";
        }
        return "Retrieved candidates fell below the strict citation confidence threshold, so uncertainty remains. "
                + "Subject to those conditions, here is a practical explanation:\n\n"
                + safeBody
                + "\n\nThis conditional explanation has no confirmed direct citations; verify current versions or figures against primary documentation.";
    }

    public static String formatProviderDegradedFallback(
            String userQuery,
            String body,
            String failureSummary,
            List<RagEvidenceMetadata> survivingCitedEvidence) {
        boolean hasSurvivingCitations = survivingCitedEvidence != null && !survivingCitedEvidence.isEmpty();
        String safeBody = hasSurvivingCitations
                ? retainBoundCitationsOnly(body, survivingCitedEvidence)
                : sanitizeUncitedSubstantiveBody(userQuery, body);
        if (!StringUtils.hasText(safeBody)) return null;
        String note = StringUtils.hasText(failureSummary) ? failureSummary.strip() : null;
        if (containsHangul(userQuery) || containsHangul(safeBody)) {
            String header = "검색 또는 외부 공급자 일부 장애로 확인 범위가 제한되어 이용 가능한 대체 경로를 바탕으로 답변드립니다."
                    + (note != null ? " (" + note + ")" : "");
            return header + "\n\n" + safeBody
                    + "\n\n장애로 인해 검증되지 않은 부분은 일반 기술 원리 기반 참고 정보이므로 1차 출처 확인이 필요할 수 있습니다.";
        }
        String header = "A partial search or external provider failure limited verification coverage; answering via surviving fallback paths."
                + (note != null ? " (" + note + ")" : "");
        return header + "\n\n" + safeBody
                + "\n\nParts not directly verified during the outage are reference guidance only.";
    }

    public static String formatPartialGroundedDistinguished(
            String userQuery,
            String citedSection,
            String reasoningAddon,
            List<RagEvidenceMetadata> boundCitations) {
        if (boundCitations == null || boundCitations.isEmpty()) return null;
        String cleanCited = retainBoundCitationsOnly(citedSection, boundCitations);
        if (!StringUtils.hasText(cleanCited) || !cleanCited.contains("](https://")) return null;
        String cleanAddon = sanitizeUncitedSubstantiveBody(userQuery, reasoningAddon);
        boolean hangul = containsHangul(userQuery) || containsHangul(cleanCited);
        StringBuilder sb = new StringBuilder();
        if (hangul) {
            sb.append("일부 핵심 근거만 확보되어 확인된 내용과 보충 추론을 구분하여 안내합니다.\n\n")
              .append("[확인된 근거 요약]\n").append(cleanCited);
            if (StringUtils.hasText(cleanAddon)) {
                sb.append("\n\n[일반 원리 기반 보충 추론 (직접 출처 미검증)]\n").append(cleanAddon);
            }
            sb.append("\n\n인용 링크가 붙은 문장 외의 보충 설명은 직접 출처로 검증되지 않은 참고용 내용입니다.");
        } else {
            sb.append("Only partial citations were secured; verified facts and general reasoning are separated below.\n\n")
              .append("[Verified Source Summary]\n").append(cleanCited);
            if (StringUtils.hasText(cleanAddon)) {
                sb.append("\n\n[General Technical Reasoning (Unverified)]\n").append(cleanAddon);
            }
            sb.append("\n\nOnly the cited statements are source-backed; treat the unverified reasoning section as reference guidance.");
        }
        return sb.toString();
    }

    private static String retainBoundCitationsOnly(String body, List<RagEvidenceMetadata> boundEvidence) {
        if (!StringUtils.hasText(body)) return null;
        String text = new OutputSanitizer().sanitize(body).content();
        if (!StringUtils.hasText(text)) return null;
        List<RagEvidenceMetadata> safeEvidence = boundEvidence == null ? List.of() : boundEvidence;
        Matcher m = Pattern.compile("\\[(?<marker>(?:W|V|D)\\d{1,3})]\\((?<url>https?://[^)\\s]+)\\)")
                .matcher(text);
        StringBuffer out = new StringBuffer();
        boolean keptLink = false;
        List<String> preservedTokens = new ArrayList<>();
        while (m.find()) {
            String marker = m.group("marker");
            String url = m.group("url");
            boolean matched = safeEvidence.stream().anyMatch(item -> item != null
                    && Objects.equals(marker, item.marker())
                    && Objects.equals(url, item.source()));
            if (matched) {
                keptLink = true;
                String placeholder = "AWXBOUNDCITE" + preservedTokens.size() + "TOKEN";
                preservedTokens.add(m.group(0));
                m.appendReplacement(out, Matcher.quoteReplacement(placeholder));
            } else {
                m.appendReplacement(out, "");
            }
        }
        m.appendTail(out);
        String cleaned = CITATION_LINK_OR_MARKER.matcher(out.toString()).replaceAll("");
        cleaned = MARKDOWN_INLINE_LINK.matcher(cleaned).replaceAll("${label}");
        cleaned = MARKDOWN_REF_LINK.matcher(cleaned).replaceAll("${label}");
        cleaned = ANGLE_AUTOLINK.matcher(cleaned).replaceAll("").strip();
        if (safeEvidence.isEmpty()) {
            cleaned = RAW_HTTP_URL.matcher(cleaned).replaceAll("");
            cleaned = RAW_WWW_URL.matcher(cleaned).replaceAll("").strip();
        }
        for (int i = 0; i < preservedTokens.size(); i++) {
            cleaned = cleaned.replace("AWXBOUNDCITE" + i + "TOKEN", preservedTokens.get(i));
        }
        if (!StringUtils.hasText(cleaned)) return null;
        if (!safeEvidence.isEmpty() && !keptLink) {
            List<String> validMarkers = new ArrayList<>();
            for (RagEvidenceMetadata item : safeEvidence) {
                if (item != null && StringUtils.hasText(item.marker()) && StringUtils.hasText(item.source())) {
                    validMarkers.add("[" + item.marker() + "](" + item.source() + ")");
                }
            }
            if (!validMarkers.isEmpty()) {
                cleaned = cleaned + " " + String.join(" ", validMarkers);
            }
        }
        return cleaned;
    }

    public static AnswerOutputPath classifyOutputPath(
            boolean releaseAllowed,
            boolean bodyMissing,
            String releaseStatus,
            String reasonCode,
            int publicCitationCount,
            boolean providerDegradedObserved,
            boolean presentationHeld) {
        if (presentationHeld || !releaseAllowed || bodyMissing || "HOLD".equalsIgnoreCase(releaseStatus)
                || "REJECT".equalsIgnoreCase(releaseStatus) || "WITHHELD".equalsIgnoreCase(releaseStatus)) {
            return AnswerOutputPath.RESTRICTED_OR_ACTIONABLE_LIMIT;
        }
        if (REASON_PROVIDER_DEGRADED.equals(reasonCode)) {
            return AnswerOutputPath.DEGRADED_PROVIDER_FALLBACK;
        }
        if (REASON_PARTIAL_DISTINGUISHED.equals(reasonCode)
                || REASON_GROUNDED_WEB_UNVERIFIED.equals(reasonCode)
                || "verification_supported_subset".equals(reasonCode)
                || "verification_cited_supported_subset".equals(reasonCode)
                || "verification_attributed_supported_subset".equals(reasonCode)) {
            return AnswerOutputPath.PARTIAL_GROUNDED_DISTINGUISHED;
        }
        if (REASON_LOW_CONFIDENCE_CONDITIONAL.equals(reasonCode)
                || "verification_conditional_technical_fallback".equals(reasonCode)
                || "verification_provisional_answer".equals(reasonCode)
                || "verification_unknown_release".equals(reasonCode)) {
            return AnswerOutputPath.CONDITIONAL_LOW_CONFIDENCE;
        }
        if (REASON_REFERENCE_GENERAL.equals(reasonCode)
                || REASON_COMPOSITE_GENERAL.equals(reasonCode)
                || "verification_insufficient_parametric_release".equals(reasonCode)
                || "general_background_without_verified_evidence".equals(reasonCode)) {
            return AnswerOutputPath.REFERENCE_GENERAL_REASONING;
        }
        if (providerDegradedObserved && publicCitationCount == 0) {
            return AnswerOutputPath.DEGRADED_PROVIDER_FALLBACK;
        }
        if ("evidence_unverified_release".equals(reasonCode) && publicCitationCount == 0) {
            return AnswerOutputPath.REFERENCE_GENERAL_REASONING;
        }
        return AnswerOutputPath.GROUNDED_FULL;
    }

    static boolean containsHangul(String text) {
        if (text == null) return false;
        for (int i = 0; i < text.length(); i++) {
            char ch = text.charAt(i);
            if ((ch >= 0xAC00 && ch <= 0xD7A3) || (ch >= 0x1100 && ch <= 0x11FF) || (ch >= 0x3130 && ch <= 0x318F)) {
                return true;
            }
        }
        return false;
    }
}
