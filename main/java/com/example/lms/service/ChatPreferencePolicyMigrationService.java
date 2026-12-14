package com.example.lms.service;

import com.example.lms.domain.ConfigurationSetting;
import com.example.lms.domain.UserPreferenceProfile;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.EntityManager;
import jakarta.persistence.LockModeType;
import jakarta.persistence.PersistenceContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.cache.annotation.CacheEvict;
import org.springframework.cache.annotation.Caching;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;

/**
 * One-shot, idempotent migration applying policy version {@value #POLICY_VERSION}
 * (defaults-version '2': introduces {@code alwaysSearchNaverBrave}) to existing
 * {@code user_preference_profile} rows.
 *
 * The marker is a top-level {@code chatPolicy:{version,applied,at}} object inside the
 * same profileMeta document. It lives outside {@code chatDefaults} on purpose:
 * ChatPreferenceService.patch() replaces only the chatDefaults namespace, so the marker
 * survives later user writes and prevents the migration from re-applying (stomping an
 * explicit {@code false} or a different model) on restart. Rows whose stored overrides
 * already carry the key keep their value verbatim (INHERITED, marker stamp only); corrupt
 * JSON or invalid stored values are quarantined per row (ERROR) and never rewritten.
 * Revision is bumped only when overrides actually change, so marker-only writes do not
 * disturb in-flight revision/hash CAS holders.
 */
@Service
public class ChatPreferencePolicyMigrationService {
    private static final Logger log = LoggerFactory.getLogger(ChatPreferencePolicyMigrationService.class);
    public static final int POLICY_VERSION = 2;
    public static final String POLICY_KEY = "alwaysSearchNaverBrave";
    private static final String CHAT_DEFAULTS = "chatDefaults";
    private static final String POLICY_NAMESPACE = "chatPolicy";
    private static final String LEGACY_MODE = "%SELF!_ASK%";
    private static final String JSON_ESCAPE = "%\\u%";
    private static final int FAILURE_SAMPLE_LIMIT = 20;

    public enum Mode { DRY_RUN, APPLY, ROLLBACK }

    /** scanned=rows examined; updated=overrides written; inherited=user value carried
     *  into the policy unchanged (marker-only or no write); excluded=already current or
     *  nothing to undo; errors=quarantined rows; failures=bounded row#id:reason samples. */
    public record Report(Mode mode, int scanned, int updated, int inherited, int excluded,
            int errors, List<String> failures) {}

    private enum Disposition { UPDATED, INHERITED, EXCLUDED }
    private record Plan(Disposition disposition, Map<String, Object> document) {
        boolean writes() { return document != null; }
    }

    @PersistenceContext private EntityManager entityManager;
    private final PlatformTransactionManager manager;
    private final ObjectMapper mapper;
    private final boolean runOnReady;

    public ChatPreferencePolicyMigrationService(PlatformTransactionManager manager, ObjectMapper mapper,
            @Value("${chat.preference.policy-migration.on-ready:false}") boolean runOnReady) {
        this.manager = manager; this.mapper = mapper; this.runOnReady = runOnReady;
    }

    private TransactionTemplate transaction(boolean readOnly) {
        var tx = new TransactionTemplate(manager);
        tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        tx.setReadOnly(readOnly); tx.setTimeout(10);
        return tx;
    }

