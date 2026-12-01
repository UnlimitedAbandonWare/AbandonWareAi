package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.chat.ChatRunRegistry;
import dev.langchain4j.data.message.*;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;
import org.yaml.snakeyaml.Yaml;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class CameraQuestionImageIntentTest {
    private static String question(String raw,String image) {
        return NovaFocusService.snapshotInstruction(List.of(new NovaFocusState.SnapImage("phone",image,"image/png")))
            +NovaFocusLensMode.ASK.question(raw,image,true);
    }
    @SuppressWarnings("unchecked") private static String fastPrompt() throws Exception {
        var resource = new org.springframework.core.io.ClassPathResource("configs/vision-fast.yaml");
        try(var in=resource.getInputStream()) {
            Map<String,Object> yaml=new Yaml().load(in);
            return (String)((Map<String,Object>)((Map<String,Object>)yaml.get("vision")).get("fast")).get("prompt");
        }
    }
    private static String image(int color) throws Exception {
        var img=new java.awt.image.BufferedImage(40,32,java.awt.image.BufferedImage.TYPE_INT_RGB);
        var g=img.createGraphics();g.setColor(new java.awt.Color(color));g.fillRect(0,0,40,32);
        g.setColor(java.awt.Color.WHITE);g.drawString("12.50",2,20);g.dispose();
        var bytes=new java.io.ByteArrayOutputStream();javax.imageio.ImageIO.write(img,"png",bytes);
        return Base64.getEncoder().encodeToString(bytes.toByteArray());
    }
    private static FastVisionService fast() {
        return new FastVisionService(new MockEnvironment().withProperty("GEMINI_API_KEY","test-fixture-key-"+"0".repeat(16)),null);
    }

    @Test void currentQuestionTakesPriorityOverObjectAndTextListing() {
        String raw="이 표시가 무엇을 뜻하는지 알려 주세요.";
        String prompt=question(raw,"fixture");
        assertTrue(prompt.contains("현재 사용자 질문"));
        assertTrue(prompt.contains("핵심 답"));
        assertFalse(prompt.contains("사물과 글자만 설명"));
        assertTrue(prompt.endsWith(raw));
        assertTrue(NovaFocusLensMode.SCENE.question("","fixture",true).contains("핵심"));
    }
    @Test void priceIdentityAndAnswerVisibilityHaveExplicitEvidenceBoundaries() {
        String prompt=question("이 물건의 가격과 모델명을 알려 주세요.","fixture");
        for(String required:List.of("가격","상품명","모델명","검증된 근거","확인할 수 없","URL","답변 본문"))
            assertTrue(prompt.contains(required),required);
        assertTrue(prompt.contains("현재 요청에 첨부된 사진"));
        assertTrue(prompt.contains("과거 사진"));
    }
    @Test void explicitDetailRequestCanExpandWithoutAConflictingFixedCaptionLimit() throws Exception {
        String raw="이 표시의 의미와 주의점을 자세히 설명해 주세요.";
        String prompt=question(raw,"fixture");
        assertTrue(prompt.contains("기본"));assertTrue(prompt.contains("자세히"));
        String ask=NovaFocusLensMode.ASK.question(raw,"fixture",true);
        assertTrue(ask.contains("기본"));assertTrue(ask.contains("자세히"));
        String fast=fastPrompt();assertTrue(fast.contains("질문"));assertTrue(fast.contains("기본"));assertTrue(fast.contains("자세히"));
        assertFalse(fast.contains("15자"));assertFalse(fast.contains("다음 2~3줄"));
    }
    @Test void actualFastVisionReceivesEachCurrentQuestionAndFreshImageTogether() throws Exception {
        var service=fast();service.prompt=fastPrompt();
        var texts=new ArrayList<String>();var images=new ArrayList<String>();
        service.invoker((model,messages,out)->{
            assertEquals(1,messages.size());var user=(UserMessage)messages.get(0);
            assertEquals(List.of("TextContent","ImageContent"),user.contents().stream().map(v->v.getClass().getSimpleName()).toList());
            texts.add(((TextContent)user.contents().get(0)).text());
            images.add(((ImageContent)user.contents().get(1)).image().base64Data());
            out.complete(ChatResponse.builder().aiMessage(AiMessage.from("SNAPSHOT_USABLE: 1 | fixture\n현재 질문에 대한 핵심 답변입니다.")).build());
        });
        String first=image(0xb02020),second=image(0x2040b0);
        service.answerImage(question("첫 번째 표시의 의미",first),first,"image/png",()->true,t->{});
        service.answerImage(question("두 번째 물건의 주의점",second),second,"image/png",()->true,t->{});
        assertEquals(List.of(first,second),images);assertNotEquals(images.get(0),images.get(1));
        assertTrue(texts.get(0).endsWith("첫 번째 표시의 의미"));assertTrue(texts.get(1).endsWith("두 번째 물건의 주의점"));
        assertFalse(texts.get(1).contains("첫 번째 표시의 의미"));
    }
    @Test void voiceOnlyRequestAfterPhotoDoesNotReusePreviousImage() throws Exception {
        var chat=mock(ChatService.class);var vision=mock(FastVisionService.class);var runs=new ChatRunRegistry();
        var adapter=new NovaFocusAnswerService(chat,mock(PublicRequestBudgetGuard.class),runs);
        ReflectionTestUtils.setField(adapter,"fastVision",vision);ReflectionTestUtils.setField(adapter,"visionMode","fast");
        var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,"fixed-fixture"),0,400,false,false);
        when(vision.answerImage(anyString(),anyString(),anyString(),any(),any())).thenReturn(new NovaFocusAnswer.Result("사진 답변",null));
        when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{
            ChatRequestDto request=call.getArgument(0);assertNull(request.getImageBase64());
            assertTrue(request.getImages()==null||request.getImages().isEmpty());
            assertEquals("사진 없이 새 음성 질문",request.getMessage());
            return ChatResult.of("현재 음성 질문의 답변","fixed-fixture",false);
        });
        try {
            adapter.answerResult(null,"첫 사진 질문",image(0x208020),"image/png",memory,null,()->true,null);
            var result=adapter.answerResult(null,"사진 없이 새 음성 질문",null,null,memory,null,()->true,null);
            assertEquals("현재 음성 질문의 답변",result.text());verify(vision,times(1)).answerImage(anyString(),anyString(),anyString(),any(),any());
            verify(chat,times(1)).continueChat(any(),isNull(),any());
        } finally {ReflectionTestUtils.invokeMethod(runs,"shutdown");}
    }
    @Test void videoRecoveryComplaintAndGenuineUrlDefinitionKeepTheirOwnQuestionAndCurrentFrame() throws Exception {
        String complaint="URL 이야기는 그만하고 지금 사진의 핵심 내용을 알려 주세요.";
        String definition="사진에 보이는 URL이라는 단어는 무슨 뜻인가요?";
        String document="사진에 보이는 URL 문서의 핵심 내용을 요약해 주세요.";
        String frame=image(0x204080);
        var service=fast();service.prompt=fastPrompt();var seen=new ArrayList<String>();
        service.invoker((model,messages,out)->{
            var user=(UserMessage)messages.get(0);
            assertEquals(frame,((ImageContent)user.contents().get(1)).image().base64Data());
            seen.add(((TextContent)user.contents().get(0)).text());
            out.complete(ChatResponse.builder().aiMessage(AiMessage.from("SNAPSHOT_USABLE: 1 | fixture\n합성 전송 검사")).build());
        });
        service.answerImage(question(complaint,frame),frame,"image/png",()->true,t->{});
        service.answerImage(question(definition,frame),frame,"image/png",()->true,t->{});
        service.answerImage(question(document,frame),frame,"image/png",()->true,t->{});
        assertEquals(3,seen.size());assertTrue(seen.get(0).endsWith(complaint));assertTrue(seen.get(1).endsWith(definition));
        assertTrue(seen.get(2).endsWith(document));
        assertFalse(seen.get(1).endsWith(complaint));
        String instruction=NovaFocusService.snapshotInstruction(List.of(new NovaFocusState.SnapImage("phone",frame,"image/png")));
        assertTrue(instruction.contains("복구 요청"));assertTrue(instruction.contains("용어 정의"));
        assertTrue(instruction.contains("정상 질문"));assertTrue(instruction.contains("현재 첨부 사진"));
        assertTrue(fastPrompt().contains("복구 요청"));assertTrue(fastPrompt().contains("정상 질문"));
        assertTrue(instruction.contains("URL 문서"));assertTrue(instruction.contains("본문"));
        assertTrue(fastPrompt().contains("URL 문서"));assertTrue(fastPrompt().contains("본문"));
    }
    @Test void absentFrameOrCameraOffKeepsExactVoiceQuestion() {
        String raw="  현재 질문\r\n한글 e\u0301 👓  ";
        for(var mode:NovaFocusLensMode.values()) {
            assertEquals(raw,mode.question(raw,null,true));assertEquals(raw,mode.question(raw,"",true));
            assertEquals(raw,mode.question(raw,"fixture",false));
        }
    }
    @Test void photoMarkersAndHumanPrivacyRulesRemainInTheSamePrompt() {
        String prompt=question("눈앞의 표시를 설명해 주세요.","fixture");
        for(String marker:List.of("SNAPSHOT_USABLE","SNAPSHOT_UNUSABLE","신원","감정","속마음","의도","검정·빈 화면"))
            assertTrue(prompt.contains(marker),marker);
    }
}
