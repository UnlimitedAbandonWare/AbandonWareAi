package com.example.lms.assist;

import dev.langchain4j.data.message.*;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

/** The provider's OCR is a reported reading, never an independent price verification. */
class PhotoPriceProvenanceTest {
    private static final String NOTICE="사진에서 읽힌 금액으로 오독 가능성이 있으며, 독립 검증된 가격은 아닙니다.";
    private static final String READABLE="SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: 합성 차 12,900원 회원 전용\n가격: 12,900원 (사진 표기, 회원 전용)";
    private static FastVisionService fast(){return new FastVisionService(new MockEnvironment().withProperty("GEMINI_API_KEY","test-fixture-key-"+"0".repeat(16)),null);}
    @Test void photoReadingKeepsAmountAndConditionsButDeclaresNoIndependentVerification(){
        String answer=NovaFocusAnswerService.photoAnswerText(READABLE);
        assertTrue(answer.contains("12,900원"),answer);assertTrue(answer.contains("회원 전용"),answer);
        assertTrue(answer.contains("가격: 12,900원 (사진 표기, 회원 전용)"),answer);
        assertTrue(answer.contains(NOTICE),answer);
    }
    @Test void generatedOcrCannotAuthorizeAConfirmedPriceClaim(){
        String answer=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: 50,000원\n독립 검증된 가격: 50,000원입니다.");
        assertTrue(answer.contains("50,000원"),"keep a useful reported reading");
        assertFalse(answer.contains("독립 검증된 가격:"),answer);
        assertTrue(answer.contains("사진에서 읽힌 금액"),answer);assertTrue(answer.contains(NOTICE),answer);
    }
    @Test void absentPriceWithholdsBudgetAndKeepsProductName(){
        String answer=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: C++17 Pro / Plan Guard\n가격: 50,000원");
        assertTrue(answer.contains("C++17 Pro"),answer);assertFalse(answer.contains("50,000"),answer);
        assertTrue(answer.contains("가격: 확인되지 않았습니다."),answer);assertFalse(answer.contains(NOTICE),answer);
    }
    @Test void technicalNumbersDoNotAcquirePriceScaffold(){
        String safety="구매 전 220V 정격과 모델 X100을 확인하세요.";
        String answer=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: USB-C\n"+safety);
        assertTrue(answer.contains(safety),answer);assertFalse(answer.contains(NOTICE),answer);
    }
    @Test void priceReadingNoticeIsIdempotent(){
        String once=NovaFocusAnswerService.photoAnswerText(READABLE),twice=NovaFocusAnswerService.photoAnswerText(once);
        assertEquals(once,twice);assertEquals(1,once.split(java.util.regex.Pattern.quote(NOTICE),-1).length-1);
    }
    @Test void photoPromptAndActualWireSeparateReadingFromIndependentVerification(){
        String instruction=NovaFocusAnswerService.PHOTO_ANSWER_INSTRUCTION;
        assertTrue(instruction.contains("오독"));assertTrue(instruction.contains("독립"));
        var service=fast();service.invoker((model,messages,out)->{
            var user=(UserMessage)messages.get(0);String text=((TextContent)user.contents().get(0)).text();
            assertTrue(text.contains("오독"));assertTrue(text.contains("독립"));assertTrue(text.contains("검색을 수행하지"));
            assertTrue(text.endsWith("이 금액을 알려줘"));
            out.complete(ChatResponse.builder().aiMessage(AiMessage.from(READABLE)).build());
        });
        service.answerImage("이 금액을 알려줘","QUJD","image/jpeg",()->true,null);
    }
    @Test void suppliedVerifiedTextEvidenceIsNotReclassifiedAsUnverifiedPhoto(){
        String raw="검증 근거 E1의 합성 우산 가격은 28,000원이며 배송비는 별도입니다.";
        assertEquals(raw,NovaFocusAnswerService.userAnswerText(raw,true));
        assertFalse(NovaFocusAnswerService.userAnswerText(raw,true).contains(NOTICE));
    }
    @Test void fastLogDeclaresIndependentPriceVerificationWasNotPerformed(){
        var logger=(ch.qos.logback.classic.Logger)org.slf4j.LoggerFactory.getLogger(FastVisionService.class);
        var appender=new ch.qos.logback.core.read.ListAppender<ch.qos.logback.classic.spi.ILoggingEvent>();
        appender.start();logger.addAppender(appender);
        try{
            var service=fast();service.invoker((model,messages,out)->out.complete(ChatResponse.builder().aiMessage(AiMessage.from(READABLE)).build()));
            service.answerImage("가격 표기를 알려줘","QUJD","image/jpeg",()->true,null);
            assertTrue(appender.list.stream().map(ch.qos.logback.classic.spi.ILoggingEvent::getFormattedMessage)
                .anyMatch(text->text.contains("photoPriceVerification=not_performed")),"log must not imply independent validation");
        }finally{logger.detachAppender(appender);appender.stop();}
    }
    @Test void unsupportedPriceOnSameLineKeepsCoreAndSafety(){
        String safety="젖은 손으로 플러그를 만지지 마세요.";
        String answer=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n핵심: 합성 충전기입니다. "+safety+" 예상 가격은 39,900원입니다.\n사진 속 글자: USB-C");
        assertTrue(answer.contains("합성 충전기입니다."),answer);assertTrue(answer.contains(safety),answer);
        assertFalse(answer.contains("39,900"),answer);assertTrue(answer.contains("가격: 확인되지 않았습니다."),answer);
    }
    @Test void mixedReportedAndUnreportedPriceKeepsOtherAdviceOnSameLine(){
        String safety="손상 시 사용하지 마세요.";
        String answer=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: 19,000원\n가격은 19,000원이며 다른 판매처는 39,900원입니다. "+safety);
        assertTrue(answer.contains("19,000원"),answer);assertTrue(answer.contains(safety),answer);
        assertFalse(answer.contains("39,900"),answer);assertTrue(answer.contains(NOTICE),answer);
    }
    @Test void uncertainOcrPriceDoesNotEraseReadableTextAndSafety(){
        String safety="손상 시 사용하지 마세요.";
        String answer=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: USB-C. "+safety+" 아마 39,900원으로 추정");
        assertTrue(answer.contains("USB-C"),answer);assertTrue(answer.contains(safety),answer);assertFalse(answer.contains("39,900"),answer);
    }
    @Test void fakeOrNoPriceTagOcrLineWithholdsHallucinatedPriceClaim(){
        String noTag=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: 가격표 없음 (예시 15,000원)\n가격: 15,000원");
        assertFalse(noTag.contains("15,000"),noTag);
        assertTrue(noTag.contains("확인되지 않은 금액"),noTag);
        assertTrue(noTag.contains("가격: 확인되지 않았습니다."),noTag);
        assertFalse(noTag.contains(NOTICE),noTag);
        String fake=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n사진 속 글자: fake OCR 29,000원\n가격: 29,000원");
        assertFalse(fake.contains("29,000"),fake);
        assertTrue(fake.contains("확인되지 않은 금액"),fake);
        assertTrue(fake.contains("가격: 확인되지 않았습니다."),fake);
        assertFalse(fake.contains(NOTICE),fake);
    }
}
