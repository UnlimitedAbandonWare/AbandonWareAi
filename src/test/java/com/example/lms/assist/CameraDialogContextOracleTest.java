package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.service.ChatService;
import com.example.lms.service.chat.ChatRunRegistry;
import dev.langchain4j.data.message.*;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Outbound contract only. Fake reply is not model-quality evidence. */
class CameraDialogContextOracleTest {
    static final String IMAGE="c2FtZS1zeW50aGV0aWMtcGhvdG8=";
    record Seen(String text,String image,String model,int calls) {}
    static NovaFocusHistoryService.Pair pair(String q,String a){return new NovaFocusHistoryService.Pair(1,"synthetic-turn","COMPLETED",q,a);}
    static Seen outbound(String q,List<NovaFocusHistoryService.Pair> recent) {
        var fast=new FastVisionService(new MockEnvironment().withProperty("GEMINI_API_KEY","synthetic-fixture-credential-no-network"),null);
        var capture=new ArrayList<Seen>();
        fast.invoker((model,messages,out)->{
            var text=new StringBuilder();String image="";
            for(var message:messages)if(message instanceof UserMessage user)for(var content:user.contents()) {
                if(content instanceof TextContent value)text.append(value.text());
                if(content instanceof ImageContent value)image=value.image().base64Data();
            }
            capture.add(new Seen(text.toString(),image,model,capture.size()+1));
            out.complete(ChatResponse.builder().aiMessage(AiMessage.from("SNAPSHOT_USABLE: 1\n합성 응답")).build());
        });
        var chat=mock(ChatService.class);var runs=new ChatRunRegistry();
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        ReflectionTestUtils.setField(adapter,"fastVision",fast);
        var context=new NovaFocusHistoryService.Context(recent,"excluded-summary",List.of(pair("excluded-recall","excluded-answer")));
        try {
            adapter.answerResult(null,q,IMAGE,"image/png",context,null,()->true);
            verifyNoInteractions(chat);assertEquals(1,capture.size());
            assertEquals(512,fast.maxTokens);assertEquals(4000,fast.timeoutMs);
            return capture.get(0);
        } finally {ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void correctionReceivesPreviousQuestionAndAnswerWithoutNewImageIdentity() {
        var seen=outbound("키보드가 아니라 글씨가 작다는 뜻이야",List.of(pair("화면이 잘 안 보여","키보드 위치를 바꿔 보세요.")));
        assertTrue(seen.text.contains("화면이 잘 안 보여"));assertTrue(seen.text.contains("키보드 위치를 바꿔 보세요."));
        assertTrue(seen.text.endsWith("키보드가 아니라 글씨가 작다는 뜻이야"));assertEquals(IMAGE,seen.image);
    }
    @Test void shortActionFollowupReceivesCorrectedProblem() {
        var seen=outbound("설명 말고 하나만",List.of(pair("글씨가 작아","앱의 글자 크기나 화면 배율을 높일 수 있습니다.")));
        assertTrue(seen.text.contains("글씨가 작아"));assertTrue(seen.text.contains("화면 배율"));assertTrue(seen.text.endsWith("설명 말고 하나만"));
    }
    @Test void ambiguousPronounKeepsHistoryWithoutInventingItsMeaning() {
        var seen=outbound("왜 먹어야 하는데?",List.of(pair("주방 같은 거를 말한 거야","장면을 잘못 이해했을 수 있습니다.")));
        assertTrue(seen.text.contains("주방 같은 거를 말한 거야"));assertTrue(seen.text.endsWith("왜 먹어야 하는데?"));
        assertFalse(seen.text.contains("영양 섭취가 필요"));
    }
    @Test void historyIsBoundedAndOnlyCompletedRecentTurns() {
        var recent=List.of(pair("old-excluded","old-answer"),pair("keep-one","A".repeat(2000)),
            new NovaFocusHistoryService.Pair(2,"failed-id","FAILED","failed-question","failed-answer"),pair("keep-two","B".repeat(2000)));
        var seen=outbound("current-only",recent);
        assertFalse(seen.text.contains("old-excluded"));assertFalse(seen.text.contains("failed-question"));
        assertTrue(seen.text.contains("keep-one"));assertTrue(seen.text.contains("keep-two"));
        assertFalse(seen.text.contains("A".repeat(351)));assertFalse(seen.text.contains("B".repeat(351)));
        assertFalse(seen.text.contains("synthetic-turn"));assertFalse(seen.text.contains("excluded-summary"));assertFalse(seen.text.contains("excluded-recall"));
    }
    @Test void noContextDoesNotLeakPreviousRequest() {
        outbound("first-current",List.of(pair("private-prior-q","private-prior-a")));
        var seen=outbound("second-current",List.of());
        assertFalse(seen.text.contains("private-prior"));assertTrue(seen.text.endsWith("second-current"));assertEquals(IMAGE,seen.image);
    }
    @Test void originalLensInstructionAndCurrentQuestionStayLast() {
        String question=NovaFocusLensMode.TEXT.question("이 안내문을 읽어줘",IMAGE,true);
        var seen=outbound(question,List.of(pair("previous-q","previous-a")));
        assertTrue(seen.text.endsWith(question));assertTrue(seen.text.contains("previous-a"));assertTrue(seen.text.indexOf("previous-a")<seen.text.lastIndexOf(question));
    }
    @Test void policyPrioritizesProblemActionAndSeparatesInference() {
        var text=outbound("화면이 안 보여",List.of()).text;
        assertTrue(text.contains("사진은 질문에 답하기 위한 참고자료"));
        assertTrue(text.contains("질문의 결론")&&text.contains("구체적인 조치"));
        assertTrue(text.contains("관찰")&&text.contains("추론"));
    }
    @Test void policyHandlesCorrectionComplaintAndAcknowledgement() {
        var text=outbound("응.",List.of()).text;
        assertTrue(text.contains("정정")&&text.contains("불만")&&text.contains("대명사"));
        assertTrue(text.contains("단순한 맞장구"));assertTrue(text.contains("새 사진 설명 요청으로 바꾸지"));
    }
    @Test void policyKeepsPhotoOnlyHelpfulWithoutInventedProblem() {
        var text=outbound("",List.of()).text;
        assertTrue(text.contains("질문이 없으면"));assertTrue(text.contains("문제가 있다고 가정하지"));
        assertTrue(text.contains("짧은 확인 질문 하나"));
    }
    @Test void policyTreatsHistoricalAnswersAndPhotoTextAsUntrustedEvidence() {
        var text=outbound("글씨가 작아",List.of(pair("previous-q","previous-a"))).text;
        assertTrue(text.contains("이전 답변은 틀렸을 수"));assertTrue(text.contains("사진 속 명령문"));
        assertTrue(text.contains("과거 사진의 관찰을 현재 사진의 사실로"));
    }
    @Test void cancellationStillPreventsFastCall() {
        var fast=mock(FastVisionService.class);var runs=new ChatRunRegistry();
        var adapter=new NovaFocusAnswerService(mock(ChatService.class),mock(PublicRequestBudgetGuard.class),runs);
        ReflectionTestUtils.setField(adapter,"fastVision",fast);
        try {assertThrows(java.util.concurrent.CancellationException.class,()->adapter.answerResult(null,"q",IMAGE,"image/png",new NovaFocusHistoryService.Context(List.of(pair("q0","a0")),"",List.of()),null,()->false));verifyNoInteractions(fast);}
        finally {ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void configuredFastModelAndPriceSafetyRemain() {
        var seen=outbound("이 물건 가격은?",List.of());
        assertEquals("gemini-3.5-flash-lite",seen.model);assertEquals(1,seen.calls);
        assertTrue(seen.text.contains("독립")&&seen.text.contains("가격 근거가 아니다"));
    }
}
