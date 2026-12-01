package com.example.lms.settings;

import com.example.lms.api.RoutingSettingsController;
import com.example.lms.domain.ConfigurationSetting;
import com.example.lms.routing.RoutingProfile;
import com.example.lms.routing.RoutingProfileResolver;
import com.example.lms.routing.RoutingSettingsService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.jdbc.datasource.embedded.EmbeddedDatabase;
import org.springframework.jdbc.datasource.embedded.EmbeddedDatabaseBuilder;
import org.springframework.jdbc.datasource.embedded.EmbeddedDatabaseType;
import org.springframework.orm.jpa.JpaTransactionManager;
import org.springframework.orm.jpa.LocalContainerEntityManagerFactoryBean;
import org.springframework.orm.jpa.SharedEntityManagerCreator;
import org.springframework.orm.jpa.persistenceunit.PersistenceManagedTypes;
import org.springframework.orm.jpa.vendor.HibernateJpaVendorAdapter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class RoutingSettingsOperationsTest {
    private static final String API = "/api/settings/routing/";
    private static final ObjectMapper JSON = new ObjectMapper();
    private EmbeddedDatabase dataSource;
    private LocalContainerEntityManagerFactoryBean database;
    private RoutingSettingsService service;
    private RoutingProfileResolver resolver;
    private MockMvc mvc;

    @BeforeEach
    void connectIsolatedSettingsTable() {
        database = new LocalContainerEntityManagerFactoryBean();
        dataSource = new EmbeddedDatabaseBuilder().generateUniqueName(true).setType(EmbeddedDatabaseType.H2).build();
        database.setDataSource(dataSource);
        database.setJpaVendorAdapter(new HibernateJpaVendorAdapter());
        database.setManagedTypes(PersistenceManagedTypes.of(ConfigurationSetting.class.getName()));
        database.setJpaPropertyMap(Map.of("hibernate.hbm2ddl.auto", "create-drop"));
        database.afterPropertiesSet();
        var factory = database.getObject();
        service = new RoutingSettingsService(new JpaTransactionManager(factory));
        ReflectionTestUtils.setField(service, "entityManager", SharedEntityManagerCreator.createSharedEntityManager(factory));
        resolver = mock(RoutingProfileResolver.class);
        mvc = MockMvcBuilders.standaloneSetup(new RoutingSettingsController(service, resolver, null, null))
                .defaultRequest(post("/").contentType(MediaType.APPLICATION_JSON).accept(MediaType.APPLICATION_JSON))
                .build();
    }

    @AfterEach
    void closeDatabase() {
        if (database != null) database.destroy();
        if (dataSource != null) dataSource.shutdown();
    }

    @Test
    void previewSaveCompareAndRollbackUseTheSameVersionedProfile() throws Exception {
        var original = service.read();
        var enabled = new RoutingProfile(1, 0, true, Map.of(), false, BigDecimal.ZERO);
        mvc.perform(post(API + "preview").content("{\"profile\":" + enabled.json() + "}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.writes").value(0))
                .andExpect(jsonPath("$.before.profile.enabled").value(false))
                .andExpect(jsonPath("$.proposedProfile.enabled").value(true));
        assertEquals(original, service.read());

        mvc.perform(post(API + "save").content("{\"expectedRevision\":0,\"reason\":\"PROVIDER_RECOVERY\",\"profile\":"
                        + enabled.json() + "}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.profileRevision").value(1));
        var applied = service.read();
        var cas = JSON.writeValueAsString(Map.of("expectedRevision", 1, "expectedProfileHash", applied.profileHash()));
        mvc.perform(post(API + "read"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.latestChange.reason").value("PROVIDER_RECOVERY"))
                .andExpect(jsonPath("$.latestChange.before.profile.enabled").value(false))
                .andExpect(jsonPath("$.latestChange.after.profile.enabled").value(true));

        mvc.perform(post(API + "rollback").contentType(MediaType.TEXT_PLAIN).content(cas))
                .andExpect(status().isUnsupportedMediaType());
        mvc.perform(post(API + "rollback").content("{\"expectedRevision\":0}"))
                .andExpect(status().isConflict());
        assertEquals(applied, service.read());
        mvc.perform(post(API + "rollback").content(cas))
                .andExpect(status().isOk()).andExpect(jsonPath("$.profileRevision").value(2))
                .andExpect(jsonPath("$.profile.enabled").value(false));
        var restored = service.read();
        mvc.perform(post(API + "rollback").content(cas)).andExpect(status().isConflict());
        mvc.perform(post(API + "rollback").content(JSON.writeValueAsString(
                        Map.of("expectedRevision", 2, "expectedProfileHash", restored.profileHash()))))
                .andExpect(status().isConflict());
        assertEquals(restored, service.read());
        mvc.perform(post(API + "read")).andExpect(jsonPath("$.latestChange.reason").value("ROLLBACK"));
    }

    @Test
    void rejectsSensitiveOrUnsupportedReasonWithoutWriting() throws Exception {
        var original = service.read();
        mvc.perform(post(API + "save").content("{\"expectedRevision\":0,\"reason\":\"not-allowlisted\",\"profile\":"
                        + original.profile().json() + "}"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.reasonCode").value("invalid_routing_request"));
        assertEquals(original, service.read());
    }

    @Test
    void canRestoreAnInactiveProfileWithAnUnavailableRoute() throws Exception {
        var role = RoutingProfile.Role.MAIN_FAST;
        var binding = new RoutingProfile.Binding(role, "registered-route", "llmrouter.fixture", List.of(), 0);
        var disabled = new RoutingProfile(1, 0, false, Map.of(role, binding), false, BigDecimal.ZERO);
        var previous = service.save(disabled, 0, null);
        var enabled = new RoutingProfile(1, 0, true, Map.of(), false, BigDecimal.ZERO);
        var applied = service.save(enabled, previous.profileRevision(), previous.profileHash());
        when(resolver.validate(any())).thenThrow(new IllegalArgumentException("route_not_observed_or_unavailable"));

        mvc.perform(post(API + "rollback").content(JSON.writeValueAsString(Map.of(
                        "expectedRevision", applied.profileRevision(), "expectedProfileHash", applied.profileHash()))))
                .andExpect(status().isOk());
        assertEquals(disabled.atRevision(3), service.read().profile());
    }
}
