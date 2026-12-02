import groovy.json.JsonOutput
import java.io.File
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.nio.file.Files
import java.security.MessageDigest
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.concurrent.TimeUnit

plugins {
    java
    jacoco
    id("org.springframework.boot") version "3.3.4"
}

// NOTE:
// - 레포지토리는 settings.gradle.kts 의 dependencyResolutionManagement 에서만 관리합니다.
//   (RepositoriesMode.FAIL_ON_PROJECT_REPOS)
// - 오프라인 빌드를 위해 mirror/local repo 를 settings 에서 주입할 수 있도록 되어 있습니다.

fun String.toAwxBuildHostId(): String =
    replace(Regex("[^A-Za-z0-9._-]+"), "-")
        .trim('.', '-', '_')
        .ifBlank { "host" }

val awxSplitBuildOutputs = providers.gradleProperty("awx.splitBuildOutputs")
    .orElse(providers.environmentVariable("AWX_SPLIT_BUILD_OUTPUTS"))
    .map { it.equals("1") || it.equals("true", ignoreCase = true) || it.equals("yes", ignoreCase = true) || it.equals("on", ignoreCase = true) }
    .getOrElse(false)

val awxBuildHostId = providers.gradleProperty("awx.buildHostId")
    .orElse(providers.environmentVariable("AWX_BUILD_HOST_ID"))
    .orElse("local")
    .get()
    .toAwxBuildHostId()

val awxBuildRootDir = providers.gradleProperty("awx.buildRootDir")
    .orElse(providers.environmentVariable("AWX_BUILD_ROOT_DIR"))
    .map { it.trim() }
    .orNull

fun awxProjectBuildDir(project: org.gradle.api.Project): org.gradle.api.provider.Provider<org.gradle.api.file.Directory> =
    project.layout.dir(
        project.providers.provider {
            if (awxBuildRootDir.isNullOrBlank()) {
                project.layout.projectDirectory.dir("build/$awxBuildHostId").asFile
            } else {
                project.file(awxBuildRootDir)
                    .resolve(awxBuildHostId)
                    .resolve(project.path.trim(':').replace(':', '-').ifBlank { "root" })
            }
        }
    )

if (awxSplitBuildOutputs) {
    layout.buildDirectory.set(awxProjectBuildDir(project))
}

// 상시 기동 서버의 파일 잠금으로 build/ 아래 누적되는 stale 격리 산출물 정리 (락은 건너뛰고 계속)
val awxStaleBuildMinutes = providers.gradleProperty("awx.staleBuildMinutes")
    .orElse(providers.environmentVariable("AWX_STALE_BUILD_MINUTES"))
    .map { it.trim().toLongOrNull() ?: 120L }
    .getOrElse(120L)

val awxStaleBuildPrefixes = listOf("devin-", "dispatch-", "restart-verify-", "attached-", "smoke-")

fun awxNewestMtime(root: File): Long {
    var newest = root.lastModified()
    try {
        root.walkTopDown().forEach { f ->
            val m = f.lastModified()
            if (m > newest) newest = m
        }
    } catch (_: Exception) {
    }
    return newest
}

val cleanStaleBuildOutputs = tasks.register("cleanStaleBuildOutputs") {
    description = "Prunes stale awx split-build output dirs under build/ older than awx.staleBuildMinutes (default 120); locked/live dirs are retained."
    group = "build"
    doLast {
        val cutoff = System.currentTimeMillis() - awxStaleBuildMinutes * 60_000L
        val selfBuildDir = layout.buildDirectory.get().asFile.canonicalFile
        val parents = linkedSetOf<File>()
        parents.add(file("build").canonicalFile)
        rootProject.subprojects.forEach { p -> parents.add(File(p.projectDir, "build").canonicalFile) }
        if (!awxBuildRootDir.isNullOrBlank()) parents.add(file(awxBuildRootDir).canonicalFile)
        var deleted = 0; var locked = 0; var fresh = 0; var nonMatching = 0; var freedBytes = 0L
        for (parent in parents) {
            val children = parent.listFiles() ?: continue
            for (child in children) {
                if (child == null || !child.isDirectory ||
                    Files.isSymbolicLink(child.toPath())) { continue }
                if (!awxStaleBuildPrefixes.any { child.name.startsWith(it) }) { nonMatching++; continue }
                if (child.canonicalFile == selfBuildDir) { nonMatching++; continue }
                if (awxNewestMtime(child) > cutoff) { fresh++; continue }
                val sizeBefore = child.walkTopDown().filter { it.isFile }.sumOf { it.length() }
                try {
                    project.delete(child)
                    deleted++; freedBytes += sizeBefore
                } catch (e: Exception) {
                    locked++
                    logger.lifecycle("[AWX][stale-build] locked-retained: ${child.absolutePath} (${e.javaClass.simpleName})")
                }
            }
        }
        logger.lifecycle("[AWX][stale-build] threshold=${awxStaleBuildMinutes}m deleted=$deleted freed=${freedBytes}B locked-retained=$locked fresh-skipped=$fresh non-matching=$nonMatching")
    }
}
tasks.named("clean") { dependsOn(cleanStaleBuildOutputs) }

java {
    sourceCompatibility = JavaVersion.VERSION_17
}

// The optimized dev JVM's 48 MiB cache exhausted adapters during /chat RAG.
tasks.withType<org.springframework.boot.gradle.tasks.run.BootRun>().configureEach {
    jvmArgs("-XX:ReservedCodeCacheSize=128m")
}

// Preserve method parameter names in bytecode for stable reflection/AOP arg binding.
tasks.withType<JavaCompile> {
    options.compilerArgs.add("-parameters")
}


// Lock root and app dependency graphs and enforce the selected versions during check.
allprojects {
    dependencyLocking {
        lockAllConfigurations()
    }
}

configure(listOf(rootProject, project(":app"))) {
    apply(from = rootProject.file("gradle/spring-reliability.gradle.kts"))
}
tasks.named("check") { dependsOn(":app:checkSpringDependencyLocks") }

subprojects {
    if (awxSplitBuildOutputs) {
        layout.buildDirectory.set(awxProjectBuildDir(project))
    }

    tasks.withType<JavaCompile> {
        options.encoding = "UTF-8"
        options.compilerArgs.addAll(
            listOf(
                "-parameters",
                "-Xlint:deprecation",
                "-Xlint:unchecked"
            )
        )
    }
}

