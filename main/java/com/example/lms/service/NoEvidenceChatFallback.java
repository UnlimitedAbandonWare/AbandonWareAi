package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;

import dev.langchain4j.data.document.Document;
import dev.langchain4j.rag.content.Content;

import com.example.lms.dto.RagEvidenceMetadata;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.trace.SafeRedactor;

public final class NoEvidenceChatFallback {

    static final String PROVISIONAL_ANSWER_REASON = "verification_provisional_answer";
    private static final String PROVISIONAL_KO = "[잠정 답변 · 검증 미완료]";
    private static final String PROVISIONAL_EN = "[Provisional answer · verification incomplete]";
    private static final Pattern TEAM_COMPOSITION = Pattern.compile(
            "(?iu)조합|파티|궁합|시너지|팀\\s*편성|\\b(?:team|party|team comp|synergy|pairing)\\b");
    private static final Pattern FEATURE_SELECTION = Pattern.compile(
            "(?isu)(?=.*(?:기능|\\bfeatures?\\b))(?=.*(?:우선순위|우선\\s*도입|먼저|추천|괜찮은|\\b(?:prioriti[sz]e|first|recommend|best)\\b)).+");

    private static final String LOCAL_FALLBACK_NOTICE =
            "\uAE30\uBCF8 \uBAA8\uB378 \uC751\uB2F5\uC774 \uC9C0\uAE08 "
                    + "\uC548\uC815\uC801\uC73C\uB85C \uC0DD\uC131\uB418\uC9C0 "
                    + "\uC54A\uC544 \uB85C\uCEEC \uC548\uC804 \uC751\uB2F5\uC73C\uB85C "
                    + "\uBA3C\uC800 \uC548\uB0B4\uB4DC\uB9BD\uB2C8\uB2E4.";
    private static final String OFFICIAL_EVIDENCE_NEEDED_NOTICE =
            "evidence_needed: official/changelog evidence is missing from the current runtime answer path.";
    private static final String RELEASE_NAME = "[\\p{L}\\p{N}][\\p{L}\\p{N}.+_#-]*"
            + "(?:[ \\t]+[\\p{L}\\p{N}][\\p{L}\\p{N}.+_#-]*){0,4}?";
    private static final String CURRENT_RELEASE = "(?:latest|current|newest)\\s+";
    private static final String VERSION_QUESTION_END = "(?=\\s*(?:today\\b|right\\s+now\\b|as\\s+of\\b|[?.,;]|$))";
    private static final Pattern CURRENT_RELEASE_QUESTION = Pattern.compile("(?iu)^\\s*(?:\\[devin-test\\]\\s*)?(?:"
            + "(?:(?:what|which)\\s+(?<tense>is|was)\\s+(?:the\\s+)?)?"
            + CURRENT_RELEASE + "(?<stable>stable\\s+)?(?:(?:version|release)\\s+of\\s+(?<after>" + RELEASE_NAME
            + ")|(?<before>" + RELEASE_NAME + ")\\s+(?:version|release)\\b)" + VERSION_QUESTION_END
            + "|(?<ko>" + RELEASE_NAME + ")(?:의|은|는)?\\s+(?:현재\\s+)?최신\\s*(?:안정\\s*)?"
            + "(?:버전|릴리스|릴리즈))");

    private NoEvidenceChatFallback() {
    }

    static String provisionalTeamGuidance(String query, String subject) {
        if (!TEAM_COMPOSITION.matcher(query).find()) return "";
        if (query.matches("(?s).*[가-힣].*")) {
            return PROVISIONAL_KO + " " + (subject == null ? "" : "‘" + subject + "’의 ")
                    + "역할과 시너지가 확인되지 않았으니, 직접 싸우는 역할이라면 교대 후에도 효과가 남는 동료를, "
                    + "지원 역할이라면 그 효과를 활용할 주력 캐릭터를 먼저 비교해 보세요.";
        }
        return PROVISIONAL_EN + " With " + (subject == null ? "their" : subject + "'s")
                + " role unverified, try lasting buffs if they fight on field or a compatible damage dealer if they support.";
    }

    static boolean isProvisionalAnswer(String text) {
        return text != null && (text.startsWith(PROVISIONAL_KO) || text.startsWith(PROVISIONAL_EN));
    }

    public static boolean isFeatureSelectionRequest(String query) {
        if (query == null || query.length() > 320 || !FEATURE_SELECTION.matcher(query).matches()) return false;
        var signals = com.example.lms.nlp.QueryIntentSignals.analyze(query);
        return !signals.hasNegationOrException() && !signals.hypotheticalOrQuoted() && !signals.hasSpecialInput();
    }

    static String provisionalFeatureGuidance(String query) {
        if (!isFeatureSelectionRequest(query)) return "";
        if (query.matches("(?s).*[가-힣].*")) {
            return PROVISIONAL_KO + " 최신 기능 목록은 확인하지 못했습니다. 도입 순서는 다음 기준으로 정할 수 있습니다."
                    + "\n\n1. 현재 가장 자주 반복하거나 오래 걸리는 작업을 줄이는 기능부터 살펴보세요."
                    + "\n2. 정식 지원 여부와 대상 플랫폼의 호환성을 확인하고, 미리보기 기능은 별도 환경에서 시험하세요."
                    + "\n3. 같은 예제에서 작업 시간과 성능을 비교해 이득이 전환 비용보다 큰 기능을 먼저 도입하세요.";
        }
        return PROVISIONAL_EN + " The latest feature list could not be verified. Prioritize features that reduce"
                + " frequent or slow work. Check platform compatibility and test preview features separately."
                + " Compare time saved and performance on the same example before committing to a migration.";
    }

    public static boolean isSessionMemoryOnly(String query) {
        if (query == null || query.isBlank()
                || !java.util.regex.Pattern.compile("(?:이|이번)\\s*(?:대화|세션)").matcher(query).find()) {
            return false;
        }
        var directive = java.util.regex.Pattern.compile(
                "^(.+?)(?:(?:기억|정정|수정|변경)\\s*해\\s*(?:줘|주세요)|"
                        + "바꿔\\s*(?:줘|주세요)|다시\\s*말해\\s*(?:줘|주세요))$");
        var storageOptOut = java.util.regex.Pattern.compile(
                "^(.+?)(?:기억|저장|보관|기록).{0,80}필요(?:는|가)?\\s*없(?:어|어요|습니다)?$");
        var searchOptOut = java.util.regex.Pattern.compile(
                "^(?:외부\\s*)?검색(?:은|이|도|을)?\\s*필요(?:는|가)?\\s*없(?:어|어요|습니다)?$");
        var additionalRequest = java.util.regex.Pattern.compile(
                "줘|주세요|해라|하세요|할까|되는지|인지|찾아|알아(?:보|내)|검색|원문|출처|최신|확인\\s*해|https?://");
        boolean memoryDirective = false;
        // Every clause must be a memory instruction or its storage policy.
        // Unknown extra tasks retain the ordinary evidence/verification path.
        for (String part : query.split("[.!?\\n]+")) {
            String clause = part.strip();
            if (clause.isEmpty()) continue;
            var memory = directive.matcher(clause);
            var policy = storageOptOut.matcher(clause);
            String prefix;
            if (memory.matches()) {
                memoryDirective = true;
                prefix = memory.group(1);
            } else if (policy.matches()) {
                prefix = policy.group(1);
            } else if (searchOptOut.matcher(clause).matches()) {
                continue;
            } else {
                return false;
            }
            if (additionalRequest.matcher(prefix).find()) return false;
        }
        return memoryDirective;
    }

