package com.example.lms.service.subject;

import com.example.lms.search.TraceStore;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.repository.DomainKnowledgeRepository;
import com.example.lms.service.disambiguation.DisambiguationResult;
import com.example.lms.trace.SafeRedactor;
import org.springframework.stereotype.Component;
import java.util.Locale;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;




/**
 * 사용자 쿼리에서 핵심 주제어를 추출하는 메인 해석기 (통합 버전).
 */
@Component("subjectResolver")
public class SubjectResolver {

    private final KnowledgeBaseService kb;
    private final DomainKnowledgeRepository knowledgeRepo;

    /**
     * 기본 생성자: KnowledgeBaseService 만 주입되고, DomainKnowledgeRepository 는 null 로 초기화됩니다.
     * 테스트 또는 기존 호환성을 위해 제공됩니다.
     */
    public SubjectResolver(KnowledgeBaseService kb) {
        this(kb, null);
    }

    /**
     * 전체 생성자: KnowledgeBaseService 와 DomainKnowledgeRepository 를 주입합니다.
     * Spring DI 환경에서는 두 의존성이 함께 제공됩니다.
     */
    @org.springframework.beans.factory.annotation.Autowired
    public SubjectResolver(KnowledgeBaseService kb, @org.springframework.beans.factory.annotation.Autowired(required = false) DomainKnowledgeRepository knowledgeRepo) {
        this.kb = kb;
        this.knowledgeRepo = knowledgeRepo;
    }

    private static final Pattern COMPOUND_PATTERN = Pattern.compile("(?i)\\b([a-z]{1,4}\\d+[a-z]*|\\d+[a-z]{1,4}|[가-힣A-Za-z]{2,20}학원|아카데미|Academy)(?=\\b|[은는]\\b)");
    private static final int MAX_SUBJECT_CHARS = 60;
    private static final Pattern UNSPECIFIED_TOPIC_CHANGE = Pattern.compile(
            "^(?:주제(?:를)?\\s*(?:바꿔(?:서)?|전환|변경)|다른\\s*(?:주제|얘기|이야기))"
                    + "(?:\\s*(?:설명|말)해(?:줘|주세요))?[.!?。？！]*$");

    public Optional<String> resolve(String query, String domain) {
        return resolve(query, domain, java.util.List.of());
    }

    public Optional<String> resolve(String query, String domain, java.util.List<String> history) {
        if (query == null || query.isBlank()) return Optional.empty();
        if (UNSPECIFIED_TOPIC_CHANGE.matcher(query.strip()).matches()) return Optional.empty();
        if (FollowUpTopicCarryoverHelper.isSessionAliasReference(query)) {
            return Optional.ofNullable(FollowUpTopicCarryoverHelper.resolveSessionAlias(history, query));
        }

        if (domain != null && !domain.isBlank()) {
            String lower = FollowUpTopicCarryoverHelper.stripMarkdownAndCitations(query).toLowerCase(Locale.ROOT);
            for (String name : kb.listEntityNames(domain, "CHARACTER")) {
                if (name == null || name.isBlank()) continue;
                String lowerName = name.toLowerCase(Locale.ROOT);
                if (lower.contains(lowerName) && !isNegatedEntityMention(lower, lowerName)) {
                    return Optional.of(name);
                }
            }
        }
        Optional<String> own = heuristicGuess(query);
        if (own.isPresent()) {
            return own;
        }
        if (history != null && !history.isEmpty()) {
            String carried = FollowUpTopicCarryoverHelper
                    .resolveEffectiveCarrySubject(query, null, history, null);
            if (carried != null && !carried.isBlank()) {
                return Optional.of(carried);
            }
        }
        return Optional.empty();
    }

    private static boolean isNegatedEntityMention(String lowerQuery, String lowerEntity) {
        return Pattern.compile(Pattern.quote(lowerEntity) + "\\s*(?:말고|빼고|제외)").matcher(lowerQuery).find();
    }