dependencies {
    implementation(project(":app"))
    implementation(platform("org.springframework.boot:spring-boot-dependencies:3.3.4"))

    implementation("org.springframework.boot:spring-boot-starter")
    implementation("org.springframework.boot:spring-boot-starter-web")
    implementation("org.springframework.boot:spring-boot-starter-webflux")
    implementation("org.springframework.boot:spring-boot-starter-aop")
    implementation("org.springframework.boot:spring-boot-starter-data-jpa")
    implementation("org.springframework.boot:spring-boot-starter-actuator")
    implementation("org.springframework.boot:spring-boot-starter-validation")
    implementation("org.springframework.boot:spring-boot-starter-security")

    // Caching (required by CacheConfig and decision caches)
    implementation("org.springframework.boot:spring-boot-starter-cache")
    implementation("com.github.ben-manes.caffeine:caffeine")

    implementation("commons-codec:commons-codec")
    implementation("com.google.guava:guava:33.2.1-jre")
    implementation("io.github.resilience4j:resilience4j-spring-boot3:2.2.0")
    implementation("org.apache.lucene:lucene-core:9.10.0")
    implementation("org.apache.lucene:lucene-queryparser:9.10.0")
    implementation("org.apache.lucene:lucene-analysis-common:9.10.0")
    implementation("org.apache.lucene:lucene-analysis-nori:9.10.0")
    implementation("org.neo4j.driver:neo4j-java-driver:5.23.0")
    implementation("io.opentelemetry:opentelemetry-api:1.43.0")
    implementation("org.jsoup:jsoup:1.17.2")
    implementation("redis.clients:jedis")
    implementation("org.apache.pdfbox:pdfbox:3.0.3")
    implementation("commons-io:commons-io:2.16.1")
    implementation("io.github.resilience4j:resilience4j-reactor:2.2.0")
    implementation("com.bucket4j:bucket4j_jdk17-core:8.14.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.retrofit2:retrofit:2.11.0")
    implementation("com.squareup.retrofit2:converter-jackson:2.11.0")
    implementation("com.squareup.retrofit2:adapter-rxjava2:2.11.0")
    compileOnly("javax.annotation:javax.annotation-api:1.3.2")
    compileOnly("com.github.spotbugs:spotbugs-annotations:4.8.3")
    compileOnly("org.projectlombok:lombok:1.18.32")
    annotationProcessor("org.projectlombok:lombok:1.18.32")
    implementation("com.fasterxml.jackson.core:jackson-databind")
    implementation("com.fasterxml.jackson.dataformat:jackson-dataformat-yaml:2.17.2")
    implementation("com.fasterxml.jackson.dataformat:jackson-dataformat-xml")

    // LangChain4j (Version purity gate: keep a single non-beta line; the
    // langchain4j-embeddings-* in-process model jars ship as <core>-betaN,
    // so the gate also accepts the 1.0.1-* line for that family only)
    implementation("dev.langchain4j:langchain4j:1.0.1")
    implementation("dev.langchain4j:langchain4j-open-ai:1.0.1")
    implementation("dev.langchain4j:langchain4j-embeddings-all-minilm-l6-v2-q:1.0.1-beta6")
    implementation("org.bsc.langgraph4j:langgraph4j-core:1.8.16")
    implementation("org.bsc.langgraph4j:langgraph4j-postgres-saver:1.8.16")

    runtimeOnly("com.mysql:mysql-connector-j")
    // Verification profile (learning) uses in-memory H2 so verify_learning.sh works
    // without requiring external MariaDB/MySQL.
    runtimeOnly("com.h2database:h2")

    testImplementation("org.springframework.boot:spring-boot-starter-test")
    testImplementation("com.tngtech.archunit:archunit:1.4.1")
    testCompileOnly("com.github.spotbugs:spotbugs-annotations:4.8.3")
    testCompileOnly("org.projectlombok:lombok:1.18.32")
    testAnnotationProcessor("org.projectlombok:lombok:1.18.32")
}

// Developer toolbelt reuses existing loopback provider contracts, without
// compiling or running unrelated test suites. No runtime dependencies added.
jacoco { toolVersion = "0.8.13" }
tasks.withType<Test>().configureEach {
    val instrumentThisTask = name == "toolbeltTest" && providers.gradleProperty("toolbelt.instrument").orElse("true").get() == "true"
    extensions.configure<org.gradle.testing.jacoco.plugins.JacocoTaskExtension> {
        isEnabled = instrumentThisTask
    }
}
val toolbeltSources = sourceSets.create("toolbeltTest") {
    java.srcDir("src/test/java")
    java.include("com/example/lms/toolbelt/**", "com/example/lms/test/SecretFixtures.java",
        "com/example/lms/service/web/SearchProviderHttpContractTest.java",
        "ai/abandonware/nova/orch/llm/OpenAiResponsesChatModelTest.java",
        "com/example/lms/learning/gemini/GeminiGatewayContractTest.java",
        "com/example/lms/service/rag/BiEncoderRerankerApiFirstTest.java",
        "com/example/lms/assist/FocusMemoryApiFallbackTest.java",
        "com/example/lms/assist/NovaFocusHistoryTest.java",
        "com/example/lms/assist/FocusMemoryContractTest.java",
        "com/example/lms/util/TokenClipperTest.java")
    compileClasspath += sourceSets["main"].output + configurations["testCompileClasspath"]
    runtimeClasspath += output + compileClasspath + configurations["testRuntimeClasspath"]
}
configurations.named(toolbeltSources.implementationConfigurationName) {
    extendsFrom(configurations["testImplementation"])
}
configurations.named(toolbeltSources.runtimeOnlyConfigurationName) {
    extendsFrom(configurations["testRuntimeOnly"])
}
val toolbeltTest = tasks.register<Test>("toolbeltTest") {
    description = "Offline architecture and existing provider HTTP contracts only"
    testClassesDirs = toolbeltSources.output.classesDirs
    classpath = toolbeltSources.runtimeClasspath
    useJUnitPlatform()
    maxParallelForks = 1
    maxHeapSize = "1536m"
    workingDir = projectDir
    systemProperty("toolbelt.freezeBootstrap", providers.gradleProperty("toolbelt.freezeBootstrap").orElse("false").get())
    systemProperty("toolbelt.baselinePath", providers.gradleProperty("toolbelt.baselinePath").orElse("tools/toolbelt/architecture-baseline.json").get())
    systemProperty("toolbelt.mainClasses", sourceSets["main"].output.classesDirs.asPath)
    shouldRunAfter(tasks.named("compileJava"))
}
tasks.register<JacocoReport>("toolbeltCoverage") {
    dependsOn(toolbeltTest)
    executionData(layout.buildDirectory.file("jacoco/toolbeltTest.exec"))
    sourceSets(sourceSets["main"])
    reports { xml.required.set(true); html.required.set(false); csv.required.set(false) }
}

// --- Version purity gate (required) ---
tasks.register("checkLangchain4jVersionPurity") {
    doLast {
        val bad = configurations.flatMap { it.dependencies }
            .filter { (it.group ?: "") == "dev.langchain4j" }
            .filter { (it.version ?: "") != "1.0.1" }
            .filterNot { (it.name ?: "").startsWith("langchain4j-embeddings") && (it.version ?: "").startsWith("1.0.1-") }
            .map { "${'$'}{it.group}:${'$'}{it.name}:${'$'}{it.version}" }
        if (bad.isNotEmpty()) {
            throw GradleException("LangChain4j version purity violated: " + bad.joinToString(", "))
        }
    }
}
tasks.named("check") { dependsOn("checkLangchain4jVersionPurity") }

