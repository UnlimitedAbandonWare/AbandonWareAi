package com.example.lms.assist;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.model.output.FinishReason;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.mock.env.MockEnvironment;
import java.util.regex.Pattern;
import static org.junit.jupiter.api.Assertions.*;

/** Numeric observations only; these tests do not claim a successful real camera/model response. */
class CameraVisionBodyStageTest {
    record Seen(NovaFocusAnswer.Result result,String log){}
    private Seen call(String text,FinishReason reason) {
        var logger=(Logger)LoggerFactory.getLogger(FastVisionService.class);
        var appender=new ListAppender<ILoggingEvent>();appender.start();logger.addAppender(appender);
        try {
            var service=new FastVisionService(new MockEnvironment().withProperty("GEMINI_API_KEY","test-fixture-key-0000000000000000"),null);
            service.invoker((model,messages,out)->out.complete(ChatResponse.builder().aiMessage(AiMessage.from(text)).finishReason(reason).build()));
            var result=service.answerImage("PRIVATE_CAMERA_QUESTION_842","TUFSS0VS","image/png",()->true,t->{});
            var logs=appender.list.stream().map(ILoggingEvent::getFormattedMessage).filter(x->x.contains("[AWX][vision-fast]")).toList();
            assertEquals(1,logs.size());return new Seen(result,logs.get(0));
        } finally {logger.detachAppender(appender);appender.stop();}
    }
    private int number(String log,String key) {
        var m=Pattern.compile("(?:^| )"+key+"=([0-9]+)(?: |$)").matcher(log);
        assertTrue(m.find(),"Missing numeric stage field: "+key);return Integer.parseInt(m.group(1));
    }
    @Test void markerOnlyIsVisibleAsProtocolBodyMissingBeforeProjection() {
        String raw="SNAPSHOT_USABLE: 1 | clear";var s=call(raw,FinishReason.STOP);
        assertEquals(number(s.log(),"rawChars"),raw.length());
        assertEquals(0,number(s.log(),"rawBodyChars"));assertEquals(1,number(s.log(),"rawControlLines"));
        assertEquals(0,number(s.log(),"projectedBodyChars"));assertEquals(0,number(s.log(),"returnedBodyChars"));
        assertEquals(raw,s.result().text());
    }
    @Test void normalBodySurvivesEveryStageWithoutExtraModelBehavior() {
        String raw="SNAPSHOT_USABLE: 1 | clear\n합성 사진 표시입니다.";var s=call(raw,FinishReason.STOP);
        assertTrue(number(s.log(),"rawBodyChars")>0);assertEquals(number(s.log(),"rawBodyChars"),number(s.log(),"projectedBodyChars"));
        assertEquals(number(s.log(),"projectedBodyChars"),number(s.log(),"returnedBodyChars"));assertEquals(raw,s.result().text());
        assertTrue(s.log().contains("finishReason=STOP"));
    }
    @Test void referenceOnlyProjectionLossIsDistinguishableFromMissingModelBody() {
        String raw="SNAPSHOT_USABLE: 1 | clear\n[reference](https://fixture.invalid/PRIVATE_LOCATOR)";var s=call(raw,FinishReason.STOP);
        assertTrue(number(s.log(),"rawBodyChars")>0);assertEquals(0,number(s.log(),"projectedBodyChars"));
        assertEquals(0,number(s.log(),"returnedBodyChars"));assertFalse(s.log().contains("PRIVATE_LOCATOR"));
    }
    @Test void literalEscapedBreakIsReportedWithoutSilentlyChangingTheAnswer() {
        String raw="SNAPSHOT_USABLE: 1 | clear\\n핵심: 합성 표시";var s=call(raw,FinishReason.STOP);
        assertEquals(1,number(s.log(),"rawEscapedBreaks"));assertEquals(1,number(s.log(),"rawLines"));
        assertEquals(0,number(s.log(),"rawBodyChars"));assertEquals(raw,s.result().text());
    }
    @Test void truncationFinishReasonAndBudgetAreReportedWithoutChangingBudget() {
        var s=call("SNAPSHOT_USABLE: 1 | clear",FinishReason.LENGTH);
        assertTrue(s.log().contains("finishReason=LENGTH"));assertEquals(512,number(s.log(),"maxTokens"));
    }
    @Test void diagnosticsNeverContainQuestionResponseImageOrCredential() {
        String raw="SNAPSHOT_USABLE: 1 | clear\nPRIVATE_CAMERA_BODY_842";var s=call(raw,FinishReason.STOP);
        assertTrue(number(s.log(),"rawBodyChars")>0);
        for(String privateValue:new String[]{"PRIVATE_CAMERA_QUESTION_842","PRIVATE_CAMERA_BODY_842","TUFSS0VS","test-fixture-key-0000000000000000"})
            assertFalse(s.log().contains(privateValue));
        assertEquals(raw,s.result().text());
    }
}