    private Optional<String> heuristicGuess(String query) {
        if (query == null || query.isBlank()
                || FollowUpTopicCarryoverHelper.isPureElaboration(query)
                || FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel(query)) {
            return Optional.empty();
        }
        String cleanedInput = FollowUpTopicCarryoverHelper.stripMarkdownAndCitations(query);
        if (cleanedInput.isBlank()) {
            return Optional.empty();
        }

        String sharedTopic = FollowUpTopicCarryoverHelper.extractTopicFromQuery(query);
        if (sharedTopic != null && !sharedTopic.isBlank() && !isQuestionStopword(sharedTopic)) {
            return Optional.of(sharedTopic);
        }

        Matcher m2 = COMPOUND_PATTERN.matcher(cleanedInput);
        if (m2.find()) {
            String hit = m2.group(0) == null ? "" : m2.group(0).trim();
            if (!hit.isBlank() && !isQuestionStopword(hit)) {
                return Optional.of(hit);
            }
        }

        String cleaned = cleanedInput.replaceAll("[^\\p{IsHangul}A-Za-z0-9_+#.-]", " ").trim();
        if (cleaned.isBlank()) return Optional.empty();
        for (String raw : cleaned.split("\\s+")) {
            String stem = FollowUpTopicCarryoverHelper.stripTrailingParticles(raw);
            if (stem.length() < 2 || stem.length() > MAX_SUBJECT_CHARS) continue;
            if (FollowUpTopicCarryoverHelper.isNonTopicToken(stem) || isQuestionStopword(stem)) {
                continue;
            }
            return Optional.of(stem);
        }
        return Optional.empty();
    }

    private static boolean isQuestionStopword(String stem) {
        if (stem == null || stem.isBlank()) return true;
        if (FollowUpTopicCarryoverHelper.isNonTopicToken(stem)) return true;
        String lower = stem.toLowerCase(Locale.ROOT);
        return java.util.Set.of(
                "누구", "누구냐", "누구야", "누가", "무엇", "뭐", "뭐야", "뭐냐", "어디", "언제",
                "왜", "어떻게", "어떤", "얼마", "얼마나", "몇", "조화", "좋은", "괜찮은",
                "어울리는", "캐릭터", "캐릭", "알려줘", "설명해줘", "추천해줘", "비교해줘",
                "방법", "이유", "차이", "장점", "단점", "장단점", "예시", "원리", "사용법",
                "전파", "속성", "동작", "정보", "질문", "관련", "why", "tell", "more",
                "what", "how", "explain"
        ).contains(lower);
    }

    /**
     * 입력된 텍스트에서 지식베이스에 등록된 모든 엔티티 이름을 찾아 반환합니다.
     * DomainKnowledgeRepository 가 주입된 경우에만 동작하며, 주입되지 않은 경우 빈 목록을 반환합니다.
     * 이름 비교는 대소문자를 구분하지 않으며, 발견 순서를 유지합니다.
     *
     * @param query 사용자 질문 텍스트
     * @return 발견된 엔티티 이름 목록 (없으면 빈 목록)
     */
    public java.util.List<String> resolveMultipleEntities(String query) {
        if (query == null || query.isBlank()) return java.util.Collections.emptyList();
        // knowledgeRepo 가 없으면 기본적으로 빈 결과를 반환
        if (this.knowledgeRepo == null) return java.util.Collections.emptyList();
        String lower = query.toLowerCase(java.util.Locale.ROOT);
        java.util.LinkedHashSet<String> names = new java.util.LinkedHashSet<>();
        try {
            for (com.example.lms.domain.knowledge.DomainKnowledge dk : this.knowledgeRepo.findAll()) {
                String name = dk.getEntityName();
                if (name != null && !name.isBlank()) {
                    if (lower.contains(name.toLowerCase(java.util.Locale.ROOT))) {
                        names.add(name);
                    }
                }
            }
        } catch (Exception ignore) {
            String safeErrorType = SafeRedactor.traceLabelOrFallback(ignore.getClass().getSimpleName(), "unknown");
            TraceStore.put("subject.resolver.suppressed.stage", "entityScan");
            TraceStore.put("subject.resolver.suppressed.errorType", safeErrorType);
            TraceStore.put("subject.resolver.suppressed.entityScan", true);
            TraceStore.put("subject.resolver.suppressed.entityScan.errorType", safeErrorType);
            // 예외 발생 시 안전하게 빈 목록 반환
            return java.util.Collections.emptyList();
        }
        return new java.util.ArrayList<>(names);
    }

    
    /**
     * 이미 계산된 DisambiguationResult 를 기반으로 범용 주제 분석을 수행한다.
     * LLM 을 직접 호출하지 않고, 순수 자바 로직으로만 동작한다.
     *
     * @param originalQuery 원본 사용자 질의
     * @param history       포맷팅된 대화 이력 (옵션, 현재 버전에서는 주로 로깅/확장용)
     * @param dr            QueryDisambiguationService 결과 (null 허용)
     */
    public SubjectAnalysis analyze(String originalQuery,
                                   java.util.List<String> history,
                                   DisambiguationResult dr) {

        String normalized = (dr != null && dr.getRewrittenQuery() != null && !dr.getRewrittenQuery().isBlank())
                ? dr.getRewrittenQuery()
                : originalQuery;

        SubjectCategory category = mapCategory(dr);
        java.util.List<String> focus = buildFocusKeywords(dr, normalized);

        java.util.Map<String, String> attrs = (dr != null && dr.getAttributes() != null)
                ? dr.getAttributes()
                : java.util.Collections.emptyMap();

        String intent = (dr != null && dr.getQueryIntent() != null)
                ? dr.getQueryIntent()
                : "GENERAL_SEARCH";

        return SubjectAnalysis.builder()
                .originalQuery(originalQuery)
                .normalizedQuery(normalized)
                .category(category)
                .targetObject(dr != null ? dr.getTargetObject() : null)
                .attributes(attrs)
                .queryIntent(intent)
                .focusKeywords(focus)
                .baseAnalysis(dr)
                .build();
    }

