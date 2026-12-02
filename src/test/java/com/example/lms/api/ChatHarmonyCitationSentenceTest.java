package com.example.lms.api;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.service.verbosity.VerbosityDetector;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class ChatHarmonyCitationSentenceTest {
    private static final String QUESTION = "D_joint_demo_record.md에서 내부 코드명과 첫 시연일을 함께 알려주는 문장 한 줄을 "
            + "원문 그대로 인용하고, 문장 끝에 해당 문서의 실제 출처 표지 [D번호]를 표시해줘.";
    private static final String QUOTE = "\"AWX 데모 프로젝트의 내부 코드명은 은하수-7이고, 첫 시연일은 2026-10-15이다.\"";

    @Test
    void singleLineShapingKeepsTrailingCitationsWithTheirSentence() {
        String cited = QUOTE + " [D1] [D2]";
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(approved(), QUESTION, cited));
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, cited + "\n이 문장은 제외합니다. [D3]"));
    }

    @Test
    void shapingRetainsOnlyTheExactReleasedMarkerAndUrlPair() {
        String published = "https://example.org/jls#compact";
        String other = "https://example.org/jls#canonical";
        var evidence = List.of(source("W1", published), source("W2", other));
        String cited = QUOTE + " [W1](" + published + ")";
        String draft = cited + " [W2](" + published + ") [W1](https://example.net/unbound)";
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, draft + "\nSeparate sentence. [W2](" + other + ")", evidence));
        assertEquals(QUOTE, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, cited + "\nSeparate sentence.", List.of()));
    }

    @Test
    void citationMarkdownAlternativesRequireTheSameAuthorityAndCannotBlankAnAnswer() {
        String approvedUrl = "https://example.org/spec#compact";
        String unknown = "https://example.net/unknown";
        var evidence = List.of(source("W1", approvedUrl));
        String cited = QUOTE + " [W1](" + approvedUrl + ")";
        for (String extra : List.of("[W1](<" + unknown + ">)", "[W1](" + unknown + " \"source\")",
                "[W1](HTTPS://example.net/unknown)", "[W1][example]\n\n[example]: " + unknown,
                "[W1]\n\n[W1]: " + unknown)) {
            String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), QUESTION, cited + "\n" + extra, evidence);
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1](" + unknown));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1][example]"));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1]: " + unknown));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("HTTPS://example.net/unknown"));
        }
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, QUOTE + " [W1](<" + approvedUrl + "> \"source\")", evidence));
        String literal = "Syntax example: `[W1](" + unknown + ")`.";
        assertEquals(literal, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Show the syntax example", literal, evidence));
        org.junit.jupiter.api.Assertions.assertFalse(ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, "[W1](" + unknown + ")", evidence).isBlank());
    }

    @Test
    void escapesNestedReferenceDefinitionsAndMultilineLinkSyntaxWithoutAlteringCode() {
        String url = "https://example.net/unknown";
        for (String draft : List.of("> [W1]: " + url + "\n\nFact. [W1]",
                "- [W1]: " + url + "\n\nFact. [W1]", "Fact. [W1]\n(" + url + ")",
                "Fact. ``unclosed ` [W1](" + url + ")")) {
            String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), "Explain the fact", draft, List.of());
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1](" + url));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("\n\nFact. [W1]"));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1]\n(" + url) && !visible.contains("\\[W1]"));
        }
        String validCode = "Syntax: ``one backtick ` then [W1](" + url + ")``.";
        assertEquals(validCode, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Show the syntax", validCode, List.of()));
    }

    @Test
    void briefLeadAndSoftBrevityKeepTheRestOfTheAnswer() {
        String answer = "Snapshots define visibility. Row versions preserve earlier reads. Cleanup can reclaim old versions.";
        for (String question : List.of(
                "MVCC의 핵심은 한 줄로 먼저 답하고, 뒤에 스냅샷과 행 버전을 예시로 자세히 설명해줘.",
                "Start with a one-line summary, then explain row versions in detail.",
                "핵심은 한 줄로 말해줘. 이어서 자세히 설명해줘.",
                "Give the takeaway in one sentence. Then explain in detail.",
                "간결하게 설명해줘.",
                "Explain it briefly.",
                "Give two sentences per item.",
                "Do not limit the answer to two sentences.")) {
            assertEquals(answer, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), question, answer), question);
        }
    }

    @Test
    void explicitWholeAnswerLimitsStillApply() {
        String first = "Snapshots define visibility.";
        String second = "Row versions preserve earlier reads.";
        String answer = first + " " + second + " Cleanup can reclaim old versions.";
        assertEquals(first, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "전체 답변을 한 문장으로만 답해줘.", answer));
        assertEquals(first, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Answer in ONE SENTENCE ONLY.", answer));
        assertEquals(first, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "각 결과에 차이가 생기는 이유를 한 문장으로만 답해줘.", answer));
        assertEquals(first + " " + second, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Answer in two sentences.", answer));
    }

    @Test
    void depthWordsInSubjectNamesDoNotRequestExtraModelEffort() {
        var detector = new VerbosityDetector();
        assertEquals("standard", detector.detect("What is deep learning?", "standard").hint());
        assertEquals("standard", detector.detect("What is the Galaxy Ultra?", "standard").hint());
        assertEquals("deep", detector.detect("Explain snapshots in depth.", "standard").hint());
        assertEquals("deep", detector.detect("What are snapshots?", "deep").hint());
    }

    private static RagEvidenceMetadata source(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", null, url, null, null, null, null, null, null);
    }

    @Test
    void citationOnTheNextLineDoesNotTransferAcrossTheBoundary() {
        String cited = QUOTE + "\n다른 문장입니다. [D2]";
        assertEquals(QUOTE, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(approved(), QUESTION, cited));
    }

    private static Map<String, Object> approved() {
        return new HashMap<>(Map.of("finalAnswer.releaseStatus", "APPROVE", "finalAnswer.releaseAllowed", true));
    }
}
