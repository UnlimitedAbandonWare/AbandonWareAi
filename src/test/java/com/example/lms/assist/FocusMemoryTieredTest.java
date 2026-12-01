package com.example.lms.assist;

import com.example.lms.config.FocusMemoryEmbeddingConfig.FocusCloudEmbedding;
import com.example.lms.service.embedding.OllamaEmbeddingModel;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.embedding.Embedding;
import jakarta.persistence.*;
import org.junit.jupiter.api.*;
import org.springframework.context.annotation.*;
import org.springframework.orm.jpa.JpaTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import java.time.Instant;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Synthetic owner-scoped H2 facts; no GPU or external provider calls. */
class FocusMemoryTieredTest {
    @Configuration @Import(NovaFocusHistoryTest.Database.class)
    static class Database {
        @Bean OllamaEmbeddingModel local(){var m=mock(OllamaEmbeddingModel.class);
            when(m.privateFingerprint()).thenReturn("local|fixture|3");when(m.privateDimensions()).thenReturn(3);
            when(m.embedPrivate(anyString())).thenThrow(new IllegalStateException("local_down"));return m;}
        @Bean FocusCloudEmbedding cloud(){var m=mock(FocusCloudEmbedding.class);
            when(m.fingerprint()).thenReturn("cloud|fixture|3");when(m.dimensions()).thenReturn(3);
            when(m.embed(anyString())).thenAnswer(a->Embedding.from(vector(a.getArgument(0))));return m;}
        @Bean FocusMemoryService memory(JpaTransactionManager tx,OllamaEmbeddingModel local){return new FocusMemoryService(tx,local);}
    }
    static float[] vector(String s){
        if(s.contains("pinned"))return new float[]{0,0,1};
        if(s.contains("below"))return new float[]{.91f,.414608f,0};
        if(s.contains("near"))return new float[]{.93f,.36756f,0};
        if(s.contains("older"))return new float[]{.80f,.60f,0};
        if(s.contains("newer"))return new float[]{.78f,.6257795f,0};
        return new float[]{1,0,0};
    }
    AnnotationConfigApplicationContext context;FocusMemoryService memory;NovaFocusHistoryService history;
    ObjectMapper mapper=new ObjectMapper().findAndRegisterModules();
    @BeforeEach void start(){context=new AnnotationConfigApplicationContext(Database.class);
        memory=context.getBean(FocusMemoryService.class);history=context.getBean(NovaFocusHistoryService.class);}
    @AfterEach void stop(){context.close();}
    String owner(){String o=UUID.randomUUID().toString();history.settings(o,"c",0,FocusMemoryContractTest.settings(true,true));return o;}
    FocusMemoryService.Edit edit(String text,String tier,Instant event){
        var node=mapper.createObjectNode().put("expectedRevision",0).put("consentRevision",1)
            .put("text",text).put("assertionType","USER_REPORTED").put("confirmed",true);
        node.putArray("entities").add("synthetic-entity");
        if(tier!=null)node.put("tier",tier);if(event!=null)node.set("eventTime",mapper.valueToTree(event));
        try{return mapper.treeToValue(node,FocusMemoryService.Edit.class);}catch(Exception e){throw new AssertionError(e);}
    }
    FocusMemoryService.Fact save(String o,String text,String tier,Instant event){return memory.save(o,"c",edit(text,tier,event));}
    FocusMemoryService.Result retrieve(String o){return retrieve(o,"unrelated question");}
    FocusMemoryService.Result retrieve(String o,String question){return memory.retrieve(memory.scope(o,"c"),question,()->true);}
    void mutate(String source,java.util.function.Consumer<FocusMemoryFact> action){
        var em=context.getBean(EntityManagerFactory.class).createEntityManager();
        try{em.getTransaction().begin();var f=em.createQuery("select f from FocusMemoryFact f where f.sourceId=:s and f.currentRevision=true",FocusMemoryFact.class)
            .setParameter("s",source).getSingleResult();action.accept(f);em.getTransaction().commit();}finally{em.close();}
    }
    @Test void pinnedRelevantToCurrentTopicKeepsPriorityAndEvidenceSlotBudget(){
        String o=owner();var f=save(o,"pinned name","PINNED",null);
        var result=retrieve(o,"synthetic-entity 이름");assertEquals(f.sourceId(),result.evidence().get(0).sourceId());
        assertEquals(1,mapper.valueToTree(result).path("pinnedHits").asInt());assertTrue(result.evidenceBytes()<=3072);
    }
    @Test void pinnedBudgetIsThreeFactsAndSixHundredUtf8Bytes(){
        String o=owner();var cloud=context.getBean(FocusCloudEmbedding.class);
        when(cloud.embed(anyString())).thenThrow(new IllegalStateException("offline"));
        for(int i=0;i<4;i++)save(o,"pinned-"+i+" "+"한".repeat(120),"PINNED",null);
        var result=retrieve(o,"synthetic-entity 관련 기억");assertFalse(result.evidence().isEmpty());assertTrue(result.evidence().size()<=3);
        assertTrue(result.evidence().stream().mapToInt(e->e.text().getBytes(java.nio.charset.StandardCharsets.UTF_8).length).sum()<=600);
        assertTrue(result.truncated());
    }
    @Test void pinnedCapacityRejectsNinthButAllowsRevisionAtCapacity(){
        String o=owner();when(context.getBean(FocusCloudEmbedding.class).embed(anyString())).thenThrow(new IllegalStateException("offline"));
        FocusMemoryService.Fact first=null;for(int i=0;i<8;i++){var f=save(o,"pinned distinct "+i,"PINNED",null);if(first==null)first=f;}
        var ex=assertThrows(IllegalArgumentException.class,()->save(o,"pinned ninth","PINNED",null));
        assertEquals("invalid_memory_tier_capacity",ex.getMessage());
        var node=mapper.valueToTree(edit("pinned updated","PINNED",null));
        ((com.fasterxml.jackson.databind.node.ObjectNode)node).put("sourceId",first.sourceId()).put("expectedRevision",1);
        assertDoesNotThrow(()->memory.save(o,"c",mapper.treeToValue(node,FocusMemoryService.Edit.class)));
    }
    @Test void semanticDuplicateReusesSourceAndSupersedesRevision(){
        String o=owner();var first=save(o,"base fact",null,null);var second=save(o,"near fact",null,null);
        assertEquals(first.sourceId(),second.sourceId());assertEquals(2,second.revision());assertEquals(1,memory.list(o,"c").size());
        var result=retrieve(o);assertNotNull(result.evidence().get(0).supersedesId());
    }
    FocusMemoryService.Edit explicit(String text,String request){
        var node=(com.fasterxml.jackson.databind.node.ObjectNode)mapper.valueToTree(edit(text,null,null));node.put("sourceId",request);
        try{return mapper.treeToValue(node,FocusMemoryService.Edit.class);}catch(Exception e){throw new AssertionError(e);}
    }
    @Test void delayedMergedRequestRetryCannotOverwriteInterveningRevision(){
        String o=owner();save(o,"base fact",null,null);
        var b=explicit("near first",UUID.randomUUID().toString());var first=memory.save(o,"c",b);
        assertEquals(first,memory.save(o,"c",b));
        var latest=memory.save(o,"c",explicit("near second",UUID.randomUUID().toString()));
        assertThrows(IllegalArgumentException.class,()->memory.save(o,"c",b));
        assertEquals(latest,memory.list(o,"c").get(0));
    }
    @Test void threeShortPinnedFactsAreTheRecallLimit(){
        String o=owner();when(context.getBean(FocusCloudEmbedding.class).embed(anyString())).thenThrow(new IllegalStateException("offline"));
        for(int i=0;i<4;i++)save(o,"pinned short "+i,"PINNED",null);
        var result=retrieve(o,"synthetic-entity 기억");assertEquals(3,mapper.valueToTree(result).path("pinnedHits").asInt());assertTrue(result.truncated());
    }
    @Test void configuredNoteTtlUsesRecordedTimeAndKeepsExpiredRow(){
        ReflectionTestUtils.setField(memory,"noteTtlHours",1L);String o=owner();var fact=save(o,"note fact","NOTE",null);
        mutate(fact.sourceId(),r->{assertEquals(3600,java.time.Duration.between(r.getRecordedAt(),r.getValidTo()).toSeconds());
            r.setRecordedAt(Instant.now().minusSeconds(3601));});
        assertTrue(retrieve(o).evidence().isEmpty());assertEquals(1,memory.list(o,"c").size());
    }
    @Test void belowThresholdAndOtherScopeStayDistinct(){
        String a=owner(),b=owner();var first=save(a,"base fact",null,null);
        assertNotEquals(first.sourceId(),save(a,"below fact",null,null).sourceId());
        assertNotEquals(first.sourceId(),save(b,"near fact",null,null).sourceId());assertEquals(2,memory.list(a,"c").size());
    }
    @Test void offlineNormalizedExactDuplicateReusesSource(){
        when(context.getBean(FocusCloudEmbedding.class).embed(anyString())).thenThrow(new IllegalStateException("offline"));
        String o=owner();var first=save(o,"Same   FACT",null,null);var next=save(o," same fact ",null,null);
        assertEquals(first.sourceId(),next.sourceId());assertEquals(2,next.revision());
    }
    @Test void sameEntityNewerEventWinsDespiteSlightlyLowerSimilarity(){
        String o=owner();ReflectionTestUtils.setField(memory,"dedupeThreshold",1.0);
        var recent=save(o,"newer conflict",null,Instant.now());var old=save(o,"older conflict",null,Instant.now().minusSeconds(86400*90));
        var result=retrieve(o);assertEquals(recent.sourceId(),result.evidence().get(0).sourceId());
        assertTrue(result.evidence().stream().anyMatch(e->e.sourceId().equals(old.sourceId())));
    }
    @Test void noteHasFutureValidityAndExpiresWithoutDeletion(){
        String o=owner();var f=save(o,"note temporary","NOTE",null);
        assertEquals(1,retrieve(o).evidence().size());
        mutate(f.sourceId(),r->{assertNotNull(r.getValidTo());r.setValidTo(Instant.now().minusSeconds(1));});
        assertTrue(retrieve(o).evidence().isEmpty());assertEquals(1,memory.list(o,"c").size());
    }
    @Test void legacyNullTierReadsAsLogAndInvalidTierRejected(){
        String o=owner();var f=save(o,"legacy fact",null,null);
        assertEquals("LOG",mapper.valueToTree(f).path("tier").asText());
        assertThrows(IllegalArgumentException.class,()->save(o,"bad tier","PUBLIC",null));
    }
    @Test void cloudFirstNeverTouchesLocalAndOldFingerprintIsExcluded(){
        String o=owner();ReflectionTestUtils.setField(memory,"localEnabled",true);var f=save(o,"base fact",null,null);
        mutate(f.sourceId(),r->r.setEmbeddingFingerprint("old-space|fixture|3"));
        assertEquals(0,retrieve(o).vectorHits());verify(context.getBean(OllamaEmbeddingModel.class),never()).embedPrivate(anyString());
    }
    @Test void localThenCloudFailureStoresAndRetrievesCloudSpace(){
        String o=UUID.randomUUID().toString();
        history.settings(o,"c",0,FocusMemoryContractTest.settings(true,true,new NovaFocusSettings.Memory(null,null,null,NovaFocusSettings.Memory.EmbeddingPrefer.LOCAL_THEN_CLOUD,null)));
        ReflectionTestUtils.setField(memory,"localEnabled",true);save(o,"base fact",null,null);
        assertEquals("SCOPED_VECTOR",retrieve(o).retrievalMode());verify(context.getBean(OllamaEmbeddingModel.class),times(1)).embedPrivate(anyString());
    }
    @Test void scopeRevisionAndConsentRemainBlocking(){
        String o=owner();var stale=memory.scope(o,"c");save(o,"base fact",null,null);
        assertEquals(FocusMemoryService.Status.BLOCKED_SCOPE,memory.retrieve(stale,"question",()->true).status());
        history.settings(o,"c",1,FocusMemoryContractTest.settings(false,false));
        assertThrows(IllegalArgumentException.class,()->save(o,"new fact",null,null));
    }
    @Test void capacityDoesNotPreventDuplicateRevisionAndBoundsEvidence(){
        String o=owner();var first=save(o,"base fact",null,null);
        var em=context.getBean(EntityManagerFactory.class).createEntityManager();
        try{em.getTransaction().begin();for(int i=0;i<255;i++){
            var f=new FocusMemoryFact();String source=UUID.randomUUID().toString();
            f.setId("fixture:"+source);f.setSourceId(source);f.setScopeId(memory.scope(o,"c").namespace());f.setRevision(1);f.setCurrentRevision(true);
            f.setConsentRevision(1);f.setText("different-"+i);f.setEntitiesJson("[]");f.setAssertionType("USER_REPORTED");
            f.setEventTime(Instant.now());f.setRecordedAt(Instant.now());em.persist(f);
        }em.getTransaction().commit();}finally{em.close();}
        assertEquals(first.sourceId(),save(o,"near fact",null,null).sourceId());
        assertThrows(IllegalStateException.class,()->save(o,"pinned orthogonal fact",null,null));
        assertTrue(retrieve(o).evidenceBytes()<=3072);
    }
    @Test void serializedEvidenceBytesAndDeadlineAreEnforced(){
        String o=UUID.randomUUID().toString();history.settings(o,"c",0,FocusMemoryContractTest.settings(true,true,new NovaFocusSettings.Memory(null,null,8,null,null)));
        var cloud=context.getBean(FocusCloudEmbedding.class);when(cloud.embed(anyString())).thenThrow(new IllegalStateException("offline"));
        for(int i=0;i<8;i++)save(o,"long-"+i+" "+"x".repeat(1000),null,null);
        var bounded=memory.retrieve(memory.scope(o,"c"),"synthetic-entity",()->true);
        assertTrue(bounded.truncated());assertTrue(bounded.evidence().size()<8);assertTrue(bounded.evidenceBytes()<=3072);
        String timed=owner();doReturn(Embedding.from(new float[]{1,0,0})).when(cloud).embed(anyString());save(timed,"timed fact",null,null);
        when(cloud.embed("unrelated question")).thenAnswer(a->{Thread.sleep(5100);return Embedding.from(new float[]{1,0,0});});
        assertEquals(FocusMemoryService.Status.TIMED_OUT,retrieve(timed).status());
    }

