package com.example.lms.toolbelt;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.tngtech.archunit.base.DescribedPredicate;
import com.tngtech.archunit.core.domain.JavaClasses;
import com.tngtech.archunit.core.domain.JavaConstructorCall;
import com.tngtech.archunit.core.importer.ClassFileImporter;
import com.tngtech.archunit.core.importer.ImportOption;
import com.tngtech.archunit.lang.ArchRule;
import org.junit.jupiter.api.Test;
import org.springframework.stereotype.Controller;
import org.springframework.stereotype.Service;
import org.springframework.web.bind.annotation.RestController;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.stream.Collectors;

import static com.tngtech.archunit.lang.syntax.ArchRuleDefinition.noClasses;
import static org.junit.jupiter.api.Assertions.*;

class ArchitectureRulesTest {
    private static final Path BASELINE = Path.of(System.getProperty("toolbelt.baselinePath", "tools/toolbelt/architecture-baseline.json"));
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final ArchRule CONTROLLER_REPOSITORY = noClasses().that()
            .areAnnotatedWith(RestController.class).or().areAnnotatedWith(Controller.class)
            .should().dependOnClassesThat().resideInAPackage("..repository..");
    private static final ArchRule SERVICE_CONTROLLER = noClasses().that().areAnnotatedWith(Service.class)
            .should().dependOnClassesThat().resideInAnyPackage("..controller..", "..api..");
    private static final ArchRule MANUAL_BEAN = noClasses().that().areAnnotatedWith(Service.class)
            .should().callConstructorWhere(new DescribedPredicate<>("construct an injectable Service") {
                @Override public boolean test(JavaConstructorCall call) {
                    return call.getTargetOwner().isAnnotatedWith(Service.class);
                }
            });
    private static final Map<String, ArchRule> RULES = Map.of(
            "controller-repository", CONTROLLER_REPOSITORY,
            "service-controller", SERVICE_CONTROLLER, "manual-service-bean", MANUAL_BEAN);

    private static List<String> violations(ArchRule rule, JavaClasses classes) {
        return rule.allowEmptyShould(true).evaluate(classes).getFailureReport().getDetails().stream()
                .map(s -> s.replaceAll("\\.java:\\d+", ".java:LINE"))
                .distinct().sorted().toList();
    }

    @Test void existingViolationsAreFrozenAndOnlyNewViolationsFail() throws Exception {
        var roots = java.util.Arrays.stream(System.getProperty("toolbelt.mainClasses").split(java.io.File.pathSeparator))
                .map(Path::of).toList();
        JavaClasses classes = new ClassFileImporter().importPaths(roots);
        assertFalse(classes.stream().anyMatch(c -> c.getName().startsWith("com.example.lms.toolbelt.")),
                "Architecture baseline must import only the active main sourceSet");
        assertTrue(BASELINE.toAbsolutePath().normalize().startsWith(Path.of("tools/toolbelt").toAbsolutePath().normalize()),
                "Baseline writes must remain inside tools/toolbelt");
        Map<String, List<String>> current = new TreeMap<>();
        RULES.forEach((id, rule) -> current.put(id, violations(rule, classes)));
        if (Boolean.getBoolean("toolbelt.freezeBootstrap")) {
            assertFalse(Files.exists(BASELINE), "Bootstrap cannot silently refreeze an existing baseline");
            JSON.writerWithDefaultPrettyPrinter().writeValue(BASELINE.toFile(), current);
        }
        assertTrue(Files.isRegularFile(BASELINE), "Missing baseline: review and bootstrap explicitly once");
        Map<String, List<String>> stored = JSON.readValue(BASELINE.toFile(), new TypeReference<>() {});
        assertEquals(RULES.keySet(), stored.keySet(), "Baseline rule inventory must match");
        for (var entry : current.entrySet()) {
            var added = new TreeSet<>(entry.getValue());
            added.removeAll(stored.get(entry.getKey()));
            assertTrue(added.isEmpty(), () -> "New violations of " + entry.getKey() + ": " + added);
        }
    }

    @Test void newDuplicateServiceFixtureIsRejected() {
        JavaClasses fixture = new ClassFileImporter().importClasses(ExistingService.class, DuplicateService.class);
        var problems = violations(MANUAL_BEAN, fixture);
        assertFalse(problems.isEmpty(), "A duplicate service bypassing the existing bean must fail");
        assertTrue(problems.stream().anyMatch(p -> p.contains("ExistingService")));
    }

    @Test void injectedServiceFixtureIsAccepted() {
        JavaClasses fixture = new ClassFileImporter().importClasses(ExistingService.class, InjectedService.class);
        assertTrue(violations(MANUAL_BEAN, fixture).isEmpty());
    }

    @Service static class ExistingService { }
    @Service static class DuplicateService {
        final ExistingService bypass = new ExistingService();
    }
    @Service static class InjectedService {
        final ExistingService service;
        InjectedService(ExistingService service) { this.service = service; }
    }
}
