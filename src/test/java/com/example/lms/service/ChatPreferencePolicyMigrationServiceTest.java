package com.example.lms.service;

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
        emf = new Configuration().addAnnotatedClass(UserPreferenceProfile.class)
                .setProperty("hibernate.connection.driver_class", "org.h2.Driver")
                .setProperty("hibernate.connection.url", "jdbc:h2:mem:prefmig" + System.nanoTime() + ";MODE=MariaDB;DB_CLOSE_DELAY=-1")
                .setProperty("hibernate.hbm2ddl.auto", "create-drop").setProperty("hibernate.show_sql", "false").buildSessionFactory();
        var tx = new JpaTransactionManager(emf); var mapper = new ObjectMapper();
        preferences = new ChatPreferenceService(tx, mapper);
        ReflectionTestUtils.setField(preferences, "entityManager", SharedEntityManagerCreator.createSharedEntityManager(emf));
        migration = new ChatPreferencePolicyMigrationService(tx, mapper, false);
        ReflectionTestUtils.setField(migration, "entityManager", SharedEntityManagerCreator.createSharedEntityManager(emf));
    }
    @AfterEach void close() { emf.close(); }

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
