package com.example.lms.service.subject;

import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.util.QueryTypeHeuristics;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class SubjectResolverFollowUpTest {

    @Test
    void stripsParticlesAndSkipsQuestionStopwordsInHeuristicGuess() {
        KnowledgeBaseService kb = mock(KnowledgeBaseService.class);
        when(kb.listEntityNames(any(), any())).thenReturn(Set.of());
        SubjectResolver resolver = new SubjectResolver(kb);

        assertEquals("원신", resolver.resolve("원신에서 베스나는 누구냐?", null).orElse(""));
        assertEquals("국민취업지원제도", resolver.resolve("국민취업지원제도의 신청 자격은?", null).orElse(""));
        assertEquals("RTX", resolver.resolve("RTX를 3080과 비교해줘", null).orElse(""));
        // Bare synergy follow-up without history should not pick noise token "조화가"
        assertTrue(resolver.resolve("조화가 좋은 캐릭터는 누구냐?", null).isEmpty());
    }

    @Test
    void historyAwareResolveRecoversTopicForMultiTurnFollowUps() {
        KnowledgeBaseService kb = mock(KnowledgeBaseService.class);
        when(kb.listEntityNames(any(), any())).thenReturn(Set.of());
        SubjectResolver resolver = new SubjectResolver(kb);

        assertEquals("원신", resolver.resolve(
                "조화가 좋은 캐릭터는 누구냐?",
                null,
                List.of("User: 원신에서 베스나는 누구냐?", "Assistant: 바람 한손검 캐릭터입니다.")).orElse(""));

        assertEquals("RTX 3090", resolver.resolve(
                "권장 파워 용량은?",
                null,
                List.of("User: RTX 3090 TDP는 몇 W야?")).orElse(""));
    }

    @Test
    void generalizesMultiWordSubjectsAndScopedPatternsAcrossDomains() {
        KnowledgeBaseService kb = mock(KnowledgeBaseService.class);
        when(kb.listEntityNames(any(), any())).thenReturn(Set.of());
        SubjectResolver resolver = new SubjectResolver(kb);

        assertEquals("Spring Boot AutoConfiguration",
                resolver.resolve("Spring Boot AutoConfiguration은 어떻게 동작해?", null).orElse(""));
        assertEquals("ConcurrentHashMap",
                resolver.resolve("`ConcurrentHashMap` 내부 구조 알려줘", null).orElse(""));

        List<String> springHistory = List.of(
                "User: Spring Boot AutoConfiguration은 어떻게 동작해?",
                "Assistant: **Spring Boot AutoConfiguration**은 `@Conditional`로 빈을 등록합니다. [W1][D1]"
        );
        for (String followUp : List.of(
                "자세히 말해봐.", "더 설명해줘", "예시는?", "원리가 뭐야",
                "장단점은?", "어떻게 써?", "Why?", "Tell me more")) {
            assertEquals("Spring Boot AutoConfiguration",
                    resolver.resolve(followUp, null, springHistory).orElse(""), followUp);
        }

        assertEquals("파이썬 GIL",
                resolver.resolve("그럼 파이썬 GIL은 뭐야?", null, springHistory).orElse(""));
        assertTrue(resolver.resolve("주제 바꿔서 설명해줘", null, springHistory).isEmpty());

        var springScoped = QueryTypeHeuristics.scopedEntityQuestion("Spring Boot에서 AutoConfiguration이 뭐야?");
        assertNotNull(springScoped);
        assertEquals("Spring Boot", springScoped.scope());
        assertEquals("AutoConfiguration", springScoped.name());

        var javaScoped = QueryTypeHeuristics.scopedEntityQuestion("자바에서 Virtual Thread가 뭔가요?");
        assertNotNull(javaScoped);
        assertEquals("자바", javaScoped.scope());
        assertEquals("Virtual Thread", javaScoped.name());

        var enScoped = QueryTypeHeuristics.scopedEntityQuestion("What is GIL in Python?");
        assertNotNull(enScoped);
        assertEquals("Python", enScoped.scope());
        assertEquals("GIL", enScoped.name());

        assertNull(QueryTypeHeuristics.scopedEntityQuestion("이 대화에서 그게 뭐야?"));
        assertNull(QueryTypeHeuristics.scopedEntityQuestion("What is the weather in Seoul?"));
        assertNull(QueryTypeHeuristics.scopedEntityQuestion("원신에서 베스나와 스커크가 누구야?"));
    }

    @Test
    void typedExternalDefinitionsKeepTheSameSubjectWhenRequestingDetails() {
        assertEquals(new QueryTypeHeuristics.ScopedEntity("별의 시대", "세라"),
                QueryTypeHeuristics.scopedEntityQuestion(
                        "별의 시대에서 세라는 어떤 캐릭터야? 등급, 원소, 무기와 전투 역할이 궁금해."));
        assertEquals(new QueryTypeHeuristics.ScopedEntity("Python", "free-threading"),
                QueryTypeHeuristics.scopedEntityQuestion(
                        "Python에서 free-threading은 어떤 기능이야? 기본 동작과 제약이 궁금해."));
        for (String query : List.of("이 대화에서 소라는 어떤 인물이야? 역할이 궁금해.",
                "사내 인사 시스템에서 소라는 어떤 인물이야? 역할이 궁금해.",
                "사내위키에서 소라는 어떤 인물이야? 역할이 궁금해.",
                "우리 회사에서 소라는 어떤 인물이야? 역할이 궁금해.",
                "우리회사에서 소라는 어떤 인물이야? 역할이 궁금해.",
                "별의 시대에서 세라는 어떤 캐릭터야? 검색하지 말아줘.",
                "별의 시대에서 세라는 어떤 캐릭터야? 검색 없이 역할이 궁금해.",
                "별의 시대에서 세라는 어떤 캐릭터야? 역할과 오늘 서울 날씨가 궁금해.",
                "별의 시대에서 세라는 어떤 캐릭터야? 다른 주제로 비용이 궁금해.",
                "별의 시대에서 세라는 어떤 캐릭터야? 첨부 파일에서 무기를 알려줘.",
                "별의 시대에서 세라와 하나는 어떤 캐릭터야? 등급이 궁금해.")) {
            assertNull(QueryTypeHeuristics.scopedEntityQuestion(query), query);
        }
    }
}
