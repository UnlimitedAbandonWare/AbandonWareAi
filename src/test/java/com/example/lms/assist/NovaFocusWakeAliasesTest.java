package com.example.lms.assist;

import com.example.lms.service.ChatHistoryService;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.persistence.EntityManagerFactory;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.function.Executable;
import org.springframework.context.annotation.*;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.orm.jpa.*;
import org.springframework.orm.jpa.support.PersistenceAnnotationBeanPostProcessor;
import org.springframework.orm.jpa.vendor.HibernateJpaVendorAdapter;
import javax.sql.DataSource;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** wakeAliases: wakeWord와 동일한 text-only 경로·동일 Unicode 경계 규칙의 별칭 목록(최대 8개). */
class NovaFocusWakeAliasesTest {
    static final ObjectMapper mapper=new ObjectMapper().configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES,false);

    static NovaFocusSettings settings(String... aliases) throws Exception {
        var d=NovaFocusSettings.defaults();
        var node=(ObjectNode)mapper.valueToTree(new NovaFocusSettings(true,d.wakeWord(),1200,20000,12000,d.presentation(),false,false));
        if(aliases!=null){var arr=node.putArray("wakeAliases");for(var a:aliases)arr.add(a);}
        return mapper.treeToValue(node,NovaFocusSettings.class);
    }
    static NovaFocusState state(String... aliases) throws Exception {return new NovaFocusState("server",settings(aliases));}
    static ConversateQuestionPolicy.Utterance u(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,0,true,text);}
    static void assertAliasError(Executable x){var t=assertThrows(Throwable.class,x);for(var e=t;e!=null;e=e.getCause())if("invalid_nova_wake_aliases".equals(e.getMessage()))return;fail("expected invalid_nova_wake_aliases, got "+t);}

    // (a) 별칭 "노바야"가 wakeWord와 같은 text-only 경로로 포커스를 연다
    @Test void aliasOpensTextFocusLikeWakeWord() throws Exception {
        var s=state("노바야");
        assertTrue(s.input(u("a","노바야 지금 내용을 정리해줘"),0));
        assertTrue(s.active());assertEquals("NOVA",s.diagnostics().get("wakeKind"));
        var r=s.tick(1200);assertNotNull(r);assertEquals("지금 내용을 정리해줘",r.question());
        assertNull(r.imageBase64());assertNull(s.pendingCommand(1200,1));
    }
    // (b) 경계 규칙 — 긴 단어 안의 "노바야"는 매치하지 않는다
    @Test void aliasInsideLongerWordRejected() throws Exception {
        var s=state("노바야");
        assertFalse(s.input(u("a","슈퍼노바야 뭐야"),0));assertFalse(s.active());
    }
    // (c) 9개 / 17자 / exitWord·cameraAlias 충돌은 invalid_nova_wake_aliases
    @Test void nineAliasesRejected(){assertAliasError(()->state("a1","a2","a3","a4","a5","a6","a7","a8","a9"));}
    @Test void seventeenCharAliasRejected(){assertAliasError(()->state("가".repeat(17)));}
    @Test void aliasCollidingWithExitWordRejected(){assertAliasError(()->state("클린"));}
    @Test void aliasCollidingWithWakeWordRejected(){assertAliasError(()->state("노바"));}
    @Test void aliasCollidingWithCameraAliasRejected() throws Exception {
        var d=NovaFocusSettings.defaults();
        var node=(ObjectNode)mapper.valueToTree(new NovaFocusSettings(true,d.wakeWord(),1200,20000,12000,d.presentation(),false,false));
        node.putArray("cameraAliases").add("사진봇");node.putArray("wakeAliases").add("사진봇");
        var value=mapper.treeToValue(node,NovaFocusSettings.class);
        assertAliasError(()->new NovaFocusState("server",value));
    }
    // (d) 업데이트에서 wakeAliases=null이면 저장 목록을 유지한다
    @Test void nullWakeAliasesOnUpdatePreservesStoredList() throws Exception {
        String owner=UUID.randomUUID().toString(),channel="wake-aliases";var json=new ObjectMapper();
        var node=(ObjectNode)mapper.valueToTree(store.settings(owner,channel).settings());
        node.putArray("wakeAliases").add("노바야");
        store.settings(owner,channel,0,mapper.treeToValue(node,NovaFocusSettings.class));
        node.remove("wakeAliases");
        var kept=store.settings(owner,channel,1,mapper.treeToValue(node,NovaFocusSettings.class)).settings();
        assertEquals(mapper.valueToTree(List.of("노바야")),json.valueToTree(kept).path("wakeAliases"));
    }
    // (e) 기존 생성자 시그니처는 그대로 컴파일·동작한다(새 필드는 끝에 null 위임)
    @Test void legacyConstructorsStillCompile(){var d=NovaFocusSettings.defaults();
        assertNotNull(new NovaFocusSettings(true,d.wakeWord(),1200,20000,8000,d.presentation(),false,false));
        assertNotNull(new NovaFocusSettings(true,d.wakeWord(),1200,20000,8000,d.presentation(),false,false,null,"데빈"));
        assertEquals("데빈",d.cameraWakeWordOrDefault());
    }

    static AnnotationConfigApplicationContext context;
    static NovaFocusHistoryService store;
    @Configuration static class Database {
        @Bean DataSource dataSource(){return new DriverManagerDataSource("jdbc:h2:mem:nova_focus_aliases;MODE=MySQL;DB_CLOSE_DELAY=-1","sa","");}
        @Bean LocalContainerEntityManagerFactoryBean entityManagerFactory(DataSource ds){
            var f=new LocalContainerEntityManagerFactoryBean();f.setDataSource(ds);
            f.setPackagesToScan("com.example.lms");f.setJpaVendorAdapter(new HibernateJpaVendorAdapter());
            f.setJpaPropertyMap(Map.of("hibernate.hbm2ddl.auto","create-drop","hibernate.show_sql","false"));
            return f;
        }
        @Bean static PersistenceAnnotationBeanPostProcessor persistence(){return new PersistenceAnnotationBeanPostProcessor();}
        @Bean JpaTransactionManager transactionManager(EntityManagerFactory emf){return new JpaTransactionManager(emf);}
        @Bean NovaFocusHistoryService store(JpaTransactionManager tx){var h=mock(ChatHistoryService.class);
            when(h.getRollingSummary(anyLong())).thenReturn(Optional.of("bounded summary"));
            return new NovaFocusHistoryService(tx,new ObjectMapper(),h);}
    }
    @BeforeAll static void start(){context=new AnnotationConfigApplicationContext(Database.class);store=context.getBean(NovaFocusHistoryService.class);}
    @AfterAll static void stop(){if(context!=null)context.close();}
}
