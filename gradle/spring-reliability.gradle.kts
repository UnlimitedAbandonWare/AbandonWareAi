import groovy.json.JsonOutput
import org.gradle.api.artifacts.component.ModuleComponentIdentifier
import org.gradle.api.artifacts.dsl.LockMode
import org.gradle.api.artifacts.result.ResolvedDependencyResult
import org.gradle.api.artifacts.result.UnresolvedDependencyResult

dependencyLocking {
    lockMode.set(LockMode.STRICT)
}

val lockPath = dependencyLocking.lockFile
val writingLocks = gradle.startParameter.isWriteDependencyLocks
val graphReport = layout.buildDirectory.file("reports/dependencies/spring-graph.json")

fun lockedModulesByConfiguration(file: File): Map<String, Set<String>> {
    val locked = mutableMapOf<String, MutableSet<String>>()
    val coordinates = mutableSetOf<String>()
    file.readLines().filter { it.isNotBlank() && !it.startsWith("#") }.forEach { line ->
        val coordinate = line.substringBefore("=")
        val names = line.substringAfter("=", "").split(",")
        if (line.count { it == '=' } != 1 ||
            (coordinate != "empty" && coordinate.split(":").let { it.size != 3 || it.any(String::isBlank) }) ||
            !coordinates.add(coordinate) || names.size != names.toSet().size ||
            (names.any(String::isBlank) && !(coordinate == "empty" && names == listOf("")))
        ) {
            throw GradleException("Invalid dependency lock entry in ${file.name}")
        }
        names.filter(String::isNotEmpty).forEach { name ->
            val modules = locked.getOrPut(name) { mutableSetOf() }
            if (coordinate != "empty") modules.add(coordinate)
        }
    }
    return locked
}

val checkSpringDependencyLocks by tasks.registering {
    group = "verification"
    description = "Verify strict dependency locks and report selected module versions and edges."
    outputs.file(graphReport)
    // The graph and Gradle's lock state must be freshly resolved on each invocation.
    outputs.upToDateWhen { false }
    doLast {
        val report = graphReport.get().asFile
        report.delete()
        val expected = if (writingLocks) null else {
            val file = lockPath.get().asFile
            if (!file.isFile) throw GradleException("Missing dependency lock for ${project.path}: ${file.name}")
            lockedModulesByConfiguration(file)
        }
        val graphs = sortedMapOf<String, Map<String, Any>>()
        val problems = mutableListOf<String>()
        configurations.filter { it.isCanBeResolved }.sortedBy { it.name }.forEach { config ->
            val resolution = config.incoming.resolutionResult
            val modules = resolution.allComponents.map { it.id }.filterIsInstance<ModuleComponentIdentifier>()
            val selected = modules.map { "${it.group}:${it.module}:${it.version}" }.toSortedSet()
            val unresolved = resolution.allDependencies.filterIsInstance<UnresolvedDependencyResult>()
                .map { it.attempted.displayName }.toSortedSet()
            val edges = resolution.allDependencies.filterIsInstance<ResolvedDependencyResult>()
                .map { edge ->
                    listOf(edge.from.id.displayName, edge.requested.displayName, edge.selected.id.displayName,
                        edge.isConstraint.toString())
                }.sortedBy { it.joinToString("\t") }
            graphs[config.name] = mapOf("modules" to selected, "unresolved" to unresolved, "edges" to edges)
            if (unresolved.isNotEmpty()) problems.add("${config.name}: ${unresolved.size} unresolved nodes")
            if (expected != null && selected != expected[config.name]) {
                problems.add("${config.name}: missing or drifted lock state")
            }
            modules.forEach { id ->
                val invalidBoot = id.group == "org.springframework.boot" && id.version != "3.3.4"
                val invalidLangchain = id.group == "dev.langchain4j" && id.version != "1.0.1" &&
                    !(id.module.startsWith("langchain4j-embeddings") && id.version.startsWith("1.0.1-"))
                if (invalidBoot || invalidLangchain) {
                    problems.add("${config.name}: unexpected version ${id.displayName}")
                }
            }
        }
        val staleConfigurations = expected?.keys.orEmpty() - graphs.keys
        if (staleConfigurations.isNotEmpty()) {
            problems.add("stale lock configurations: ${staleConfigurations.sorted().joinToString()}")
        }
        report.parentFile.mkdirs()
        report.writeText(JsonOutput.prettyPrint(JsonOutput.toJson(graphs)) + "\n", Charsets.UTF_8)
        if (problems.isNotEmpty()) throw GradleException("Dependency graph check failed for ${project.path}:\n" +
            problems.distinct().joinToString("\n"))
    }
}

pluginManager.withPlugin("java") {
    tasks.named("check") { dependsOn(checkSpringDependencyLocks) }
}