    /** Apply legacy execution defaults independently of the opt-in Naver/Brave policy. */
    @EventListener(ApplicationReadyEvent.class)
    @Caching(evict = {
            @CacheEvict(cacheNames = "settings", key = "'all'"),
            @CacheEvict(cacheNames = "settings", key = "'k:" + SettingsService.KEY_EXECUTION_MODE + "'")
    })
    public void migrateOnReady() {
        try {
            Integer updated = transaction(false).execute(status -> {
                var setting = entityManager.find(ConfigurationSetting.class, SettingsService.KEY_EXECUTION_MODE,
                        LockModeType.PESSIMISTIC_WRITE);
                if (setting == null || !"SELF_ASK".equals(setting.getSettingValue())) return 0;
                setting.setSettingValue("AUTO");
                return 1;
            });
            log.info("[auto-search-default] updated={}", updated);
        } catch (RuntimeException failure) {
            log.warn("[auto-search-default] failed: {}", failure.getClass().getSimpleName());
        }
        // Independent from the optional Naver/Brave migration and its rollback marker.
        try {
            Report report = run(Mode.APPLY, true);
            log.info("[auto-search] scanned={} updated={} excluded={} errors={}",
                    report.scanned(), report.updated(), report.excluded(), report.errors());
        } catch (RuntimeException failure) {
            log.warn("[auto-search] scan failed, read projection remains active: {}", failure.getClass().getSimpleName());
        }
        try {
            Report sessions = migrateSessions();
            log.info("[auto-search-sessions] scanned={} updated={} excluded={} errors={}",
                    sessions.scanned(), sessions.updated(), sessions.excluded(), sessions.errors());
        } catch (RuntimeException failure) {
            log.warn("[auto-search-sessions] scan failed: {}", failure.getClass().getSimpleName());
        }
        if (!runOnReady) return;
        try {
            Report report = apply();
            if (report.errors() > 0) log.warn("[pref-migration] applied with row errors: {}", report);
            else log.info("[pref-migration] applied: {}", report);
        } catch (Exception failure) {
            log.warn("[pref-migration] apply failed; startup continues", failure);
        }
    }

    public Report dryRun() { return run(Mode.DRY_RUN); }
    public Report apply() { return run(Mode.APPLY); }
    public Report rollback() { return run(Mode.ROLLBACK); }

    private Report run(Mode mode) {
        return run(mode, false);
    }

    private Report run(Mode mode, boolean autoSearch) {
        List<Long> ids = transaction(true).execute(status -> {
            // JSON may encode any letter as a Unicode escape. Decide on decoded keys and values.
            String filter = autoSearch
                    ? " where p.profileMeta like :legacy escape '!' or p.profileMeta like :encoded escape '!'" : "";
            var query = entityManager.createQuery(
                    "select p.id from UserPreferenceProfile p" + filter + " order by p.id", Long.class);
            if (autoSearch) query.setParameter("legacy", LEGACY_MODE).setParameter("encoded", JSON_ESCAPE);
            return query.getResultList();
        });
        var counters = new Counters(mode);
        for (Long id : ids == null ? List.<Long>of() : ids) {
            try {
                Disposition disposition = transaction(mode == Mode.DRY_RUN).execute(status -> {
                    var row = mode == Mode.DRY_RUN
                            ? entityManager.find(UserPreferenceProfile.class, id)
                            : entityManager.find(UserPreferenceProfile.class, id, LockModeType.PESSIMISTIC_WRITE);
                    if (row == null) return Disposition.EXCLUDED; // deleted between scan and lock
                    var plan = autoSearch ? planAutoSearch(searchDocument(row.getProfileMeta())) : plan(mode, document(row));
                    if (mode != Mode.DRY_RUN && plan.writes()) {
                        if (autoSearch) {
                            // Preserve the owner's activity timestamp as well as unrelated fields.
                            entityManager.createQuery("update UserPreferenceProfile p set p.profileMeta = :meta where p.id = :id")
                                    .setParameter("meta", encode(plan.document())).setParameter("id", id).executeUpdate();
                        } else {
                            row.setProfileMeta(encode(plan.document()));
                            entityManager.flush();
                        }
                    }
                    return plan.disposition();
                });
                counters.count(disposition);
            } catch (Exception invalid) {
                counters.error(id, invalid);
            }
        }
        return counters.report();
    }