    private SubjectCategory mapCategory(DisambiguationResult dr) {
        if (dr == null || dr.getDetectedCategory() == null) {
            return SubjectCategory.GENERAL;
        }

        String cat = dr.getDetectedCategory().toUpperCase(java.util.Locale.ROOT);
        String intent = (dr.getQueryIntent() != null)
                ? dr.getQueryIntent().toUpperCase(java.util.Locale.ROOT)
                : "GENERAL_SEARCH";

        switch (cat) {
            case "DEV_TOPIC":
            case "PROGRAMMING":
            case "CODE":
            case "BUG":
                return SubjectCategory.CODING;
            case "SMARTPHONE":
            case "LAPTOP":
            case "ELECTRONICS":
            case "APPLIANCE":
                return SubjectCategory.SHOPPING;
            case "ANIMAL":
            case "PET":
                return SubjectCategory.SHOPPING;
            case "REAL_ESTATE":
            case "INTERIOR":
                return SubjectCategory.REAL_ESTATE;
            case "GAME":
            case "GAMING":
            case "GENSHIN":
                return SubjectCategory.GAMING;
            case "EDUCATION":
            case "COURSE":
            case "ACADEMY":
                return SubjectCategory.EDUCATION;
            default:
                if ("DEBUGGING".equals(intent) || "HOW_TO".equals(intent)) {
                    return SubjectCategory.CODING;
                }
                return SubjectCategory.GENERAL;
        }
    }

    private static final java.util.Set<String> INTERNAL_DISAMBIG_ATTR_KEYS = java.util.Set.of(
            "fallback", "coding.hint", "electronics.hint", "org.hint", "game.hint",
            "unresolvedIdentity", "skipReason");

    private java.util.List<String> buildFocusKeywords(DisambiguationResult dr, String fallbackQuery) {
        java.util.List<String> result = new java.util.ArrayList<>();
        if (dr != null) {
            if (dr.getTargetObject() != null && !dr.getTargetObject().isBlank()) {
                result.add(dr.getTargetObject());
            }
            if (dr.getAttributes() != null && !dr.getAttributes().isEmpty()) {
                for (var entry : dr.getAttributes().entrySet()) {
                    String key = entry.getKey();
                    String val = entry.getValue();
                    if (key != null && INTERNAL_DISAMBIG_ATTR_KEYS.contains(key)) {
                        continue;
                    }
                    if (val == null || val.isBlank()
                            || "true".equalsIgnoreCase(val) || "false".equalsIgnoreCase(val)) {
                        continue;
                    }
                    result.add(val);
                }
            }
        }
        if (result.isEmpty() && fallbackQuery != null && !fallbackQuery.isBlank()) {
            result.add(fallbackQuery);
        }
        return result;
    }

public static String guessSubjectFromQueryStatic(KnowledgeBaseService kb, String domain, String query) {
        return new SubjectResolver(kb).resolve(query, domain).orElse("");
    }
}
