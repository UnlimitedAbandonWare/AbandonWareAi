package com.example.lms.vector;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.store.embedding.*;
import dev.langchain4j.store.embedding.filter.Filter;
import dev.langchain4j.store.embedding.filter.comparison.IsEqualTo;
import dev.langchain4j.store.embedding.filter.logical.And;
import dev.langchain4j.store.embedding.filter.logical.Or;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Proxy;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;

class FederatedEmbeddingStoreDedupIdentityTest {
    @AfterEach void clearTrace(){TraceStore.clear();}

    @Test void differentTextsWithSameLegacyHashRemainSeparateAndOrdered()throws Exception {
        Row high=new Row("high","Policy code Aa","handbook","https://example.invalid/policy/a",.92);
        Row low=new Row("low","Policy code BB","handbook","https://example.invalid/policy/b",.81);
        check(!high.text().equals(low.text())&&Objects.hash(high.text(),high.source())==Objects.hash(low.text(),low.source()),"ordinary distinct text pairs exercise a real legacy hash collision");
        try(Fixture f=new Fixture(high,low)) {
            var out=f.retrieve();System.out.println("IDENTITY textCollision returned="+out.size());
            check(out.size()==2,"distinct matching texts must not lose lower-ranked evidence because their 32-bit hashes collide");
            assertRow(out.get(0),high);assertRow(out.get(1),low);f.assertFilterBoundary();
        }
    }
    @Test void differentSourcesWithSameLegacyHashRetainBothCitations()throws Exception {
        Row high=new Row("source-high","Retention is 30 days.","document:Aa","https://example.invalid/source/a",.92);
        Row low=new Row("source-low","Retention is 30 days.","document:BB","https://example.invalid/source/b",.81);
        check(!high.source().equals(low.source())&&Objects.hash(high.text(),high.source())==Objects.hash(low.text(),low.source()),"distinct source pairs exercise a real legacy hash collision");
        try(Fixture f=new Fixture(high,low)) {
            var out=f.retrieve();System.out.println("IDENTITY sourceCollision returned="+out.size());
            check(out.size()==2,"different sources with matching text remain two cited results despite a legacy hash collision");
            assertRow(out.get(0),high);assertRow(out.get(1),low);f.assertFilterBoundary();
        }
    }
    @Test void equalTextAndSourceStillDeduplicateToBestMatch()throws Exception {
        Row high=new Row("best","One unchanged document.","handbook","https://example.invalid/duplicate",.92);
        Row low=new Row("less","One unchanged document.","handbook","https://example.invalid/duplicate",.81);
        try(Fixture f=new Fixture(high,low)) {
            var out=f.retrieve();check(out.size()==1,"equal full text/source pairs still deduplicate");
            assertRow(out.get(0),high);f.assertFilterBoundary();
        }
    }

    private record Row(String id,String text,String source,String url,double score){}
    private static final class Fixture implements AutoCloseable {
        final FederatedEmbeddingStore federation;
        final LangChainRAGService rag;
        final List<Filter> seen=new CopyOnWriteArrayList<>();
        @SuppressWarnings("unchecked") Fixture(Row... rows)throws Exception {
            var fp=new EmbeddingFingerprint();set(fp,"provider","fixture");set(fp,"model","synthetic");set(fp,"dimensions",2);set(fp,"normalization","NONE");
            List<FederatedEmbeddingStore.NamedStore> stores=new ArrayList<>();
            for(int i=0;i<rows.length;i++) {
                Row row=rows[i];String name="store"+i;
                EmbeddingStore<TextSegment> leaf=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(p,m,a)->{
                    if(m.getDeclaringClass()==Object.class)return switch(m.getName()){case "hashCode"->System.identityHashCode(p);case "equals"->p==a[0];case "toString"->name;default->throw new AssertionError();};
                    check(m.getName().equals("search"),"focused search only");var request=(EmbeddingSearchRequest)a[0];
                    check(request.maxResults()>0&&hasSid(request.filter()),"RAG passes session filter to every selected store");seen.add(request.filter());
                    if(row.score()<request.minScore())return new EmbeddingSearchResult<TextSegment>(List.of());
                    var metadata=Metadata.from(Map.of("sid","101","doc_type","KB","source",row.source(),"url",row.url(),"title",row.id(),EmbeddingFingerprint.META_EMB_FP,fp.fingerprint()));
                    return new EmbeddingSearchResult<TextSegment>(List.of(new EmbeddingMatch<>(row.score(),row.id(),null,TextSegment.from(row.text(),metadata))));
                });
                stores.add(new FederatedEmbeddingStore.NamedStore(name,new FingerprintAwareEmbeddingStore(leaf,fp)));
            }
            federation=new FederatedEmbeddingStore(stores,new TopicRoutingSettings(Map.of(),1),5000,2);
            EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(p,m,a)->{if(m.getName().equals("embed"))return Response.from(Embedding.from(new float[]{1f,.5f}));throw new UnsupportedOperationException("focused embed");});
            rag=new LangChainRAGService(model,federation);set(rag,"docTypeFilterEnabled",false);set(rag,"scopeFilterEnabled",false);set(rag,"vectorParallelEnabled",true);set(rag,"vectorBudgetMs",800L);set(rag,"vectorZeroDedupMs",30000L);
        }
        List<Content> retrieve(){return rag.asContentRetriever("identity-local").retrieve(QueryUtils.buildQuery("synthetic identity query","101",List.of(),Map.of("vecBudgetMs",3000)));}
        void assertFilterBoundary(){check(seen.size()==2&&seen.get(0)==seen.get(1)&&hasSid(seen.get(0)),"same original SID-bound filter reaches both actual child requests");}
        public void close()throws Exception{var method=LangChainRAGService.class.getDeclaredMethod("shutdownVectorBudgetExecutor");method.setAccessible(true);method.invoke(rag);federation.shutdownPool();}
    }
    private static boolean hasSid(Filter filter){if(filter instanceof IsEqualTo eq)return "sid".equals(eq.key())&&"101".equals(String.valueOf(eq.comparisonValue()));if(filter instanceof And and)return hasSid(and.left())||hasSid(and.right());if(filter instanceof Or or)return hasSid(or.left())||hasSid(or.right());return false;}
    private static void assertRow(Content content,Row expected){var segment=content.textSegment();var meta=segment.metadata();check(expected.text().equals(segment.text())&&expected.source().equals(meta.getString("source"))&&expected.url().equals(meta.getString("url"))&&expected.id().equals(meta.getString("title"))&&"101".equals(meta.getString("sid")),"text, source, citation metadata and score order are preserved");}
    private static void set(Object target,String name,Object value)throws Exception{var field=target.getClass().getDeclaredField(name);field.setAccessible(true);field.set(target,value);}
    private static void check(boolean ok,String message){if(!ok)throw new AssertionError(message);}
}