    // NEW_PINNED_POLICY: priority among relevant candidates, never a relevance exemption.
    private void relevanceVectors(){
        when(context.getBean(FocusCloudEmbedding.class).embed(anyString())).thenAnswer(a->{String text=a.getArgument(0);
            return Embedding.from(text.startsWith("pin fixture")?new float[]{0,0,1}:text.startsWith("log fixture")?new float[]{1,0,0}:new float[]{0,1,0});});
    }
    private FocusMemoryService.Fact relevanceFact(String o,String text,String tier,String... entities){
        var node=(com.fasterxml.jackson.databind.node.ObjectNode)mapper.valueToTree(edit(text,tier,null));
        var terms=node.putArray("entities");Arrays.stream(entities).forEach(terms::add);
        try{return memory.save(o,"c",mapper.treeToValue(node,FocusMemoryService.Edit.class));}catch(Exception e){throw new AssertionError(e);}
    }
    @Test void exactEnglishAndKoreanEntitiesWithParticlesReuseRelevantPinAndLog(){
        relevanceVectors();String o=owner();var pin=relevanceFact(o,"pin fixture Soniox","PINNED","soniox","소닉스");
        var log=relevanceFact(o,"log fixture Soniox","LOG","soniox","소닉스");
        for(String query:List.of("Soniox API 설정","Soniox를 설명해 주세요","소닉스는 어떤 도구인가","소닉스에서 쓸 설정","소닉스의 관련 설정")){
            var r=retrieve(o,query);assertEquals(2,r.evidence().size(),query);assertEquals(pin.sourceId(),r.evidence().get(0).sourceId());
            assertEquals(log.sourceId(),r.evidence().get(1).sourceId());assertEquals(1,r.pinnedHits());assertEquals(0,r.vectorHits());assertEquals(0,r.graphHits());
        }
    }
    @Test void partialWordsAndShortAsrHomophonesNeverInjectUnrelatedPinnedOrLog(){
        relevanceVectors();String o=owner();relevanceFact(o,"pin fixture Soniox","PINNED","soniox","소닉스");
        relevanceFact(o,"log fixture Soniox","LOG","soniox","소닉스");
        var before=memory.list(o,"c");long revision=memory.scope(o,"c").indexRevision();
        for(String query:List.of("preSonioxAdapter 설정","SonioxSDK 설정","소닉스톤 이야기","소니 이야기","소닉 이야기","현재 주제는 원예입니다")){
            var r=retrieve(o,query);assertTrue(r.evidence().isEmpty(),query);assertEquals(0,r.pinnedHits());assertEquals(0,r.vectorHits());
            assertEquals(FocusMemoryService.Status.OK,r.status());
        }
        assertEquals(before,memory.list(o,"c"));assertEquals(revision,memory.scope(o,"c").indexRevision());
    }
    @Test void unrelatedPinCannotCrossOwnersOrMutateSavedMemory(){
        relevanceVectors();String a=owner(),b=owner();var own=relevanceFact(a,"pin fixture Atlas","PINNED","atlas");
        var alien=relevanceFact(b,"pin fixture Soniox","PINNED","soniox","소닉스");
        var beforeA=memory.list(a,"c");var beforeB=memory.list(b,"c");
        long revisionA=memory.scope(a,"c").indexRevision(),revisionB=memory.scope(b,"c").indexRevision();
        assertTrue(retrieve(a,"Soniox API").evidence().isEmpty());
        var result=retrieve(b,"Soniox API");assertEquals(List.of(alien.sourceId()),result.evidence().stream().map(MemoryEvidence::sourceId).toList());
        assertFalse(result.evidence().stream().anyMatch(e->own.sourceId().equals(e.sourceId())));
        assertEquals(beforeA,memory.list(a,"c"));assertEquals(beforeB,memory.list(b,"c"));
        assertEquals(revisionA,memory.scope(a,"c").indexRevision());assertEquals(revisionB,memory.scope(b,"c").indexRevision());
    }
    @Test void currentExplicitQuestionIsPassedUnchangedAndAbsentMemoryIsNormal(){
        relevanceVectors();String o=owner();var empty=retrieve(o,"Soniox 프로젝트의 현재 이름은 새이름입니다");
        assertTrue(empty.evidence().isEmpty());assertEquals(FocusMemoryService.Status.NO_AUTHORIZED_MEMORY,empty.status());
        relevanceFact(o,"pin fixture old selected fact","PINNED","soniox");var cloud=context.getBean(FocusCloudEmbedding.class);clearInvocations(cloud);
        String query="Soniox 프로젝트의 현재 이름은 새이름입니다";var result=retrieve(o,query);
        verify(cloud,times(1)).embed(query);assertEquals(1,result.evidence().size());
        assertEquals(0,result.vectorHits());assertEquals(0,result.graphHits());
    }

    @Test void decomposedHangulAndIdentifierBoundariesPreserveExactEntityRecall(){
        relevanceVectors();String o=owner();var fact=relevanceFact(o,"pin fixture unicode","PINNED","soniox","소닉스");
        for(String query:List.of(java.text.Normalizer.normalize("소닉스는 설정",java.text.Normalizer.Form.NFD),
                java.text.Normalizer.normalize("소닉스의 설정",java.text.Normalizer.Form.NFD),"SONIOX API","Soniox를 설명")){
            var result=retrieve(o,query);assertEquals(List.of(fact.sourceId()),result.evidence().stream().map(MemoryEvidence::sourceId).toList());
            assertEquals(0,result.vectorHits());assertEquals(1,result.pinnedHits());
        }
        for(String query:List.of("SONIOX_ADAPTER","preSONIOX","소닉스톤",java.text.Normalizer.normalize("소닉스톤",java.text.Normalizer.Form.NFD)))
            assertTrue(retrieve(o,query).evidence().isEmpty(),query);
        verify(context.getBean(OllamaEmbeddingModel.class),never()).embedPrivate(anyString());
    }
}
