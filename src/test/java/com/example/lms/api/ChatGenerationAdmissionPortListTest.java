package com.example.lms.api;

import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.*;

class ChatGenerationAdmissionPortListTest {

    private static ChatGenerationAdmissionFilter newFilter(MockEnvironment env, boolean privateDev, String allowedPorts) {
        DriverManagerDataSource ds = new DriverManagerDataSource("jdbc:h2:mem:admission_test;DB_CLOSE_DELAY=-1", "sa", "");
        ChatGenerationAdmissionFilter filter = new ChatGenerationAdmissionFilter(null, ds, new ClientOwnerKeyResolver());
        ReflectionTestUtils.setField(filter, "environment", env);
        ReflectionTestUtils.setField(filter, "privateDevelopment", privateDev);
        if (allowedPorts != null) {
            ReflectionTestUtils.setField(filter, "privateDevelopmentAllowedPorts", allowedPorts);
        }
        return filter;
    }

    @Test
    void defaultPolicyStillRequiresPort18190AndLoopback() {
        MockEnvironment wrongPort = new MockEnvironment();
        wrongPort.setActiveProfiles("local");
        wrongPort.setProperty("server.port", "18180");
        wrongPort.setProperty("server.address", "127.0.0.1");

        ChatGenerationAdmissionFilter filter = newFilter(wrongPort, true, "18190");
        IllegalStateException ex = assertThrows(IllegalStateException.class, filter::validate);
        assertEquals("chat_admission_private_development_requires_local_18190", ex.getMessage());
    }

    @Test
    void explicitLoopbackCandidatePortIsAcceptedWhileNonLoopbackIsRejected() {
        MockEnvironment candidateEnv = new MockEnvironment();
        candidateEnv.setActiveProfiles("local");
        candidateEnv.setProperty("server.port", "28190");
        candidateEnv.setProperty("server.address", "127.0.0.1");

        ChatGenerationAdmissionFilter accepted = newFilter(candidateEnv, true, "18190, 28190");
        assertDoesNotThrow(accepted::validate);

        MockEnvironment nonLoopback = new MockEnvironment();
        nonLoopback.setActiveProfiles("local");
        nonLoopback.setProperty("server.port", "28190");
        nonLoopback.setProperty("server.address", "0.0.0.0");

        ChatGenerationAdmissionFilter rejected = newFilter(nonLoopback, true, "18190, 28190");
        assertThrows(IllegalStateException.class, rejected::validate);
    }
}
