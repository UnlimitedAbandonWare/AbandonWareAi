package com.example.lms.service;

import com.example.lms.domain.UserPreferenceProfile;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.util.regex.Pattern;

/** Sparse, owner-scoped chat defaults in the existing profile document. Reads never create rows. */
@Service
public class ChatPreferenceService {
    private static final Pattern OWNER_MEMORY_COMMAND = Pattern.compile(
            "(?iu)^(기억해|기억 불러와|기억 지워|remember|recall|forget)\\h*[:：]\\h*"
                    + "([\\p{L}\\p{N}][\\p{L}\\p{N} _-]{0,39})(?:\\h*=\\h*([\\p{L}\\p{N} .,_-]{1,160}))?$");
    private static final String OWNER_MEMORY = "chatOwnerMemory";
    private static final String EXECUTION_POLICY = "chatExecutionPolicy";
    private static final int OWNER_MEMORY_LIMIT = 20;
    public static final Set<String> KEYS = Set.of("model", "modelSelectionMode", "executionMode", "temperature", "topP",
            "frequencyPenalty", "presencePenalty", "maxTokens", "useRag", "useWebSearch", "googleSearchRescueEnabled", "searchMode", "ragAnswerPolicy",
            "customInstructions", "responseTone", "responseLength", "responseLanguage", "memoryMode", "chatTraceEnabled", "alwaysSearchNaverBrave");
    public record State(Map<String, Object> overrides, long revision, String hash) {}
    public static final class Conflict extends RuntimeException {
        public Conflict() { super("revision_conflict"); }
    }
    @PersistenceContext private EntityManager entityManager;
    private final PlatformTransactionManager manager;
    private final ObjectMapper mapper;
    public ChatPreferenceService(PlatformTransactionManager manager, ObjectMapper mapper) {
        this.manager = manager; this.mapper = mapper;
    }
    private TransactionTemplate transaction(boolean readOnly) {
        var tx = new TransactionTemplate(manager);
        tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        tx.setReadOnly(readOnly); tx.setTimeout(2);
        return tx;
    }
    private UserPreferenceProfile row(String owner, boolean lock) {
        if (owner == null || !owner.matches("[0-9a-f]{64}")) throw new IllegalArgumentException("missing_owner");
        var query = entityManager.createQuery("select p from UserPreferenceProfile p where p.ownerKey = :owner",
                UserPreferenceProfile.class).setParameter("owner", owner).setMaxResults(1);
        if (lock) query.setLockMode(LockModeType.PESSIMISTIC_WRITE).setHint("jakarta.persistence.lock.timeout", 1000);
        return query.getResultStream().findFirst().orElse(null);
    }
    public State read(String owner) {
        return transaction(true).execute(status -> state(document(row(owner, false))));
    }

    /** Explicit user-authored notes are scoped to the same server owner as chat preferences. */
    public Optional<String> ownerMemoryCommand(String owner, String query, boolean effectiveFull) {
        var command = OWNER_MEMORY_COMMAND.matcher(query.strip());
        if (!command.matches()) return Optional.empty();
        String operation = command.group(1).toLowerCase(Locale.ROOT);
        boolean save = "기억해".equals(operation) || "remember".equals(operation);
        boolean erase = "기억 지워".equals(operation) || "forget".equals(operation);
        String label = command.group(2).strip().toLowerCase(Locale.ROOT);
        String value = command.group(3) == null ? "" : command.group(3).strip();
        if ((save && value.isEmpty()) || (!save && command.group(3) != null)) return Optional.empty();
        if (save && value.matches("(?i)^(?:sk-|gsk_|ghp_|AIza|eyJ)[A-Za-z0-9_-]{12,}$"))
            return Optional.of("인증 정보는 기억에 저장할 수 없습니다.");
        if (owner == null) return Optional.of("이 브라우저의 기억 설정을 확인할 수 없습니다.");
        var answer = transaction(!save && !erase).execute(status -> {
            var profile = row(owner, save || erase);
            var document = document(profile);
            if (!erase && (!effectiveFull || !"full".equals(state(document).overrides().get("memoryMode"))))
                return "설정에서 ‘검증된 기억 저장 및 사용’을 켜 주세요.";
            var stored = document.get(OWNER_MEMORY) instanceof Map<?, ?> entries ? entries : Map.of();
            Object previous = stored.get(label);
            if (!save && !erase)
                return previous instanceof String note ? note : "이 이름으로 저장된 기억이 없습니다.";
            if (erase && previous == null) return "이 이름으로 저장된 기억이 없습니다.";
            if (save && previous == null && stored.size() >= OWNER_MEMORY_LIMIT)
                return "기억 20개를 저장했습니다. 새 기억을 저장하려면 먼저 하나를 지워 주세요.";
            var notes = new LinkedHashMap<Object, Object>(stored);
            if (save) notes.put(label, value);
            else notes.remove(label);
            document.put(OWNER_MEMORY, notes);
            profile.setProfileMeta(encode(document));
            entityManager.flush();
            return save ? "기억을 저장했습니다." : "저장된 기억을 지웠습니다.";
        });
        return Optional.ofNullable(answer);
    }