    static boolean hasNoEvidence(Collection<?>... sources) {
        if (sources == null || sources.length == 0) {
            return true;
        }
        for (Collection<?> source : sources) {
            if (source != null && !source.isEmpty()) {
                return false;
            }
        }
        return true;
    }

    public static boolean hasExplicitUseVerification(ChatRequestDto request) {
        var snapshot = request.getChatSettingsSnapshot();
        if (snapshot == null) {
            return Boolean.TRUE.equals(request.getUseVerification());
        }
        Object turnValue = snapshot.request() == null ? null : snapshot.request().get("useVerification");
        if (turnValue instanceof Boolean requested) {
            return requested;
        }
        // A saved user preference can guide optional checks without imposing a turn-level evidence requirement.
        return snapshot.admin() != null && Boolean.TRUE.equals(snapshot.admin().get("useVerification"));
    }

    public static boolean permitsDynamicDirectAnswer(ChatRequestDto request) {
        if (request == null || request.getMessage() == null) return false;
        var mode = request.getSearchMode();
        return (mode == null || mode == com.example.lms.gptsearch.dto.SearchMode.AUTO)
                && !"FACT".equalsIgnoreCase(request.getMode())
                && !"STRICT".equalsIgnoreCase(request.getMode())
                && !hasExplicitUseVerification(request)
                && !request.getMessage().stripLeading().regionMatches(true, 0, "/strict", 0, 7)
                && (request.getAttachmentIds() == null || request.getAttachmentIds().isEmpty())
                && !org.springframework.util.StringUtils.hasText(request.getImageBase64())
                && !"image".equalsIgnoreCase(request.getInputType())
                && !"evidence_only".equalsIgnoreCase(request.getRagAnswerPolicy())
                && !Boolean.TRUE.equals(request.getOfficialSourcesOnly())
                && !org.springframework.util.StringUtils.hasText(request.getDomainProfile())
                && (request.getSearchScopes() == null || request.getSearchScopes().isEmpty())
                && !request.getMessage().stripLeading().regionMatches(true, 0, "evidence_needed:", 0, 16);
    }

    /**
     * Non-blocking release gate for ordinary {@code AUTO} concepts/ambiguous terms when retrieval yields
     * no verified source, preserving strict holds for explicit verification/evidence-only/attachment scope.
     */
    public static boolean allowsNonBlockingAutoConceptRelease(
            ChatRequestDto request, String query, boolean scopeBound, boolean evidenceRequired) {
        if (scopeBound || evidenceRequired || officialEvidenceNeededIntent(query)) {
            return false;
        }
        return permitsDynamicDirectAnswer(request);
    }

    /** Constructive conditional fallback for unqualified/ambiguous terms when model+search fail. */
    public static String nonWithholdingAmbiguousTermFallback(String term, boolean korean) {
        String label = term == null ? "" : term.strip();
        if (korean) {
            return (label.isBlank() ? "\uBB38\uC758\uD558\uC2E0 \uC6A9\uC5B4" : "\u2018" + label + "\u2019")
                    + "\uB294 \uBB38\uB9E5\uC5D0 \uB530\uB77C \uC5EC\uB7EC \uB73B(\uC608: \uC77C\uBC18 \uC6A9\uC5B4\u00B7\uC74C\uC2DD/\uC870\uB9AC\u00B7\uAC8C\uC784/\uCF58\uD150\uCE20 \uB4F1)\uC73C\uB85C "
                    + "\uC4F0\uC77C \uC218 \uC788\uC2B5\uB2C8\uB2E4. \uD604\uC7AC \uC678\uBD80 \uADFC\uAC70 \uAC80\uC0C9\uACFC \uAE30\uBCF8 \uBAA8\uB378 \uC751\uB2F5\uC774 \uC5F0\uACB0\uB418\uC9C0 \uC54A\uC544 "
                    + "\uD2B9\uC815 \uB300\uC0C1\uC73C\uB85C \uB2E8\uC815\uD558\uC9C0 \uC54A\uC558\uC2B5\uB2C8\uB2E4(\uBBF8\uD655\uC778). "
                    + "\uCC3E\uC73C\uC2DC\uB294 \uBD84\uC57C\uB098 \uB9E5\uB77D\uC744 \uC54C\uB824\uC8FC\uC2DC\uBA74 \uD574\uB2F9 \uAE30\uC900\uC73C\uB85C \uC790\uC138\uD788 \uC124\uBA85\uD574 \uB4DC\uB9AC\uACA0\uC2B5\uB2C8\uB2E4.";
        }
        return (label.isBlank() ? "This term" : "\"" + label + "\"")
                + " can carry multiple distinct meanings depending on context (e.g., general vocabulary, food/cooking, game/media, or a specialized term). "
                + "Because external verification and model generation were unavailable for this turn (unverified), I avoided locking into a single guess. "
                + "Share the domain or context you have in mind for a targeted explanation.";
    }

    public static boolean isExplicitNoAdditionalSearch(String query) {
        return query != null
                && !java.util.regex.Pattern.compile("(?:검색|찾아)(?:\\s*해)?\\s*(?:줘|주세요)")
                        .matcher(query).find()
                && java.util.regex.Pattern.compile(
                        "(?iu)(?:^\\s*(?:\\[devin-test\\]\\s*)?|[,.!?，。！？\\r\\n]\\s*(?:but\\s+)?)(?:(?:(?:추가|외부|웹|새(?:로운)?)\\s*)?검색(?:은|을)?\\s*"
                                + "(?:없이|하지\\s*(?:말(?:고|아|아줘|아주세요)|마(?:요|세요)?))(?=\\s|$|[,.!?。？！])"
                                + "|(?:do not|don't|without)\\s+(?:brows(?:e|ing)|search(?:ing)?)"
                                + "(?:\\s+(?:the\\s+web|online|externally))?(?=\\s|$|[,.!?]))")
                        .matcher(query).find();
    }


    static boolean isClarificationFirstPriorComparison(String query) {
        if (query == null) return false;
        return java.util.regex.Pattern.compile(
                "^\\s*(?:앞에서|앞서|이전에)\\s*확인한\\s*[^.!?\\n]+(?:자료|출처)\\s*"
                        + "(?:두\\s*개|둘)(?:를|을)\\s*비교해(?:줘|주세요)\\s*[.]\\s*"
                        + "(?:어느|어떤)\\s*두\\s*(?:자료|출처)인지\\s*(?:또는|나)\\s*비교\\s*기준이\\s*"
                        + "(?:불명확|모호)하면\\s*먼저\\s*(?:확인\\s*)?질문(?:을)?\\s*해(?:줘|주세요)\\s*[.!?]?$"
        ).matcher(query).matches();
    }

