package com.example.lms.assist;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic mixed diagnostic spans; no credentials, network or device. */
class PhotoMixedDiagnosticPreservationTest {
    static final String CORE="전원을 분리하세요.", SAFE="젖은 손으로 만지지 마세요.";
    static String finalBody(String text){return NovaFocusService.parseSnapshotVerdict(
        NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | synthetic\n"+text)).body();}
    @ParameterizedTest
    @ValueSource(strings={
        "TRACE_JSON: SYNTHETIC_INTERNAL_9.","TRACE_HTML = SYNTHETIC_INTERNAL_9;",
        "**TRACE_JSON**: SYNTHETIC_INTERNAL_9.","grounding: null.","grounding = null;",
        "evidence_needed: missing proof.","evidence_needed: missing proof;",
        "TRACE_JSON: {\"nested\":{\"value\":\"SYNTHETIC_INTERNAL_9. still private\"}}",
        "TRACE_JSON: [\"SYNTHETIC_INTERNAL_9.\",{\"value\":2.5}]",
        "TRACE_HTML: \"SYNTHETIC_INTERNAL_9. still private\"",
        "TRACE_JSON: {\"value\":\"escaped \\\"SYNTHETIC_INTERNAL_9.\\\"\"}",
        "TRACE_JSON: SYNTHETIC_INTERNAL_9 grounding: null.",
        "TRACE_JSON: SYNTHETIC_INTERNAL_9",
        "TRACE_JSON: synthetic internal status."
    })
    void removesOnlyDiagnosticSpanAndKeepsBothSides(String diagnostic){
        String plain=CORE+" "+diagnostic+" "+SAFE;
        for(String input:new String[]{plain,"```"+plain+"```","["+plain+"](https://fixture.invalid/reference)"}){
            for(String out:new String[]{finalBody(input),NovaFocusAnswerService.photoPartialText(input)}){
                assertTrue(out.contains(CORE),out);assertTrue(out.contains(SAFE),out);
                assertFalse(out.contains("SYNTHETIC_INTERNAL_9"),out);assertFalse(out.contains("still private"),out);
                assertFalse(out.contains("synthetic internal status"),out);assertFalse(out.contains("missing proof"),out);
                assertFalse(out.contains("TRACE_"),out);assertFalse(out.contains("grounding: null"),out);
                assertFalse(out.contains("grounding = null"),out);assertFalse(out.contains("evidence_needed"),out);
                assertFalse(out.contains("https://"),out);
            }
        }
    }
    @Test void ordinaryTechnicalProseAndPrintedSnapshotTokenRemainUseful(){
        String plain="SNAPSHOT_ERROR is printed on this display. C++17 / Plan Guard / 2**3 / a[0]. TRACE_JSON이라는 표시를 읽었습니다. "+SAFE;
        String out=finalBody(plain);
        for(String wanted:new String[]{"SNAPSHOT_ERROR is printed","C++17","Plan Guard","2**3","a[0]","TRACE_JSON이라는 표시",SAFE})assertTrue(out.contains(wanted),out);
    }
    @Test void mixedDiagnosticCannotErasePriceUncertaintyOrSafety(){
        String out=finalBody(CORE+" TRACE_JSON: SYNTHETIC_INTERNAL_9. 예상 가격은 39,900원입니다. "+SAFE);
        assertTrue(out.contains(CORE));assertTrue(out.contains(SAFE));assertTrue(out.contains("확인되지"));
        assertFalse(out.contains("39,900"));assertFalse(out.contains("SYNTHETIC_INTERNAL_9"));
    }
    @Test void unfinishedStructuredDiagnosticWaitsWithoutLeakingItsPrefix(){
        String out=NovaFocusAnswerService.photoPartialText(CORE+" TRACE_JSON: {\"value\":\"SYNTHETIC_INTERNAL_9");
        assertTrue(out.contains(CORE),out);assertFalse(out.contains("TRACE_JSON"),out);assertFalse(out.contains("SYNTHETIC_INTERNAL_9"),out);
    }
}