val sourceSetHygieneManifest = layout.buildDirectory.file("reports/source-set-hygiene-retained.json")
val checkSourceSetHygiene = tasks.register("checkSourceSetHygiene") {
    dependsOn(":app:compileJava")
    outputs.file(sourceSetHygieneManifest)
    outputs.upToDateWhen { false }
    doLast {
        val required = listOf("main/java", "main/resources", "app/src/main/java_clean", "app/src/main/resources")
        val missing = required.filterNot { file(it).isDirectory }
        if (missing.isNotEmpty()) {
            throw GradleException("Active sourceSet roots missing: " + missing.joinToString(", "))
        }
        val retainedSources = linkedMapOf<String, List<String>>()
        val owners = listOf(
            Triple("root", project, "main"),
            // :app is an empty module; java_clean/resources stay as retained
            // (empty) directories but no source set may point at them.
            Triple("app", project("app"), "src/main"),
        )
        for ((ownerName, owner, prefix) in owners) {
            val main = owner.extensions.getByType<org.gradle.api.tasks.SourceSetContainer>().getByName("main")
            fun verifyOwner(kind: String, roots: Set<java.io.File>, expected: Set<java.io.File>) {
                val absentJavaPluginDefault = if (ownerName == "root") owner.file("src/main/$kind") else null
                val configured = roots.filterNot { it == absentJavaPluginDefault && !it.exists() }
                    .map { it.canonicalFile }.toSet()
                if (configured != expected.map { it.canonicalFile }.toSet()) {
                    throw GradleException("Active sourceSet owner mismatch: owner=$ownerName type=$kind")
                }
            }
            verifyOwner("java", main.java.srcDirs,
                if (ownerName == "app") emptySet() else setOf(owner.file("$prefix/java")))
            verifyOwner("resources", main.resources.srcDirs,
                if (ownerName == "app") emptySet() else setOf(owner.file("$prefix/resources")))
            // Use the compiler's retained input after existing SourceSet/JavaCompile exclusions.
            retainedSources[ownerName] = owner.tasks.named<JavaCompile>("compileJava").get().source.files
                .map { relativePath(it).replace('\\', '/') }.sorted()
        }
        val manifest = sourceSetHygieneManifest.get().asFile
        manifest.parentFile.mkdirs()
        manifest.writeText(groovy.json.JsonOutput.toJson(retainedSources), Charsets.UTF_8)
        project.exec {
            commandLine("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                layout.projectDirectory.file("tools/context_purity_score.ps1").asFile.absolutePath,
                "-Workspace", layout.projectDirectory.asFile.absolutePath,
                "-ActiveSourceManifest", manifest.absolutePath)
        }.assertNormalExitValue()
        val inactiveAppJava = file("app/src/main/java")
        if (inactiveAppJava.isDirectory) {
            logger.lifecycle("[AWX][sourceset] inactive-present: app/src/main/java")
        }
    }
}
tasks.named("check") { dependsOn("checkSourceSetHygiene") }

val contextPurityDecisionsOutput = layout.projectDirectory.file("__reports__/context-purity-decisions.tsv")
tasks.register<Exec>("contextPurityReport") {
    description = "Generates bounded context-purity KEEP/DELETE/QUARANTINE/EVIDENCE_NEEDED decisions."
    group = "verification"
    doNotTrackState("Support roots can contain access-restricted evidence; the bounded report is regenerated each run.")
    dependsOn("checkSourceSetHygiene")
    inputs.file(layout.projectDirectory.file("tools/context_purity_score.ps1"))
    outputs.file(contextPurityDecisionsOutput)
    commandLine(
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        layout.projectDirectory.file("tools/context_purity_score.ps1").asFile.absolutePath,
        "-Workspace",
        layout.projectDirectory.asFile.absolutePath,
        "-OutputPath",
        contextPurityDecisionsOutput.asFile.absolutePath,
    )
}

tasks.named<Test>("test") {
    useJUnitPlatform()
}

val structuralAuditGitDir = layout.buildDirectory.dir("generated/structural-audit/git")
val structuralAuditGitHead = structuralAuditGitDir.map { it.file("head.txt") }
val structuralAuditGitBranch = structuralAuditGitDir.map { it.file("branch.txt") }
val structuralAuditGitPaths = structuralAuditGitDir.map { it.file("paths.z") }
val structuralAuditGitStatus = structuralAuditGitDir.map { it.file("status.z") }
val structuralAuditGitStage = structuralAuditGitDir.map { it.file("stage.z") }
val structuralAuditGitTags = structuralAuditGitDir.map { it.file("tags.z") }
val structuralAuditGitSkipWorktree =
    structuralAuditGitDir.map { it.file("git-skip-worktree-fallback.json") }

fun captureGitBytes(vararg arguments: String): ByteArray =
    providers.exec {
        workingDir(layout.projectDirectory)
        commandLine("git", *arguments)
    }.standardOutput.asBytes.get()

fun decodeGitNulTokens(raw: ByteArray): List<String> {
    if (raw.isEmpty()) {
        return emptyList()
    }
    if (raw.last() != 0.toByte()) {
        throw GradleException("structural-audit-git-fallback-capture-failed")
    }
    val decoder = Charsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT)
    val decoded = try {
        decoder.decode(ByteBuffer.wrap(raw)).toString()
    } catch (_: CharacterCodingException) {
        throw GradleException("structural-audit-git-fallback-capture-failed")
    }
    val tokens = decoded.split('\u0000')
    if (tokens.lastOrNull() != "" || tokens.dropLast(1).any { it.isEmpty() }) {
        throw GradleException("structural-audit-git-fallback-capture-failed")
    }
    return tokens.dropLast(1)
}

fun normalizeGitCapturePath(raw: String): String {
    val normalized = raw.replace('\\', '/')
    val parts = normalized.split('/')
    if (
        normalized.isBlank() ||
        normalized != raw ||
        normalized.startsWith('/') ||
        Regex("^[A-Za-z]:").containsMatchIn(normalized) ||
        "://" in normalized ||
        normalized.any { it.code < 32 } ||
        parts.any { it.isEmpty() || it == "." || it == ".." }
    ) {
        throw GradleException("structural-audit-git-fallback-capture-failed")
    }
    return normalized
}

fun parseStageObjectIds(raw: ByteArray): Map<String, String> {
    val byPath = linkedMapOf<String, String>()
    for (token in decodeGitNulTokens(raw)) {
        val tab = token.indexOf('\t')
        if (tab <= 0 || tab == token.lastIndex) {
            throw GradleException("structural-audit-git-fallback-capture-failed")
        }
        val fields = token.substring(0, tab).split(' ')
        val path = normalizeGitCapturePath(token.substring(tab + 1))
        if (fields.size != 3 || !fields[1].matches(Regex("[0-9a-fA-F]{40}|[0-9a-fA-F]{64}"))) {
            throw GradleException("structural-audit-git-fallback-capture-failed")
        }
        if (fields[2] == "0" && byPath.put(path, fields[1].lowercase(Locale.ROOT)) != null) {
            throw GradleException("structural-audit-git-fallback-capture-failed")
        }
    }
    return byPath
}