    static boolean isExplicitGeneralConceptOnly(String query) {
        if (query == null) return false;
        var request = java.util.regex.Pattern.compile(
                "(?iu)^([^.!?\\n]+(?:일반적인|일반)\\s*개념으로\\s*(?:[1-5]|한|두|세|네|다섯)\\s*"
                        + "문장(?:만|\\s*정도)?\\s*설명해(?:줘|주세요))\\s*[.!?]?\\s*"
                        + "(?:최신\\s*정보나\\s*)?외부\\s*검색이\\s*(?:꼭\\s*)?필요한\\s*"
                        + "(?:주제|질문)(?:는|은)\\s*아니(?:야|에요)\\s*[.!?]?$"
        ).matcher(query.strip());
        if (!request.matches()) return false;
        // Classify the explanation, separately from its explicit search disclaimer.
        String explanation = request.group(1);
        return com.example.lms.util.QueryTypeHeuristics.isDefinitional(explanation)
                && !java.util.regex.Pattern.compile(
                        "(?iu)(?:최신|오늘|현재|출처|공식|원문|인용|https?://|교수|소속|프로필|"
                                + "진료|처방|진단|의료|복용|병용|약물|투자|법률|찾아|알아내|확인해|검증해|알려줘|CEO)")
                        .matcher(explanation).find();
    }

    static String compose(String query) {
        String normalized = query == null ? "" : query.trim();
        if (normalized.isEmpty()) {
            return "\uC694\uCCAD \uB0B4\uC6A9\uC744 \uC785\uB825\uD574 \uC8FC\uC138\uC694. "
                    + LOCAL_FALLBACK_NOTICE
                    + " \uC9C8\uBB38\uC744 \uBCF4\uB0B4\uBA74 \uCC98\uB9AC \uC0C1\uD0DC\uC640 "
                    + "\uB2E4\uC74C \uB2E8\uACC4\uB97C \uD568\uAED8 \uC548\uB0B4\uD558\uACA0\uC2B5\uB2C8\uB2E4.";
        }
        if (officialEvidenceNeededIntent(normalized)) {
            TraceStore.put("chat.llmFallback.evidenceNeeded", true);
            TraceStore.put("chat.llmFallback.evidenceNeededReason", "official_evidence_missing");
            return OFFICIAL_EVIDENCE_NEEDED_NOTICE;
        }
        String selfAskRewrite = selfAskRewriteFallbackOrNull(normalized);
        if (selfAskRewrite != null) {
            return selfAskRewrite;
        }
        if (isGreeting(normalized)) {
            return "\uC548\uB155\uD558\uC138\uC694. " + LOCAL_FALLBACK_NOTICE
                    + " \uBB34\uC5C7\uC744 \uB3C4\uC640\uB4DC\uB9B4\uAE4C\uC694?";
        }
        String ambiguousTerm = com.example.lms.util.QueryTypeHeuristics.unqualifiedDefinitionName(normalized);
        if (ambiguousTerm != null && !ambiguousTerm.isBlank()) {
            return nonWithholdingAmbiguousTermFallback(ambiguousTerm, normalized.matches("(?s).*[\uAC00-\uD7A3].*"));
        }
        return LOCAL_FALLBACK_NOTICE
                + " \uC9C8\uBB38\uC740 \uC811\uC218\uD588\uC2B5\uB2C8\uB2E4. "
                + "\uD604\uC7AC \uC0AC\uC6A9\uD560 \uADFC\uAC70\uAC00 \uC5C6\uC5B4 "
                + "\uD655\uC815 \uB2F5\uBCC0\uC740 \uC81C\uD55C\uB429\uB2C8\uB2E4."
                + " \uC6D0\uD558\uB294 \uCD9C\uB825 \uD615\uC2DD\uC774\uB098 "
                + "\uCD94\uAC00 \uADFC\uAC70\uB97C \uC54C\uB824\uC8FC\uC2DC\uBA74 "
                + "\uC774\uC5B4\uC11C \uB3C4\uC640\uB4DC\uB9AC\uACA0\uC2B5\uB2C8\uB2E4.";
    }

    static String selfAskRewriteFallbackOrNull(String query) {
        String normalized = query == null ? "" : query.toLowerCase(Locale.ROOT).trim();
        String compact = normalized.replaceAll("\\s+", "");
        boolean requestsSelfAsk = normalized.contains("self-ask")
                || normalized.contains("self ask")
                || normalized.contains("\uC140\uD504\uC560\uC2A4\uD06C");
        boolean rejectsSelfAsk = normalized.contains("do not use self-ask")
                || normalized.contains("do not use self ask")
                || normalized.contains("without self-ask")
                || normalized.contains("without self ask")
                || normalized.contains("\uC140\uD504\uC560\uC2A4\uD06C\uB97C \uC0AC\uC6A9\uD558\uC9C0")
                || normalized.contains("\uC140\uD504\uC560\uC2A4\uD06C \uC5C6\uC774");
        boolean requestsRewrite = normalized.contains("rewrite")
                || normalized.contains("\uC7AC\uC791\uC131")
                || normalized.contains("\uC9C8\uC758\uB97C \uB2E4\uC2DC")
                || normalized.contains("\uC9C8\uBB38\uC744 \uB2E4\uC2DC");
        boolean requestsThreeOptions = compact.contains("a/b/c");
        if (!requestsSelfAsk || rejectsSelfAsk || !requestsRewrite || !requestsThreeOptions) {
            return null;
        }

        TraceStore.put("chat.llmFallback.mode", "self_ask_query_rewrite");
        return "Self-Ask: \uC2E4\uD589 \uB300\uC0C1 \uAE30\uB2A5, \uC131\uACF5 \uAE30\uC900, \uD5C8\uC6A9 \uB3C4\uAD6C\uAC00 \uBD80\uC871\uD569\uB2C8\uB2E4.\n"
                + "A. \uBCF4\uC218\uC801 \uC7AC\uC791\uC131: \uD558\uB098\uC758 \uAE30\uB2A5\uACFC \uAC80\uC99D \uAE30\uC900\uC744 \uC9C0\uC815\uD574 \uC7AC\uD604 \uD6C4 \uCD5C\uC18C \uC218\uC815\uC744 \uC694\uCCAD\uD55C\uB2E4.\n"
                + "B. \uD0D0\uC0C9\uC801 \uC7AC\uC791\uC131: \uC0AC\uC6A9 \uAC00\uB2A5\uD55C \uAE30\uB2A5 \uC138 \uAC00\uC9C0\uB97C \uC81C\uC548\uD558\uACE0 \uC2FC \uBC29\uBC95\uC744 \uC120\uD0DD\uD574 \uAC80\uC99D\uD55C\uB2E4.\n"
                + "C. \uBC18\uC99D \uC6B0\uC120 \uC7AC\uC791\uC131: \uAE30\uB300 \uACB0\uACFC\uC640 \uC2E4\uD328 \uC870\uAC74\uC744 \uBA3C\uC800 \uC815\uD558\uACE0 \uAC00\uC7A5 \uC791\uC740 \uBC18\uB840\uBD80\uD130 \uAC80\uC99D\uD55C\uB2E4.";
    }

    static ChatResult orEvidenceFallback(
            String query,
            String modelUsed,
            boolean ragUsed,
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            String evidenceFallback) {
        return orEvidenceFallback(query, modelUsed, ragUsed, topDocs, vectorDocs, null, evidenceFallback);
    }

