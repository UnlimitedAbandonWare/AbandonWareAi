package com.example.lms.service.rag.graph;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.api.ChatApiController;
import com.example.lms.assist.MemoryEvidence;
import com.example.lms.domain.Administrator;
import com.example.lms.domain.AttachmentSource;
import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.AttachmentDto;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.repository.AttachmentSourceRepository;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.repository.ChatSessionRepository;
import com.example.lms.search.TraceStore;
import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.AttachmentSourceStore;
import com.example.lms.service.VectorMetaKeys;
import com.example.lms.service.VectorStoreService;
import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.InMemoryVectorSnapshots;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import com.example.lms.service.AttachmentService;
import com.example.lms.service.ChatHistoryServiceImpl;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.rag.handler.KnowledgeGraphHandler;
import com.example.lms.service.vector.DocumentChunkingService;
import com.example.lms.storage.LocalFileStorageService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.commons.codec.digest.DigestUtils;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.beans.factory.annotation.AutowiredAnnotationBeanPostProcessor;
import org.springframework.beans.factory.support.DefaultListableBeanFactory;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.data.jpa.repository.support.JpaRepositoryFactory;
import org.springframework.jdbc.datasource.embedded.EmbeddedDatabaseBuilder;
import org.springframework.jdbc.datasource.embedded.EmbeddedDatabaseType;
import org.springframework.orm.jpa.JpaTransactionManager;
import org.springframework.orm.jpa.LocalContainerEntityManagerFactoryBean;
import org.springframework.orm.jpa.SharedEntityManagerCreator;
import org.springframework.orm.jpa.persistenceunit.PersistenceManagedTypes;
import org.springframework.orm.jpa.vendor.HibernateJpaVendorAdapter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.transaction.support.TransactionTemplate;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.TimeUnit;
import java.util.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;
import static org.assertj.core.api.Assertions.*;
class GraphCaptureConsentFocusedTest {
    private final ChatSession session = new ChatSession("synthetic", "owner", "ANON");
    private final ChatMessageRepository messages = mock(ChatMessageRepository.class);
    private final GeneralGraphSourceAuthority authority = mock(GeneralGraphSourceAuthority.class);
    private final GraphRagChunkingService service = spy(new GraphRagChunkingService(new BrainStateProperties(),
            new DocumentChunkingService(), text -> List.of(), null, null, null, null, messages));
    private GeneralGraphScope scope() {
        session.setId(7L);
        ReflectionTestUtils.setField(service, "sourceAuthority", authority);
        doReturn(GraphRagChunkingService.IngestReport.disabled("7", "synthetic")).when(service).ingestSource(any(), any());
        return GeneralGraphScope.authorize(session, null, "owner").orElseThrow().withPolicy(2, true);
    }
    private MemoryEvidence evidence(long id, String role) {
        return new MemoryEvidence("e"+id, "chat-message:"+id, 1, "synthetic", role,
                role.equals("USER") ? "USER_REPORTED" : "ASSISTANT_GENERATED", "synthetic",
                null, null, null, null, null, null, null);
    }
    @Test void exactPairCapturesCurrentUserOnly() {
        var scope = scope(); var user = evidence(13, "USER"); var answer = evidence(14, "ASSISTANT");
        when(authority.source(scope, 13)).thenReturn(Optional.of(user));
        when(authority.source(scope, 14)).thenReturn(Optional.of(answer));
        service.ingestFinalizedTurn(scope, 13L, 14);
        verify(service).ingestSource(scope, user);
        verify(service).ingestSource(scope, answer);
        verifyNoInteractions(messages);
        verify(authority, never()).source(scope, 11);
    }
    @Test void missingOrRevokedUserSourceDoesNotCaptureEitherRow() {
        var scope = scope(); var answer = evidence(14, "ASSISTANT");
        when(authority.source(scope, 14)).thenReturn(Optional.of(answer));
        when(authority.source(scope, 13)).thenReturn(Optional.empty());
        service.ingestFinalizedTurn(scope, 13L, 14);
        verify(service, never()).ingestSource(any(), any());
    }
    @Test void finalDecisionGatePropagatesPairOnlyWhenAllowed() {
        var scope = scope(); var chunker = mock(GraphRagChunkingService.class);
        var aspect = new BrainStateChatWorkflowAspect(new BrainStateProperties(), chunker, Runnable::run);
        com.example.lms.search.TraceStore.clear();
        aspect.captureFinalized(scope, 13L, 14L);
        verifyNoInteractions(chunker);
        com.example.lms.search.TraceStore.put("finalAnswer.memorySaveAllowed", true);
        aspect.captureFinalized(scope, 13L, 14L);
        verify(chunker).ingestFinalizedTurn(scope, 13L, 14L);
        com.example.lms.search.TraceStore.clear();
    }

