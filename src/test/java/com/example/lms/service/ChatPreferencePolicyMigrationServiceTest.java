package com.example.lms.service;

import com.example.lms.domain.ConfigurationSetting;
import com.example.lms.domain.UserPreferenceProfile;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.EntityManagerFactory;
import org.hibernate.cfg.Configuration;
import org.junit.jupiter.api.*;
import org.springframework.orm.jpa.JpaTransactionManager;
import org.springframework.orm.jpa.SharedEntityManagerCreator;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.List;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

class ChatPreferencePolicyMigrationServiceTest {
    EntityManagerFactory emf;
    ChatPreferenceService preferences;
    ChatPreferencePolicyMigrationService migration;
    final String a = "a".repeat(64), b = "b".repeat(64), c = "c".repeat(64),
            d = "d".repeat(64), e = "e".repeat(64);

    @BeforeEach void open() {
        emf = new Configuration().addAnnotatedClass(UserPreferenceProfile.class).addAnnotatedClass(ConfigurationSetting.class)
                .setProperty("hibernate.connection.driver_class", "org.h2.Driver")
                .setProperty("hibernate.connection.url", "jdbc:h2:mem:prefmig" + System.nanoTime() + ";MODE=MariaDB;DB_CLOSE_DELAY=-1")
                .setProperty("hibernate.hbm2ddl.auto", "create-drop").setProperty("hibernate.show_sql", "false").buildSessionFactory();
        var tx = new JpaTransactionManager(emf); var mapper = new ObjectMapper();
        preferences = new ChatPreferenceService(tx, mapper);
        ReflectionTestUtils.setField(preferences, "entityManager", SharedEntityManagerCreator.createSharedEntityManager(emf));
        migration = new ChatPreferencePolicyMigrationService(tx, mapper, false);
        ReflectionTestUtils.setField(migration, "entityManager", SharedEntityManagerCreator.createSharedEntityManager(emf));
        try (var em = emf.createEntityManager()) {
            em.getTransaction().begin();
            em.createNativeQuery("create table chat_session(id bigint primary key, session_meta text, title varchar(60))").executeUpdate();
            em.getTransaction().commit();
        }
    }
    @AfterEach void close() { emf.close(); }

    @Test void bootMigratesStoredControlsOnlyAndLeavesHistoryAndNewChoicesAlone() {
        var em = emf.createEntityManager();
        String old = """
                {"executionMode":"SELF_ASK","execution_mode":"SELF_ASK","searchMode":"OFF",
                 "receipt":{"executionMode":"SELF_ASK"},"number":0.12345678901234567890123456789}
                """;
        String chosen = old.replace("{\"executionMode\"", "{\"executionModePolicy\":true,\"executionMode\"");
        String fast = "{\"executionMode\":\"STRIKE\",\"receipt\":\"SELF_ASK\"}";
        String corrupt = "{SELF_ASK";
        String legacyAlias = "{\"execution_mode\":\"SELF_ASK\"}";
        try {
            em.getTransaction().begin();
            em.createNativeQuery("create table chat_message(id bigint primary key, content text)").executeUpdate();
            em.createNativeQuery("insert into chat_message values(1,'historic SELF_ASK')").executeUpdate();
            int id = 0;
            for (String value : List.of(old, chosen, fast, corrupt, legacyAlias)) {
                em.createNativeQuery("insert into chat_session values(?1, ?2, 'original')")
                        .setParameter(1, ++id).setParameter(2, value).executeUpdate();
            }
            em.getTransaction().commit();
            migration.migrateOnReady();
            var query = em.createNativeQuery("select session_meta from chat_session order by id", String.class);
            var once = query.getResultList();
            assertEquals(old.replaceFirst("SELF_ASK", "AUTO").replaceFirst("SELF_ASK", "AUTO")
                    .replaceAll("\\s", ""), once.get(0).toString().replaceAll("\\s", ""));
            assertEquals(List.of(chosen, fast, corrupt, "{\"execution_mode\":\"AUTO\"}"), once.subList(1, 5));
            migration.migrateOnReady();
            assertEquals(once, query.getResultList());
            assertEquals(5L, ((Number) em.createNativeQuery("select count(*) from chat_session where title='original'").getSingleResult()).longValue());
            assertEquals("historic SELF_ASK", em.createNativeQuery("select content from chat_message", String.class).getSingleResult());
        } finally { em.close(); }
    }