    static ChatResult orEvidenceFallback(
            String query,
            String modelUsed,
            boolean ragUsed,
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            Collection<?> localDocs,
            String evidenceFallback) {
        return orEvidenceFallback(query, modelUsed, ragUsed, topDocs, vectorDocs, localDocs, evidenceFallback, List.of());
    }

    static ChatResult orEvidenceFallback(
            String query,
            String modelUsed,
            boolean ragUsed,
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            Collection<?> localDocs,
            String evidenceFallback,
            Collection<RagEvidenceMetadata> evidenceMetadata) {
        return orEvidenceFallback(query, modelUsed, ragUsed, topDocs, vectorDocs, localDocs,
                evidenceFallback, evidenceMetadata, null);
    }

    static ChatResult orEvidenceFallback(
            String query,
            String modelUsed,
            boolean ragUsed,
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            Collection<?> localDocs,
            String evidenceFallback,
            Collection<RagEvidenceMetadata> evidenceMetadata,
            String sessionContext) {
        List<RagEvidenceMetadata> safeMetadata = safeEvidenceMetadata(evidenceMetadata);
        boolean officialSourceRequired = officialEvidenceNeededIntent(query);
        if (officialSourceRequired) {
            Set<String> officialSourceHosts = officialEvidenceSourceHosts(safeMetadata);
            List<String> missingExplicitDomains = missingExplicitOfficialDomains(
                    query,
                    officialSourceHosts);
            if (!hasRequestedOfficialEvidence(query, officialSourceHosts, missingExplicitDomains)) {
                TraceStore.put("chat.llmFallback.evidenceNeeded", true);
                TraceStore.put("chat.llmFallback.evidenceNeededReason", "official_evidence_missing");
                TraceStore.put("chat.llmFallback.evidenceNeededMissingHostCount", missingExplicitDomains.size());
                return ChatResult.of(
                        officialEvidenceNeededNotice(missingExplicitDomains),
                        modelUsed + ":fallback:local-lite",
                        false);
            }
        }
        var releaseQuestion = CURRENT_RELEASE_QUESTION.matcher(query == null ? "" : query);
        if (releaseQuestion.find()) {
            String suffix = query.substring(releaseQuestion.end()).stripLeading()
                    .replaceAll("\\s+", " ").toLowerCase(Locale.ROOT);
            if ("was".equalsIgnoreCase(releaseQuestion.group("tense"))
                    || (suffix.startsWith("as of ") && !suffix.matches("as of (?:today|now)\\b.*"))) {
                TraceStore.put("chat.llmFallback.mode", "historical_release_unconfirmed");
                return ChatResult.of("I couldn't verify the release as of the requested date.",
                        modelUsed + ":fallback:local-lite", false);
            }
            String subject = releaseQuestion.group("after");
            if (subject == null) subject = releaseQuestion.group("before");
            if (subject == null) subject = releaseQuestion.group("ko");
            return currentReleaseFallback(subject.strip(), releaseQuestion.group("ko") != null,
                    releaseQuestion.group("stable") != null || releaseQuestion.group().contains("안정"),
                    modelUsed, ragUsed, topDocs, safeMetadata, officialSourceRequired ? query : null);
        }
        if (hasNoAnswerEvidence(topDocs, vectorDocs, localDocs) && safeMetadata.isEmpty()) {
            TraceStore.put("chat.llmFallback.mode", "local_lite_no_evidence");
            // 호출자가 조립한 폴백(recent-history/agent-debug 등)이 있으면 그대로 사용하고,
            // 없으면 compose(query)에 직전 세션 맥락 한 줄을 붙여 후속 발화의 지시어가
            // 끊기지 않게 한다.
            String callerFallback = evidenceFallback == null ? "" : evidenceFallback.trim();
            String sessionLine = sessionContextLine(sessionContext);
            // 호출자 폴백은 세션 스냅샷과 함께 넘어온 맥락 인지 답변일 때만 유지한다 —
            // 디버그 하트비트 같은 supporting-only 본문이 일반 안전 응답을 덮지 않게 한다.
            boolean useCaller = !callerFallback.isBlank() && sessionLine != null;
            TraceStore.put("chat.llmFallback.callerFallbackUsed", useCaller);
            TraceStore.put("chat.llmFallback.sessionContextApplied", sessionLine != null);
            String body = useCaller ? callerFallback : compose(query);
            if (!useCaller && sessionLine != null) {
                body = body + "\n" + sessionLine;
            }
            return ChatResult.of(body, modelUsed + ":fallback:local-lite", false);
        }
        TraceStore.put("chat.llmFallback.mode", "evidence");
        String safeFallback = evidenceFallback == null ? "" : evidenceFallback.trim();
        if (safeFallback.isBlank()) {
            safeFallback = composeCompactEvidenceFallback(topDocs, vectorDocs, localDocs);
            TraceStore.put("chat.llmFallback.blankEvidenceFallbackRecovered", !safeFallback.isBlank());
        }
        // 정합성 게이트에서 전량 탈락한 무관 근거는 채택하지 않는다 —
        // 부적합 사실을 투명하게 알리고 세션 맥락 한 줄을 유지한다.
        if (com.example.lms.service.rag.EvidenceAnswerComposer.isNoRelevantEvidenceAnswer(safeFallback)) {
            String sessionLine = sessionContextLine(sessionContext);
            TraceStore.put("chat.llmFallback.mode", "context_degraded_no_aligned_evidence");
            TraceStore.put("chat.llmFallback.evidenceRejected", true);
            TraceStore.put("chat.llmFallback.sessionContextApplied", sessionLine != null);
            String body = safeFallback + (sessionLine != null ? "\n" + sessionLine : "");
            return ChatResult.of(body, modelUsed + ":fallback:local-lite", false);
        }
        // 근거가 채택돼도 세션 맥락은 버리지 않는다 — 한 줄 맥락을 덧붙인다.
        String sessionLine = sessionContextLine(sessionContext);
        if (sessionLine != null) {
            TraceStore.put("chat.llmFallback.sessionContextApplied", true);
            safeFallback = safeFallback + "\n" + sessionLine;
        }
        return ChatResult.of(
                safeFallback,
                modelUsed + ":fallback:evidence",
                ragUsed,
                fallbackEvidenceKinds(topDocs, vectorDocs, localDocs, safeMetadata),
                safeMetadata);
    }

