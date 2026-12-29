package com.example.lms.service;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.service.subject.SubjectResolver;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatWorkflowPriorWebEvidenceTest {

    @org.junit.jupiter.api.Test
    void permitsOneVerifiedNormativeSourceOnlyForAnEligibleElaboration() {
        String locator = "https://openjdk.org/jeps/395";
        var document = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                "A normative original body", dev.langchain4j.data.document.Metadata.from(
                        java.util.Map.of("url", locator, "kind", "WEB"))));
        var item = new com.example.lms.dto.RagEvidenceMetadata("W1", "WEB", null, locator, null, null, null, null, null, null);
        var source = ChatWorkflow.markVerifiedNormativeSources(java.util.List.of(document), java.util.List.of(item),
                "Records have compact constructors. [W1](" + locator + ")");
        var followUp = new com.example.lms.dto.ChatRequestDto();
        followUp.setMessage("더 자세히 말해줘봐.");
        followUp.setUseWebSearch(true);
        followUp.setSearchMode(com.example.lms.gptsearch.dto.SearchMode.AUTO);
        followUp.setExecutionMode(com.example.lms.domain.enums.ExecutionMode.AUTO);
        followUp.setMemoryMode("FULL");
        org.junit.jupiter.api.Assertions.assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(source, followUp));
        org.junit.jupiter.api.Assertions.assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(java.util.List.of(document), followUp));
        var other = ChatWorkflow.markVerifiedNormativeSources(java.util.List.of(document), java.util.List.of(item),
                "Unsupported. [W2](" + locator + ")");
        org.junit.jupiter.api.Assertions.assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(other, followUp));
        followUp.setMessage("Oracle Java SE 25 언어 명세를 새로 검색해줘.");
        org.junit.jupiter.api.Assertions.assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(source, followUp));
    }

    private static final String FOLLOW_UP = "자세히 말해줘봐";

    @Test
    void acceptsExplicitLocalRecapsWithSearchDisabled() {
        for (String message : List.of(
                "웹 검색하지 말고 아까 확인한 두 공식 원문과 사실을 다시 정리해 줘.",
                "외부 검색 없이 앞에서 확인한 두 공식 자료를 비교해 줘.",
                "추가 검색 없이 이전 답변을 다시 설명해 줘.",
                "웹 검색하지 말고 저세히 말해봐.")) {
            assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(message)
                    .useWebSearch(false).searchMode(SearchMode.OFF).build()), message);
        }
    }

    @Test
    void localRecapDoesNotAdmitNewFactsOrCrossExplicitBoundaries() {
        String recap = "웹 검색하지 말고 아까 확인한 두 공식 원문과 사실을 다시 정리해 줘.";
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(recap).memoryMode("EPHEMERAL").build()));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(recap).attachmentIds(List.of("owned-only")).build()));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(recap).searchMode(SearchMode.FORCE_DEEP).build()));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(recap + " 다른 회사의 최신 매출도 알려 줘.").build()));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request("웹 검색하지 말고 새 회사의 매출을 알려 줘.").build()));
    }

    @Test
    void acceptsPureElaborationAndExistingPriorSourceComparison() {
        for (String message : List.of(FOLLOW_UP, "자세히 말해봐.", "설명해 봐", "구체적으로 알려 봐",
                " 좀 더 자세히 설명해 주세요. ", "더 좀 자세히 설명해 줘", "Tell me more.", "좀 더",
                "앞의 두 공식 자료를 비교해줘")) {
            assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(message).build()), message);
        }
    }

    @Test
    void misspelledElaborationUsesTheSameDepthAndPriorEvidenceBoundary() {
        var verbosity = new com.example.lms.service.verbosity.VerbosityDetector();
        for (String message : List.of("자세히 말해봐.", "저세히 말해봐.", "좀 더 저세히 설명해 주세요.")) {
            assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(message).build()), message);
            assertEquals("deep", verbosity.detect(message, "brief").hint(), message);
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(message).searchMode(SearchMode.OFF).build()));
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(message).memoryMode("EPHEMERAL").build()));
        }
        for (String message : List.of("“저세히”라는 이름의 뜻", "저세히", "주제 바꿔서 저세히 말해봐.",
                "저세히 말해봐. 그리고 최신 소식도 알려줘.")) {
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(message).build()), message);
            assertEquals("standard", verbosity.detect(message).hint(), message);
        }
        assertEquals("brief", verbosity.detect("자세히 말하지 말고 한 줄만", "deep").hint());
        assertEquals("standard", verbosity.detect("말해봐.").hint());
    }

    @Test
    void rejectsNewTopicsFreshnessAndMixedRequests() {
        for (String message : List.of("원신에 스커크가 뭐냐?", "스커크의 최신 정보를 자세히 말해줘봐",
                "자세히 말해줘봐. 그리고 최신 소식도 알려줘", "다른 캐릭터도 자세히 말해줘봐",
                "무기는?", "그건 왜?", "HTTP 429를 자세히 설명해 봐")) {
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(message).build()), message);
        }
    }

    @Test
    void explicitSubjectCorrectionTakesPrecedenceOverPriorAttributeReuse() {
        var prior = List.of(webPassage("https://example.org/redis", "Redis 성능은 트래픽에 따라 달라집니다."));
        var sameSubject = request("그럼 성능은?").build();
        var correction = request("그럼 Redis 말고 PostgreSQL 성능은?").build();

        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(sameSubject));
        assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(prior, sameSubject));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(correction));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(prior, correction));
    }

    @Test
    void currentAttributeRequiresFreshEvidenceEvenWhenThePreviousPriceIsCitable() {
        var price = webPassage("https://example.org/model", "The model price is $299.");
        for (String current : List.of("아까 검색한 모델의 최신 가격은?", "앞서 검색한 모델의 최신 가격을 알려줘.")) {
            var renewed = request(current).build();
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(renewed), current);
            assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(price), renewed), current);
        }
        var battery = webPassage("https://example.org/model", "The battery capacity is 5000 mAh.");
        var stable = request("아까 검색한 모델의 배터리 용량은?").build();
        assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(List.of(battery), stable));
    }

    @Test
    void admitsOnlyAWholeTurnRecapWithItsEarlierSource() {
        String recap = "방금 답변의 버전과 그 근거를 한 문장으로 다시 설명해 줘. "
                + "방금 참고한 원문 링크도 같이 적어 줘. 같은 질문이니 이미 확인한 근거를 활용해 줘.";
        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(recap).build()));
        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(recap).searchMode(SearchMode.FORCE_LIGHT).build()));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(recap + " 최신 소식도 검색해 줘.").build()));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(recap).memoryMode("EPHEMERAL").build()));
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(recap).attachmentIds(List.of("owned-doc")).build()));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(webPassage("https://example.org/first", "First")),
                request(recap).build()));
    }

    @Test
    void reusesTheSingleVerifiedPassageForAnExactRecapButNotForAComparison() {
        String url = "https://docs.oracle.com/javase/specs/jls/se21/html/jls-8.html";
        var passage = webPassage(url, "A compact constructor may not contain a return statement.");
        var citation = new com.example.lms.dto.RagEvidenceMetadata("W1", "WEB", null, url,
                null, null, null, null, null, null);
        var verified = ChatWorkflow.markVerifiedNormativeSources(List.of(passage), List.of(citation),
                "A compact constructor cannot contain a return statement. [W1](" + url + ")");
        var recap = request("방금 답변의 내용과 그 근거를 한 문장으로 다시 설명해 줘. "
                + "방금 인용한 원문 링크도 같이 알려 줘.").build();

        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(recap));
        assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(verified, recap));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(passage), recap));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(verified,
                request("앞의 두 공식 자료를 비교해줘").build()));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(verified,
                request(recap.getMessage() + " 지금 다시 검색해 줘.").build()));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(verified,
                request(recap.getMessage()).searchMode(SearchMode.OFF).build()));
    }

    @Test
    void singleVerifiedMethodFollowsOnlyTheSameSourceAcrossScopedRequests() {
        String url = "https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/stream/Stream.html";
        String original = "Java 17 Stream.toList()의 반환값은 수정 가능한지 공식 문서로 확인해 줘.";
        String local = "검색 없이 방금 답변의 근거를 다시 설명해 줘. 같은 출처도 알려 줘.";
        String detail = "이어서 공식 자료도 확인해 줘. null 원소 처리와 순서에 관해서만 알려 줘.";
        String passage = "The returned List is unmodifiable. In encounter order if one exists.";
        var citation = new com.example.lms.dto.RagEvidenceMetadata("W1", "WEB", null, url,
                null, null, null, null, null, null);
        var verified = ChatWorkflow.markVerifiedNormativeSources(List.of(webPassage(url, passage)),
                List.of(citation), "수정할 수 없습니다. [W1](" + url + ")");
        var passages = java.util.Map.of("W1", new com.example.lms.service.verification.ClaimVerifierService.WebPassage(url, passage));
        var first = new ChatHistoryService.RecentHistoryTurn(4L, "user", original, 0);
        var second = new ChatHistoryService.RecentHistoryTurn(6L, "user", local, 1);
        var third = new ChatHistoryService.RecentHistoryTurn(8L, "user", detail, 2);
        for (String query : List.of(local, detail, "그 문서에서 반환값의 타입만 더 설명해 줘.",
                "그럼 null이나 순서에 대해서도 알려줘.", "그러면 반환값의 순서는 보장돼?",
                "그 메서드 설명에서 요소의 순서와 반환 리스트의 구현 타입에 대해 보장하는 것만 같은 공식 출처로 알려 줘.",
                "그 함수의 반환값에 관해 앞서 본 자료를 바탕으로 설명해 주세요.",
                "같은 원문을 근거로 예외 조건만 정리해 줘.")) {
            assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(verified, request(query).build()), query);
            var current = new ChatHistoryService.RecentHistoryTurn(8L, "user", query, 2);
            assertEquals(query + "\n\nReferenced question: " + original, ChatWorkflow.retainedNormativeQuestion(
                    query, 8L, 4L, List.of(first, second, current), verified, passages));
        }
        assertEquals(detail + "\n\nReferenced question: " + original, ChatWorkflow.retainedNormativeQuestion(
                detail, 8L, 4L, List.of(first, second, third), verified, passages));
        String unversioned = "Java 공식 문서에서 Stream.toList()의 결과에 원소를 추가해도 되는지 출처와 함께 설명해 줘.";
        String properties = "그럼 null이나 순서에 대해서도 알려줘.";
        var history = List.of(new ChatHistoryService.RecentHistoryTurn(4L, "user", unversioned, 0),
                new ChatHistoryService.RecentHistoryTurn(6L, "user", properties, 1));
        String bound = ChatWorkflow.retainedNormativeQuestion(properties, 6L, 4L, history, verified, passages);
        assertNotNull(bound);
        assertTrue(com.example.lms.service.rag.extract.RequestedSourceUrl.verificationSource(bound).matches(url));
        String instruction = ChatWorkflow.retainedOfficialPromptQuestion(properties, bound != null);
        assertTrue(instruction.startsWith(properties));
        assertFalse(instruction.contains(unversioned));
        assertFalse(instruction.contains("two sources"));
        assertTrue(instruction.contains("each requested property") && instruction.contains("citation marker"));
        assertEquals(properties, ChatWorkflow.retainedOfficialPromptQuestion(properties, false));
        for (String query : List.of("다른 문서에서 가격을 찾아 줘.", "그 문서에서 Java 21 Map.put()만 설명해 줘.",
                "그럼 null과 최신 가격도 알려 줘.", "그러면 null 대신 다른 메서드도 비교해 줘.",
                "그 자료를 최신 버전으로 다시 검색해 줘.", "그 문서에서 https://example.org/만 설명해 줘.",
                "그 메서드와 다른 서비스의 요금도 같은 공식 출처로 알려 줘.",
                "그 함수 대신 새로운 라이브러리를 같은 출처로 알려 줘.",
                "같은 공식 출처로 Java 21의 Map.put 동작만 알려 줘.",
                "이 회사의 매출을 같은 출처로 알려 줘.",
                "그 메서드의 최신 변경점만 같은 자료로 설명해 줘.",
                "같은 원문을 근거로 다른 메서드와 비교해 줘.")) {
            assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(verified, request(query).build()), query);
        }
    }

    @Test
    void bindsTheRecapVerifierOnlyToTheStampedNormativeOriginAcrossRecaps() {
        String url = "https://docs.oracle.com/javase/specs/jls/se21/html/jls-8.html";
        String original = "Java SE 21 언어 명세의 compact constructor에서 return 문을 쓸 수 있나요?";
        String recap = "방금 답변의 내용과 그 근거를 한 문장으로 다시 설명해 줘. "
                + "방금 인용한 원문 링크도 같이 알려 줘.";
        var passage = webPassage(url, "A compact constructor may not contain a return statement.");
        var citation = new com.example.lms.dto.RagEvidenceMetadata("W1", "WEB", null, url,
                null, null, null, null, null, null);
        var verified = ChatWorkflow.markVerifiedNormativeSources(List.of(passage), List.of(citation),
                "A compact constructor cannot contain a return statement. [W1](" + url + ")");
        var passages = java.util.Map.of("W1", new com.example.lms.service.verification.ClaimVerifierService.WebPassage(
                url, "A compact constructor may not contain a return statement."));
        var earlier = new ChatHistoryService.RecentHistoryTurn(4L, "user", original, 0);
        var current = new ChatHistoryService.RecentHistoryTurn(8L, "user", recap, 2);
        assertEquals(recap + "\n\nReferenced question: " + original, ChatWorkflow.retainedNormativeQuestion(
                recap, 8L, 4L, List.of(earlier, current), verified, passages));
        var repeated = new ChatHistoryService.RecentHistoryTurn(6L, "user", recap, 1);
        assertEquals(recap + "\n\nReferenced question: " + original, ChatWorkflow.retainedNormativeQuestion(
                recap, 8L, 4L, List.of(earlier, repeated, current), verified, passages));
        var unrelated = new ChatHistoryService.RecentHistoryTurn(6L, "user", "다른 주제로 바꿔 줘.", 1);
        assertNull(ChatWorkflow.retainedNormativeQuestion(recap, 8L, 4L, List.of(earlier, unrelated, current),
                verified, passages));
        assertNull(ChatWorkflow.retainedNormativeQuestion(recap, 8L, 6L, List.of(earlier, current), verified, passages));
        assertNull(ChatWorkflow.retainedNormativeQuestion(recap, 8L, null, List.of(earlier, current), verified, passages));
        assertNull(ChatWorkflow.retainedNormativeQuestion(recap, null, 4L, List.of(earlier, current), verified, passages));
        assertNull(ChatWorkflow.retainedNormativeQuestion(recap, 8L, 4L, List.of(earlier, current), List.of(passage),
                passages));
        var otherQuestionSameUrl = new ChatHistoryService.RecentHistoryTurn(6L, "user",
                "Java SE 21 언어 명세의 compact constructor는 접근 지정자가 필요한가요?", 1);
        assertNull(ChatWorkflow.retainedNormativeQuestion(recap, 8L, 4L,
                List.of(earlier, otherQuestionSameUrl, current), verified, passages));
        var wrongPassages = java.util.Map.of("W1",
                new com.example.lms.service.verification.ClaimVerifierService.WebPassage(
                        "https://example.org/other", "A different publication."));
        assertNull(ChatWorkflow.retainedNormativeQuestion(recap, 8L, 4L, List.of(earlier, current), verified,
                wrongPassages));
    }

    @Test
    void resolvesRequiredFactsForTheSameOfficialPairAfterAnExplicitRecap() {
        String firstUrl = "https://example.org/device";
        String secondUrl = "https://example.org/safety";
        String olderFormat = "Use a five-column table.";
        String origin = "Compare the charging cycle, operating temperature, and enclosure rating using two official sources. "
                + olderFormat;
        String compare = "앞의 두 공식 자료를 비교해줘";
        String recap = "웹 검색하지 말고 아까 확인한 두 공식 원문과 사실을 다시 정리해 줘.";
        var prior = new ChatHistoryService.RecentHistoryTurn(11L, "user", origin, 0);
        var middle = new ChatHistoryService.RecentHistoryTurn(13L, "user", recap, 1);
        var changed = new ChatHistoryService.RecentHistoryTurn(13L, "user", "다른 제품의 최신 가격을 알려줘.", 1);
        var first = new com.example.lms.service.verification.ClaimVerifierService.WebPassage(firstUrl, "A charging cycle and temperature.");
        var second = new com.example.lms.service.verification.ClaimVerifierService.WebPassage(secondUrl, "A minimum enclosure rating.");
        var pair = java.util.Map.of("W1", first, "W2", second);

        String comparisonScope = ChatWorkflow.retainedOfficialQuestion(compare, 15L, 11L, List.of(prior, middle), pair);
        String recapScope = ChatWorkflow.retainedOfficialQuestion(recap, 13L, 11L, List.of(prior), pair);
        assertTrue(comparisonScope.startsWith(compare) && comparisonScope.endsWith(origin));
        assertTrue(recapScope.startsWith(recap) && recapScope.endsWith(origin));
        assertTrue(comparisonScope.contains("disregard its earlier procedure or format"));
        String currentPrompt = ChatWorkflow.retainedOfficialPromptQuestion(compare, comparisonScope != null);
        assertTrue(currentPrompt.startsWith(compare) && currentPrompt.contains("conversation history"));
        assertFalse(currentPrompt.contains(olderFormat));
        assertEquals(compare, ChatWorkflow.retainedOfficialPromptQuestion(compare, false));
        assertNull(ChatWorkflow.retainedOfficialQuestion(compare, 15L, 11L, List.of(prior, changed), pair));
        assertNull(ChatWorkflow.retainedOfficialQuestion(compare, 15L, null, List.of(prior, middle), pair));
        assertNull(ChatWorkflow.retainedOfficialQuestion(compare, 15L, 11L, List.of(middle), pair));
        assertNull(ChatWorkflow.retainedOfficialQuestion(compare, 15L, 11L, List.of(prior, middle),
                java.util.Map.of("W1", first, "W2", first)));
    }

    @Test
    void defersOnlyTheAutomaticNoSearchRecapWithVerifiedScope() {
        String recap = "웹 검색하지 말고 아까 확인한 두 공식 원문과 사실을 다시 정리해 줘.";
        var request = request(recap).build();
        assertTrue(ChatWorkflow.deferOfficialRecapExpansion(request, true, "Verified factual scope"));
        assertFalse(ChatWorkflow.deferOfficialRecapExpansion(request, false, "Verified factual scope"));
        assertFalse(ChatWorkflow.deferOfficialRecapExpansion(request, true, null));
        request.setPolish(true);
        assertFalse(ChatWorkflow.deferOfficialRecapExpansion(request, true, "Verified factual scope"));
        assertFalse(ChatWorkflow.deferOfficialRecapExpansion(request("앞의 두 공식 자료를 비교해줘").build(),
                true, "Verified factual scope"));
    }

    @Test
    void completeClaimJudgeRejectsAnOmittedOriginFactWithTwoValidCitations() {
        String first = "https://example.org/technical-specification";
        String second = "https://example.org/safety-record";
        var passages = java.util.Map.of(
                "W1", new com.example.lms.service.verification.ClaimVerifierService.WebPassage(first, "The device weighs 3 kg. The operating range is 0 to 20 degrees."),
                "W2", new com.example.lms.service.verification.ClaimVerifierService.WebPassage(second, "The device meets the IP54 protection rating."));
        String origin = "Compare weight, operating range, and protection rating using two official sources.";
        String question = ChatWorkflow.retainedOfficialQuestion("앞의 두 공식 자료를 비교해줘", 15L, 11L,
                List.of(new ChatHistoryService.RecentHistoryTurn(11L, "user", origin, 0)), passages);
        assertTrue(question.contains(origin));
        var judge = new dev.langchain4j.model.chat.ChatModel() {
            @Override
            public dev.langchain4j.model.chat.response.ChatResponse chat(List<dev.langchain4j.data.message.ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                String examinedQuestion = prompt.substring(prompt.indexOf("ORIGINAL QUESTION:"), prompt.indexOf("CLAIMS:"));
                assertTrue(examinedQuestion.contains(origin));
                assertTrue(prompt.contains("omit any requested fact"));
                String claims = prompt.substring(prompt.indexOf("CLAIMS:"), prompt.indexOf("CONTEXT:"));
                String verdicts = claims.contains("operating range") ? "true,true" : "false,false";
                return dev.langchain4j.model.chat.response.ChatResponse.builder().aiMessage(
                        dev.langchain4j.data.message.AiMessage.from("{\"verdicts\":[" + verdicts + "]}")).build();
            }
        };
        var verifier = new com.example.lms.service.verification.ClaimVerifierService(judge, null);
        String safetyClaim = "The device meets the IP54 protection rating. [W2](" + second + ")";
        var incomplete = verifier.verifyCompleteDraft(question,
                "The device weighs 3 kg. [W1](" + first + ")\n\n" + safetyClaim, "synthetic", passages);
        assertTrue(incomplete.outcomeKnown());
        assertFalse(incomplete.acceptedForMemory());
        var complete = verifier.verifyCompleteDraft(question,
                "The 3 kg device has an operating range of 0 to 20 degrees. [W1](" + first + ")\n\n" + safetyClaim,
                "synthetic", passages);
        assertTrue(complete.outcomeKnown());
        assertTrue(complete.acceptedForMemory());
    }

    @Test
    void anExactRunNeverFallsBackToAnExpiredOrForeignCapturedPassage() {
        var passage = webPassage("https://example.org/first", "Previously admitted passage");
        var captured = ChatWorkflow.priorWebEvidenceSupplier(List.of(passage));
        var owner = AttachmentOwnerIdentity.forActor("synthetic-owner", null);
        var request = request("자세히 말해 봐.").build();
        request.bindVerifiedRequestOwner(owner);
        var run = mock(com.example.lms.service.chat.ChatRunExecutionContext.class);
        var empty = com.example.lms.service.chat.ChatRunRegistry.PriorWebEvidence.EMPTY;
        var withOrigin = new com.example.lms.service.chat.ChatRunRegistry.PriorWebEvidence(List.of(passage), 4L);
        when(run.priorWebEvidenceSnapshot(owner.hash())).thenReturn(withOrigin, empty);

        assertEquals(withOrigin, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
        assertEquals(empty, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
        var other = request("자세히 말해 봐.").build();
        var otherOwner = AttachmentOwnerIdentity.forActor("other-synthetic-owner", null);
        other.bindVerifiedRequestOwner(otherOwner);
        when(run.priorWebEvidenceSnapshot(otherOwner.hash())).thenReturn(empty);
        assertEquals(empty, ChatWorkflow.resolvePriorWebEvidence(other, run, captured));
    }

    @Test
    void honorsSearchModesAndRequestScope() {
        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(FOLLOW_UP).searchMode(SearchMode.FORCE_LIGHT).build()));
        for (var request : List.of(
                request(FOLLOW_UP).useWebSearch(false).build(),
                request(FOLLOW_UP).searchMode(SearchMode.OFF).build(),
                request("이 주제의 최신 발표를 알려줘.").searchMode(SearchMode.FORCE_LIGHT).build(),
                request(FOLLOW_UP).searchMode(SearchMode.FORCE_DEEP).build(),
                request(FOLLOW_UP).executionMode(ExecutionMode.SELF_ASK).build(),
                request(FOLLOW_UP).memoryMode("EPHEMERAL").build(),
                request(FOLLOW_UP).memoryMode("EPHEMERAL").searchMode(SearchMode.FORCE_LIGHT).build(),
                request(FOLLOW_UP).ragAnswerPolicy("evidence_only").build(),
                request(FOLLOW_UP).attachmentIds(List.of("owned-document")).build(),
                request(FOLLOW_UP).inputType("image").build())) {
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request));
        }
    }

    @Test
    void needsASecondDocumentBeforeSkippingSupplementalSearch() {
        var first = webPassage("https://example.org/first", "First source");
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(first)));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(first,
                webPassage("https://example.org/first", "Different passage from the same source"))));
        assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(List.of(first,
                webPassage("https://example.org/second", "Independent source"))));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(
                webPassage("https://example.org/a%2fb", "Original source"),
                webPassage("https://example.org/a%2Fb", "Equivalent URL spelling"))));
    }

    @Test
    void retainedCitationRecoversOnlyItsExactOriginalPassage() {
        String url = "https://example.org/first";
        var sibling = webPassage(url, "A different passage at the same URL.");
        var original = webPassage(url, "The complete original passage, including qualifications.");
        var shortened = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                "The complete original passage",
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of("url", url, "kind", "WEB",
                        "_nova.compressed", "true", "_nova.origHash",
                        org.apache.commons.codec.digest.DigestUtils.sha256Hex(original.textSegment().text())
                                .substring(0, 16)))));
        var citation = new com.example.lms.dto.RagEvidenceMetadata("W2", "WEB", null, url, null, null, null, 2, null, null);

        assertEquals(List.of(original), ChatWorkflow.retainCitableWebEvidence(List.of(sibling, shortened),
                List.of(citation), List.of(sibling, original), List.of(), false));
        assertTrue(ChatWorkflow.retainCitableWebEvidence(List.of(sibling, shortened),
                List.of(citation), List.of(sibling), List.of(), false).isEmpty());
    }

    @Test
    void compressedEvidenceRecoversRelationOriginOnlyFromAnExactProducedPassage() {
        String url = "https://example.org/facts";
        var original = (dev.langchain4j.rag.content.Content) org.springframework.test.util.ReflectionTestUtils
                .invokeMethod(com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep.class, "asContent",
                        "The relation search passage contains an exact public document excerpt.\nURL: " + url,
                        "example.org", "SUPPORT");
        var segment = original.textSegment();
        var imitation = dev.langchain4j.rag.content.Content.from(segment);
        var shortened = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                "The relation search passage",
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of("url", url, "kind", "WEB",
                        "_nova.origHash", org.apache.commons.codec.digest.DigestUtils.sha256Hex(segment.text())
                                .substring(0, 16)))));
        var citation = new com.example.lms.dto.RagEvidenceMetadata("W1", "WEB", null, url, null, null, null, 1, null, null);
        var genuine = ChatWorkflow.retainCitableWebEvidence(List.of(shortened), List.of(citation),
                List.of(original), List.of(), false).get(0);
        var forged = ChatWorkflow.retainCitableWebEvidence(List.of(shortened), List.of(citation),
                List.of(imitation), List.of(), false).get(0);

        assertEquals(segment.text(), genuine.textSegment().text());
        assertEquals(url, genuine.textSegment().metadata().getString("url"));
        assertNull(genuine.textSegment().metadata().getString("relation_graph"));
        var genuineCopy = com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep
                .retainedRelationCopy(genuine, genuine.textSegment());
        var forgedCopy = com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep
                .retainedRelationCopy(forged, forged.textSegment());
        assertTrue(com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep
                .isRetainedRelationPassage(genuineCopy));
        assertFalse(com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep
                .isRetainedRelationPassage(forgedCopy));
    }

    @Test
    void retainedVerifierDoesNotReplaceAClaimPassageWithSameUrlSiblingText() {
        String url = "https://example.org/first";
        String excerpt = "The installation record says the valve opens under load.";
        var bound = new com.example.lms.service.verification.ClaimVerifierService.WebPassage(url, excerpt);
        var current = webPassage(url, excerpt);
        assertEquals(bound, ChatWorkflow.exactRetainedVerifierPassage(bound, current,
                "The inspection record says the valve closes under load."));
        assertEquals(bound, ChatWorkflow.exactRetainedVerifierPassage(bound,
                webPassage("https://example.org/second", excerpt), excerpt));
    }

    @Test
    void retainedVerifierExpandsOnlyWhenPromptExcerptAndOriginalProvenanceAgree() {
        String url = "https://example.org/first";
        String currentExcerpt = "The valve opens";
        String original = "The valve opens only during the marked test window.";
        var bound = new com.example.lms.service.verification.ClaimVerifierService.WebPassage(url, currentExcerpt);
        var compressed = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                currentExcerpt, dev.langchain4j.data.document.Metadata.from(java.util.Map.of("url", url, "kind", "WEB",
                        "_nova.compressed", "true", "_nova.origHash",
                        org.apache.commons.codec.digest.DigestUtils.sha256Hex(original).substring(0, 16)))));
        assertEquals(original, ChatWorkflow.exactRetainedVerifierPassage(bound, compressed, original).excerpt());
        assertEquals(bound, ChatWorkflow.exactRetainedVerifierPassage(bound, compressed, original + " Additional text."));
        var otherMarker = new com.example.lms.service.verification.ClaimVerifierService.WebPassage(url, "An unrelated excerpt");
        assertEquals(otherMarker, ChatWorkflow.exactRetainedVerifierPassage(otherMarker, compressed, original));
    }

    private static dev.langchain4j.rag.content.Content webPassage(String url, String text) {
        return dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(text,
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of("url", url, "kind", "WEB"))));
    }

    @Test
    void workflowDoesNotCarryATopicAcrossAnExplicitShiftToAnUnregisteredSubject() {
        var resolver = mock(SubjectResolver.class);
        String previous = "태양광 발전 원리는?";
        when(resolver.resolveMultipleEntities(previous)).thenReturn(List.of("태양광"));
        String history = "User: " + previous + "\nUser: 자세히 말해봐.";
        assertEquals("태양광", ChatWorkflow.resolveCarriedSessionSubject(history, "설명해 봐", "GENERAL", resolver));
        assertNull(ChatWorkflow.resolveCarriedSessionSubject(history, "다른 주제로 봄바람이 뭐야?", "GENERAL", resolver));
    }

    private static ChatRequestDto.Builder request(String message) {
        return ChatRequestDto.builder().message(message).searchMode(SearchMode.AUTO)
                .executionMode(ExecutionMode.AUTO).useWebSearch(true).useRag(true);
    }
}
