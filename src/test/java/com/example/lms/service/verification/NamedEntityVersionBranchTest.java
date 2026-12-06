package com.example.lms.service.verification;

import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertTrue;

class NamedEntityVersionBranchTest {
    private final NamedEntityValidator validator = new NamedEntityValidator();
    private final List<String> evidence = List.of(
            "Users are encouraged to upgrade to Spring Boot 3.4.x or 3.5.x.");

    @ParameterizedTest
    @ValueSource(strings = {
            "권장 업그레이드 라인은 Spring Boot 3.4.x 또는 Spring Boot 3.5.x입니다. [W1]",
            "권장 업그레이드 라인은 **Spring Boot 3.4.x** 또는 **Spring Boot 3.5.x**입니다. [W1]",
            "권장 업그레이드 계열은 `3.4.x` 또는 Spring Boot `3.5.x`입니다. [W1]"
    })
    void acceptsSupportedVersionBranchesWithProductNamesAndMarkup(String answer) {
        assertTrue(validator.findUnsupportedEntities(answer, evidence).isEmpty());
    }

    @Test
    void stillRejectsAnUnlistedBranchAndAnUnrelatedProduct() {
        var unsupported = validator.findUnsupportedEntities(
                "권장 업그레이드 라인은 **Spring Boot 3.4.x** 또는 **Spring Boot 3.6.x**입니다. [W1]",
                evidence);
        assertTrue(unsupported.contains("3.6.x"));
        assertTrue(validator.findUnsupportedEntities(
                "권장 업그레이드 라인은 **Fake Boot 3.4.x**입니다. [W1]", evidence).contains("Fake Boot"));
        assertTrue(validator.findUnsupportedEntities("라인은 8.1.0을 지원합니다.", evidence).contains("라인"));
    }
}