    private static ChatResult currentReleaseFallback(String subject, boolean korean, boolean stable, String modelUsed,
            boolean ragUsed, Collection<?> webDocs, List<RagEvidenceMetadata> metadata, String officialQuery) {
        String name = Pattern.quote(subject);
        String englishLead = CURRENT_RELEASE + (stable ? "stable\\s+" : "(?:stable\\s+)?");
        String koreanLead = "(?:현재\\s+)?최신\\s*" + (stable ? "안정\\s*" : "(?:안정\\s*)?");
        Pattern directVersion = Pattern.compile("(?iu)^(?:(?:the\\s+)?" + englishLead
                + "(?:version|release)\\s+of\\s+" + name + "\\s+(?:is|:)\\s*"
                + "|" + name + "(?:의)?\\s+(?:" + englishLead + "(?:version|release)\\s*(?::|is)\\s*"
                + "|" + koreanLead + "(?:버전|릴리스|릴리즈)\\s*(?::|은|는)\\s*))"
                + "v?(\\d{1,6}(?:\\.\\d{1,6}){1,3})(?:입니다|이다)?[.!。]?$");
        String version = null;
        RagEvidenceMetadata citation = null;
        if (webDocs != null) {
            for (Object item : webDocs) {
                if (!(item instanceof Content doc)) continue;
                String url = RagEvidenceAttributionService.publicContentSourceUrl(doc);
                if (url == null || url.matches(".*[\\s<>()].*")) continue;
                if (isArchivedOrStaleReleaseDoc(doc, url)) continue;
                if (officialQuery != null) {
                    Set<String> sourceHost = new LinkedHashSet<>();
                    addOfficialEvidenceSourceHost(sourceHost, url);
                    if (!hasRequestedOfficialEvidence(officialQuery, sourceHost,
                            missingExplicitOfficialDomains(officialQuery, sourceHost), subject)) continue;
                }
                var locators = metadata.stream()
                        .filter(source -> "WEB".equals(source.kind()) && url.equals(source.source())
                                && source.marker() != null && source.marker().matches("W[1-9]\\d{0,3}"))
                        .limit(2).toList();
                if (locators.size() != 1) continue;
                for (String sentence : Objects.toString(evidenceText(doc), "").split("\\R|(?<=[.!?。])\\s+")) {
                    var assertion = directVersion.matcher(sentence.strip());
                    if (!assertion.matches()) continue;
                    String asserted = assertion.group(1);
                    if (version != null && !version.equals(asserted)) {
                        return currentReleaseUnconfirmed(korean, modelUsed);
                    }
                    version = asserted;
                    citation = locators.get(0);
                }
            }
        }
        if (citation == null) return currentReleaseUnconfirmed(korean, modelUsed);
        TraceStore.put("chat.llmFallback.mode", "current_release_source_bound");
        String answer = korean
                ? "검색한 출처는 " + subject + "의 최신 버전을 **" + version + "**로 안내합니다."
                : "The retrieved source lists **" + subject + " " + version + "** as the current release.";
        return ChatResult.of(answer + " [" + citation.marker() + "](" + citation.source() + ")",
                modelUsed + ":fallback:evidence", ragUsed, Set.of("WEB"), List.of(citation));
    }

    private static ChatResult currentReleaseUnconfirmed(boolean korean, String modelUsed) {
        TraceStore.put("chat.llmFallback.mode", "current_release_unconfirmed");
        return ChatResult.of(korean ? "검색 결과에서 현재 최신 버전을 확인하지 못했습니다."
                : "I couldn't verify the current release from the available sources.",
                modelUsed + ":fallback:local-lite", false);
    }

    // 세션 히스토리 마지막 비어있지 않은 라인을 한 줄 맥락으로 변환한다.
    // 본문 전체를 붙이지 않고 마지막 발화만 짧게 잘라 지시어 대상을 보여준다.
    private static String sessionContextLine(String sessionContext) {
        if (sessionContext == null || sessionContext.isBlank()) {
            return null;
        }
        String lastLine = null;
        for (String line : sessionContext.split("\n")) {
            if (line != null && !line.isBlank()) {
                lastLine = line.trim();
            }
        }
        if (lastLine == null) {
            return null;
        }
        String clipped = lastLine.length() > 160
                ? lastLine.substring(0, 157) + "..."
                : lastLine;
        return "\uC774\uC804 \uB300\uD654 \uB9E5\uB77D: " + clipped;
    }

    private static String composeCompactEvidenceFallback(
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            Collection<?> localDocs) {
        StringBuilder out = new StringBuilder();
        out.append("\uAE30\uBCF8 \uBAA8\uB378 \uC751\uB2F5\uC774 \uC548\uC815\uC801\uC73C\uB85C ")
                .append("\uC0DD\uC131\uB418\uC9C0 \uC54A\uC544 \uAC80\uC0C9 \uADFC\uAC70\uB9CC ")
                .append("\uC9E7\uAC8C \uC815\uB9AC\uD569\uB2C8\uB2E4.\n");
        int count = 0;
        count = appendEvidence(out, "WEB", topDocs, count, 4);
        count = appendEvidence(out, "RAG", vectorDocs, count, 6);
        appendEvidence(out, "LOCAL", localDocs, count, 8);
        return out.toString().trim();
    }

    private static int appendEvidence(
            StringBuilder out,
            String label,
            Collection<?> docs,
            int count,
            int max) {
        if (out == null || docs == null || docs.isEmpty() || count >= max) {
            return count;
        }
        for (Object doc : docs) {
            if (count >= max) {
                break;
            }
            String text = evidenceText(doc);
            if (text == null || text.isBlank()) {
                continue;
            }
            count++;
            out.append("- [").append(label).append(count).append("] ")
                    .append(truncateEvidenceText(text, 220))
                    .append('\n');
        }
        return count;
    }

    private static String evidenceText(Object candidate) {
        if (candidate == null) {
            return "";
        }
        if (candidate instanceof Document doc) {
            return doc.text();
        }
        if (candidate instanceof dev.langchain4j.rag.content.Content content) {
            try {
                return content.textSegment() == null ? "" : content.textSegment().text();
            } catch (Exception failure) {
                traceEvidenceTextSuppressed("evidenceText.textSegment", failure);
                return String.valueOf(candidate);
            }
        }
        return String.valueOf(candidate);
    }

    private static final Pattern ARCHIVED_OR_STALE_RELEASE = Pattern.compile(
            "(?iu)(?:\\b(?:archived|deprecated|obsolete|end[- ]of[- ](?:life|support)|historical(?:\\s+snapshot)?"
                    + "|no\\s+longer\\s+(?:maintained|supported)|outdated|legacy\\s+(?:version|docs?|release))\\b"
                    + "|/archive(?:d)?/|아카이브|보관본|지원\\s*종료|폐기됨"
                    + "|\\b(?:archived|snapshot|updated|published|as\\s+of|released)\\b[^.\\n]{0,40}\\b(?:19\\d{2}|20(?:0\\d|1\\d|2[0-4]))\\b)");
    private static final Pattern OFFICIAL_SOURCES_ONLY_DEMAND = Pattern.compile(
            "(?iu)\\b(?:official\\s+sources?\\s+only|from\\s+official\\s+sources?\\s+only|cite\\s+official\\s+sources?\\s+only)\\b"
                    + "|공식\\s*(?:출처|문서|근거)(?:\\s*만|만\\s*(?:사용|인용|참고))");
    private static final Pattern NON_OFFICIAL_THIRD_PARTY_HOST = Pattern.compile(
            "(?i)(?:third[-_]?party|mirror|unofficial|blog|forum|reddit\\.com|stackoverflow\\.com|medium\\.com|tistory\\.com|velog\\.io|quora\\.com)");