fun parseSkipWorktreePaths(raw: ByteArray): Set<String> {
    val paths = linkedSetOf<String>()
    for (token in decodeGitNulTokens(raw)) {
        if (token.length < 3 || token[1] != ' ') {
            throw GradleException("structural-audit-git-fallback-capture-failed")
        }
        val path = normalizeGitCapturePath(token.substring(2))
        if (token[0] == 'S' && !paths.add(path)) {
            throw GradleException("structural-audit-git-fallback-capture-failed")
        }
    }
    return paths
}

fun sha256Hex(payload: ByteArray): String =
    MessageDigest.getInstance("SHA-256")
        .digest(payload)
        .joinToString("") { byte -> "%02x".format(byte.toInt() and 0xff) }

val captureStructuralAuditGitState = tasks.register("captureStructuralAuditGitState") {
    description = "Captures raw Git identity, path, and porcelain-v2 bytes before audit evidence generation."
    group = "verification"
    outputs.files(
        structuralAuditGitHead,
        structuralAuditGitBranch,
        structuralAuditGitPaths,
        structuralAuditGitStatus,
        structuralAuditGitStage,
        structuralAuditGitTags,
        structuralAuditGitSkipWorktree,
    )
    outputs.upToDateWhen { false }
    doLast {
        structuralAuditGitDir.get().asFile.mkdirs()
        val headBytes = captureGitBytes("rev-parse", "HEAD")
        val branchBytes = captureGitBytes("branch", "--show-current")
        val pathBytes =
            captureGitBytes("ls-files", "--cached", "--others", "--exclude-standard", "-z")
        val statusBytes =
            captureGitBytes("status", "--porcelain=v2", "-z", "--untracked-files=all")
        val stageBytes = captureGitBytes("ls-files", "--stage", "-z")
        val tagBytes = captureGitBytes("ls-files", "-v", "-z")
        structuralAuditGitHead.get().asFile.writeBytes(headBytes)
        structuralAuditGitBranch.get().asFile.writeBytes(branchBytes)
        structuralAuditGitPaths.get().asFile.writeBytes(pathBytes)
        structuralAuditGitStatus.get().asFile.writeBytes(statusBytes)
        structuralAuditGitStage.get().asFile.writeBytes(stageBytes)
        structuralAuditGitTags.get().asFile.writeBytes(tagBytes)

        val stageByPath = parseStageObjectIds(stageBytes)
        val fallbackRows = parseSkipWorktreePaths(tagBytes)
            .sortedWith(compareBy<String> { it.lowercase(Locale.ROOT) }.thenBy { it })
            .mapNotNull { path ->
                val candidate = layout.projectDirectory.file(path).asFile
                if (candidate.isFile) {
                    null
                } else {
                    if (candidate.exists()) {
                        throw GradleException("structural-audit-git-fallback-capture-failed")
                    }
                    val objectId = stageByPath[path]
                        ?: throw GradleException("structural-audit-git-fallback-capture-failed")
                    val blob = captureGitBytes("cat-file", "blob", objectId)
                    linkedMapOf<String, Any>(
                        "path" to path,
                        "sizeBytes" to blob.size,
                        "contentSha256" to sha256Hex(blob),
                    )
                }
            }
        val fallbackPayload = linkedMapOf<String, Any>(
            "schemaVersion" to "awx.structural-audit-git-skip-worktree.v1",
            "rows" to fallbackRows,
        )
        structuralAuditGitSkipWorktree.get().asFile.writeBytes(
            (JsonOutput.toJson(fallbackPayload) + "\n").toByteArray(Charsets.UTF_8)
        )
    }
}

tasks.register<Exec>("harmonyPressureReport") {
    description = "Generates Dynamic RAG harmony pressure metrics."
    group = "verification"
    dependsOn(captureStructuralAuditGitState)
    inputs.dir(layout.projectDirectory.dir("main/java")).optional()
    inputs.dir(layout.projectDirectory.dir("app/src/main/java_clean")).optional()
    inputs.file(layout.projectDirectory.file("scripts/harmony_pressure_report.py"))
    inputs.file(layout.projectDirectory.file("scripts/harmony_catch_contract.py"))
    outputs.file(layout.projectDirectory.file("verification/dynamic-rag-harmony-pressure-metrics.json"))
    outputs.upToDateWhen { false }
    commandLine(
        "python",
        "scripts/harmony_pressure_report.py",
        "--root",
        ".",
        "--output",
        "verification/dynamic-rag-harmony-pressure-metrics.json",
    )
}

tasks.register<Exec>("testTreeContaminationReport") {
    description = "Generates active source/test tree contamination metrics."
    group = "verification"
    dependsOn(captureStructuralAuditGitState)
    inputs.dir(layout.projectDirectory.dir("main/java")).optional()
    inputs.dir(layout.projectDirectory.dir("app/src/main/java_clean")).optional()
    inputs.dir(layout.projectDirectory.dir("src/test/java")).optional()
    inputs.file(layout.projectDirectory.file("scripts/test_tree_contamination_report.py"))
    outputs.file(layout.projectDirectory.file("verification/test-tree-contamination-metrics.json"))
    outputs.upToDateWhen { false }
    commandLine(
        "python",
        "scripts/test_tree_contamination_report.py",
        "--root",
        ".",
        "--output",
        "verification/test-tree-contamination-metrics.json",
    )
}

val structuralAuditMetrics =
    layout.projectDirectory.file("verification/dynamic-rag-quant-audit-metrics.json")
val structuralAuditBaseline =
    layout.projectDirectory.file("verification/structural-design-baseline.json")
val structuralAuditLedger =
    layout.projectDirectory.file("verification/structural-design-debt-ledger.jsonl")
val structuralRepairWaveRegistry =
    layout.projectDirectory.file("verification/structural-repair-waves/registry.json")
val structuralRepairWaveOneJournal =
    layout.projectDirectory.file("verification/structural-repair-closure-journal.jsonl")
val structuralRepairWaveOneProofRoot =
    layout.projectDirectory.dir(
        ".superpowers/sdd/2026-08-31-structural-debt-verified-closure-wave"
    )