    private Map<String, Object> searchDocument(String json) {
        try {
            return mapper.readerFor(Map.class)
                    .with(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS, DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
                    .with(JsonParser.Feature.STRICT_DUPLICATE_DETECTION).readValue(json);
        } catch (Exception invalid) {
            throw new IllegalStateException("invalid_search_document");
        }
    }

    private Report migrateSessions() {
        List<?> ids = transaction(true).execute(status -> entityManager.createNativeQuery(
                "select id from chat_session where session_meta like ?1 escape '!' or session_meta like ?2 escape '!' order by id")
                .setParameter(1, LEGACY_MODE).setParameter(2, JSON_ESCAPE)
                .getResultList());
        var counters = new Counters(Mode.APPLY);
        for (Object key : ids == null ? List.of() : ids) {
            long id = ((Number) key).longValue();
            try {
                Disposition result = transaction(false).execute(status -> migrateSession(id));
                counters.count(result);
            } catch (RuntimeException invalid) {
                counters.error(id, invalid);
            }
        }
        return counters.report();
    }

    private Disposition migrateSession(long id) {
        // Lock and re-read only the metadata. Never load, merge or rewrite the message collection.
        var rows = entityManager.createNativeQuery(
                "select session_meta from chat_session where id = ?1 for update", String.class)
                .setParameter(1, id).getResultList();
        if (rows.isEmpty() || rows.get(0) == null) return Disposition.EXCLUDED;
        var meta = searchDocument((String) rows.get(0));
        if (Boolean.TRUE.equals(meta.get("executionModePolicy"))) return Disposition.EXCLUDED;
        boolean changed = meta.replace("executionMode", "SELF_ASK", "AUTO");
        changed |= meta.replace("execution_mode", "SELF_ASK", "AUTO");
        if (!changed) return Disposition.EXCLUDED;
        entityManager.createNativeQuery("update chat_session set session_meta = ?1 where id = ?2")
                .setParameter(1, encode(meta)).setParameter(2, id).executeUpdate();
        return Disposition.UPDATED;
    }

    private Plan planAutoSearch(Map<String, Object> document) {
        Object namespace = document.get(CHAT_DEFAULTS);
        if (namespace == null) return new Plan(Disposition.EXCLUDED, null);
        var values = overrides(namespace);
        if (!ChatPreferenceService.legacyAdditionalSearch(document, values))
            return new Plan(Disposition.EXCLUDED, null);
        ChatPreferenceService.validate(values);
        // The decoded document belongs to this locked row. Preserve all sibling namespaces and fields.
        @SuppressWarnings("unchecked") var defaults = (Map<String, Object>) namespace;
        defaults.put("revision", Math.addExact(revision(namespace), 1));
        values.put("executionMode", "AUTO");
        return new Plan(Disposition.UPDATED, document);
    }

    private Plan plan(Mode mode, Map<String, Object> document) {
        return mode == Mode.ROLLBACK ? planRollback(document) : planApply(document);
    }

    private Plan planApply(Map<String, Object> document) {
        if (policyVersion(document) >= POLICY_VERSION) return new Plan(Disposition.EXCLUDED, null);
        if (!document.containsKey(CHAT_DEFAULTS)) return new Plan(Disposition.INHERITED, null);
        var namespace = document.get(CHAT_DEFAULTS);
        Map<String, Object> overrides = overrides(namespace); // malformed -> ERROR by caller
        Map<String, Object> clean = ChatPreferenceService.validate(overrides); // invalid -> ERROR by caller
        var next = new LinkedHashMap<>(document);
        if (clean.containsKey(POLICY_KEY)) { // validate() guarantees a Boolean value
            next.put(POLICY_NAMESPACE, marker(Map.of()));
            return new Plan(Disposition.INHERITED, next);
        }
        var merged = new TreeMap<>(clean);
        merged.put(POLICY_KEY, Boolean.TRUE);
        next.put(CHAT_DEFAULTS, Map.of("schemaVersion", 1,
                "revision", Math.addExact(revision(namespace), 1), "overrides", merged));
        next.put(POLICY_NAMESPACE, marker(Map.<String, Object>of(POLICY_KEY, Boolean.TRUE)));
        return new Plan(Disposition.UPDATED, next);
    }

    private Plan planRollback(Map<String, Object> document) {
        Map<String, Object> marker = policyMarker(document);
        if (marker == null) return new Plan(Disposition.EXCLUDED, null); // nothing of ours to undo
        var next = new LinkedHashMap<>(document);
        next.remove(POLICY_NAMESPACE);
        if (!document.containsKey(CHAT_DEFAULTS)) return new Plan(Disposition.UPDATED, next);
        var namespace = document.get(CHAT_DEFAULTS);
        Map<String, Object> overrides = overrides(namespace); // corrupt row stays untouched -> ERROR
        Object recorded = marker.get("applied") instanceof Map<?, ?> applied ? applied.get(POLICY_KEY) : null;
        if (recorded != null && Objects.equals(overrides.get(POLICY_KEY), recorded)) {
            var merged = new TreeMap<>(ChatPreferenceService.validate(overrides));
            merged.remove(POLICY_KEY);
            next.put(CHAT_DEFAULTS, Map.of("schemaVersion", 1,
                    "revision", Math.addExact(revision(namespace), 1), "overrides", merged));
            return new Plan(Disposition.UPDATED, next); // reverts to sparse inherit
        }
        return new Plan(Disposition.INHERITED, next); // user-changed or user-owned flag is preserved
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> document(UserPreferenceProfile row) {
        String meta = row.getProfileMeta();
        if (meta == null || meta.isBlank()) return new LinkedHashMap<>();
        try { return new LinkedHashMap<>(mapper.readValue(meta, Map.class)); }
        catch (Exception invalid) { throw new IllegalStateException("preferences_document_invalid"); }
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> overrides(Object namespace) {
        if (!(namespace instanceof Map<?, ?> ns) || !Objects.equals(ns.get("schemaVersion"), 1)
                || !(ns.get("revision") instanceof Number revision) || revision.longValue() < 0
                || !(ns.get("overrides") instanceof Map<?, ?>))
            throw new IllegalStateException("preferences_document_invalid");
        return (Map<String, Object>) ns.get("overrides");
    }

    private long revision(Object namespace) {
        return ((Number) ((Map<?, ?>) namespace).get("revision")).longValue();
    }

    private int policyVersion(Map<String, Object> document) {
        var marker = document.get(POLICY_NAMESPACE);
        return marker instanceof Map<?, ?> ns && ns.get("version") instanceof Number version
                ? version.intValue() : 0;
    }

    private Map<String, Object> policyMarker(Map<String, Object> document) {
        var marker = document.get(POLICY_NAMESPACE);
        if (!(marker instanceof Map<?, ?> ns)
                || !(ns.get("version") instanceof Number version) || version.intValue() != POLICY_VERSION)
            return null; // absent or foreign marker is not ours to undo
        @SuppressWarnings("unchecked") var typed = (Map<String, Object>) marker;
        return typed;
    }

    private Map<String, Object> marker(Map<String, Object> applied) {
        var marker = new LinkedHashMap<String, Object>();
        marker.put("version", POLICY_VERSION);
        marker.put("applied", applied);
        marker.put("at", Instant.now().toString());
        return marker;
    }

    private String encode(Map<String, Object> document) {
        try { return mapper.writeValueAsString(document); }
        catch (Exception invalid) { throw new IllegalStateException("preferences_encode_failed"); }
    }

    private static final class Counters {
        final Mode mode; int scanned, updated, inherited, excluded, errors;
        final List<String> failures = new ArrayList<>();
        Counters(Mode mode) { this.mode = mode; }
        void count(Disposition disposition) {
            scanned++;
            switch (disposition) {
                case UPDATED -> updated++;
                case INHERITED -> inherited++;
                case EXCLUDED -> excluded++;
            }
        }
        void error(Long id, Exception invalid) {
            scanned++; errors++;
            if (failures.size() < FAILURE_SAMPLE_LIMIT)
                failures.add("row#" + id + ":" + String.valueOf(invalid.getMessage()));
        }
        Report report() {
            return new Report(mode, scanned, updated, inherited, excluded, errors, List.copyOf(failures));
        }
    }
}