    private String encode(Map<String, Object> document) {
        try { return mapper.writeValueAsString(document); }
        catch (Exception invalid) { throw new IllegalStateException("preferences_encode_failed"); }
    }
    @SuppressWarnings("unchecked")
    private Map<String, Object> document(UserPreferenceProfile row) {
        if (row == null || row.getProfileMeta() == null || row.getProfileMeta().isBlank()) return new LinkedHashMap<>();
        try { return new LinkedHashMap<>(mapper.readValue(row.getProfileMeta(), Map.class)); }
        catch (Exception invalid) { throw new IllegalStateException("preferences_document_invalid"); }
    }
    @SuppressWarnings("unchecked")
    static boolean legacyAdditionalSearch(Map<String, Object> document, Map<String, Object> overrides) {
        return "SELF_ASK".equals(overrides.get("executionMode"))
                && !Boolean.TRUE.equals(document.get(EXECUTION_POLICY));
    }

    private State state(Map<String, Object> document) {
        if (!document.containsKey("chatDefaults")) return new State(Map.of(), 0, null);
        if (!(document.get("chatDefaults") instanceof Map<?, ?> namespace)
                || !Objects.equals(namespace.get("schemaVersion"), 1)
                || !(namespace.get("revision") instanceof Number revision) || revision.longValue() < 0
                || !(namespace.get("overrides") instanceof Map<?, ?> values))
            throw new IllegalStateException("preferences_document_invalid");
        Map<String, Object> clean = validate((Map<String, Object>) values);
        // Reads may race the boot scan. A pre-cutover hash must never revive the old override.
        if (legacyAdditionalSearch(document, clean)) {
            var projected = new TreeMap<>(clean);
            projected.put("executionMode", "AUTO");
            clean = Map.copyOf(projected);
        }
        return new State(clean, revision.longValue(), hash(clean));
    }
    public State patch(String owner, Map<String, Object> set, List<String> unset, long revision, String expectedHash) {
        Map<String, Object> valid = validate(set == null ? Map.of() : set);
        List<String> removed = unset == null ? List.of() : List.copyOf(unset);
        if (removed.stream().anyMatch(key -> !KEYS.contains(key) || valid.containsKey(key)))
            throw new IllegalArgumentException("invalid_unset");
        try {
            return transaction(false).execute(status -> {
                var row = row(owner, true);
                var document = document(row);
                State current = state(document);
                if (current.revision() != revision || !Objects.equals(current.hash(), expectedHash)) throw new Conflict();
                Map<String, Object> next = new TreeMap<>(current.overrides());
                next.putAll(valid); removed.forEach(next::remove);
                validate(next); // Combined sparse values must be valid before the update commits.
                if ("SELF_ASK".equals(valid.get("executionMode"))) document.put(EXECUTION_POLICY, true);
                document.put("chatDefaults", Map.of("schemaVersion", 1, "revision", Math.addExact(revision, 1), "overrides", next));
                String json = encode(document);
                if (row == null) {
                    row = new UserPreferenceProfile(); row.setOwnerKey(owner);
                    row.setProfileMeta(json); entityManager.persist(row);
                } else row.setProfileMeta(json);
                entityManager.flush();
                return new State(Map.copyOf(next), revision + 1, hash(next));
            });
        } catch (RuntimeException failure) {
            for (Throwable cause = failure; cause != null; cause = cause.getCause())
                if (cause instanceof java.sql.SQLException sql && "23505".equals(sql.getSQLState())) throw new Conflict();
            throw failure;
        }
    }
    public static Map<String, Object> validate(Map<String, Object> values) {
        if (values.size() > KEYS.size()) throw new IllegalArgumentException("unsupported_preference");
        Map<String, Object> clean = new TreeMap<>();
        for (var entry : values.entrySet()) {
            String key = entry.getKey(); Object value = entry.getValue(); boolean valid = false;
            if (value == null) throw new IllegalArgumentException("null_preference");
            if (!KEYS.contains(key)) throw new IllegalArgumentException("unsupported_preference");
            switch (key) {
                case "model" -> valid = value instanceof String text && text.length() <= 180
                        && text.matches("[a-zA-Z0-9][a-zA-Z0-9._/:+\\-]*") && !text.matches("^(sk-|AIza|eyJ).*");
                case "modelSelectionMode" -> valid = Set.of("preferred", "strict", "auto", "oauth_api").contains(value);
                case "executionMode" -> valid = value instanceof String text && java.util.Arrays.stream(
                        com.example.lms.domain.enums.ExecutionMode.values()).anyMatch(mode -> mode.name().equals(text));
                case "searchMode" -> valid = Set.of("AUTO", "OFF", "FORCE_LIGHT", "FORCE_DEEP").contains(value);
                case "ragAnswerPolicy" -> valid = Set.of("adaptive", "evidence_only").contains(value);
                case "customInstructions" -> valid = value instanceof String text
                        && text.codePointCount(0, text.length()) <= 2000;
                case "responseTone" -> valid = Set.of("neutral", "friendly", "formal").contains(value);
                case "responseLength" -> valid = Set.of("brief", "standard", "deep").contains(value);
                case "responseLanguage" -> valid = Set.of("auto", "ko", "en").contains(value);
                case "memoryMode" -> valid = Set.of("hybrid", "ephemeral", "full").contains(value);
                case "useRag", "useWebSearch", "googleSearchRescueEnabled", "chatTraceEnabled", "alwaysSearchNaverBrave" -> valid = value instanceof Boolean;
                default -> {
                    if (value instanceof Number number && Double.isFinite(number.doubleValue())) {
                        double v = number.doubleValue();
                        valid = switch (key) {
                            case "temperature" -> v >= 0 && v <= 2;
                            case "topP" -> v >= 0 && v <= 1;
                            case "frequencyPenalty", "presencePenalty" -> v >= -2 && v <= 2;
                            case "maxTokens" -> v >= 1 && v <= Integer.MAX_VALUE && v == number.intValue();
                            default -> false;
                        };
                        if (valid) value = "maxTokens".equals(key) ? (Object) number.intValue() : number.doubleValue();
                    }
                }
            }
            if (!valid) throw new IllegalArgumentException("invalid_preference_" + key);
            clean.put(key, value);
        }
        if ("strict".equals(clean.get("modelSelectionMode")) && clean.get("model") instanceof String model
                && ("auto".equals(model) || "llmrouter.auto".equals(model)))
            throw new IllegalArgumentException("strict_requires_concrete_model");
        if ("oauth_api".equals(clean.get("modelSelectionMode")) && clean.get("model") instanceof String model
                && !com.example.lms.llm.ChatGptOAuthRegistration.isRoute(model))
            throw new IllegalArgumentException("oauth_api_requires_oauth_model");
        return Collections.unmodifiableMap(clean);
    }
    private String hash(Map<String, Object> values) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(mapper.writeValueAsString(new TreeMap<>(values)).getBytes(StandardCharsets.UTF_8))); }
        catch (Exception unavailable) { throw new IllegalStateException("preferences_hash_unavailable"); }
    }
}