val structuralRepairWaveOneFixedInputs = files(
    layout.projectDirectory.file(
        ".superpowers/sdd/2026-08-31-structural-debt-verified-closure-wave/intake/intake-summary.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/2026-08-31-structural-debt-verified-closure-wave/intake/eligible-groups.jsonl"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/2026-08-31-structural-debt-verified-closure-wave/intake/target-preimages.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/2026-08-31-structural-debt-verified-closure-wave/repair-progress.jsonl"
    ),
)
val structuralRepairWaveOneProofInputs = fileTree(structuralRepairWaveOneProofRoot) {
    include("proofs/*/red-summary.json")
    include("proofs/*/green-summary.json")
    include("proofs/*/event-baseline.json")
    include("proofs/*/gate-evidence.json")
    include("proofs/*/red-hold-summary.json")
    include("proofs/*/restored-control-summary.json")
}
val structuralRepairWaveTwoJournal =
    layout.projectDirectory.file("verification/structural-repair-waves/wave-0002/journal.jsonl")
val structuralRepairWaveTwoProofRoot =
    layout.projectDirectory.dir(".superpowers/sdd/structural-repair-waves/wave-0002")
val structuralRepairWaveTwoFixedInputs = files(
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0002/intake/intake-summary.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0002/intake/eligible-groups.jsonl"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0002/intake/target-preimages.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0002/repair-progress.jsonl"
    ),
)
val structuralRepairWaveTwoProofInputs = fileTree(structuralRepairWaveTwoProofRoot) {
    include("proofs/*/red-summary.json")
    include("proofs/*/green-summary.json")
    include("proofs/*/event-baseline.json")
    include("proofs/*/gate-evidence.json")
    include("proofs/*/red-hold-summary.json")
    include("proofs/*/restored-control-summary.json")
}
val structuralRepairWaveThreeJournal =
    layout.projectDirectory.file("verification/structural-repair-waves/wave-0003/journal.jsonl")
val structuralRepairWaveThreeProofRoot =
    layout.projectDirectory.dir(".superpowers/sdd/structural-repair-waves/wave-0003")
val structuralRepairWaveThreeFixedInputs = files(
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0003/intake/intake-summary.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0003/intake/eligible-groups.jsonl"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0003/intake/target-preimages.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0003/intake/admission-decision.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0003/intake/duplicate-evidence.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0003/repair-progress.jsonl"
    ),
)
val structuralRepairWaveThreeProofInputs = fileTree(structuralRepairWaveThreeProofRoot) {
    include("proofs/*/red-summary.json")
    include("proofs/*/green-summary.json")
    include("proofs/*/event-baseline.json")
    include("proofs/*/gate-evidence.json")
    include("proofs/*/red-hold-summary.json")
    include("proofs/*/restored-control-summary.json")
    include("proofs/*/repair-target-admission.json")
    include("proofs/*/detector-red-summary.json")
    include("proofs/*/compile-baseline.json")
    include("proofs/*/owner-contract.json")
}
val structuralRepairWaveFourJournal =
    layout.projectDirectory.file("verification/structural-repair-waves/wave-0004/journal.jsonl")
val structuralRepairWaveFourFixedInputs = files(
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0004/intake/intake-summary.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0004/intake/eligible-groups.jsonl"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0004/intake/target-preimages.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0004/intake/admission-decision.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0004/intake/duplicate-evidence.json"
    ),
    layout.projectDirectory.file(
        ".superpowers/sdd/structural-repair-waves/wave-0004/repair-progress.jsonl"
    ),
)
tasks.register<Exec>("dynamicRagQuantAudit") {
    description = "Generates the linked structural baseline, debt ledger, and quantitative metrics."
    group = "verification"
    dependsOn(
        captureStructuralAuditGitState,
        checkSourceSetHygiene,
        "harmonyPressureReport",
        "testTreeContaminationReport",
    )
    inputs.dir(layout.projectDirectory.dir("main/java"))
    inputs.file(sourceSetHygieneManifest)
    inputs.file(layout.projectDirectory.file("scripts/dynamic_rag_quant_audit.py"))
    inputs.files(
        structuralAuditGitHead,
        structuralAuditGitBranch,
        structuralAuditGitPaths,
        structuralAuditGitStatus,
        structuralAuditGitSkipWorktree,
    )
    inputs.file(layout.projectDirectory.file("verification/dynamic-rag-harmony-pressure-metrics.json"))
    inputs.file(layout.projectDirectory.file("verification/test-tree-contamination-metrics.json"))
    inputs.file(structuralRepairWaveRegistry)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveOneJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveOneFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveOneProofInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveTwoJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveTwoFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveTwoProofInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveThreeJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveThreeFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveThreeProofInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveFourJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveFourFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    outputs.file(structuralAuditMetrics)
    outputs.file(structuralAuditBaseline)
    outputs.file(structuralAuditLedger)
    outputs.upToDateWhen { false }
    commandLine(
        "python",
        "scripts/dynamic_rag_quant_audit.py",
        "--root",
        ".",
        "--active-java-root",
        "main/java",
        "--active-java-root",
        "app/src/main/java_clean",
        "--retained-java-manifest",
        sourceSetHygieneManifest.get().asFile.absolutePath,
        "--git-head-input",
        structuralAuditGitHead.get().asFile.absolutePath,
        "--git-branch-input",
        structuralAuditGitBranch.get().asFile.absolutePath,
        "--git-paths-input",
        structuralAuditGitPaths.get().asFile.absolutePath,
        "--git-status-input",
        structuralAuditGitStatus.get().asFile.absolutePath,
        "--git-skip-worktree-input",
        structuralAuditGitSkipWorktree.get().asFile.absolutePath,
        "--harmony-input",
        "verification/dynamic-rag-harmony-pressure-metrics.json",
        "--test-tree-input",
        "verification/test-tree-contamination-metrics.json",
        "--closure-wave-registry",
        "verification/structural-repair-waves/registry.json",
        "--metrics-output",
        "verification/dynamic-rag-quant-audit-metrics.json",
        "--baseline-output",
        "verification/structural-design-baseline.json",
        "--ledger-output",
        "verification/structural-design-debt-ledger.jsonl",
        "--candidate-cap",
        "1100",
    )
}

val harmonyScoreOutput = layout.projectDirectory.file("verification/harmony-build-report.txt")
tasks.register<JavaExec>("harmonyScoreReport") {
    description = "Runs the Java harmony scanner for the active Desktop source root."
    group = "verification"
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("com.example.lms.tools.HarmonyBuildScanner")
    outputs.file(harmonyScoreOutput)
    args("--root", ".", "--output", harmonyScoreOutput.asFile.absolutePath)
}

val sourceScoreOutput = layout.projectDirectory.file("verification/source-score-report.txt")
tasks.register<JavaExec>("sourceScoreReport") {
    description = "Runs the Java source scoring report for the active Desktop source root."
    group = "verification"
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("com.example.lms.tools.ScoringRunner")
    outputs.file(sourceScoreOutput)
    args("--root", ".", "--output", sourceScoreOutput.asFile.absolutePath)
}

