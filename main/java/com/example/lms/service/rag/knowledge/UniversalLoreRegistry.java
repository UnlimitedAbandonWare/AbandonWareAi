package com.example.lms.service.rag.knowledge;

import jakarta.annotation.PostConstruct;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;
import org.springframework.core.io.Resource;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;
import org.springframework.stereotype.Service;
import org.yaml.snakeyaml.Yaml;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.QueryTypeHeuristics;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.document.Metadata;

import java.io.InputStream;
import java.net.URI;
import java.util.*;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * UniversalLoreRegistry
 *
 * <p>
 * A lightweight registry that loads YAML lore catalogs from
 * {@code classpath:catalog/lore/*.yml} and exposes lookup by entity
 * name. This is used by DynamicRetrievalHandlerChain to inject
 * high-confidence domain knowledge (e.g. game characters, hardware
 * models) before expensive web/vector retrieval kicks in.
 *
 * <p>
 * YAML format:
 * 
 * <pre>
 * domain: "Genshin"
 * entries:
 *   - names: ["마키바", "Makiba"]
 *     content: "..."
 * </pre>
 */
@Service
public class UniversalLoreRegistry {
    private static final Logger log = LoggerFactory.getLogger(UniversalLoreRegistry.class);
    private static final Pattern GENSHIN = Pattern.compile(
            "(?iu)(?<![\\p{L}\\p{N}])(?:원신(?:에서|에서의|의|에)?|genshin(?: impact)?)(?![\\p{L}\\p{N}])");
    private static final Pattern CHARACTER_TOPIC = Pattern.compile(
            "(?iu)무기|장비|한손검|성유물|스킬|전투|운용|세팅|빙의|역할극|말투|weapon|gear|artifact|role.?play");
    private static final Pattern WEAPON_TOPIC = Pattern.compile("(?iu)무기|\\bweapons?\\b");
    private static final Pattern OTHER_EQUIPMENT_OR_ROLE = Pattern.compile(
            "(?iu)성유물|세팅|빙의|연기|역할극|말투|\\b(?:artifacts?|build|role.?play|in character)\\b");
    private static final Pattern MIXED_OR_EXCLUDED_SCOPE = Pattern.compile(
            "(?iu)비교|차이|\\b(?:versus|vs|compare|difference)\\b"
                    + "|원신(?:과|이랑|하고)?\\s*(?:말고|빼고|상관없|무관)"
                    + "|\\bnot\\s+(?:from|in)\\s+genshin\\b");
    private static final Pattern GROUNDED_CITATION_OR_URL = Pattern.compile(
            "(?i)\\[\\s*(?:[WDRLS]\\d+|\\d+)\\s*]|https?://");
    private static final Pattern WEAPON_CONTEXT_HINT = Pattern.compile(
            "(?iu)무기|한손검|장비|효과|치명타|피해|공격력|원소|패시브|weapon|sword|effect|passive|crit|dmg|attack");
    private static final Pattern SENTENCE_BREAK_PATTERN = Pattern.compile(
            "(?:[.!?？！]+(?:\\s|$)|(?:다|요)\\.(?:\\s|$)|\\R+)");
    private static final Pattern GEAR_FOLLOW_UP = Pattern.compile(
            "(?iu)^(?:(?:그럼|그러면|그리고|혹시|그 캐릭터(?:의)?|그 사람(?:의)?|and|then)\\s*[,，]?\\s*)?"
                    + "(?:(?:전용|대체)\\s*)?(?:무기|장비|성유물|세팅|weapon|gear|artifacts?)"
                    + "(?:는|은|가|를|도)?\\s*"
                    + "(?:뭐가\\s*좋(?:아(?:요)?|을까)|뭐(?:야|예요|에요|가\\s*좋아)?|어떤\\s*게\\s*좋아"
                    + "|어때(?:요)?|추천(?:해(?:줘|주세요)?|은)?|알려\\s*줘|설명해\\s*줘)?\\s*[?!？！.]*$");
    private static final Pattern PLAIN_PAIRING_FOLLOW_UP = Pattern.compile(
            "(?iu)^(?:(?:그럼|그러면|그리고|혹시|그\\s*캐릭터(?:와|랑|하고))\\s*[,，]?\\s*)?"
                    + "(?:조화|궁합|시너지|조합|파티|팀)(?:가|이|는|은|에)?\\s*"
                    + "(?:(?:좋은|잘\\s*어울리는|맞는)\\s*)?"
                    + "(?:(?:캐릭터|캐릭|멤버|동료|파트너)(?:가|이|는|은)?\\s*)?"
                    + "(?:누구(?:냐|야|인가요)?|누가\\s*좋(?:아(?:요)?|을까)"
                    + "|추천(?:해\\s*(?:줘(?:요)?|주세요))?)\\s*[?!？！.]*$");
    private static final Pattern SYNERGY_OR_KIT_FOLLOW_UP = Pattern.compile(
            "(?iu)^(?:(?:그럼|그러면|그리고|혹시|그\\s*캐릭터(?:와|랑|하고|의)?|그\\s*사람(?:와|랑|하고|의)?|거기(?:랑|와|서)?|and|then)\\s*[,，]?\\s*)?"
                    + "(?:(?:조화|궁합|시너지|조합|파티|덱|팀|상성|어울리|함께\\s*쓰기?|같이\\s*쓰기?)"
                    + "(?:가|이|는|은|를|로|와|과)?\\s*(?:좋은|잘\\s*어울리는|괜찮은|맞는|어울리는)?\\s*(?:(?:캐릭터|캐릭|멤버|동료|파티|조합|파트너|서포터|딜러)(?:는|은|이|가|의|들|중)?)?|"
                    + "(?:스킬|특성|돌파|별자리|운용|운용법|빌드|육성|사이클|콤보)"
                    + "(?:\\s+(?:스킬|특성|돌파|별자리|운용|운용법|빌드|육성|사이클|콤보|세팅|장비|효과))?(?:은|는|이|가|을|를|도)?)"
                    + "(?:\\s+(?:뭐|뭐야|뭔가|누구|누구냐|누구야|누가|어떤|어때|추천|좋아|알려|설명|말해)[^?!？！.]*)?\\s*[?!？！.]*$");

    private final Map<String, DomainKnowledge> keywordMap = new HashMap<>();
    private final List<PublishedCharacter> publishedCharacters = new ArrayList<>();

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class DomainKnowledge {
        private String domain;
        private List<String> names;
        private String content;
    }

    @Data
    public static class LoreCatalog {
        private String domain;
        private List<DomainKnowledge> entries;
        private List<PublishedCharacter> publishedCharacters;
    }

    @Data
    public static class PublishedCharacter {
        private List<String> names;
        private String sourceTitle;
        private String sourceUrl;
        private String content;
        private String equipmentName;
        private String equipmentEffect;
        private String equipment;
        private String pairing;

        private boolean usable() {
            if (names == null || names.isEmpty() || names.stream().anyMatch(name -> name == null || name.isBlank())
                    || sourceTitle == null || sourceTitle.isBlank() || content == null || content.isBlank()
                    || sourceUrl == null || sourceUrl.isBlank()) {
                return false;
            }
            try {
                URI uri = URI.create(sourceUrl);
                return "https".equals(uri.getScheme()) && uri.getUserInfo() == null && uri.getPort() == -1
                        && Set.of("www.hoyolab.com", "wiki.hoyolab.com", "genshin.hoyoverse.com")
                                .contains(Objects.toString(uri.getHost(), ""));
            } catch (IllegalArgumentException invalidUrl) {
                return false;
            }
        }

        public Document document() {
            return Document.from(content.strip() + paragraph(equipment) + paragraph(pairing),
                    Metadata.from(Map.of("title", sourceTitle, "url", sourceUrl)));
        }

        private String equipmentParagraph() {
            return paragraph(equipment);
        }

        private static String paragraph(String text) {
            return text == null || text.isBlank() ? "" : "\n\n" + text.strip();
        }
    }

    public record CharacterTurn(PublishedCharacter character, boolean followUp) {
        public String name() {
            return character.getNames().get(0);
        }

        public String retrievalQuery(String question) {
            return followUp ? "원신 " + name() + " " + question : question;
        }

        public boolean isDetailFollowUp(String question) {
            return followUp && FollowUpTopicCarryoverHelper.isPureElaboration(question);
        }

        public Optional<String> recoveryText(String question, String answer, boolean released) {
            String q = Objects.toString(question, "").strip();
            if (q.isEmpty()) {
                return Optional.empty();
            }
            String draft = Objects.toString(answer, "");
            boolean brokenOrEmptyDraft = isBrokenOrEmptyDraft(draft);
            if (isDetailFollowUp(q)) {
                return (released && !brokenOrEmptyDraft)
                        ? Optional.empty()
                        : Optional.of(character.document().text());
            }
            if (followUp && PLAIN_PAIRING_FOLLOW_UP.matcher(q).matches()) {
                return (released && !brokenOrEmptyDraft) || character.pairing == null || character.pairing.isBlank()
                        ? Optional.empty() : Optional.of(character.pairing.strip());
            }
            boolean equipmentQuestion = WEAPON_TOPIC.matcher(q).find()
                    && !OTHER_EQUIPMENT_OR_ROLE.matcher(q).find();
            boolean overview = !followUp && QueryTypeHeuristics.scopedEntityQuestion(q) != null;
            if (!overview && (!equipmentQuestion || character.equipmentParagraph().isEmpty())) {
                return Optional.empty();
            }
            if (released && !brokenOrEmptyDraft
                    && isValidReleasedAnswer(draft, character, equipmentQuestion)) {
                return Optional.empty();
            }
            return Optional.of(overview ? character.content.strip() + character.equipmentParagraph()
                    : character.equipment.strip());
        }

        private static boolean isBrokenOrEmptyDraft(String draft) {
            if (draft == null || draft.isBlank()
                    || FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel(draft)) {
                return true;
            }
            String trimmed = draft.strip();
            String lower = trimmed.toLowerCase(Locale.ROOT);
            if (lower.startsWith("evidence_needed:") || lower.startsWith("information unavailable:")) {
                return true;
            }
            return trimmed.length() < 80
                    && (lower.equals("withheld")
                    || lower.equals("unsupported")
                    || lower.contains("확인되지 않은")
                    || lower.contains("답변할 수 없")
                    || lower.contains("확인할 수 없")
                    || lower.contains("제공할 수 없"));
        }

        private static boolean isValidReleasedAnswer(
                String draft, PublishedCharacter character, boolean equipmentQuestion) {
            String lowerDraft = draft.toLowerCase(Locale.ROOT);
            boolean mentionsCharacter = character.names.stream()
                    .anyMatch(name -> lowerDraft.contains(name.toLowerCase(Locale.ROOT)));
            if (!mentionsCharacter) {
                return false;
            }
            boolean complete = (character.equipmentName == null || draft.contains(character.equipmentName))
                    && (character.equipmentEffect == null || draft.contains(character.equipmentEffect));
            if (complete) {
                return true;
            }
            if (GROUNDED_CITATION_OR_URL.matcher(draft).find()) {
                if (!equipmentQuestion) {
                    return true;
                }
                return (character.equipmentName != null && draft.contains(character.equipmentName))
                        || WEAPON_CONTEXT_HINT.matcher(draft).find();
            }
            if (!equipmentQuestion) {
                String trimmed = draft.strip();
                return trimmed.length() >= 80
                        || (trimmed.length() >= 55 && countSubstantiveSegments(trimmed) >= 2);
            }
            return false;
        }

        private static int countSubstantiveSegments(String text) {
            String[] parts = SENTENCE_BREAK_PATTERN.split(text);
            int count = 0;
            for (String part : parts) {
                if (part != null && part.strip().length() >= 10) {
                    count++;
                }
            }
            return count;
        }
    }

    @PostConstruct
    public void loadAll() {
        try {
            PathMatchingResourcePatternResolver resolver = new PathMatchingResourcePatternResolver();
            Resource[] resources = resolver.getResources("classpath:catalog/lore/*.yml");
            if (resources == null || resources.length == 0) {
                log.info("[LoreRegistry] No lore catalogs found under classpath:catalog/lore/*.yml");
                return;
            }
            Yaml yaml = new Yaml();

            for (Resource resource : resources) {
                try (InputStream inputStream = resource.getInputStream()) {
                    LoreCatalog catalog = yaml.loadAs(inputStream, LoreCatalog.class);
                    if (catalog == null || catalog.getEntries() == null) {
                        log.warn("[LoreRegistry] Empty or invalid lore catalog: {}", resource.getFilename());
                        continue;
                    }
                    String domain = catalog.getDomain();
                    if ("Genshin".equalsIgnoreCase(domain) && catalog.getPublishedCharacters() != null) {
                        catalog.getPublishedCharacters().stream().filter(Objects::nonNull)
                                .filter(PublishedCharacter::usable).forEach(publishedCharacters::add);
                    }
                    for (DomainKnowledge entry : catalog.getEntries()) {
                        if (entry == null || entry.getNames() == null) {
                            continue;
                        }
                        if (entry.getDomain() == null) {
                            entry.setDomain(domain);
                        }
                        for (String name : entry.getNames()) {
                            if (name == null)
                                continue;
                            String key = name.toLowerCase(Locale.ROOT).trim();
                            if (key.isEmpty())
                                continue;
                            keywordMap.put(key, entry);
                        }
                    }
                    log.info("[LoreRegistry] Loaded {} lore entries from {}", catalog.getEntries().size(),
                            resource.getFilename());
                } catch (Exception e) {
                    log.warn("[LoreRegistry] lore catalog load failed catalogHash={} catalogNameLength={} errorHash={} errorLength={}",
                            SafeRedactor.hashValue(resource.getFilename()),
                            resource.getFilename() == null ? 0 : resource.getFilename().length(),
                            SafeRedactor.hashValue(messageOf(e)), messageLength(e));
                }
            }
            log.info("[LoreRegistry] Total lore keywords: {}", keywordMap.size());
        } catch (Exception e) {
            log.error("[LoreRegistry] lore catalog scan failed. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
        }
    }

    /**
     * Publication-backed character context is only selected in the named game or
     * for a gear or detail follow-up to its latest relevant user turn.
     */
    public Optional<CharacterTurn> resolveCharacterTurn(String question, List<String> recentUserTurns) {
        if (question == null || question.isBlank()) {
            return Optional.empty();
        }
        String currentRaw = question.strip();
        String current = FollowUpTopicCarryoverHelper.stripMarkdownAndCitations(currentRaw);
        if (current.isBlank() || FollowUpTopicCarryoverHelper.hasExplicitTopicShift(current, null)) {
            return Optional.empty();
        }
        Optional<PublishedCharacter> named = findPublishedCharacter(current);
        if (named.isPresent()) {
            return named.map(character -> new CharacterTurn(character, false));
        }
        if (!isCharacterFollowUp(current) || mentionsAnotherPublishedCharacter(current) || recentUserTurns == null) {
            return Optional.empty();
        }
        for (int i = recentUserTurns.size() - 1; i >= 0; i--) {
            String rawTurn = recentUserTurns.get(i);
            if (rawTurn == null || rawTurn.isBlank()) {
                continue;
            }
            String userTurn = extractUserTurnFromHistoryLine(rawTurn);
            if (userTurn == null || userTurn.isBlank()) {
                continue;
            }
            if (FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel(userTurn) || userTurn.contains("?MODEL?")) {
                continue;
            }
            String previous = FollowUpTopicCarryoverHelper.stripMarkdownAndCitations(userTurn);
            if (previous.isEmpty() || previous.equals(current)) {
                continue;
            }
            if (FollowUpTopicCarryoverHelper.hasExplicitTopicShift(previous, null)) {
                return findPublishedCharacter(previous).map(character -> new CharacterTurn(character, true));
            }
            if (isCharacterFollowUp(previous) || isGenericNonTopicFollowUp(previous)) {
                continue;
            }
            return findPublishedCharacter(previous).map(character -> new CharacterTurn(character, true));
        }
        return Optional.empty();
    }

    /**
     * Convenience entry point accepting {@link ChatHistoryService.RecentHistoryTurn} records directly.
     */
    public Optional<CharacterTurn> resolveCharacterTurnFromHistory(
            String question, List<ChatHistoryService.RecentHistoryTurn> recentTurns) {
        if (recentTurns == null || recentTurns.isEmpty()) {
            return resolveCharacterTurn(question, List.of());
        }
        List<String> lines = new ArrayList<>(recentTurns.size());
        for (ChatHistoryService.RecentHistoryTurn turn : recentTurns) {
            if (turn == null) {
                continue;
            }
            String role = turn.role() == null ? "user" : turn.role().trim();
            String label = switch (role.toLowerCase(Locale.ROOT)) {
                case "user" -> "User";
                case "assistant" -> "Assistant";
                case "system" -> "System";
                default -> role;
            };
            lines.add(label + ": " + Objects.toString(turn.content(), ""));
        }
        return resolveCharacterTurn(question, lines);
    }

    private static String extractUserTurnFromHistoryLine(String line) {
        String trimmed = line.strip();
        for (String prefix : new String[] {"User:", "Prior user:"}) {
            if (trimmed.regionMatches(true, 0, prefix, 0, prefix.length())) {
                return trimmed.substring(prefix.length()).strip();
            }
        }
        for (String nonUserRole : new String[] {"Assistant:", "Prior assistant:", "System:", "Bot:", "Model:", "AI:"}) {
            if (trimmed.regionMatches(true, 0, nonUserRole, 0, nonUserRole.length())) {
                return null;
            }
        }
        return trimmed;
    }

    private static boolean isGenericNonTopicFollowUp(String text) {
        return FollowUpTopicCarryoverHelper.isFollowUpQuery(text)
                && FollowUpTopicCarryoverHelper.extractTopicFromQuery(text) == null;
    }

    private boolean mentionsAnotherPublishedCharacter(String question) {
        if (question == null || question.isBlank()) {
            return false;
        }
        for (PublishedCharacter character : publishedCharacters) {
            for (String name : character.getNames()) {
                if (new QueryTypeHeuristics.ScopedEntity("Genshin", name).isMentionedIn(question)) {
                    return true;
                }
            }
        }
        return false;
    }

    private static boolean isCharacterFollowUp(String question) {
        return GEAR_FOLLOW_UP.matcher(question).matches()
                || FollowUpTopicCarryoverHelper.isPureElaboration(question)
                || SYNERGY_OR_KIT_FOLLOW_UP.matcher(question).matches();
    }

    private Optional<PublishedCharacter> findPublishedCharacter(String question) {
        var scoped = QueryTypeHeuristics.scopedEntityQuestion(question);
        if (scoped != null) {
            if (!GENSHIN.matcher(scoped.scope()).matches()) {
                return Optional.empty();
            }
            return publishedCharacters.stream().filter(character -> character.getNames().stream()
                    .anyMatch(scoped.name()::equalsIgnoreCase)).findFirst();
        }
        if (!GENSHIN.matcher(question).find() || MIXED_OR_EXCLUDED_SCOPE.matcher(question).find()
                || !(QueryTypeHeuristics.isDefinitional(question) || CHARACTER_TOPIC.matcher(question).find())) {
            return Optional.empty();
        }
        List<PublishedCharacter> matches = publishedCharacters.stream()
                .filter(character -> character.getNames().stream().anyMatch(name ->
                        new QueryTypeHeuristics.ScopedEntity("Genshin", name).isMentionedIn(question)))
                .limit(2).toList();
        return matches.size() == 1 ? Optional.of(matches.get(0)) : Optional.empty();
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }

    /**
     * Look up lore for the given entity names.
     *
     * @param entities list of entity strings (typically from
     *                 LLMNamedEntityExtractor)
     * @return de-duplicated list of domain knowledge entries
     */
    public List<DomainKnowledge> findLore(List<String> entities) {
        if (entities == null || entities.isEmpty()) {
            return Collections.emptyList();
        }
        List<DomainKnowledge> results = new ArrayList<>();
        Set<DomainKnowledge> dedup = new HashSet<>();
        for (String entity : entities) {
            if (entity == null)
                continue;
            String key = entity.toLowerCase(Locale.ROOT).trim();
            if (key.isEmpty()) {
                continue;
            }
            DomainKnowledge lore = keywordMap.get(key);
            if (lore != null && dedup.add(lore)) {
                results.add(lore);
            }
        }
        return results;
    }

    // MERGE_HOOK:PROJ_AGENT::LORE_FIND_IN_TEXT_V1
    /**
     * Fast-path lore lookup directly from raw text without running NER.
     *
     * <p>
     * When aux LLM is degraded (compression/strike/bypass) we still want to
     * leverage local lore catalogs. This method performs a conservative token/
     * substring match over the loaded keyword map.
     *
     * @param text raw query text
     * @return de-duplicated list of domain knowledge entries
     */
    public List<DomainKnowledge> findLoreInText(String text) {
        if (text == null || text.isBlank()) {
            return Collections.emptyList();
        }
        String lower = text.toLowerCase(Locale.ROOT);
        List<DomainKnowledge> results = new ArrayList<>();
        Set<DomainKnowledge> dedup = new HashSet<>();

        // 1) Token match (cheap & precise)
        String[] tokens = lower.split("[^\\p{L}\\p{Nd}]+");
        for (String tok : tokens) {
            if (tok == null)
                continue;
            String key = tok.trim();
            if (key.isEmpty())
                continue;
            DomainKnowledge lore = keywordMap.get(key);
            if (lore != null && dedup.add(lore)) {
                results.add(lore);
                if (results.size() >= 6)
                    return results; // 과도한 context 방지
            }
        }

        // 2) Substring match (fallback for multi-word names)
        if (results.isEmpty()) {
            for (Map.Entry<String, DomainKnowledge> e : keywordMap.entrySet()) {
                String k = e.getKey();
                if (k == null || k.length() < 3)
                    continue;
                if (lower.contains(k.trim())) {
                    DomainKnowledge lore = e.getValue();
                    if (lore != null && dedup.add(lore)) {
                        results.add(lore);
                        if (results.size() >= 6)
                            break;
                    }
                }
            }
        }

        return results;
    }
}