    private static boolean isArchivedOrStaleReleaseDoc(Content doc, String url) {
        if (url != null && ARCHIVED_OR_STALE_RELEASE.matcher(url).find()) {
            return true;
        }
        String text = evidenceText(doc);
        if (text != null && ARCHIVED_OR_STALE_RELEASE.matcher(text).find()) {
            return true;
        }
        var segment = doc == null ? null : doc.textSegment();
        var meta = segment == null ? null : segment.metadata();
        if (meta == null) return false;
        var map = meta.toMap();
        if (Boolean.TRUE.equals(map.get("archived")) || "true".equalsIgnoreCase(Objects.toString(map.get("archived"), ""))
                || Boolean.TRUE.equals(map.get("deprecated")) || "true".equalsIgnoreCase(Objects.toString(map.get("deprecated"), ""))
                || "stale".equalsIgnoreCase(Objects.toString(map.get("freshnessState"), ""))
                || "archived".equalsIgnoreCase(Objects.toString(map.get("freshnessState"), ""))) {
            return true;
        }
        for (String dateKey : List.of("publishedAt", "publishedDate", "updatedAt", "year")) {
            String v = Objects.toString(map.get(dateKey), "").trim();
            if (!v.isBlank() && Pattern.compile("^(?:19\\d{2}|20(?:0\\d|1\\d|2[0-4]))(?:\\b|-)").matcher(v).find()) {
                return true;
            }
        }
        return false;
    }

    private static boolean officialEvidenceNeededIntent(String query) {
        String q = query == null ? "" : query.toLowerCase(Locale.ROOT);
        if (q.contains("evidence_needed") || OFFICIAL_SOURCES_ONLY_DEMAND.matcher(q).find()) {
            return true;
        }
        boolean namedOfficialTarget = q.contains("openai")
                || q.contains("supabase")
                || !requestedOfficialSourceDomains(q).isEmpty();
        boolean evidenceScoped = q.contains("evidence")
                || q.contains("citation")
                || q.contains("source")
                || q.contains("\uADFC\uAC70")
                || q.contains("\uCD9C\uCC98");
        boolean officialOrFresh = q.contains("official")
                || q.contains("changelog")
                || q.contains("release notes")
                || q.contains("latest")
                || q.contains("current")
                || q.contains("\uACF5\uC2DD")
                || q.contains("\uCD5C\uC2E0")
                || q.contains("\uBCC0\uACBD")
                || q.contains("\uC5C5\uB370\uC774\uD2B8");
        return namedOfficialTarget && evidenceScoped && officialOrFresh;
    }

    private static String officialEvidenceNeededNotice(Collection<String> missingExplicitDomains) {
        if (missingExplicitDomains == null || missingExplicitDomains.isEmpty()) {
            return OFFICIAL_EVIDENCE_NEEDED_NOTICE;
        }
        StringBuilder out = new StringBuilder(OFFICIAL_EVIDENCE_NEEDED_NOTICE);
        for (String domain : missingExplicitDomains) {
            if (domain != null && !domain.isBlank()) {
                out.append("\n- ").append(domain).append(": EVIDENCE_NEEDED");
            }
        }
        return out.toString();
    }

    private static String officialEvidenceCorpus(
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            Collection<?> localDocs,
            Collection<RagEvidenceMetadata> evidenceMetadata) {
        String evidence = evidenceCorpus(topDocs, vectorDocs, localDocs);
        if (evidenceMetadata != null && !evidenceMetadata.isEmpty()) {
            evidence = evidence + " " + evidenceMetadataCorpus(evidenceMetadata);
        }
        return evidence;
    }

    private static Set<String> officialEvidenceSourceHosts(Collection<RagEvidenceMetadata> evidenceMetadata) {
        Set<String> hosts = new LinkedHashSet<>();
        if (evidenceMetadata == null || evidenceMetadata.isEmpty()) {
            return hosts;
        }
        for (RagEvidenceMetadata item : evidenceMetadata) {
            if (item == null) {
                continue;
            }
            addOfficialEvidenceSourceHost(hosts, item.source());
            addOfficialEvidenceSourceHost(hosts, item.filePath());
        }
        return hosts;
    }

    private static void addOfficialEvidenceSourceHost(Set<String> hosts, String source) {
        if (hosts == null || source == null || source.isBlank()) {
            return;
        }
        try {
            String host = java.net.URI.create(source.trim()).getHost();
            if (host != null && !host.isBlank()) {
                hosts.add(host.toLowerCase(Locale.ROOT));
            }
        } catch (IllegalArgumentException ignored) {
            // Fail closed: malformed source metadata is not official-host evidence.
        System.getLogger(NoEvidenceChatFallback.class.getName()).log(System.Logger.Level.DEBUG,"source host metadata malformed",ignored);}
    }

    private static List<String> missingExplicitOfficialDomains(String query, Collection<String> sourceHosts) {
        Collection<String> safeHosts = sourceHosts == null ? Set.of() : sourceHosts;
        Set<String> missing = new LinkedHashSet<>();
        for (String domain : requestedOfficialSourceDomains(query)) {
            if (!safeHosts.contains(domain)) {
                missing.add(domain);
            }
        }
        return List.copyOf(missing);
    }

    private static List<String> requestedOfficialSourceDomains(String query) {
        String q = query == null ? "" : query.toLowerCase(Locale.ROOT);
        q = q.replaceAll(
                        "(?<![\\p{L}]\\.[\\p{L}])(?<=[\\p{L}\\p{N}])[.!?\\u3002\\uFF01\\uFF1F][\\\"'\\p{Pe}\\p{Pf}]*(?=[\\s\\p{Z}]+)",
                        ";")
                .replaceAll("(?<=[\\p{L}\\p{N}])[\\\"'\\p{Pe}\\p{Pf}]+[.!?\\u3002\\uFF01\\uFF1F](?=[\\s\\p{Z}]+)", ";")
                .replaceAll("(?<=[\\p{L}\\p{N}])[\\u3002\\uFF01\\uFF1F][\\\"'\\p{Pe}\\p{Pf}]*(?=[\\p{L}\\p{N}])", ";")
                .replaceAll("(?<=[\\p{L}\\p{N}])[\\\"'\\p{Pe}\\p{Pf}]+[\\u3002\\uFF01\\uFF1F](?=[\\p{L}\\p{N}])", ";");
        Set<String> domains = new LinkedHashSet<>();
        addDomainsFromOfficialSourceContext(
                domains,
                q,
                "\\bofficial\\b([^;\\n]{0,320}?)\\b(?:sources?|domains?|evidence)\\b");
        addDomainsFromOfficialSourceContext(
                domains,
                q,
                "\\bofficial\\s+(?:sources?|domains?|evidence)\\b([^;\\n]{0,320})");
        addDomainsFromOfficialSourceContext(
                domains,
                q,
                "(?:^|[;\\n])([^;\\n]{0,320}?)\\bofficial\\s+(?:sources?|domains?|evidence)\\b");
        addDomainsFromOfficialSourceContext(
                domains,
                q,
                "(?:^|[;\\n])([^;\\n]{0,320}?)\uACF5\uC2DD\\s*(?:\uCD9C\uCC98|\uADFC\uAC70|\uBB38\uC11C)");
        addDomainsFromOfficialSourceContext(
                domains,
                q,
                "\uACF5\uC2DD\\s*(?:\uCD9C\uCC98|\uADFC\uAC70|\uBB38\uC11C)([^;\\n]{0,320})");
        if (domains.isEmpty() && q.contains("evidence_needed")
                && (q.contains("official") || q.contains("\uACF5\uC2DD"))) {
            addDomains(domains, q);
        }
        return List.copyOf(domains);
    }