tasks.register<Exec>("sourceHealthScorecard") {
    description = "Generates the strict evidence-adjusted source health scorecard."
    group = "verification"
    dependsOn("dynamicRagQuantAudit")
    inputs.file(layout.projectDirectory.file("verification/dynamic-rag-quant-audit-metrics.json"))
    inputs.file(layout.projectDirectory.file("verification/structural-design-baseline.json"))
    inputs.file(layout.projectDirectory.file("verification/structural-design-debt-ledger.jsonl"))
    inputs.file(layout.projectDirectory.file("scripts/dynamic_rag_quant_audit.py"))
    inputs.file(structuralRepairWaveRegistry)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveOneJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveOneFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveOneProofInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveTwoJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveTwoFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveTwoProofInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveThreeJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveThreeFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveThreeProofInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(structuralRepairWaveFourJournal)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.files(structuralRepairWaveFourFixedInputs)
        .withPathSensitivity(org.gradle.api.tasks.PathSensitivity.RELATIVE)
    inputs.file(layout.projectDirectory.file("verification/dynamic-rag-harmony-pressure-metrics.json"))
    inputs.file(layout.projectDirectory.file("verification/test-tree-contamination-metrics.json"))
    if (layout.projectDirectory.file("verification/websoak-kpi-smoke/websoak-kpi-provider-disabled.json").asFile.isFile) {
        inputs.file(layout.projectDirectory.file("verification/websoak-kpi-smoke/websoak-kpi-provider-disabled.json")).optional()
    }
    if (layout.projectDirectory.file("data/db-gap-report/gap_matrix.json").asFile.isFile) {
        inputs.file(layout.projectDirectory.file("data/db-gap-report/gap_matrix.json")).optional()
    }
    if (layout.projectDirectory.dir("var/codex-smoke").asFile.isDirectory) {
        inputs.files(
            fileTree(layout.projectDirectory.dir("var/codex-smoke")) {
                include("**/*.json")
                include("**/*.ndjson")
                include("**/*.txt")
                include("**/*.log")
                exclude("chrome-cdp-*/**")
                exclude("**/Cache/**")
                exclude("**/Code Cache/**")
                exclude("**/GPUCache/**")
            }
        ).optional()
    }
    inputs.file(layout.projectDirectory.file("scripts/source_health_scorecard.py"))
    outputs.file(layout.projectDirectory.file("verification/source-health-scorecard.json"))
    outputs.file(layout.projectDirectory.file("verification/source-health-failure-pattern-events.ndjson"))
    outputs.file(layout.projectDirectory.file("verification/source-health-patchdrop-manifest-contract.json"))
    commandLine(
        "python",
        "scripts/source_health_scorecard.py",
        "--root",
        ".",
        "--output",
        "verification/source-health-scorecard.json",
    )
}

tasks.register<Exec>("agentCodeEvidenceGate") {
    description = "Reduces independently collected evidence to a review-only PASS/HOLD/REJECT verdict."
    group = "verification"
    inputs.file(layout.projectDirectory.file("scripts/agent_code_evidence_gate.py"))
    val gateInput = providers.gradleProperty("agentCodeGateInput")
    val gateContract = providers.gradleProperty("agentCodeGateContract")
    val gateContractHash = providers.gradleProperty("agentCodeGateContractSha256")
    if (gateInput.isPresent) inputs.file(gateInput.get()).optional()
    if (gateContract.isPresent) inputs.file(gateContract.get()).optional()
    outputs.upToDateWhen { false }
    commandLine("python", "scripts/agent_code_evidence_gate.py")
    if (gateInput.isPresent) args("--input", gateInput.get())
    if (gateContract.isPresent) args("--contract", gateContract.get())
    if (gateContractHash.isPresent) args("--contract-sha256", gateContractHash.get())
}

tasks.register<Exec>("sourceHealthValidationLoop") {
    description = "Emits the source-health autonomous validation loop ledger."
    group = "verification"
    dependsOn("sourceHealthScorecard")
    inputs.file(layout.projectDirectory.file("scripts/source_health_validation_loop.py"))
    inputs.file(layout.projectDirectory.file("verification/source-health-scorecard.json")).optional()
    inputs.file(layout.projectDirectory.file("verification/source-health-failure-pattern-events.ndjson")).optional()
    inputs.file(layout.projectDirectory.file("verification/source-health-patchdrop-manifest-contract.json")).optional()
    outputs.file(layout.projectDirectory.file("verification/source-health-validation-loop.json"))
    outputs.file(layout.projectDirectory.file("verification/source-health-validation-cycles.ndjson"))
    commandLine(
        "python",
        "scripts/source_health_validation_loop.py",
        "--root",
        ".",
        "--output",
        "verification/source-health-validation-loop.json",
        "--cycles-output",
        "verification/source-health-validation-cycles.ndjson",
        "--max-duration-hours",
        "9",
        "--max-cycles",
        "9",
        "--skip-gradle",
    )
}

configurations.all {
    resolutionStrategy.eachDependency {
        if (requested.group == "dev.langchain4j" && requested.version != "1.0.1"
                && !(requested.name.startsWith("langchain4j-embeddings") && (requested.version ?: "").startsWith("1.0.1-"))) {
            useVersion("1.0.1")
        }
    }
}

sourceSets {
    main {
        java {
            srcDirs("main/java")
        }
        resources {
            srcDirs("main/resources")
        }
    }

    test {
        java {
            srcDirs("src/test/java")
        }
        resources {
            // srcDirs() adds a tree; the java plugin already defaults to this
            // dir, so setSrcDirs prevents a duplicate copy stream entry.
            setSrcDirs(listOf("src/test/resources"))
        }
    }
}

// Load HTTP soak probes only for explicit local harness launches.
val soakProbe by sourceSets.creating {
    java.srcDir("src/test/java")
    java.include(
        "ai/abandonware/nova/orch/probe/WebSoakKpiProbeController.java",
        "ai/abandonware/nova/orch/probe/WebSoakKpiProbeService.java",
        "com/example/lms/api/internal/SoakApiController.java",
        "com/example/lms/config/WebSoakProbeConfiguration.java",
        "com/example/lms/probe/SoakProbeController.java"
    )
    compileClasspath = sourceSets["main"].output + configurations["compileClasspath"]
}

tasks.named<JavaCompile>(soakProbe.compileJavaTaskName) {
    options.annotationProcessorPath = configurations["annotationProcessor"]
}

if (providers.gradleProperty("includeSoakProbes").orNull == "true") {
    tasks.named<org.springframework.boot.gradle.tasks.run.BootRun>("bootRun") {
        dependsOn(soakProbe.classesTaskName)
        classpath(soakProbe.output)
    }
}

val chatUiTest by sourceSets.creating {
    java.srcDir("src/chatUiTest/java")
    resources.srcDir("src/chatUiTest/resources")
    compileClasspath += sourceSets["main"].output + configurations["testCompileClasspath"]
    runtimeClasspath += output + compileClasspath + configurations["testRuntimeClasspath"]
}

