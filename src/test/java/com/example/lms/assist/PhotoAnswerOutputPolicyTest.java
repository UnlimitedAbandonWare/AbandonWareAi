package com.example.lms.assist;

import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.TextContent;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.mock.env.MockEnvironment;
import java.util.ArrayList;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic provider seam only: no camera, credentials, search or GPU access. */
class PhotoAnswerOutputPolicyTest {
    private static FastVisionService vision(String raw, List<String> folds) {
        var service=new FastVisionService(new MockEnvironment()
                .withProperty("GEMINI_API_KEY","synthetic-photo-fixture-key-000000"),null);
        service.invoker((model,messages,out)->{
            for(String line:raw.split("\n",-1))out.delta(line+"\n");
            out.complete(ChatResponse.builder().aiMessage(AiMessage.from(raw)).build());
        });
        return service;
    }
    private static String photo(String raw,List<String> folds) {
        var result=vision(raw,folds).answerImage("이 상품과 가격을 알려줘","QUJD","image/jpeg",()->true,folds::add);
        assertNull(result.grounding(),"fast photo never claims a search");
        assertTrue(result.text().contains("SNAPSHOT_USABLE"),"internal verdict must survive until snapshot admission");
        return NovaFocusAnswerService.userAnswerText(NovaFocusService.parseSnapshotVerdict(result.text()).body(),true);
    }
    @ParameterizedTest
    @ValueSource(strings={"evidence_needed: 실시간","EVIDENCE_NEEDED: missing proof.","grounding: null","TRACE_JSON: fixture"})
    void standaloneDiagnosticDoesNotLeakBesideUsefulAnswer(String marker) {
        String text=NovaFocusAnswerService.userAnswerText("핵심: 충전 케이블입니다.\n"+marker+"\n사진 속 글자: USB-C",true);
        assertFalse(text.toLowerCase().contains(marker.toLowerCase()),text);
        assertTrue(text.contains("충전 케이블"));assertTrue(text.contains("USB-C"));
    }
    @Test void photoFinalAndEveryFoldSuppressDiagnosticsAndUrlLists() {
        var folds=new ArrayList<String>();
        String raw="SNAPSHOT_USABLE: 1 | readable\n핵심: 충전 케이블입니다.\nevidence_needed: 실시간\n사진 속 글자: USB-C\n출처:\n- [판매처](https://example.test/item)\n- https://example.test/price";
        String answer=photo(raw,folds);
        for(String value:java.util.stream.Stream.concat(folds.stream(),java.util.stream.Stream.of(answer)).toList()) {
            assertFalse(value.contains("evidence_needed"),value);assertFalse(value.contains("SNAPSHOT_"),value);
            assertFalse(value.contains("https://"),value);assertFalse(value.contains("판매처"),value);
        }
        assertTrue(answer.contains("충전 케이블"));assertTrue(answer.contains("USB-C"));
    }
    @ParameterizedTest
    @ValueSource(strings={"가격: 39,000원입니다.","핵심: 케이블이며 $39.99입니다.","가격: 39000", "가격은 약 3만원으로 예상됩니다."})
    void priceWithoutPhotoTextEvidenceIsWithheldFromFinalAndFolds(String price) {
        var folds=new ArrayList<String>();
        String answer=photo("SNAPSHOT_USABLE: 1 | readable\n핵심: 충전 케이블입니다.\n사진 속 글자: USB-C\n"+price,folds);
        assertFalse(answer.contains("39"),answer);assertFalse(answer.contains("3만원"),answer);
        assertTrue(answer.contains("확인되지 않았습니다"),answer);
        assertTrue(folds.stream().noneMatch(t->t.contains("39")||t.contains("3만원")),folds.toString());
    }
    @Test void exactVisiblePriceSurvivesButDifferentPriceDoesNot() {
        String answer=photo("SNAPSHOT_USABLE: 1 | readable\n핵심: 할인 가격표입니다.\n사진 속 글자: USB-C 19,000원\n가격: 19,000원 (사진 표기)\n다른 판매처 가격: 39,000원",new ArrayList<>());
        assertTrue(answer.contains("사진 속 글자: USB-C 19,000원"),answer);
        assertTrue(answer.contains("가격: 19,000원 (사진 표기)"),answer);
        assertFalse(answer.contains("39,000"),answer);
    }
    @Test void unconfirmedTranscriptionDoesNotBecomePriceEvidence() {
        String answer=photo("SNAPSHOT_USABLE: 1 | unclear\n핵심: 흐릿한 가격표입니다.\n사진 속 글자: 아마 39,000원으로 추정\n가격: 39,000원",new ArrayList<>());
        assertFalse(answer.contains("39,000"),answer);assertTrue(answer.contains("확인되지 않았습니다"),answer);
    }
    @ParameterizedTest
    @ValueSource(strings={"가격: 19,000원, 할인하면 39000입니다.","핵심: 케이블이며 39000에 살 수 있습니다."})
    void bareAndMixedUnsupportedPricesAreNotHiddenByAnEvidencedAmount(String claim) {
        var folds=new ArrayList<String>();
        String answer=photo("SNAPSHOT_USABLE: 1 | readable\n핵심: 가격표입니다.\n사진 속 글자: 19,000원\n"+claim,folds);
        assertTrue(answer.contains("사진 속 글자: 19,000원"),answer);
        assertFalse(answer.contains("39000"),answer);assertTrue(answer.contains("확인되지 않았습니다"),answer);
        assertTrue(folds.stream().noneMatch(t->t.contains("39000")),folds.toString());
    }
    @ParameterizedTest
    @ValueSource(strings={"grounding: null","TRACE_JSON: fixture","evidence_needed: 실시간"})
    void photoDiagnosticsAreSuppressedEvenInsideCodeFences(String marker) {
        var folds=new ArrayList<String>();
        String answer=photo("SNAPSHOT_USABLE: 1 | readable\n핵심: 케이블입니다.\n```text\n"+marker+"\n```\n사진 속 글자: USB-C",folds);
        assertFalse(answer.contains(marker),answer);
        assertTrue(folds.stream().noneMatch(t->t.contains(marker)),folds.toString());
        assertTrue(answer.contains("USB-C"),answer);
    }
    @Test void standaloneReferenceLinksAreSuppressedWithoutAReferenceHeading() {
        var folds=new ArrayList<String>();
        String answer=photo("SNAPSHOT_USABLE: 1 | readable\n핵심: 케이블입니다.\n사진 속 글자: USB-C\n- [판매처](https://example.test/item)",folds);
        assertFalse(answer.contains("판매처"),answer);
        assertTrue(folds.stream().noneMatch(t->t.contains("판매처")),folds.toString());
    }
    @Test void unusableSnapshotNeverAcquiresABodyOrUsableVerdict() {
        var result=vision("SNAPSHOT_UNUSABLE",new ArrayList<>()).answerImage("무엇인가요","QUJD","image/jpeg",()->true,null);
        assertEquals("SNAPSHOT_UNUSABLE",result.text());
        assertTrue(NovaFocusService.parseSnapshotVerdict(result.text()).allUnusable());
    }
    @Test void snapshotAndFastPromptsRequireAnswerVisibleTextAndVerifiedPrice() {
        String instruction=NovaFocusService.snapshotInstruction(List.of());
        assertTrue(instruction.contains("사진 속 글자:"));assertTrue(instruction.contains("가격:"));
        var service=vision("SNAPSHOT_USABLE: 1 | readable\n핵심: 케이블입니다.",new ArrayList<>());
        service.invoker((model,messages,out)->{
            String prompt=((UserMessage)messages.get(0)).contents().stream().filter(TextContent.class::isInstance)
                    .map(TextContent.class::cast).map(TextContent::text).findFirst().orElseThrow();
            assertTrue(prompt.contains("사진 속 글자:"));assertTrue(prompt.contains("가격:"));
            assertTrue(prompt.contains("검색을 수행하지"));
            out.complete(ChatResponse.builder().aiMessage(AiMessage.from("SNAPSHOT_USABLE: 1 | readable\n핵심: 케이블입니다.")).build());
        });
        service.answerImage("무엇인가요","QUJD","image/jpeg",()->true,null);
    }
}