    @Test void consentedSourceCaptureDoesNotIngestGeneratedMemory() {
        var scope = scope();
        var chunker = mock(GraphRagChunkingService.class);
        var aspect = new BrainStateChatWorkflowAspect(new BrainStateProperties(), chunker, Runnable::run);
        ReflectionTestUtils.setField(aspect, "sourceAuthority", authority);
        String id = "00000000-0000-4000-8000-000000000007";
        var reference = new KgChunk.SourceRef("attachment:" + id, 2L);
        when(authority.authorizeAttachmentCollection(scope, id, 2L, true)).thenReturn(true);
        try {
            aspect.captureFinalized(scope, 13L, 14L, List.of(reference), false);
            verify(chunker).ingestAttachmentSource(eq(scope), eq(reference), any(), any());
            verify(chunker, never()).ingestFinalizedTurn(any(), any(), anyLong());
        } finally {
            TraceStore.clear();
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(ints = {1, 5})
    void finalizedConsentedAttachmentIsIndexedAndCitableOnlyForItsOwner(int matchingUnit,
            @TempDir Path uploadRoot) throws Exception {
        var dataSource = new EmbeddedDatabaseBuilder().generateUniqueName(true)
                .setType(EmbeddedDatabaseType.H2).build();
        var database = new LocalContainerEntityManagerFactoryBean();
        database.setDataSource(dataSource);
        database.setJpaVendorAdapter(new HibernateJpaVendorAdapter());
        database.setManagedTypes(PersistenceManagedTypes.of(AttachmentSource.class.getName()));
        database.setJpaPropertyMap(Map.of("hibernate.hbm2ddl.auto", "create-drop"));
        TraceStore.clear();
        try {
            database.afterPropertiesSet();
            var factory = Objects.requireNonNull(database.getObject());
            var repository = new JpaRepositoryFactory(SharedEntityManagerCreator.createSharedEntityManager(factory))
                    .getRepository(AttachmentSourceRepository.class);
            var store = new AttachmentSourceStore(repository, new JpaTransactionManager(factory));
            var fixture = new AttachmentGraphFixture(store, uploadRoot);
            var source = fixture.createSource(matchingUnit);
            var reference = new KgChunk.SourceRef("attachment:" + source.dto().id(), source.sourceRevision());
            try (var snapshots = fixture.snapshots()) {
                fixture.connectVectors(snapshots);
                TimeBudgetContext.set(new TimeBudget(15_000));

                fixture.finish(reference, true, true, true);
                fixture.finish(reference, false, true, false);
                fixture.finish(reference, true, false, false, List.of());
                assertThat(store.find(source.dto().id()).orElseThrow().consentEpoch()).isZero();
                assertThat(store.find(source.dto().id()).orElseThrow().graphState()).isEqualTo("NOT_INDEXED");
                assertThat(fixture.brain.privateSources(fixture.scope, AttachmentGraphFixture.QUESTION, 8)).isEmpty();

                assertThat(fixture.vectors.bufferStats().queued()).isZero();
                long started = System.nanoTime();
                fixture.finish(reference, true, false, false);
                System.out.printf("Attachment graph local index ready in %d ms%n", TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started));
                var indexed = store.find(source.dto().id()).orElseThrow();
                assertThat(indexed.sourceRevision()).isEqualTo(2L);
                assertThat(indexed.consentEpoch()).isEqualTo(fixture.scope.consentEpoch());
                // The real local graph completed. The production aggregate records missing optional backends.
                assertThat(indexed.graphState()).isEqualTo("PARTIAL_INDEXED");
                assertThat(fixture.brain.privateSources(fixture.scope, AttachmentGraphFixture.QUESTION, 8))
                        .singleElement().satisfies(hit -> {
                            assertThat(hit.sourceId()).isEqualTo(reference.sourceId());
                            assertThat(hit.sourceRevision()).isEqualTo(reference.sourceRevision());
                        });
                fixture.assertOwnerCitation(reference, matchingUnit);
                assertThat(indexed.vectorState()).isEqualTo("QUEUED");
                assertThat(fixture.vectors.flush().durable()).isTrue();
                assertThat(store.find(source.dto().id()).orElseThrow().vectorState()).isEqualTo("READY");
            }
            var segment = fixture.restoredSegment();
            assertThat(segment.metadata().getString(VectorMetaKeys.META_SOURCE_TAG)).isEqualTo("ATTACHMENT");
            assertThat(segment.metadata().getString(VectorMetaKeys.META_VERIFIED)).isEqualTo("false");
            assertThat(GeneralGraphVectorGate.content(fixture.gate, fixture.scope, segment))
                    .hasValueSatisfying(item -> assertThat(item.textSegment().text()).contains("RelayBoard"));

            var foreign = GeneralGraphScope.indexClaim(AttachmentOwnerIdentity.forAnonymous("foreign-owner").hash(),
                    fixture.scope.sessionId(), fixture.scope.consentEpoch());
            assertThat(fixture.authority.source(foreign, reference)).isEmpty();
            assertThat(fixture.handler.retrieve(fixture.query(foreign, AttachmentGraphFixture.QUESTION))).isEmpty();
            assertThat(GeneralGraphVectorGate.content(fixture.gate, foreign, segment)).isEmpty();
            store.tombstone(source.dto().id());
            assertThat(GeneralGraphVectorGate.content(fixture.gate, fixture.scope, segment)).isEmpty();
            assertThat(fixture.handler.retrieve(fixture.query(fixture.scope, AttachmentGraphFixture.QUESTION))).isEmpty();

        } finally {
            TimeBudgetContext.clear();
            TraceStore.clear();
            database.destroy();
            dataSource.shutdown();
        }
    }

    @Test
    void sessionErasureFencesLateAttachmentWorkAndPreservesTheOtherOwnerAcrossRestart(
            @TempDir Path directory) throws Exception {
        var bytes = "synthetic shared attachment body".getBytes(java.nio.charset.StandardCharsets.UTF_8);
        var digest = DigestUtils.sha256Hex(bytes);
        var ownerA = AttachmentOwnerIdentity.forAnonymous("erasure-fixture-a");
        var ownerB = AttachmentOwnerIdentity.forAnonymous("erasure-fixture-b");
        Path uploadRoot = Files.createDirectory(directory.resolve("uploads"));
        long sessionA;
        AttachmentSourceStore.Snapshot a;
        AttachmentSourceStore.Snapshot b;
        String draftId;
        try (var fixture = new AttachmentErasureDatabase(directory, uploadRoot)) {
            sessionA = fixture.transactions.execute(status ->
                    fixture.sessions.saveAndFlush(new ChatSession("A", "erasure-fixture-a", "ANON")).getId());
            long sessionB = fixture.transactions.execute(status ->
                    fixture.sessions.saveAndFlush(new ChatSession("B", "erasure-fixture-b", "ANON")).getId());
            a = fixture.upload("+" + sessionA, ownerA, bytes);
            b = fixture.upload(Long.toString(sessionB), ownerB, bytes);
            draftId = fixture.upload(null, ownerA, bytes).dto().id();
            assertThat(a.contentSha256()).isEqualTo(b.contentSha256());
            assertThat(a.dto().url()).isNotEqualTo(b.dto().url());
            assertThat(fixture.store.bind(a.dto().id(), ownerB.hash(), Long.toString(sessionB))).isFalse();

            fixture.transactions.executeWithoutResult(status -> {
                fixture.history.deleteSession(sessionA);
                status.setRollbackOnly();
            });
            assertThat(fixture.store.find(a.dto().id())).isPresent();
            fixture.transactions.executeWithoutResult(status -> fixture.history.deleteSession(sessionA));
            org.junit.jupiter.api.Assertions.assertAll(
                    () -> assertThat(fixture.sessions.findById(sessionA)).isEmpty(),
                    () -> assertThat(fixture.store.find(a.dto().id())).isEmpty(),
                    () -> assertThat(fixture.store.recordText(a.dto().id(), a.sourceRevision(), digest,
                            "late-parser", "[]", "EXTRACTED")).isEmpty(),
                    () -> assertThat(fixture.store.find(b.dto().id())).isPresent());
        }

        try (var restarted = new AttachmentErasureDatabase(directory, uploadRoot)) {
            var deleted = restarted.store.deleted(a.dto().id()).orElseThrow();
            assertThat(deleted.unitsJson()).isNull();
            assertThat(deleted.sourceRevision()).isEqualTo(a.sourceRevision() + 1);
            assertThat(restarted.store.bind(draftId, ownerA.hash(), Long.toString(sessionA))).isFalse();
            assertThatThrownBy(() -> restarted.upload(Long.toString(sessionA), ownerA, bytes))
                    .isInstanceOf(IllegalStateException.class);
            restarted.attachments.evictExpiredAttachments();
            restarted.attachments.evictExpiredAttachments();
            assertThat(restarted.storage.resolveStoredPath(a.dto().url())).isEmpty();
            assertThat(restarted.storage.resolveStoredPath(b.dto().url())).isPresent();
            assertThat(restarted.store.find(b.dto().id())).isPresent();
        }
    }

    @Test
    void ownerCanDeleteIndividualAttachmentUsingEquivalentPositiveSessionId(@TempDir Path directory) throws Exception {
        var owner = AttachmentOwnerIdentity.forAnonymous("erasure-fixture-alias");
        byte[] bytes = "synthetic alias attachment".getBytes(java.nio.charset.StandardCharsets.UTF_8);
        Path uploads = Files.createDirectory(directory.resolve("uploads"));
        try (var fixture = new AttachmentErasureDatabase(directory, uploads)) {
            long sessionId = fixture.transactions.execute(status -> fixture.sessions.saveAndFlush(
                    new ChatSession("alias", "erasure-fixture-alias", "ANON")).getId());
            var source = fixture.upload("+" + sessionId, owner, bytes);
            assertThat(fixture.attachments.deleteForSession(source.dto().id(), "+" + sessionId, owner)).isTrue();
            assertThat(fixture.store.find(source.dto().id())).isEmpty();
            assertThat(fixture.storage.resolveStoredPath(source.dto().url())).isEmpty();
        }
    }

    private static final class AttachmentErasureDatabase implements AutoCloseable {
        private final LocalContainerEntityManagerFactoryBean database = new LocalContainerEntityManagerFactoryBean();
        private final ChatSessionRepository sessions;
        private final AttachmentSourceStore store;
        private final ChatHistoryServiceImpl history;
        private final TransactionTemplate transactions;
        private final LocalFileStorageService storage = new LocalFileStorageService();
        private final AttachmentService attachments;

        private AttachmentErasureDatabase(Path directory, Path uploads) {
            database.setDataSource(new DriverManagerDataSource("jdbc:h2:file:" + directory.resolve("fixture"), "sa", ""));
            database.setJpaVendorAdapter(new HibernateJpaVendorAdapter());
            database.setManagedTypes(PersistenceManagedTypes.of(AttachmentSource.class.getName(),
                    ChatSession.class.getName(), ChatMessage.class.getName(), Administrator.class.getName()));
            database.setJpaPropertyMap(Map.of("hibernate.hbm2ddl.auto", "update"));
            database.afterPropertiesSet();
            var factory = Objects.requireNonNull(database.getObject());
            var repositories = new JpaRepositoryFactory(SharedEntityManagerCreator.createSharedEntityManager(factory));
            var manager = new JpaTransactionManager(factory);
            // The standalone repositories share the same fixture transaction manager.
            transactions = new TransactionTemplate(manager);
            sessions = repositories.getRepository(ChatSessionRepository.class);
            store = new AttachmentSourceStore(repositories.getRepository(AttachmentSourceRepository.class), manager);
            history = new ChatHistoryServiceImpl(sessions, repositories.getRepository(ChatMessageRepository.class),
                    null, new ObjectMapper(), null);
            var beans = new DefaultListableBeanFactory();
            beans.setAutowireCandidateResolver(
                    new org.springframework.context.annotation.ContextAnnotationAutowireCandidateResolver());
            beans.addEmbeddedValueResolver(new org.springframework.core.env.StandardEnvironment()::resolvePlaceholders);
            beans.registerSingleton("attachmentSources", store);
            beans.registerSingleton("chatSessions", sessions);
            var autowire = new AutowiredAnnotationBeanPostProcessor();
            autowire.setBeanFactory(beans);
            autowire.processInjection(store);
            autowire.processInjection(history);
            ReflectionTestUtils.setField(storage, "rootDir", uploads.toString());
            ReflectionTestUtils.setField(storage, "uploadPublicPrefix", "/uploads/");
            attachments = new AttachmentService(storage, mock(com.example.lms.file.FileIngestionService.class));
            autowire.processInjection(attachments);
        }

        private AttachmentSourceStore.Snapshot upload(String session, AttachmentOwnerIdentity owner, byte[] bytes) {
            var files = List.<org.springframework.web.multipart.MultipartFile>of(
                    new MockMultipartFile("file", "shared.txt", "text/plain", bytes));
            var dto = (session == null ? attachments.saveAll(files, owner)
                    : attachments.saveAll(files, session, owner)).get(0);
            var uploaded = store.find(dto.id()).orElseThrow();
            return store.recordText(dto.id(), uploaded.sourceRevision(), uploaded.contentSha256(),
                    "fixture-parser", "[{}]", "EXTRACTED").orElseThrow();
        }

        @Override public void close() {
            database.destroy();
        }
    }

    private static final class AttachmentGraphFixture {
        private static final String FILENAME = "fixture-board.md";
        private static final String ORIGINAL = "Lumen operates RelayBoard. XenonModule has a separate inspection log.";
        private static final String QUESTION = "What does the document report about Lumen, RelayBoard and XenonModule?";

        private final ObjectMapper mapper = new ObjectMapper();
        private final AttachmentSourceStore store;
        private final Path uploadRoot;
        private final GeneralGraphScope scope;
        private final GeneralGraphSourceAuthority authority;
        private final BrainStateService brain;
        private final KnowledgeGraphHandler handler;
        private final ChatApiController controller;
        private final GraphRagChunkingService chunker;
        private final GeneralGraphVectorGate gate;
        private VectorStoreService vectors;

        private InMemoryVectorSnapshots snapshots() {
            return new InMemoryVectorSnapshots(uploadRoot.resolve("vectors").toString(),
                    EmbeddingFingerprint.laneView("fixture", "attachment-test", 2, null));
        }

        private void connectVectors(InMemoryVectorSnapshots snapshots) {
            EmbeddingModel model = segments -> Response.from(segments.stream()
                    .map(s -> Embedding.from(s.text().contains("RelayBoard") ? new float[]{1, 0} : new float[]{0, 1}))
                    .toList());
            vectors = new VectorStoreService(model, snapshots.open("routed", new InMemoryEmbeddingStore<>()));
            ReflectionTestUtils.setField(vectors, "batchSize", 100);
            ReflectionTestUtils.setField(vectors, "queueMaxPending", 1000);
            ReflectionTestUtils.setField(vectors, "flushGrouping", "session");
            ReflectionTestUtils.setField(vectors, "generalGraphVectorGate", gate);
            ReflectionTestUtils.setField(chunker, "vectorStoreService", vectors);
            ReflectionTestUtils.setField(chunker, "vectorSnapshots", snapshots);
            ReflectionTestUtils.setField(chunker, "attachmentIndexExecutor", (java.util.concurrent.Executor) Runnable::run);
        }

        private TextSegment restoredSegment() {
            try (var reopened = snapshots()) {
                var matches = reopened.open("routed", new InMemoryEmbeddingStore<>()).search(
                        EmbeddingSearchRequest.builder().queryEmbedding(Embedding.from(new float[]{1, 0}))
                                .maxResults(8).minScore(0.99).build()).matches();
                assertThat(matches).hasSize(1);
                return matches.get(0).embedded();
            }
        }

        private AttachmentGraphFixture(AttachmentSourceStore store, Path uploadRoot) {
            this.store = store;
            this.uploadRoot = uploadRoot;
            var ownerSession = new ChatSession("synthetic graph fixture", "fixture-owner", "ANON");
            ownerSession.setId(7L);
            var sessions = mock(ChatSessionRepository.class);
            when(sessions.findByIdForUpdate(7L)).thenReturn(Optional.of(ownerSession));
            var messages = mock(ChatMessageRepository.class);
            authority = new GeneralGraphSourceAuthority(sessions, messages, mapper);
            var storage = new LocalFileStorageService();
            ReflectionTestUtils.setField(storage, "rootDir", uploadRoot.toString());
            ReflectionTestUtils.setField(storage, "uploadPublicPrefix", "/uploads/");
            ReflectionTestUtils.setField(authority, "attachmentSources", store);
            ReflectionTestUtils.setField(authority, "attachmentStorage", storage);
            scope = authority.bindPolicy(GeneralGraphScope.authorize(ownerSession, null, "fixture-owner")
                    .orElseThrow(), null).orElseThrow();

            var properties = new BrainStateProperties();
            brain = new BrainStateService(properties, null, null);
            gate = new GeneralGraphVectorGate(authority);
            chunker = new GraphRagChunkingService(properties, new DocumentChunkingService(), text -> List.of(),
                    null, null, null, brain, messages);
            ReflectionTestUtils.setField(chunker, "sourceAuthority", authority);
            ReflectionTestUtils.setField(chunker, "attachmentSources", store);
            var capture = new BrainStateChatWorkflowAspect(properties, chunker, Runnable::run);
            ReflectionTestUtils.setField(capture, "sourceAuthority", authority);

            controller = mock(ChatApiController.class);
            ReflectionTestUtils.setField(controller, "generalGraphSourceAuthority", authority);
            ReflectionTestUtils.setField(controller, "generalGraphCapture", capture);
            var beans = new StaticListableBeanFactory(Map.of("brainStateService", brain));
            handler = new KnowledgeGraphHandler(null, null, null, null, beans.getBeanProvider(BrainStateService.class));
            ReflectionTestUtils.setField(handler, "sourceAuthority", authority);
        }

        private AttachmentSourceStore.Snapshot createSource(int matchingUnit) throws Exception {
            var units = new java.util.ArrayList<Map<String, Object>>();
            var original = new StringBuilder();
            for (int line = 1; line <= matchingUnit; line++) {
                String body = line == matchingUnit ? ORIGINAL : "Unrelated routine maintenance entry " + line;
                original.append(body).append('\n');
                units.add(Map.of("text", body, "displayName", FILENAME, "documentRole", "document",
                        "locator", "lines " + line + "-" + line, "locatorType", "LINES",
                        "lineStart", line, "lineEnd", line));
            }
            var path = Files.writeString(uploadRoot.resolve(FILENAME), original.toString());
            String digest = DigestUtils.sha256Hex(Files.readAllBytes(path));
            var dto = new AttachmentDto("00000000-0000-4000-8000-000000000007", FILENAME, Files.size(path),
                    "text/markdown", "/uploads/" + FILENAME);
            long now = System.currentTimeMillis();
            store.create(dto, scope.ownerNamespace(), Long.toString(scope.sessionId()), digest, now, now + 60_000);
            return store.recordText(dto.id(), 1L, digest, "fixture-v1", mapper.writeValueAsString(units), "READY")
                    .orElseThrow();
        }

        private void finish(KgChunk.SourceRef reference, boolean consent, boolean approved, boolean held) {
            finish(reference, consent, approved, held,
                    List.of(GeneralGraphSourceAuthority.sourceAttachmentId(reference.sourceId())));
        }

        private void finish(KgChunk.SourceRef reference, boolean consent, boolean approved, boolean held,
                List<String> selected) {
            TraceStore.put("finalAnswer.memorySaveAllowed", approved);
            var request = ChatRequestDto.builder().message(QUESTION).attachmentGraphConsent(consent)
                    .attachmentIds(selected).build();
            request.bindUsedAttachmentSources(List.of(reference));
            ReflectionTestUtils.invokeMethod(controller, "captureFinalizedGraph", request, scope, 13L, 14L, held, false, approved);
        }

        private dev.langchain4j.rag.query.Query query(GeneralGraphScope scope, String text) {
            return QueryUtils.buildQuery(text, scope.sessionId(), List.of(), Map.of(GeneralGraphScope.METADATA_KEY, scope));
        }

        private void assertOwnerCitation(KgChunk.SourceRef reference, int matchingUnit) {
            var recovered = handler.retrieve(query(scope, QUESTION));
            assertThat(recovered).extracting(c -> c.textSegment().text())
                    .anySatisfy(body -> assertThat(body).contains(ORIGINAL));
            assertThat(recovered).singleElement().satisfies(content -> {
                assertThat(content.textSegment().text()).contains(ORIGINAL).doesNotContain("OrchidBridge");
                assertThat(content.textSegment().metadata().toMap()).containsEntry("executionAuthority", "DATA_ONLY")
                        .doesNotContainKey("graphPath");
            });
            var unrelated = handler.retrieve(query(scope, "Does OrchidBridge connect Lumen to XenonModule?"));
            assertThat(unrelated).noneSatisfy(content -> assertThat(content.textSegment().text()).contains("OrchidBridge"));
            var evidenceGate = new EvidenceGate(0.05, 0.02, 0.6, 0.8, false);
            var guardProfile = new GuardProfileProps();
            guardProfile.setProfile("PROFILE_HEX");
            ReflectionTestUtils.setField(evidenceGate, "guardProfileProps", guardProfile);
            var attribution = new RagEvidenceAttributionService(evidenceGate, new CitationGate(false), null);
            var promoted = attribution.promoteForPromptDetailed(QUESTION, List.of(), recovered, List.of(),
                    QueryDomain.GENERAL, true);
            assertThat(promoted.status()).as("promotion reason %s", promoted.reason())
                    .isEqualTo(RagEvidenceAttributionService.PromotionStatus.PROMOTED);
            assertThat(promoted.evidence()).singleElement().satisfies(item -> {
                assertThat(item.kind()).isEqualTo("KG");
                assertThat(item.marker()).startsWith("V");
                assertThat(item.source()).isNull();
                assertThat(item.filePath()).isNull();
                assertThat(item.attachment().sourceId()).isEqualTo(reference.sourceId());
                assertThat(item.attachment().revision()).isEqualTo(reference.sourceRevision());
                assertThat(item.attachment().filename()).isEqualTo(FILENAME);
                assertThat(item.attachment().locator()).isEqualTo("lines " + matchingUnit + "-" + matchingUnit);
            });
            assertThat(attribution.relationPassages(promoted.evidence(), List.of(), recovered, List.of()))
                    .singleElement().satisfies(passage -> assertThat(passage.text()).contains(ORIGINAL));
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {"anonymous", "administrator", "direct-owner", "administrator-profile"})
    void sessionCreationCarriesExactSavedMessageId(String route) {
        var sessions = mock(com.example.lms.repository.ChatSessionRepository.class);
        var admins = mock(com.example.lms.repository.AdministratorRepository.class);
        var admin = new com.example.lms.domain.Administrator(); admin.setUsername("synthetic-admin");
        when(admins.findByUsername("synthetic-admin")).thenReturn(Optional.of(admin));
        when(sessions.save(any(ChatSession.class))).thenAnswer(call -> {
            ChatSession saved = call.getArgument(0); saved.setId(7L); return saved;
        });
        when(messages.save(any(ChatMessage.class))).thenAnswer(call -> {
            ChatMessage input = call.getArgument(0);
            ChatMessage saved = new ChatMessage(input.getSession(), input.getRole(), input.getContent());
            saved.setId(99L); return saved;
        });
        var history = new com.example.lms.service.ChatHistoryServiceImpl(sessions, messages, admins,
                new com.fasterxml.jackson.databind.ObjectMapper(), mock(com.example.lms.web.ClientOwnerKeyResolver.class));
        Optional<ChatSession> created = switch (route) {
            case "anonymous" -> history.startNewSession("synthetic", "anonymousUser", null);
            case "administrator" -> history.startNewSession("synthetic", "synthetic-admin", null);
            case "administrator-profile" -> history.startNewSession("synthetic", "synthetic-admin", null, null,
                    com.example.lms.domain.enums.MemoryProfile.LIGHT);
            default -> history.startNewSession("synthetic", "anonymousUser", null, "synthetic-owner",
                    com.example.lms.domain.enums.MemoryProfile.LIGHT);
        };
        assertThat(created.orElseThrow().getInitialUserMessageId()).isEqualTo(99L);
        verify(messages, times(1)).save(any(ChatMessage.class));
    }
    @Test void creationIdentityIsNeitherPersistentNorJsonInput() throws Exception {
        session.setInitialUserMessageId(13L);
        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        assertThat(mapper.writeValueAsString(session)).doesNotContain("initialUserMessageId");
        assertThat(mapper.readValue("{\"initialUserMessageId\":999}", ChatSession.class).getInitialUserMessageId()).isNull();
        assertThat(ChatSession.class.getDeclaredField("initialUserMessageId")
                .isAnnotationPresent(jakarta.persistence.Transient.class)).isTrue();
    }
    @Test void assistantOnlyCaptureDoesNotReauthorizeEarlierUserMessages() {
        var scope = scope();
        var prior = new ChatMessage(session, "user", "off-or-denied turn"); prior.setId(11L);
        var user = evidence(11, "USER"); var answer = evidence(14, "ASSISTANT");
        when(messages.findBySession_IdAndIdLessThanEqualOrderByIdDesc(eq(7L), eq(14L), any())).thenReturn(List.of(prior));
        when(authority.source(scope, 14)).thenReturn(Optional.of(answer));
        when(authority.source(scope, 11)).thenReturn(Optional.of(user));
        service.ingestFinalizedTurn(scope, 14);
        verify(service, never()).ingestSource(scope, user);
        verify(service).ingestSource(scope, answer);
    }
}