    @Test void autoMigrationPreservesFullPrecisionInUnrelatedProfileFields() {
        String decimal = "0.12345678901234567890123456789";
        insertRaw(a, "{\"other\":" + decimal + ",\"chatDefaults\":{\"schemaVersion\":1,\"revision\":1,"
                + "\"overrides\":{\"executionMode\":\"SELF_ASK\"}}}");
        migration.migrateOnReady();
        assertTrue(rawMeta(a).contains(decimal));
        assertEquals(2, preferences.read(a).revision());
    }

    @Test void serverDefaultCannotReintroduceLegacyModeAndUnrelatedKeysRemainUnchanged() {
        try (var em = emf.createEntityManager()) {
            em.getTransaction().begin();
            em.persist(new ConfigurationSetting(SettingsService.KEY_EXECUTION_MODE, "SELF_ASK"));
            em.persist(new ConfigurationSetting("test.other", "SELF_ASK"));
            em.getTransaction().commit();
            migration.migrateOnReady();
            em.clear();
            var setting = em.find(ConfigurationSetting.class, SettingsService.KEY_EXECUTION_MODE);
            assertEquals("AUTO", setting.getSettingValue());
            assertEquals("SELF_ASK", em.find(ConfigurationSetting.class, "test.other").getSettingValue());
            em.getTransaction().begin();
            setting.setSettingValue("STRIKE");
            em.getTransaction().commit();
            migration.migrateOnReady();
            em.clear();
            assertEquals("STRIKE", em.find(ConfigurationSetting.class, SettingsService.KEY_EXECUTION_MODE).getSettingValue());
        }
    }

    @Test void escapedLegacyValuesAreDecodedBeforeDecidingWhetherToMigrate() {
        String controls = "{\"executionMode\":\"SELF_\\u0041SK\"}";
        insertRaw(a, "{\"chatDefaults\":{\"schemaVersion\":1,\"revision\":2,\"overrides\":" + controls + "}}");
        try (var em = emf.createEntityManager()) {
            em.getTransaction().begin();
            em.createNativeQuery("insert into chat_session values(1, ?1, 'old')").setParameter(1, controls).executeUpdate();
            em.getTransaction().commit();
            migration.migrateOnReady();
            assertAll(
                    () -> assertEquals(3, preferences.read(a).revision()),
                    () -> assertEquals("{\"executionMode\":\"AUTO\"}",
                            em.createNativeQuery("select session_meta from chat_session", String.class).getSingleResult()));
        }
    }

    private void insertRaw(String owner, String meta) {
        var em = emf.createEntityManager();
        try {
            em.getTransaction().begin();
            var row = new UserPreferenceProfile(); row.setOwnerKey(owner); row.setProfileMeta(meta);
            em.persist(row); em.getTransaction().commit();
        } finally { em.close(); }
    }
    private String rawMeta(String owner) {
        var em = emf.createEntityManager();
        try {
            return em.createQuery("select p.profileMeta from UserPreferenceProfile p where p.ownerKey = :owner",
                    String.class).setParameter("owner", owner).getSingleResult();
        } finally { em.close(); }
    }
    private Object flag(String owner) {
        return preferences.read(owner).overrides().get(ChatPreferencePolicyMigrationService.POLICY_KEY);
    }