val gatewaySecurityTestSources = listOf(
    "com/example/lms/llm/LocalLlmGatewayHeadersTest.java",
    "com/example/lms/uaw/autolearn/OpenCodeFreeQuotaGuardTest.java",
    "ai/abandonware/nova/orch/aop/LlmRouterGatewaySecurityTest.java",
    "com/example/lms/config/AppSecurityConfigContractTest.java",
)
val crossSubsystemContractTestSources = listOf(
    "ai/abandonware/nova/orch/aop/AspectOrderingContractTest.java",
    "com/example/lms/orchestration/StrategyConflictResolverTest.java",
    "com/example/lms/orchestration/ExecutionPlanApplierTest.java",
    "com/example/lms/service/rag/burst/ExtremeZTriggerTest.java",
)
val gatewaySecurityTestClasses = gatewaySecurityTestSources.map { it.removeSuffix(".java").replace('/', '.') }
val crossSubsystemContractTestClasses = crossSubsystemContractTestSources.map { it.removeSuffix(".java").replace('/', '.') }
val isolatedCustomTestClasses = gatewaySecurityTestClasses + crossSubsystemContractTestClasses

val gatewaySecurityTest by sourceSets.creating {
    java {
        srcDir("src/test/java")
        include(*gatewaySecurityTestSources.toTypedArray())
    }
    resources.srcDir("src/test/resources")
    compileClasspath += sourceSets["main"].output + configurations["testCompileClasspath"]
    runtimeClasspath += output + compileClasspath + configurations["testRuntimeClasspath"]
}

val crossSubsystemContractTest by sourceSets.creating {
    java {
        srcDir("src/test/java")
        include(*crossSubsystemContractTestSources.toTypedArray())
    }
    resources.srcDir("src/test/resources")
    compileClasspath += sourceSets["main"].output + configurations["testCompileClasspath"]
    runtimeClasspath += output + compileClasspath + configurations["testRuntimeClasspath"]
}

configurations.named(chatUiTest.implementationConfigurationName) {
    extendsFrom(configurations["testImplementation"])
}
configurations.named(chatUiTest.runtimeOnlyConfigurationName) {
    extendsFrom(configurations["testRuntimeOnly"])
}
configurations.named(gatewaySecurityTest.implementationConfigurationName) {
    extendsFrom(configurations["testImplementation"])
}
configurations.named(gatewaySecurityTest.runtimeOnlyConfigurationName) {
    extendsFrom(configurations["testRuntimeOnly"])
}
configurations.named(crossSubsystemContractTest.implementationConfigurationName) {
    extendsFrom(configurations["testImplementation"])
}
configurations.named(crossSubsystemContractTest.runtimeOnlyConfigurationName) {
    extendsFrom(configurations["testRuntimeOnly"])
}

tasks.register<Test>("chatUiTest") {
    description = "Runs isolated Chat UI tests without compiling stale broad src/test/java drift."
    group = "verification"
    testClassesDirs = chatUiTest.output.classesDirs
    classpath = chatUiTest.runtimeClasspath
    useJUnitPlatform()
    shouldRunAfter(tasks.named("test"))
}

tasks.register<Test>("gatewaySecurityTest") {
    description = "Runs isolated gateway and HTTPS boundary tests without compiling stale broad src/test/java drift."
    group = "verification"
    testClassesDirs = gatewaySecurityTest.output.classesDirs
    classpath = gatewaySecurityTest.runtimeClasspath
    useJUnitPlatform()
    shouldRunAfter(tasks.named("test"))
}

tasks.register<Test>("crossSubsystemContractTest") {
    description = "Runs isolated cross-subsystem orchestration contract tests without compiling stale broad src/test/java drift."
    group = "verification"
    testClassesDirs = crossSubsystemContractTest.output.classesDirs
    classpath = crossSubsystemContractTest.runtimeClasspath
    useJUnitPlatform()
    shouldRunAfter(tasks.named("test"))
}

tasks.named<Test>("test") {
    filter {
        isolatedCustomTestClasses.forEach { className ->
            excludeTestsMatching(className)
        }
    }
}

tasks.withType<Test>().configureEach {
    reports.junitXml.required.set(true)
    // Bound cumulative static/thread-local retention in the multi-thousand-test root suite.
    forkEvery = 256L
}

tasks.named("check") {
    dependsOn(
        tasks.named<Test>("chatUiTest"),
        tasks.named<Test>("gatewaySecurityTest"),
        tasks.named<Test>("crossSubsystemContractTest"),
    )
}

tasks.processResources {
    exclude(
        "application-secrets.yml",
        "keystore.p12",
        "*.p12",
        "*.jks",
        "**/*.p12",
        "**/*.jks",
        "**/*.bak-*",
        "**/*.bak-*/**",
        "app/resources/application-local.yml",
        "application-example.yml",
        "application-features-example.yml",
        "application-merge16.yml",
        "application-recency30.yml",
    )
}

// Spring Boot main class
springBoot {
    mainClass.set("com.example.lms.LmsApplication")
}

// Isolated Java 17 STDIO MCP launcher. The web runtime remains on the existing
// main source set; this source set only supplies the Codex-facing transport.
val glmAgentMcp by sourceSets.creating {
    java.srcDir("src/glmAgentMcp/java")
    compileClasspath += sourceSets["main"].output
    runtimeClasspath += output + compileClasspath
}

val glmAgentMcpTest by sourceSets.creating {
    java.srcDir("src/glmAgentMcpTest/java")
    resources.srcDir("src/glmAgentMcpTest/resources")
    compileClasspath += glmAgentMcp.output + sourceSets["main"].output + configurations["testCompileClasspath"]
    runtimeClasspath += output + compileClasspath + glmAgentMcp.runtimeClasspath + configurations["testRuntimeClasspath"]
}

configurations.named(glmAgentMcp.implementationConfigurationName) {
    extendsFrom(configurations["implementation"])
}
configurations.named(glmAgentMcp.runtimeOnlyConfigurationName) {
    extendsFrom(configurations["runtimeOnly"])
}
configurations.named(glmAgentMcpTest.implementationConfigurationName) {
    extendsFrom(configurations["testImplementation"])
}
configurations.named(glmAgentMcpTest.runtimeOnlyConfigurationName) {
    extendsFrom(configurations["testRuntimeOnly"])
}

dependencies {
    add(glmAgentMcp.implementationConfigurationName, "io.modelcontextprotocol.sdk:mcp-core:2.0.0")
    add(glmAgentMcp.implementationConfigurationName, "io.modelcontextprotocol.sdk:mcp-json-jackson2:2.0.0")
    compileOnly("org.projectlombok:lombok:1.18.30")
    annotationProcessor("org.projectlombok:lombok:1.18.30")
    testCompileOnly("org.projectlombok:lombok:1.18.30")
    testAnnotationProcessor("org.projectlombok:lombok:1.18.30")




}