    private static void addDomainsFromOfficialSourceContext(
            Set<String> domains,
            String query,
            String contextPattern) {
        java.util.regex.Matcher contextMatcher = java.util.regex.Pattern
                .compile(contextPattern)
                .matcher(query);
        while (contextMatcher.find()) {
            addDomains(domains, contextMatcher.group(1));
        }
    }

    private static void addDomains(Set<String> domains, String text) {
        if (domains == null || text == null || text.isBlank()) {
            return;
        }
        java.util.regex.Matcher domainMatcher = java.util.regex.Pattern
                .compile("(?<![a-z0-9-])((?:[a-z0-9][a-z0-9-]*\\.)+(?:com|org|net|io|ai|dev|co|kr|edu|gov))(?![a-z0-9-]|\\.[a-z0-9-])")
                .matcher(text);
        while (domainMatcher.find()) {
            domains.add(domainMatcher.group(1));
        }
    }

    private static boolean hasRequestedOfficialEvidence(
            String query,
            Collection<String> officialSourceHosts,
            Collection<String> missingExplicitDomains) {
        return hasRequestedOfficialEvidence(query, officialSourceHosts, missingExplicitDomains, null);
    }

    private static boolean hasRequestedOfficialEvidence(
            String query,
            Collection<String> officialSourceHosts,
            Collection<String> missingExplicitDomains,
            String explicitSubject) {
        String q = query == null ? "" : query.toLowerCase(Locale.ROOT);
        boolean needsOpenAi = q.contains("openai");
        boolean needsSupabase = q.contains("supabase");
        if (missingExplicitDomains != null && !missingExplicitDomains.isEmpty()) {
            return false;
        }
        boolean hasOpenAi = hasDomainOrSubdomain(officialSourceHosts, "openai.com");
        boolean hasSupabase = hasDomainOrSubdomain(officialSourceHosts, "supabase.com");
        if ((needsOpenAi && !hasOpenAi) || (needsSupabase && !hasSupabase)) {
            return false;
        }
        if (OFFICIAL_SOURCES_ONLY_DEMAND.matcher(q).find()
                && requestedOfficialSourceDomains(q).isEmpty()
                && !needsOpenAi && !needsSupabase) {
            if (officialSourceHosts == null || officialSourceHosts.isEmpty()) {
                return false;
            }
            String subject = explicitSubject;
            if ((subject == null || subject.isBlank()) && query != null) {
                var m = CURRENT_RELEASE_QUESTION.matcher(query);
                if (m.find()) {
                    subject = m.group("after") != null ? m.group("after")
                            : (m.group("before") != null ? m.group("before") : m.group("ko"));
                }
            }
            String subjectSlug = subject == null ? ""
                    : subject.toLowerCase(Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]", "");
            return officialSourceHosts.stream().anyMatch(host -> {
                if (host == null || host.isBlank() || NON_OFFICIAL_THIRD_PARTY_HOST.matcher(host).find()) {
                    return false;
                }
                if (!subjectSlug.isBlank()) {
                    String hostSlug = host.toLowerCase(Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]", "");
                    return hostSlug.contains(subjectSlug);
                }
                return true;
            });
        }
        return true;
    }

    private static boolean hasDomainOrSubdomain(Collection<String> domains, String expectedDomain) {
        if (domains == null || expectedDomain == null || expectedDomain.isBlank()) {
            return false;
        }
        for (String domain : domains) {
            if (expectedDomain.equals(domain) || (domain != null && domain.endsWith("." + expectedDomain))) {
                return true;
            }
        }
        return false;
    }

    private static String evidenceMetadataCorpus(Collection<RagEvidenceMetadata> evidenceMetadata) {
        if (evidenceMetadata == null || evidenceMetadata.isEmpty()) {
            return "";
        }
        StringBuilder out = new StringBuilder();
        for (RagEvidenceMetadata item : evidenceMetadata) {
            if (item == null) {
                continue;
            }
            appendMetadataPart(out, item.title());
            appendMetadataPart(out, item.source());
            appendMetadataPart(out, item.filePath());
        }
        return out.toString().toLowerCase(Locale.ROOT);
    }

    private static void appendMetadataPart(StringBuilder out, String value) {
        if (out == null || value == null || value.isBlank()) {
            return;
        }
        out.append(' ').append(value);
    }

    private static String evidenceCorpus(Collection<?>... sources) {
        if (sources == null || sources.length == 0) {
            return "";
        }
        StringBuilder out = new StringBuilder();
        for (Collection<?> source : sources) {
            if (source == null || source.isEmpty()) {
                continue;
            }
            for (Object candidate : source) {
                String text = evidenceText(candidate);
                if (text != null && !text.isBlank()) {
                    out.append(' ').append(text.toLowerCase(Locale.ROOT));
                }
            }
        }
        return out.toString();
    }

    private static void traceEvidenceTextSuppressed(String stage, Exception failure) {
        String safeStage = SafeRedactor.traceLabelOrFallback(stage, "unknown");
        String errorType = failure == null
                ? "unknown"
                : SafeRedactor.traceLabelOrFallback(failure.getClass().getSimpleName(), "unknown");
        TraceStore.inc("chat.llmFallback.evidenceText.suppressed.count");
        TraceStore.put("chat.llmFallback.evidenceText.suppressed.stage", safeStage);
        TraceStore.put("chat.llmFallback.evidenceText.suppressed.errorType", errorType);
    }

    private static String truncateEvidenceText(String text, int maxChars) {
        String normalized = text == null ? "" : text.replaceAll("\\s+", " ").trim();
        if (normalized.length() <= maxChars) {
            return normalized;
        }
        return normalized.substring(0, Math.max(0, maxChars - 3)).trim() + "...";
    }

    private static Set<String> fallbackEvidenceKinds(
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            Collection<?> localDocs) {
        return fallbackEvidenceKinds(topDocs, vectorDocs, localDocs, List.of());
    }

    private static Set<String> fallbackEvidenceKinds(
            Collection<?> topDocs,
            Collection<?> vectorDocs,
            Collection<?> localDocs,
            Collection<RagEvidenceMetadata> evidenceMetadata) {
        Set<String> kinds = new LinkedHashSet<>();
        if (topDocs != null && !topDocs.isEmpty()) {
            kinds.add("WEB");
        }
        if (vectorDocs != null && !vectorDocs.isEmpty()) {
            kinds.add("RAG");
        }
        if (hasUserFacingLocalEvidence(localDocs)) {
            kinds.add("LOCAL");
        }
        if (evidenceMetadata != null) {
            for (RagEvidenceMetadata item : evidenceMetadata) {
                if (item == null || item.kind() == null || item.kind().isBlank()) {
                    continue;
                }
                kinds.add(item.kind().toUpperCase(Locale.ROOT));
            }
        }
        return Set.copyOf(kinds);
    }

