package com.example.lms.toolbelt;

import com.example.lms.api.ChatApiController;
import com.example.lms.controller.TranslationController;
import com.tngtech.archunit.core.domain.JavaClasses;
import com.tngtech.archunit.core.importer.ClassFileImporter;
import com.tngtech.archunit.lang.ArchRule;
import org.junit.jupiter.api.Test;
import org.springframework.stereotype.Component;
import org.springframework.stereotype.Service;

import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;

import static com.tngtech.archunit.lang.syntax.ArchRuleDefinition.noClasses;
import static org.junit.jupiter.api.Assertions.*;

/** One direct-dependency boundary; no frozen baseline or Spring context. */
class RagComponentApiBoundaryTest {
    private static final List<String> ORCHESTRATOR_PACKAGES = List.of(
            "com.example.lms.service.rag.orchestrator",
            "com.example.lms.service.rag.langgraph");
    private static final String LEGACY = ORCHESTRATOR_PACKAGES.get(0) + ".UnifiedRagOrchestrator";
    private static final String FACADE = ORCHESTRATOR_PACKAGES.get(1) + ".RagOrchestratorFacade";

    // The same rule is evaluated against synthetic fixtures and active main bytecode.
    // Production scope is limited by importActiveOrchestrators(), not an ignore list.
    private static final ArchRule COMPONENT_API_BOUNDARY = noClasses().that()
            .areAnnotatedWith(Component.class)
            .should().dependOnClassesThat().resideInAnyPackage("..api..", "..controller..")
            .because("RAG Component orchestrators must not depend on the HTTP API layer")
            .allowEmptyShould(false);

    @Test
    void componentApiDependencyMissedByServiceRuleIsRejected() {
        JavaClasses fixture = new ClassFileImporter().importClasses(ApiDependentComponent.class);
        ArchRule oldServiceSelection = noClasses().that().areAnnotatedWith(Service.class)
                .should().dependOnClassesThat().resideInAnyPackage("..api..", "..controller..")
                .allowEmptyShould(true);
        assertFalse(fixture.get(ApiDependentComponent.class).isAnnotatedWith(Service.class));
        assertFalse(oldServiceSelection.evaluate(fixture).hasViolation(),
                "This counterexample must demonstrate the existing Service-only blind spot");

        AssertionError rejected = assertThrows(AssertionError.class,
                () -> COMPONENT_API_BOUNDARY.check(fixture));
        assertTrue(rejected.getMessage().contains(ApiDependentComponent.class.getName()));
        assertTrue(rejected.getMessage().contains(ChatApiController.class.getName()));
    }

    @Test
    void componentControllerDependencyIsRejected() {
        JavaClasses fixture = new ClassFileImporter().importClasses(ControllerDependentComponent.class);
        AssertionError rejected = assertThrows(AssertionError.class,
                () -> COMPONENT_API_BOUNDARY.check(fixture));
        assertTrue(rejected.getMessage().contains(ControllerDependentComponent.class.getName()));
        assertTrue(rejected.getMessage().contains(TranslationController.class.getName()));
    }

    @Test
    void injectedServiceDependencyIsAccepted() {
        JavaClasses fixture = new ClassFileImporter().importClasses(
                ServiceInjectedComponent.class, ExistingService.class);
        assertDoesNotThrow(() -> COMPONENT_API_BOUNDARY.check(fixture));
    }

    @Test
    void emptyComponentSelectionIsRejected() {
        JavaClasses fixture = new ClassFileImporter().importClasses(ExistingService.class);
        AssertionError rejected = assertThrows(AssertionError.class,
                () -> COMPONENT_API_BOUNDARY.check(fixture));
        assertTrue(rejected.getMessage().contains("failed to check any classes"),
                "Missing Component coverage must fail, rather than silently pass");
    }

    @Test
    void activeRagComponentsDoNotDependOnApiOrControllerPackages() {
        JavaClasses classes = importActiveOrchestrators();
        Set<String> componentNames = classes.stream()
                .filter(c -> c.isAnnotatedWith(Component.class))
                .map(c -> c.getName()).collect(Collectors.toSet());
        assertTrue(componentNames.containsAll(Set.of(LEGACY, FACADE)),
                "Both active Component orchestrators must be selected: " + componentNames);
        assertFalse(componentNames.isEmpty(), "Production Component scope must not be empty");
        assertFalse(classes.get(LEGACY).isAnnotatedWith(Service.class));
        assertFalse(classes.get(FACADE).isAnnotatedWith(Service.class));
        System.out.printf("RAG_COMPONENT_SCOPE importedClasses=%d components=%d names=%s%n",
                classes.size(), componentNames.size(), componentNames.stream().sorted().toList());
        COMPONENT_API_BOUNDARY.check(classes);
    }

    private static JavaClasses importActiveOrchestrators() {
        String mainClasses = System.getProperty("toolbelt.mainClasses");
        assertNotNull(mainClasses, "toolbelt.mainClasses must identify active main sourceSet bytecode");
        assertFalse(mainClasses.isBlank(), "Active main class roots are required");
        List<Path> roots = Arrays.stream(mainClasses.split(java.util.regex.Pattern.quote(File.pathSeparator)))
                .map(Path::of).toList();
        List<Path> packageRoots = ORCHESTRATOR_PACKAGES.stream()
                .flatMap(pkg -> roots.stream().map(root -> root.resolve(pkg.replace('.', '/'))))
                .filter(Files::isDirectory).toList();
        for (String pkg : ORCHESTRATOR_PACKAGES) {
            assertTrue(roots.stream().anyMatch(root -> Files.isDirectory(root.resolve(pkg.replace('.', '/')))),
                    "Missing active orchestrator package: " + pkg);
        }
        JavaClasses classes = new ClassFileImporter().importPaths(packageRoots);
        assertFalse(classes.isEmpty(), "Active orchestrator import must not be empty");
        assertTrue(classes.stream().allMatch(c -> ORCHESTRATOR_PACKAGES.stream().anyMatch(
                        pkg -> c.getPackageName().equals(pkg) || c.getPackageName().startsWith(pkg + "."))),
                "Only the two declared RAG orchestration packages may be imported");
        return classes;
    }

    @Component
    private class ApiDependentComponent {
        private final ChatApiController controller;
        ApiDependentComponent(ChatApiController controller) { this.controller = controller; }
    }

    @Component
    private class ControllerDependentComponent {
        private final TranslationController controller;
        ControllerDependentComponent(TranslationController controller) { this.controller = controller; }
    }

    @Service
    private class ExistingService { }

    @Component
    private class ServiceInjectedComponent {
        private final ExistingService service;
        ServiceInjectedComponent(ExistingService service) { this.service = service; }
    }
}