val glmAgentMcpJar by tasks.registering(Jar::class) {
    description = "Builds the read-only Codex GLM agent STDIO MCP executable."
    group = "build"
    archiveFileName.set("glm-agent-mcp.jar")
    isZip64 = true
    destinationDirectory.set(layout.buildDirectory.dir("glm-agent-mcp"))
    dependsOn(glmAgentMcp.classesTaskName, sourceSets["main"].classesTaskName, ":app:jar")
    duplicatesStrategy = DuplicatesStrategy.EXCLUDE
    manifest {
        attributes["Main-Class"] = "ai.abandonware.subagent.mcp.GlmAgentMcpServer"
    }
    from(glmAgentMcp.output)
    from(sourceSets["main"].output)
    from({
        configurations[glmAgentMcp.runtimeClasspathConfigurationName]
            .filter { it.isFile && it.extension.equals("jar", ignoreCase = true) }
            .map { zipTree(it) }
    })
    exclude("META-INF/*.SF", "META-INF/*.DSA", "META-INF/*.RSA")
}

tasks.register<Test>("glmAgentMcpTest") {
    description = "Runs the real-process STDIO MCP protocol acceptance tests."
    group = "verification"
    dependsOn(glmAgentMcpJar)
    testClassesDirs = glmAgentMcpTest.output.classesDirs
    classpath = glmAgentMcpTest.runtimeClasspath
    useJUnitPlatform()
    systemProperty("glm.agent.mcp.jar", glmAgentMcpJar.flatMap { it.archiveFile }.get().asFile.absolutePath)
    shouldRunAfter(tasks.named("test"))
}

tasks.named("check") {
    dependsOn(tasks.named<Test>("glmAgentMcpTest"))
}

tasks.withType(JavaCompile::class.java) {
    options.encoding = "UTF-8"
}

// [AWX][dbgiso-A] Build-id generation for multi-agent debug isolation (offline-safe; no new plugin).
// Task writes git.properties (Spring standard keys + awx.* keys) into generated/awx-buildinfo so both
// classes-dir launches and bootJar carry the identity; springBoot.buildInfo ships the same awx.* keys.

fun awxRunGitForBuildId(cwd: File, vararg args: String): Pair<Int, String> {
    return try {
        val proc = ProcessBuilder(listOf("git") + args.toList())
            .directory(cwd)
            // [grok-gitdirty 2026-11-12] discard stderr (CRLF/permission warnings on a very dirty tree filled the
            // merged pipe and deadlocked until the 20s timeout -> git.dirty=unknown); drain stdout before waitFor.
            .redirectError(ProcessBuilder.Redirect.DISCARD)
            .start()
        val out = proc.inputStream.readBytes().toString(Charsets.UTF_8).trim()
        if (!proc.waitFor(20, TimeUnit.SECONDS)) {
            proc.destroyForcibly()
            -1 to ""
        } else {
            proc.exitValue() to out
        }
    } catch (e: Exception) {
        -1 to ""
    }
}

fun awxComputeBuildIdProps(cwd: File, hostId: String, worktree: String, agent: String): LinkedHashMap<String, String> {
    fun gitOut(vararg args: String): String =
        awxRunGitForBuildId(cwd, *args).let { (code, out) -> if (code == 0 && out.isNotBlank()) out else "unknown" }
    val abbrev = gitOut("rev-parse", "--short", "HEAD")
    val dirtyExit = awxRunGitForBuildId(cwd, "diff-index", "--quiet", "HEAD", "--").first
    val dirty = if (dirtyExit < 0) "unknown" else (dirtyExit != 0).toString()
    val stamp = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss"))
    return linkedMapOf(
        "git.commit.id" to gitOut("rev-parse", "HEAD"),
        "git.commit.id.abbrev" to abbrev,
        "git.branch" to gitOut("rev-parse", "--abbrev-ref", "HEAD"),
        "git.dirty" to dirty,
        "git.commit.time" to gitOut("show", "-s", "--format=%cI", "HEAD"),
        "git.build.time" to OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
        "awx.build.id" to "${abbrev}${if (dirty == "true") "-dirty" else ""}-${stamp}",
        "awx.worktree" to worktree,
        "awx.agent" to agent,
        "awx.build.host" to hostId,
    )
}

val awxBuildInfoDir = layout.buildDirectory.dir("generated/awx-buildinfo")
val awxBuildWorktree = providers.environmentVariable("AWX_WORKTREE").orElse(rootDir.name).get()
val awxBuildAgent = providers.environmentVariable("AWX_AGENT").orElse("main").get()

val awxBuildIdProperties = tasks.register("awxBuildIdProperties") {
    description = "Generates git.properties (Spring standard + awx.* build-id keys) for debug isolation."
    group = "build"
    outputs.dir(awxBuildInfoDir)
    // [grok-uptodate 2026-11-12] outputs-only task was treated UP-TO-DATE, so the build id/time stayed stale across rebuilds.
    outputs.upToDateWhen { false }
    val projDir = layout.projectDirectory.asFile
    val hostId = awxBuildHostId
    doLast {
        val outDir = awxBuildInfoDir.get().asFile
        outDir.mkdirs()
        val props = awxComputeBuildIdProps(projDir, hostId, awxBuildWorktree, awxBuildAgent)
        File(outDir, "git.properties").writeText(
            props.entries.joinToString("\n") { "${it.key}=${it.value}" } + "\n",
            Charsets.UTF_8
        )
        logger.lifecycle("[AWX][dbgiso-A] awx.build.id=${props["awx.build.id"]} worktree=$awxBuildWorktree agent=$awxBuildAgent host=$hostId")
    }
}

tasks.processResources {
    dependsOn(awxBuildIdProperties)
    from(awxBuildInfoDir)
}

springBoot {
    buildInfo {
        properties {
            additional.set(providers.provider {
                awxComputeBuildIdProps(layout.projectDirectory.asFile, awxBuildHostId, awxBuildWorktree, awxBuildAgent)
                    .filterKeys { it.startsWith("awx.") }
            })
        }
    }
}

// Focused source set/task so the new unit test does not compile the broad src/test/java drift.
val awxBuildInfoTest by sourceSets.creating {
    java {
        srcDir("src/test/java")
        include("com/example/lms/debug/buildinfo/AwxBuildTagTest.java")
    }
    compileClasspath += sourceSets["main"].output + configurations["testCompileClasspath"]
    runtimeClasspath += output + compileClasspath + configurations["testRuntimeClasspath"]
}
configurations.named(awxBuildInfoTest.implementationConfigurationName) {
    extendsFrom(configurations["testImplementation"])
}
configurations.named(awxBuildInfoTest.runtimeOnlyConfigurationName) {
    extendsFrom(configurations["testRuntimeOnly"])
}
tasks.register<Test>("awxBuildInfoTest") {
    description = "dbgiso-A: runs only the build-id unit test."
    group = "verification"
    testClassesDirs = awxBuildInfoTest.output.classesDirs
    classpath = awxBuildInfoTest.runtimeClasspath
    useJUnitPlatform()
    shouldRunAfter(tasks.named("test"))
}