    @Test void autoCutoverChangesOnlyOldAdditionalSearchAndRespectsLaterChoices() throws Exception {
        String legacy = """
            {"chatOwnerMemory":{"note":"keep"},"chatPolicy":{"version":2},"chatDefaults":{
              "schemaVersion":1,"revision":7,"other":"untouched","overrides":{
                "executionMode":"SELF_ASK","searchMode":"OFF","useRag":false,"chatTraceEnabled":true}}}
            """;
        insertRaw(a, legacy);
        insertRaw(b, legacy.replace("SELF_ASK", "STRIKE"));
        insertRaw(c, "{not-json");
        insertRaw(d, legacy.replace("SELF_ASK", "AUTO"));
        String beforeB = rawMeta(b), beforeD = rawMeta(d);
        var newChoice = preferences.patch(e, Map.of("executionMode", "SELF_ASK"), List.of(), 0, null);
        assertEquals("AUTO", preferences.read(a).overrides().get("executionMode"));
        migration.migrateOnReady();
        var migrated = preferences.read(a);
        assertEquals(8, migrated.revision());
        assertEquals(Map.of("executionMode", "AUTO", "searchMode", "OFF", "useRag", false,
                "chatTraceEnabled", true), migrated.overrides());
        var json = new ObjectMapper();
        assertEquals(json.readTree(legacy.replace("SELF_ASK", "AUTO").replace("\"revision\":7", "\"revision\":8")),
                json.readTree(rawMeta(a)));
        assertEquals(beforeB, rawMeta(b));
        assertEquals(beforeD, rawMeta(d));
        assertEquals("{not-json", rawMeta(c));
        assertEquals(newChoice, preferences.read(e));
        assertThrows(ChatPreferenceService.Conflict.class,
                () -> preferences.patch(a, Map.of("useRag", true), List.of(), 7, migrated.hash()));
        var saved = preferences.patch(a, Map.of("executionMode", "SELF_ASK"), List.of(), 8, migrated.hash());
        migration.migrateOnReady();
        assertEquals("SELF_ASK", saved.overrides().get("executionMode"));
        assertEquals(saved, preferences.read(a));
    }

    @Test void applyMigratesOncePreservesChoicesAndIsolatesCorruption() {
        var aState = preferences.patch(a, Map.of("memoryMode", "full", "customInstructions", "keep me"), List.of(), 0, null);
        preferences.patch(b, Map.of("alwaysSearchNaverBrave", false), List.of(), 0, null);
        preferences.patch(e, Map.of("model", "gpt-5.6-luna", "modelSelectionMode", "strict"), List.of(), 0, null);
        assertTrue(preferences.ownerMemoryCommand(a, "기억해: 표식=구름-7", true).orElseThrow().contains("저장"));
        insertRaw(c, "{not-json");
        insertRaw(d, "{\"lensSettings\":{\"enabled\":false}}");

        var dry = migration.dryRun();
        assertEquals(5, dry.scanned());
        assertEquals(2, dry.updated());
        assertEquals(2, dry.inherited());
        assertEquals(0, dry.excluded());
        assertEquals(1, dry.errors());
        assertFalse(dry.failures().isEmpty());
        assertNull(flag(a)); // dryRun never writes
        assertEquals("{not-json", rawMeta(c));

        var report = migration.apply();
        assertEquals(5, report.scanned());
        assertEquals(2, report.updated());
        assertEquals(2, report.inherited());
        assertEquals(0, report.excluded());
        assertEquals(1, report.errors());
        assertEquals(Boolean.TRUE, flag(a));
        assertEquals(aState.revision() + 1, preferences.read(a).revision());
        assertEquals("keep me", preferences.read(a).overrides().get("customInstructions"));
        assertEquals("full", preferences.read(a).overrides().get("memoryMode"));
        assertEquals("구름-7", preferences.ownerMemoryCommand(a, "기억 불러와: 표식", true).orElseThrow());
        assertEquals(Boolean.FALSE, flag(b)); // explicit user false preserved
        assertEquals("gpt-5.6-luna", preferences.read(e).overrides().get("model"));
        assertEquals("strict", preferences.read(e).overrides().get("modelSelectionMode"));
        assertEquals(Boolean.TRUE, flag(e));
        assertEquals("{\"lensSettings\":{\"enabled\":false}}", rawMeta(d)); // untouched
        assertEquals("{not-json", rawMeta(c)); // corrupt row quarantined, never rewritten

        var again = migration.apply(); // idempotent: everything already migrated or quarantined
        assertEquals(0, again.updated());
        assertEquals(3, again.excluded());
        assertEquals(1, again.inherited());
        assertEquals(1, again.errors());

        var st = preferences.read(a); // user turns the flag off after migration; restart must not stomp it
        preferences.patch(a, Map.of("alwaysSearchNaverBrave", false), List.of(), st.revision(), st.hash());
        var third = migration.apply();
        assertEquals(0, third.updated());
        assertEquals(Boolean.FALSE, flag(a));
    }