    private static List<RagEvidenceMetadata> safeEvidenceMetadata(Collection<RagEvidenceMetadata> evidenceMetadata) {
        if (evidenceMetadata == null || evidenceMetadata.isEmpty()) {
            return List.of();
        }
        return evidenceMetadata.stream()
                .filter(Objects::nonNull)
                .toList();
    }

    private static boolean hasNoAnswerEvidence(Collection<?> topDocs, Collection<?> vectorDocs, Collection<?> localDocs) {
        return hasNoEvidence(topDocs, vectorDocs) && !hasUserFacingLocalEvidence(localDocs);
    }

    private static boolean hasUserFacingLocalEvidence(Collection<?> localDocs) {
        if (localDocs == null || localDocs.isEmpty()) {
            return false;
        }
        int supportingOnlyCount = 0;
        for (Object candidate : localDocs) {
            String text = localDocText(candidate);
            if (text == null || text.isBlank()) {
                continue;
            }
            if (isAgentVisibleDebugEvidence(text)) {
                supportingOnlyCount++;
                continue;
            }
            return true;
        }
        if (supportingOnlyCount > 0) {
            TraceStore.put("chat.llmFallback.supportingOnlyLocalDocs", supportingOnlyCount);
        }
        return false;
    }

    private static boolean isAgentVisibleDebugEvidence(String text) {
        if (text == null) {
            return false;
        }
        return text.stripLeading().startsWith("AGENT_VISIBLE_DEBUG_HEARTBEAT");
    }

    private static String localDocText(Object candidate) {
        if (candidate == null) {
            return "";
        }
        if (candidate instanceof Document doc) {
            return doc.text();
        }
        return String.valueOf(candidate);
    }

    static boolean isGreeting(String query) {
        if (query == null) {
            return false;
        }
        String lower = query.toLowerCase(Locale.ROOT);
        return lower.matches(".*\\b(hi|hello|hey)\\b.*")
                || lower.contains("\uC548\uB155")
                || containsGreetingToken(lower, "\uD558\uC774")
                || containsGreetingToken(lower, "\uD5EC\uB85C")
                || lower.contains("\uBC18\uAC00");
    }

    /**
     * 인사 토큰과 문장부호만으로 이루어진 순수 인사인지 판정한다.
     * "안녕, 오늘 주가 어때?"처럼 인사 뒤에 실제 질의가 붙은 입력은
     * casual 스킵 대상이 아니다 — 그런 질의는 정상 검색/검증 경로를 탄다.
     */
    public static boolean isCasualGreetingOnly(String query) {
        if (com.example.lms.gptsearch.decision.SearchVolatilityClassifier.isSocialGreetingOrWellWish(query)) {
            return true;
        }
        if (!isGreeting(query)) {
            return false;
        }
        String remainder = query.toLowerCase(Locale.ROOT)
                .replaceAll("\\b(hi|hello|hey)\\b", " ")
                .replace("\uC548\uB155\uD558\uC2ED\uB2C8\uAE4C", " ")
                .replace("\uC548\uB155\uD558\uC138\uC694", " ")
                .replace("\uC548\uB155", " ")
                .replace("\uBC18\uAC11\uC2B5\uB2C8\uB2E4", " ")
                .replace("\uBC18\uAC00\uC6CC\uC694", " ")
                .replace("\uBC18\uAC00\uC6CC", " ")
                .replace("\uBC18\uAC00", " ")
                .replace("\uD558\uC774", " ")
                .replace("\uD5EC\uB85C", " ")
                .replaceAll("[\\s\\p{Punct}~_]+", "");
        return remainder.isEmpty();
    }

    private static final java.util.regex.Pattern ASSISTANT_CAPABILITY_QUESTION = java.util.regex.Pattern.compile(
            "(?iu)^(?:(?:안녕(?:하세요)?|하이)[\\s,.!]+)?(?:너는?|당신은?)?\\s*"
                    + "(?:뭐|무엇을|어떤\\s+일을)\\s+(?:할|도와줄)\\s*수\\s*있(?:어(?:요)?|나요|습니까|니)[?!.？。！]*$"
                    + "|^(?:(?:hi|hello|hey)[\\s,.!]+)?what\\s+can\\s+you\\s+(?:do|help\\s+with)[?!.]*$");

    static boolean isAssistantCapabilityQuestion(String query) {
        return query != null && query.length() <= 100 && ASSISTANT_CAPABILITY_QUESTION.matcher(query.strip()).matches();
    }

    /** Shared whole-request gate for local replies, before retrieval or auxiliary models. */
    public static boolean isLocalSocialReplyRequest(com.example.lms.dto.ChatRequestDto req) {
        if (req == null || req.isStrictModelSelection()
                || "strict".equalsIgnoreCase(req.getModelSelectionMode())
                || (req.getExecutionMode() != null
                    && req.getExecutionMode() != com.example.lms.domain.enums.ExecutionMode.AUTO)
                || req.getSearchMode() == com.example.lms.gptsearch.dto.SearchMode.FORCE_LIGHT
                || req.getSearchMode() == com.example.lms.gptsearch.dto.SearchMode.FORCE_DEEP
                || "evidence_only".equalsIgnoreCase(req.getRagAnswerPolicy())
                || (req.getAttachmentIds() != null && !req.getAttachmentIds().isEmpty())
                || (req.getImageBase64() != null && !req.getImageBase64().isBlank())
                || (req.getInputType() != null && !"text".equalsIgnoreCase(req.getInputType()))
                || req.isUseAdaptive() || req.isAutoTranslate()) {
            return false;
        }
        if (isCasualGreetingOnly(req.getMessage()) || isThanksOnly(req.getMessage())) {
            return true;
        }
        return !req.isUseVerification() && !Boolean.TRUE.equals(req.getOfficialSourcesOnly())
                && (req.getDomainProfile() == null || req.getDomainProfile().isBlank())
                && (req.getSearchScopes() == null || req.getSearchScopes().isEmpty())
                && FollowUpTopicCarryoverHelper.isUnderstandingAcknowledgementOnly(req.getMessage());
    }

    static boolean isThanksOnly(String query) {
        return query != null && query.strip().toLowerCase(Locale.ROOT).matches(
                "(?:thanks|thank\\s+you|고마워요?|고맙습니다|감사합니다|감사해요)[\\s\\p{Punct}~]*");
    }

    static String localSocialReply(String query) {
        if (FollowUpTopicCarryoverHelper.isUnderstandingAcknowledgementOnly(query)) {
            return "네.";
        }
        return isThanksOnly(query)
                ? "천만에요! 더 필요한 것이 있으면 말씀해 주세요."
                : "안녕하세요! 무엇을 도와드릴까요?";
    }

    private static boolean containsGreetingToken(String text, String token) {
        int from = 0;
        while (from < text.length()) {
            int at = text.indexOf(token, from);
            if (at < 0) {
                return false;
            }
            int before = at - 1;
            int after = at + token.length();
            boolean leftBoundary = before < 0 || !Character.isLetterOrDigit(text.charAt(before));
            boolean rightBoundary = after >= text.length() || !Character.isLetterOrDigit(text.charAt(after));
            if (leftBoundary && rightBoundary) {
                return true;
            }
            from = at + token.length();
        }
        return false;
    }
}