    @Test void rollbackRevertsOnlyMigrationWritesAndKeepsUserEdits() {
        preferences.patch(a, Map.of("memoryMode", "hybrid"), List.of(), 0, null);
        preferences.patch(b, Map.of("memoryMode", "hybrid"), List.of(), 0, null);
        preferences.patch(c, Map.of("alwaysSearchNaverBrave", false), List.of(), 0, null);
        migration.apply();
        assertEquals(Boolean.TRUE, flag(a));
        assertEquals(Boolean.TRUE, flag(b));
        var bState = preferences.read(b); // user flips to false after migration
        preferences.patch(b, Map.of("alwaysSearchNaverBrave", false), List.of(), bState.revision(), bState.hash());

        var back = migration.rollback();
        assertEquals(3, back.scanned());
        assertEquals(1, back.updated());
        assertEquals(2, back.inherited());
        assertEquals(0, back.errors());
        assertFalse(preferences.read(a).overrides().containsKey("alwaysSearchNaverBrave"));
        assertEquals(Boolean.FALSE, flag(b)); // user edit wins over rollback
        assertEquals(Boolean.FALSE, flag(c)); // user-owned flag is never reverted

        var again = migration.rollback();
        assertEquals(3, again.excluded()); // second rollback is a no-op

        var re = migration.apply();
        assertEquals(1, re.updated());
        assertEquals(2, re.inherited());
        assertEquals(Boolean.TRUE, flag(a));
        assertEquals(Boolean.FALSE, flag(b));
        assertEquals(Boolean.FALSE, flag(c));
    }

    @Test void invalidStoredValuesAreQuarantinedAndRowIsUntouched() {
        insertRaw(a, "{\"chatDefaults\":{\"schemaVersion\":1,\"revision\":4,\"overrides\":{\"temperature\":9}}}");
        insertRaw(b, "{\"chatDefaults\":{\"schemaVersion\":2,\"revision\":1,\"overrides\":{}}}");
        insertRaw(c, "{\"chatDefaults\":null}");
        var report = migration.apply();
        assertEquals(3, report.scanned());
        assertEquals(0, report.updated());
        assertEquals(3, report.errors());
        assertEquals(3, report.failures().size());
        assertEquals("{\"chatDefaults\":{\"schemaVersion\":1,\"revision\":4,\"overrides\":{\"temperature\":9}}}", rawMeta(a));
    }

    @Test void markerStampKeepsRevisionHashAndPatchStillHonorsCas() {
        var st = preferences.patch(a, Map.of("alwaysSearchNaverBrave", true, "responseTone", "friendly"), List.of(), 0, null);
        var report = migration.apply();
        assertEquals(1, report.inherited());
        var after = preferences.read(a);
        assertEquals(st.revision(), after.revision()); // marker-only write does not disturb CAS
        assertEquals(st.hash(), after.hash());
        preferences.patch(a, Map.of("responseTone", "neutral"), List.of(), st.revision(), st.hash());
        assertEquals("neutral", preferences.read(a).overrides().get("responseTone"));
        assertTrue(rawMeta(a).contains("\"chatPolicy\"")); // marker survives patch() rewrites of chatDefaults
        assertEquals(0, migration.apply().updated());
    }
}
